"""Fixtures for the adversarial review tests (tests/review).

The runner fakes live in ``tests/runner/runner_fakes.py``; that directory is put
on ``sys.path`` here so the review tests can reuse them without copying.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_RUNNER_TESTS = Path(__file__).resolve().parents[1] / "runner"
if str(_RUNNER_TESTS) not in sys.path:
    sys.path.insert(0, str(_RUNNER_TESTS))

from runner_fakes import make_task  # noqa: E402

from cascadebench.config import Settings, load_settings  # noqa: E402


@pytest.fixture(scope="session")
def settings() -> Settings:
    """The project's settings."""
    return load_settings()


@pytest.fixture
def tasks(tmp_path: Path) -> list[Path]:
    """Two minimal task directories."""
    root = tmp_path / "src-tasks"
    return [make_task(root, "alpha"), make_task(root, "beta", body="y")]
