"""One tiny end-to-end sweep through real Harbor and Docker: one oracle trial of the smoke task.

Kept to a single trial (about 15 s). Deselect with ``-m "not docker"``.
"""

from __future__ import annotations

import json
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest

from cascadebench.profiling.recommend import GIB, RecommendationCriteria
from cascadebench.profiling.report import write_sweep_report
from cascadebench.profiling.sweep import SweepConfig, run_sweep

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE_TASK = REPO_ROOT / "tasks" / "smoke" / "hello-smoke"

pytestmark = [pytest.mark.docker, pytest.mark.slow]


def _docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return (
            subprocess.run(
                ["docker", "info"], capture_output=True, timeout=30, check=False
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.mark.skipif(not _docker_ready(), reason="Docker engine not reachable")
@pytest.mark.parametrize("backend", ["cli"])
def test_one_trial_sweep_end_to_end(backend: str) -> None:
    # Results (and Harbor's TMPDIR) go under .scratch/prof, never into the shared /tmp tmpfs.
    sweep_id = "pytest-" + secrets.token_hex(4)
    results = REPO_ROOT / ".scratch" / "prof" / "pytest" / sweep_id
    config = SweepConfig(
        task_paths=(SMOKE_TASK,),
        results_dir=results,
        agent="oracle",
        levels=(1,),
        trials_per_level=1,
        repeats=1,
        sweep_id=sweep_id,
        job_prefix="pf-pytest",
        sample_interval_s=0.5,
        docker_interval_s=2.0,
        docker_info_interval_s=None,
        gpu_interval_s=None,
        job_timeout_s=300.0,
        cooldown_s=0.0,
        backend=backend,
        representative=False,
        note="pytest functional check",
    )
    # Generous resource gates: other work on the machine must not fail a functional test.
    criteria = RecommendationCriteria(
        vm_memory_bytes=64 * GIB,
        memory_headroom_bytes=0,
        max_swap_growth_bytes=8 * GIB,
        baseline_level=1,
    )
    result = run_sweep(config, criteria, write_report=write_sweep_report, log=lambda message: None)

    (run,) = result.runs
    assert run.backend == backend
    assert (run.n_planned, run.n_results, run.n_correct) == (1, 1, 1), run.error
    assert (run.n_infra_errors, run.n_timeouts, run.n_wrong_rewards) == (0, 0, 0)
    assert run.leftover_projects == []
    assert run.throughput_per_min > 0
    assert run.phase_values["agent_execution"] and run.phase_values["verifier"]
    assert run.resource("host.cpu_percent", "n") >= 1
    assert run.resource("host.mem_used_bytes", "max") > 0
    samples = [
        json.loads(line)
        for line in (results / "samples" / f"{run.job_name}.jsonl").read_text().splitlines()
    ]
    assert any(s["source"] == "docker" and "containers" in s for s in samples)
    assert result.recommendation.level == 1
    assert "NON-REPRESENTATIVE" in (results / "summary.md").read_text()
