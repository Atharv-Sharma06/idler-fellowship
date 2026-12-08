"""Versions as the repository records them: the changelog and the golden-pin tests.

Gate B07 compares the versions the benchmark card declares with the versions found *independently*
in the code, in the generation manifests and task files, in the golden-pin tests and in the
changelog.  This module reads the last two.

**The changelog** (``docs/CHANGELOG.md``) has one entry per released version of a unit, introduced
by a heading ``## <unit> <MAJOR.MINOR.PATCH>`` and followed by at least one line of text.  The unit
is a family name, ``framework`` (the generation framework, ``cascadebench.generate._pure``) or
``benchmark`` (the benchmark as a whole).  A heading may carry a date or a note after the version.

**A golden pin** is a test of ``tests/generate`` that fixes the bytes a family generates.  It is
recognised by what it contains, not by what the card says: a module whose name or ``GOLDEN``
constant says "golden", that mentions the family's class or name, that has a module-level
``VERSION = "x.y.z"`` and that asserts the family's ``.version`` against it.  The framework's pin
is a test that compares ``FRAMEWORK_VERSION`` with a string literal.  If the version changes and the
pin does not, the pin's own test fails: B07 additionally fails when the *recorded* version is not
the code's, so a pin that was weakened or never asserted is found too.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

__all__ = [
    "ChangelogEntry",
    "Pin",
    "changelog_problems",
    "family_pins",
    "framework_pins",
    "parse_changelog",
]

_HEADING: Final = re.compile(r"^##[ \t]+(?P<unit>\S+)[ \t]+(?P<version>\d+\.\d+\.\d+)(?![\w.])")
_SEMVER: Final = re.compile(r"^\d+\.\d+\.\d+$")


@dataclass(frozen=True)
class ChangelogEntry:
    """One ``## <unit> <version>`` entry of the changelog."""

    unit: str
    version: str
    line: int
    body: str


def parse_changelog(text: str) -> list[ChangelogEntry]:
    """The entries of a changelog, in file order.

    Only a level-two heading of the form ``## <unit> <MAJOR.MINOR.PATCH>`` starts an entry; other
    headings and text outside an entry are ignored (they end the previous entry's body).
    """
    entries: list[ChangelogEntry] = []
    current: tuple[str, str, int] | None = None
    body: list[str] = []

    def close() -> None:
        if current is not None:
            entries.append(
                ChangelogEntry(current[0], current[1], current[2], "\n".join(body).strip())
            )

    for number, line in enumerate(text.splitlines(), start=1):
        found = _HEADING.match(line)
        if found:
            close()
            current = (found.group("unit"), found.group("version"), number)
            body = [line[found.end() :].strip(" -()")] if line[found.end() :].strip() else []
        elif line.startswith("#"):
            close()
            current, body = None, []
        elif current is not None:
            body.append(line)
    close()
    return entries


def changelog_problems(entries: list[ChangelogEntry]) -> list[str]:
    """Structural problems: a unit and version listed twice, an entry with no text."""
    problems: list[str] = []
    seen: dict[tuple[str, str], int] = {}
    for entry in entries:
        key = (entry.unit, entry.version)
        if key in seen:
            problems.append(
                f"{entry.unit} {entry.version} is listed twice (lines {seen[key]} and {entry.line})"
            )
        seen.setdefault(key, entry.line)
        if not entry.body.strip():
            problems.append(f"{entry.unit} {entry.version} (line {entry.line}) has no text")
    return problems


# --------------------------------------------------------------------------------- golden pins


@dataclass(frozen=True)
class Pin:
    """A golden-pin test file and the version it pins.

    Attributes:
        file: Path relative to the repository root, in POSIX form.
        version: The string the test compares the code's version with.
        asserted: Whether the test really compares it (an assertion on ``.version`` and the
            constant, or on ``FRAMEWORK_VERSION``): a constant nothing compares pins nothing.
    """

    file: str
    version: str
    asserted: bool


def _parse(path: Path) -> tuple[ast.Module, str] | None:
    try:
        text = path.read_text(encoding="utf-8")
        return ast.parse(text), text
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None


def _version_constant(tree: ast.Module) -> str | None:
    for node in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = list(node.targets), node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        if (
            any(isinstance(t, ast.Name) and t.id == "VERSION" for t in targets)
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
            and _SEMVER.match(value.value)
        ):
            return value.value
    return None


def _says_golden(path: Path, tree: ast.Module) -> bool:
    if "golden" in path.name.lower():
        return True
    docstring = (ast.get_docstring(tree) or "").lower()
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    return "golden" in docstring or any("GOLDEN" in name for name in names)


def _mentions(tree: ast.Module, class_name: str, family_name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == class_name:
            return True
        if isinstance(node, ast.Attribute) and node.attr == class_name:
            return True
        if isinstance(node, ast.Constant) and node.value == family_name:
            return True
    return False


def _asserts_version(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            inside = list(ast.walk(node.test))
            names = {n.id for n in inside if isinstance(n, ast.Name)}
            attributes = {n.attr for n in inside if isinstance(n, ast.Attribute)}
            if "VERSION" in names and "version" in attributes:
                return True
    return False


def _test_files(root: Path) -> list[Path]:
    directory = root / "tests" / "generate"
    return sorted(directory.glob("*.py")) if directory.is_dir() else []


def family_pins(root: Path, class_name: str, family_name: str) -> list[Pin]:
    """The golden-pin tests of a family: every module of ``tests/generate`` that qualifies."""
    pins: list[Pin] = []
    for path in _test_files(root):
        parsed = _parse(path)
        if parsed is None:
            continue
        tree, _text = parsed
        version = _version_constant(tree)
        if (
            version is not None
            and _says_golden(path, tree)
            and _mentions(tree, class_name, family_name)
        ):
            pins.append(Pin(path.relative_to(root).as_posix(), version, _asserts_version(tree)))
    return pins


def framework_pins(root: Path) -> list[Pin]:
    """The tests of ``tests/generate`` that compare ``FRAMEWORK_VERSION`` with a literal."""
    pins: list[Pin] = []
    for path in _test_files(root):
        parsed = _parse(path)
        if parsed is None:
            continue
        tree, _text = parsed
        if not _says_golden(path, tree):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            sides = [node.left, *node.comparators]
            named = any(
                (isinstance(s, ast.Attribute) and s.attr == "FRAMEWORK_VERSION")
                or (isinstance(s, ast.Name) and s.id == "FRAMEWORK_VERSION")
                for s in sides
            )
            literals = [
                s.value
                for s in sides
                if isinstance(s, ast.Constant)
                and isinstance(s.value, str)
                and _SEMVER.match(s.value)
            ]
            if named and literals:
                pins.append(Pin(path.relative_to(root).as_posix(), literals[0], True))
                break
    return pins
