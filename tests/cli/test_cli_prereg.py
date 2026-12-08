"""The preregistration file: the template, the strict schema and the hash."""

from __future__ import annotations

import hashlib
import re

import pytest
from cli_helpers import REPO

from cascadebench.cli.prereg import (
    PREREG_KEYS,
    PREREG_SCHEMA,
    PreregError,
    describe,
    load_prereg,
    parse_prereg,
)

TEMPLATE = REPO / "configs" / "prereg" / "pilot-v1.toml"

#: The numbers the review's P3, P5, P9 and P11 call [owner], as proposed.
PROPOSED = {
    "confidence": 0.95,
    "attempts_per_cell": 3,
    "min_valid_attempts": 2,
    "min_analysable_cell_fraction": 0.90,
    "max_unresolved_infra_fraction": 0.10,
    "support_lower_bound": 0.60,
    "support_min_valid_trials": 18,
    "support_min_pairs": 6,
    "saturation_min_failure_free_pairs": 73,
    "primary_invalid_policy": "exclude",
    "sensitivity_invalid_policy": "count_as_zero",
    "interval": "wilson_effective",
}


def good_text() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def replace(text: str, key: str, value: str) -> str:
    """Set ``key`` to the TOML literal ``value`` on its (single) assignment line."""
    pattern = re.compile(rf"^{key} = .*$", re.MULTILINE)
    assert len(pattern.findall(text)) == 1, key
    return pattern.sub(lambda _: f"{key} = {value}", text)


def problems_of(text: str) -> list[str]:
    with pytest.raises(PreregError) as caught:
        parse_prereg(text.encode("utf-8"), source="test")
    return caught.value.problems


def test_the_template_holds_exactly_the_proposed_numbers() -> None:
    prereg = load_prereg(TEMPLATE)
    values = prereg.values()
    assert values["schema"] == PREREG_SCHEMA == "cascadebench.prereg/1"
    assert {k: values[k] for k in PROPOSED} == PROPOSED
    assert set(values) == set(PREREG_KEYS) == {"schema", "purpose", *PROPOSED}
    assert list(values) == list(PREREG_KEYS)  # the key order is part of the contract
    assert "pilot" in prereg.purpose.lower() and "\n" not in prereg.purpose
    assert prereg.source == str(TEMPLATE)


def test_the_hash_is_the_sha256_of_the_files_bytes() -> None:
    raw = TEMPLATE.read_bytes()
    assert load_prereg(TEMPLATE).sha256 == hashlib.sha256(raw).hexdigest()
    # a changed number is a different preregistration
    other = replace(good_text(), "support_min_pairs", "7").encode()
    assert parse_prereg(other).sha256 != load_prereg(TEMPLATE).sha256
    # and so is a changed comment: the hash is of the bytes
    assert parse_prereg(raw + b"# x\n").sha256 != load_prereg(TEMPLATE).sha256


def test_the_template_says_the_owner_may_change_each_number_before_the_freeze() -> None:
    text = good_text()
    assert "BEFORE THE FREEZE" in text and "different preregistration" in text
    lines = text.splitlines()
    for key in (
        "confidence",
        "attempts_per_cell",
        "min_valid_attempts",
        "min_analysable_cell_fraction",
        "max_unresolved_infra_fraction",
        "support_lower_bound",
        "support_min_valid_trials",
        "support_min_pairs",
        "saturation_min_failure_free_pairs",
    ):
        at = next(i for i, line in enumerate(lines) if line.startswith(f"{key} = "))
        block = []
        i = at - 1
        while i >= 0 and lines[i].startswith("#"):
            block.append(lines[i])
            i -= 1
        assert any("[owner]" in line for line in block), f"{key} has no [owner] comment"


def test_every_key_is_required_and_an_unknown_key_is_rejected() -> None:
    text = good_text()
    for key in PREREG_KEYS:
        if key == "purpose":
            without = re.sub(r'^purpose = """.*?"""$', "", text, flags=re.MULTILINE | re.DOTALL)
        else:
            without = re.sub(rf"^{key} = .*$", "", text, flags=re.MULTILINE)
        problems = problems_of(without)
        assert any("missing key" in p and key in p for p in problems), key
    problems = problems_of(text + "\nsupport_min_pair = 6\n")
    assert any("unknown key" in p and "support_min_pair" in p for p in problems)
    assert any("strict" in p for p in problems)


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("confidence", "0.3"),
        ("confidence", "1.0"),
        ("confidence", '"0.95"'),
        ("attempts_per_cell", "0"),
        ("attempts_per_cell", "2.5"),
        ("attempts_per_cell", "true"),
        ("min_valid_attempts", "0"),
        ("min_analysable_cell_fraction", "0"),
        ("min_analysable_cell_fraction", "1.5"),
        ("max_unresolved_infra_fraction", "1"),
        ("max_unresolved_infra_fraction", "-0.1"),
        ("support_lower_bound", "1"),
        ("support_lower_bound", "0"),
        ("support_min_valid_trials", "-3"),
        ("support_min_pairs", '"six"'),
        ("saturation_min_failure_free_pairs", "0"),
        ("primary_invalid_policy", '"count_as_zero"'),
        ("sensitivity_invalid_policy", '"exclude"'),
        ("primary_invalid_policy", '"zero"'),
        ("interval", '"t"'),
        ("interval", "1"),
        ("schema", '"cascadebench.prereg/2"'),
    ],
)
def test_values_of_the_wrong_type_or_range_are_rejected(key: str, bad: str) -> None:
    problems = problems_of(replace(good_text(), key, bad))
    assert any(key in p for p in problems), problems


@pytest.mark.parametrize("bad", ['"   "', "3", '""'])
def test_a_purpose_that_is_not_text_is_rejected(bad: str) -> None:
    text = re.sub(r'^purpose = """.*?"""$', f"purpose = {bad}", good_text(), flags=re.M | re.S)
    assert any("purpose" in p for p in problems_of(text))


def test_a_threshold_that_could_never_be_met_is_rejected() -> None:
    text = replace(good_text(), "min_valid_attempts", "4")
    assert any("above attempts_per_cell" in p for p in problems_of(text))


def test_every_problem_is_listed_at_once() -> None:
    text = replace(replace(good_text(), "confidence", "2"), "support_min_pairs", "0")
    problems = problems_of(text + "\nextra = 1\n")
    assert len(problems) >= 3
    error = PreregError("f", problems)
    assert "confidence" in str(error) and "support_min_pairs" in str(error)


def test_integers_are_accepted_where_a_fraction_may_be_zero_or_one() -> None:
    text = replace(good_text(), "max_unresolved_infra_fraction", "0")
    assert parse_prereg(text.encode()).max_unresolved_infra_fraction == 0.0
    text = replace(good_text(), "min_analysable_cell_fraction", "1")
    assert parse_prereg(text.encode()).min_analysable_cell_fraction == 1.0


@pytest.mark.parametrize(
    "raw", [b"\xff\xfe not utf-8", b"confidence = = 1", b"a = 1\na = 2\n", b"[table]\nx = 1\n"]
)
def test_bytes_that_are_not_a_valid_schema_document_are_rejected(raw: bytes) -> None:
    with pytest.raises(PreregError):
        parse_prereg(raw)


def test_a_missing_file_is_an_error_not_a_default(tmp_path) -> None:
    with pytest.raises(PreregError, match="cannot be read"):
        load_prereg(tmp_path / "nope.toml")


def test_the_description_block() -> None:
    off = describe(None)
    assert off["status"] == "exploratory" and off["sha256"] is None and off["values"] is None
    assert "NOT preregistered" in off["note"]
    on = describe(load_prereg(TEMPLATE))
    assert on["status"] == "preregistered" and len(on["sha256"]) == 64
    assert on["values"]["support_min_pairs"] == 6
