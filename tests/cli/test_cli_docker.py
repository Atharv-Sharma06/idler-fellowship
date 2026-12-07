"""``cb run``, ``cb status`` and ``cb analyze`` end to end with real Harbor (oracle and nop; free).

Tiny on purpose: one task (hello-smoke), two conditions, one attempt, concurrency 2,
job names starting with ``cli-``.  The run directory stays under
``.scratch/cli/pytest/`` for inspection.  Runs only when selected: ``pytest -m docker``.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from cli_helpers import REPO, SMOKE

from cascadebench.harbor import find_orphan_projects, sweep_job_orphans, wait_job_unlocked

pytestmark = [pytest.mark.docker, pytest.mark.slow]

SCRATCH = REPO / ".scratch" / "cli" / "pytest"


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
def run_dir() -> Iterator[Path]:
    path = SCRATCH / f"run-{uuid.uuid4().hex[:8]}"
    path.parent.mkdir(parents=True, exist_ok=True)
    yield path
    jobs = path / "jobs"
    if jobs.is_dir():
        for job_dir in (p for p in jobs.iterdir() if p.is_dir()):
            wait_job_unlocked(jobs, job_dir.name, timeout_s=300)
            sweep_job_orphans(job_dir)


def test_run_status_analyze(cli, run_dir: Path, tmp_path: Path) -> None:
    spec = tmp_path / "tiny.toml"
    spec.write_text(
        f'name = "cli-pt-{run_dir.name[4:]}"\ntasks = ["{SMOKE}"]\nattempts = 1\n'
        '[[conditions]]\nid = "oracle"\nagent = "oracle"\n'
        '[[conditions]]\nid = "nop"\nagent = "nop"\n',
        encoding="utf-8",
    )
    result = cli("run", str(spec), "--concurrency", "2", "--run-dir", str(run_dir))
    assert result.exit_code == 0, result.output
    assert "complete: every unit has its accepted result" in result.output

    status = cli("status", str(run_dir), "--json")
    data = json.loads(status.output)
    assert data["complete"] is True and data["n_units"] == 2
    assert data["by_condition"]["oracle"]["mean_reward_over_valid"] == 1.0
    assert data["by_condition"]["nop"]["mean_reward_over_valid"] == 0.0

    analysis = cli("analyze", str(run_dir), "--pair", "oracle:nop")
    assert analysis.exit_code == 0, analysis.output
    report = json.loads((run_dir / "analysis.json").read_text())["report"]
    assert {c["condition"]: c["mean"] for c in report["conditions"]} == {"oracle": 1.0, "nop": 0.0}

    # Nothing of this run is left on the engine.
    for job_dir in (p for p in (run_dir / "jobs").iterdir() if p.is_dir()):
        orphans, _ = find_orphan_projects(job_dir)
        assert orphans == []
    # A second invocation finds nothing to do.
    again = cli("resume", str(run_dir), "--concurrency", "2")
    assert again.exit_code == 0, again.output
