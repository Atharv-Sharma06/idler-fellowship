"""Pytest hooks and fixtures for the gateway tests.

The helper classes and the fixtures live in ``gwsupport.py`` (a module name that is unique in the
whole test tree; see its docstring).  They are re-exported here so that pytest finds the fixtures
in this directory, and so that an old ``from conftest import X`` still works when the gateway
tests are run on their own.  New code imports from ``gwsupport``.
"""

from __future__ import annotations

import os

# Before anything imports LiteLLM or Harbor: no price-table download, no telemetry.
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
os.environ["HARBOR_TELEMETRY"] = "0"

import pytest
from gwsupport import (  # noqa: F401  (fixtures and helpers re-exported on purpose)
    EXPERIMENT,
    MODELS,
    PRICING_PATH,
    REPO_ROOT,
    Harness,
    TickingClock,
    gateway,
    key_file,
    make_config,
    make_ledger,
    mock,
    price_table,
    start_gateway,
)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Docker tests run only when selected with ``-m docker``."""
    expression = config.getoption("markexpr") or ""
    if "docker" in expression:
        return
    skip = pytest.mark.skip(reason="Docker tests run only when selected: pytest -m docker")
    for item in items:
        if "docker" in item.keywords:
            item.add_marker(skip)


def pytest_configure(config: pytest.Config) -> None:
    # Hypothesis writes its example database under the working directory; keep it in the scratch
    # area instead of the repository root.
    os.environ.setdefault(
        "HYPOTHESIS_STORAGE_DIRECTORY", str(REPO_ROOT / ".scratch" / "gw" / "hyp")
    )
