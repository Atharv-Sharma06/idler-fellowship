"""The round trip ``apply(inject(W*)) == W*`` and the shape of the three Worlds, over 320 plans per tier.

``inject`` removes the flags that the correction sets; ``apply`` re-flags by the rule of the
review, evaluated on the World (a sensor, a window of sessions and the tray map), so the equality
tests the rule itself, in every form.  The statement of a control or a clean instance selects
nothing.  Every World satisfies the specification of docs/ENGINE_DESIGN.md A.1.
"""

from __future__ import annotations

import pytest

from cascadebench.generate import _pure
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.corrections import c1_invalid
from cascadebench.generate.engine import factors, model
from cascadebench.seeds import DeterministicRNG

MASTERS = (20261208, 8675309)
CHUNKS = 8
PER_CHUNK = 40


def _build(master: int, pair: int, tier: str = "T1"):
    f = factors.factors_for_pair(pair, (tier,), 1)
    seed = _pure.instance_seed(master, CELL.name, CELL.version, 3 * pair, 3)
    return f, CELL.build(DeterministicRNG(seed, "render"), f, pair)


@pytest.mark.parametrize("tier", ["T1", "T2"])
@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_apply_undoes_inject_for_every_plan_and_every_form(chunk: int, tier: str) -> None:
    for k in range(PER_CHUNK):
        pair = chunk * PER_CHUNK + k
        master = MASTERS[pair % 2]
        f, built = _build(master, pair // 2, tier)
        plan, w0, truth, obs = built.plan, built.w0, built.truth, built.obs
        targets = set(plan["targets"])
        assert c1_invalid.apply(c1_invalid.inject(truth, plan), plan) == truth
        for world in (w0, truth, obs):
            model.validate_world(world)
        # inject changes the valid flag of the targets and nothing else
        for before, after in zip(
            truth["tables"]["readings"], obs["tables"]["readings"], strict=True
        ):
            if before["record_id"] in targets:
                assert (before["valid"], after["valid"]) == (False, True)
                assert {**before, "valid": True} == after
            else:
                assert before == after
        assert truth["tables"]["tray_map"] == obs["tables"]["tray_map"] == w0["tables"]["tray_map"]
        # the rule selects exactly the targets in every form of the same plan
        for form in ("ids", "rule", "join"):
            assert c1_invalid.selected_by_rule(obs, {**plan, "form": form}) == targets, form
        # the control and the clean statements select nothing, so apply is the identity
        for arm, world in (("control", obs), ("clean", w0)):
            shown = c1_invalid.arm_plan(plan, arm)
            assert c1_invalid.selected_by_rule(world, shown) == set(), arm
            assert c1_invalid.apply(world, shown) == world
        # the truth is the clean World plus the fault: offsets on the targets, a log, the review id
        for before, after in zip(
            w0["tables"]["readings"], truth["tables"]["readings"], strict=True
        ):
            if before["record_id"] in targets:
                assert after["growth_mm"] == before["growth_mm"] + plan["delta"]
            else:
                assert before == after
        assert w0["constants"]["metadata.json#review_id"] == plan["review_id"] != ""
        assert truth["constants"]["metadata.json#review_id"] == plan["review_id"] != ""
        # every plan satisfies its own structural limits
        low, high = c1_invalid.affected_bounds(f, obs["tables"]["readings"])
        assert low <= len(targets) <= high and len(plan["alternatives"]) == 7
        assert (low, high) == ((3, 8) if tier == "T1" else (low, high))
        rows = len(obs["tables"]["readings"])
        assert 48 <= rows <= 108 if tier == "T1" else 300 <= rows <= 3000
        assert plan["miss"][0] in range(plan["first"], plan["last"] + 1)
        assert not plan["first"] <= plan["false_alarm"][0] <= plan["last"]


def test_apply_is_not_a_no_op_and_a_wrong_rule_breaks_the_round_trip() -> None:
    _f, built = _build(MASTERS[0], 3)
    plan = built.plan
    assert c1_invalid.apply(built.obs, plan) != built.obs
    wrong = {**plan, "first": plan["first"] - 1}
    assert (
        c1_invalid.apply(c1_invalid.inject(built.truth, plan), {**wrong, "form": "rule"})
        != built.truth
    )


def test_a_correction_that_does_not_undo_its_injection_is_refused_by_the_cell() -> None:
    class Broken:
        """A correction whose ``apply`` forgets the flags."""

        def __getattr__(self, name):
            return getattr(c1_invalid, name)

        @staticmethod
        def apply(obs, plan):
            return obs

    cell = type(CELL).__new__(type(CELL))
    cell.__dict__.update(CELL.__dict__)
    cell.correction = Broken()
    f = factors.factors_for_pair(0, ("T1",), 1)
    seed = _pure.instance_seed(MASTERS[0], CELL.name, CELL.version, 0, 3)
    with pytest.raises(model.EngineError, match="does not undo"):
        cell.build(DeterministicRNG(seed, "render"), f, 0)
