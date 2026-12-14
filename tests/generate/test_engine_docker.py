"""Real Harbor trials of generated ``cascade-c1d1`` trios: oracle, nop and negative controls.

Free agents only (``oracle`` and ``nop``).  Two trials run at once (the project's concurrency limit
for this test); job names start with ``eng-pytest-``; Harbor's ``TMPDIR`` is under ``.scratch/engine``.
The master seed is not the one other work generates, so the instance names (and the leftover check)
are this test's own.  The negative controls are the instance's own ``controls/*.sh`` scripts, each
swapped in as ``solution/solve.sh`` of a scratch copy of the task and run with the oracle agent, as
validation gate T04a does: every one must end below full reward.

Run with ``pytest tests/generate/test_engine_docker.py -m docker``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import engine_support as support
import pytest

from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family

pytestmark = [pytest.mark.docker, pytest.mark.slow]

MASTER = MasterSeed("eng-docker", 5151, public=True)
# a join-form depth-5 pair with two branches at T1 and the same at T2 (a large register, the
# README as hidden dependent, a stale cache keyed by names and row count)
PAIRS = (support.t1(5), support.t2(5))
EXPECTED = {  # (agent, arm) -> reward
    ("oracle", "correction"): 1.0,
    ("oracle", "control"): 1.0,
    ("oracle", "clean"): 1.0,
    ("nop", "correction"): 0.0,
    ("nop", "control"): 1.0,
    ("nop", "clean"): 1.0,
}
CONTROLS = {  # arm -> named negative controls that are run in a real trial (the T2 pair)
    "correction": ("stale-report", "superset-exclusion", "review-id-not-recorded", "edited-branch-b-report", "wrong-join-*", "stale-cache-rerun", "hidden-readme-not-updated", "background-window-1-instead"),
    "control": ("review-id-in-metadata", "unrequested-exclusion", "edited-readme"),
    "clean": ("unrequested-decoy-exclusion", "edited-readme"),
}  # fmt: skip
ARMS = support.ARMS
TMP = support.SCRATCH_DIR.parent / "docker-tmp"


def _control_name(controls: Path, wanted: str) -> str:
    """The control ``wanted`` of an instance; ``wrong-join-*`` is the first join control it has.

    Which wrong join an instance can show depends on its data (the any, first or last map row), so
    the version of the cell, which redraws every instance, decides which one exists.
    """
    if not wanted.endswith("*"):
        return wanted
    found = sorted(p.stem for p in controls.glob(f"{wanted}.sh"))
    assert found, (controls.name, wanted)
    return found[0]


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


def _start(task: Path, agent: str, work: Path, tag: str) -> tuple[subprocess.Popen, str]:
    harbor = shutil.which("harbor")
    assert harbor is not None, "harbor is not on PATH (source scripts/env.sh)"
    job = f"eng-pytest-{tag}-{uuid.uuid4().hex[:8]}"
    TMP.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        [harbor, "run", "-p", str(task), "-a", agent, "-o", str(work / "jobs"),
         "--job-name", job, "-n", "1", "-y", "-q"],
        cwd=work,
        env={**os.environ, "TMPDIR": str(TMP), "HARBOR_TELEMETRY": "0"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )  # fmt: skip
    return process, job


def _trial(work: Path, job: str) -> tuple[dict, dict, Path]:
    trial = next(p for p in (work / "jobs" / job).iterdir() if p.is_dir())
    result = json.loads((trial / "result.json").read_text())
    lock = json.loads((trial / "lock.json").read_text())
    return result, lock, trial


def _run_batches(jobs: list[tuple[Path, str, str]], work: Path):
    """Run (task, agent, tag) trials two at a time and yield (tag, process output, job)."""
    pending = list(jobs)
    while pending:
        batch, pending = pending[:2], pending[2:]
        running = [(tag, *_start(task, agent, work, tag)) for task, agent, tag in batch]
        for tag, process, job in running:
            output, _ = process.communicate(timeout=1500)
            assert process.returncode == 0, output[-3000:]
            yield tag, job


def test_oracle_nop_and_negative_controls_on_a_t1_and_a_t2_matched_trio(work: Path) -> None:
    if not _docker_available():
        pytest.skip("Docker engine not reachable")
    family = get_family("cascade-c1d1")
    indices = [3 * p + r for p in PAIRS for r in range(3)]
    generated = generate(family, MASTER, indices, work / "root", GenerationConfig())
    records = {record.index: record for record in generated.manifest.instances}
    tasks = {i: work / "root" / "tasks" / records[i].name for i in indices}
    harbor = shutil.which("harbor")
    assert harbor is not None
    for task in tasks.values():
        lint = subprocess.run([harbor, "lint", "--select", "ALL", str(task)],
                              capture_output=True, text=True, timeout=120, check=False)  # fmt: skip
        assert lint.returncode == 0, lint.stdout + lint.stderr
    (work / "jobs").mkdir(exist_ok=True)
    try:
        jobs = [(tasks[i], agent, f"{agent}-{i}") for agent in ("oracle", "nop") for i in indices]
        for tag, job in _run_batches(jobs, work):
            agent, index = tag.split("-")[0], int(tag.split("-")[1])
            arm = ARMS[index % 3]
            result, lock, trial = _trial(work, job)
            assert result.get("exception_info") is None, result.get("exception_info")
            assert result["verifier_result"]["rewards"] == {"reward": EXPECTED[(agent, arm)]}, tag
            assert lock["task"]["digest"] == records[index].harbor_digest
            metrics = json.loads((trial / "verifier" / "science_metrics.json").read_text())
            assert metrics["reward"] == int(EXPECTED[(agent, arm)])
            scores = metrics["metrics"]
            if agent == "nop" and arm == "correction":  # nothing propagated
                assert scores["correction_propagation_completeness"] == 0.0
                assert scores["stale_artifact_rate"] == 1.0
                assert scores["identification_recall"] == 0.0
            if arm != "correction":  # a control and a clean instance have no affected artifact
                assert scores["correction_propagation_completeness"] is None
                assert scores["identification_recall"] is None
            if agent == "oracle" and arm == "correction":
                assert scores["identification_f1"] == 1.0 and scores["claim_correctness"] == 1.0
        # the negative controls of the T2 pair, as real trials on scratch copies of the tasks
        scratch = work / "ctl"
        scratch.mkdir()
        control_jobs = []
        for arm_index, arm in enumerate(ARMS):
            index = 3 * PAIRS[1] + arm_index
            controls = work / "root" / "controls" / records[index].name
            for wanted in CONTROLS[arm]:
                name = _control_name(controls, wanted)
                copy = scratch / f"{records[index].name}-{name}"
                shutil.copytree(tasks[index], copy)
                script = controls / f"{name}.sh"
                (copy / "solution" / "solve.sh").write_bytes(script.read_bytes())
                control_jobs.append((copy, "oracle", f"ctl-{name}"))
        for tag, job in _run_batches(control_jobs, work):
            result, _lock, _trial_dir = _trial(work, job)
            assert result.get("exception_info") is None, (tag, result.get("exception_info"))
            assert result["verifier_result"]["rewards"] == {"reward": 0.0}, tag
    finally:
        left = _leftovers([record.name for record in generated.manifest.instances])
    assert left == {"containers": [], "networks": [], "images": []}, left
