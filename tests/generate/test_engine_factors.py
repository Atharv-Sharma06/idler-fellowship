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
        if {left, right} == {"hidden_carriers", "hidden_dependents"}:
            continue  # the carriers are chosen among the sets of the right size
        mapping: dict = {}
        for r in records:
            mapping.setdefault(r[left], set()).add(r[right])
        assert not all(len(v) == 1 for v in mapping.values()) or left in ("tier",), (left, right)


def test_the_t2_and_t3_parameters_follow_their_tiers() -> None:
    for pair in range(54):
        r = _record(pair)
        if r["tier"] == "T1":
            assert (r["rows_class"], r["cache_key"], r["hidden_dependents"]) == ("-", "-", 0)
            assert r["hidden_carriers"] == "-"
            assert (r["partner"], r["code_fault"], r["long_stage"]) == ("-", "-", False)
        else:
            assert r["rows_class"] in ("S", "M", "L") and r["cache_key"] in ("name", "name_rows")
            assert r["hidden_dependents"] in (1, 2) and r["long_stage"] is False
            carriers = r["hidden_carriers"].split("+")
            assert len(carriers) == r["hidden_dependents"] and len(set(carriers)) == len(carriers)
            assert set(carriers) <= {"methods", "export", "readme"}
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
    assert factors.require_implemented(("T1", "T2")) == ("T1", "T2")
    for bad in (("T3",), ("T1", "T3"), ("T1", "T2", "T3")):
        with pytest.raises(model.UnimplementedTier, match="not implemented"):
            factors.require_implemented(bad)
    for malformed in ((), ("T1", "T1"), ("T4",)):
        with pytest.raises(model.UnimplementedTier):
            factors.require_implemented(malformed)
    from cascadebench.generate.cells import c1d1
    from cascadebench.generate.scenarios import d1_growth_spec
    from cascadebench.seeds import DeterministicRNG

    # the scenario refuses the T3 factors (a pair that no cell can request builds none)
    f3 = factors.factors_for_pair(2, ALL)
    assert f3.tier.name == "T3"
    with pytest.raises(model.UnimplementedTier, match="M5"):
        d1_growth_spec.artifact_specs(f3)
    assert d1_growth_spec.optional_artifacts(factors.factors_for_pair(0, ("T1", "T2"))) == []
    assert c1d1.TIERS_ENABLED == ("T1", "T2")
    # a pair of T3 is refused by the cell with the pair, the tier and the milestone in the message
    for pair in (2, 5, 8, 53):
        with pytest.raises(model.UnimplementedTier, match=rf"pair {pair} is a T3 pair.*M5"):
            c1d1.CELL.sample_params(3 * pair, DeterministicRNG(1, "params"))
    for pair in (0, 1, 3, 4):  # T1 and T2 pairs are accepted
        params = c1d1.CELL.sample_params(3 * pair + 1, DeterministicRNG(1, "params"))
        assert params["tier"] == ("T1", "T2")[pair % 3]
    # a cell may not enable T3 before it is built
    with pytest.raises(model.UnimplementedTier, match="M5"):
        c1d1.Cell(
            slug="c1d1",
            scenario=c1d1.CELL.scenario,
            scenario_verify=c1d1.CELL.scenario_verify,
            correction=c1d1.CELL.correction,
            correction_verify=c1d1.CELL.correction_verify,
            tiers=("T1", "T2", "T3"),
        )


def test_pair_indices_lists_the_instances_of_the_pairs_whose_tier_is_built() -> None:
    assert factors.pair_indices(range(6)) == [0, 1, 2, 3, 4, 5, 9, 10, 11, 12, 13, 14]
    assert factors.pair_indices(range(6), ("T1",)) == [
        3 * p + r for p in (0, 1, 2, 3, 4, 5) for r in range(3)
    ]
    assert all((i // 3) % 3 != 2 for i in factors.pair_indices(range(60)))
    assert len(factors.pair_indices(range(60))) == 3 * 40


CARRIERS = ("export", "readme", "methods")
OTHER_FACTORS = ("dependency_depth", "branches", "correction_form", "rows_class", "cache_key")


def _t2_rows(pairs: int) -> list[dict]:
    """The factor records of the first ``pairs`` pairs of tier T2 (pair ``3j + 1``)."""
    return [factors.factors_for_pair(3 * j + 1, ALL).as_params() for j in range(pairs)]


def _has(row: dict, carrier: str) -> bool:
    return carrier in row["hidden_carriers"].split("+")


def test_each_carrier_is_in_half_of_the_t2_pairs_and_the_table_repeats() -> None:
    """Decision D-19: over 72 pairs (four cycles) each carrier is in exactly half of them; with one
    dependent each carrier is the dependent equally often, with two each pair of carriers is."""
    rows = _t2_rows(72)
    assert len(rows) == 72 and rows[:18] == rows[18:36] == rows[36:54] == rows[54:72]
    for carrier in CARRIERS:
        assert sum(_has(r, carrier) for r in rows) == 36, carrier
    one = Counter(r["hidden_carriers"] for r in rows if r["hidden_dependents"] == 1)
    two = Counter(r["hidden_carriers"] for r in rows if r["hidden_dependents"] == 2)
    assert one == {"export": 12, "readme": 12, "methods": 12}
    assert two == {"methods+readme": 12, "export+readme": 12, "methods+export": 12}


def test_the_presence_of_a_carrier_says_nothing_about_another_factor() -> None:
    """M4-01: within every level of the depth, the branches, the form, the rows class and the cache
    key, each carrier is in the share of the pairs that the number of dependents gives it (the
    sum of the dependents of the level divided by three: half, when the level holds as many pairs of
    one dependent as of two).  The first table had the README block in 10 of the 12 join tasks."""
    rows = _t2_rows(72)
    for name in OTHER_FACTORS:
        for level in sorted({r[name] for r in rows}, key=str):
            group = [r for r in rows if r[name] == level]
            expected = sum(r["hidden_dependents"] for r in group) / 3
            for carrier in CARRIERS:
                count = sum(_has(r, carrier) for r in group)
                assert abs(count - expected) <= 0.1 * len(group), (name, level, carrier, count)
                assert 0.35 <= count / len(group) <= 0.65, (name, level, carrier, count)
    for level in (1, 2):  # and within the number of dependents itself, exactly
        group = [r for r in rows if r["hidden_dependents"] == level]
        for carrier in CARRIERS:
            assert sum(_has(r, carrier) for r in group) == len(group) * level // 3
    join = [r for r in rows if r["correction_form"] == "join"]
    assert 0.4 <= sum(_has(r, "readme") for r in join) / len(join) <= 0.6


def test_no_two_carriers_are_aliased_and_no_cross_table_cell_is_empty() -> None:
    rows = _t2_rows(18)
    for name in (*OTHER_FACTORS, "hidden_dependents"):
        levels = {r[name] for r in rows}
        for carriers in {r["hidden_carriers"] for r in rows}:
            seen = {r[name] for r in rows if r["hidden_carriers"] == carriers}
            if name != "hidden_dependents":  # a set of carriers has the size of its dependents
                assert len(seen) >= 2, (name, carriers)
        for level in levels:  # no single level of another factor fixes the carriers
            assert len({r["hidden_carriers"] for r in rows if r[name] == level}) > 1
        for carrier in CARRIERS:  # a carrier is present and absent in every level
            for level in levels:
                group = [_has(r, carrier) for r in rows if r[name] == level]
                assert any(group) and not all(group), (name, level, carrier)
