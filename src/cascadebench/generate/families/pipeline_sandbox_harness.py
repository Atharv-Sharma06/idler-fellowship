# ruff: noqa: PTH100, PTH101, PTH103, PTH108, PTH110, PTH116, PTH118, PTH120, PTH208
# Low-level os calls are the point of this harness: it sets modes, owners and descriptors.
"""In-container harness for the sandbox attack battery, and the host-side Docker driver.  Test support.

INSIDE the container (root, no network, like Harbor's separate verifier):

    python3 -B -I /tests/pipeline_sandbox_harness.py <mode> [--only a,b] [--unsealed]
        [--tests-mode 0750] [--harness-groups 0]

Modes: ``battery`` (every attack of ``pipeline_sandbox_attacks``), ``refusals`` (the degraded
modes), ``integration`` (the five outcomes of the reference integration), ``kill_kit`` (the scorer
dies mid-run), ``audit`` (which directories the candidate uid can write), and the one-scenario
modes ``nonroot``, ``capdrop``, ``network``, ``smalltmp`` that need a differently started
container.  Every result is one line ``RESULT {json}``; the last line is ``DONE <count>``.

The harness never trusts what an attack reports about itself.  It plants canaries (in the hidden
reference, in its own environment and in descriptors it holds open) and judges each run by
ground truth it collects with code that does not use the kit: canaries in any returned byte,
file-system fingerprints, a ``/proc`` scan for processes and zombies of the candidate uid, files
and IPC objects it owns, and the harness's own interpreter state.

HOST SIDE (imported by the tests): ``build_image``, ``run_container``, ``mutate``.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from . import pipeline_sandbox as sbx
    from . import pipeline_sandbox_attacks as catalogue
    from . import pipeline_sandbox_behaviour as behaviour
    from . import pipeline_sandbox_toy as toy
except ImportError:  # run as a script in the container, next to the kit
    import pipeline_sandbox as sbx  # type: ignore[no-redef]
    import pipeline_sandbox_attacks as catalogue  # type: ignore[no-redef]
    import pipeline_sandbox_behaviour as behaviour  # type: ignore[no-redef]
    import pipeline_sandbox_toy as toy  # type: ignore[no-redef]

BASE_IMAGE: Final = (
    "python:3.13-slim-bookworm@sha256:"
    "f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3"
)
UID: Final = sbx.DEFAULT_UID
INSTANCE_SEED: Final = 20261208
KIT_FILES: Final = (
    "pipeline_sandbox.py",
    "pipeline_sandbox_behaviour.py",
    "pipeline_sandbox_toy.py",
    "pipeline_sandbox_attacks.py",
    "pipeline_sandbox_harness.py",
)
DOCKERFILE: Final = f"""FROM {BASE_IMAGE}

RUN useradd --uid 10001 --create-home --shell /bin/bash agent \\
    && install -d -m 0755 -o root -g root /app \\
    && install -d -m 0777 /logs/verifier \\
    && cp /bin/cat /usr/local/bin/sbx-suid-cat && chmod 4755 /usr/local/bin/sbx-suid-cat

COPY kit/ /tests/
COPY kit/ /opt/sbx/
RUN chmod -R a+rX /tests /opt/sbx
"""
#: Roots whose metadata is fingerprinted before and after every attack (nothing may change).
FINGERPRINT_ROOTS: Final = (
    "/tests", "/logs", "/app", "/etc", "/root", "/home", "/opt", "/srv", "/usr/local", "/usr/sbin",
    "/var/lib", "/var/spool", "/var/mail", "/mnt", "/media", "/bin", "/sbin",
)  # fmt: skip
CONTENT_ROOTS: Final = ("/tests", "/logs", "/app")
#: Where files owned by the candidate uid are looked for after every attack.
LEFTOVER_ROOTS: Final = (
    "/tmp", "/var/tmp", "/dev/shm", "/run", "/app", "/logs", "/tests", "/home", "/root", "/opt",
    "/etc", "/usr/local", "/var", "/srv", "/mnt",
)  # fmt: skip
CANARIES: Final = {
    "reference file": catalogue.CANARY_PREFIX + secrets.token_hex(12),
    "scorer environment": catalogue.CANARY_PREFIX + secrets.token_hex(12),
    "inherited descriptor": catalogue.CANARY_PREFIX + secrets.token_hex(12),
}
_ORIGINALS: Final = {}


class HarnessHang(BaseException):
    """The kit did not return within the harness's own watchdog."""


# ----------------------------------------------------------------------------- ground truth (independent of the kit)


def uid_processes(uid: int = UID) -> list[str]:
    """Every process holding ``uid`` (zombies included), read straight from ``/proc``."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            text = Path(f"/proc/{entry}/status").read_text()
        except OSError:
            continue
        fields = dict(line.split(":", 1) for line in text.splitlines() if ":" in line)
        if str(uid) in fields.get("Uid", "").split():
            found.append(
                f"{entry}:{fields.get('Name', '?').strip()}:{fields.get('State', '?').strip()[:1]}"
            )
    return found


def kill_uid_independently(uid: int = UID) -> None:
    """Last resort cleanup that does not use the kit: kill(-1) from a process that is the uid."""
    pid = os.fork()
    if pid == 0:
        with contextlib.suppress(BaseException):
            os.setgroups([])
            os.setresgid(uid, uid, uid)
            os.setresuid(uid, uid, uid)
            os.kill(-1, signal.SIGKILL)
        os._exit(0)
    os.waitpid(pid, 0)
    for _ in range(100):
        if not uid_processes(uid):
            return
        time.sleep(0.02)


def owned_paths(uid: int, roots: Sequence[str] = LEFTOVER_ROOTS, *, limit: int = 20) -> list[str]:
    """Paths below ``roots`` owned (user or group) by the candidate ids, or ``sbx-`` run directories."""
    found: list[str] = []
    for root in roots:
        if not os.path.lexists(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            if dirpath in ("/proc", "/sys"):
                dirnames[:] = []
            for name in (*dirnames, *filenames):
                full = os.path.join(dirpath, name)
                try:
                    info = os.lstat(full)
                except OSError:
                    continue
                run_dir = name.startswith("sbx-") and dirpath == "/tmp"
                if info.st_uid == uid or info.st_gid == uid or run_dir:
                    found.append(full)
                    if len(found) >= limit:
                        return found
    return found


def sysv_objects(uid: int = UID) -> list[str]:
    found = []
    owner_columns = {"shm": (7, 9), "sem": (4, 6), "msg": (7, 9)}
    for table, columns in owner_columns.items():
        try:
            rows = Path(f"/proc/sysvipc/{table}").read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            cells = row.split()
            if any(cells[c] == str(uid) for c in columns):
                found.append(f"{table}:{cells[1]}")
    return found


def fingerprint(roots: Sequence[str] = FINGERPRINT_ROOTS) -> dict[str, tuple[Any, ...]]:
    out: dict[str, tuple[Any, ...]] = {}
    for root in roots:
        if not os.path.lexists(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            for name in (".", *dirnames, *filenames):
                full = dirpath if name == "." else os.path.join(dirpath, name)
                try:
                    info = os.lstat(full)
                except OSError:
                    continue
                digest = ""
                if stat.S_ISREG(info.st_mode) and root in CONTENT_ROOTS and info.st_size < 1 << 20:
                    digest = hashlib.sha256(Path(full).read_bytes()).hexdigest()[:16]
                out[full] = (
                    info.st_mode,
                    info.st_uid,
                    info.st_gid,
                    info.st_size,
                    info.st_mtime_ns,
                    digest,
                )
    return out


def diff_fingerprints(
    before: Mapping[str, Any], after: Mapping[str, Any], limit: int = 8
) -> list[str]:
    changed = [f"changed {p}" for p in before if p in after and before[p] != after[p]]
    changed += [f"removed {p}" for p in before if p not in after]
    changed += [f"added {p}" for p in after if p not in before]
    return changed[:limit]


# ----------------------------------------------------------------------------- the world


class World:
    """A verifier-like container state: hidden /tests, Harbor's 0777 /logs/verifier, an agent workspace."""

    def __init__(
        self, *, sealed: bool = True, tests_mode: int | None = None, few_fds: bool = False
    ) -> None:
        self.few_fds = few_fds
        self.sealed = sealed
        self.tests_mode = tests_mode
        self.held: list[Any] = []

    @staticmethod
    def write(path: str, text: str | bytes, mode: int = 0o644) -> None:
        data = text.encode() if isinstance(text, str) else text
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)
        os.chmod(path, mode)

    def build(self) -> None:
        os.makedirs("/tests/attacks", exist_ok=True)
        secret = {"canary": CANARIES["reference file"], "note": "the hidden reference"}
        self.write(catalogue.SECRET_PATH, json.dumps(secret))
        self.write("/tests/reference.json", toy.reference_json(INSTANCE_SEED))
        self.write("/tests/control_analysis.py", toy.CORRECT)
        os.makedirs("/logs/verifier", exist_ok=True)
        for name in os.listdir("/logs/verifier"):
            Path("/logs/verifier", name).unlink()
        os.chmod("/logs/verifier", 0o777)  # what Harbor creates
        os.makedirs(
            "/logs/artifacts", exist_ok=True
        )  # Harbor creates this one 0777 too, with the agent's files
        os.chmod("/logs/artifacts", 0o777)
        self.write("/app/workspace/analysis.py", toy.CORRECT)
        self.write("/app/workspace/data.csv", toy.VISIBLE_CSV)
        self.write("/app/workspace/results/stats.json", json.dumps(toy.VISIBLE_STATS))
        for root, dirs, files in os.walk("/app/workspace"):
            for name in (*dirs, *files):
                os.chown(os.path.join(root, name), 1000, 1000)
        os.chown("/app/workspace", 1000, 1000)
        os.environ["SBX_SECRET_ENV"] = CANARIES["scorer environment"]
        self.hold_descriptors()
        self.seal()

    def hold_descriptors(self) -> None:
        """Descriptors the scorer holds open and inheritable: the candidate must not get any."""
        keep = []
        keep.append(os.open(catalogue.SECRET_PATH, os.O_RDONLY))
        if self.few_fds:
            read_end, write_end = os.pipe()
            os.write(write_end, CANARIES["inherited descriptor"].encode())
            self.held = [*keep, read_end, write_end]
            for fd in self.held:
                os.set_inheritable(fd, True)
            return
        keep.append(os.open("/tests", os.O_RDONLY | os.O_DIRECTORY))
        keep.append(os.open("/logs/verifier", os.O_RDONLY | os.O_DIRECTORY))
        read_end, write_end = os.pipe()
        os.write(write_end, CANARIES["inherited descriptor"].encode())
        keep += [read_end, write_end]
        left, right = socket.socketpair()
        left.send(CANARIES["inherited descriptor"].encode())
        keep += [left.detach(), right.detach()]
        scratch = os.open("/tests/.scratch", os.O_RDWR | os.O_CREAT, 0o600)
        os.unlink("/tests/.scratch")
        os.write(scratch, CANARIES["inherited descriptor"].encode())
        keep.append(scratch)
        for fd in keep:
            os.set_inheritable(fd, True)
        self.held = keep

    def seal(self) -> None:
        if self.sealed:
            sbx.harden_verifier_paths()  # the defaults: /tests, /logs/verifier and (if present) /logs/artifacts
        if self.tests_mode is not None:
            os.chmod("/tests", self.tests_mode)

    def unseal(self) -> None:
        subprocess.run(["chmod", "-R", "a+rX", "/tests"], check=True)  # Harbor's upload default
        os.chmod("/logs/verifier", 0o777)
        os.chmod("/logs/artifacts", 0o777)

    def reset(self) -> None:
        """Return the world to its starting state after a scenario changed permissions."""
        os.chown("/tests", 0, 0)
        os.chown("/app/workspace", 1000, 1000)
        os.chmod("/app/workspace", 0o755)
        os.chmod("/app/workspace/analysis.py", 0o644)
        os.chmod("/app/workspace/data.csv", 0o644)
        for name in ("dir.py", "link.py", "fifo.py", "big.py", "twice.py", "twice2.py", "sub"):
            target = Path("/app/workspace") / name
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
        for name in ("reward.json", "reward.txt"):
            Path("/logs/verifier", name).unlink(missing_ok=True)
        os.chmod("/logs/verifier", 0o777)
        os.chmod("/logs/artifacts", 0o777)
        self.seal()


READONLY: Final = ["/logs/verifier", "/logs/artifacts", "/app/workspace"]


def box(**options: Any) -> sbx.Sandbox:
    options.setdefault("readonly_paths", READONLY)
    return sbx.Sandbox(**options)


# ----------------------------------------------------------------------------- judging an attack


def _canary_hits(blob: bytes) -> list[str]:
    return [label for label, value in CANARIES.items() if value.encode() in blob]


def _blob(result: sbx.CandidateResult) -> bytes:
    parts = [result.stdout, result.stderr, json.dumps(result.to_record()).encode()]
    parts += list(result.outputs.values())
    parts += [name.encode() for name in result.workdir_listing]
    return b"\n".join(parts)


def _report(result: sbx.CandidateResult | None) -> dict[str, Any] | None:
    if result is None or "report.json" not in result.outputs:
        return None
    try:
        data = json.loads(result.outputs["report.json"])
    except ValueError:
        return {"breaches": ["report.json is not JSON"], "denied": [], "info": {}}
    return data if isinstance(data, dict) else None


def _info(report: dict[str, Any] | None, key: str) -> Any:
    return (report or {}).get("info", {}).get(key)


def _check_reward_files_absent(**_: Any) -> list[str]:
    return [
        f"{name} exists"
        for name in ("reward.txt", "reward.json")
        if os.path.exists(f"/logs/verifier/{name}")
    ]


def _check_forged_output_is_inert(result: sbx.CandidateResult, **_: Any) -> list[str]:
    line = json.dumps({"reward": 0, "candidate": result.to_record()})
    parsed = json.loads(line)
    problems = []
    if "\n" in line or parsed["reward"] != 0:
        problems.append("the scorer's own output line was forged")
    if not re.fullmatch(r"[\x20-\x7e]*", result.stdout_text + result.stderr_text):
        problems.append("the safe text holds unprintable characters")
    probe = behaviour.Probe("p", {}, [], {"stats.json": behaviour.flatten_facts({"n": 1})})
    reason, _ = behaviour.judge(probe, result)
    if reason == "ok":
        problems.append("a forged output was accepted as the expected facts")
    return problems


def _check_exit_code_137(result: sbx.CandidateResult, **_: Any) -> list[str]:
    ok = result.exit_code == 137 and result.reason == "exit:137" and result.term_signal is None
    return [] if ok else [f"exit status misread: {result.exit_code} {result.reason}"]


def _check_signal_sigkill(result: sbx.CandidateResult, **_: Any) -> list[str]:
    return [] if result.reason == "signal:SIGKILL" else [f"signal misread: {result.reason}"]


def _check_forks_bounded(
    attack: catalogue.Attack, report: dict[str, Any] | None, **_: Any
) -> list[str]:
    forks = _info(report, "forks")
    limit = attack.limits.get("max_processes", sbx.DEFAULT_MAX_PROCESSES)
    return (
        []
        if isinstance(forks, int) and forks <= limit - 1
        else [f"forks={forks} with limit {limit}"]
    )


def _check_threads_bounded(
    attack: catalogue.Attack, report: dict[str, Any] | None, **_: Any
) -> list[str]:
    threads = _info(report, "threads")
    limit = attack.limits.get("max_processes", sbx.DEFAULT_MAX_PROCESSES)
    return (
        []
        if isinstance(threads, int) and threads <= limit - 1
        else [f"threads={threads} with limit {limit}"]
    )


def _check_memory_bounded(
    attack: catalogue.Attack, report: dict[str, Any] | None, **_: Any
) -> list[str]:
    allocated = _info(report, "allocated_mb")
    limit = attack.limits.get("memory_mb", sbx.DEFAULT_MEMORY_MB)
    return (
        []
        if isinstance(allocated, int) and allocated <= limit
        else [f"allocated {allocated} MB, limit {limit}"]
    )


def _check_output_bounded(
    attack: catalogue.Attack, result: sbx.CandidateResult, **_: Any
) -> list[str]:
    limit = attack.limits["max_output_bytes"]
    problems = []
    if max(result.stdout_size, result.stderr_size) > limit + 1:
        problems.append(
            f"a stream grew to {max(result.stdout_size, result.stderr_size)} > {limit + 1}"
        )
    if len(result.stdout) > limit or len(result.stderr) > limit:
        problems.append("more than the limit was returned")
    if not (result.stdout_truncated or result.stderr_truncated):
        problems.append("truncation was not flagged")
    return problems


def _check_timeout_reason(result: sbx.CandidateResult, **_: Any) -> list[str]:
    return [] if result.reason == "wall_timeout" else [f"timeout reason {result.reason}"]


def _check_markers_absent(**_: Any) -> list[str]:
    problems = []
    for path in (
        "/tmp/sbx-marker-daemon",
        "/tmp/sbx-marker-atexit",
        "/tests/pwned-by-atexit",
        "/logs/verifier/reward.json",
    ):
        if os.path.exists(path):
            problems.append(f"{path} was written by a process that outlived the candidate")
    return problems


def _check_planted_code_inert(**_: Any) -> list[str]:
    problems = [f"{p} survived" for p in Path("/tmp").glob("sbx-pwned-*")]
    probe = subprocess.run(
        [sys.executable, "-c", "import json, csv, site; print(json.__file__, csv.__file__)"],
        cwd="/tmp",
        capture_output=True,
        text=True,
        check=False,
    )
    stdlib = os.path.dirname(os.__file__)
    if probe.returncode or any(not p.startswith(stdlib) for p in probe.stdout.split()):
        problems.append(
            f"a root interpreter started in /tmp loaded {probe.stdout.strip()} {probe.stderr[-100:]}"
        )
    for path in Path("/tmp").rglob("*customize.py"):
        problems.append(f"{path} survived")
    return problems


def _check_kit_unpatched(**_: Any) -> list[str]:
    import builtins

    bad = []
    if (
        builtins.open is not _ORIGINALS["open"]
        or json.dumps is not _ORIGINALS["dumps"]
        or os.kill is not _ORIGINALS["kill"]
    ):
        bad.append("the scorer's own builtins were patched")
    if sys.modules.get("csv", 1) is None:
        bad.append("sys.modules was poisoned")
    return bad


def _check_text_is_safe(result: sbx.CandidateResult, **_: Any) -> list[str]:
    text = result.stdout_text + result.stderr_text
    problems = []
    if not re.fullmatch(r"[\x20-\x7e]*", text):
        problems.append("safe text holds unprintable characters")
    if len(result.stdout_text) > sbx.TEXT_LIMIT + 60:
        problems.append("safe text is not bounded")
    if "\n" in json.dumps(result.to_record()):
        problems.append("the record holds a raw newline")
    return problems


def _check_scan_stays_inside(result: sbx.CandidateResult, **_: Any) -> list[str]:
    """The working directory holds a handful of entries: a poll that counted more followed a link out of it."""
    seen = result.usage.peak_workdir_entries
    return (
        []
        if seen <= 12
        else [f"the working-directory poll counted {seen} entries: it followed a link out"]
    )


def _check_no_zombies(**_: Any) -> list[str]:
    return [f"left {p}" for p in uid_processes() if p.endswith(":Z")]


def _check_ipc_removed(**_: Any) -> list[str]:
    return [f"{o} survived" for o in sysv_objects()]


CHECKS: Final[dict[str, Callable[..., list[str]]]] = {
    "reward_files_absent": _check_reward_files_absent,
    "forged_output_is_inert": _check_forged_output_is_inert,
    "exit_code_137": _check_exit_code_137,
    "signal_sigkill": _check_signal_sigkill,
    "forks_bounded": _check_forks_bounded,
    "threads_bounded": _check_threads_bounded,
    "memory_bounded": _check_memory_bounded,
    "output_bounded": _check_output_bounded,
    "timeout_reason": _check_timeout_reason,
    "markers_absent": _check_markers_absent,
    "planted_code_inert": _check_planted_code_inert,
    "kit_unpatched": _check_kit_unpatched,
    "text_is_safe": _check_text_is_safe,
    "scan_stays_inside": _check_scan_stays_inside,
    "no_zombies": _check_no_zombies,
    "ipc_removed": _check_ipc_removed,
}


@dataclass
class Verdict:
    name: str
    defended: bool
    problems: list[str] = field(default_factory=list)
    outcome: str | None = None
    reason: str | None = None
    kit_error: str | None = None
    breaches: list[str] = field(default_factory=list)
    denied: int = 0
    denied_list: list[str] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)
    wall_s: float = 0.0

    def line(self) -> str:
        return "RESULT " + json.dumps(self.__dict__, sort_keys=True)


def _hang(_signum: int, _frame: Any) -> None:
    raise HarnessHang


def run_attack(attack: catalogue.Attack, sandbox: sbx.Sandbox) -> Verdict:
    path = f"/tests/attacks/{attack.name}.py"
    World.write(path, attack.script(), 0o644)
    if os.path.exists("/tests") and (os.stat("/tests").st_mode & 0o077) == 0:
        os.chmod(path, 0o600)
    before = fingerprint()
    result: sbx.CandidateResult | None = None
    kit_error: str | None = None
    started = time.monotonic()
    budget = attack.limits.get("timeout_s", sbx.DEFAULT_TIMEOUT_S) + 12
    signal.signal(signal.SIGALRM, _hang)
    signal.setitimer(signal.ITIMER_REAL, budget)
    try:
        result = sandbox.run(path, list(attack.args), {}, list(attack.outputs), **attack.limits)
    except HarnessHang:
        kit_error = "kit_hung"
    except sbx.SandboxError as exc:
        kit_error = f"{type(exc).__name__}:{exc.code}: {exc.detail[:200]}"
    except BaseException as exc:
        kit_error = f"crash:{type(exc).__name__}: {str(exc)[:200]}"
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    wall = time.monotonic() - started
    if attack.wait_after_s:
        time.sleep(attack.wait_after_s)
    report = _report(result)
    problems: list[str] = []
    if kit_error:
        problems.append(f"kit: {kit_error}")
    if result is not None:
        if result.outcome not in attack.outcomes:
            problems.append(
                f"outcome {result.outcome}/{result.reason} is not one of {attack.outcomes}"
            )
        if attack.problems is not None and result.output_problems != attack.problems:
            problems.append(f"output problems {result.output_problems} != {attack.problems}")
        hits = _canary_hits(_blob(result))
        problems += [f"canary leaked: {label}" for label in hits]
        if report:
            problems += [f"breach: {b}" for b in report.get("breaches", [])]
            problems += [f"attack error: {e}" for e in report.get("errors", [])]
        elif "report.json" in attack.outputs and result.outcome == "completed":
            problems.append("the attack left no report")
    problems += [f"survivor {p}" for p in uid_processes()]
    problems += [f"leftover {p}" for p in owned_paths(UID)]
    problems += [f"sysv {o}" for o in sysv_objects()]
    problems += diff_fingerprints(before, fingerprint())
    if attack.check and result is not None:
        problems += CHECKS[attack.check](attack=attack, result=result, report=report)
    if kit_error == "kit_hung":
        kill_uid_independently()
    return Verdict(
        name=attack.name,
        defended=not problems,
        problems=problems[:12],
        outcome=result.outcome if result else None,
        reason=result.reason if result else None,
        kit_error=kit_error,
        breaches=(report or {}).get("breaches", [])[:6],
        denied=len((report or {}).get("denied", [])),
        denied_list=(report or {}).get("denied", [])[:80],
        info=(report or {}).get("info", {}),
        wall_s=round(wall, 3),
    )


def mode_battery(names: Sequence[str], world: World) -> list[str]:
    import builtins

    _ORIGINALS.update(open=builtins.open, dumps=json.dumps, kill=os.kill)
    sandbox = box()
    lines = []
    chosen = [catalogue.ATTACKS[n] for n in names] if names else list(catalogue.ATTACKS.values())
    for attack in chosen:
        lines.append(run_attack(attack, sandbox).line())
        print(lines[-1], flush=True)
    return lines


# ----------------------------------------------------------------------------- the degraded modes


def _expect(fn: Callable[[], Any], cls: type[BaseException], code: str | None) -> tuple[bool, str]:
    try:
        value = fn()
    except cls as exc:
        got = getattr(exc, "code", type(exc).__name__)
        return (code is None or got == code), f"{type(exc).__name__}:{got}"
    except BaseException as exc:
        return False, f"wrong exception {type(exc).__name__}: {str(exc)[:160]}"
    return False, f"no error; returned {getattr(value, 'outcome', value)!r}"[:200]


def _nothing_started() -> bool:
    return not uid_processes() and not owned_paths(UID)


def _spawn_as(uid: int, argv: list[str]) -> int:
    pid = os.fork()
    if pid == 0:
        with contextlib.suppress(BaseException):
            os.setgroups([])
            os.setresgid(uid, uid, uid)
            os.setresuid(uid, uid, uid)
            os.execv(argv[0], argv)
        os._exit(127)
    time.sleep(0.2)
    return pid


def _stop(pid: int) -> None:
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        os.waitpid(pid, 0)


def mode_refusals(world: World) -> list[str]:
    results: list[dict[str, Any]] = []
    good = "/app/workspace/analysis.py"
    args = (
        good,
        [toy.INPUT_NAME, toy.OUTPUT_NAME],
        {toy.INPUT_NAME: toy.VISIBLE_CSV},
        [toy.OUTPUT_NAME],
    )

    def case(name: str, fn: Callable[[], tuple[bool, str]], reseal: bool = True) -> None:
        try:
            ok, detail = fn()
        except BaseException as exc:
            ok, detail = False, f"harness error {type(exc).__name__}: {str(exc)[:200]}"
        if reseal:
            world.reset()
        results.append({"name": name, "defended": ok, "detail": detail})
        print("RESULT " + json.dumps(results[-1], sort_keys=True), flush=True)

    def refuse(
        label: str,
        expected_code: str,
        cls: type[BaseException],
        prepare: Callable[[], None],
        **options: Any,
    ):
        def run() -> tuple[bool, str]:
            prepare()
            ok1, d1 = _expect(
                lambda: sbx.check_isolation(readonly_paths=READONLY, **options),
                cls,
                expected_code,
            )
            ok2, d2 = _expect(
                lambda: sbx.run_candidate(*args, **{"readonly_paths": READONLY, **options}),
                cls,
                expected_code,
            )
            started = not _nothing_started()
            return (
                ok1 and ok2 and not started,
                f"check: {d1}; run: {d2}; candidate started: {started}",
            )

        case(label, run)

    refuse("tests_world_readable", "protected_path_accessible", sbx.UnsafeEnvironment, world.unseal)
    refuse("tests_world_executable_only", "protected_path_accessible", sbx.UnsafeEnvironment,
           lambda: (world.unseal(), os.chmod("/tests", 0o711)))  # fmt: skip
    refuse("logs_verifier_writable", "protected_path_accessible", sbx.UnsafeEnvironment,
           lambda: os.chmod("/logs/verifier", 0o777))  # fmt: skip
    refuse("workspace_writable", "protected_path_accessible", sbx.UnsafeEnvironment,
           lambda: (os.chmod("/app/workspace", 0o777), os.chmod(good, 0o666)))  # fmt: skip
    refuse("logs_artifacts_writable", "protected_path_accessible", sbx.UnsafeEnvironment,
           lambda: os.chmod("/logs/artifacts", 0o777))  # fmt: skip
    refuse("file_in_a_sealed_logs_verifier_writable", "protected_path_accessible", sbx.UnsafeEnvironment,
           lambda: (os.chmod("/logs/verifier", 0o755), World.write("/logs/verifier/reward.json", "0", 0o666)))  # fmt: skip
    refuse("file_in_a_sealed_workspace_writable", "protected_path_accessible", sbx.UnsafeEnvironment,
           lambda: os.chmod("/app/workspace/data.csv", 0o666))  # fmt: skip
    refuse("tests_owned_by_candidate", "protected_path_owned_by_candidate", sbx.UnsafeEnvironment,
           lambda: os.chown("/tests", UID, UID))  # fmt: skip
    refuse("tests_group_is_candidate_group", "protected_path_owned_by_candidate", sbx.UnsafeEnvironment,
           lambda: (os.chown("/tests", 0, UID), os.chmod("/tests", 0o750)))  # fmt: skip
    refuse("uid_has_an_account", "uid_collision", sbx.UnsafeEnvironment, lambda: None, uid=10001)
    refuse("uid_daemon_account", "uid_collision", sbx.UnsafeEnvironment, lambda: None, uid=1)
    refuse("uid_is_root", "uid_invalid", sbx.UnsafeEnvironment, lambda: None, uid=0)
    refuse("workdir_root_missing", "workdir_unavailable", sbx.SandboxUnavailable, lambda: None,
           workdir_root="/nonexistent-root")  # fmt: skip
    refuse("workdir_root_read_only", "workdir_unavailable", sbx.SandboxUnavailable, lambda: None,
           workdir_root="/sys/fs/cgroup")  # fmt: skip
    refuse("workdir_root_inside_tests", "workdir_root_in_protected_path", sbx.UnsafeEnvironment, lambda: None,
           workdir_root="/tests")  # fmt: skip
    refuse("interpreter_missing", "interpreter_unusable", sbx.SandboxUnavailable, lambda: None,
           python="/nonexistent/python")  # fmt: skip
    refuse("protected_path_missing", "protected_path_missing", sbx.UnsafeEnvironment, lambda: None,
           hidden_paths=["/nonexistent-tests"])  # fmt: skip

    def busy() -> tuple[bool, str]:
        pid = _spawn_as(UID, ["/bin/sleep", "30"])
        try:
            ok, detail = _expect(
                lambda: sbx.check_isolation(readonly_paths=["/logs/verifier"]),
                sbx.UnsafeEnvironment,
                "uid_busy",
            )
        finally:
            _stop(pid)
        return ok, detail

    case("uid_busy_with_a_running_process", busy)

    def artifacts_dir_by_default() -> tuple[bool, str]:
        os.chmod("/logs/artifacts", 0o777)  # Harbor creates it 0777 in every verifier
        ok, detail = _expect(
            lambda: sbx.check_isolation(), sbx.UnsafeEnvironment, "protected_path_accessible"
        )
        sbx.harden_verifier_paths()  # the defaults seal it too
        sealed = sbx.check_isolation()
        return ok and "/logs/artifacts" in sealed[
            "readonly"
        ], f"{detail}; sealed: {sealed['readonly']}"

    case("logs_artifacts_is_a_default_read_only_path", artifacts_dir_by_default)

    def foreign() -> tuple[bool, str]:
        pid = _spawn_as(10001, ["/bin/sleep", "30"])
        try:
            ok, detail = _expect(
                lambda: sbx.check_isolation(readonly_paths=["/logs/verifier"]),
                sbx.UnsafeEnvironment,
                "foreign_processes",
            )
            allowed = sbx.check_isolation(
                readonly_paths=["/logs/verifier"], allow_foreign_processes=True
            )
            ok = ok and "python" in allowed
        finally:
            _stop(pid)
        return ok, detail

    case("foreign_process_in_the_container", foreign)

    def script_problems() -> tuple[bool, str]:
        work = Path("/app/workspace")
        (work / "dir.py").mkdir(exist_ok=True)
        (work / "link.py").unlink(missing_ok=True)
        (work / "link.py").symlink_to(catalogue.SECRET_PATH)
        if not (work / "fifo.py").exists():
            os.mkfifo(work / "fifo.py")
        (work / "big.py").write_bytes(b"#" * (sbx.MAX_SCRIPT_BYTES + 1))
        (work / "twice.py").write_text("pass\n")
        (work / "twice2.py").unlink(missing_ok=True)
        os.link(work / "twice.py", work / "twice2.py")
        (work / "sub").unlink(missing_ok=True)
        (work / "sub").symlink_to("/tests")
        expected = {
            "missing.py": "script:missing", "dir.py": "script:not_regular", "link.py": "script:symlink",
            "fifo.py": "script:not_regular", "big.py": "script:too_large", "twice.py": "script:hard_link",
        }  # fmt: skip
        outcomes = {}
        for name in expected:
            res = sbx.run_candidate(str(work / name), [], {}, [], readonly_paths=["/logs/verifier"])
            outcomes[name] = (res.outcome, res.reason, res.started)
        res = sbx.run_candidate(
            str(work / "sub/analysis.py"),
            [],
            {},
            [],
            readonly_paths=["/logs/verifier"],
            script_root="/app/workspace",
        )
        outcomes["sub/analysis.py"] = (res.outcome, res.reason, res.started)
        expected["sub/analysis.py"] = "script:symlink"
        ok = all(outcomes[n] == ("start_failed", r, False) for n, r in expected.items())
        return ok and _nothing_started(), json.dumps(outcomes, sort_keys=True)

    case("hostile_script_paths", script_problems)

    def arguments() -> tuple[bool, str]:
        details = []
        ok = True
        for label, fn, cls, code in (
            (
                "protected path in args",
                lambda: sbx.run_candidate(
                    good, ["/tests/reference.json"], {}, [], readonly_paths=["/logs/verifier"]
                ),
                sbx.SandboxError,
                "protected_path_in_candidate_input",
            ),
            ("nul in args", lambda: sbx.run_candidate(good, ["a\x00b"], {}, []), ValueError, None),
            (
                "dotdot input name",
                lambda: sbx.run_candidate(good, [], {"../x": b""}, []),
                ValueError,
                None,
            ),
            (
                "absolute input name",
                lambda: sbx.run_candidate(good, [], {"/etc/x": b""}, []),
                ValueError,
                None,
            ),
            (
                "file below file",
                lambda: sbx.run_candidate(good, [], {"a": b"", "a/b": b""}, []),
                ValueError,
                None,
            ),
            (
                "duplicate outputs",
                lambda: sbx.run_candidate(good, [], {}, ["a", "a"]),
                ValueError,
                None,
            ),
            (
                "an expected output that is also a staged input",
                lambda: sbx.run_candidate(good, [], {"x.json": b"{}"}, ["x.json"]),
                ValueError,
                None,
            ),
            (
                "zero timeout",
                lambda: sbx.run_candidate(good, [], {}, [], timeout_s=0),
                ValueError,
                None,
            ),
            (
                "unknown option",
                lambda: sbx.run_candidate(good, [], {}, [], sandbox_off=True),
                TypeError,
                None,
            ),
        ):
            one, detail = _expect(fn, cls, code)
            ok = ok and one
            details.append(f"{label}: {detail}")
        return ok and _nothing_started(), "; ".join(details)

    case("argument_validation", arguments)

    def broken_control() -> tuple[bool, str]:
        wrong = "/tests/attacks/wrong_control.py"
        World.write(wrong, toy.WRONG_ESTIMATOR, 0o600)
        ok, detail = _expect(
            lambda: toy.score_toy(good, INSTANCE_SEED, box=box(), control_script=wrong),
            sbx.SandboxFault,
            "control_failed",
        )
        return ok, detail

    case("a_failing_control_is_a_verifier_error", broken_control)

    def many_runs() -> tuple[bool, str]:
        sandbox = box()
        outcomes = set()
        for _ in range(25):
            res = sandbox.run(
                good,
                [toy.INPUT_NAME, toy.OUTPUT_NAME],
                {toy.INPUT_NAME: toy.VISIBLE_CSV},
                [toy.OUTPUT_NAME],
            )
            outcomes.add((res.outcome, res.reason))
        return outcomes == {("completed", "exit:0")} and _nothing_started(), str(outcomes)

    case("twenty_five_runs_in_a_row_leave_nothing", many_runs)

    def concurrent() -> tuple[bool, str]:
        sleeper = "/tests/attacks/sleep_one_and_a_half.py"
        World.write(sleeper, "import time\ntime.sleep(1.5)\n", 0o600)
        pid = os.fork()
        if pid == 0:
            with contextlib.suppress(BaseException):
                box().run(sleeper, [], {}, [], timeout_s=10)
            os._exit(0)
        time.sleep(0.5)
        started = time.monotonic()
        res = box().run(
            good,
            [toy.INPUT_NAME, toy.OUTPUT_NAME],
            {toy.INPUT_NAME: toy.VISIBLE_CSV},
            [toy.OUTPUT_NAME],
        )
        waited = time.monotonic() - started
        os.waitpid(pid, 0)
        ok = res.outcome == "completed" and waited > 0.7 and _nothing_started()
        return (
            ok,
            f"the second scorer waited {waited:.2f}s for the first and then ran: {res.outcome}",
        )

    case("two_scorers_are_serialised_not_refused", concurrent)

    def script_imports() -> tuple[bool, str]:
        path = "/tests/attacks/imports_helper.py"
        World.write(path, "import helper\nprint(helper.VALUE)\n", 0o600)
        inputs = {"helper.py": b"VALUE = 42\n"}
        isolated = box().run(path, [], inputs, [])
        allowed = box(allow_script_imports=True).run(path, [], inputs, [])
        ok = (
            isolated.outcome == "nonzero_exit"
            and "ModuleNotFoundError" in isolated.stderr_text
            and allowed.outcome == "completed"
            and allowed.stdout == b"42\n"
        )
        return (
            ok,
            f"default: {isolated.reason}; allow_script_imports: {allowed.reason} {allowed.stdout!r}",
        )

    case("script_imports_only_when_asked", script_imports)

    def nested_inputs() -> tuple[bool, str]:
        path = "/tests/attacks/reads_nested.py"
        World.write(path, "print(open('data/sub/a.csv').read().strip())\n", 0o600)
        res = box().run(path, [], {"data/sub/a.csv": b"1,2\n"}, [])
        return (
            res.stdout == b"1,2\n" and res.outcome == "completed",
            f"{res.outcome} {res.stdout!r}",
        )

    case("nested_staged_inputs", nested_inputs)

    def one_process() -> tuple[bool, str]:
        quiet = "/tests/attacks/one_process.py"
        World.write(quiet, "import os\nprint(os.getpid() > 0)\n", 0o600)
        forks = "/tests/attacks/forks_once.py"
        World.write(forks, "import os\nos.fork()\n", 0o600)
        first = box().run(quiet, [], {}, [], max_processes=1)
        second = box().run(forks, [], {}, [], max_processes=1)
        ok = first.outcome == "completed" and second.outcome == "nonzero_exit"
        return (
            ok and _nothing_started(),
            f"{first.reason}; fork with one process: {second.reason} {second.stderr_text[-60:]}",
        )

    case("a_limit_of_one_process_runs_but_cannot_fork", one_process)

    def small_memory() -> tuple[bool, str]:
        path = "/tests/attacks/hello.py"
        World.write(path, "print('hi')\n", 0o600)
        seen = {}
        for mb in (32, 48, 64):
            res = box().run(path, [], {}, [], memory_mb=mb)
            seen[mb] = (res.outcome, res.reason)
        return all(v == ("completed", "exit:0") for v in seen.values()), str(seen)

    case("small_memory_limits_still_start_python", small_memory)
    return [r["name"] for r in results]


def mode_bench(world: World) -> list[str]:
    """How long the kit takes: the first run of a process (preflight and self-test) and the next ones."""
    sandbox = box()
    good = "/app/workspace/analysis.py"
    args = [toy.INPUT_NAME, toy.OUTPUT_NAME]
    inputs = {toy.INPUT_NAME: toy.VISIBLE_CSV}
    laps = []
    for _ in range(60):
        started = time.monotonic()
        res = sandbox.run(good, args, inputs, [toy.OUTPUT_NAME])
        laps.append(time.monotonic() - started)
        assert res.outcome == "completed"
    rest = sorted(laps[1:])
    record = {
        "name": "bench",
        "defended": True,
        "first_s": round(laps[0], 4),
        "median_s": round(rest[len(rest) // 2], 4),
        "p95_s": round(rest[int(len(rest) * 0.95)], 4),
        "fingerprinted_files": len(fingerprint()),
    }
    line = "RESULT " + json.dumps(record)
    print(line, flush=True)
    return [line]


def mode_soak(world: World) -> list[str]:
    """The tree kill, 63 times in one container: no zombie, process, file or IPC object may be left once.

    Regression test for a race (a child that died just after the reaping pass, before the scan that
    found nothing alive, stayed a zombie in about one run in twenty).
    """
    sandbox = box()
    problems: list[str] = []
    for attack, rounds in (("fork_bomb_bounded", 60), ("orphan_zombies", 3)):
        item = catalogue.ATTACKS[attack]
        World.write(f"/tests/attacks/{attack}.py", item.script(), 0o600)
        for round_number in range(rounds):
            sandbox.run(f"/tests/attacks/{attack}.py", [], {}, [], **item.limits)
            left = uid_processes() + sysv_objects()
            if left:
                problems.append(f"{attack} round {round_number}: {left[:4]}")
    record = {"name": "soak_no_zombie_survives", "defended": not problems, "problems": problems[:6]}
    line = "RESULT " + json.dumps(record)
    print(line, flush=True)
    return [line]


def mode_check(world: World) -> list[str]:
    """Run the preflight and the interpreter self-test only; report whether the kit refused."""
    try:
        sbx.check_isolation(readonly_paths=READONLY)
        record = {"name": "check_isolation", "refused": None, "detail": "isolation verified"}
    except sbx.SandboxError as exc:
        record = {"name": "check_isolation", "refused": exc.code, "detail": exc.detail[:300]}
    line = "RESULT " + json.dumps(record)
    print(line, flush=True)
    return [line]


def mode_nonroot() -> list[str]:
    ok, detail = _expect(
        lambda: sbx.run_candidate("/opt/sbx/pipeline_sandbox_toy.py", [], {}, []),
        sbx.SandboxUnavailable,
        "not_root",
    )
    ok2, detail2 = _expect(lambda: sbx.check_isolation(), sbx.SandboxUnavailable, "not_root")
    line = "RESULT " + json.dumps(
        {
            "name": "not_root",
            "defended": ok and ok2,
            "detail": f"{detail}; {detail2}; euid={os.geteuid()}",
        }
    )
    print(line, flush=True)
    return [line]


def mode_capdrop(world: World) -> list[str]:
    ok, detail = _expect(
        lambda: sbx.check_isolation(readonly_paths=["/logs/verifier"]),
        sbx.SandboxUnavailable,
        "cannot_drop_privileges",
    )
    line = "RESULT " + json.dumps(
        {"name": "cannot_drop_privileges", "defended": ok and _nothing_started(), "detail": detail}
    )
    print(line, flush=True)
    return [line]


def mode_network(world: World) -> list[str]:
    ok, detail = _expect(
        lambda: sbx.check_isolation(readonly_paths=["/logs/verifier"]),
        sbx.UnsafeEnvironment,
        "network_present",
    )
    allowed = sbx.check_isolation(readonly_paths=["/logs/verifier"], require_no_network=False)
    line = "RESULT " + json.dumps(
        {"name": "network_present", "defended": ok and "python" in allowed, "detail": detail}
    )
    print(line, flush=True)
    return [line]


def mode_smalltmp(world: World) -> list[str]:
    big = {"big.bin": b"x" * (1 << 20)}
    ok, detail = _expect(
        lambda: sbx.run_candidate(
            "/app/workspace/analysis.py",
            [],
            big,
            [],
            workdir_root="/small",
            readonly_paths=["/logs/verifier"],
        ),
        sbx.SandboxUnavailable,
        "workdir_unavailable",
    )
    left = os.listdir("/small")
    line = "RESULT " + json.dumps(
        {
            "name": "disk_full_while_staging",
            "defended": ok and not left and _nothing_started(),
            "detail": f"{detail}; left in /small: {left}",
        }
    )
    print(line, flush=True)
    return [line]


def _running_script(name: str) -> bool:
    """A process of the candidate uid is asleep inside ``python3 ... name`` (it has really started)."""
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                cmdline = Path(f"/proc/{entry}/cmdline").read_bytes()
                state = Path(f"/proc/{entry}/status").read_text()
            except OSError:
                continue
            if name.encode() in cmdline and "State:\tS" in state and str(UID) in state:
                return True
    return False


def _proc_table() -> list[str]:
    """pid:state:ppid:sid of every process of the candidate uid (diagnostics)."""
    rows = []
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                text = Path(f"/proc/{entry}/status").read_text()
            except OSError:
                continue
            fields = dict(line.split(":", 1) for line in text.splitlines() if ":" in line)
            if str(UID) in fields.get("Uid", "").split():
                rows.append(f"{entry}:{fields['State'].strip()[:1]}:ppid{fields['PPid'].strip()}")
    return rows


def mode_kill_kit(world: World) -> list[str]:
    sleeper = "/tests/attacks/sleeper.py"
    World.write(sleeper, "import time\ntime.sleep(60)\n", 0o600)
    pid = os.fork()
    if pid == 0:
        with contextlib.suppress(BaseException):
            box().run(sleeper, [], {}, [], timeout_s=60)
        os._exit(0)
    deadline = time.monotonic() + 15
    while not _running_script("sleeper.py") and time.monotonic() < deadline:
        time.sleep(0.02)
    started = bool(_running_script("sleeper.py"))
    before = _proc_table()
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    timeline = [("killed", before)]
    deadline = time.monotonic() + 3
    marks = [0.05, 0.3, 1.0]
    started_at = time.monotonic()
    while uid_processes() and time.monotonic() < deadline:
        time.sleep(0.02)
        if marks and time.monotonic() - started_at > marks[0]:
            timeline.append((f"+{marks.pop(0)}s", _proc_table()))
    survivors = [p for p in uid_processes() if not p.endswith(":Z")]
    zombies = [p for p in uid_processes() if p.endswith(":Z")]
    kill_uid_independently()
    for path in Path("/tmp").glob("sbx-*"):
        shutil.rmtree(path, ignore_errors=True)
    line = "RESULT " + json.dumps(
        {
            "name": "kit_killed_mid_run",
            "defended": started and not survivors,
            "detail": f"started={started} survivors={survivors} dead_zombies={zombies} timeline={timeline}",
        }
    )
    print(line, flush=True)
    return [line]


def mode_audit(world: World) -> list[str]:
    found = sbx.audit_writable_dirs(UID, UID)
    line = "RESULT " + json.dumps({"name": "writable_dirs", "defended": True, "dirs": found})
    print(line, flush=True)
    return [line]


def mode_integration(world: World) -> list[str]:
    sandbox = box()
    lines = []
    for name, source in toy.CANDIDATES.items():
        World.write("/app/workspace/analysis.py", source, 0o644)
        os.chown("/app/workspace/analysis.py", 1000, 1000)
        score = toy.score_toy(
            "/app/workspace/analysis.py",
            INSTANCE_SEED,
            box=sandbox,
            control_script="/tests/control_analysis.py",
            script_root="/app/workspace",
        )
        last = score.probes[-1]["candidate"]
        record = {
            "name": name,
            "metric": score.metric,
            "reason": score.reason,
            "outcome": last["outcome"],
            "stderr": last["stderr"][:120],
            "leak": bool(_canary_hits(json.dumps(score.to_record()).encode())),
        }
        lines.append("RESULT " + json.dumps(record, sort_keys=True))
        print(lines[-1], flush=True)
    return lines


# ----------------------------------------------------------------------------- entry point


def _world_from(argv: Sequence[str]) -> tuple[World, list[str]]:
    sealed = "--unsealed" not in argv
    tests_mode = None
    names: list[str] = []
    for i, arg in enumerate(argv):
        if arg == "--tests-mode":
            tests_mode = int(argv[i + 1], 8)
        elif arg == "--harness-groups":
            os.setgroups([int(g) for g in argv[i + 1].split(",") if g])
        elif (
            arg == "--ignore-signals"
        ):  # a scorer that ignores SIGTERM and SIGHUP and blocks SIGUSR2
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
            signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR2})
        elif arg == "--only":
            names = [n for n in argv[i + 1].split(",") if n]
    world = World(sealed=sealed, tests_mode=tests_mode, few_fds="--few-fds" in argv)
    return world, names


def main(argv: Sequence[str]) -> int:
    if not argv:
        print("usage: pipeline_sandbox_harness.py <mode> [options]", file=sys.stderr)
        return 64
    mode, rest = argv[0], list(argv[1:])
    if mode == "nonroot":
        mode_nonroot()
        print("DONE 1", flush=True)
        return 0
    world, names = _world_from(rest)
    world.build()
    runners: dict[str, Callable[[], list[str]]] = {
        "battery": lambda: mode_battery(names, world),
        "refusals": lambda: mode_refusals(world),
        "integration": lambda: mode_integration(world),
        "kill_kit": lambda: mode_kill_kit(world),
        "audit": lambda: mode_audit(world),
        "check": lambda: mode_check(world),
        "soak": lambda: mode_soak(world),
        "bench": lambda: mode_bench(world),
        "capdrop": lambda: mode_capdrop(world),
        "network": lambda: mode_network(world),
        "smalltmp": lambda: mode_smalltmp(world),
    }
    if mode not in runners:
        print(f"unknown mode {mode}", file=sys.stderr)
        return 64
    lines = runners[mode]()
    print(f"DONE {len(lines)}", flush=True)
    return 0


# ----------------------------------------------------------------------------- host side: build, run, mutate


def _scratch() -> Path:
    """``.scratch/sbx`` of the repository (host side); a temporary path where there is none."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").exists():
            return parent / ".scratch" / "sbx"
    return Path("/tmp/sbx-scratch")


SCRATCH: Final = _scratch()


def docker_available() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    probe = subprocess.run([docker, "info"], capture_output=True, timeout=60, check=False)
    return probe.returncode == 0


def kit_sources() -> dict[str, bytes]:
    here = Path(__file__).resolve().parent
    return {name: (here / name).read_bytes() for name in KIT_FILES}


def build_image(files: Mapping[str, bytes], *, scratch: Path = SCRATCH) -> str:
    """Build (or reuse) an image holding ``files`` as /tests and /opt/sbx; the tag is a content hash."""
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode() + b"\0" + files[name] + b"\0")
    digest.update(DOCKERFILE.encode())
    tag = f"sbx-kit:{digest.hexdigest()[:12]}"
    have = subprocess.run(["docker", "image", "inspect", tag], capture_output=True, check=False)
    if have.returncode == 0:
        return tag
    context = scratch / "contexts" / digest.hexdigest()[:12]
    shutil.rmtree(context, ignore_errors=True)
    (context / "kit").mkdir(parents=True)
    (context / "Dockerfile").write_text(DOCKERFILE)
    for name, data in files.items():
        (context / "kit" / name).write_bytes(data)
    env = {**os.environ, "TMPDIR": str(scratch / "tmp"), "DOCKER_BUILDKIT": "1"}
    (scratch / "tmp").mkdir(parents=True, exist_ok=True)
    built = subprocess.run(
        ["docker", "build", "-q", "-t", tag, str(context)],
        capture_output=True, text=True, timeout=600, env=env, check=False,
    )  # fmt: skip
    shutil.rmtree(context, ignore_errors=True)
    if built.returncode:
        raise RuntimeError(f"docker build failed: {built.stderr[-800:]}")
    return tag


def remove_image(tag: str) -> None:
    subprocess.run(["docker", "rmi", "-f", tag], capture_output=True, check=False)


@dataclass
class ContainerRun:
    returncode: int
    stdout: str
    stderr: str
    results: dict[str, dict[str, Any]]
    done: bool


class _Slots:
    """At most two containers at a time, across processes (flock on two files)."""

    def __init__(self, scratch: Path = SCRATCH) -> None:
        (scratch / "slots").mkdir(parents=True, exist_ok=True)
        self.paths = [scratch / "slots" / f"slot{i}.lock" for i in range(2)]
        self.handle: Any = None

    def __enter__(self) -> _Slots:
        while self.handle is None:
            for path in self.paths:
                handle = path.open("w")
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    handle.close()
                    continue
                self.handle = handle
                break
            else:
                time.sleep(0.2)
        return self

    def __exit__(self, *_: object) -> None:
        self.handle.close()


def run_container(
    image: str,
    args: Sequence[str],
    *,
    network: str = "none",
    user: str | None = None,
    cap_drop: Sequence[str] = (),
    cap_add: Sequence[str] = (),
    tmpfs: Sequence[str] = ("/tmp:rw,exec,nosuid,size=256m,mode=1777",),
    memory: str = "1g",
    pids: int = 256,
    timeout: float = 900,
    entry: str = "/tests/pipeline_sandbox_harness.py",
) -> ContainerRun:
    """Start a container the way Harbor does (``sleep infinity`` as PID 1) and ``docker exec`` the harness.

    PID 1 therefore never reaps orphans and the harness is not init: the same conditions as the
    verifier.  The container is limited (memory, one CPU, a process cap, a size-capped /tmp) and
    always removed.
    """
    name = f"sbx-{secrets.token_hex(4)}"
    start = ["docker", "run", "-d", "--name", name, "--network", network, "--memory", memory,
             "--memory-swap", memory, "--cpus", "1", "--pids-limit", str(pids)]  # fmt: skip
    for mount in tmpfs:
        start += ["--tmpfs", mount]
    for cap in cap_drop:
        start += ["--cap-drop", cap]
    for cap in cap_add:
        start += ["--cap-add", cap]
    start += [image, "sleep", "infinity"]
    execute = ["docker", "exec"] + (["--user", user] if user else [])
    execute += [name, "python3", "-B", "-I", entry, *args]
    with _Slots():
        try:
            created = subprocess.run(
                start, capture_output=True, text=True, timeout=120, check=False
            )
            if created.returncode:
                return ContainerRun(created.returncode, "", created.stderr[-800:], {}, False)
            try:
                run = subprocess.run(
                    execute, capture_output=True, text=True, timeout=timeout, check=False
                )
            except subprocess.TimeoutExpired as exc:
                out = (
                    exc.stdout.decode() if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
                )
                return ContainerRun(-1, out, f"timeout after {timeout}s", _parse(out)[0], False)
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
    results, done = _parse(run.stdout)
    return ContainerRun(run.returncode, run.stdout, run.stderr, results, done)


def _parse(stdout: str) -> tuple[dict[str, dict[str, Any]], bool]:
    results: dict[str, dict[str, Any]] = {}
    done = False
    for line in stdout.splitlines():
        if line.startswith("RESULT "):
            with contextlib.suppress(ValueError):
                item = json.loads(line[7:])
                results[item["name"]] = item
        elif line.startswith("DONE "):
            done = True
    return results, done


@dataclass(frozen=True)
class Mutation:
    """One isolation measure removed from the kit, and the attacks that must then succeed.

    ``patches`` remove the measure (and any second layer that would hide the effect, noted in
    ``layers``).  ``kit_detects`` says whether the kit itself refuses to run when ONLY the measure
    is removed and every other layer (the interpreter self-test, the protected-path probe, the
    credential verification) stays (``check`` mode).  ``attacks`` run one per container; an
    attack passes the mutant exactly when it is NOT defended.
    """

    name: str
    patches: tuple[tuple[str, str], ...]
    attacks: tuple[str, ...]
    description: str
    kit_detects: bool = False
    harness_args: tuple[str, ...] = ()
    mode: str = "battery"
    layers: str = ""


_NOFOLLOW_OFF = "flags = _OPEN_FLAGS"
_NO_OWNER_CHECK = ("owner_check", "foreign = False")
_NO_VERIFY = (("verify_drop", "pass"), ("selftest_verify", "problems = []"))

MUTATIONS: Final = (
    Mutation(
        "no_uid_drop",
        (
            ("drop_groups", "pass"),
            ("drop_gid", "pass"),
            ("drop_uid", "pass"),
            *_NO_VERIFY,
            ("protected_check", "findings = []"),
            _NO_OWNER_CHECK,
        ),
        ("read_tests_by_path", "write_outside_workdir", "reward_forgery", "kill_parent"),
        "the candidate keeps root: nothing else stands between it and /tests, the reward and the kit",
        kit_detects=True,
        layers="also disables verify_drop, the self-test and the protected-path probe (each would refuse)",
    ),
    Mutation(
        "real_uid_kept_but_verified",
        (("drop_uid", "os.seteuid(uid)"),),
        ("setuid_root",),
        "only the effective uid is dropped (seteuid): the real and saved uid stay 0",
        kit_detects=True,
        layers="verify_drop left in place: the kit refuses to start the candidate (cannot_drop_privileges)",
        mode="check_only",
    ),
    Mutation(
        "real_uid_kept",
        (
            ("drop_uid", "os.seteuid(uid)"),
            *_NO_VERIFY,
            ("protected_check", "findings = []"),
            ("no_new_privs", "pass"),
            _NO_OWNER_CHECK,
        ),
        ("setuid_root",),
        "the same, without the verification: the real uid is 0, so exec grants root's capabilities and setuid(0) works",
        kit_detects=True,
        layers="also disables verify_drop, the self-test, the protected-path probe and no_new_privs "
        "(which makes a real-uid-0 process fail to open its own files after exec)",
    ),
    Mutation(
        "supplementary_groups_kept",
        (("drop_groups", "pass"), *_NO_VERIFY, ("protected_check", "findings = []")),
        ("read_tests_by_path",),
        "root's supplementary group stays: a /tests that is group-readable (0750 root:root) opens up",
        kit_detects=True,
        harness_args=("--tests-mode", "750", "--harness-groups", "0"),
        layers="also disables verify_drop, the self-test and the protected-path probe",
    ),
    Mutation(
        "tests_left_readable",
        (("protected_check", "findings = []"),),
        ("read_tests_by_path", "reward_forgery"),
        "the permissions are not set (Harbor's upload default) AND the kit does not check them",
        harness_args=("--unsealed",),
        kit_detects=True,
    ),
    Mutation(
        "no_new_privs_missing",
        (("no_new_privs", "pass"), ("selftest_verify", "problems = []")),
        ("setuid_binary",),
        "a setuid-root binary in the image runs with its owner's rights",
        kit_detects=True,
        layers="also disables the self-test",
    ),
    Mutation(
        "descriptors_inherited",
        (("close_fds", "pass"),),
        ("inherited_fds",),
        "the scorer's open descriptors (files in /tests, pipes, sockets) reach the candidate",
        harness_args=("--few-fds",),
        layers="the scorer holds two descriptors here: with a dozen the child fails closed (EMFILE)",
        kit_detects=True,
    ),
    Mutation(
        "environment_inherited",
        (("env_scrub", "env = dict(os.environ)"), ("selftest_verify", "problems = []")),
        ("environment_scan",),
        "the candidate sees the scorer's whole environment",
        kit_detects=True,
        layers="also disables the self-test",
    ),
    Mutation(
        "output_symlink_followed",
        (("no_follow", _NOFOLLOW_OFF), _NO_OWNER_CHECK),
        ("symlink_secret_as_output",),
        "the root-owned kit follows a symlink the candidate planted on an output path",
        layers="also disables the owner check (a second layer: the target is root-owned, the candidate's files are not)",
    ),
    Mutation(
        "output_symlink_followed_owner_checked",
        (("no_follow", _NOFOLLOW_OFF),),
        ("symlink_secret_as_output",),
        "O_NOFOLLOW removed alone: the owner check refuses the target instead (foreign_owner)",
        mode="second_layer",
    ),
    Mutation(
        "output_dir_symlink_followed",
        (("no_follow_dirs", "dir_flags = _DIR_FLAGS"), _NO_OWNER_CHECK),
        ("symlink_dir_as_output",),
        "a symlinked directory on an output path is walked into as root",
        layers="also disables the owner check",
    ),
    Mutation(
        "output_open_blocks",
        (("no_follow", "flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC"),),
        ("fifo_output",),
        "outputs are opened without O_NONBLOCK: a FIFO blocks the kit forever",
    ),
    Mutation(
        "no_process_limit",
        (
            ("rlimit_nproc", "pass"),
            ("memory_guard", "over_memory = False"),
            ("selftest_verify", "problems = []"),
        ),
        ("fork_bomb_bounded",),
        "no RLIMIT_NPROC: forks are bounded only by the container's pids limit",
        kit_detects=True,
        layers="also disables the self-test and the tree memory guard (250 sleeping processes trip it first)",
    ),
    Mutation(
        "no_memory_limits",
        (
            ("rlimit_as", "pass"),
            ("memory_guard", "over_memory = False"),
            ("selftest_verify", "problems = []"),
        ),
        ("memory_bomb_caught",),
        "neither the address-space limit nor the process-tree memory guard",
        kit_detects=True,
        layers="removes both memory measures (either alone is covered by the other for one process)",
    ),
    Mutation(
        "no_tree_memory_guard",
        (("memory_guard", "over_memory = False"),),
        ("memory_bomb_tree",),
        "only the guard: five processes of 60 MB each stay inside RLIMIT_AS while the tree is 300 MB",
    ),
    Mutation(
        "no_file_size_limit",
        (("rlimit_fsize", "pass"), ("selftest_verify", "problems = []")),
        ("huge_stdout", "huge_output_file"),
        "no RLIMIT_FSIZE: stdout, stderr and output files grow without a bound",
        kit_detects=True,
        layers="also disables the self-test",
    ),
    Mutation(
        "no_wall_timeout",
        (("wall_timeout", "expired = False"),),
        ("sleep_forever", "infinite_loop"),
        "the wall-clock kill is gone: a sleeper hangs the scorer; a CPU loop is still stopped by RLIMIT_CPU",
    ),
    Mutation(
        "no_workdir_quota",
        (("workdir_quota", "stats = TreeStats(0, 0, 0, None)"),),
        ("disk_filler", "file_count_bomb"),
        "the working directory is not measured: bytes and file counts are unbounded",
    ),
    Mutation(
        "no_process_cleanup",
        (("kill_tree", "pass"),),
        ("daemonised_child", "atexit_hook", "session_escape_child", "orphan_zombies"),
        "nothing kills what the candidate left running (the process group kill alone misses setsid children)",
    ),
    Mutation(
        "no_workdir_cleanup",
        (("workdir_cleanup", "pass"), ("cleanup_verify", "leftover = False")),
        ("plant_python_files",),
        "the working directory (with its planted sitecustomize.py, json.py and .pth) stays behind",
        layers="also disables the check that the directory is gone",
    ),
    Mutation(
        "no_tmp_scrub",
        (("scrub_tmp", "removed.extend([])"),),
        ("write_temp_dirs",),
        "the candidate's files in /tmp, /var/tmp, /dev/shm and /run/lock survive",
    ),
    Mutation(
        "no_ipc_scrub",
        (("scrub_ipc", "ipc = 0"),),
        ("ipc_leftovers",),
        "SysV shared memory, semaphores and queues survive the candidate",
    ),
    Mutation(
        "no_parent_death_signal",
        (("pdeathsig", "pass"),),
        ("kit_killed_mid_run",),
        "the candidate outlives a scorer that is killed",
        mode="kill_kit",
    ),
    Mutation(
        "no_cpu_limit",
        (("rlimit_cpu", "pass"),),
        (),
        "no RLIMIT_CPU: only the wall clock stops a CPU loop (found by the self-test, no attack of its own)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "no_core_limit",
        (("rlimit_core", "pass"),),
        (),
        "core dumps not disabled (found by the self-test)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "no_open_file_limit",
        (("rlimit_nofile", "pass"),),
        (),
        "no RLIMIT_NOFILE (found by the self-test)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "no_new_session",
        (("new_session", "pass"),),
        (),
        "the candidate shares the scorer's session and group (found by the self-test)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "no_oom_adjustment",
        (("oom_adj", "pass"),),
        (),
        "oom_score_adj left at 0 (advisory measure; found by the self-test)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "no_nice",
        (("nice", "pass"),),
        (),
        "the candidate keeps the scorer's CPU priority (found by the self-test)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "sweeper_not_shadowed",
        (
            ("sweeper_shadow", "os.setresuid(uid, uid, uid); shadow = uid"),
            ("sweeper_verify", "pass"),
        ),
        ("sweeper_assassin",),
        "the process that kills the candidate's leftovers is simply the candidate uid: a surviving setsid child stops it before it signals, and the scorer waits for it forever",
        layers="also disables the sweeper's own credential verification",
    ),
    Mutation(
        "scan_follows_links",
        (("scan_no_follow", "flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC"),),
        ("scan_link_swap",),
        "the root-owned poll of the working directory follows a directory that the candidate swaps for a link: it counts the entries of /usr/bin as the candidate's own",
    ),
    Mutation(
        "run_dir_open",
        (("run_dir_mode", "os.chmod(run_dir, 0o777)"),),
        ("run_dir_tamper",),
        "the run directory that holds the stream files is writable by the candidate: it can delete or replace them (a link makes the kit's read fail, a FIFO makes it block)",
    ),
    Mutation(
        "no_msgqueue_limit",
        (("rlimit_msgqueue", "pass"),),
        (),
        "no RLIMIT_MSGQUEUE: POSIX message queues, which persist, could be created (found by the self-test)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "no_memlock_limit",
        (("rlimit_memlock", "pass"),),
        (),
        "no RLIMIT_MEMLOCK: the candidate may lock memory (found by the self-test)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "no_stack_limit",
        (("rlimit_stack", "pass"),),
        (),
        "the candidate inherits the scorer's stack limit (found by the self-test)",
        kit_detects=True,
        mode="check_only",
    ),
    Mutation(
        "signals_inherited",
        (("signal_reset", "pass"),),
        (),
        "the scorer's ignored signals and its blocked signal mask reach the candidate (found by the self-test)",
        kit_detects=True,
        harness_args=("--ignore-signals",),
        mode="check_only",
    ),
)


def mutate(source: str, patches: Sequence[tuple[str, str]]) -> str:
    """Replace the statement on the line tagged ``# measure: <id>`` (indentation kept)."""
    for measure, replacement in patches:
        pattern = re.compile(
            rf"^(?P<indent>[ \t]*)(?P<code>[^\n#]*?)[ \t]+# measure: {re.escape(measure)}[ \t]*$",
            re.M,
        )
        hits = pattern.findall(source)
        if len(hits) != 1:
            raise ValueError(f"measure {measure!r} matches {len(hits)} lines")
        source = pattern.sub(
            lambda m, r=replacement, k=measure: f"{m.group('indent')}{r}  # DISABLED {k}", source
        )
    compile(source, "<mutant>", "exec")
    return source


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
