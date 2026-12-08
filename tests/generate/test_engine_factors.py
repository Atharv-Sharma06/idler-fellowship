"""Factors: the pair-to-factors function, the 54-pair balanced cycle and the tier gate.

The T1 cycle is the 18-combination cycle of ``fertilizer-pipeline`` 1.0.0 (compared with its frozen
function); the T2 and T3 cycles have no aliased factors and no empty pairwise cell over the 54
pairs of the three tiers; a cell asked for an unimplemented tier fails with a clear error.
"""

from __future__ import annotations

import itertools
from collections import Counter

import pytest

from cascadebench.generate.engine import factors, model
from cascadebench.generate.families import fertilizer_pipeline_core as v100

ALL = ("T1", "T2", "T3")
#: Recorded factors that are functions of the tier by design (docs/ENGINE_DESIGN.md A.5).
BY_TIER = {"partner", "code_fault", "long_stage"}


def _record(pair: int, category: int = 1) -> dict:
    return factors.factors_for_pair(pair, ALL, category).as_params()


def test_the_t1_cycle_is_the_pipeline_cycle() -> None:
    for pair in range(54):
        f = factors.factors_for_pair(pair, ("T1",))
        old = v100.factors_for_pair(pair)
        assert (f.depth, f.branches) == (old["dependency_depth"], old["branches"])
        assert f.form == {"ids": "ids", "range": "rule", "join": "join"}[old["correction_form"]]
        assert f.tier == model.Tier("T1")
    combos = {
        (f.depth, f.branches, f.form)
        for f in (factors.factors_for_pair(p, ("T1",)) for p in range(18))
    }
    assert len(combos) == 18


def test_every_six_consecutive_t1_pairs_from_a_multiple_of_six_are_balanced() -> None:
    for start in (0, 6, 12, 18, 24):
        rows = [factors.factors_for_pair(p, ("T1",)) for p in range(start, start + 6)]
        assert Counter(f.depth for f in rows) == {3: 2, 4: 2, 5: 2}
        assert Counter(f.form for f in rows) == {"ids": 2, "rule": 2, "join": 2}
        assert Counter(f.branches for f in rows) == {1: 3, 2: 3}


def test_the_tier_is_a_fixed_function_of_the_pair_index() -> None:
    assert [factors.position_in_tier(p, ALL)[0] for p in range(6)] == ["T1", "T2", "T3"] * 2
    assert factors.position_in_tier(7, ALL) == ("T2", 2)
    assert factors.position_in_tier(7, ("T1",)) == ("T1", 7)
    for pair in range(54):
        assert factors.factors_for_pair(pair, ALL) == factors.factors_for_pair(pair, ALL)
    with pytest.raises(ValueError):
        factors.position_in_tier(-1)


def test_the_54_pair_cycle_has_18_pairs_per_tier_and_repeats() -> None:
    records = [_record(p) for p in range(54)]
    assert Counter(r["tier"] for r in records) == {"T1": 18, "T2": 18, "T3": 18}
    assert [_record(p + 54) for p in range(54)] == records
    for tier in ALL:
        combos = {
            (r["dependency_depth"], r["branches"], r["correction_form"], r["rows_class"],
             r["cache_key"], r["hidden_dependents"])
            for r in records
            if r["tier"] == tier
        }  # fmt: skip
        assert len(combos) >= (18 if tier == "T1" else 16), tier


def test_no_two_recorded_factors_are_aliased_and_every_pairwise_cell_is_filled() -> None:
    """Within each tier no factor is a function of another and no cross-table cell is empty."""
    records = [_record(p) for p in range(54)]
    free = {
        "T1": ["dependency_depth", "branches", "correction_form"],
        "T2": ["dependency_depth", "branches", "correction_form", "rows_class", "cache_key",
               "hidden_dependents"],
        "T3": ["dependency_depth", "branches", "correction_form", "rows_class", "cache_key",
               "hidden_dependents"],
    }  # fmt: skip
    for tier, names in free.items():
        rows = [r for r in records if r["tier"] == tier]
        for left, right in itertools.combinations(names, 2):
            table = Counter((r[left], r[right]) for r in rows)
            levels_left = {r[left] for r in rows}
            levels_right = {r[right] for r in rows}
            assert len(table) == len(levels_left) * len(levels_right), (tier, left, right, table)
            for a, b in ((left, right), (right, left)):  # neither determines the other
                for value in {r[a] for r in rows}:
                    assert len({r[b] for r in rows if r[a] == value}) > 1, (tier, a, b, value)
    # across the whole cycle the by-tier factors are the only ones that are functions of another
    names = [n for n in records[0] if n not in BY_TIER]
    for left, right in itertools.combinations(names, 2):
        if {left, right} == {"tier", "rows_class"}:
            continue
        mapping: dict = {}
        for r in records:
            mapping.setdefault(r[left], set()).add(r[right])
        assert not all(len(v) == 1 for v in mapping.values()) or left in ("tier",), (left, right)


def test_the_t2_and_t3_parameters_follow_their_tiers() -> None:
    for pair in range(54):
        r = _record(pair)
        if r["tier"] == "T1":
            assert (r["rows_class"], r["cache_key"], r["hidden_dependents"]) == ("-", "-", 0)
            assert (r["partner"], r["code_fault"], r["long_stage"]) == ("-", "-", False)
        else:
            assert r["rows_class"] in ("S", "M", "L") and r["cache_key"] in ("name", "name_rows")
            assert r["hidden_dependents"] in (1, 2) and r["long_stage"] is False
        if r["tier"] == "T3":
            assert r["partner"] == "criterion" and r["code_fault"] == "lite"
            assert r["correction_form"] in ("join", "inference")
        if r["tier"] == "T2":
            assert r["correction_form"] in ("rule", "join") and r["partner"] == "-"
    assert _record(5, category=7)["partner"] == "units"
    assert factors.factors_for_pair(5, ALL, 7).tier.partner == "units"


def test_a_factor_record_round_trips_and_stays_in_the_vocabulary() -> None:
    vocabulary = factors.metadata_vocabulary()
    for pair in range(54):
        f = factors.factors_for_pair(pair, ALL)
        record = f.as_params()
        assert model.Factors.from_params(record) == f
        for key, value in record.items():
            assert value in vocabulary[key], (key, value)


def test_a_request_for_an_unimplemented_tier_fails_with_a_clear_error() -> None:
    assert factors.require_implemented(("T1",)) == ("T1",)
    for bad in (("T2",), ("T1", "T3"), ("T1", "T2", "T3")):
        with pytest.raises(model.UnimplementedTier, match="not implemented"):
            factors.require_implemented(bad)
    for malformed in ((), ("T1", "T1"), ("T4",)):
        with pytest.raises(model.UnimplementedTier):
            factors.require_implemented(malformed)
    from cascadebench.generate.cells import c1d1
    from cascadebench.generate.scenarios import d1_growth_spec

    for pair in (1, 2):  # a T2 and a T3 pair: the scenario has no optional artifacts for them yet
        f = factors.factors_for_pair(pair, ALL)
        with pytest.raises(model.UnimplementedTier, match="optional artifacts"):
            d1_growth_spec.artifact_specs(f)
    assert d1_growth_spec.optional_artifacts(factors.factors_for_pair(0, ("T1",))) == []
    # a request that reaches the renderer with the parameters of a T2 pair is refused as well
    params = {"pair": 1, "arm": "correction", "correction_required": True}
    params |= factors.factors_for_pair(1, ALL).as_params()
    assert params["tier"] == "T2"
    from cascadebench.seeds import DeterministicRNG

    with pytest.raises(model.UnimplementedTier, match="M4 and M5"):
        c1d1.CELL.render(params, DeterministicRNG(1, "render"))
    assert c1d1.TIERS_ENABLED == ("T1",)
    with pytest.raises(model.UnimplementedTier, match="M4"):
        c1d1.Cell(
            slug="c1d1",
            scenario=c1d1.CELL.scenario,
            scenario_verify=c1d1.CELL.scenario_verify,
            correction=c1d1.CELL.correction,
            correction_verify=c1d1.CELL.correction_verify,
            tiers=("T1", "T2"),
        )
