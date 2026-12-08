"""Static checks of the engine's module boundaries (docs/ENGINE_DESIGN.md A.2 and E.1).

* every module of the engine, the scenarios, the corrections and the cells is standard-library only
  (plus ``cascadebench`` itself), so that ``cb generate crosscheck`` runs it under other interpreters;
* the generator side and the verifier side share no code: the verifier's derivation imports only
  the declarative spec, the kit and the model, never the generator, the shipped scripts or the oracle;
* the generator never imports a verifier module and the shipped scripts import nothing of the project;
* generator code reads no clock, no environment, no random module (determinism, I-7).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "cascadebench" / "generate"
PACKAGES = ("engine", "scenarios", "corrections", "cells")
#: Test support that is never shipped: it may use subprocess (the scripted policies run scripts).
TEST_SUPPORT = {"ladder.py", "audit.py"}
FORBIDDEN_IN_GENERATORS = {"random", "secrets", "uuid", "time", "datetime", "socket", "urllib"}


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module)
            names |= {f"{node.module}.{a.name}" for a in node.names}
    return names


def _modules() -> list[Path]:
    return sorted(
        p for pkg in PACKAGES for p in (SRC / pkg).glob("*.py") if p.name != "__init__.py"
    )


def test_every_module_is_standard_library_plus_the_project() -> None:
    allowed_roots = set(sys.stdlib_module_names) | {"cascadebench"}
    extra = [*_modules(), SRC / "families" / "pipeline_kit_ext.py"]
    for path in extra:
        roots = {name.split(".")[0] for name in _imports(path)}
        # the fallback imports of the verifier bundle name sibling files of a task's tests/ directory
        siblings = {
            "engine_model", "engine_layers", "scenario_spec", "scenario_verify", "correction_verify",
            "pipeline_kit_io", "pipeline_kit_parse", "pipeline_kit_score", "pipeline_kit_ext",
        }  # fmt: skip
        assert roots <= allowed_roots | siblings, (path.name, roots - allowed_roots - siblings)


def test_the_verifier_side_shares_no_code_with_the_generator_or_the_shipped_scripts() -> None:
    forbidden = {
        "cascadebench.generate.scenarios.d1_growth",
        "cascadebench.generate.scenarios.d1_growth_analysis",
        "cascadebench.generate.scenarios.d1_survival_analysis",
        "cascadebench.generate.corrections.c1_invalid",
        "cascadebench.generate.engine.cell",
        "cascadebench.generate.engine.solution",
        "cascadebench.generate.engine.documents",
        "cascadebench.generate.engine.instruction",
        "cascadebench.generate.engine.workspace",
        "cascadebench.generate.engine.reference",
        "cascadebench.generate.engine.factors",
    }
    for name in (
        "scenarios/d1_growth_verify.py",
        "corrections/c1_invalid_verify.py",
        "engine/scorer.py",
    ):
        found = _imports(SRC / name)
        assert not found & forbidden, (name, found & forbidden)
    spec = _imports(SRC / "scenarios" / "d1_growth_spec.py")
    assert not spec & forbidden, spec & forbidden  # the spec is declarative: no derivation code


def test_the_generator_never_imports_a_verifier_module_and_the_scripts_import_nothing() -> None:
    verifier = {
        "cascadebench.generate.scenarios.d1_growth_verify",
        "cascadebench.generate.corrections.c1_invalid_verify",
        "cascadebench.generate.engine.scorer",
    }
    for name in ("scenarios/d1_growth.py", "corrections/c1_invalid.py"):
        assert not _imports(SRC / name) & verifier, name
    for name in ("scenarios/d1_growth_analysis.py", "scenarios/d1_survival_analysis.py"):
        roots = {n.split(".")[0] for n in _imports(SRC / name)}
        assert "cascadebench" not in roots, name
        assert roots <= set(sys.stdlib_module_names), name


@pytest.mark.parametrize(
    "path", [p for p in _modules() if p.name not in TEST_SUPPORT], ids=lambda p: p.name
)
def test_generator_code_reads_no_clock_no_environment_and_no_random_module(path: Path) -> None:
    roots = {name.split(".")[0] for name in _imports(path)}
    assert not roots & FORBIDDEN_IN_GENERATORS, (path.name, roots & FORBIDDEN_IN_GENERATORS)
    source = path.read_text(encoding="utf-8")
    for token in (
        "os.environ",
        "os.getenv",
        "time.time",
        "datetime.now",
        "random.",
        "uuid4",
        "os.urandom",
    ):
        assert token not in source, (path.name, token)


def test_the_pure_modules_are_importable_without_pydantic() -> None:
    """The family wrapper is the only module that may import pydantic."""
    for path in [*_modules(), SRC / "families" / "pipeline_kit_ext.py"]:
        assert "pydantic" not in {n.split(".")[0] for n in _imports(path)}, path.name
    assert "pydantic" in {n.split(".")[0] for n in _imports(SRC / "families" / "cells.py")}
