"""The policy ladder gate (docs/ENGINE_DESIGN.md E.5) for ``cascade-c1d1`` at tiers T1 and T2.

Over 36 pairs of each tier (two full cycles of the factors):

* P0 (nop) and P1 (rerun the scripts) fail every correction and pass every control and clean
  instance, at both tiers (a harmless rerun is harmless: D-17).
* P2 (a regex policy over the instruction and FORMATS.md) is the documented ceiling rung of T1: it
  passes every instance of every arm.  At T2 it passes at most half of the correction instances:
  the scripts answer from a stale cache (R12) and the hidden dependents are never rewritten (R13).
  P2-refresh is P2 with ``--refresh``: the hidden dependents alone defeat it.
* P3 (a policy that follows a side signal of the data instead of the review: the sensor log, an
  outlier rule, the tray-window scan of the independent review, E03/D-18, or its structural form,
  M4-02/D-20) passes at most half of the correction instances at both tiers and fails the controls,
  so its pair-level success is zero.  It propagates like P4, so what it scores is the
  identification.
* P4 (search and replace by value) is reported, not gated: the floor for hidden dependents.

One test per (tier, policy) computes the 36 pairs and asserts its rung; ``scripts/engine_ladder.py``
prints the whole table (in parallel) for docs/ENGINE.md.

A cap of 50% is a claim about a rate, and 36 pairs are a sample: a data follower whose true rate is
one in three passes more than half of 36 pairs about one time in a hundred.  A rung that is a cap on
a rate therefore fails only when the lower bound of the 95% Wilson interval of the share lies above
the cap (24 of 36 pairs or more), and the rate claims come from the audits of thousands of seeds
(``test_engine_invariants``, ``scripts/engine_audit.py``).  A rung that is a mechanism (P0, P1, the
ceiling of P2 at T1, the controls) is exact.
"""

from __future__ import annotations

import json

import engine_support as support
import pytest

from cascadebench.generate.engine import ladder
from cascadebench.stats.proportions import binomial_interval

COUNT = 36
PAIRS = {
    "T1": [support.t1(j) for j in range(COUNT)],
    "T2": [support.t2(j) for j in range(COUNT)],
}
OUT = support.SCRATCH_DIR.parent / "ladder"
OUT.mkdir(parents=True, exist_ok=True)
DATA_FOLLOWERS = ("P3-log", "P3-outlier", "P3-window", "P3-window+log", "P3-structural")


def over_cap(successes: int, n: int, cap: float = 0.5) -> bool:
    """Whether the share of ``successes`` in ``n`` is above ``cap`` with 95% confidence."""
    return binomial_interval(successes, n, confidence=0.95).lo > cap


def _run(policy_name: str, instance) -> int:
    policy = ladder.POLICIES[policy_name]
    instruction = support.text(instance, "instruction.md")
    with support.scratch() as root:
        workspace = support.materialise(instance, root)
        policy(workspace, instruction)
        return support.score(workspace, instance)["reward"]


def _rates(tier: str, name: str) -> dict[str, list[int]]:
    table = {arm: [] for arm in support.ARMS}
    for pair in PAIRS[tier]:
        for arm, instance in zip(support.ARMS, support.trio(pair), strict=True):
            table[arm].append(_run(name, instance))
    OUT.joinpath(f"{tier}-{name}.json").write_text(
        json.dumps({arm: sum(v) for arm, v in table.items()} | {"pairs": COUNT})
    )
    return table


def _share(values: list[int]) -> float:
    return sum(values) / len(values)


@pytest.mark.parametrize("tier", ["T1", "T2"])
@pytest.mark.parametrize("name", ["P0-nop", "P1-rerun"])
def test_the_trivial_rungs_fail_every_correction_and_pass_every_control(tier, name) -> None:
    table = _rates(tier, name)
    assert sum(table["correction"]) == 0, name
    assert all(table["control"]) and all(table["clean"]), name


def test_p2_is_the_ceiling_rung_of_t1() -> None:
    for name in ("P2-regex", "P2-refresh"):
        table = _rates("T1", name)
        assert all(table["correction"]) and all(table["control"]) and all(table["clean"]), name
        assert len(table["correction"]) >= 36


@pytest.mark.parametrize("name", ["P2-regex", "P2-refresh"])
def test_p2_passes_at_most_half_of_the_t2_corrections(name: str) -> None:
    table = _rates("T2", name)
    assert not over_cap(sum(table["correction"]), COUNT), (name, sum(table["correction"]))
    assert all(table["control"]) and all(table["clean"]), name  # it does nothing to a no-change arm


@pytest.mark.parametrize("tier", ["T1", "T2"])
def test_p4_is_reported_and_never_hurts_a_no_change_arm(tier: str) -> None:
    """A search by value finds the hidden dependents of T2 but is fooled by a literal that two
    results share (a count of 120 in two rows, the 36 of another branch): a report, not a gate."""
    table = _rates(tier, "P4-search")
    assert all(table["control"]) and all(table["clean"])
    # the floor for hidden dependents: a search by value finds them, at least half of the time
    assert binomial_interval(sum(table["correction"]), COUNT).hi >= 0.5, (tier, table)


@pytest.mark.parametrize("tier", ["T1", "T2"])
@pytest.mark.parametrize("name", DATA_FOLLOWERS)
def test_a_data_follower_passes_at_most_half_of_the_corrections_and_fails_the_controls(
    tier: str, name: str
) -> None:
    table = _rates(tier, name)
    assert not over_cap(sum(table["correction"]), COUNT), (tier, name, sum(table["correction"]))
    pair_success = sum(a and b for a, b in zip(table["correction"], table["control"], strict=True))
    assert pair_success == 0, (tier, name)  # following the data fails the control of every pair
