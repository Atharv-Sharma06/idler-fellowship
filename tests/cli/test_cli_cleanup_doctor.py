"""Leftover classification (``cb cleanup``) and ``cb doctor`` checks, with fake Docker data."""

from __future__ import annotations

import fcntl
import os
import time
from pathlib import Path
from typing import Any

import pytest

import cascadebench.cli.cleanup as cleanup_module
import cascadebench.cli.doctor as doctor_module
from cascadebench.cli.cleanup import (
    LeftoverScan,
    ProjectFinding,
    TempDirFinding,
    build_trial_index,
    classify_projects,
    find_temp_dirs,
)
from cascadebench.config import load_settings
from cascadebench.harbor import ComposeProject

OLD = time.time() - 3600


def _trial(jobs: Path, job: str, trial: str, *, age_s: float = 3600) -> Path:
    path = jobs / job / trial
    path.mkdir(parents=True)
    config = path / "config.json"
    config.write_text("{}")
    stamp = time.time() - age_s
    os.utime(config, (stamp, stamp))
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / ".scratch").mkdir(parents=True)
    return root


def _classify(repo: Path, projects: list[ComposeProject], cmdlines: list[str] | None = None):
    index = build_trial_index([repo / ".scratch"])
    found = classify_projects(
        projects, index, repo_root=repo, cmdlines=cmdlines or [], min_age_s=300
    )
    return {item.project.name: item for item in found}


def test_orphans_are_only_this_projects_unused_old_projects(repo: Path) -> None:
    jobs = repo / ".scratch" / "run" / "jobs"
    _trial(jobs, "cli-a-b0001", "hello-smoke__AbCdEfG")
    _trial(jobs, "cli-a-b0002", "pf-cpu__XyZXyZx")
    _trial(jobs, "cli-a-b0003", "pf-io__Young12", age_s=10)
    workdir = str(repo / ".scratch" / "run" / "tasks" / "abc" / "hello-smoke")
    projects = [
        ComposeProject("hello-smoke__abcdefg__env", containers=("c1",), working_dirs=(workdir,)),
        ComposeProject("pf-cpu__xyzxyzx__verifier__1234", networks=("n1",)),
        ComposeProject("pf-io__young12__env", containers=("c2",), working_dirs=(workdir,)),
        ComposeProject(
            "other__abcdefg__env", containers=("c3",), working_dirs=("/elsewhere/task",)
        ),
        ComposeProject("gone__zzzzzzz__env", containers=("c4",), working_dirs=(workdir,)),
        ComposeProject("unrelated_default", networks=("n2",)),
    ]
    found = _classify(repo, projects)
    assert found["hello-smoke__abcdefg__env"].verdict == "orphan"
    assert found["pf-cpu__xyzxyzx__verifier__1234"].verdict == "orphan"
    assert found["pf-io__young12__env"].verdict == "too-young"
    assert found["other__abcdefg__env"].verdict == "foreign"
    assert found["gone__zzzzzzz__env"].verdict == "unmatched"
    assert found["unrelated_default"].verdict == "foreign"


def test_projects_of_live_jobs_are_never_orphans(repo: Path) -> None:
    jobs = repo / ".scratch" / "run" / "jobs"
    _trial(jobs, "cli-b-b0001", "hello-smoke__LockedX")
    _trial(jobs, "cli-b-b0002", "hello-smoke__CmdLine")
    projects = [
        ComposeProject("hello-smoke__lockedx__env", networks=("n1",)),
        ComposeProject("hello-smoke__cmdline__env", networks=("n2",)),
    ]
    lock = jobs / "cli-b-b0001.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        found = _classify(repo, projects, cmdlines=[f"harbor run --job-name cli-b-b0002 -o {jobs}"])
    finally:
        os.close(fd)
    assert found["hello-smoke__lockedx__env"].verdict == "in-use"
    assert "lock" in found["hello-smoke__lockedx__env"].reason
    assert found["hello-smoke__cmdline__env"].verdict == "in-use"


def test_the_lock_check_never_creates_a_lock_file(repo: Path) -> None:
    jobs = repo / ".scratch" / "run" / "jobs"
    _trial(jobs, "cli-c-b0001", "hello-smoke__NoLockA")
    _classify(repo, [ComposeProject("hello-smoke__nolocka__env", networks=("n",))])
    assert not (jobs / "cli-c-b0001.lock").exists()


def _harbor_tmp(parent: Path, name: str, files: dict[str, str], *, age_s: float = 3600) -> Path:
    directory = parent / name
    directory.mkdir(parents=True)
    for file_name, text in files.items():
        (directory / file_name).write_text(text)
    stamp = time.time() - age_s
    for item in [*directory.iterdir(), directory]:
        os.utime(item, (stamp, stamp))
    return directory


def test_stale_temp_dirs(repo: Path, tmp_path: Path) -> None:
    jobs = repo / ".scratch" / "run" / "jobs"
    _trial(jobs, "cli-d-b0001", "hello-smoke__TmpTest")
    run_tmp = repo / ".scratch" / "run" / "tmp" / "cli-d-b0001"
    outside = tmp_path / "outside-tmp"
    outside.mkdir()
    stale = _harbor_tmp(run_tmp, "tmpabc12345", {"docker-compose-environment.json": "{}"})
    used = _harbor_tmp(run_tmp, "tmpdef12345", {"docker-compose-mounts.json": "{}"})
    young = _harbor_tmp(run_tmp, "tmpghi12345", {"docker-compose-mounts.json": "{}"}, age_s=5)
    mentions = _harbor_tmp(
        outside, "tmpjkl12345", {"docker-compose-mounts.json": f'{{"x": "{repo}/a"}}'}
    )
    by_trial = _harbor_tmp(
        outside, "tmpmno12345", {"hello-smoke__tmptest-docker-compose-resources.json": "{}"}
    )
    foreign = _harbor_tmp(outside, "tmppqr12345", {"docker-compose-mounts.json": '{"x": "/else"}'})
    not_harbor = _harbor_tmp(run_tmp, "tmpstu12345", {"notes.txt": "x"})
    index = build_trial_index([repo / ".scratch"])
    found = {
        item.path: item.verdict
        for item in find_temp_dirs(
            index,
            repo_root=repo,
            referenced=[str(used / "docker-compose-mounts.json")],
            min_age_s=300,
            environ={"TMPDIR": str(outside)},
        )
    }
    assert found[stale] == "stale"
    assert found[used] == "in-use"
    assert found[young] == "too-young"
    assert found[mentions] == "stale"
    assert found[by_trial] == "stale"
    assert found[foreign] == "foreign"
    assert not_harbor not in found


def _scan(repo: Path) -> LeftoverScan:
    project = ComposeProject("hello-smoke__abcdefg__env", containers=("c1",))
    return LeftoverScan(
        projects=(ProjectFinding(project, "orphan", "test", repo / "t", repo),),
        temp_dirs=(TempDirFinding(repo / "tmpabc12345", "stale", "test", ("x.json",)),),
    )


def test_cleanup_command_confirms_before_removing(cli, monkeypatch, repo: Path) -> None:
    removed: list[Any] = []
    monkeypatch.setattr(cleanup_module, "scan_leftovers", lambda *a, **k: _scan(repo))
    monkeypatch.setattr(
        cleanup_module, "remove_leftovers", lambda p, t: removed.append((p, t)) or (["x"], [])
    )
    dry = cli("cleanup", "--dry-run")
    assert dry.exit_code == 0 and "hello-smoke__abcdefg__env" in dry.output
    refused = cli("cleanup")
    assert refused.exit_code == 3
    assert removed == []
    done = cli("cleanup", "--yes")
    assert done.exit_code == 0, done.output
    assert len(removed) == 1


def test_cleanup_with_nothing_to_do(cli, monkeypatch) -> None:
    monkeypatch.setattr(cleanup_module, "scan_leftovers", lambda *a, **k: LeftoverScan((), ()))
    result = cli("cleanup")
    assert result.exit_code == 0 and "nothing to remove" in result.output


# --------------------------------------------------------------------------- doctor


def _fake_docker(ok: bool):
    def run(argv, timeout):
        if not ok:
            return 1, "", "Cannot connect to the Docker daemon"
        if argv[1] == "info":
            return 0, "29.9.2\n", ""
        return 0, "5.6.1\n", ""

    return run


GOOD_ENV = {
    "HARBOR_TELEMETRY": "0",
    "LITELLM_LOCAL_MODEL_COST_MAP": "True",
    "CASCADEBENCH_ROOT": "/x",
}


def _checks(env: dict[str, str], docker_ok: bool = True) -> dict[str, Any]:
    checks = doctor_module.run_checks(
        load_settings(),
        environ=env,
        runner=_fake_docker(docker_ok),
        scan=lambda: LeftoverScan((), ()),
    )
    return {c.name: c for c in checks}


def test_doctor_passes_in_a_prepared_shell() -> None:
    checks = _checks(GOOD_ENV)
    assert not [c for c in checks.values() if c.status == "fail"], checks


def test_doctor_hard_problems() -> None:
    checks = _checks({}, docker_ok=False)
    assert checks["docker"].status == "fail"
    assert checks["env.HARBOR_TELEMETRY"].status == "fail"
    assert checks["env.LITELLM_LOCAL_MODEL_COST_MAP"].status == "fail"


def test_doctor_reports_credential_names_never_values() -> None:
    secret = "sk-test-0123456789-DO-NOT-PRINT"
    env = {**GOOD_ENV, "CASCADEBENCH_ANTHROPIC_API_KEY": secret, "ANTHROPIC_API_KEY": secret,
           "SSH_AUTH_SOCK": "/tmp/agent"}  # fmt: skip
    checks = _checks(env)
    assert checks["credentials.experiment"].status == "fail"
    assert "CASCADEBENCH_ANTHROPIC_API_KEY" in checks["credentials.experiment"].message
    assert checks["credentials.developer"].status == "warn"
    assert "ANTHROPIC_API_KEY" in checks["credentials.developer"].message
    assert "SSH_AUTH_SOCK" not in checks["credentials.developer"].message
    assert all(secret not in c.message for c in checks.values())


def test_doctor_command_exit_code(cli, monkeypatch) -> None:
    monkeypatch.setattr(
        doctor_module, "run_checks", lambda *a, **k: [doctor_module.Check("x", "fail", "broken")]
    )
    result = cli("doctor")
    assert result.exit_code == 1 and "FAIL" in result.output
    monkeypatch.setattr(
        doctor_module, "run_checks", lambda *a, **k: [doctor_module.Check("x", "warn", "meh")]
    )
    assert cli("doctor", "--json").exit_code == 0
