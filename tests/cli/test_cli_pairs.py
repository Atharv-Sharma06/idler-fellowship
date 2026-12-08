"""The pair-level analysis (``cascadebench.cli.pairs``) on synthetic rows: no Docker, no model."""

from __future__ import annotations

import itertools
import json
import math
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pairs_helpers import (
    all_pass,
    control_task,
    correction_task,
    pair_rows,
    plan_units,
    row,
)

from cascadebench.cli.pairs import (
    ARMS,
    POLICIES,
    analyse_condition,
    arm_of,
    build_cells,
    find_pairs,
    is_valid_attempt,
    natural_key,
    pair_of,
    pair_state,
    trial_accounting,
    trial_id,
)
from cascadebench.stats import condition_mean, wilson_effective_interval

EXCLUDE, ZERO = POLICIES


def analyse(
    rows: list[dict[str, Any]],
    condition: str = "local-qwen",
    *,
    attempts: int = 3,
    min_valid: int = 2,
    plan: list[dict[str, Any]] | None = None,
    stops: dict[str, str] | None = None,
) -> dict[str, Any]:
    structure = find_pairs(rows)
    cells = build_cells(
        rows,
        structure,
        conditions=[condition],
        attempts_planned=attempts,
        plan_units=plan,
        unit_stops=stops,
    )
    mine = [c for c in cells if c.condition == condition]
    return analyse_condition(mine, min_valid_attempts=min_valid, confidence=0.95, seed=7)


def test_all_pass_reproduces_the_reviews_lower_bound_and_is_degenerate() -> None:
    result = analyse(pair_rows("local-qwen", all_pass(6)))[EXCLUDE]
    for arm in ARMS:
        block = result["arms"][arm]
        assert (block["pairs"], block["valid_trials"], block["successes"]) == (6, 18, 18)
        assert block["mean"] == 1.0 and block["hi"] == 1.0
        # review section 6.2: every trial passing gives a 0.61 lower bound at 6 pairs
        assert block["lo"] == pytest.approx(6 / (6 + 1.959964**2), abs=1e-4)
        assert block["lo"] == pytest.approx(0.61, abs=0.005)
        assert block["degenerate"] and block["n_eff"] == 6.0
        assert "same rate" in block["degenerate_reason"]
        assert block["failure_free_pairs"] == 6 and block["pairs_all_pass"] == 6
        assert block["method"] == "wilson-effective"
    assert result["joint"]["mean"] == 1.0 and result["joint"]["pairs_both_always_pass"] == 6
    youden = result["youden"]
    assert youden["j"] == 1.0 and youden["degenerate"] and youden["lo"] is None
    assert "equal" in youden["degenerate_reason"]
    assert youden["sign_flip_p"] == 2 / 2**6 and youden["sign_flip_exact"]
    assert result["profile"]["two_by_two"]["correction_pass"]["control_pass"] == 6
    assert result["profile"]["pairs_with_a_tied_arm"] == 0


def test_all_fail() -> None:
    result = analyse(pair_rows("local-qwen", {k: ([0.0] * 3, [0.0] * 3) for k in range(6)}))
    block = result[EXCLUDE]["arms"]["correction"]
    assert block["mean"] == 0.0 and block["lo"] == 0.0
    assert block["hi"] == pytest.approx(1.959964**2 / (6 + 1.959964**2), abs=1e-4)
    assert block["pairs_all_fail"] == 6 and block["failure_free_pairs"] == 0
    assert result[EXCLUDE]["youden"]["j"] == -1.0 and result[EXCLUDE]["youden"]["degenerate"]
    assert result[EXCLUDE]["profile"]["two_by_two"]["correction_fail"]["control_fail"] == 6


def test_mixed_pairs_use_the_shipped_interval_with_n_eff_of_n_minus_one() -> None:
    """Five pairs, three always right: the pair-level SE gives n_eff = n - 1 (not n)."""
    outcomes = {k: ([1.0] * 3 if k < 3 else [0.0] * 3, [1.0] * 3) for k in range(5)}
    block = analyse(pair_rows("local-qwen", outcomes))[EXCLUDE]["arms"]["correction"]
    assert block["mean"] == pytest.approx(0.6) and not block["degenerate"]
    assert block["n_eff"] == pytest.approx(4.0)
    assert (
        block["pairs_all_pass"] == 3 and block["pairs_all_fail"] == 2 and block["pairs_mixed"] == 0
    )
    # the same numbers as the shipped functions, to the last bit: nothing is rounded or re-derived
    # (a verdict compares these values with a threshold, so they are never rounded)
    shipped = condition_mean([[1.0] * 3] * 3 + [[0.0] * 3] * 2)
    assert (block["lo"], block["hi"]) == (shipped.wilson_lo, shipped.wilson_hi)
    assert (block["mean"], block["se"], block["n_eff"]) == (
        shipped.mean,
        shipped.se,
        shipped.n_eff,
    )
    se = math.sqrt(0.3 / 5)
    direct = wilson_effective_interval(0.6, se, 5, confidence=0.95, n_max=15)
    assert block["lo"] == pytest.approx(direct.lo, abs=1e-6)
    assert block["hi"] == pytest.approx(direct.hi, abs=1e-6)


def test_attempts_are_averaged_within_the_pair_first_and_k_may_vary_per_cell() -> None:
    outcomes = {
        0: ([1.0, 1.0, 1.0], [1.0, 1.0, 1.0]),
        1: ([1.0, 0.0], [1.0, 1.0]),  # K = 2 valid attempts: rate 0.5
        2: ([0.0, 0.0, 1.0], [1.0, 1.0, 1.0]),  # rate 1/3
    }
    arm = analyse(pair_rows("c", outcomes), "c")[EXCLUDE]["arms"]["correction"]
    assert arm["mean"] == pytest.approx((1.0 + 0.5 + 1 / 3) / 3)  # not (3 + 1 + 1) / 8
    assert arm["valid_trials"] == 8 and arm["successes"] == 5 and arm["pairs"] == 3
    assert arm["valid_attempts_per_cell"]["min"] == 2 and arm["valid_attempts_per_cell"]["max"] == 3
    assert arm["planned_attempts_per_cell"] == {"min": 3, "max": 3}
    assert arm["pooled_rate"] == pytest.approx(5 / 8)  # descriptive only, not the estimate


def test_a_pair_with_one_arm_only_counts_in_its_arm_but_not_in_joint_outcomes() -> None:
    outcomes = {0: ([1.0] * 3, [1.0] * 3), 1: ([1.0] * 3, None), 2: ([0.0] * 3, [1.0] * 3)}
    result = analyse(pair_rows("c", outcomes), "c")[EXCLUDE]
    assert result["arms"]["correction"]["pairs"] == 3 and result["arms"]["control"]["pairs"] == 2
    assert result["pairs_with_one_arm_only"] == 1 and result["pairs_in_both_arms"] == 2
    assert result["joint"]["pairs"] == 2 and result["joint"]["mean"] == pytest.approx(0.5)
    assert result["youden"]["pairs"] == 2
    entry = next(p for p in result["per_pair"] if p["pair"] == "fertilizer-1")
    assert entry["control"] is None and entry["correction"]["rate"] == 1.0
    # J is over the two pairs with both arms: values (1 + 1 - 1) and (0 + 1 - 1)
    assert result["youden"]["j"] == pytest.approx(0.5)
    assert result["youden"]["mean_correction"] == pytest.approx(0.5)
    assert result["youden"]["mean_control"] == 1.0


def test_ties_are_counted_apart_from_the_2x2() -> None:
    """With K = 2 a pair-arm can sit at exactly one half: neither pass nor fail."""
    outcomes = {
        0: ([1.0, 1.0], [1.0, 1.0]),  # pass / pass
        1: ([1.0, 0.0], [1.0, 1.0]),  # tie / pass
        2: ([0.0, 0.0], [1.0, 1.0]),  # fail / pass
        3: ([1.0, 1.0], [1.0, 0.0]),  # pass / tie
        4: ([1.0, 0.0], [0.0, 1.0]),  # tie / tie
        5: ([0.0, 0.0], [0.0, 0.0]),  # fail / fail
    }
    profile = analyse(pair_rows("c", outcomes), "c", attempts=2)[EXCLUDE]["profile"]
    table = profile["two_by_two"]
    assert table["correction_pass"] == {"control_pass": 1, "control_fail": 0}
    assert table["correction_fail"] == {"control_pass": 1, "control_fail": 1}
    assert profile["pairs"] == 6 and profile["pairs_with_a_tied_arm"] == 3
    assert profile["ties"] == {"correction": 2, "control": 2}
    assert "more than half" in profile["pass_rule"] and "tie" in profile["pass_rule"]


@pytest.mark.parametrize(
    ("successes", "trials", "state"),
    [(2, 3, "pass"), (1, 3, "fail"), (1, 2, "tie"), (3, 3, "pass"), (0, 1, "fail"), (1, 1, "pass"),
     (2, 4, "tie"), (3, 4, "pass")],
)  # fmt: skip
def test_pass_rule(successes: int, trials: int, state: str) -> None:
    assert pair_state(successes, trials) == state


def test_unresolved_cells_under_both_policies() -> None:
    outcomes = {
        0: ([1.0, 1.0, 1.0], [1.0, 1.0, 1.0]),
        1: ([1.0, 1.0, 1.0], [1.0, 1.0, 1.0]),
        2: ([1.0, None, None], [1.0, 1.0, 1.0]),  # one valid attempt of three: unresolved
    }
    result = analyse(pair_rows("c", outcomes), "c")
    primary, sensitivity = result[EXCLUDE]["arms"]["correction"], result[ZERO]["arms"]["correction"]
    assert primary["pairs"] == 2 and primary["cells"]["unresolved"] == 1
    assert primary["mean"] == 1.0 and primary["cells"]["counted_as_failures"] == 0
    # the sensitivity policy counts the unresolved cell as a failed cell over its planned attempts
    assert sensitivity["pairs"] == 3 and sensitivity["cells"]["counted_as_failures"] == 1
    assert sensitivity["mean"] == pytest.approx(2 / 3)
    assert sensitivity["trials_counted"] == 6 + 3 and sensitivity["successes"] == 6
    # the observed data are the same under both policies
    assert primary["valid_trials"] == sensitivity["valid_trials"] == 6
    assert primary["successes"] == sensitivity["successes"] == 6
    # joint outcomes: the pair with an unresolved arm is out of the primary and fails the other
    assert result[EXCLUDE]["pairs_in_both_arms"] == 2
    assert result[EXCLUDE]["pairs_not_analysable_for_joint"] == 1
    assert result[ZERO]["pairs_in_both_arms"] == 3
    assert result[ZERO]["joint"]["mean"] == pytest.approx(2 / 3)
    assert result[ZERO]["profile"]["two_by_two"]["correction_fail"]["control_pass"] == 1


def test_min_valid_attempts_is_configurable() -> None:
    outcomes = {0: ([1.0, 1.0, None], [1.0, 1.0, 1.0]), 1: ([1.0, None, None], [1.0, 1.0, 1.0])}
    rows = pair_rows("c", outcomes)
    assert analyse(rows, "c", min_valid=2)[EXCLUDE]["arms"]["correction"]["pairs"] == 1
    assert analyse(rows, "c", min_valid=1)[EXCLUDE]["arms"]["correction"]["pairs"] == 2
    assert analyse(rows, "c", min_valid=3)[EXCLUDE]["arms"]["correction"]["pairs"] == 0
    none = analyse(rows, "c", min_valid=3)[EXCLUDE]["arms"]["correction"]
    assert none["mean"] is None and none["lo"] is None and none["degenerate"]


def test_a_single_pair_has_no_interval() -> None:
    block = analyse(pair_rows("c", all_pass(1)), "c")[EXCLUDE]["arms"]["correction"]
    assert block["mean"] == 1.0 and block["lo"] is None and block["hi"] is None
    assert "fewer than 2" in block["degenerate_reason"]
    youden = analyse(pair_rows("c", all_pass(1)), "c")[EXCLUDE]["youden"]
    assert youden["j"] == 1.0 and youden["lo"] is None and youden["sign_flip_p"] is None


def test_youden_interval_and_exact_sign_flip_against_an_independent_enumeration() -> None:
    # per-pair (correction rate, control rate); c + k - 1 = 1, 1, 1/3, 0, 1/3, 2/3
    outcomes = {
        0: ([1.0] * 3, [1.0] * 3),
        1: ([1.0] * 3, [1.0] * 3),
        2: ([1.0, 1.0, 0.0], [1.0, 0.0, 1.0]),
        3: ([0.0] * 3, [1.0] * 3),
        4: ([1.0] * 3, [1.0, 0.0, 0.0]),
        5: ([1.0, 1.0, 0.0], [1.0] * 3),
    }
    youden = analyse(pair_rows("c", outcomes), "c")[EXCLUDE]["youden"]
    rates = [(1, 1), (1, 1), (2 / 3, 2 / 3), (0, 1), (1, 1 / 3), (2 / 3, 1)]
    values = [c + k - 1 for c, k in rates]
    assert youden["j"] == pytest.approx(sum(values) / 6)
    assert youden["mean_correction"] + youden["mean_control"] - 1 == pytest.approx(
        youden["j"], abs=1e-5
    )  # the means are rounded to six decimals
    assert not youden["degenerate"] and youden["lo"] < youden["j"] < youden["hi"]
    # exact two-sided sign-flip p by brute force over the 2**6 sign vectors
    total = abs(sum(values))
    hits = sum(
        abs(sum(s * v for s, v in zip(signs, values, strict=True))) >= total - 1e-12
        for signs in itertools.product((1, -1), repeat=len(values))
    )
    assert youden["sign_flip_exact"] and youden["sign_flip_p"] == pytest.approx(hits / 2**6)
    assert "bootstrap" in youden["bootstrap_note"] and youden["bootstrap"] is None


def test_the_do_nothing_agent_has_a_zero_youden_index() -> None:
    """nop: correction arm fails, control arm passes in every pair: J = 0 whatever the pairs."""
    result = analyse(pair_rows("c", {k: ([0.0] * 3, [1.0] * 3) for k in range(4)}), "c")[EXCLUDE]
    assert result["youden"]["j"] == 0.0 and result["youden"]["degenerate"]
    assert result["joint"]["mean"] == 0.0
    assert result["profile"]["two_by_two"]["correction_fail"]["control_pass"] == 4


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    pairs=st.integers(1, 7),
    attempts=st.integers(1, 4),
)
def test_the_sensitivity_policy_never_reports_a_better_success_than_the_primary(
    data: st.DataObject, pairs: int, attempts: int
) -> None:
    """Property: counting unresolved cells as failures can only lower a success figure."""
    attempt = st.lists(st.sampled_from([1.0, 0.0, None]), min_size=attempts, max_size=attempts)
    outcomes = {k: (data.draw(attempt), data.draw(attempt)) for k in range(pairs)}
    min_valid = data.draw(st.integers(1, attempts))
    result = analyse(pair_rows("c", outcomes), "c", attempts=attempts, min_valid=min_valid)
    unresolved = 0
    for arm in ARMS:
        primary, sensitivity = result[EXCLUDE]["arms"][arm], result[ZERO]["arms"][arm]
        unresolved += primary["cells"]["unresolved"]
        # the observed data are the same; the policy adds failures only
        assert primary["valid_trials"] == sensitivity["valid_trials"]
        assert primary["successes"] == sensitivity["successes"]
        assert sensitivity["trials_counted"] >= primary["trials_counted"]
        if primary["mean"] is None:
            assert sensitivity["mean"] in (None, 0.0)
        else:
            assert sensitivity["mean"] <= primary["mean"] + 1e-12
        if primary["cells"]["unresolved"] == 0:
            for key in ("pairs", "mean", "lo", "hi", "n_eff", "successes"):
                assert primary[key] == sensitivity[key]
    p_joint, s_joint = result[EXCLUDE]["joint"]["mean"], result[ZERO]["joint"]["mean"]
    if p_joint is not None:
        assert s_joint <= p_joint + 1e-12
    if unresolved == 0:
        assert result[EXCLUDE]["profile"]["two_by_two"] == result[ZERO]["profile"]["two_by_two"]


def test_the_whole_analysis_is_json_safe_and_deterministic() -> None:
    outcomes = {k: ([1.0, 0.0, 1.0][: 3 - k % 2], [1.0, 1.0, None]) for k in range(5)}
    one = analyse(pair_rows("c", outcomes), "c")
    two = analyse(pair_rows("c", outcomes), "c")
    assert json.dumps(one, allow_nan=False) == json.dumps(two, allow_nan=False)


# --------------------------------------------------------------------------- structure and rows


def test_row_readers() -> None:
    r = row("c", correction_task(2), 0, 1.0, pair=2, arm="correction")
    assert arm_of(r) == "correction" and pair_of(r) == "fertilizer-2"
    assert arm_of({"role": "control"}) == "control" and arm_of({}) is None
    assert pair_of({"task_metadata": {"matched_pair": 7}}) == "7"
    assert pair_of({"task_metadata": {"matched_pair": True}}) is None
    assert pair_of({"task_metadata": {"matched_pair": "  "}}) is None
    assert trial_id(r) == f"c/{correction_task(2)}/a0"
    assert is_valid_attempt(r) and not is_valid_attempt(
        row("c", "t", 0, None, pair=0, arm="control")
    )
    assert not is_valid_attempt({"valid": True, "reward": float("nan")})
    assert not is_valid_attempt({"valid": False, "reward": 1.0})
    assert sorted(["p-10", "p-2", "p-1"], key=natural_key) == ["p-1", "p-2", "p-10"]


def test_malformed_pairs_conflicts_and_unpaired_tasks_are_reported_not_analysed() -> None:
    rows = pair_rows("c", all_pass(2))
    # a second correction task claims pair 0, a task changes its pair, and a task has no pair
    rows += [row("c", "fertilizer-90-bbbb", 0, 1.0, pair=0, arm="correction")]
    rows += [row("c", correction_task(1), 5, 1.0, pair=9, arm="correction")]
    rows += [row("c", "loose-task", 0, 1.0, pair=None, arm="correction")]
    structure = find_pairs(rows)
    kinds = {p["kind"] for p in structure.problems}
    assert kinds == {"malformed-pair", "conflicting-metadata"}
    assert "fertilizer-0" not in structure.pairs  # malformed: left out entirely
    assert structure.unpaired == ("loose-task",)
    assert "fertilizer-90-bbbb" in structure.excluded and correction_task(1) in structure.excluded
    cells = build_cells(
        rows, structure, conditions=["c"], attempts_planned=3, plan_units=None, unit_stops=None
    )
    # pair 0 is malformed (two correction tasks); pair 1 lost its correction task to a conflict
    # and keeps its control arm only
    assert [(c.pair, c.arm) for c in cells] == [("fertilizer-1", "control")]
    assert structure.tasks == {control_task(1): ("fertilizer-1", "control")}


# --------------------------------------------------------------------------- trial accounting


def test_trial_accounting_counts_planned_valid_retried_unresolved_and_stopped_units() -> None:
    outcomes = {
        0: ([1.0, None, 1.0], [1.0, 1.0, 1.0]),  # one attempt ended unresolved-infra (retried)
        1: ([1.0, 1.0, 1.0], [1.0, 1.0]),  # one planned attempt has no row
    }
    rows = pair_rows("c", outcomes)
    # a stopped and resumed unit: launched twice, never an infrastructure failure
    for r in rows:
        if r["task_id"] == correction_task(1) and r["attempt"] == 0:
            r["trial_attempts"] = 2
    absent = [{"unit_id": "u-budget", "task_id": control_task(1), "condition": "c", "attempt": 2}]
    plan = plan_units(rows, extra=absent)
    structure = find_pairs(rows)

    def cells(stops: dict[str, str] | None, units: list[dict[str, Any]] | None = plan) -> list:
        return build_cells(
            rows,
            structure,
            conditions=["c"],
            attempts_planned=3,
            plan_units=units,
            unit_stops=stops,
        )

    accounting = trial_accounting(cells({"u-budget": "BUDGET"}), min_valid_attempts=2)
    everything = accounting["all"]["units"]
    assert everything["planned"] == 12 and everything["valid"] == 10
    assert everything["valid_successes"] == 10 and everything["valid_failures"] == 0
    assert everything["unresolved_infra"] == 1 and everything["absent"] == 1
    assert everything["budget_stopped"] == 1 and everything["human_stopped"] == 0
    # retried: re-run after an infrastructure failure; relaunched: launched more than once at all
    assert everything["retried"] == 1 and everything["infra_attempts"] == 3
    assert everything["relaunched"] == 2  # the unresolved unit (3 launches) and the resumed one
    assert accounting["control"]["units"]["absent"] == 1
    assert accounting["correction"]["units"]["unresolved_infra"] == 1
    assert accounting["all"]["cells"] == {
        "planned": 4,
        "analysable": 4,
        "unresolved": 0,
        "valid_attempts_in_unresolved": 0,
    }
    assert accounting["all"]["outcomes"] == {"agent.verified": 10, "infra.provider_outage": 1}
    # the journal said HUMAN for the same unit
    human = trial_accounting(cells({"u-budget": "HUMAN"}), min_valid_attempts=2)
    assert (
        human["all"]["units"]["human_stopped"] == 1 and human["all"]["units"]["budget_stopped"] == 0
    )
    # the journal could not be read: the stops are unknown, never zero
    unknown = trial_accounting(cells(None), min_valid_attempts=2)
    assert unknown["all"]["units"]["budget_stopped"] is None
    assert unknown["all"]["units"]["human_stopped"] is None
    assert unknown["all"]["units"]["absent"] == 1
    # no plan.json: the full grid is assumed (3 attempts on every task); the missing row is absent
    assumed = trial_accounting(cells(None, None), min_valid_attempts=2)
    assert assumed["all"]["units"]["planned"] == 12 and assumed["all"]["units"]["absent"] == 1


def test_unresolved_cells_are_counted_in_the_accounting() -> None:
    outcomes = {0: ([1.0, None, None], [1.0, 1.0, 1.0]), 1: ([1.0, 1.0, 1.0], [None] * 3)}
    rows = pair_rows("c", outcomes)
    cells = build_cells(
        rows,
        find_pairs(rows),
        conditions=["c"],
        attempts_planned=3,
        plan_units=None,
        unit_stops=None,
    )
    accounting = trial_accounting(cells, min_valid_attempts=2)
    assert accounting["correction"]["cells"] == {
        "planned": 2,
        "analysable": 1,
        "unresolved": 1,
        "valid_attempts_in_unresolved": 1,  # the lone valid attempt of the unresolved cell
    }
    assert accounting["control"]["cells"]["unresolved"] == 1
    assert accounting["control"]["cells"]["valid_attempts_in_unresolved"] == 0
    assert accounting["all"]["units"]["unresolved_infra"] == 5


def test_a_planned_condition_without_any_row_is_all_absent() -> None:
    rows = pair_rows("c", all_pass(2))
    structure = find_pairs(rows)
    # without a plan a condition with no row at all cannot be told from one never planned
    unplanned = build_cells(
        rows,
        structure,
        conditions=["c", "never-ran"],
        attempts_planned=3,
        plan_units=None,
        unit_stops=None,
    )
    assert {c.condition for c in unplanned} == {"c"}
    # with the plan it is known: three attempts on each of the four tasks, none has a result
    plan = plan_units(rows) + [
        {
            "unit_id": f"u-ghost-{task}-{a}",
            "task_id": task,
            "condition": "never-ran",
            "attempt": a,
            "state": "pending",
            "in_results": False,
        }
        for task in structure.tasks
        for a in range(3)
    ]
    cells = build_cells(
        rows,
        structure,
        conditions=["c", "never-ran"],
        attempts_planned=3,
        plan_units=plan,
        unit_stops={},
    )
    ghost = [c for c in cells if c.condition == "never-ran"]
    assert len(ghost) == 4 and all(c.absent == 3 and not c.valid for c in ghost)
    result = analyse_condition(ghost, min_valid_attempts=2, confidence=0.95, seed=1)
    assert result[EXCLUDE]["arms"]["correction"]["mean"] is None
    assert result[ZERO]["arms"]["correction"]["mean"] == 0.0  # counted as failures
