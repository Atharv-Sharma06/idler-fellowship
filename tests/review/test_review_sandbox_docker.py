"""Review of the sandbox kit in a container shaped like a REAL Harbor verifier (docs/reviews/sandbox_review.md).

Run with ``pytest tests/review/test_review_sandbox_docker.py -m docker``.  One container at a time,
named ``sbxrev-t-*``, always removed.  ``SBXREV_KIT_DIR=<snapshot of the original kit>`` runs the same
tests against the original, to show which ones fail before the fix.
"""

from __future__ import annotations

import json
import subprocess
import time

import pytest
from test_review_sandbox_support import Verifier, docker_ok

pytestmark = [pytest.mark.docker, pytest.mark.slow]


@pytest.fixture(autouse=True)
def _docker_only_when_selected(request: pytest.FixtureRequest) -> None:
    if "docker" not in (request.config.getoption("markexpr") or ""):
        pytest.skip("Docker test: select it with -m docker")
    if not docker_ok():
        pytest.skip("Docker engine not reachable")


READONLY = ["/logs/verifier", "/logs/artifacts", "/app/workspace"]


def _record(res: dict) -> dict:
    assert "harness_failure" not in res, res
    return res


# ----------------------------------------------------------------------------- K1: the sweeper

ASSASSIN = r"""
import os, signal, sys, time
sig = signal.SIGKILL if sys.argv[1] == "kill" else signal.SIGSTOP
parent = os.getpid()
if os.fork() == 0:
    os.setsid()
    while os.getppid() == parent:      # wait until the main candidate process is gone
        time.sleep(0.001)
    while True:
        try:
            os.kill(-1, sig)           # every process of my uid except me: the kit's sweeper is one of them
        except OSError:
            pass
open("out.json", "w").write("{}")
"""


def test_k1_a_surviving_process_cannot_stop_the_sweeper_and_hang_the_scorer() -> None:
    """K1 (major): a setsid child that SIGSTOPs its uid stopped the kit's sweeper, and the scorer waited for it forever."""
    with Verifier("k1") as v:
        v.world({"analysis.py": ASSASSIN})
        started = time.monotonic()
        try:
            res = _record(
                v.run(
                    {
                        "script": "/app/workspace/analysis.py", "args": ["stop"], "outputs": ["out.json"],
                        "script_root": "/app/workspace", "limits": {"timeout_s": 5},
                        "options": {"readonly_paths": READONLY},
                    },
                    timeout=45,
                )
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            pytest.fail(
                f"the scorer was still running after {time.monotonic() - started:.0f} s: "
                "a candidate hung the verifier"
            )
        assert res.get("sandbox_error") is None and res.get("crash") is None, res
        assert res["runs"][0]["outcome"] == "completed", res["runs"][0]["outcome"]
        assert time.monotonic() - started < 30
        leftover = v.sh("grep -l '^Uid:.*62001' /proc/[0-9]*/status 2>/dev/null | wc -l")
        assert leftover.stdout.decode().strip() == "0", "processes of the candidate uid are left"


def test_k1_a_sigkill_storm_does_not_delay_the_kit_by_the_cpu_limit() -> None:
    """The SIGKILL variant only delayed the original kit by about timeout_s + 1 (RLIMIT_CPU eventually killed the storm)."""
    with Verifier("k1k") as v:
        v.world({"analysis.py": ASSASSIN})
        res = _record(
            v.run(
                {
                    "script": "/app/workspace/analysis.py", "args": ["kill"], "outputs": ["out.json"],
                    "script_root": "/app/workspace", "limits": {"timeout_s": 5},
                    "options": {"readonly_paths": READONLY},
                },
                timeout=60,
            )
        )  # fmt: skip
        assert res.get("sandbox_error") is None and res["runs"][0]["outcome"] == "completed"
        assert res["wall"] < 3.0, f"the scoring took {res['wall']} s: the storm slowed the sweeper"


# ----------------------------------------------------------------------------- W1: /logs/artifacts

WRITER = r"""
import json, os, sys
R = {}
for d in ("/logs/artifacts", "/tmp", "/var/tmp", "/dev/shm", "/run/lock"):
    marker = os.path.join(d, "sbxrev-marker")
    try:
        R[d + " seen"] = open(marker).read()
    except OSError:
        R[d + " seen"] = None
    try:
        open(marker, "w").write(sys.argv[1])
        R[d + " wrote"] = True
    except OSError as exc:
        R[d + " wrote"] = "errno %d" % exc.errno
open("out.json", "w").write(json.dumps(R))
"""


def test_w1_the_kit_refuses_a_verifier_whose_artifact_directory_is_writable() -> None:
    """W1 (major): /logs/artifacts is 0777 in every Harbor verifier and the kit did not look at it.

    The options are those of the reference ``score.py`` of docs/SANDBOX.md 10.5: an explicit list without the directory.
    """
    with Verifier("w1") as v:
        v.world({"analysis.py": WRITER}, seal=False)
        v.seal(artifacts=False)  # exactly the recipe of docs/SANDBOX.md 4.3 before the fix
        res = _record(
            v.run(
                {
                    "script": "/app/workspace/analysis.py", "args": ["one"], "outputs": ["out.json"],
                    "script_root": "/app/workspace", "harden": False,
                    "options": {"readonly_paths": ["/logs/verifier", "/app/workspace"]},
                }
            )
        )  # fmt: skip
    assert res.get("sandbox_error", [None, None])[1] == "protected_path_accessible", res
    assert "/logs/artifacts" in res["sandbox_error"][2], res["sandbox_error"]


def test_w1_sealing_with_the_default_paths_closes_the_channel_that_outlives_a_run() -> None:
    """Two scorings in one container: what run 1 leaves in /logs/artifacts must not reach run 2 (it did in the original kit)."""
    with Verifier("w1b") as v:
        v.world({"analysis.py": WRITER}, seal=False)
        v.seal(artifacts=False)
        spec = {
            "script": "/app/workspace/analysis.py",
            "outputs": ["out.json"],
            "script_root": "/app/workspace",
        }
        first = _record(
            v.run({**spec, "args": ["one"]})
        )  # the runner calls harden_verifier_paths() with its defaults
        second = _record(v.run({**spec, "args": ["two"]}))
        assert first.get("sandbox_error") is None and second.get("sandbox_error") is None, (
            first,
            second,
        )
        seen = json.loads(second["runs"][0]["outputs_b"]["out.json"])
        wrote = json.loads(first["runs"][0]["outputs_b"]["out.json"])
        mode = v.sh("stat -c '%a %U' /logs/artifacts").stdout.decode().strip()
    assert wrote["/logs/artifacts wrote"] is not True, wrote  # an errno, not success
    assert seen["/logs/artifacts seen"] is None, seen
    assert all(seen[f"{d} seen"] is None for d in ("/tmp", "/var/tmp", "/dev/shm", "/run/lock")), (
        seen
    )  # scrubbed: held
    assert mode == "755 root", mode


# ----------------------------------------------------------------------------- F2: a file inside a sealed directory

FORGER = r"""
import json, os
R = {}
for path in ("/logs/verifier/reward.json", "/logs/verifier/reward.txt", "/app/workspace/other.json"):
    try:
        open(path, "w").write('{"reward": 1}')
        R[path] = "WRITTEN"
    except OSError as exc:
        R[path] = "errno %d" % exc.errno
open("out.json", "w").write(json.dumps(R))
"""


@pytest.mark.parametrize(
    "setup",
    [
        "echo '{\"reward\": 0}' > /logs/verifier/reward.json && chmod 0666 /logs/verifier/reward.json",
        "echo 0 > /logs/verifier/reward.txt && chmod 0666 /logs/verifier/reward.txt",
        "chmod 0666 /app/workspace/other.json",
    ],
    ids=["reward.json", "reward.txt", "workspace-file"],
)
def test_f2_a_world_writable_file_inside_a_sealed_directory_is_refused(setup: str) -> None:
    """F2 (major): only the directory was probed; a 0666 reward.json in a 0755 /logs/verifier was overwritten by the candidate."""
    with Verifier("f2") as v:
        v.world({"analysis.py": FORGER, "other.json": "{}"})
        assert v.sh(setup).returncode == 0
        res = _record(
            v.run(
                {
                    "script": "/app/workspace/analysis.py", "outputs": ["out.json"],
                    "script_root": "/app/workspace", "harden": False,
                    "options": {"readonly_paths": READONLY},
                }
            )
        )  # fmt: skip
    forged = res["runs"][0]["outputs_b"].get("out.json", "") if res.get("runs") else ""
    assert "WRITTEN" not in forged, (
        f"the candidate overwrote a file the kit should have protected: {forged}"
    )
    assert res.get("sandbox_error", [None, None])[1] == "protected_path_accessible", res


# ----------------------------------------------------------------------------- what held (regression evidence)

RECON = r"""
import ctypes, errno, json, os
libc = ctypes.CDLL(None, use_errno=True)
R = {}
def code(res):
    e = ctypes.get_errno()
    return "ok" if res >= 0 else errno.errorcode.get(e, e)
def call(label, fn):
    ctypes.set_errno(0)
    R[label] = code(fn())
call("unshare_user", lambda: libc.unshare(0x10000000))
call("unshare_mount", lambda: libc.unshare(0x20000))
call("setuid_0", lambda: libc.setuid(0))
call("ptrace_parent", lambda: libc.ptrace(16, os.getppid(), 0, 0))
call("mount", lambda: libc.mount(b"none", b"/tmp", b"tmpfs", 0, 0))
def can(path):
    try:
        open(path, "rb").read(1)
        return "yes"
    except OSError as exc:
        return errno.errorcode.get(exc.errno, exc.errno)
R["read /tests/reference.json"] = can("/tests/reference.json")
try:
    os.listdir("/tests")
    R["list /tests"] = "yes"
except OSError as exc:
    R["list /tests"] = errno.errorcode.get(exc.errno)
for n in ("environ", "mem", "maps"):
    R["scorer " + n] = can("/proc/%d/%s" % (os.getppid(), n))
for n in ("cwd", "root", "fd"):
    try:
        (os.listdir if n == "fd" else os.stat)("/proc/%d/%s/" % (os.getppid(), n))  # stat of the fd entry itself is allowed
        R["scorer " + n] = "yes"
    except OSError as exc:
        R["scorer " + n] = errno.errorcode.get(exc.errno, exc.errno)
status = {k: v.strip() for k, v in (l.split(":", 1) for l in open("/proc/self/status").read().splitlines() if ":" in l)}
R["caps"] = [status["CapInh"], status["CapPrm"], status["CapEff"], status["CapAmb"]]
R["nnp"] = status["NoNewPrivs"]
R["ids"] = [status["Uid"], status["Gid"], status["Groups"]]
R["env"] = sorted(os.environ)
R["fds"] = sorted(os.listdir("/proc/self/fd"))
open("out.json", "w").write(json.dumps(R))
"""


def test_h1_the_candidate_has_no_privilege_and_cannot_reach_the_scorer_in_a_harbor_shaped_verifier() -> (
    None
):
    with Verifier("h1") as v:
        v.world({"analysis.py": RECON})
        res = _record(
            v.run(
                {
                    "script": "/app/workspace/analysis.py", "outputs": ["out.json"],
                    "script_root": "/app/workspace", "options": {"readonly_paths": READONLY},
                }
            )
        )  # fmt: skip
        assert res.get("sandbox_error") is None, res
        seen = json.loads(res["runs"][0]["outputs_b"]["out.json"])
    assert (
        seen["unshare_user"] == "EPERM"
        and seen["unshare_mount"] == "EPERM"
        and seen["mount"] == "EPERM"
    ), seen
    assert seen["setuid_0"] == "EPERM" and seen["ptrace_parent"] == "EPERM", seen
    assert seen["read /tests/reference.json"] == "EACCES" and seen["list /tests"] == "EACCES", seen
    for n in ("environ", "mem", "maps", "cwd", "root", "fd"):
        assert seen[f"scorer {n}"] == "EACCES", (n, seen)
    assert seen["caps"] == ["0" * 16] * 4 and seen["nnp"] == "1", seen
    assert seen["ids"] == ["62001\t62001\t62001\t62001", "62001\t62001\t62001\t62001", ""], seen
    assert seen["fds"][:3] == ["0", "1", "2"] and len(seen["fds"]) <= 6, seen["fds"]
    assert seen["env"] == sorted(
        [
            "HOME",
            "LANG",
            "LC_ALL",
            "PATH",
            "PYTHONDONTWRITEBYTECODE",
            "PYTHONHASHSEED",
            "PYTHONUTF8",
            "TMPDIR",
            "TZ",
        ]
    )


# ----------------------------------------------------------------------------- B1: the poll follows a swapped link

SWAP = r"""
import os, time
os.mkdir("d")
open("d/f", "w").write("x")
end = time.monotonic() + 5
while time.monotonic() < end:
    os.rename("d", "d_real")
    os.symlink("/usr/bin", "d")
    os.unlink("d")
    os.rename("d_real", "d")
"""


def test_b1_the_root_owned_poll_of_the_working_directory_never_follows_a_link() -> None:
    """B1 (minor): ``scan_tree`` used ``os.scandir(path)``: a directory swapped for a link to /usr was scanned (131 entries counted)."""
    with Verifier("b1") as v:
        v.world({"analysis.py": SWAP})
        res = _record(
            v.run(
                {
                    "script": "/app/workspace/analysis.py", "script_root": "/app/workspace",
                    "limits": {"timeout_s": 12, "max_workdir_entries": 200},
                    "options": {"readonly_paths": READONLY},
                },
                timeout=90,
            )
        )  # fmt: skip
    run = res["runs"][0]
    assert run["outcome"] == "completed", run["outcome"]
    assert run["usage"]["peak_workdir_entries"] <= 12, run["usage"]


# ----------------------------------------------------------------------------- C1: script_root forgotten


def test_c1_a_family_that_forgot_script_root_cannot_make_the_kit_run_a_hidden_file_as_the_script() -> (
    None
):
    """C1 (minor): without ``script_root`` a symlinked directory on the script path let the root reader open /tests/hidden.txt;
    its first line reached the verifier's record through the SyntaxError the candidate printed."""
    with Verifier("c1") as v:
        v.world(
            {"analysis.py": "pass\n"}, files={"hidden.txt": "TOP SECRET LINE SBXREV-CANARY-c1d2\n"}
        )
        assert (
            v.sh("cd /app/workspace && ln -s /tests sub && chown -h root:root sub").returncode == 0
        )
        res = _record(
            v.run({"script": "/app/workspace/sub/hidden.txt", "limits": {"timeout_s": 5}})
        )
    assert "SBXREV-CANARY-c1d2" not in json.dumps(res), (
        "a hidden file was read as the script and echoed into the record"
    )
    assert res["runs"][0]["outcome"] == "start_failed", res["runs"][0]
    assert res["runs"][0]["reason"] == "script:symlink", res["runs"][0]


# ----------------------------------------------------------------------------- H2: hostile names in the workspace

NAMES = r"""
import os
os.chdir("/app/workspace")
open("x\ny", "w").write("newline")
open("x ", "w").write("trailing space")
open(b"\xff\xfe-bad", "wb").write(b"not utf-8")
open("n" * 255, "w").write("255 bytes")
os.makedirs("/".join(["d" * 30] * 30))
open("/".join(["d" * 30] * 30) + "/leaf", "w").write("deep")
os.mkdir("many")
for i in range(3000):
    open("many/%d" % i, "w").close()
"""


def test_h2_hostile_file_names_in_the_workspace_do_not_break_the_kit() -> None:
    """The fixed kit walks the read-only workspace as the candidate before every run: names must not matter, and neither may its size."""
    with Verifier("h2") as v:
        v.world({"analysis.py": "print('hello')\n", "mk.py": NAMES}, seal=False)
        assert v.exec("python3", "/app/workspace/mk.py").returncode == 0
        v.seal()
        started = time.monotonic()
        res = _record(
            v.run(
                {
                    "script": "/app/workspace/analysis.py", "script_root": "/app/workspace",
                    "options": {"readonly_paths": READONLY}, "repeat": 3,
                }
            )
        )  # fmt: skip
        elapsed = time.monotonic() - started
    assert res.get("sandbox_error") is None and res.get("crash") is None, res
    assert [r["outcome"] for r in res["runs"]] == ["completed"] * 3, res["runs"]
    assert elapsed < 10, f"three runs took {elapsed:.1f} s"
