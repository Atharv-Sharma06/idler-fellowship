"""Real Harbor and Docker, oracle agent only: an agent that damages its own artifact tree (finding H1).

Four scratch tasks are built from the smoke task into a temporary directory.  Each declares the
directory ``/app/ws`` as its artifact; the reference solution (what Harbor's oracle agent runs, as
the task's non-root user) leaves a readable tree (the control), a file with mode 000, a directory
with mode 000, and a chain of 120 directories of 40 characters (a path far beyond PATH_MAX).
Harbor copies the tree to the host without complaint and then raises while it packs that copy for
the verifier container, so the trial has no reward.  The runner must score each damaged trial as a
failed trial of the agent (reward 0, flagged, never retried), not as infrastructure.

Free (oracle only), concurrency 2, job names prefixed ``rt3-`` (override with
``CASCADEBENCH_TEST_JOB_PREFIX``), run directories under ``.scratch/runner/pytest/`` (override with
``CASCADEBENCH_TEST_SCRATCH``).  Run with ``pytest -m docker``.
"""

from __future__ import annotations

import json
import os
import shutil
import textwrap
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_runner_docker import _docker_available, _our_projects

from cascadebench.checkpoint import read_journal, replay_journal
from cascadebench.harbor import sweep_job_orphans, wait_job_unlocked
from cascadebench.runner import ConditionSpec, ExperimentSpec, run

pytestmark = [pytest.mark.docker, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
SMOKE = REPO / "tasks" / "smoke" / "hello-smoke"
SCRATCH = Path(
    os.environ.get("CASCADEBENCH_TEST_SCRATCH") or REPO / ".scratch" / "runner" / "pytest"
)
PREFIX = os.environ.get("CASCADEBENCH_TEST_JOB_PREFIX") or "rt3-"

SOLUTIONS = {
    "art-ok": "",
    "art-chmod000": "echo secret > /app/ws/secret.txt\nchmod 000 /app/ws/secret.txt\n",
    "art-chmod000d": (
        "mkdir /app/ws/locked\necho secret > /app/ws/locked/inside.txt\nchmod 000 /app/ws/locked\n"
    ),
    "art-longpath": textwrap.dedent(
        """\
        cd /app/ws
        name=$(printf 'd%.0s' $(seq 40))
        for i in $(seq 120); do mkdir "$name"; cd "$name"; done
        echo deep > file.txt
        """
    ),
}
TEST_SH = """#!/bin/bash
set -u
reward=0
if [ -f /app/ws/ok.txt ] && [ "$(cat /app/ws/ok.txt)" = "ok" ]; then reward=1; fi
echo "$reward" > /logs/verifier/reward.txt
"""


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


def build_tasks(root: Path) -> list[Path]:
    paths = []
    for name, body in SOLUTIONS.items():
        target = root / name
        shutil.copytree(SMOKE, target, ignore=shutil.ignore_patterns(".gitignore", "__pycache__"))
        (target / "tests" / "expected_hello.txt").unlink(missing_ok=True)
        task = (target / "task.toml").read_text()
        task = task.replace('artifacts = ["/app/hello.txt"]', 'artifacts = ["/app/ws"]')
        task = task.replace("cascadebench/hello-smoke", f"cascadebench/{name}")
        (target / "task.toml").write_text(task)
        solve = "#!/bin/bash\nset -euo pipefail\nmkdir -p /app/ws\nprintf 'ok' > /app/ws/ok.txt\n"
        (target / "solution" / "solve.sh").write_text(solve + body)
        (target / "solution" / "solve.sh").chmod(0o755)
        (target / "tests" / "test.sh").write_text(TEST_SH)
        (target / "tests" / "test.sh").chmod(0o755)
        (target / "instruction.md").write_text("Write the word ok to /app/ws/ok.txt.\n")
        paths.append(target)
    return paths


def test_an_agent_that_damages_its_artifact_tree_gets_a_failed_trial_not_an_infrastructure_error(
    run_dir: Path, tmp_path: Path
) -> None:
    spec = ExperimentSpec(
        name=f"{PREFIX}artifacts",
        tasks=tuple(build_tasks(tmp_path / "tasks")),
        conditions=(ConditionSpec(id="oracle", agent="oracle"),),
        attempts=1,
        batch_size=4,
    )  # the default retry policy: three attempts for an infrastructure failure
    report = run(spec, run_dir=run_dir, concurrency=2)
    assert report.complete and not report.stopped
    rows = {
        r["task_id"]: r
        for r in map(json.loads, (run_dir / "results.jsonl").read_text().splitlines())
    }
    control = rows["art-ok"]
    assert control["status"] == "VALID" and control["reward"] == 1.0
    assert control["artifact_collection_failed"] is False
    for name in ("art-chmod000", "art-chmod000d", "art-longpath"):
        row = rows[name]
        assert row["status"] == "ARTIFACT_COLLECTION_FAILED", (name, row["status"])
        assert row["outcome_key"] == "agent.artifact_collection" and row["outcome_class"] == "agent"
        assert row["reward"] == 0.0 and row["reward_source"] == "runner" and row["valid"] is True
        assert row["artifact_collection_failed"] is True and row["final_failure"] is False
        assert row["trial_attempts"] == 1 and row["infra_failures"] == 0  # never retried
        assert "[Errno" in row["artifact_collection_error"]
    assert "[Errno 13]" in rows["art-chmod000"]["artifact_collection_error"]
    assert "[Errno 13]" in rows["art-chmod000d"]["artifact_collection_error"]
    assert "[Errno 36]" in rows["art-longpath"]["artifact_collection_error"]
    state = replay_journal(run_dir / "journal.jsonl")
    assert state.all_done
    fails = [r for r in read_journal(run_dir / "journal.jsonl") if r["type"] == "fail"]
    assert fails == []  # not one retry, not one interruption
    assert _our_projects(run_dir) == []
