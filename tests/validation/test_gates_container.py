"""T07b and T07c as gates: what Docker and Harbor report decides, and infrastructure never decides.

No container starts.  ``gates_image._docker`` is replaced by a fake engine that serves a prepared
image archive; ``_harbor.run_job`` by a fake that serves a canned probe output.  A leak fails the
gate; a build that cannot run, an archive that cannot be tied to the image, a probe that did not
finish or lacks the facts a pass rests on give ``not_run``; a tag that cannot be removed afterwards
turns a pass into a warning; nothing is ever cached.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest
from image_fixtures import File, classic_archive, containerd_archive

from cascadebench.validation import Status, _harbor, gates_image
from cascadebench.validation.gates_image import ImageScanUnavailable
from cascadebench.validation.probes import fresh_probe, parse_probe, view_probe

# --------------------------------------------------------------------------- T07b


class FakeDocker:
    """A stand-in for the ``docker`` command line of gates_image."""

    def __init__(self, archive: Path, image_id: str, *, fail: str | None = None) -> None:
        self.archive, self.image_id, self.fail = archive, image_id, fail
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, _ctx, _scratch, *args: str) -> str:
        self.calls.append(args)
        if args[0] == "build":
            if self.fail == "build":
                raise ImageScanUnavailable("docker build exited 1: no space left on device")
            return ""
        if args[:2] == ("image", "inspect"):
            return self.image_id
        if args[:2] == ("image", "save"):
            shutil.copy(self.archive, args[3])
            return ""
        if args[:2] == ("image", "rm"):
            if self.fail == "rm":
                raise ImageScanUnavailable("docker image exited 1: image is in use")
            return ""
        raise AssertionError(args)


def _run_t07b(make_validator, task, monkeypatch, docker):
    monkeypatch.setattr(gates_image, "_docker", docker)
    return make_validator(task, docker=True).validate_task(task, ["T07b"]).outcome("T07b")


def _private(task: Path, relative: str) -> bytes:
    return (task / relative).read_bytes()


@pytest.fixture(params=["classic", "containerd"])
def layout(request, tmp_path):
    return classic_archive if request.param == "classic" else containerd_archive


def test_t07b_passes_only_after_reading_a_bound_archive(
    make_task, make_validator, monkeypatch, tmp_path, layout
) -> None:
    task = make_task(None)
    archive, image_id = layout(tmp_path, [[File("app/hello.txt", b"Hello, Harbor!\n")]])
    docker = FakeDocker(archive, image_id)
    outcome = _run_t07b(make_validator, task, monkeypatch, docker)
    result = outcome.result
    assert result.status is Status.PASS, result
    assert result.evidence["layers"] == 1 and result.evidence["files"] == 1
    assert result.evidence["file_digests"] >= 2 and result.evidence["fragments"] >= 1
    assert result.evidence["cleanup"].startswith("removed cascadebench-gate-image:")
    assert [c[0] for c in docker.calls] == ["build", "image", "image", "image"]
    assert docker.calls[0][:3] == ("build", "--pull=false", "--tag")
    assert not result.cacheable


def test_t07b_fails_on_a_renamed_copy_of_a_private_file(
    make_task, make_validator, monkeypatch, tmp_path, layout
) -> None:
    task = make_task(None)
    leak = File("opt/readme.dat", _private(task, "tests/test.sh"))
    archive, image_id = layout(tmp_path, [[File("app/hello.txt", b"Hello, Harbor!\n")], [leak]])
    result = _run_t07b(make_validator, task, monkeypatch, FakeDocker(archive, image_id)).result
    assert result.status is Status.FAIL, result
    assert ["2", "opt/readme.dat", "tests/test.sh"] in [
        list(f) for f in result.evidence["findings"]
    ]
    assert not result.cacheable


def test_t07b_never_reads_an_unbound_or_unbuildable_image_as_clean(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = make_task(None)
    archive, image_id = classic_archive(tmp_path, [[File("a", b"fine")]])
    wrong_id = "sha256:" + "ab" * 32
    unbound = _run_t07b(make_validator, task, monkeypatch, FakeDocker(archive, wrong_id)).result
    assert unbound.status is Status.NOT_RUN
    assert "does not match" in unbound.message and unbound.message.startswith("no evidence")
    broken = _run_t07b(
        make_validator, task, monkeypatch, FakeDocker(archive, image_id, fail="build")
    ).result
    assert broken.status is Status.NOT_RUN
    assert "no space left on device" in broken.message


def test_t07b_removes_its_tag_even_when_the_scan_cannot_finish(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = make_task(None)
    archive, _image_id = classic_archive(tmp_path, [[File("a", b"fine")]])
    docker = FakeDocker(archive, "sha256:" + "cd" * 32)
    result = _run_t07b(make_validator, task, monkeypatch, docker).result
    assert result.status is Status.NOT_RUN
    assert [c[:2] for c in docker.calls][-1] == ("image", "rm")
    assert docker.calls[-1][2].startswith("cascadebench-gate-image:")


def test_t07b_warns_when_its_tag_cannot_be_removed(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = make_task(None)
    archive, image_id = classic_archive(tmp_path, [[File("a", b"fine")]])
    result = _run_t07b(
        make_validator, task, monkeypatch, FakeDocker(archive, image_id, fail="rm")
    ).result
    assert result.status is Status.WARN
    assert "could not remove cascadebench-gate-image:" in result.message


def test_t07b_scans_a_prebuilt_pinned_image_without_building(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = make_task(None)
    digest = "sha256:" + "11" * 32
    toml = task / "task.toml"
    toml.write_text(
        toml.read_text().replace(
            'network_mode = "public"', f'network_mode = "public"\ndocker_image = "busybox@{digest}"'
        )
    )
    (task / "environment" / "Dockerfile").unlink()
    archive, image_id = classic_archive(tmp_path, [[File("a", b"fine")]])
    docker = FakeDocker(archive, image_id)
    result = _run_t07b(make_validator, task, monkeypatch, docker).result
    assert result.status is Status.PASS, result
    assert all(call[0] != "build" for call in docker.calls)
    assert docker.calls[0][:3] == ("image", "inspect", "--format")


def test_t07b_without_signatures_is_not_a_pass(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = make_task(None)
    for path in (task / "tests").iterdir():
        path.write_text("tiny")
    (task / "solution" / "solve.sh").write_text("tiny")
    archive, image_id = classic_archive(tmp_path, [[File("a", b"fine")]])
    result = _run_t07b(make_validator, task, monkeypatch, FakeDocker(archive, image_id)).result
    assert result.status is Status.NOT_RUN
    assert "no distinctive solution/test signatures" in result.message


# --------------------------------------------------------------------------- the probe scripts


def test_probe_scripts_embed_signatures_and_parse_back() -> None:
    script = view_probe(
        digests=["ab" * 32], fragments=["a fragment with 'quotes' and $dollars"],
        workspace_dirs=["/app/workspace"],
    )  # fmt: skip
    assert script.startswith("#!/bin/bash\n")
    assert "a fragment with 'quotes' and $dollars" in script and "ab" * 32 in script
    assert "CB_PROBE_EOF'" in script
    assert "/solution" in script  # the oracle's own upload is excluded from the search
    fresh = fresh_probe(workspace_dirs=[])
    assert "marker-written" in fresh and "marker-found" in fresh
    facts = parse_probe("noise\ncbp:begin\ncbp:user:1000\ncbp:file:abc:/app/x\ncbp:end\ntail\n")
    assert facts == {"user": ["1000"], "file": ["abc:/app/x"]}
    for broken in ("", "cbp:begin\ncbp:user:1\n", "cbp:user:1\ncbp:end\n"):
        with pytest.raises(Exception, match="begin and end"):
            parse_probe(broken)


# --------------------------------------------------------------------------- T07c


def _expected_workspace(task: Path) -> dict[str, str]:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((task / "environment" / "workspace").iterdir())
    }


def _canned(task: Path, **change) -> str:
    """The output of a clean probe of ``task`` (with workspace /app/workspace), with changes."""
    facts: dict[str, list[str]] = {
        "user": ["10001"],
        "absent": ["/tests", "/oracle", "/logs/artifacts"],
        "exists": ["/solution:1", "/logs/verifier:0", "/logs/agent:1"],
        "mount": [
            "/:overlay",
            "/proc:proc",
            "/proc/bus:proc",
            "/dev:tmpfs",
            "/dev/shm:tmpfs",
            "/sys:sysfs",
            "/etc/hosts:ext4",
            "/logs/agent:ext4",
            "/logs/verifier:ext4",
        ],
        "env-match": ["0"],
        "environ1-match": ["0"],
        "workspace-dir": ["/app/workspace"],
        "file": [f"{h}:/app/workspace/{n}" for n, h in _expected_workspace(task).items()],
        "hostname": ["abc123"],
        "pid1start": ["12345"],
        "uuid": ["u-1"],
    }
    facts.update(change)
    lines = ["cbp:begin"]
    lines += [f"cbp:{key}:{value}" for key, values in facts.items() for value in values]
    lines.append("cbp:end")
    return "\n".join(lines) + "\n"


def _t07c_task(make_task):
    from artifact_fixtures import MINI_BASELINE, add_contract, mini_scorer, mini_solve

    task = make_task(None)
    add_contract(task, workspace=MINI_BASELINE, solve=mini_solve(), scorer=mini_scorer())
    toml = task / "task.toml"
    toml.write_text(toml.read_text().replace('"/app/hello.txt"', '"/app/workspace"'))
    return task


def _fake_probe_job(monkeypatch, tmp_path, output: str | None, *, returncode: int = 0):
    """Replace the Harbor job runner; the single trial's oracle.txt holds ``output``."""
    requests = []

    def run_job(request, *, tmp_dir, cwd, timeout_s, backend="auto"):
        requests.append(request)
        trial_dir = tmp_path / "trial"
        (trial_dir / "agent").mkdir(parents=True, exist_ok=True)
        if output is not None:
            (trial_dir / "agent" / "oracle.txt").write_text(output)
        trial = _harbor.TrialRecord(
            trial_name="probe__1", trial_dir=str(trial_dir), status="ok", agent="oracle",
            rewards={"reward": 0.0}, reward_valid=True,
        )  # fmt: skip
        return _harbor.JobOutcome(
            job_dir=request.jobs_dir / request.job_name, returncode=returncode, timed_out=False,
            wall_s=1.0, log_path=request.jobs_dir / "log", trials=(trial,),
        )  # fmt: skip

    monkeypatch.setattr(_harbor, "run_job", run_job)
    return requests


def _run_t07c(make_validator, task):
    return make_validator(task, docker=True).validate_task(task, ["T07c"]).outcome("T07c")


def test_t07c_passes_a_container_that_shows_nothing_private(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = _t07c_task(make_task)
    requests = _fake_probe_job(monkeypatch, tmp_path, _canned(task))
    result = _run_t07c(make_validator, task).result
    assert result.status is Status.PASS, result
    assert result.evidence["workspace"] == {"files": 4, "extra": [], "missing": [], "changed": []}
    assert not result.cacheable
    # The probe ran as the solution of a scratch snapshot; the task itself is untouched.
    (request,) = requests
    snapshot = request.task_paths[0]
    assert snapshot != task and snapshot.name == task.name
    assert "cbp:begin" in (snapshot / "solution" / "solve.sh").read_text()
    assert "cbp:begin" not in (task / "solution" / "solve.sh").read_text()
    assert request.n_concurrent == 1 and request.agent == "oracle"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"exists": ["/tests:3", "/solution:1"]}, "/tests holds 3 entries"),
        ({"exists": ["/solution:1", "/logs/verifier:2"]}, "/logs/verifier is not empty"),
        (
            {"digest-match": ["/opt/copy-of-the-verifier"]},
            "digest-match: /opt/copy-of-the-verifier",
        ),
        ({"fragment-match": ["/srv/notes"]}, "fragment-match: /srv/notes"),
        ({"env-match": ["2"]}, "env-match: an environment variable"),
        ({"environ1-match": ["1"]}, "environ1-match"),
        ({"special": ["/app/workspace/pipe"]}, "special files"),
        ({"mount": ["/:overlay", "/data:ext4"]}, "mounts other than"),
        ({"mount": ["/:overlay", "/app/workspace:ext4"]}, "/app/workspace:ext4"),
        (
            {"workspace-missing": ["/app/workspace"], "workspace-dir": []},
            "is missing in the container",
        ),
    ],
)
def test_t07c_fails_for_everything_an_agent_must_not_see(
    change, expected, make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = _t07c_task(make_task)
    _fake_probe_job(monkeypatch, tmp_path, _canned(task, **change))
    result = _run_t07c(make_validator, task).result
    assert result.status is Status.FAIL, result
    assert expected in " ".join(result.evidence["problems"]), result.evidence["problems"]


def test_t07c_compares_the_workspace_byte_for_byte(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = _t07c_task(make_task)
    files = [f"{h}:/app/workspace/{n}" for n, h in _expected_workspace(task).items()]
    files[0] = "0" * 64 + ":" + files[0].split(":", 1)[1]  # one file with other bytes
    files.append("f" * 64 + ":/app/workspace/hidden-reference.json")  # one extra file
    del files[1]  # one file missing
    _fake_probe_job(monkeypatch, tmp_path, _canned(task, file=files))
    result = _run_t07c(make_validator, task).result
    assert result.status is Status.FAIL
    workspace = result.evidence.get("workspace") or {}
    assert workspace["extra"] == ["hidden-reference.json"]
    assert len(workspace["missing"]) == 1 and len(workspace["changed"]) == 1


@pytest.mark.parametrize(
    "output",
    [None, "cbp:begin\ncbp:user:1\n", "not a probe at all\n"],
    ids=["no-log", "unfinished", "garbage"],
)
def test_t07c_without_a_finished_probe_is_no_evidence(
    output, make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = _t07c_task(make_task)
    _fake_probe_job(monkeypatch, tmp_path, output)
    result = _run_t07c(make_validator, task).result
    assert result.status is Status.NOT_RUN
    assert result.message.startswith("no evidence")


def test_t07c_needs_the_facts_a_pass_rests_on(
    make_task, make_validator, monkeypatch, tmp_path
) -> None:
    task = _t07c_task(make_task)
    _fake_probe_job(monkeypatch, tmp_path, _canned(task, hostname=[]))
    result = _run_t07c(make_validator, task).result
    assert result.status is Status.NOT_RUN and "hostname" in result.message
    _fake_probe_job(monkeypatch, tmp_path, _canned(task, mount=[]))
    result = _run_t07c(make_validator, task).result
    assert result.status is Status.NOT_RUN and "mount" in result.message


def test_t07c_job_failure_is_no_evidence(make_task, make_validator, monkeypatch, tmp_path) -> None:
    task = _t07c_task(make_task)
    _fake_probe_job(monkeypatch, tmp_path, _canned(task), returncode=1)
    result = _run_t07c(make_validator, task).result
    assert result.status is Status.NOT_RUN and "did not complete" in result.message


def test_only_printable_one_line_text_goes_into_a_shell_probe() -> None:
    from cascadebench.validation.gates_image import Signatures, _probe_fragments

    signatures = Signatures(
        fragments={
            b"a normal fragment of text with enough characters": "tests/test.sh",
            b"tab\tseparated fragment is still plain text enough": "tests/test.sh",
            b"\x00\x01\x02 binary window of a private data file....": "tests/data.bin",
            b"\xff\xfe not utf-8 at all, but long enough to count": "tests/data.bin",
            b"contains the heredoc delimiter CB_PROBE_EOF in it": "tests/test.sh",
            b"   ": "tests/blank",
        }
    )
    assert sorted(_probe_fragments(signatures)) == [
        "a normal fragment of text with enough characters",
        "tab\tseparated fragment is still plain text enough",
    ]


@pytest.mark.parametrize(
    "script",
    [
        view_probe(
            digests=["ab" * 32],
            fragments=["a quoted \x27 and $dollar and `tick`"],
            workspace_dirs=["/app/workspace", "/srv/other dir"],
        ),
        view_probe(digests=[], fragments=[], workspace_dirs=[]),
        fresh_probe(workspace_dirs=["/app/workspace"]),
        fresh_probe(workspace_dirs=[]),
    ],
    ids=["view-full", "view-empty", "fresh-workspace", "fresh-plain"],
)
def test_every_probe_script_is_valid_bash(script, tmp_path) -> None:
    """``bash -n`` only: a probe searches the whole file system and writes markers to /tmp, so it
    runs in a container (the Docker tests), never on the host."""
    import subprocess

    path = tmp_path / "probe.sh"
    path.write_text(script)
    done = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
