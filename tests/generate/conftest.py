"""Shared configuration and fixtures for the generation-framework tests.

Hypothesis keeps no example database here: the modules use the
``cascadebench-generate`` settings profile registered below
(``settings.get_profile("cascadebench-generate")``), which has
``database=None``.  If nothing else has chosen a Hypothesis home directory it
is pointed into ``.scratch/gen/hypothesis`` so no ``.hypothesis`` directory
appears in the repository root.

Files the tests write go to ``.scratch/gen/pytest/`` (not ``/tmp``, which is a
small shared tmpfs on this machine); each test's directory is removed when the
test passes and kept for inspection when it fails.

Tests marked ``docker`` run only when selected explicitly (``-m docker``).
"""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Generator, Iterator
from pathlib import Path

import hypothesis.configuration
import pytest
from gen_helpers import GOLDEN_SEED, SCRATCH
from hypothesis import HealthCheck, settings

from cascadebench.generate import GenerationConfig, MasterSeed
from cascadebench.generate.families.example_toy import ExampleToyFamily

_HYPOTHESIS_HOME = SCRATCH / "hypothesis"

if getattr(hypothesis.configuration, "__hypothesis_home_directory", None) is None:
    hypothesis.configuration.set_hypothesis_home_dir(_HYPOTHESIS_HOME)

settings.register_profile(
    "cascadebench-generate",
    database=None,
    deadline=None,
    max_examples=40,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)


@pytest.fixture
def work(request: pytest.FixtureRequest) -> Iterator[Path]:
    """A fresh directory under .scratch/gen/pytest, removed if the test passes."""
    name = request.node.name.replace("[", "-").replace("]", "").replace("/", "-")[:60]
    path = SCRATCH / "pytest" / f"{name}-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    report = getattr(request.node, "rep_call", None)
    if report is None or report.passed:
        shutil.rmtree(path, ignore_errors=True)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.when == "call":
        item.rep_call = report  # type: ignore[attr-defined]
    return report


@pytest.fixture(autouse=True)
def _docker_only_when_selected(request: pytest.FixtureRequest) -> None:
    """Docker tests run only when selected explicitly (``-m docker``), as in tests/validation."""
    if request.node.get_closest_marker("docker") and "docker" not in (
        request.config.getoption("markexpr") or ""
    ):
        pytest.skip("Docker test: select it with -m docker")


@pytest.fixture
def family() -> ExampleToyFamily:
    return ExampleToyFamily()


@pytest.fixture
def seed() -> MasterSeed:
    return MasterSeed("golden", GOLDEN_SEED, public=True)


@pytest.fixture
def config() -> GenerationConfig:
    return GenerationConfig()
