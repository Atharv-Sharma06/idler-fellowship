"""Review, real Harbor + Docker (oracle only, free): the runner alone is SIGKILLed mid-trial.

Harbor must get its one parent-death SIGINT and tear down by itself (trial
ends CANCELLED, not KILLED), the next invocation must wait for Harbor's job
lock, reconcile, re-run, and leave no Compose project, no lock held, no TMPDIR
and nothing in /tmp.  One task, one condition, concurrency 1, job names
``r1-...``; the run directory stays under ``.scratch/rev1/docker/``.
``CASCADEBENCH_TEST_JOB_PREFIX``, ``CASCADEBENCH_TEST_SCRATCH`` and
``CASCADEBENCH_TEST_TMPDIR`` override the job-name prefix, the directory of the
run directory and the runner's TMPDIR (defaults unchanged).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from cascadebench.checkpoint import read_journal
from cascadebench.harbor import (
    find_orphan_projects,
    job_is_locked,
    list_compose_projects,
    load_trials,
    sweep_job_orphans,
    wait_job_unlocked,
)
from cascadebench.runner import ConditionSpec, ExperimentSpec, resume, run

pytestmark = [pytest.mark.docker, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
SMOKE = REPO / "tasks" / "smoke" / "hello-smoke"
SCRATCH = Path(os.environ.get("CASCADEBENCH_TEST_SCRATCH") or REPO / ".scratch" / "rev1" / "docker")
PREFIX = os.environ.get("CASCADEBENCH_TEST_JOB_PREFIX") or "r1-"
RUNNER_TMPDIR = os.environ.get("CASCADEBENCH_TEST_TMPDIR") or str(
    REPO / ".scratch" / "rev1" / "tmp"
)


@pytest.fixture
def run_dir(request: pytest.FixtureRequest) -> Iterator[Path]:
    if "docker" not in (request.config.getoption("markexpr") or ""):
        pytest.skip("Docker tests run only when selected: pytest -m docker")
    path = SCRATCH / f"kill-runner-{uuid.uuid4().hex[:8]}"
    path.parent.mkdir(parents=True, exist_ok=True)
    yield path
    jobs = path / "jobs"
    if jobs.is_dir():
        for job_dir in (p for p in jobs.iterdir() if p.is_dir()):
            wait_job_unlocked(jobs, job_dir.name, timeout_s=300)
            sweep_job_orphans(job_dir)


def _projects_of(run_dir: Path) -> list[str]:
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


def test_sigkill_of_the_runner_alone_then_immediate_resume(run_dir: Path) -> None:
    spec = ExperimentSpec(
        name=f"{PREFIX}killrunner",
        tasks=(SMOKE,),
        conditions=(ConditionSpec(id="oracle", agent="oracle"),),
        attempts=1,
    )
    run(spec, run_dir=run_dir, concurrency=1, max_batches=0)
    tmp_before = {entry.name for entry in Path("/tmp").iterdir()}
    env = {**os.environ, "TMPDIR": RUNNER_TMPDIR}
    driver = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; from cascadebench.runner import resume; resume(sys.argv[1], concurrency=1)",
            str(run_dir),
        ],
        stdin=subprocess.DEVNULL,
        env=env,
    )
    job_dir = run_dir / "jobs" / f"{PREFIX}killrunner-b0001"
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if job_dir.is_dir() and any(p.containers for p in find_orphan_projects(job_dir)[0]):
                break
            time.sleep(0.3)
        else:
            pytest.fail("no trial container appeared")
        driver.send_signal(signal.SIGKILL)  # the runner only; Harbor gets pdeathsig SIGINT
    finally:
        if driver.poll() is None:
            driver.kill()
        driver.wait(60)
    pid = json.loads((job_dir.parent / f"{job_dir.name}.harbor.pid.json").read_text())["pid"]

    report = resume(run_dir, concurrency=1, orphan_wait_s=300)  # waits for Harbor's lock

    assert report.complete
    assert [b.job_name for b in report.batches if b.recovered] == [job_dir.name]
    first = load_trials(job_dir)
    assert [t.status.value for t in first] == ["CANCELLED"], "Harbor did not tear down on SIGINT"
    assert not Path(f"/proc/{pid}").exists()
    done = Counter(
        r["unit_id"] for r in read_journal(run_dir / "journal.jsonl") if r["type"] == "done"
    )
    assert len(done) == 1 and set(done.values()) == {1}
    assert _projects_of(run_dir) == []
    for job in (p for p in (run_dir / "jobs").iterdir() if p.is_dir()):
        assert not job_is_locked(run_dir / "jobs", job.name)
    assert not (run_dir / "tmp").exists() or not any((run_dir / "tmp").iterdir())
    trial_names = {
        t.trial_name for j in (run_dir / "jobs").iterdir() if j.is_dir() for t in load_trials(j)
    }
    new_in_tmp = {entry.name for entry in Path("/tmp").iterdir()} - tmp_before
    ours = sorted(
        n for n in new_in_tmp if f"{PREFIX}killrunner" in n or any(t in n for t in trial_names)
    )
    assert ours == [], f"written to /tmp: {ours}"
