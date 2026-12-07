"""Real Harbor trials of a generated toy instance: oracle scores 1, nop scores 0.

Free agents only (``oracle`` and ``nop``); one trial each, one at a time.  Job
names start with ``gn-``; Harbor's ``TMPDIR`` and working directory are under
``.scratch/gen``.  Harbor removes the trial images itself (``--delete`` is its
default); the test checks that no container, network or image of this
instance is left behind.

Run with ``pytest tests/generate -m docker``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest

from cascadebench.generate import MasterSeed, generate
from cascadebench.generate.families.example_toy import ExampleToyFamily

pytestmark = [pytest.mark.docker, pytest.mark.slow]

INDEX = 3  # not one of the instances the manual toy run uses


def _docker_available() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    probe = subprocess.run([docker, "info"], capture_output=True, timeout=60, check=False)
    return probe.returncode == 0


def _leftovers(needle: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for kind, command in (
        ("containers", ["docker", "ps", "-a", "--format", "{{.Names}}"]),
        ("networks", ["docker", "network", "ls", "--format", "{{.Name}}"]),
        ("images", ["docker", "images", "--format", "{{.Repository}}"]),
    ):
        out = subprocess.run(command, capture_output=True, text=True, timeout=60, check=True)
        found[kind] = [line for line in out.stdout.splitlines() if needle in line]
    return found


def _trial(task: Path, agent: str, work: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    harbor = shutil.which("harbor")
    assert harbor is not None, "harbor is not on PATH (source scripts/env.sh)"
    job = f"gn-pytest-{agent}-{uuid.uuid4().hex[:8]}"
    cwd = work / "cwd"
    tmp = work / "tmp"
    cwd.mkdir(exist_ok=True)
    tmp.mkdir(exist_ok=True)
    completed = subprocess.run(
        [harbor, "run", "-p", str(task), "-a", agent, "-o", str(work / "jobs"),
         "--job-name", job, "-n", "1", "-y", "-q"],
        cwd=cwd,
        env={**os.environ, "TMPDIR": str(tmp), "HARBOR_TELEMETRY": "0"},
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )  # fmt: skip
    assert completed.returncode == 0, completed.stdout[-3000:] + completed.stderr[-3000:]
    trials = [p for p in (work / "jobs" / job).iterdir() if p.is_dir()]
    assert len(trials) == 1, trials
    result = json.loads((trials[0] / "result.json").read_text())
    lock = json.loads((trials[0] / "lock.json").read_text())
    return result, lock


def test_oracle_scores_one_and_nop_scores_zero(work: Path, seed: MasterSeed) -> None:
    if not _docker_available():
        pytest.skip("Docker engine not reachable")
    generated = generate(ExampleToyFamily(), seed, [INDEX], work / "root")
    task = generated.outcomes[0].task_dir
    record = generated.manifest.instances[0]
    harbor = shutil.which("harbor")
    assert harbor is not None
    lint = subprocess.run([harbor, "lint", str(task)], capture_output=True, text=True,
                          timeout=120, check=False)  # fmt: skip
    assert lint.returncode == 0, lint.stdout + lint.stderr
    try:
        for agent, reward in (("oracle", 1.0), ("nop", 0.0)):
            result, lock = _trial(task, agent, work)
            assert result.get("exception_info") is None, result.get("exception_info")
            assert result["verifier_result"]["rewards"] == {"reward": reward}
            assert lock["task"]["digest"] == record.harbor_digest
    finally:
        left = _leftovers(record.name)
    assert left == {"containers": [], "networks": [], "images": []}, left
