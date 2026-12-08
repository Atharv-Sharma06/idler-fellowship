"""Shared helpers of the engine tests (a test-library module with no tests).

Instances are rendered once per process and kept: rendering is deterministic and instances are
immutable, so the cache cannot hide a defect.  Scripts run with ``PATH=/usr/bin:/bin`` only, as the
oracle's gate in ``cascadebench.validation`` does.  Files go under ``.scratch/engine/tmp`` (``/tmp``
is a small shared tmpfs on this machine).
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cascadebench.generate import GenerationConfig, MasterSeed
from cascadebench.generate.engine import scorer
from cascadebench.generate.families.cells import CascadeC1D1Family
from cascadebench.generate.instance import render_instance
from cascadebench.seeds import DeterministicRNG

FAMILY = CascadeC1D1Family()
CONFIG = GenerationConfig()
PUBLIC = MasterSeed("eng-public", 20261208, public=True)
OTHER = MasterSeed("eng-other", 8675309, public=True)
ROOT = Path(__file__).resolve().parents[2]
SCRATCH_DIR = ROOT / ".scratch" / "engine" / "tmp"
SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
WORKSPACE_PREFIX = "environment/workspace/"
SCRIPT_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}
ARMS = ("correction", "control", "clean")

# Version 1.1.0 uses the cycle of docs/ENGINE_DESIGN.md A.5: pair p is T1 for p % 3 == 0, T2 for
# p % 3 == 1 and T3 (not built: an error) for p % 3 == 2.  ``t1(j)`` and ``t2(j)`` are the pairs at
# position j of the T1 and T2 factor cycles (18 pairs each).
CYCLE = 18


def t1(j: int) -> int:
    """The pair number of the ``j``-th T1 pair."""
    return 3 * j


def t2(j: int) -> int:
    """The pair number of the ``j``-th T2 pair."""
    return 3 * j + 1


T1_PAIRS = [t1(j) for j in range(CYCLE)]
T2_PAIRS = [t2(j) for j in range(CYCLE)]
BOTH_PAIRS = [p for j in range(CYCLE) for p in (t1(j), t2(j))]
#: The correction instance of the richest T1 pair (depth 5, form join, two branches) and the
#: richest T2 pair at the same position: the instances the single-instance tests use.
RICH = 3 * t1(5)
RICH_T2 = 3 * t2(5)


@functools.cache
def _render(label: str, value: int, index: int):
    return render_instance(FAMILY, MasterSeed(label, value, public=True), index, CONFIG)


def render(index: int, master: MasterSeed = PUBLIC):
    return _render(master.name, master.value, index)


def trio(pair: int, master: MasterSeed = PUBLIC):
    """(correction, control, clean) of pair ``pair``."""
    return tuple(render(3 * pair + role, master) for role in range(3))


def render_stream(index: int, master: MasterSeed = PUBLIC) -> DeterministicRNG:
    """The render stream of an instance, for tests that call the cell directly."""
    return DeterministicRNG(render(index, master).identity.instance_seed, "render")


def reference(instance) -> dict[str, Any]:
    return json.loads(instance.files["tests/reference.json"].content)


def text(instance, path: str) -> str:
    return instance.files[path].content.decode()


def workspace_bytes(instance) -> dict[str, bytes]:
    """The baseline workspace of an instance: relative path to bytes."""
    return {
        path.removeprefix(WORKSPACE_PREFIX): spec.content
        for path, spec in instance.files.items()
        if path.startswith(WORKSPACE_PREFIX)
    }


def materialise(instance, root: Path) -> Path:
    """Write the baseline workspace of an instance below ``root`` and return its directory."""
    workspace = root / "workspace"
    for path, content in workspace_bytes(instance).items():
        target = workspace / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return workspace


def run_script(script: bytes, workspace: Path, scratch: Path) -> subprocess.CompletedProcess:
    """Run an oracle or negative-control script against ``workspace``."""
    path = scratch / f"script-{abs(hash(script)) % 10**8}.sh"
    path.write_bytes(script)
    return subprocess.run(
        ["bash", str(path)],
        env={**SCRIPT_ENV, "CASCADEBENCH_WORKSPACE": str(workspace)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def solved(instance, root: Path) -> Path:
    """The workspace after the instance's own oracle ran."""
    workspace = materialise(instance, root)
    done = run_script(instance.files["solution/solve.sh"].content, workspace, root)
    assert done.returncode == 0, done.stderr[-800:]
    return workspace


def score(workspace: Path, instance) -> dict[str, Any]:
    """The score of a candidate workspace through the in-process scorer."""
    return scorer.score_instance(workspace, reference(instance))


def install_private_tests(instance, directory: Path, *, reference_json: bool = True) -> Path:
    """The tests/ directory of the verifier as Harbor uploads it (without test.sh)."""
    directory.mkdir(parents=True, exist_ok=True)
    for path, spec in instance.files.items():
        name = path.removeprefix("tests/")
        wanted = name != "test.sh" and (reference_json or name != "reference.json")
        if path.startswith("tests/") and wanted:
            (directory / name).write_bytes(spec.content)
    return directory


def score_cli(workspace: Path, tests_dir: Path) -> dict[str, Any]:
    """The score through the shipped CLI: ``python3 -I tests/score.py WORKSPACE`` (as test.sh runs it)."""
    done = subprocess.run(
        [sys.executable, "-I", str(tests_dir / "score.py"), str(workspace)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-1500:]
    return json.loads(done.stdout)


def read_tree(workspace: Path) -> dict[str, bytes]:
    return {
        path.relative_to(workspace).as_posix(): path.read_bytes()
        for path in sorted(workspace.rglob("*"))
        if path.is_file()
    }


def write_tree(workspace: Path, files: dict[str, bytes | None]) -> None:
    for name, data in files.items():
        target = workspace / name
        if data is None:
            target.unlink(missing_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


@contextmanager
def scratch() -> Iterator[Path]:
    """A scratch directory below ``.scratch/engine/tmp``, removed afterwards."""
    path = Path(tempfile.mkdtemp(prefix=f"t{os.getpid()}-", dir=SCRATCH_DIR))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


__all__ = [
    "ARMS",
    "BOTH_PAIRS",
    "CONFIG",
    "CYCLE",
    "FAMILY",
    "OTHER",
    "PUBLIC",
    "RICH",
    "RICH_T2",
    "ROOT",
    "SCRATCH_DIR",
    "T1_PAIRS",
    "T2_PAIRS",
    "install_private_tests",
    "materialise",
    "read_tree",
    "reference",
    "render",
    "render_stream",
    "run_script",
    "score",
    "score_cli",
    "scratch",
    "solved",
    "t1",
    "t2",
    "text",
    "trio",
    "workspace_bytes",
    "write_tree",
]
