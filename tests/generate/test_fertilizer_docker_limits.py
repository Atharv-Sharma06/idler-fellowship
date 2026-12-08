"""Finding H2 of the final review (FIXED in the framework): limits on processes and file size.

The isolation overlay (``environment/docker-compose.yaml``) is the framework's constant
``_ISOLATED_COMPOSE``, which no family can change.  Until 2026-12-08 it only removed the network;
it now also bounds the agent container (see docs/reviews/fertilizer_environment_review.md 11.3).
This test proves the framework's text on copies of a generated task, through real Harbor trials of
the oracle agent:

* a legitimate oracle run is unaffected (reward 1, the limits visible in the container's cgroup);
* a 1 GiB sparse file is refused (``File size limit exceeded``) and leaves nothing in the trial
  directory on the host (with the former network-only overlay the same trial left 1.1 GiB there);
* a fork loop stops at the process limit and the trial still ends with its reward.

Free agents only; two trials at a time; job names start with ``fert-pytest-h2-``.
Run with ``pytest tests/generate -m docker``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family
from cascadebench.generate._pure import _ISOLATED_COMPOSE

pytestmark = [pytest.mark.docker, pytest.mark.slow]

MASTER = MasterSeed("fert-docker-h2", 5151, public=True)
#: The framework's overlay: the network is removed, and ``memswap_limit`` equals the 1024 MB of
#: every task's ``task.toml``, so the container cannot swap.
OVERLAY = _ISOLATED_COMPOSE.decode("ascii")
PROBE = (
    'echo "limits: pids.max=$(cat /sys/fs/cgroup/pids.max) memory.max=$(cat /sys/fs/cgroup/memory.max)'
    ' swap.max=$(cat /sys/fs/cgroup/memory.swap.max) nofile=$(ulimit -n) fsize=$(ulimit -f)"'
)
SPARSE = 'truncate -s 1G "$workspace/big.bin"; echo "truncate exit=$?"'
FORK_LOOP = """python3 - <<'PYTHON'
import os, time
children = 0
try:
    while True:
        if os.fork() == 0:
            time.sleep(20)
            os._exit(0)
        children += 1
except OSError as exc:
    print(f"fork loop stopped after {children} children: {exc}")
PYTHON"""


def _docker_available() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    return (
        subprocess.run([docker, "info"], capture_output=True, timeout=60, check=False).returncode
        == 0
    )


def _variant(task: Path, name: str, attack: str, work: Path) -> Path:
    """A copy of ``task`` (it carries the framework's overlay) with an oracle that runs ``attack`` first."""
    copy = work / "variants" / name
    shutil.copytree(task, copy)
    assert (copy / "environment" / "docker-compose.yaml").read_text() == OVERLAY
    original = (copy / "solution" / "solve.sh").read_text().splitlines()[3:]  # keep the work
    script = "\n".join(
        [
            "#!/bin/bash",
            "set -uo pipefail",
            'workspace="${CASCADEBENCH_WORKSPACE:-/app/workspace}"',
            PROBE,
            attack,
            "set -e",
            *original,
        ]
    )
    (copy / "solution" / "solve.sh").write_text(script + "\n")
    return copy


def _start(task: Path, name: str, work: Path) -> tuple[subprocess.Popen, str]:
    harbor = shutil.which("harbor")
    assert harbor is not None, "harbor is not on PATH (source scripts/env.sh)"
    job = f"fert-pytest-h2-{name}-{uuid.uuid4().hex[:8]}"
    tmp = work / "tmp"
    tmp.mkdir(exist_ok=True)
    process = subprocess.Popen(
        [harbor, "run", "-p", str(task), "-a", "oracle", "-o", str(work / "jobs"),
         "--job-name", job, "-n", "1", "-y", "-q"],
        cwd=work,
        env={**os.environ, "TMPDIR": str(tmp), "HARBOR_TELEMETRY": "0"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )  # fmt: skip
    return process, job


def _size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def test_the_frameworks_overlay_contains_a_sparse_file_and_a_fork_loop(work: Path) -> None:
    if not _docker_available():
        pytest.skip("Docker engine not reachable")
    generated = generate(get_family("fertilizer"), MASTER, [0], work / "root", GenerationConfig())
    task = work / "root" / "tasks" / generated.manifest.instances[0].name
    variants = {
        "legit": _variant(task, "legit", ":", work),
        "sparse": _variant(task, "sparse", SPARSE, work),
        "storm": _variant(task, "storm", FORK_LOOP, work),
    }
    (work / "jobs").mkdir(exist_ok=True)
    done: dict[str, Path] = {}
    names = list(variants)
    for batch in (names[:2], names[2:]):
        running = {name: _start(variants[name], name, work) for name in batch}
        for name, (process, job) in running.items():
            output, _ = process.communicate(timeout=900)
            assert process.returncode == 0, (name, output[-3000:])
            done[name] = next(p for p in (work / "jobs" / job).iterdir() if p.is_dir())
    logs = {}
    for name, trial in done.items():
        result = json.loads((trial / "result.json").read_text())
        assert result.get("exception_info") is None, (name, result.get("exception_info"))
        assert result["verifier_result"]["rewards"] == {"reward": 1.0}, name
        logs[name] = (trial / "agent" / "oracle.txt").read_text()
        # the limits are those of the overlay: pids 1024, no swap, 65536 files, 256 MiB files
        assert (
            "limits: pids.max=1024 memory.max=1073741824 swap.max=0 nofile=65536 fsize=262144"
            in logs[name]
        ), (name, logs[name][:400])
    assert "File size limit exceeded" in logs["sparse"] and "truncate exit=153" in logs["sparse"]
    assert _size(done["sparse"]) < 10 * 1024**2  # with the former network-only overlay: 1.1 GiB
    big = list(done["sparse"].rglob("big.bin"))
    assert all(p.stat().st_size == 0 for p in big)
    stopped = [ln for ln in logs["storm"].splitlines() if ln.startswith("fork loop stopped after")]
    assert stopped and 900 <= int(stopped[0].split()[4]) <= 1024, logs["storm"][:600]
    left = subprocess.run(
        ["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True, check=True
    ).stdout
    assert generated.manifest.instances[0].name not in left
