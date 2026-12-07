"""Review rev2: what ``aggregate_trials`` and ``evaluation_report`` can drop without saying so.

Finding S1: a task that has trial records under one condition and *no record at
all* under another is invisible to the second condition.  It is not counted as
absent even when ``expected_attempts`` is given, it is not scored 0 under
``invalid_policy="count_as_zero"``, and (before the fix) the report said nothing
about it, so the per-condition mean silently covered fewer tasks than the
other conditions' means.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from cascadebench import stats


def _records(*, skip_b: tuple[int, ...] = (0, 1, 2), n_tasks: int = 25, k: int = 2) -> list[dict]:
    """Two conditions, ``k`` attempts per task; condition B has no record for ``skip_b``."""
    out = []
    for task in range(n_tasks):
        for condition in ("A", "B"):
            if condition == "B" and task in skip_b:
                continue  # the runner never wrote a record for these trials
            for attempt in range(k):
                reward = float((task + attempt) % 3 == 0)
                out.append(
                    {
                        "task_id": f"t{task:02d}",
                        "condition": condition,
                        "attempt": attempt,
                        "reward": reward,
                    }
                )
    return out


def test_s1_report_notes_tasks_missing_from_a_condition() -> None:
    """Fixed: without a plan the report warns that condition B lacks three of the 25 tasks.

    Resolution of S1: this test used to pass ``expected_attempts=2``; with a plan the
    unrecorded trials are now counted as absent (next test), so the no-plan case,
    which keeps the old counting and adds a WARNING, is tested here.
    """
    report = stats.evaluation_report(
        _records(),
        pairs=[],
        invalid_policy="count_as_zero",
        rng=np.random.default_rng(1),
    )
    b = report.condition("B")
    assert b.n_tasks == 22  # the estimate covers 22 tasks, A covers 25
    assert report.condition("A").n_tasks == 25
    missing_notes = [note for note in report.notes if "'B'" in note and "no trial record" in note]
    assert len(missing_notes) == 1, report.notes
    assert "3 of 25" in missing_notes[0]
    assert missing_notes[0].startswith("WARNING: conditions cover different task sets")
    assert report.warnings == (missing_notes[0],) and report.notes[0] == missing_notes[0]
    assert report.to_dict()["warnings"] == [missing_notes[0]]
    assert not [note for note in report.notes if "'A'" in note and "no trial record" in note]


def test_s1_no_note_when_every_condition_has_every_task() -> None:
    report = stats.evaluation_report(_records(skip_b=()), pairs=[("A", "B")])
    assert not [note for note in report.notes if "no trial record" in note]


def test_s1_planned_but_unrecorded_task_counts_as_absent() -> None:
    report = stats.evaluation_report(
        _records(),
        pairs=[],
        invalid_policy="count_as_zero",
        expected_attempts=2,
        rng=np.random.default_rng(1),
    )
    b = report.condition("B")
    # 3 tasks x 2 planned attempts never produced a record.
    assert b.counts.n_absent == 6
    assert b.n_tasks == 25


def test_s1_paired_comparison_still_refuses_the_unbalanced_pair() -> None:
    """The comparison itself is guarded: unpaired='error' raises, 'drop' lists the tasks."""
    # Resolution of S1: with expected_attempts the 6 unrecorded trials of B are now absent
    # (unusable) trials, so a policy is required; under "exclude" the three tasks have no
    # reward under B and are unpaired, as before.
    with pytest.raises(stats.InvalidTrialsError, match="6 absent"):
        stats.evaluation_report(_records(), pairs=[("A", "B")], expected_attempts=2)
    with pytest.raises(stats.UnpairedTasksError):
        stats.evaluation_report(
            _records(), pairs=[("A", "B")], expected_attempts=2, invalid_policy="exclude"
        )
    report = stats.evaluation_report(
        _records(), pairs=[("A", "B")], expected_attempts=2, unpaired="drop",
        invalid_policy="exclude",
    )  # fmt: skip
    assert report.comparison("A", "B").dropped_tasks == ("t00", "t01", "t02")


def test_s3_single_paired_task_is_degenerate_without_any_test() -> None:
    """Fixed (S3): with one paired task the comparison is flagged degenerate, with a reason.

    Resolution of S3: this test used to document ``degenerate is False``; it now asserts
    the flag, the reason, and that no interval and no p-value of any test is reported.
    """
    records = [
        {"task_id": "x", "condition": c, "attempt": 0, "reward": r}
        for c, r in (("A", 1.0), ("B", 0.0))
    ]
    report = stats.evaluation_report(records, pairs=[("A", "B")])
    pair = report.comparison("A", "B")
    assert math.isnan(pair.p) and math.isnan(pair.lo) and math.isnan(pair.hi)
    assert pair.degenerate is True
    assert pair.degenerate_reason and "1 paired task" in pair.degenerate_reason
    assert math.isnan(pair.sign_flip_p) and pair.mcnemar_midp_p is None
    assert pair.agresti_min_lo is None and pair.agresti_min_hi is None
    assert any("degenerate" in note and "'A' vs 'B'" in note for note in report.notes)
    assert report.condition("A").degenerate is True


def test_s4_degenerate_comparison_with_repeated_attempts_has_a_fallback_interval() -> None:
    records = []
    for task in range(30):
        outcome = float(task % 2)  # both conditions solve exactly the same tasks, every attempt
        for condition in ("A", "B"):
            for attempt in range(3):
                records.append(
                    {"task_id": task, "condition": condition, "attempt": attempt, "reward": outcome}
                )
    pair = stats.evaluation_report(records, pairs=[("A", "B")]).comparison("A", "B")
    assert pair.degenerate and pair.p == 1.0
    assert (pair.lo, pair.hi) == (0.0, 0.0)  # the t interval, flagged degenerate
    assert pair.agresti_min_lo is not None  # what the plan asks for
    # Fixed (S4): the fallback of eval_statistics.md 2.4, from each task's first attempt.
    first = [float(task % 2) for task in range(30)]
    table = stats.paired_binary_table(first, first)
    expected = stats.paired_binary_diff_ci(table.n11, table.n10, table.n01, table.n00)
    assert (pair.agresti_min_lo, pair.agresti_min_hi) == (expected.lo, expected.hi)
    assert pair.agresti_min_lo < 0 < pair.agresti_min_hi
    assert "first analysed attempt" in pair.agresti_min_source
    assert "Agresti-Min" in pair.degenerate_reason


def test_s1_planned_condition_without_any_record_is_noted() -> None:
    """Fixed: a condition named in expected_attempts but absent from the records is noted."""
    report = stats.evaluation_report(
        _records(skip_b=()), pairs=[("A", "B")], expected_attempts={"A": 2, "B": 2, "C": 2}
    )
    assert [c.condition for c in report.conditions] == ["A", "B"]
    notes = [note for note in report.notes if "'C'" in note]
    assert len(notes) == 1 and "no trial record" in notes[0], report.notes
