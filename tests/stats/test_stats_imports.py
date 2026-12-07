"""Package hygiene: numpy and scipy only at import time, no hidden random state, frozen results."""

from __future__ import annotations

import ast
import dataclasses
import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

import cascadebench.stats as cs

PACKAGE = Path(cs.__file__).resolve().parent
MODULES = sorted(PACKAGE.glob("*.py"))


def test_importing_the_package_does_not_import_pandas_or_statsmodels() -> None:
    script = (
        "import json, sys\n"
        "import cascadebench.stats\n"
        "print(json.dumps(sorted(m for m in ('pandas', 'statsmodels', 'matplotlib', 'hypothesis')"
        " if m in sys.modules)))\n"
    )
    output = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True
    ).stdout
    assert json.loads(output) == []


@pytest.mark.parametrize("path", MODULES, ids=lambda p: p.name)
def test_modules_import_only_numpy_scipy_and_the_standard_library(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names.add((node.module or "").split(".")[0])
    third_party = names - set(sys.stdlib_module_names) - {"__future__"}
    assert third_party <= {"numpy", "scipy", "cascadebench"}, third_party


@pytest.mark.parametrize("path", MODULES, ids=lambda p: p.name)
def test_no_hidden_random_state(path: Path) -> None:
    """Randomness only through an explicit Generator argument: no seeding, no default generator."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden = {"default_rng", "seed", "RandomState", "SeedSequence", "time", "time_ns"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            assert name not in forbidden, f"{path.name}:{node.lineno} calls {name}"
        if isinstance(node, ast.Import):
            assert all(alias.name not in ("random", "time") for alias in node.names)


def test_public_api_results_are_frozen_dataclasses_and_documented() -> None:
    for name in cs.__all__:
        item = getattr(cs, name)
        if inspect.isclass(item) and dataclasses.is_dataclass(item):
            assert item.__dataclass_params__.frozen, name  # type: ignore[attr-defined]
        if callable(item):
            doc = inspect.getdoc(item) or ""
            assert len(doc) > 40, f"{name} lacks a docstring"
        if inspect.isfunction(item) and not name.startswith("_"):
            doc = inspect.getdoc(item) or ""
            assert any(word in doc for word in ("Estimand", "estimand", "Estimands")), name
            assert "ssumption" in doc or "Guarantee" in doc, name
