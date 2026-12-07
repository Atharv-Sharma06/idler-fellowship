"""Fixtures for the cascadebench.runner tests; helpers live in ``runner_fakes``."""

from __future__ import annotations

from pathlib import Path

import pytest
from runner_fakes import make_task

from cascadebench.config import Settings, load_settings


@pytest.fixture(scope="session")
def settings() -> Settings:
    """The project's settings (default concurrency etc.)."""
    return load_settings()


@pytest.fixture
def tasks(tmp_path: Path) -> list[Path]:
    """Two minimal task directories."""
    root = tmp_path / "src-tasks"
    return [make_task(root, "alpha"), make_task(root, "beta", body="y")]
