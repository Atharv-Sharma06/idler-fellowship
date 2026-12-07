"""The core modules must stay light: standard library, pydantic and filelock only."""

from __future__ import annotations

import ast
import importlib
import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

import cascadebench

PACKAGE = Path(cascadebench.__file__).resolve().parent
CORE_MODULES = ["seeds", "hashing", "eventlog", "checkpoint", "config"]
ALLOWED_THIRD_PARTY = {"pydantic", "filelock", "cascadebench"}
FORBIDDEN = [
    "numpy",
    "scipy",
    "pandas",
    "statsmodels",
    "matplotlib",
    "yaml",
    "rich",
    "typer",
    "psutil",
]


def imported_top_level_modules(module: str) -> set[str]:
    tree = ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names.add((node.module or "").split(".")[0])
    return names


@pytest.mark.parametrize("module", CORE_MODULES)
def test_module_imports_only_the_standard_library_pydantic_and_filelock(module: str) -> None:
    third_party = imported_top_level_modules(module) - set(sys.stdlib_module_names) - {"__future__"}
    assert third_party <= ALLOWED_THIRD_PARTY
    if module != "config":
        assert "pydantic" not in third_party, "only the settings module needs pydantic"
    if module in ("seeds", "hashing"):
        assert third_party <= {"cascadebench"}, "pure standard library"


def test_importing_the_core_modules_does_not_pull_in_heavy_packages() -> None:
    script = (
        "import json, sys\n"
        "import cascadebench.seeds, cascadebench.hashing, cascadebench.eventlog\n"
        "import cascadebench.checkpoint\n"
        "light = sorted(name for name in sys.argv[1:] + ['pydantic'] if name in sys.modules)\n"
        "import cascadebench.config\n"
        "heavy = sorted(name for name in sys.argv[1:] if name in sys.modules)\n"
        "print(json.dumps({'light': light, 'heavy': heavy, 'random': 'random' in sys.modules}))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script, *FORBIDDEN],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    report = json.loads(completed.stdout)
    assert report["light"] == [], "seeds, hashing, eventlog and checkpoint need neither of these"
    assert report["heavy"] == [], "the settings module must not import numpy and friends"


@pytest.mark.parametrize("name", CORE_MODULES)
def test_public_names_are_declared_and_documented(name: str) -> None:
    module = importlib.import_module(f"cascadebench.{name}")
    assert module.__doc__ is not None
    assert len(module.__doc__) > 200, f"{name} needs a module docstring that states its guarantees"
    assert len(set(module.__all__)) == len(module.__all__)
    for public in module.__all__:
        member = getattr(module, public)
        if inspect.isclass(member) or inspect.isfunction(member):
            assert inspect.getdoc(member), f"{name}.{public} needs a docstring"
            assert member.__module__ == module.__name__, f"{name}.{public} is defined elsewhere"
        if inspect.isclass(member):
            for attribute, value in vars(member).items():
                if inspect.isfunction(value) and not attribute.startswith("_"):
                    assert inspect.getdoc(value), f"{name}.{public}.{attribute} needs a docstring"
