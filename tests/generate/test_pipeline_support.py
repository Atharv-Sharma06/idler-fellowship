"""Shared helpers for the fertilizer-pipeline tests (a test-library module with no tests).

Instances are rendered once per process and kept: rendering is deterministic and instances are
immutable, so the cache cannot hide a defect.  Scripts run with ``PATH=/usr/bin:/bin`` only, like
the oracle's gate in ``cascadebench.validation`` (an inherited environment must not be needed).
"""

from __future__ import annotations

import functools
import json
import subprocess
from pathlib import Path
from typing import Any

from cascadebench.generate import GenerationConfig, MasterSeed
from cascadebench.generate.families import fertilizer_pipeline_core as core
from cascadebench.generate.families import fertilizer_pipeline_verifier as verifier
from cascadebench.generate.families.fertilizer_pipeline import FertilizerPipelineFamily
from cascadebench.generate.instance import render_instance
from cascadebench.seeds import DeterministicRNG

FAMILY = FertilizerPipelineFamily()
CONFIG = GenerationConfig()
PUBLIC = MasterSeed("pipe-public", 20261208, public=True)
OTHER = MasterSeed("pipe-other", 8675309, public=True)
SCRATCH_DIR = Path(__file__).resolve().parents[2] / ".scratch" / "pipe" / "tmp"
SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
WORKSPACE_PREFIX = "environment/workspace/"
SCRIPT_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}


@functools.cache
def _render(label: str, value: int, index: int):
    return render_instance(FAMILY, MasterSeed(label, value, public=True), index, CONFIG)


def render(index: int, master: MasterSeed = PUBLIC):
    return _render(master.name, master.value, index)


def pair(k: int, master: MasterSeed = PUBLIC):
    """(correction, control) of pair ``k``."""
    return render(2 * k, master), render(2 * k + 1, master)


def render_fresh(index: int, master: MasterSeed = PUBLIC, config: GenerationConfig = CONFIG):
    """A rendering that bypasses the cache (determinism tests)."""
    return render_instance(FAMILY, master, index, config)


def render_instance_with(k: int, role: int, config: GenerationConfig):
    """Member ``role`` (0 correction, 1 control) of pair ``k`` under another configuration."""
    return render_instance(FAMILY, PUBLIC, 2 * k + role, config)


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
    return verifier.score(workspace, reference(instance))


def install_private_tests(instance, directory: Path, *, reference_json: bool = True) -> Path:
    """The tests/ directory of the verifier as Harbor uploads it (without test.sh)."""
    directory.mkdir(parents=True, exist_ok=True)
    for path, spec in instance.files.items():
        name = path.removeprefix("tests/")
        wanted = name != "test.sh" and (reference_json or name != "reference.json")
        if path.startswith("tests/") and wanted:
            (directory / name).write_bytes(spec.content)
    return directory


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


def render_stream(index: int, master: MasterSeed = PUBLIC) -> DeterministicRNG:
    """The render stream of an instance, for tests that call the core directly."""
    instance = render(index, master)
    return DeterministicRNG(instance.identity.instance_seed, "render")


def combos() -> list[dict[str, Any]]:
    """The 18 factor combinations in pair order."""
    return [core.factors_for_pair(k) for k in range(core.FACTOR_CYCLE)]


__all__ = [
    "CONFIG",
    "FAMILY",
    "OTHER",
    "PUBLIC",
    "SCRATCH_DIR",
    "combos",
    "core",
    "install_private_tests",
    "materialise",
    "pair",
    "read_tree",
    "reference",
    "render",
    "render_fresh",
    "render_instance_with",
    "render_stream",
    "run_script",
    "score",
    "solved",
    "text",
    "verifier",
    "workspace_bytes",
    "write_tree",
]
