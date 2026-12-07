"""The one-call report: per-condition estimates, adjusted paired comparisons, counts, JSON.

The report must equal the building blocks it is made of (checked here against
the individual functions, whose own values are checked against
docs/research/eval_statistics.md section 4), and must serialise to strict JSON.
"""

from __future__ import annotations

import dataclasses
import json
import math

import numpy as np
import pytest
from stats_toydata import T2A, T2B, T3B

from cascadebench import stats as cs


def make_records(rows_by_condition: dict[str, list[list[float]]]) -> list[dict[str, object]]:
    return [
        {"task_id": f"task-{task}", "condition": condition, "attempt": attempt, "reward": reward}
        for condition, rows in rows_by_condition.items()
        for task, row in enumerate(rows)
        for attempt, reward in enumerate(row)
    ]


def synthetic(seed: int, n_tasks: int, k: int, shifts: dict[str, float]) -> list[dict[str, object]]:
    rng = np.random.default_rng(seed)
    difficulty = rng.normal(0, 1.5, n_tasks)
    records = []
    for condition, shift in shifts.items():
        p = 1 / (1 + np.exp(-(difficulty + shift + rng.normal(0, 0.5, n_tasks))))
        rewards = (rng.random((n_tasks, k)) < p[:, None]).astype(float)
        records += [
            {"task_id": i, "condition": condition, "attempt": j, "reward": float(rewards[i, j])}
            for i in range(n_tasks)
            for j in range(k)
        ]
    return records


def test_report_matches_building_blocks() -> None:
    """Section 2.10 quantities, computed by the functions of section 4."""
    records = make_records({"A": T2A, "B": T2B, "C": T3B})
    report = cs.evaluation_report(records, [("A", "B"), ("A", "C")])
    assert [c.condition for c in report.conditions] == ["A", "B", "C"]
    for estimate, rows in zip(report.conditions, (T2A, T2B, T3B), strict=True):
        direct = cs.condition_mean(rows)
        assert estimate.mean == direct.mean and estimate.se == direct.se
        assert (estimate.lo, estimate.hi) == (direct.wilson_lo, direct.wilson_hi)
        assert estimate.interval_method == "wilson-effective"
        assert (estimate.t_lo, estimate.t_hi) == (direct.lo, direct.hi)
        assert estimate.counts.n_records == 32 and estimate.counts.n_unusable == 0
        components = cs.variance_components(rows)
        assert estimate.icc == components.icc
    ab = report.comparison("A", "B")
    direct = cs.paired_comparison(T2A, T2B)
    assert ab.diff == direct.difference.diff and ab.p == direct.difference.p
    assert ab.sign_flip_p == direct.sign_flip.p and ab.sign_flip_exact
    assert ab.omega2_raw == pytest.approx(-0.058035714286, abs=1e-12)  # section 4.3 F8
    ac = report.comparison("A", "C")
    adjusted = cs.holm([ab.p, ac.p])
    assert [ab.p_adjusted, ac.p_adjusted] == adjusted.tolist()
    assert report.family_size == 2 and report.adjustment == "holm"
    assert not ab.single_attempt_binary and ab.mcnemar_midp_p is None
    assert any("validated by simulation only from 20 tasks" in note for note in report.notes)


def test_report_json_round_trip_is_strict() -> None:
    records = make_records({"A": [[1], [1], [0]], "B": [[1], [1], [0]]})  # identical: degenerate
    report = cs.evaluation_report(records, [("A", "B")], invalid_policy="exclude")
    text = report.to_json()
    assert "NaN" not in text and "Infinity" not in text
    data = json.loads(text)
    assert data["comparisons"][0]["diff"] == 0.0
    assert data["comparisons"][0]["p"] == 1.0  # all differences zero: t = 0, p = 1
    assert data["conditions"][0]["counts"]["n_unusable"] == 0
    assert data["invalid_policy"] == "exclude"
    assert set(data) == {
        "estimand",
        "confidence",
        "invalid_policy",
        "unpaired_policy",
        "adjustment",
        "family_size",
        "conditions",
        "comparisons",
        "notes",
        "warnings",  # added with the S1/S2 warnings (docs/reviews/stats_validation_review.md)
    }
    with pytest.raises(dataclasses.FrozenInstanceError):
        report.confidence = 0.9  # type: ignore[misc]


def test_report_undefined_values_become_null_and_enter_the_family_as_one() -> None:
    """A degenerate comparison (constant non-zero differences) has p NaN; its adjusted value is
    NaN (null in JSON) and it counts as p = 1 for the others."""
    records = make_records(
        {"A": [[1], [1], [1], [1]], "B": [[0], [0], [0], [0]], "C": [[1], [0], [1], [0]]}
    )
    report = cs.evaluation_report(records, [("A", "B"), ("A", "C")])
    ab, ac = report.comparisons
    assert ab.degenerate and math.isnan(ab.p) and math.isnan(ab.p_adjusted)
    assert ac.p_adjusted == pytest.approx(min(1.0, 2 * ac.p))  # Holm with the other p set to 1
    data = report.to_dict()
    assert data["comparisons"][0]["p"] is None
    assert data["comparisons"][0]["p_adjusted"] is None
    assert any("every per-task difference is the same" in note for note in report.notes)


def test_report_single_attempt_binary_adds_mcnemar_and_agresti_min() -> None:
    """Section 2.4/2.5: K = 1 binary data get the mid-p McNemar test and the Agresti-Min interval."""
    a = [[1]] * 12 + [[0]] * 8
    b = [[1]] * 6 + [[0]] * 6 + [[1]] * 2 + [[0]] * 6
    report = cs.evaluation_report(make_records({"A": a, "B": b}), [("A", "B")])
    ab = report.comparisons[0]
    assert ab.single_attempt_binary
    table = cs.paired_binary_table([r[0] for r in a], [r[0] for r in b])
    assert ab.mcnemar_midp_p == cs.mcnemar(table.n10, table.n01).p
    interval = cs.paired_binary_diff_ci(table.n11, table.n10, table.n01, table.n00)
    assert (ab.agresti_min_lo, ab.agresti_min_hi) == (interval.lo, interval.hi)
    assert math.isnan(ab.omega2_raw)  # no repeated attempts: components not estimable


def test_report_counts_invalid_trials_and_policies() -> None:
    records = synthetic(3, 30, 3, {"control": 0.0, "treatment": 0.4})
    records[0]["valid"] = False
    records[4]["reward"] = None
    with pytest.raises(cs.InvalidTrialsError):
        cs.evaluation_report(records, [("treatment", "control")])
    excluded = cs.evaluation_report(records, [("treatment", "control")], invalid_policy="exclude")
    zeroed = cs.evaluation_report(
        records, [("treatment", "control")], invalid_policy="count_as_zero"
    )
    control = excluded.condition("control")
    assert control.counts.n_flagged_invalid == 1 and control.counts.n_missing_reward == 1
    assert control.counts.n_excluded == 2
    assert zeroed.condition("control").counts.n_counted_as_zero == 2
    assert zeroed.condition("control").mean <= control.mean
    assert any("unusable-trial rates differ" in note for note in excluded.notes)
    assert any("were excluded" in note for note in excluded.notes)
    assert excluded.invalid_policy == "exclude" and zeroed.invalid_policy == "count_as_zero"


def test_report_unpaired_tasks() -> None:
    records = make_records({"A": [[1], [0], [1], [1]], "B": [[1], [1], [0]]})
    with pytest.raises(cs.UnpairedTasksError):
        cs.evaluation_report(records, [("A", "B")])
    report = cs.evaluation_report(records, [("A", "B")], unpaired="drop")
    ab = report.comparisons[0]
    assert ab.n_tasks == 3 and ab.dropped_tasks == ("task-3",)
    assert report.condition("A").n_tasks == 4  # per-condition estimates use every task
    assert report.unpaired_policy == "drop"
    assert json.loads(report.to_json())["comparisons"][0]["dropped_tasks"] == ["task-3"]


def test_report_monte_carlo_needs_and_uses_the_generator() -> None:
    records = synthetic(5, 60, 2, {"A": 0.0, "B": 0.3, "C": -0.2})
    with pytest.raises(TypeError, match="Generator"):
        cs.evaluation_report(records, [("B", "A")])
    pairs = [("B", "A"), ("C", "A")]
    first = cs.evaluation_report(records, pairs, rng=np.random.default_rng(42), adjustment="bh")
    second = cs.evaluation_report(records, pairs, rng=np.random.default_rng(42), adjustment="bh")
    assert first.to_json() == second.to_json()
    assert not first.comparisons[0].sign_flip_exact
    assert [c.p_adjusted for c in first.comparisons] == cs.benjamini_hochberg(
        [c.p for c in first.comparisons]
    ).tolist()
    by = cs.evaluation_report(records, pairs, rng=np.random.default_rng(42), adjustment="by")
    assert [c.p_adjusted for c in by.comparisons] == cs.benjamini_hochberg(
        [c.p for c in by.comparisons], dependence="arbitrary"
    ).tolist()


def test_report_fractional_rewards_use_the_t_interval() -> None:
    rng = np.random.default_rng(9)
    rows = np.round(rng.random((25, 2)), 2).tolist()
    report = cs.evaluation_report(make_records({"A": rows}))
    estimate = report.conditions[0]
    assert not estimate.binary and estimate.interval_method == "t"
    assert (estimate.lo, estimate.hi) == (estimate.t_lo, estimate.t_hi)
    assert report.comparisons == () and report.family_size == 0


@pytest.mark.parametrize(
    ("pairs", "match"),
    [
        ([("A", "Z")], "no trial records"),
        ([("A", "A")], "itself"),
        ([("A", "B"), ("B", "A")], "repeats"),
        ([("A",)], "pair"),
        ("AB", "sequence"),
    ],
)
def test_report_rejects_bad_pairs(pairs: object, match: str) -> None:
    records = make_records({"A": [[1], [0]], "B": [[0], [0]]})
    with pytest.raises((ValueError, TypeError), match=match):
        cs.evaluation_report(records, pairs)  # type: ignore[arg-type]


def test_report_non_string_labels_serialise() -> None:
    records = [
        {"task_id": ("family", i), "condition": cond, "attempt": 0, "reward": float(i % 2)}
        for i in range(4)
        for cond in (1, 2)
    ]
    report = cs.evaluation_report(records, [(2, 1)])
    data = json.loads(report.to_json())
    assert data["comparisons"][0]["first"] == 2
    assert data["conditions"][0]["condition"] == 1


# ---------------------------------------------------------------------------
# Review findings S1 to S4 (docs/reviews/stats_validation_review.md, Resolution)
# ---------------------------------------------------------------------------


def _unbalanced() -> list[dict[str, object]]:
    """A on tasks 0..3, B on tasks 0..2 (task-3 never recorded under B), one attempt each."""
    return make_records({"A": [[1], [0], [1], [1]], "B": [[1], [1], [0]]})


def test_s1_planned_tasks_count_unrecorded_trials_as_absent() -> None:
    records = _unbalanced()
    zeroed = cs.evaluation_report(records, invalid_policy="count_as_zero", expected_attempts=1)
    b = zeroed.condition("B")
    assert b.counts.n_absent == 1 and b.counts.n_counted_as_zero == 1 and b.n_tasks == 4
    assert b.counts.tasks_without_record == ("task-3",) and b.counts.n_tasks == 3
    assert b.mean == pytest.approx(2 / 4)
    assert not zeroed.warnings  # counted, so no different-task-sets warning
    assert any("planned task(s) have no trial record" in n for n in zeroed.notes)
    excluded = cs.evaluation_report(records, invalid_policy="exclude", expected_attempts=1)
    b = excluded.condition("B")
    assert b.counts.n_absent == 1 and b.counts.n_excluded == 1 and b.n_tasks == 3
    assert b.counts.tasks_without_reward == ("task-3",)
    with pytest.raises(cs.InvalidTrialsError, match="1 absent"):
        cs.evaluation_report(records, expected_attempts=1)


def test_s1_explicit_planned_tasks() -> None:
    records = _unbalanced()
    # A planned task with no record under any condition is absent everywhere.
    tasks = ["task-0", "task-1", "task-2", "task-3", "task-4"]
    report = cs.evaluation_report(
        records, invalid_policy="count_as_zero", expected_attempts=1, planned_tasks=tasks
    )
    assert report.condition("A").counts.n_absent == 1
    assert report.condition("B").counts.n_absent == 2
    # An unpaired design: per-condition plans, nothing absent, no warning.
    plan = {"A": tasks[:4], "B": tasks[:3]}
    report = cs.evaluation_report(records, expected_attempts=1, planned_tasks=plan)
    assert report.condition("B").counts.n_absent == 0 and not report.warnings
    with pytest.raises(ValueError, match="needs expected_attempts"):
        cs.aggregate_trials(records, planned_tasks=tasks)
    with pytest.raises(ValueError, match="not in planned_tasks"):
        cs.aggregate_trials(records, expected_attempts=1, planned_tasks=tasks[:3])
    with pytest.raises(ValueError, match="repeats"):
        cs.aggregate_trials(records, expected_attempts=1, planned_tasks=["task-0", "task-0"])
    with pytest.raises(TypeError, match="sequence of task ids"):
        cs.aggregate_trials(records, expected_attempts=1, planned_tasks="task-0")


def test_s1_without_a_plan_different_task_sets_are_a_warning() -> None:
    report = cs.evaluation_report(_unbalanced())
    assert len(report.warnings) == 1 and report.notes[0] == report.warnings[0]
    assert "different task sets" in report.warnings[0] and "'B'" in report.warnings[0]
    assert json.loads(report.to_json())["warnings"] == list(report.warnings)


def _fractional(mean: float, n: int, seed: int) -> list[list[float]]:
    rng = np.random.default_rng(seed)
    values = np.clip(rng.normal(mean, 0.05, n), 0.0, 1.0)
    return [[round(float(v), 3)] for v in values]


@pytest.mark.parametrize(
    ("mean", "n", "warned"),
    [(0.92, 30, True), (0.08, 30, True), (0.5, 30, False), (0.92, 60, False)],
)
def test_s2_boundary_warning_for_fractional_rewards(mean: float, n: int, warned: bool) -> None:
    report = cs.evaluation_report(make_records({"A": _fractional(mean, n, 7)}))
    estimate = report.condition("A")
    assert not estimate.binary and estimate.interval_method == "t"  # method unchanged
    assert any("fractional rewards" in w for w in report.warnings) is warned


def test_s2_interval_outside_the_unit_interval_is_warned_at_any_n() -> None:
    rows = [[1.0]] * 58 + [[0.5], [0.4]]  # mean near 1, t interval above 1, N = 60
    report = cs.evaluation_report(make_records({"A": rows}))
    estimate = report.condition("A")
    assert estimate.t_hi > 1.0
    assert any("outside [0, 1]" in w for w in report.warnings)


def test_s2_no_warning_for_binary_rewards() -> None:
    report = cs.evaluation_report(make_records({"A": [[1]] * 28 + [[0]] * 2}))
    assert not report.warnings


def test_s3_one_paired_task_is_degenerate() -> None:
    paired = cs.paired_diff_ci([0.5], [0.25])
    assert paired.degenerate and math.isnan(paired.p) and math.isnan(paired.lo)


def test_s4_fractional_degenerate_comparison_has_no_interval() -> None:
    rows = [[0.5, 0.25], [0.75, 1.0], [0.0, 0.5]]
    report = cs.evaluation_report(make_records({"A": rows, "B": rows}), [("A", "B")])
    pair = report.comparison("A", "B")
    assert pair.degenerate and pair.p == 1.0  # all differences zero: t = 0, p = 1 (F10)
    assert math.isnan(pair.lo) and math.isnan(pair.hi)
    assert pair.agresti_min_lo is None and "fractional" in pair.degenerate_reason
    data = report.to_dict()["comparisons"][0]
    assert data["lo"] is None and data["hi"] is None


def test_s4_single_attempt_degenerate_comparison_names_its_interval() -> None:
    report = cs.evaluation_report(make_records({"A": [[1], [0], [1]], "B": [[1], [0], [1]]}),
                                  [("A", "B")])  # fmt: skip
    pair = report.comparison("A", "B")
    assert pair.degenerate and pair.agresti_min_source == "single attempt per task"
    assert pair.agresti_min_lo < 0 < pair.agresti_min_hi
    assert (pair.lo, pair.hi) == (0.0, 0.0)


def test_non_degenerate_comparison_has_no_reason() -> None:
    report = cs.evaluation_report(make_records({"A": T2A, "B": T2B}), [("A", "B")])
    pair = report.comparison("A", "B")
    assert not pair.degenerate and pair.degenerate_reason is None
    assert pair.agresti_min_lo is None and pair.agresti_min_source is None
