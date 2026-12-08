"""End-to-end with real Harbor and Docker: the route, outcome and diagnostic fields of a run.

Oracle and nop only (free, route ``free``), concurrency 2, job names prefixed ``rt3-`` (override with
``CASCADEBENCH_TEST_JOB_PREFIX``), run directories under ``.scratch/runner/pytest/`` (override with
``CASCADEBENCH_TEST_SCRATCH``).  Run with ``pytest -m docker``.  The local-model run is not a test:
it needs the GPU (``.scratch/rt3/e2e_local.py``).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import uuid
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_runner_docker import _docker_available, _our_projects, _wait_for_running_trial

from cascadebench.checkpoint import read_journal, replay_journal
from cascadebench.harbor import sweep_job_orphans, wait_job_unlocked
from cascadebench.runner import ConditionSpec, ExperimentSpec, RetryPolicy, resume, run, status

pytestmark = [pytest.mark.docker, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
SMOKE = REPO / "tasks" / "smoke" / "hello-smoke"
SCRATCH = Path(
    os.environ.get("CASCADEBENCH_TEST_SCRATCH") or REPO / ".scratch" / "runner" / "pytest"
)
PREFIX = os.environ.get("CASCADEBENCH_TEST_JOB_PREFIX") or "rt3-"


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
        retry=RetryPolicy(max_attempts=2),
    )


def _rows(run_dir: Path) -> list[dict]:
    return [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]


def _assert_complete_with_route_fields(run_dir: Path) -> None:
    rows = _rows(run_dir)
    assert len(rows) == 4 and len({r["unit_id"] for r in rows}) == 4
    done = Counter(
        r["unit_id"] for r in read_journal(run_dir / "journal.jsonl") if r["type"] == "done"
    )
    assert len(done) == 4 and set(done.values()) == {1}  # exactly one accepted result per unit
    assert replay_journal(run_dir / "journal.jsonl").all_done
    for row in rows:
        assert row["status"] == "VALID" and row["valid"] and not row["final_failure"]
        assert row["route"] == "free" and row["model_kind"] is None and row["model"] is None
        assert row["outcome_class"] == "agent" and row["outcome_key"] == "agent.verified"
        assert row["infra_failures"] == 0 and row["trial_attempts"] >= 1
        assert row["science_file"] == "not-applicable" and row["science_metrics"] is None
        # the whitelisted [metadata] factors of the smoke task; it declares no role
        assert row["task_metadata"] == {"category": "smoke", "difficulty": "easy"}
        assert row["role"] is None
        assert row["reward"] == (1.0 if row["condition"] == "oracle" else 0.0)
        assert row["duration_s"] > 0 and row["verifier_s"] is not None
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["routes"]["oracle"] == {
        "route": "free",
        "model": None,
        "model_kind": None,
        "base_url": None,
    }
    assert manifest["local_models"] == {} and manifest["tasks"][0]["network_isolated"] is False
    batch = json.loads(next((run_dir / "batches").glob("*.json")).read_text())
    assert batch["routes"]["nop"]["route"] == "free" and batch["local_models"] == {}


def test_a_run_records_route_outcome_and_diagnostic_fields(run_dir: Path) -> None:
    report = run(_spec(f"{PREFIX}fields"), run_dir=run_dir, concurrency=2)
    assert report.complete and not report.stopped
    _assert_complete_with_route_fields(run_dir)
    current = status(run_dir)
    assert current.by_condition["oracle"]["route"] == "free"
    assert current.by_condition["oracle"]["unresolved_infra"] == 0
    assert _our_projects(run_dir) == []


def test_sigkill_mid_batch_then_resume_keeps_one_result_per_unit(run_dir: Path) -> None:
    spec = _spec(f"{PREFIX}kill")
    run(spec, run_dir=run_dir, concurrency=2, max_batches=0)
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
        os.killpg(harbor["pgid"], signal.SIGKILL)  # Harbor's group and the runner, at once
        driver.kill()
    finally:
        if driver.poll() is None:
            driver.kill()
        driver.wait(60)
    assert driver.returncode == -signal.SIGKILL
    final = resume(run_dir, concurrency=2)
    assert final.complete
    _assert_complete_with_route_fields(run_dir)
    kinds = [
        r["error"].split(":")[0]
        for r in read_journal(run_dir / "journal.jsonl")
        if r["type"] == "fail"
    ]
    assert kinds and set(kinds) == {"INTERRUPTED"}  # an interruption, not an infrastructure failure
    assert _our_projects(run_dir) == []
