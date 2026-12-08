"""The changelog convention and the golden-pin discovery that gate B07 reads.

A golden pin is recognised by what it contains (a module-level ``VERSION``, an assertion on the
family's ``.version``, the family's class or name, the word golden), never by the card's say-so.
"""

from __future__ import annotations

from pathlib import Path

from card_fixtures import REPO

from cascadebench.validation.versioning import (
    changelog_problems,
    family_pins,
    framework_pins,
    parse_changelog,
)

CHANGELOG = """# Changelog

Text before the first entry is ignored.

## benchmark 0.1.0 (unreleased, 2026-12-08)

* the first line

## fertilizer-pipeline 1.0.0

Body text.

### a sub-heading is not an entry

## Convention

Not an entry: no version after the word.

## framework 1.1.0 - the second

* a line
"""


def test_the_changelog_is_read_entry_by_entry() -> None:
    entries = parse_changelog(CHANGELOG)
    assert [(e.unit, e.version) for e in entries] == [
        ("benchmark", "0.1.0"),
        ("fertilizer-pipeline", "1.0.0"),
        ("framework", "1.1.0"),
    ]
    assert (
        entries[0].body.startswith("unreleased, 2026-12-08") and "the first line" in entries[0].body
    )
    assert entries[1].body == "Body text."  # a deeper heading ends the entry
    assert entries[2].body.startswith("the second") and entries[2].line > entries[1].line
    assert changelog_problems(entries) == []


def test_a_duplicate_or_empty_entry_is_a_problem() -> None:
    entries = parse_changelog("## a 1.0.0\n\ntext\n\n## a 1.0.0\n\n## b 2.0.0\n")
    problems = changelog_problems(entries)
    assert any("a 1.0.0 is listed twice (lines 1 and 5)" in p for p in problems)
    assert any("b 2.0.0 (line 7) has no text" in p for p in problems)


def test_a_version_needs_three_numbers_and_a_boundary() -> None:
    assert parse_changelog("## a 1.0\n\ntext\n") == []
    assert parse_changelog("## a 1.0.0.1\n\ntext\n") == []
    assert parse_changelog("## a 1.0.0-rc\n\ntext\n")[0].version == "1.0.0"
    assert parse_changelog("##a 1.0.0\n\ntext\n") == []


def write(tmp_path: Path, name: str, text: str) -> None:
    folder = tmp_path / "tests" / "generate"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")


GOOD_PIN = '''"""Golden digests of a family."""
VERSION = "2.3.4"


def test_version():
    assert WidgetFamily.version == VERSION
'''


def test_a_golden_pin_is_found_by_its_content(tmp_path: Path) -> None:
    write(tmp_path, "test_widgets_golden.py", GOOD_PIN)
    [pin] = family_pins(tmp_path, "WidgetFamily", "widgets")
    assert (pin.file, pin.version, pin.asserted) == (
        "tests/generate/test_widgets_golden.py",
        "2.3.4",
        True,
    )
    # a pin that is not named golden is still one when it says so inside
    write(
        tmp_path,
        "test_widgets_determinism.py",
        GOOD_PIN.replace('"""Golden', '"""Determinism and golden'),
    )
    assert {p.file for p in family_pins(tmp_path, "WidgetFamily", "widgets")} == {
        "tests/generate/test_widgets_golden.py",
        "tests/generate/test_widgets_determinism.py",
    }
    # the family's name instead of its class
    write(tmp_path, "test_by_name_golden.py", 'VERSION = "1.0.0"\nfamily = get_family("widgets")\n')
    assert any(
        p.file.endswith("test_by_name_golden.py") for p in family_pins(tmp_path, "X", "widgets")
    )


def test_a_file_that_does_not_pin_the_family_is_not_a_pin(tmp_path: Path) -> None:
    write(tmp_path, "test_other_golden.py", GOOD_PIN.replace("WidgetFamily", "GadgetFamily"))
    write(tmp_path, "test_widgets_helpers.py", GOOD_PIN.replace('"""Golden digests', '"""Helpers'))
    write(tmp_path, "test_widgets_golden.py", "def test_x():\n    assert WidgetFamily.version\n")
    write(tmp_path, "test_broken_golden.py", "def (:\n")
    assert family_pins(tmp_path, "WidgetFamily", "widgets") == []
    assert family_pins(tmp_path / "nowhere", "WidgetFamily", "widgets") == []


def test_a_version_constant_that_nothing_compares_pins_nothing(tmp_path: Path) -> None:
    unasserted = GOOD_PIN.replace(
        "assert WidgetFamily.version == VERSION", "assert WidgetFamily.version"
    )
    write(tmp_path, "test_widgets_golden.py", unasserted)
    [pin] = family_pins(tmp_path, "WidgetFamily", "widgets")
    assert pin.version == "2.3.4" and pin.asserted is False


def test_the_frameworks_pin_is_a_comparison_with_a_literal(tmp_path: Path) -> None:
    write(
        tmp_path,
        "test_generate_golden.py",
        'def test_v():\n    assert _pure.FRAMEWORK_VERSION == "1.1.0"\n',
    )
    write(
        tmp_path, "test_other.py", 'def test_v():\n    assert _pure.FRAMEWORK_VERSION == "9.9.9"\n'
    )
    write(
        tmp_path, "test_name_golden.py", "def test_v():\n    assert FRAMEWORK_VERSION == VERSION\n"
    )
    assert [(p.file, p.version) for p in framework_pins(tmp_path)] == [
        ("tests/generate/test_generate_golden.py", "1.1.0")
    ]


def test_the_real_pins_are_found_without_the_card() -> None:
    fertilizer = family_pins(REPO, "FertilizerFamily", "fertilizer-measurements")
    pipeline = family_pins(REPO, "FertilizerPipelineFamily", "fertilizer-pipeline")
    assert [(p.file, p.asserted) for p in fertilizer] == [
        ("tests/generate/test_fertilizer_golden.py", True)
    ]
    assert [(p.file, p.asserted) for p in pipeline] == [
        ("tests/generate/test_pipeline_golden.py", True)
    ]
    assert [p.file for p in framework_pins(REPO)] == ["tests/generate/test_generate_golden.py"]
    engine = family_pins(REPO, "CascadeC1D1Family", "cascade-c1d1")
    assert any(p.file == "tests/generate/test_engine_determinism.py" for p in engine)
