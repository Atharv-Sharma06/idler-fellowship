"""The benchmark card: a strict schema, paths that must exist, and nothing secret.

The card is the declaration that gates B06 to B09 compare with the repository, so the loader must
refuse every declaration that could not be compared: an unknown or missing key, a value of the wrong
type, a path that leaves the repository or is not there, and anything that looks like a secret.
"""

from __future__ import annotations

import tomllib
from copy import deepcopy
from pathlib import Path
from typing import Any, get_args

import pytest
from card_fixtures import REPO, edit

from cascadebench.validation import card as card_module
from cascadebench.validation.card import (
    CARD_FORMAT,
    DEFAULT_CARD_PATH,
    CardError,
    card_digest,
    card_paths,
    load_card,
    missing_paths,
    parse_card,
    read_card,
)

CARD = REPO / DEFAULT_CARD_PATH


@pytest.fixture(scope="module")
def data() -> dict[str, Any]:
    return tomllib.loads(CARD.read_text(encoding="utf-8"))


def broken(data: dict[str, Any], mutate) -> dict[str, Any]:
    copy = deepcopy(data)
    mutate(copy)
    return copy


def problems_of(data: dict[str, Any]) -> str:
    with pytest.raises(CardError) as caught:
        parse_card(data)
    return " | ".join(caught.value.problems)


def test_the_committed_card_loads_with_every_path_present() -> None:
    card = load_card(CARD, root=REPO)
    assert card.format == CARD_FORMAT
    assert [f.name for f in card.families] == [
        "fertilizer-measurements",
        "fertilizer-pipeline",
        "cascade-c1d1",
    ]
    assert missing_paths(card, REPO) == []


def _marks_a_repository_path(annotation: Any) -> bool:
    """Whether a type or a piece of metadata carries the schema's repository-path validator."""
    if getattr(annotation, "func", None) is card_module._relative_posix:
        return True
    return any(_marks_a_repository_path(argument) for argument in get_args(annotation))


def _repository_paths_of(model: Any) -> set[str]:
    """Every value of a field the schema declares as a repository path, below ``model``."""
    found: set[str] = set()
    for name, field in type(model).model_fields.items():
        value = getattr(model, name)
        marked = _marks_a_repository_path(field.annotation) or any(
            _marks_a_repository_path(meta) for meta in field.metadata
        )
        for item in value if isinstance(value, list) else [value]:
            if hasattr(type(item), "model_fields"):
                found |= _repository_paths_of(item)
            elif marked:
                found.add(item)
    return found


def test_every_path_field_of_the_schema_is_listed_by_card_paths(data: dict[str, Any]) -> None:
    """A path field that card_paths forgot would never be checked for existence."""
    card = parse_card(data)
    declared = _repository_paths_of(card)
    assert declared  # the introspection found the fields at all
    assert declared <= {item.path for item in card_paths(card)}


def test_an_unknown_key_is_an_error_at_every_level(data: dict[str, Any]) -> None:
    for mutate, where in (
        (lambda d: d.update(extra="x"), "extra"),
        (lambda d: d["benchmark"].update(extra="x"), "benchmark.extra"),
        (lambda d: d["families"][0].update(extra="x"), "families.0.extra"),
        (lambda d: d["split"].update(extra="x"), "split.extra"),
        (lambda d: d["protocol"]["fixed"][0].update(extra="x"), "protocol.fixed.0.extra"),
    ):
        assert where in problems_of(broken(data, mutate))


def test_a_missing_key_is_an_error_at_every_level(data: dict[str, Any]) -> None:
    for mutate, where in (
        (lambda d: d.pop("split"), "split"),
        (lambda d: d["benchmark"].pop("version"), "benchmark.version"),
        (lambda d: d["families"][1].pop("golden_pin"), "families.1.golden_pin"),
        (lambda d: d["contamination"].pop("canary_guid"), "contamination.canary_guid"),
        (lambda d: d["environment"].pop("fingerprint"), "environment.fingerprint"),
        (lambda d: d["protocol"]["fixed"][0].pop("expect"), "protocol.fixed.0.expect"),
    ):
        assert where in problems_of(broken(data, mutate))


def test_a_value_of_the_wrong_type_is_an_error(data: dict[str, Any]) -> None:
    cases = [
        (lambda d: d["split"].update(held_out_fraction="0"), "split.held_out_fraction"),
        (lambda d: d["benchmark"].update(version=1), "benchmark.version"),
        (lambda d: d["benchmark"].update(state="draft"), "benchmark.state"),
        (lambda d: d["families"][0].update(version="1.2"), "families.0.version"),
        (lambda d: d["families"][0].update(status="released"), "families.0.status"),
        (lambda d: d["contamination"].update(canary_guid="not-a-guid"), "canary_guid"),
        (lambda d: d["split"].update(decision_id="decision ten"), "split.decision_id"),
        (lambda d: d["protocol"].update(analysis_command="analyze"), "analysis_command"),
        (lambda d: d["contamination"].update(documents=[]), "contamination.documents"),
        (lambda d: d["families"].clear(), "families"),
    ]
    for mutate, where in cases:
        assert where in problems_of(broken(data, mutate)), where


@pytest.mark.parametrize(
    "path",
    ["../outside.md", "/etc/passwd", "docs\\x.md", "C:/x.md", "docs//x.md", "./x.md", "", " x"],
)
def test_a_path_must_be_relative_and_plain(data: dict[str, Any], path: str) -> None:
    text = problems_of(broken(data, lambda d: d["versioning"].update(changelog=path)))
    assert "versioning.changelog" in text


def test_a_path_that_does_not_exist_is_found_per_section(tmp_path: Path) -> None:
    mutated = tmp_path / "card.toml"
    mutated.write_text(CARD.read_text(encoding="utf-8"), encoding="utf-8")
    edit(mutated, '"docs/THREATS_TO_VALIDITY.md"', '"docs/NO_SUCH_FILE.md"')
    card = read_card(mutated)
    assert missing_paths(card, REPO, ("environment", "protocol")) == []
    assert missing_paths(card, REPO, ("contamination",)) == [
        "contamination.documents: docs/NO_SUCH_FILE.md does not exist"
    ]
    with pytest.raises(CardError) as caught:
        load_card(mutated, root=REPO)
    assert "NO_SUCH_FILE" in str(caught.value)
    assert load_card(mutated)  # without a root only the schema is checked


def test_the_paths_of_a_draft_family_are_soft(tmp_path: Path) -> None:
    """A draft is under construction: its missing file must not fail a gate for every set."""
    mutated = tmp_path / "card.toml"
    mutated.write_text(CARD.read_text(encoding="utf-8"), encoding="utf-8")
    edit(mutated, "tests/generate/test_engine_determinism.py", "tests/generate/no_such_pin.py")
    card = read_card(mutated)
    assert missing_paths(card, REPO, ("families",)) == []
    assert missing_paths(card, REPO, ("families",), soft=True) == [
        "families.cascade-c1d1.golden_pin: tests/generate/no_such_pin.py does not exist"
    ]
    assert [p.soft for p in card_paths(card) if p.section == "families"] == [
        False, False, False, False, True, True
    ]  # fmt: skip
    with pytest.raises(CardError):
        load_card(mutated, root=REPO)  # the strict loader holds a draft to its paths too


def test_a_path_that_resolves_outside_the_repository_is_found(
    tmp_path: Path, data: dict[str, Any]
) -> None:
    """A symbolic link in the repository must not lead a gate out of it."""
    (tmp_path / "docs").mkdir()
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text("a place outside the repository\n", encoding="utf-8")
    (tmp_path / "docs" / "CHANGELOG.md").symlink_to(outside)
    found = missing_paths(parse_card(data), tmp_path, ("versioning",))
    assert any("docs/CHANGELOG.md resolves outside the repository" in item for item in found)


def test_a_policy_and_its_fraction_must_agree(data: dict[str, Any]) -> None:
    assert "public-seeds-only needs held_out_fraction = 0.0" in problems_of(
        broken(data, lambda d: d["split"].update(held_out_fraction=0.2))
    )
    assert "policy held-out needs a held_out_fraction above 0" in problems_of(
        broken(data, lambda d: d["split"].update(policy="held-out"))
    )
    ok = broken(data, lambda d: d["split"].update(policy="held-out", held_out_fraction=0.2))
    assert parse_card(ok).split.policy == "held-out"


def test_a_value_that_looks_like_a_secret_is_refused(data: dict[str, Any]) -> None:
    seed = "3" * 39  # the length of a 128-bit seed in decimal
    key = "ab12" * 16  # 64 hexadecimal digits
    text = problems_of(
        broken(data, lambda d: d["split"].update(secret_seed_custody=f"the seed is {seed}"))
    )
    assert "split.secret_seed_custody" in text and "looks like a secret" in text
    assert seed not in text  # the message never repeats the value
    text = problems_of(broken(data, lambda d: d["contamination"].update(withheld=f"key {key}")))
    assert "contamination.withheld" in text and key not in text
    ok = broken(data, lambda d: d["split"].update(reason="the public seed 20261209 is fine"))
    assert parse_card(ok)


def test_the_canary_guid_itself_is_not_mistaken_for_a_secret(data: dict[str, Any]) -> None:
    assert data["contamination"]["canary_guid"] in data["contamination"]["canary_text"]
    assert parse_card(data)


def test_families_and_fixed_settings_must_be_unique_and_sensible(data: dict[str, Any]) -> None:
    assert "declared twice" in problems_of(
        broken(data, lambda d: d["families"].append(dict(d["families"][0])))
    )
    assert "at least one calibration or frozen family" in problems_of(
        broken(data, lambda d: [f.update(status="draft") for f in d["families"]])
    )
    assert "listed twice" in problems_of(
        broken(data, lambda d: d["protocol"]["fixed"].append(dict(d["protocol"]["fixed"][0])))
    )
    for mutate, phrase in (
        (lambda d: d["protocol"]["fixed"][0].update(key="not a key"), "dotted TOML key"),
        (
            lambda d: d["protocol"]["fixed"][0].update(expect="framework-overlay"),
            "applies to source = tasks",
        ),
        (
            lambda d: next(
                f
                for f in d["protocol"]["fixed"]
                if f["source"] == "tasks" and f["expect"] == "value"
            ).update(expect="slot"),
            "has no slots",
        ),
    ):
        assert phrase in problems_of(broken(data, mutate))
    row = next(f for f in data["protocol"]["fixed"] if f["source"] == "tasks")
    nested = {**row, "key": "a[].b", "setting": "x"}
    assert "no [])" in problems_of(broken(data, lambda d: d["protocol"]["fixed"].append(nested)))


def test_a_file_that_is_not_toml_or_missing_is_a_card_error(tmp_path: Path) -> None:
    for name, content in (("bad.toml", "format = ["), ("empty.toml", "")):
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        with pytest.raises(CardError):
            read_card(path)
    with pytest.raises(CardError) as caught:
        read_card(tmp_path / "missing.toml")
    assert "cannot read the card" in str(caught.value)


def test_the_digest_follows_the_bytes_of_the_file(tmp_path: Path) -> None:
    first = tmp_path / "a.toml"
    first.write_bytes(CARD.read_bytes())
    second = tmp_path / "b.toml"
    second.write_bytes(CARD.read_bytes() + b"# one more comment\n")
    assert card_digest(first) == card_digest(CARD)
    assert card_digest(second) != card_digest(CARD)
