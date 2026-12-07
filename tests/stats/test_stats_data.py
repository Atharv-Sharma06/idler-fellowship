"""The aggregation layer: trial records to per-task tables, with explicit policies.

Behaviour required by the task statement and by section 2.7 of
docs/research/eval_statistics.md: invalid or missing trials are reported
separately and never dropped or scored 0 without an explicit policy; a task
present under one condition but not the other is refused unless a policy is
given.
"""

from __future__ import annotations

import dataclasses
import math
import random
from collections import namedtuple

import numpy as np
import pytest
from stats_toydata import T2A, T3B

from cascadebench import stats as cs
from cascadebench.stats.data import as_task_scores


def records_from(rows_by_condition: dict[str, list[list[float]]]) -> list[dict[str, object]]:
    return [
        {"task_id": f"t{task:02d}", "condition": condition, "attempt": attempt, "reward": reward}
        for condition, rows in rows_by_condition.items()
        for task, row in enumerate(rows)
        for attempt, reward in enumerate(row)
    ]


def test_mappings_objects_and_namedtuples_give_the_same_table() -> None:
    """Records may be mappings, Trial objects or any object with the fields."""
    records = records_from({"A": T2A, "B": T3B})
    as_trials = [cs.Trial(**r) for r in records]  # type: ignore[arg-type]
    Row = namedtuple("Row", "task_id condition attempt reward")
    as_tuples = [Row(**r) for r in records]
    tables = [cs.aggregate_trials(items) for items in (records, as_trials, as_tuples)]
    for table in tables:
        assert table.conditions == ("A", "B")
        assert len(table.task_ids) == 8
        np.testing.assert_array_equal(table.scores("A").means, np.mean(T2A, axis=1))
        assert table.paired("A", "B").differences.tolist() == pytest.approx(
            (np.mean(T2A, axis=1) - np.mean(T3B, axis=1)).tolist()
        )


def test_dataframe_input() -> None:
    """A pandas data frame with the right columns works (pandas is used here only)."""
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame(records_from({"A": T2A}))
    table = cs.aggregate_trials(frame)
    np.testing.assert_array_equal(table.scores("A").means, np.mean(T2A, axis=1))
    # A 'valid' column present for some records only is NaN elsewhere: NaN means not specified.
    records = records_from({"A": T2A})
    records[0]["valid"] = False
    partial = cs.aggregate_trials(pd.DataFrame(records), invalid_policy="exclude")
    assert partial.counts("A").n_flagged_invalid == 1
    assert partial.counts("A").n_valid == 31


def test_record_order_does_not_matter() -> None:
    """Tables are ordered by sorted ids and attempt index, not by arrival order."""
    records = records_from({"A": T2A, "B": T3B})
    shuffled = records.copy()
    random.Random(4).shuffle(shuffled)
    first = cs.aggregate_trials(records).paired("A", "B")
    second = cs.aggregate_trials(shuffled).paired("A", "B")
    assert first.task_ids == second.task_ids
    for a, b in zip(first.first.attempts, second.first.attempts, strict=True):
        np.testing.assert_array_equal(a, b)


def test_counts_without_unusable_trials() -> None:
    table = cs.aggregate_trials(records_from({"A": T2A, "B": [[1]] * 8}))
    counts = table.counts("A")
    assert (counts.n_tasks, counts.n_records, counts.n_valid, counts.n_unusable) == (8, 32, 32, 0)
    assert (counts.min_attempts, counts.max_attempts) == (4, 4)
    assert table.counts("B").n_attempts_analysed == 8
    assert table.invalid_policy is None


def _with_problems() -> list[dict[str, object]]:
    records = records_from(
        {"A": [[1, 0, 1], [1, 1, 1], [0, 0, 0]], "B": [[1, 1, 0], [0, 0, 1], [1, 0, 0]]}
    )
    records[1]["reward"] = None  # A, t00, attempt 1: no reward
    records[3]["valid"] = False  # A, t01, attempt 0: flagged invalid (reward 1 ignored)
    records[10]["reward"] = float("nan")  # B, t00 (index 9..11), attempt 1: NaN counts as missing
    return records


def test_unusable_trials_need_an_explicit_policy() -> None:
    """Default: refuse, and say how many trials of each kind were found."""
    with pytest.raises(cs.InvalidTrialsError) as error:
        cs.aggregate_trials(_with_problems())
    message = str(error.value)
    assert "'A': 1 flagged invalid, 1 without a reward" in message
    assert "'B': 0 flagged invalid, 1 without a reward" in message
    assert "invalid_policy='exclude'" in message and "count_as_zero" in message


def test_exclude_policy_reports_and_removes() -> None:
    table = cs.aggregate_trials(_with_problems(), invalid_policy="exclude")
    a = table.counts("A")
    assert (a.n_flagged_invalid, a.n_missing_reward, a.n_absent) == (1, 1, 0)
    assert (a.n_excluded, a.n_counted_as_zero, a.n_valid, a.n_records) == (2, 0, 7, 9)
    assert (a.min_attempts, a.max_attempts, a.balanced) == (2, 3, False)
    scores = table.scores("A")
    assert scores.attempts[0].tolist() == [1.0, 1.0]  # attempt 1 removed
    assert scores.attempts[1].tolist() == [1.0, 1.0]  # flagged attempt 0 removed
    assert table.counts("B").n_missing_reward == 1


def test_count_as_zero_policy_reports_and_scores_zero() -> None:
    table = cs.aggregate_trials(_with_problems(), invalid_policy="count_as_zero")
    a = table.counts("A")
    assert (a.n_counted_as_zero, a.n_excluded, a.n_attempts_analysed) == (2, 0, 9)
    scores = table.scores("A")
    assert scores.attempts[0].tolist() == [1.0, 0.0, 1.0]
    assert scores.attempts[1].tolist() == [0.0, 1.0, 1.0]  # the flagged reward 1 became 0


def test_expected_attempts_detects_absent_trials() -> None:
    records = records_from({"A": [[1, 0, 1], [1, 1], [0]]})
    with pytest.raises(cs.InvalidTrialsError, match="3 absent"):
        cs.aggregate_trials(records, expected_attempts=3)
    table = cs.aggregate_trials(records, expected_attempts=3, invalid_policy="count_as_zero")
    assert table.counts("A").n_absent == 3
    assert table.scores("A").attempts[2].tolist() == [0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="attempt index 2"):
        cs.aggregate_trials(records, expected_attempts=2)
    with pytest.raises(ValueError, match="no entry"):
        cs.aggregate_trials(records, expected_attempts={"B": 3})


def test_task_with_every_trial_excluded_is_listed() -> None:
    records = records_from({"A": [[1, 0], [1, 1], [0, 1]], "B": [[1, 1], [0, 0], [1, 0]]})
    for record in records:
        if record["condition"] == "A" and record["task_id"] == "t01":
            record["valid"] = False
    table = cs.aggregate_trials(records, invalid_policy="exclude")
    counts = table.counts("A")
    assert counts.tasks_without_reward == ("t01",)
    assert (counts.n_tasks, counts.n_tasks_analysed) == (3, 2)
    scores = table.scores("A")
    assert scores.task_ids == ("t00", "t02")
    assert scores.dropped_tasks == ("t01",)
    with pytest.raises(cs.UnpairedTasksError, match="'B' only"):
        table.paired("A", "B")
    pair = table.paired("A", "B", unpaired="drop")
    assert pair.task_ids == ("t00", "t02")
    assert pair.dropped_tasks == ("t01",)
    assert pair.policy == "drop"


def test_unpaired_tasks_are_refused_unless_a_policy_is_given() -> None:
    """A task run under one condition only makes the pair unbalanced."""
    records = records_from({"A": [[1], [0], [1], [1]], "B": [[1], [1], [0]]})
    table = cs.aggregate_trials(records)
    with pytest.raises(cs.UnpairedTasksError) as error:
        table.paired("A", "B")
    assert "1 of 4 tasks" in str(error.value) and "'t03'" in str(error.value)
    assert "unpaired='drop'" in str(error.value)
    pair = table.paired("A", "B", unpaired="drop")
    assert pair.n_tasks == 3 and pair.dropped_tasks == ("t03",)
    # Single-condition analyses are unaffected.
    assert table.scores("A").n_tasks == 4


def test_unequal_attempts_are_allowed_and_visible() -> None:
    table = cs.aggregate_trials(
        records_from({"A": [[1, 0, 1], [1], [0, 0]], "B": [[1], [1, 1], [0]]})
    )
    pair = table.paired("A", "B")
    assert not pair.is_balanced
    assert table.attempt_counts("A") == {"t00": 3, "t01": 1, "t02": 2}


@pytest.mark.parametrize(
    ("change", "error", "match"),
    [
        ({"reward": 1.5}, ValueError, "outside"),
        ({"reward": -0.1}, ValueError, "outside"),
        ({"reward": "1"}, TypeError, "reward must be a number"),
        ({"attempt": -1}, ValueError, "at least 0"),
        ({"attempt": 1.5}, ValueError, "whole number"),
        ({"task_id": None}, ValueError, "no task_id"),
        ({"condition": float("nan")}, ValueError, "no condition"),
        ({"task_id": ["x"]}, TypeError, "hashable"),
        ({"valid": "yes"}, TypeError, "valid must be"),
    ],
)
def test_bad_records_are_rejected(change: dict[str, object], error: type, match: str) -> None:
    records = records_from({"A": [[1, 0], [1, 1]]})
    records[2].update(change)
    with pytest.raises(error, match=match):
        cs.aggregate_trials(records)


def test_structural_errors() -> None:
    with pytest.raises(ValueError, match="no trial records"):
        cs.aggregate_trials([])
    with pytest.raises(ValueError, match="no field"):
        cs.aggregate_trials([{"task_id": 1, "condition": "A", "attempt": 0}])
    with pytest.raises(ValueError, match="no attribute"):
        cs.aggregate_trials([(1, "A", 0, 1.0)])
    with pytest.raises(TypeError, match="iterable"):
        cs.aggregate_trials({"task_id": 1})
    duplicate = records_from({"A": [[1, 0]]}) + records_from({"A": [[1]]})
    with pytest.raises(ValueError, match="duplicate"):
        cs.aggregate_trials(duplicate)
    with pytest.raises(ValueError, match="invalid_policy"):
        cs.aggregate_trials(records_from({"A": [[1]]}), invalid_policy="drop")  # type: ignore[arg-type]
    table = cs.aggregate_trials(records_from({"A": [[1]], "B": [[0]]}))
    with pytest.raises(ValueError, match="unknown condition"):
        table.scores("C")
    with pytest.raises(ValueError, match="two different"):
        table.paired("A", "A")
    with pytest.raises(ValueError, match="unpaired"):
        table.paired("A", "B", unpaired="keep")  # type: ignore[arg-type]


def test_boolean_rewards_and_numpy_types() -> None:
    records = [
        {"task_id": np.int64(1), "condition": "A", "attempt": np.int32(0), "reward": True},
        {"task_id": np.int64(1), "condition": "A", "attempt": 1, "reward": np.float32(0.0)},
        {
            "task_id": 2,
            "condition": "A",
            "attempt": 0,
            "reward": np.bool_(False),
            "valid": np.bool_(True),
        },
    ]
    table = cs.aggregate_trials(records)
    assert table.scores("A").means.tolist() == [0.5, 0.0]


def test_results_are_frozen() -> None:
    table = cs.aggregate_trials(records_from({"A": [[1]]}), expected_attempts=1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        table.counts("A").n_valid = 3  # type: ignore[misc]
    with pytest.raises(TypeError):
        table.expected_attempts["A"] = 2  # type: ignore[index]
    scores = table.scores("A")
    with pytest.raises(ValueError):
        scores.means[0] = 0.0


def test_task_scores_inputs() -> None:
    """ScoresLike inputs: 2-D arrays with NaN for a missing attempt, ragged lists, TaskScores."""
    matrix = np.array([[1.0, np.nan, 0.0], [1.0, 1.0, 1.0]])
    table = as_task_scores(matrix)
    assert table.counts.tolist() == [2, 3]
    assert table.means.tolist() == [0.5, 1.0]
    with pytest.raises(ValueError, match="no valid attempt"):
        as_task_scores([[math.nan, math.nan], [1.0]])
    with pytest.raises(ValueError, match="single value"):
        as_task_scores([1.0, 0.0])
    with pytest.raises(ValueError, match="outside"):
        as_task_scores([[1.2]])
    with pytest.raises(ValueError, match="two-dimensional"):
        as_task_scores(np.array([1.0, 0.0]))
    long = cs.TaskScores.from_long([1, 0, 1, 1], ["x", "y", "x", "y"])
    assert long.task_ids == ("x", "y") and long.means.tolist() == [1.0, 0.5]
    with pytest.raises(ValueError, match="same tasks"):
        cs.PairedScores(cs.TaskScores.from_rows([[1]]), cs.TaskScores.from_rows([[1], [0]]))
