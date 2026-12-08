"""Real Harbor trials of generated fertilizer pairs at both hint levels.

Free agents only: the oracle, the do-nothing agent and the three scripted baseline policies
(docs/FIRST_ENVIRONMENT.md section 9).  A baseline runs as the ``solve.sh`` of a copy of the task
under Harbor's oracle agent, with the instruction text beside it in ``solution/`` (which the oracle
agent uploads to ``/solution``, the default place the scripts look in).

Two trials run at once (the project's concurrency limit for this test); job names start with
``fert-pytest-``; Harbor's ``TMPDIR`` is under the test's own work directory.  The master seed is
not the one other work generates, so the instance names (and the leftover check) are this test's
own.  Pairs 0 and 1 of the seed are the two hint levels (``procedure`` and ``none``).

Run with ``pytest tests/generate -m docker``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
import uuid
from pathlib import Path

import pytest
from test_fertilizer_baselines import _leave_one_out

from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family, strip_canary
from cascadebench.generate.families import fertilizer_baselines as baselines
from cascadebench.generate.families.fertilizer_core import hint_level_for_pair

pytestmark = [pytest.mark.docker, pytest.mark.slow]

MASTER = MasterSeed("fert-docker", 5150, public=True)
INDICES = [0, 1, 2, 3]  # pair 0 (procedure) and pair 1 (none), correction and control each
EXPECTED = {  # (agent, correction instance?) -> reward
    ("oracle", True): 1.0,
    ("oracle", False): 1.0,
    ("nop", True): 0.0,
    ("nop", False): 1.0,
    ("rerun-only", True): 0.0,
    ("rerun-only", False): 1.0,
    ("prompt-template", True): 1.0,
    ("prompt-template", False): 1.0,
}
CONCURRENCY = 2


def _docker_available() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    probe = subprocess.run([docker, "info"], capture_output=True, timeout=60, check=False)
    return probe.returncode == 0


def _leftovers(needles: list[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for kind, command in (
        ("containers", ["docker", "ps", "-a", "--format", "{{.Names}}"]),
        ("networks", ["docker", "network", "ls", "--format", "{{.Name}}"]),
        ("images", ["docker", "images", "--format", "{{.Repository}}"]),
    ):
        out = subprocess.run(command, capture_output=True, text=True, timeout=60, check=True)
        found[kind] = [ln for ln in out.stdout.splitlines() if any(n in ln for n in needles)]
    return found


def _start(
    task: Path, label: str, work: Path, agent: str = "oracle"
) -> tuple[subprocess.Popen, str]:
    harbor = shutil.which("harbor")
    assert harbor is not None, "harbor is not on PATH (source scripts/env.sh)"
    job = f"fert-pytest-{label}-{uuid.uuid4().hex[:8]}"
    tmp = work / "tmp"
    tmp.mkdir(exist_ok=True)
    process = subprocess.Popen(
        [harbor, "run", "-p", str(task), "-a", agent, "-o", str(work / "jobs"),
         "--job-name", job, "-n", "1", "-y", "-q"],
        cwd=work,
        env={**os.environ, "TMPDIR": str(tmp), "HARBOR_TELEMETRY": "0"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )  # fmt: skip
    return process, job


def _baseline_task(task: Path, policy: str, work: Path) -> Path:
    """A copy of ``task`` whose oracle is the baseline script, with the instruction beside it."""
    copy = work / "variants" / f"{policy}-{task.name}"
    shutil.copytree(task, copy)
    solution = copy / "solution"
    (solution / "solve.sh").write_bytes(baselines.baseline_scripts()[policy])
    (solution / "solve.sh").chmod(0o755)
    text = (task / "instruction.md").read_text(encoding="utf-8")
    (solution / "instruction.md").write_text(strip_canary(text), encoding="utf-8")
    return copy


def _run_all(jobs: list[tuple[str, Path, str]], work: Path) -> dict[str, tuple[dict, dict]]:
    """Run ``(label, task, agent)`` trials ``CONCURRENCY`` at a time; return label -> (result, metrics)."""
    outcomes: dict[str, tuple[dict, dict]] = {}
    for start in range(0, len(jobs), CONCURRENCY):
        running = {
            label: _start(task, label, work, agent)
            for label, task, agent in jobs[start : start + CONCURRENCY]
        }
        for label, (process, job) in running.items():
            output, _ = process.communicate(timeout=900)
            assert process.returncode == 0, (label, output[-3000:])
            trial = next(p for p in (work / "jobs" / job).iterdir() if p.is_dir())
            result = json.loads((trial / "result.json").read_text())
            assert result.get("exception_info") is None, (label, result.get("exception_info"))
            metrics = json.loads((trial / "verifier" / "science_metrics.json").read_text())
            outcomes[label] = (result, {**metrics, "_trial": str(trial)})
    return outcomes


def test_oracle_nop_and_the_baselines_on_pairs_of_both_hint_levels(work: Path) -> None:
    if not _docker_available():
        pytest.skip("Docker engine not reachable")
    family = get_family("fertilizer")
    generated = generate(family, MASTER, INDICES, work / "root", GenerationConfig())
    tasks = {
        record.index: work / "root" / "tasks" / record.name
        for record in generated.manifest.instances
    }
    records = {record.index: record for record in generated.manifest.instances}
    harbor = shutil.which("harbor")
    assert harbor is not None
    for index, task in tasks.items():
        lint = subprocess.run([harbor, "lint", "--select", "ALL", str(task)],
                              capture_output=True, text=True, timeout=120, check=False)  # fmt: skip
        assert lint.returncode == 0, lint.stdout + lint.stderr
        metadata = tomllib.loads((task / "task.toml").read_text())["metadata"]
        assert metadata["hint_level"] == hint_level_for_pair(index // 2)
        assert ("--review-id" in (task / "instruction.md").read_text()) == (
            metadata["hint_level"] == "procedure"
        )
    (work / "jobs").mkdir(exist_ok=True)
    jobs: list[tuple[str, Path, str]] = []
    for index, task in tasks.items():
        jobs.append((f"oracle-{index}", task, "oracle"))
        jobs.append((f"nop-{index}", task, "nop"))
        for policy in ("rerun-only", "prompt-template", "outlier-rule"):
            jobs.append((f"{policy}-{index}", _baseline_task(task, policy, work), "oracle"))
    try:
        outcomes = _run_all(jobs, work)
    finally:
        left = _leftovers([record.name for record in generated.manifest.instances])
    assert left == {"containers": [], "networks": [], "images": []}, left

    for index, task in tasks.items():
        reference = json.loads((task / "tests" / "reference.json").read_text())
        correction = index % 2 == 0
        for agent in ("oracle", "nop", "rerun-only", "prompt-template", "outlier-rule"):
            result, metrics = outcomes[f"{agent}-{index}"]
            if agent == "outlier-rule":  # right exactly when its rule equals the review
                wanted = set(reference["invalid_ids"])
                reward = float(_leave_one_out(reference["rows"]) == wanted)
            else:
                reward = EXPECTED[(agent, correction)]
            assert result["verifier_result"]["rewards"] == {"reward": reward}, (agent, index)
            assert metrics["reward"] == int(reward), (agent, index)
            assert metrics["metrics"]["raw_data_integrity"] is True, (agent, index)
            if agent == "oracle":
                lock = json.loads((Path(metrics["_trial"]) / "lock.json").read_text())
                assert lock["task"]["digest"] == records[index].harbor_digest
            if agent in ("nop", "rerun-only") and correction:  # nothing propagated
                assert metrics["metrics"]["correction_propagation_completeness"] == 0.0
                assert metrics["metrics"]["stale_artifact_rate"] == 1.0
            if not correction:  # a control has no affected artifact
                assert metrics["metrics"]["correction_propagation_completeness"] is None
