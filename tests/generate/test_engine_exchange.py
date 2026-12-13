"""The fault is a window drawn at random from three of one shape (M4-02, decision D-20).

The independent review of 1.1.0 recovered the invalid readings of 92% of the T1 and 91% of the T2
corrections from ``data/readings.csv``, ``data/tray_map.csv`` and ``data/sensor_log.csv`` alone: the
fault carried tray-map conditions and a stray high log entry that its two look-alikes did not.  The
plan now draws three windows by one procedure under the same conditions and names one of them the
fault by a draw that reads nothing of the data, so nothing that a reader can compute separates the
fault from a look-alike and the best data-only reader solves about one correction in three.

* **By construction.**  With the same World, the plan for each of the three possible faults gives the
  same observed data (readings, tray map and sensor log are equal); only the review differs.
* **By measurement.**  Every property of a window that the three CSV files give a reader
  (``engine/exchange.py``: shape and place, the tray map, the statistics of its readings, what its
  removal would do, its entries in the log and every other large entry in relation to it, its
  relations to the other windows) is distributed like the look-alikes' (Holm-corrected two-sample
  tests), and the position of the fault among the three under every ordering by such a property is
  uniform (a permutation test over all the orderings at once).  The same tests reject a "fault"
  that is the strongest window, which shows their power; the documented run is 2,000 plans of each
  tier (``scripts/engine_exchange.py``, docs/ENGINE.md section 15.1).
"""

from __future__ import annotations

import functools

import exchange_support as ex
import pytest

from cascadebench.generate import _pure
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.corrections import c1_invalid
from cascadebench.generate.engine import audit, exchange, factors
from cascadebench.generate.engine.cell import review_label
from cascadebench.seeds import DeterministicRNG
from cascadebench.stats.proportions import binomial_interval

MASTER = 20261301
COUNTS = {"T1": 400, "T2": 80}
ALPHA = 0.001


def _stream(pair: int) -> tuple[factors.Factors, DeterministicRNG]:
    f = factors.factors_for_pair(pair, CELL.tiers, CELL.category)
    seed = _pure.instance_seed(MASTER, CELL.name, CELL.version, 3 * pair, 3)
    return f, DeterministicRNG(seed, "render")


@functools.cache
def _plans(tier: str) -> list[list[dict]]:
    out = []
    for pair in audit.pairs_of(tier, COUNTS[tier]):
        f, rng = _stream(pair)
        built = CELL.build(rng, f, pair)
        out.append(exchange.plan_features(built.obs, built.plan))
    return out


@pytest.mark.parametrize("tier", ["T1", "T2"])
def test_the_observed_data_do_not_depend_on_which_window_is_the_fault(tier: str) -> None:
    """The same World and the same three windows: whichever one is the fault, the readings, the
    tray map and the sensor log of the agent's workspace are equal (the proof by construction)."""
    for pair in audit.pairs_of(tier, 12):
        f, rng = _stream(pair)
        attempt = CELL.build(rng, f, pair).design["attempt"]
        w0 = CELL.scenario.draw(rng.spawn("world", attempt), f, pair, review_label(pair))
        plans = [c1_invalid.plan(rng.spawn("plan"), w0, f, attempt, fault=j) for j in range(3)]
        observed = []
        for plan in plans:
            assert plan is not None
            plan["review_id"] = review_label(pair)
            truth = c1_invalid.truth(c1_invalid.clean(w0, plan), plan)
            observed.append(c1_invalid.inject(truth, plan)["tables"])
        for tables in observed[1:]:
            for name in ("readings", "tray_map", "sensor_log"):
                assert tables[name] == observed[0][name], (pair, name)
        windows = [
            {tuple(p["targets"]), *(tuple(w["ids"]) for w in p["background"])} for p in plans
        ]
        assert windows[0] == windows[1] == windows[2] and len(windows[0]) == 3, pair
        assert len({tuple(p["targets"]) for p in plans}) == 3, pair  # each window is a fault once


@pytest.mark.parametrize("tier", ["T1", "T2"])
def test_every_computable_feature_of_the_fault_is_distributed_like_the_look_alikes(
    tier: str,
) -> None:
    result = ex.analyse(_plans(tier), alpha=ALPHA, permutations=1000)
    assert result["features"] >= 55 and result["orderings"] >= 25
    assert result["holm_rejected"] == [], (tier, result["smallest_feature_p"])
    assert result["position_holm_rejected"] == [], tier
    assert result["position_p"] > 0.01, (tier, result["position_worst_ordering"])


@pytest.mark.parametrize("tier", ["T1", "T2"])
def test_the_tests_reject_a_fault_that_is_the_strongest_window(tier: str) -> None:
    """Power: the review's kind of leak (the fault stands out) is rejected, at either tier."""
    plans = _plans(tier)
    strongest = [max(range(3), key=lambda j: p[j]["strength"]) for p in plans]
    result = ex.analyse(plans, strongest, alpha=ALPHA, permutations=1000)
    assert len(result["holm_rejected"]) >= 8, result["holm_rejected"]
    assert result["position_p"] <= 0.01 and result["fault_strongest_share"] == 1.0


@pytest.mark.parametrize("tier", ["T1", "T2"])
def test_the_tests_reject_a_fault_that_the_log_and_the_tray_map_pick_out(tier: str) -> None:
    """Power against the second leak of the review: the window with the most stray log entries
    that fit it (the alarm that was tied to the fault alone), or the one that the tray map tells
    apart from the most wrong readings."""
    plans = _plans(tier)
    for feature in ("n_ratio_cells_outside", "n_distinct_map_alts"):
        picked = [  # the largest value, ties by the place in the register: a rule of the data only
            max(range(3), key=lambda j: (p[j][feature], p[j]["first"], p[j]["sensor_index"]))
            for p in plans
        ]
        result = ex.analyse(plans, picked, alpha=ALPHA, permutations=1000)
        assert result["holm_rejected"] or result["position_p"] <= 0.01, feature


@pytest.mark.parametrize("tier", ["T1", "T2"])
def test_the_fault_is_the_strongest_of_its_three_windows_one_time_in_three(tier: str) -> None:
    plans = _plans(tier)
    strongest = sum(
        max(range(3), key=lambda j: p[j]["strength"]) == 0 for p in plans
    )  # the fault is window 0 of the list
    interval = binomial_interval(strongest, len(plans), confidence=0.999)
    assert interval.lo <= 1 / 3 <= interval.hi, (strongest, len(plans))
