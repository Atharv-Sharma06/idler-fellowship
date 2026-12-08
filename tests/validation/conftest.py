"""Shared fixtures of the validation tests.

* Everything the tests write goes under ``.scratch/gates/pytest/<session>/``
  (gitignored, on disk): Harbor processes must not use the shared RAM-backed
  ``/tmp``.  The directory is removed at the end of a session unless
  ``CB_KEEP_SCRATCH=1``.
* Tests marked ``docker`` run only when selected explicitly (``-m docker``)
  and the Docker daemon answers; they start containers with the free
  ``oracle`` and ``nop`` agents only.
* Tests marked ``paid`` never run unless ``CASCADEBENCH_ALLOW_PAID=1``; this
  suite has none.
* Operational knobs for the Docker tests, from the environment (defaults in
  brackets): ``CB_VALIDATION_JOB_PREFIX`` [``vg``], the prefix of every Harbor
  job name; ``CB_VALIDATION_N_CONCURRENT`` [the ``ValidationSettings`` default,
  4], Docker trials at once; ``CB_VALIDATION_SCRATCH`` [``.scratch/gates/pytest``],
  where the session directory (Harbor jobs, snapshots, TMPDIR) is created.
  They change where and how fast things run, never what a gate decides.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from validation_defects import BY_NAME, materialize

from cascadebench.validation import ValidationSettings, Validator

REPO = Path(__file__).resolve().parents[2]


def operational_settings() -> dict[str, object]:
    """Job prefix and concurrency for Harbor runs, from the environment (see the docstring)."""
    settings: dict[str, object] = {
        "job_prefix": os.environ.get("CB_VALIDATION_JOB_PREFIX", "vg"),
    }
    if os.environ.get("CB_VALIDATION_N_CONCURRENT"):
        settings["n_concurrent"] = int(os.environ["CB_VALIDATION_N_CONCURRENT"])
    return settings


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO


@pytest.fixture(scope="session")
def operational() -> dict[str, object]:
    """``ValidationSettings`` keywords for the job prefix and the concurrency."""
    return operational_settings()


@pytest.fixture(scope="session")
def scratch() -> Iterator[Path]:
    base = Path(os.environ.get("CB_VALIDATION_SCRATCH") or REPO / ".scratch" / "gates" / "pytest")
    path = base.resolve() / f"session-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    if os.environ.get("CB_KEEP_SCRATCH") != "1":
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def workspace(scratch: Path, request: pytest.FixtureRequest) -> Path:
    """A fresh directory for one test, under the session scratch directory."""
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in request.node.name)[:60]
    path = scratch / f"{safe}-{uuid.uuid4().hex[:6]}"
    path.mkdir()
    return path


@pytest.fixture
def make_task(workspace: Path) -> Callable[[str | None], Path]:
    """``make_task(None)`` is the baseline; ``make_task("unpinned-image")`` a defect fixture."""

    def build(name: str | None = None) -> Path:
        return materialize(BY_NAME[name] if name else None, workspace / (name or "baseline"))

    return build


@pytest.fixture
def make_validator(workspace: Path, operational: dict[str, object]) -> Callable[..., Validator]:
    def build(task: Path | None = None, *, docker: bool = False, cache: bool = False,
              **settings: object) -> Validator:  # fmt: skip
        controls = task.parent.parent / "controls" if task is not None else None
        return Validator(
            ValidationSettings(**{**operational, **settings}),
            root=REPO,
            work_dir=workspace / "work",
            cache_dir=(workspace / "cache") if cache else None,
            controls_dir=controls,
            docker=docker,
        )

    return build


@pytest.fixture(scope="module")
def card_pools(scratch: Path) -> dict[str, Path]:
    """Real pools of the two frozen families, generated once per test module (public seeds)."""
    from card_fixtures import generate_pool

    base = scratch / f"card-pools-{uuid.uuid4().hex[:6]}"
    pools = {"anchor": base / "anchor", "pipeline": base / "pipeline"}
    generate_pool(pools["anchor"], "fertilizer-measurements", range(2))
    generate_pool(pools["pipeline"], "fertilizer-pipeline", range(2))
    return pools


@pytest.fixture
def world(card_pools: dict[str, Path], workspace: Path):
    """A fresh evidence copy and pool copies for one test (mutate these, never the originals)."""
    from card_fixtures import build_world

    return build_world(card_pools, workspace)


def _docker_available() -> bool:
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


@pytest.fixture(autouse=True)
def _gate_markers(request: pytest.FixtureRequest) -> None:
    if request.node.get_closest_marker("paid") and os.environ.get("CASCADEBENCH_ALLOW_PAID") != "1":
        pytest.skip("paid test: set CASCADEBENCH_ALLOW_PAID=1 only with explicit authorization")
    if request.node.get_closest_marker("docker"):
        if "docker" not in (request.config.getoption("markexpr") or ""):
            pytest.skip("Docker test: select it with -m docker")
        if not _docker_available():
            pytest.skip("Docker daemon not reachable")
