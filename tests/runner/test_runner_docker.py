"""End-to-end runs on the smoke task with real Harbor and Docker (oracle and nop only; free).

Each test uses its own run directory under ``.scratch/runner/pytest/`` (so
Harbor's TMPDIR is on disk there, never in the shared /tmp), job names start
with ``rt-``, concurrency is 2, and every test checks that no Compose project
of its run is left behind.  ``CASCADEBENCH_TEST_JOB_PREFIX`` and
``CASCADEBENCH_TEST_SCRATCH`` override the job-name prefix and the directory
of the run directories (defaults unchanged), so concurrent sessions can keep
their jobs apart.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from cascadebench.checkpoint import read_journal, replay_journal
from cascadebench.harbor import (
    find_orphan_projects,
    list_compose_projects,
    sweep_job_orphans,
    wait_job_unlocked,
)
from cascadebench.runner import ConditionSpec, ExperimentSpec, resume, run, status

pytestmark = [pytest.mark.docker, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
SMOKE = REPO / "tasks" / "smoke" / "hello-smoke"
SCRATCH = Path(
    os.environ.get("CASCADEBENCH_TEST_SCRATCH") or REPO / ".scratch" / "runner" / "pytest"
)
PREFIX = os.environ.get("CASCADEBENCH_TEST_JOB_PREFIX") or "rt-"


def _docker_available() -> bool:
    try:
        done = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


@pytest.fixture(scope="module", autouse=True)
def _need_docker(request: pytest.FixtureRequest) -> None:
    if "docker" not in (request.config.getoption("markexpr") or ""):
        pytest.skip("Docker tests run only when selected: pytest -m docker")
    if not _docker_available():
        pytest.skip("Docker engine not reachable")


@pytest.fixture
def run_dir(request: pytest.FixtureRequest) -> Iterator[Path]:
    path = SCRATCH / f"{request.node.name}-{uuid.uuid4().hex[:8]}"
    path.parent.mkdir(parents=True, exist_ok=True)
    yield path
    # Whatever happened in the test: wait for any Harbor process of this run to exit, then
    # remove anything of its jobs that is still on the engine.
    jobs = path / "jobs"
    if jobs.is_dir():
        for job_dir in (p for p in jobs.iterdir() if p.is_dir()):
            wait_job_unlocked(jobs, job_dir.name, timeout_s=300)
            sweep_job_orphans(job_dir)


def _spec(name: str) -> ExperimentSpec:
    return ExperimentSpec(
        name=name,
        tasks=(SMOKE,),
        conditions=(
            ConditionSpec(id="oracle", agent="oracle"),
            ConditionSpec(id="nop", agent="nop"),
        ),
        attempts=2,
        batch_size=1,
    )


def _our_projects(run_dir: Path) -> list[str]:
    """Compose projects that belong to any job of this run (by trial name or by task path)."""
    found = set()
    for project in list_compose_projects().values():
        if any(workdir.startswith(str(run_dir)) for workdir in project.working_dirs):
            found.add(project.name)
    jobs = run_dir / "jobs"
    if jobs.is_dir():
        for job_dir in (p for p in jobs.iterdir() if p.is_dir()):
            orphans, _ = find_orphan_projects(job_dir)
            found.update(project.name for project in orphans)
    return sorted(found)


def _assert_complete(run_dir: Path) -> None:
    rows = [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]
    assert len(rows) == 4
    assert len({row["unit_id"] for row in rows}) == 4
    done = Counter(
        r["unit_id"] for r in read_journal(run_dir / "journal.jsonl") if r["type"] == "done"
    )
    assert len(done) == 4 and set(done.values()) == {1}  # exactly one accepted result per unit
    for row in rows:
        assert row["status"] == "VALID" and row["valid"]
        assert row["reward"] == (1.0 if row["condition"] == "oracle" else 0.0)
        assert row["harbor_task_digest"].startswith("sha256:")
    assert replay_journal(run_dir / "journal.jsonl").all_done
    assert not any((run_dir / "tmp").iterdir()) if (run_dir / "tmp").exists() else True


def _wait_for_running_trial(run_dir: Path, timeout: float = 120.0) -> Path:
    """Wait until a trial of the run has live containers; return its job directory."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        jobs = run_dir / "jobs"
        if jobs.is_dir():
            for job_dir in (p for p in jobs.iterdir() if p.is_dir()):
                orphans, _ = find_orphan_projects(job_dir)
                if any(project.containers for project in orphans):
                    return job_dir
        time.sleep(0.5)
    raise AssertionError("no trial container appeared")


def test_end_to_end_two_conditions_two_attempts(run_dir: Path) -> None:
    report = run(_spec(f"{PREFIX}e2e"), run_dir=run_dir, concurrency=2)
    assert report.complete and not report.stopped
    assert [batch.job_name for batch in report.batches] == [
        f"{PREFIX}e2e-b0001",
        f"{PREFIX}e2e-b0002",
    ]
    assert all(batch.exit_code == 0 for batch in report.batches)
    _assert_complete(run_dir)
    assert status(run_dir).by_condition["oracle"]["mean_reward_over_valid"] == 1.0
    assert _our_projects(run_dir) == []


def test_sigkill_mid_batch_then_resume(run_dir: Path) -> None:
    spec = _spec(f"{PREFIX}kill")
    run(spec, run_dir=run_dir, concurrency=2, max_batches=0)  # create the run directory only
    driver = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from cascadebench.runner import resume; resume(sys.argv[1], concurrency=2)",
            str(run_dir),
        ],
        stdin=subprocess.DEVNULL,
    )
    try:
        job_dir = _wait_for_running_trial(run_dir)
        harbor = json.loads((job_dir.parent / f"{job_dir.name}.harbor.pid.json").read_text())
        # Kill Harbor's whole process group and the runner at once: nothing gets to clean up.
        os.killpg(harbor["pgid"], signal.SIGKILL)
        driver.kill()
    finally:
        if driver.poll() is None:
            driver.kill()  # Harbor then gets its parent-death SIGINT and tears down
        driver.wait(60)
    assert driver.returncode == -signal.SIGKILL
    assert (
        json.loads((run_dir / "batches" / f"{job_dir.name}.json").read_text())["state"]
        == "launched"
    )
    orphans_before = _our_projects(run_dir)

    report = resume(run_dir, concurrency=2)
    assert report.complete
    recovered = [batch for batch in report.batches if batch.recovered]
    assert [batch.job_name for batch in recovered] == [job_dir.name]
    if orphans_before:  # the usual case: containers were running when everything was killed
        assert set(recovered[0].orphans_removed) >= set(orphans_before)
    _assert_complete(run_dir)
    kinds = [
        r["error"].split(":")[0]
        for r in read_journal(run_dir / "journal.jsonl")
        if r["type"] == "fail"
    ]
    assert kinds and set(kinds) == {"INTERRUPTED"}
    assert _our_projects(run_dir) == []


def test_graceful_stop_via_stop_event_then_resume(run_dir: Path) -> None:
    spec = _spec(f"{PREFIX}stop")
    stop = threading.Event()
    reports: list[object] = []
    worker = threading.Thread(
        target=lambda: reports.append(run(spec, run_dir=run_dir, concurrency=2, stop_event=stop))
    )
    worker.start()
    try:
        job_dir = _wait_for_running_trial(run_dir)
        stop.set()
    finally:
        stop.set()
        worker.join(300)
    assert not worker.is_alive()
    report = reports[0]
    assert report.stopped and report.stop_reason == "stop requested"  # type: ignore[attr-defined]
    manifest = json.loads((run_dir / "batches" / f"{job_dir.name}.json").read_text())
    assert manifest["state"] == "closed"
    assert manifest["outcome"]["stopped"] is True and manifest["outcome"]["killed"] is False
    assert manifest["outcome"]["exit_code"] == 130  # one SIGINT, Harbor tore down by itself
    assert _our_projects(run_dir) == []

    final = resume(run_dir, concurrency=2)
    assert final.complete
    _assert_complete(run_dir)
    assert _our_projects(run_dir) == []
