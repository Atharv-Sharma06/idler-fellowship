"""Real Harbor trials of generated pipeline pairs: oracle and nop on two correction/control pairs.

Free agents only.  Two trials run at once (the project's concurrency limit for this test); job names
start with ``pipe-pytest-``; Harbor's ``TMPDIR`` is under ``.scratch/pipe``.  The master seed is not
the one other work generates, so the instance names (and the leftover check) are this test's own.

Run with ``pytest tests/generate/test_pipeline_docker.py -m docker``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
import test_pipeline_support as support

from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family

pytestmark = [pytest.mark.docker, pytest.mark.slow]

MASTER = MasterSeed("pipe-docker", 5150, public=True)
PAIRS = (2, 5)  # a range-form depth-5 pair with one branch, a join-form depth-5 pair with two
EXPECTED = {  # (agent, correction instance?) -> reward
    ("oracle", True): 1.0,
    ("oracle", False): 1.0,
    ("nop", True): 0.0,
    ("nop", False): 1.0,
}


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


def _start(task: Path, agent: str, work: Path) -> tuple[subprocess.Popen, str]:
    harbor = shutil.which("harbor")
    assert harbor is not None, "harbor is not on PATH (source scripts/env.sh)"
    job = f"pipe-pytest-{agent}-{uuid.uuid4().hex[:8]}"
    tmp = support.SCRATCH_DIR / "docker-tmp"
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


def test_oracle_and_nop_on_two_matched_pairs(work: Path) -> None:
    if not _docker_available():
        pytest.skip("Docker engine not reachable")
    family = get_family("pipeline")
    indices = [i for pair in PAIRS for i in (2 * pair, 2 * pair + 1)]
    generated = generate(family, MASTER, indices, work / "root", GenerationConfig())
    records = {record.index: record for record in generated.manifest.instances}
    tasks = {index: work / "root" / "tasks" / records[index].name for index in indices}
    harbor = shutil.which("harbor")
    assert harbor is not None
    for task in tasks.values():
        lint = subprocess.run([harbor, "lint", "--select", "ALL", str(task)],
                              capture_output=True, text=True, timeout=120, check=False)  # fmt: skip
        assert lint.returncode == 0, lint.stdout + lint.stderr
    (work / "jobs").mkdir(exist_ok=True)
    try:
        for agent in ("oracle", "nop"):
            pending = list(tasks.items())
            while pending:  # two trials at a time
                batch, pending = pending[:2], pending[2:]
                running = {index: _start(task, agent, work) for index, task in batch}
                for index, (process, job) in running.items():
                    output, _ = process.communicate(timeout=1500)
                    assert process.returncode == 0, output[-3000:]
                    trial = next(p for p in (work / "jobs" / job).iterdir() if p.is_dir())
                    result = json.loads((trial / "result.json").read_text())
                    lock = json.loads((trial / "lock.json").read_text())
                    assert result.get("exception_info") is None, result.get("exception_info")
                    reward = EXPECTED[(agent, index % 2 == 0)]
                    assert result["verifier_result"]["rewards"] == {"reward": reward}, (
                        agent,
                        index,
                    )
                    assert lock["task"]["digest"] == records[index].harbor_digest
                    metrics = json.loads((trial / "verifier" / "science_metrics.json").read_text())
                    assert metrics["reward"] == int(reward)
                    scores = metrics["metrics"]
                    if agent == "nop" and index % 2 == 0:  # nothing propagated
                        assert scores["correction_propagation_completeness"] == 0.0
                        assert scores["stale_artifact_rate"] == 1.0
                        assert scores["identification_recall"] == 0.0
                    if index % 2 == 1:  # a control has no affected artifact
                        assert scores["correction_propagation_completeness"] is None
                        assert scores["identification_recall"] is None
                    if agent == "oracle" and index % 2 == 0:
                        assert scores["identification_f1"] == 1.0
                        assert scores["claim_correctness"] == 1.0
    finally:
        left = _leftovers([record.name for record in generated.manifest.instances])
    assert left == {"containers": [], "networks": [], "images": []}, left
