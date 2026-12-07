"""Per-task score tables, and the layer that builds them from trial records.

Every estimator in this package works on *per-task* data: the task is the
independent unit, and the attempts made on it are repeated measurements of that
task.  This module holds the containers the estimators consume and the function
that produces them from raw trial records.

``TaskScores``
    The valid rewards of one condition, one row per task (rows may have
    different lengths).  Rewards lie in [0, 1].
``PairedScores``
    Two ``TaskScores`` for the same tasks in the same order.
``aggregate_trials``
    Turns trial records (``task_id``, ``condition``, ``attempt``, ``reward``
    and optionally ``valid``) into a ``TrialTable``.  ``TrialTable.scores`` and
    ``TrialTable.paired`` return the containers above and
    ``TrialTable.counts`` the numbers a paper must report.

Nothing is dropped, filled in or re-weighted without an explicit instruction:

* a trial flagged ``valid=False``, a trial without a reward and (with
  ``expected_attempts``) a planned attempt without any record are *unusable*;
  if there is any, ``aggregate_trials`` raises ``InvalidTrialsError`` unless
  ``invalid_policy`` says to exclude them or to count them as reward 0, and
  every count is kept in ``ConditionCounts``;
* two conditions whose tasks with rewards differ are refused by
  ``TrialTable.paired`` (``UnpairedTasksError``) unless ``unpaired="drop"``;
  the dropped tasks are listed on the result.

Tasks and conditions are ordered by sorted id, and attempts by attempt index,
so the tables (and therefore every resampling result computed from them) do not
depend on the order in which the records arrive.
"""

from __future__ import annotations

import math
import numbers
from collections import Counter
from collections.abc import Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from types import MappingProxyType
from typing import Any, Literal

import numpy as np

from cascadebench.stats._validation import (
    REWARD_ATOL,
    FloatArray,
    IndexArray,
    check_choice,
    check_int,
    factorize,
    is_real,
)

__all__ = [
    "ConditionCounts",
    "InvalidPolicy",
    "InvalidTrialsError",
    "PairedScores",
    "ScoresLike",
    "TaskScores",
    "Trial",
    "TrialTable",
    "UnpairedPolicy",
    "UnpairedTasksError",
    "aggregate_trials",
]

InvalidPolicy = Literal["exclude", "count_as_zero"]
UnpairedPolicy = Literal["error", "drop"]

INVALID_POLICIES: tuple[str, ...] = ("exclude", "count_as_zero")
UNPAIRED_POLICIES: tuple[str, ...] = ("error", "drop")


class InvalidTrialsError(ValueError):
    """Some trials have no usable reward and no ``invalid_policy`` was given."""


class UnpairedTasksError(ValueError):
    """Two conditions do not have rewards for the same tasks and no policy was given."""


# ---------------------------------------------------------------------------
# Reading rows of rewards
# ---------------------------------------------------------------------------


def _to_float_array(values: Any, what: str) -> FloatArray:
    """Convert to a new float array; None becomes NaN."""
    raw = np.asarray(values)
    if raw.dtype.kind in "biuf":
        return raw.astype(np.float64)
    if raw.dtype.kind == "O":
        try:
            return raw.astype(np.float64)
        except (TypeError, ValueError):
            raise TypeError(f"{what} must contain only numbers, None or NaN") from None
    raise TypeError(f"{what} must contain only numbers, got dtype {raw.dtype}")


def _check_rewards(values: FloatArray, what: str) -> FloatArray:
    """Check that the non-missing entries are rewards in [0, 1]; clip rounding slack in place."""
    present = values[~np.isnan(values)]
    if present.size:
        low, high = float(present.min()), float(present.max())
        if math.isinf(low) or math.isinf(high):
            raise ValueError(f"{what} contains an infinite reward")
        if low < -REWARD_ATOL or high > 1.0 + REWARD_ATOL:
            offender = low if low < -REWARD_ATOL else high
            raise ValueError(f"{what} contains a reward outside [0, 1]: {offender!r}")
        np.clip(values, 0.0, 1.0, out=values)
    return values


def _row_to_rewards(row: Any, what: str) -> FloatArray:
    """One task's attempts as a float array; NaN marks a missing attempt."""
    if isinstance(row, (str, bytes)) or not isinstance(row, Iterable):
        raise TypeError(f"{what} must be a sequence of rewards, got {type(row).__name__}")
    values = _to_float_array(row if isinstance(row, np.ndarray) else list(row), what)
    if values.ndim != 1:
        raise ValueError(f"{what} must be one-dimensional, got shape {values.shape}")
    return _check_rewards(values, what)


def parse_rows(scores: Any, name: str = "scores") -> list[FloatArray]:
    """Return one array of valid rewards per task; NaN and None mark missing attempts.

    A row may come back empty (a task without a valid attempt).  Callers decide
    whether that is acceptable.
    """
    if isinstance(scores, TaskScores):
        return list(scores.attempts)
    if isinstance(scores, np.ndarray):
        if scores.ndim != 2:
            raise ValueError(
                f"{name} must be two-dimensional (tasks x attempts), got shape {scores.shape}; "
                "for one attempt per task pass rewards[:, None]"
            )
        matrix = _check_rewards(_to_float_array(scores, name), name)
        missing = np.isnan(matrix)
        if not missing.any():
            return list(matrix)
        return [row[~gaps] for row, gaps in zip(matrix, missing, strict=True)]
    if isinstance(scores, (str, bytes)) or not isinstance(scores, Iterable):
        raise TypeError(
            f"{name} must be a TaskScores, a 2-D array or a sequence of per-task sequences, "
            f"got {type(scores).__name__}"
        )
    rows: list[FloatArray] = []
    for position, row in enumerate(scores):
        if row is None or is_real(row) or isinstance(row, (str, bytes, bool, np.bool_)):
            raise ValueError(
                f"{name} must hold one sequence of attempt rewards per task, but row {position} "
                "is a single value; for one attempt per task pass [[r] for r in rewards]"
            )
        if not isinstance(row, Iterable):
            raise TypeError(f"{name} row {position} is not a sequence of rewards")
        values = _row_to_rewards(row, f"{name} row {position}")
        rows.append(values[~np.isnan(values)])
    return rows


# ---------------------------------------------------------------------------
# TaskScores
# ---------------------------------------------------------------------------


@dataclass(frozen=True, eq=False, repr=False)
class TaskScores:
    """The valid rewards of one condition: one row of attempts per task.

    Attributes
    ----------
    task_ids:
        One distinct, hashable id per task.
    attempts:
        One read-only float array per task with that task's valid rewards, each
        in [0, 1] and each row non-empty.  Rows may have different lengths.
    condition:
        Optional label of the condition the rewards belong to.
    dropped_tasks:
        Ids of tasks that an explicit policy removed while this table was built
        (see ``TrialTable.scores``); empty for a table constructed directly.

    The constructor validates and copies its input.  Use ``from_rows`` to build
    a table from a 2-D array or from ragged rows that mark missing attempts
    with NaN or None, and ``from_long`` for one reward per attempt plus a task
    id per attempt.
    """

    task_ids: tuple[Hashable, ...]
    attempts: tuple[FloatArray, ...]
    condition: Hashable | None = None
    dropped_tasks: tuple[Hashable, ...] = ()
    _flat: FloatArray = field(init=False, repr=False)
    _counts: IndexArray = field(init=False, repr=False)
    _starts: IndexArray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        rows = []
        for position, row in enumerate(self.attempts):
            what = f"attempts row {position}"
            values = _row_to_rewards(row, what)
            if np.isnan(values).any():
                raise ValueError(
                    f"{what} contains NaN; TaskScores holds valid rewards only "
                    "(TaskScores.from_rows drops missing attempts)"
                )
            rows.append(values)
        self._install(tuple(self.task_ids), rows, self.condition, tuple(self.dropped_tasks))

    def _install(
        self,
        task_ids: tuple[Hashable, ...],
        rows: Sequence[FloatArray],
        condition: Hashable | None,
        dropped_tasks: tuple[Hashable, ...],
    ) -> None:
        if len(task_ids) != len(rows):
            raise ValueError(f"{len(task_ids)} task ids for {len(rows)} rows of attempts")
        if not rows:
            raise ValueError("a score table needs at least one task")
        try:
            distinct = len(set(task_ids))
        except TypeError:
            raise TypeError("task ids must be hashable") from None
        if distinct != len(task_ids):
            repeated = [task for task, seen in Counter(task_ids).items() if seen > 1]
            raise ValueError(f"task ids must be distinct; repeated: {repeated[:5]!r}")
        counts = np.fromiter((row.size for row in rows), dtype=np.intp, count=len(rows))
        if not counts.all():
            empty = [task_ids[i] for i in np.flatnonzero(counts == 0)[:5]]
            raise ValueError(
                f"{int((counts == 0).sum())} task(s) have no valid attempt (e.g. {empty!r}); "
                "remove them explicitly, or build the table with aggregate_trials and choose "
                "an `invalid_policy`"
            )
        flat = np.concatenate(rows)
        starts = np.concatenate(([0], np.cumsum(counts)[:-1])).astype(np.intp)
        for array in (flat, counts, starts):
            array.setflags(write=False)
        bounds = zip(starts.tolist(), counts.tolist(), strict=True)
        set_field = object.__setattr__
        set_field(self, "task_ids", task_ids)
        set_field(self, "attempts", tuple(flat[start : start + size] for start, size in bounds))
        set_field(self, "condition", condition)
        set_field(self, "dropped_tasks", dropped_tasks)
        set_field(self, "_flat", flat)
        set_field(self, "_counts", counts)
        set_field(self, "_starts", starts)

    @classmethod
    def _from_rows_unchecked(
        cls,
        task_ids: tuple[Hashable, ...],
        rows: Sequence[FloatArray],
        condition: Hashable | None = None,
        dropped_tasks: tuple[Hashable, ...] = (),
    ) -> TaskScores:
        """Build from rows of rewards that have already been validated."""
        table = object.__new__(cls)
        table._install(task_ids, rows, condition, dropped_tasks)
        return table

    @classmethod
    def from_rows(
        cls,
        rows: Any,
        *,
        task_ids: Sequence[Hashable] | None = None,
        condition: Hashable | None = None,
    ) -> TaskScores:
        """Build a table from a 2-D array or from a sequence of per-task sequences.

        NaN and None mark missing attempts and are removed.  A task left without
        a valid attempt raises ``ValueError``.  Without ``task_ids`` the tasks
        are numbered ``0..N-1``.
        """
        parsed = parse_rows(rows, "rows")
        ids = tuple(range(len(parsed))) if task_ids is None else tuple(task_ids)
        return cls._from_rows_unchecked(ids, parsed, condition)

    @classmethod
    def from_long(
        cls,
        values: Any,
        task_ids: Any,
        *,
        condition: Hashable | None = None,
    ) -> TaskScores:
        """Build a table from one reward per attempt plus the task id of each attempt.

        Tasks keep the order in which their ids first appear; attempts keep
        their input order within a task.  Missing rewards are not accepted here.
        """
        if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
            raise TypeError(f"values must be a sequence of rewards, got {type(values).__name__}")
        rewards = _row_to_rewards(values, "values")
        if np.isnan(rewards).any():
            raise ValueError("values contains NaN; remove missing attempts first")
        if rewards.size == 0:
            raise ValueError("values is empty")
        index, labels = factorize("task_ids", task_ids, rewards.size)
        order = np.argsort(index, kind="stable")
        counts = np.bincount(index, minlength=len(labels))
        rows = np.split(rewards[order], np.cumsum(counts)[:-1])
        return cls._from_rows_unchecked(tuple(labels), rows, condition)

    # -- derived quantities -------------------------------------------------

    @property
    def n_tasks(self) -> int:
        """Number of tasks."""
        return len(self.task_ids)

    @property
    def n_attempts(self) -> int:
        """Total number of valid attempts over all tasks."""
        return int(self._flat.size)

    @property
    def counts(self) -> IndexArray:
        """Number of valid attempts per task (read-only array)."""
        return self._counts

    @cached_property
    def means(self) -> FloatArray:
        """Mean reward per task (read-only array)."""
        out: FloatArray = np.add.reduceat(self._flat, self._starts) / self._counts
        out.setflags(write=False)
        return out

    @cached_property
    def variances(self) -> FloatArray:
        """Per-task sample variance (``n - 1``) of the attempts; NaN for a single attempt."""
        deviations = self._flat - np.repeat(self.means, self._counts)
        sums = np.add.reduceat(deviations * deviations, self._starts)
        out = np.full(self.n_tasks, np.nan)
        repeated = self._counts >= 2
        out[repeated] = sums[repeated] / (self._counts[repeated] - 1)
        out.setflags(write=False)
        return out

    @property
    def is_balanced(self) -> bool:
        """True when every task has the same number of valid attempts."""
        return bool(self._counts.min() == self._counts.max())

    @cached_property
    def is_binary(self) -> bool:
        """True when every reward is exactly 0 or 1."""
        return bool(np.all((self._flat == 0.0) | (self._flat == 1.0)))

    def long(self) -> tuple[FloatArray, IndexArray]:
        """All rewards in task order and, for each, the position of its task."""
        return self._flat.copy(), np.repeat(np.arange(self.n_tasks), self._counts)

    def __repr__(self) -> str:
        low, high = int(self._counts.min()), int(self._counts.max())
        per_task = f"{low}" if low == high else f"{low}-{high}"
        label = "" if self.condition is None else f"condition={self.condition!r}, "
        dropped = f", dropped_tasks={len(self.dropped_tasks)}" if self.dropped_tasks else ""
        return f"TaskScores({label}n_tasks={self.n_tasks}, attempts_per_task={per_task}{dropped})"


ScoresLike = TaskScores | np.ndarray | Sequence[Sequence[float]]
"""What the estimators accept as attempt-level scores of one condition.

A ``TaskScores``; a 2-D float array (tasks x attempts) with NaN for a missing
attempt; or a sequence of per-task sequences, which may be ragged.
"""


def as_task_scores(scores: Any, name: str = "scores") -> TaskScores:
    """Normalise ``ScoresLike`` input; every task must have at least one valid attempt."""
    if isinstance(scores, TaskScores):
        return scores
    rows = parse_rows(scores, name)
    try:
        return TaskScores._from_rows_unchecked(tuple(range(len(rows))), rows)
    except ValueError as error:
        raise ValueError(f"{name}: {error}") from None


# ---------------------------------------------------------------------------
# PairedScores
# ---------------------------------------------------------------------------


@dataclass(frozen=True, eq=False, repr=False)
class PairedScores:
    """Two conditions scored on the same tasks, in the same task order.

    Attributes
    ----------
    first, second:
        The two conditions.  Differences are always ``first - second``.
    dropped_tasks:
        Ids of tasks an explicit policy removed to form the pair.
    policy:
        The ``unpaired`` policy the pair was built with (``"error"`` when the
        pair was constructed directly or no task was dropped).
    """

    first: TaskScores
    second: TaskScores
    dropped_tasks: tuple[Hashable, ...] = ()
    policy: str = "error"

    def __post_init__(self) -> None:
        if not isinstance(self.first, TaskScores) or not isinstance(self.second, TaskScores):
            raise TypeError("first and second must be TaskScores")
        if self.first.task_ids != self.second.task_ids:
            detail = (
                "with different ids or a different order"
                if self.first.n_tasks == self.second.n_tasks
                else f"first has {self.first.n_tasks} tasks, second has {self.second.n_tasks}"
            )
            raise ValueError(
                f"the two conditions must cover the same tasks in the same order ({detail})"
            )
        object.__setattr__(self, "dropped_tasks", tuple(self.dropped_tasks))

    @classmethod
    def from_rows(
        cls,
        first: Any,
        second: Any,
        *,
        task_ids: Sequence[Hashable] | None = None,
    ) -> PairedScores:
        """Build a pair from two row-aligned inputs (see ``TaskScores.from_rows``)."""
        return cls(
            TaskScores.from_rows(first, task_ids=task_ids),
            TaskScores.from_rows(second, task_ids=task_ids),
        )

    @property
    def task_ids(self) -> tuple[Hashable, ...]:
        """Ids of the paired tasks."""
        return self.first.task_ids

    @property
    def n_tasks(self) -> int:
        """Number of paired tasks."""
        return self.first.n_tasks

    @cached_property
    def differences(self) -> FloatArray:
        """Per-task difference of mean rewards, ``first - second`` (read-only array)."""
        out: FloatArray = self.first.means - self.second.means
        out.setflags(write=False)
        return out

    @property
    def is_balanced(self) -> bool:
        """True when, within each condition, every task has the same number of attempts."""
        return self.first.is_balanced and self.second.is_balanced

    @property
    def is_single_attempt_binary(self) -> bool:
        """True when both conditions have exactly one attempt per task and 0/1 rewards."""
        single = int(self.first.counts.max()) == 1 and int(self.second.counts.max()) == 1
        return single and self.first.is_binary and self.second.is_binary

    def __repr__(self) -> str:
        dropped = f", dropped_tasks={len(self.dropped_tasks)}" if self.dropped_tasks else ""
        return (
            f"PairedScores(first={self.first.condition!r}, second={self.second.condition!r}, "
            f"n_tasks={self.n_tasks}, policy={self.policy!r}{dropped})"
        )


def as_pair(first: Any, second: Any = None) -> tuple[TaskScores, TaskScores]:
    """Normalise a ``PairedScores`` or two aligned ``ScoresLike`` inputs."""
    if isinstance(first, PairedScores):
        if second is not None:
            raise TypeError("pass either one PairedScores or two score tables, not both")
        return first.first, first.second
    if second is None:
        raise TypeError("a second score table is required unless the first is a PairedScores")
    table_first = as_task_scores(first, "first")
    table_second = as_task_scores(second, "second")
    if table_first.n_tasks != table_second.n_tasks:
        raise ValueError(
            "paired conditions must cover the same tasks in the same order; "
            f"first has {table_first.n_tasks} tasks, second has {table_second.n_tasks}"
        )
    if table_first.task_ids != table_second.task_ids:
        raise ValueError(
            "paired conditions must cover the same tasks in the same order, but the task ids "
            "differ; align them with aggregate_trials(...).paired(...)"
        )
    return table_first, table_second


# ---------------------------------------------------------------------------
# Trial records
# ---------------------------------------------------------------------------

_FIELDS: tuple[str, ...] = ("task_id", "condition", "attempt", "reward")


@dataclass(frozen=True)
class Trial:
    """One trial: one attempt of one task under one condition.

    ``reward`` is a number in [0, 1], or None when the trial produced no
    reward.  ``valid=False`` marks a trial that must not be scored as it stands
    (for example an infrastructure error classified by a pre-registered rule);
    its reward, if any, is ignored.
    """

    task_id: Hashable
    condition: Hashable
    attempt: int
    reward: float | None
    valid: bool = True


def _sorted_ids(ids: Iterable[Any]) -> tuple[Hashable, ...]:
    """Sort ids; fall back to (type name, repr) when they are not mutually comparable."""
    items = list(ids)
    try:
        return tuple(sorted(items))
    except TypeError:
        return tuple(sorted(items, key=lambda item: (type(item).__name__, repr(item))))


def _iter_records(records: Any) -> Iterator[tuple[Any, ...]]:
    """Yield ``(task_id, condition, attempt, reward, valid)`` per record (valid may be None)."""
    if hasattr(records, "columns") and hasattr(records, "to_dict"):
        records = records.to_dict("records")  # a data frame; this package never imports pandas
    if isinstance(records, (str, bytes, Mapping)) or not isinstance(records, Iterable):
        raise TypeError(
            "records must be an iterable of trial records (mappings or objects with the fields "
            f"task_id, condition, attempt, reward and optionally valid), got {type(records).__name__}"
        )
    for position, record in enumerate(records):
        if isinstance(record, Mapping):
            absent = [name for name in _FIELDS if name not in record]
            if absent:
                raise ValueError(f"trial record {position} has no field(s) {absent!r}")
            values = [record[name] for name in _FIELDS]
            values.append(record.get("valid"))
        else:
            absent = [name for name in _FIELDS if not hasattr(record, name)]
            if absent:
                raise ValueError(
                    f"trial record {position} ({type(record).__name__}) has no attribute(s) "
                    f"{absent!r}; a record is a mapping or an object with the fields task_id, "
                    "condition, attempt, reward and optionally valid"
                )
            values = [getattr(record, name) for name in _FIELDS]
            values.append(getattr(record, "valid", None))
        yield tuple(values)


def _parse_reward(value: Any, position: int) -> float | None:
    if value is None or type(value).__name__ in ("NAType", "NaTType"):
        return None
    if isinstance(value, (bool, np.bool_)):
        return float(value)
    if not isinstance(value, numbers.Real):
        raise TypeError(
            f"trial record {position}: reward must be a number in [0, 1] or None, "
            f"got {type(value).__name__}"
        )
    reward = float(value)
    if math.isnan(reward):
        return None
    if reward < -REWARD_ATOL or reward > 1.0 + REWARD_ATOL:
        raise ValueError(f"trial record {position}: reward {reward!r} is outside [0, 1]")
    return min(1.0, max(0.0, reward))


def _parse_valid(value: Any, position: int) -> bool:
    # None, NaN or a pandas NA (a data frame column filled in for records without the
    # field) mean "not specified": the trial is valid unless flagged otherwise.
    if value is None or type(value).__name__ == "NAType":
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    raise TypeError(
        f"trial record {position}: valid must be True, False or absent, got {type(value).__name__}"
    )


def _check_label(value: Any, what: str, position: int) -> Hashable:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        raise ValueError(f"trial record {position} has no {what}")
    try:
        hash(value)
    except TypeError:
        raise TypeError(
            f"trial record {position}: {what} must be hashable, got {type(value).__name__}"
        ) from None
    label: Hashable = value
    return label


@dataclass(frozen=True)
class ConditionCounts:
    """What happened to the trials of one condition.  Report these with every result.

    Attributes
    ----------
    condition:
        The condition.
    n_tasks:
        Tasks with at least one trial record under the condition.
    n_tasks_analysed:
        Tasks with at least one reward after ``invalid_policy`` was applied.
    n_records:
        Trial records read.
    n_valid:
        Records with a reward that are not flagged invalid.
    n_flagged_invalid:
        Records flagged ``valid=False`` (their reward, if any, is ignored).
    n_missing_reward:
        Records without a reward (None or NaN) that are not flagged invalid.
    n_absent:
        Planned attempts (``expected_attempts``) without any record, including
        every planned attempt of a planned task that has no record at all under
        the condition; 0 when no plan was given.
    n_excluded, n_counted_as_zero:
        Unusable trials (flagged, missing or absent) removed under
        ``invalid_policy="exclude"`` or scored 0 under ``"count_as_zero"``.
    n_attempts_analysed:
        Rewards that enter the analysis.
    min_attempts, max_attempts:
        Fewest and most analysed attempts on one task, over the analysed tasks.
    tasks_without_reward:
        Tasks with no analysed reward (every trial excluded, or a planned task
        without a record under ``"exclude"``); they are left out of every
        analysis of this condition.
    tasks_without_record:
        Planned tasks (``planned_tasks``, or every task seen under any
        condition when only ``expected_attempts`` is given) with no record at
        all under this condition; their planned attempts are in ``n_absent``.
        Empty when no plan was given.
    """

    condition: Hashable
    n_tasks: int
    n_tasks_analysed: int
    n_records: int
    n_valid: int
    n_flagged_invalid: int
    n_missing_reward: int
    n_absent: int
    n_excluded: int
    n_counted_as_zero: int
    n_attempts_analysed: int
    min_attempts: int
    max_attempts: int
    tasks_without_reward: tuple[Hashable, ...]
    tasks_without_record: tuple[Hashable, ...] = ()

    @property
    def n_unusable(self) -> int:
        """Flagged, missing and absent trials together."""
        return self.n_flagged_invalid + self.n_missing_reward + self.n_absent

    @property
    def balanced(self) -> bool:
        """True when every analysed task has the same number of analysed attempts."""
        return self.min_attempts == self.max_attempts


def _expected_by_condition(
    expected_attempts: Any, conditions: Sequence[Hashable]
) -> dict[Hashable, int] | None:
    if expected_attempts is None:
        return None
    if isinstance(expected_attempts, Mapping):
        absent = [name for name in conditions if name not in expected_attempts]
        if absent:
            raise ValueError(f"expected_attempts has no entry for condition(s) {absent!r}")
        return {
            name: check_int(f"expected_attempts[{name!r}]", expected_attempts[name], minimum=1)
            for name in conditions
        }
    planned = check_int("expected_attempts", expected_attempts, minimum=1)
    return dict.fromkeys(conditions, planned)


def _task_list(name: str, value: Any) -> tuple[Hashable, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise TypeError(f"{name} must be a sequence of task ids, got {type(value).__name__}")
    items = list(value)
    if not items:
        raise ValueError(f"{name} is empty")
    for item in items:
        if item is None or (isinstance(item, float) and math.isnan(item)):
            raise ValueError(f"{name} contains a missing task id")
        try:
            hash(item)
        except TypeError:
            raise TypeError(
                f"{name}: task ids must be hashable, got {type(item).__name__}"
            ) from None
    repeated = [task for task, count in Counter(items).items() if count > 1]
    if repeated:
        raise ValueError(f"{name} repeats task id(s) {repeated[:5]!r}")
    return _sorted_ids(items)


def _planned_tasks_by_condition(
    planned_tasks: Any, conditions: Sequence[Hashable]
) -> dict[Hashable, tuple[Hashable, ...]] | None:
    if planned_tasks is None:
        return None
    if isinstance(planned_tasks, Mapping):
        absent = [name for name in conditions if name not in planned_tasks]
        if absent:
            raise ValueError(f"planned_tasks has no entry for condition(s) {absent!r}")
        return {
            name: _task_list(f"planned_tasks[{name!r}]", planned_tasks[name]) for name in conditions
        }
    tasks = _task_list("planned_tasks", planned_tasks)
    return dict.fromkeys(conditions, tasks)


def aggregate_trials(
    records: Any,
    *,
    invalid_policy: InvalidPolicy | None = None,
    expected_attempts: int | Mapping[Hashable, int] | None = None,
    planned_tasks: Sequence[Hashable] | Mapping[Hashable, Sequence[Hashable]] | None = None,
) -> TrialTable:
    """Group trial records into per-condition, per-task rows of rewards.

    Parameters
    ----------
    records:
        An iterable of trial records, each a mapping or an object (for example
        ``Trial``) with the fields ``task_id``, ``condition``, ``attempt``
        (a non-negative int), ``reward`` (a number in [0, 1], or None) and
        optionally ``valid`` (bool; absent or None means True).  A pandas data
        frame with those columns is accepted too.
    invalid_policy:
        What to do with *unusable* trials: records flagged ``valid=False``,
        records without a reward, and planned attempts without a record.

        ``None`` (default)
            Raise ``InvalidTrialsError`` if there is any, with the counts per
            condition.  Nothing is decided on the analyst's behalf.
        ``"exclude"``
            Leave them out: a task's mean is taken over its usable attempts and
            a task without any is left out of that condition.  This is the
            primary analysis of the plan template (an unresolved
            infrastructure error is a missing value); it assumes that whether a
            trial failed is unrelated to the reward it would have earned.
        ``"count_as_zero"``
            Score them as reward 0: the conservative sensitivity analysis.
    expected_attempts:
        Planned attempts per task, as one int or a mapping from condition to
        int.  When given, an attempt index at or above the plan is an error and
        every planned ``(task, condition, attempt)`` without a record counts as
        absent (an unusable trial): it is in ``n_absent``, excluded under
        ``"exclude"`` and scored 0 under ``"count_as_zero"``.  The planned tasks
        are ``planned_tasks`` if given, otherwise every task that has a record
        under any condition (the paired design: every task is planned for every
        condition).  So a task the runner never recorded under one condition is
        counted there, not silently left out.  Without ``expected_attempts``,
        absent attempts cannot be detected.
    planned_tasks:
        The planned task set: one sequence of task ids for every condition, or
        a mapping from condition to its task ids (for designs that are not
        paired).  Needs ``expected_attempts``.  A record of a task outside a
        condition's plan is an error.

    Estimand and assumptions: this function estimates nothing.  It fixes the
    data model the estimators assume: within one task and condition the usable
    rewards are exchangeable repeated measurements of that task (the attempt
    index only orders them and detects duplicates), and different tasks are
    independent.

    Raises
    ------
    InvalidTrialsError
        If there are unusable trials and ``invalid_policy`` is None.
    ValueError
        For a reward outside [0, 1], a negative or unplanned attempt index, a
        record of an unplanned task, ``planned_tasks`` without
        ``expected_attempts``, a missing task id or condition, an empty input,
        or two records for the same ``(task, condition, attempt)``.
    TypeError
        For a record without the required fields or a field of the wrong type.
    """
    if invalid_policy is not None:
        check_choice("invalid_policy", invalid_policy, INVALID_POLICIES)
    cells: dict[Hashable, dict[Hashable, dict[int, tuple[float | None, bool]]]] = {}
    n_records = 0
    for position, (raw_task, raw_condition, raw_attempt, raw_reward, raw_valid) in enumerate(
        _iter_records(records)
    ):
        n_records += 1
        task_id = _check_label(raw_task, "task_id", position)
        condition_id = _check_label(raw_condition, "condition", position)
        try:
            attempt_index = check_int("attempt", raw_attempt, minimum=0)
        except (TypeError, ValueError) as error:
            raise type(error)(f"trial record {position}: {error}") from None
        reward = _parse_reward(raw_reward, position)
        valid = _parse_valid(raw_valid, position)
        slot = cells.setdefault(condition_id, {}).setdefault(task_id, {})
        if attempt_index in slot:
            raise ValueError(
                f"duplicate trial record for task {task_id!r}, condition {condition_id!r}, "
                f"attempt {attempt_index} (record {position}); resolve retries before the "
                "analysis so that each attempt has exactly one record"
            )
        slot[attempt_index] = (reward, valid)
    if n_records == 0:
        raise ValueError("no trial records")
    conditions = _sorted_ids(cells)
    planned = _expected_by_condition(expected_attempts, conditions)
    task_plan = _planned_tasks_by_condition(planned_tasks, conditions)
    if task_plan is not None and planned is None:
        raise ValueError(
            "planned_tasks needs expected_attempts: without it the number of planned attempts "
            "of a task that has no record is unknown"
        )
    if planned is not None and task_plan is None:
        # Paired design: every task seen under any condition was planned for every condition.
        seen = _sorted_ids({task for by_task in cells.values() for task in by_task})
        task_plan = dict.fromkeys(conditions, seen)
    rewards: dict[Hashable, dict[Hashable, tuple[float, ...]]] = {}
    counts: list[ConditionCounts] = []
    for condition_id in conditions:
        by_task = cells[condition_id]
        flagged = missing = absent = usable_total = 0
        rows: dict[Hashable, tuple[float, ...]] = {}
        if task_plan is not None:
            plan = task_plan[condition_id]
            plan_set = set(plan)
            outside = [task for task in by_task if task not in plan_set]
            if outside:
                raise ValueError(
                    f"condition {condition_id!r} has records of task(s) {outside[:5]!r} that are "
                    "not in planned_tasks"
                )
            task_order = plan
        else:
            task_order = _sorted_ids(by_task)
        for task_id in task_order:
            slot = by_task.get(task_id, {})
            indices = sorted(slot)
            if planned is not None:
                limit = planned[condition_id]
                if indices and indices[-1] >= limit:
                    raise ValueError(
                        f"task {task_id!r} under condition {condition_id!r} has attempt index "
                        f"{indices[-1]}, but expected_attempts plans {limit} (indices 0..{limit - 1})"
                    )
                indices = list(range(limit))
            row: list[float] = []
            for index in indices:
                if index not in slot:
                    absent += 1
                    usable = None
                else:
                    reward, valid = slot[index]
                    if not valid:
                        flagged += 1
                        usable = None
                    elif reward is None:
                        missing += 1
                        usable = None
                    else:
                        usable = reward
                if usable is not None:
                    usable_total += 1
                    row.append(usable)
                elif invalid_policy == "count_as_zero":
                    row.append(0.0)
            rows[task_id] = tuple(row)
        unusable = flagged + missing + absent
        lengths = [len(row) for row in rows.values() if row]
        counts.append(
            ConditionCounts(
                condition=condition_id,
                n_tasks=len(by_task),
                n_tasks_analysed=len(lengths),
                n_records=sum(len(slot) for slot in by_task.values()),
                n_valid=usable_total,
                n_flagged_invalid=flagged,
                n_missing_reward=missing,
                n_absent=absent,
                n_excluded=unusable if invalid_policy == "exclude" else 0,
                n_counted_as_zero=unusable if invalid_policy == "count_as_zero" else 0,
                n_attempts_analysed=sum(lengths),
                min_attempts=min(lengths, default=0),
                max_attempts=max(lengths, default=0),
                tasks_without_reward=tuple(task for task, row in rows.items() if not row),
                tasks_without_record=tuple(task for task in rows if task not in by_task),
            )
        )
        rewards[condition_id] = rows
    if invalid_policy is None and any(item.n_unusable for item in counts):
        detail = "; ".join(
            f"{item.condition!r}: {item.n_flagged_invalid} flagged invalid, "
            f"{item.n_missing_reward} without a reward, {item.n_absent} absent "
            f"(of {item.n_records + item.n_absent} trials)"
            for item in counts
            if item.n_unusable
        )
        raise InvalidTrialsError(
            f"unusable trials found ({detail}). Choose invalid_policy='exclude' (leave them out; "
            "the primary analysis when failures are unrelated to the reward) or "
            "invalid_policy='count_as_zero' (score them 0; the sensitivity analysis), and report "
            "the counts with the result"
        )
    all_tasks = {task for rows in rewards.values() for task in rows}
    return TrialTable(
        conditions=conditions,
        task_ids=_sorted_ids(all_tasks),
        invalid_policy=invalid_policy,
        expected_attempts=None if planned is None else MappingProxyType(planned),
        condition_counts=tuple(counts),
        _rewards=MappingProxyType({name: MappingProxyType(rows) for name, rows in rewards.items()}),
        planned_tasks=None if task_plan is None else MappingProxyType(task_plan),
    )


def _rows_for(
    cells: Mapping[Hashable, tuple[float, ...]], tasks: Sequence[Hashable]
) -> list[FloatArray]:
    return [np.asarray(cells[task], dtype=np.float64) for task in tasks]


@dataclass(frozen=True, eq=False, repr=False)
class TrialTable:
    """Trial records grouped by condition and task (built by ``aggregate_trials``).

    Attributes
    ----------
    conditions:
        The conditions, sorted.
    task_ids:
        Every task with a record under any condition, and every planned task,
        sorted.
    invalid_policy:
        The policy applied to unusable trials (None when there were none).
    expected_attempts:
        Planned attempts per condition, or None.
    condition_counts:
        One ``ConditionCounts`` per condition, in the order of ``conditions``.
    planned_tasks:
        Planned task ids per condition (given, or every recorded task when only
        ``expected_attempts`` was given), or None without a plan.
    """

    conditions: tuple[Hashable, ...]
    task_ids: tuple[Hashable, ...]
    invalid_policy: str | None
    expected_attempts: Mapping[Hashable, int] | None
    condition_counts: tuple[ConditionCounts, ...]
    _rewards: Mapping[Hashable, Mapping[Hashable, tuple[float, ...]]] = field(repr=False)
    planned_tasks: Mapping[Hashable, tuple[Hashable, ...]] | None = None

    def _condition(self, condition: Hashable) -> Mapping[Hashable, tuple[float, ...]]:
        try:
            return self._rewards[condition]
        except (KeyError, TypeError):
            raise ValueError(
                f"unknown condition {condition!r}; the table has {list(self.conditions)!r}"
            ) from None

    def counts(self, condition: Hashable) -> ConditionCounts:
        """The trial counts of one condition."""
        self._condition(condition)
        return self.condition_counts[self.conditions.index(condition)]

    def attempt_counts(self, condition: Hashable) -> dict[Hashable, int]:
        """Number of analysed attempts per task under ``condition`` (0 if all were excluded)."""
        return {task: len(row) for task, row in self._condition(condition).items()}

    def scores(self, condition: Hashable) -> TaskScores:
        """Per-task rewards of one condition, for the single-condition estimators.

        Every task with at least one analysed reward is included, whatever its
        number of attempts; each task gets weight 1/N in the mean of task means.
        Tasks whose trials were all excluded are left out and listed in
        ``TaskScores.dropped_tasks`` (and in ``ConditionCounts``).

        Raises
        ------
        ValueError
            If the condition is unknown or no task has an analysed reward.
        """
        cells = self._condition(condition)
        kept = [task for task, row in cells.items() if row]
        if not kept:
            raise ValueError(f"condition {condition!r} has no task with an analysed reward")
        return TaskScores._from_rows_unchecked(
            tuple(kept),
            _rows_for(cells, kept),
            condition,
            tuple(task for task, row in cells.items() if not row),
        )

    def paired(
        self,
        first: Hashable,
        second: Hashable,
        *,
        unpaired: UnpairedPolicy = "error",
    ) -> PairedScores:
        """Per-task rewards of two conditions on the same tasks, aligned by task id.

        A task is *paired* when it has at least one analysed reward under both
        conditions.  Tasks with records under either condition that are not
        paired (run under one condition only, or with every trial excluded
        under one of them) make the comparison unbalanced; ``unpaired``
        decides:

        ``"error"`` (default)
            Raise ``UnpairedTasksError`` listing them.
        ``"drop"``
            Analyse the paired tasks only; the others are listed in
            ``PairedScores.dropped_tasks`` and must be reported.  The estimate
            then refers to the paired tasks, which changes the task population
            if being unpaired is related to the task.

        Different numbers of attempts per task or per condition are allowed;
        each task's difference of means gets weight 1/N.

        Raises
        ------
        UnpairedTasksError
            If some tasks are not paired and ``unpaired="error"``.
        ValueError
            If a condition is unknown, the two conditions are the same, or no
            task is paired.
        """
        check_choice("unpaired", unpaired, UNPAIRED_POLICIES)
        if first == second:
            raise ValueError(f"a pair needs two different conditions, got {first!r} twice")
        cells_first = self._condition(first)
        cells_second = self._condition(second)
        tasks = [task for task in self.task_ids if task in cells_first or task in cells_second]
        kept = [task for task in tasks if cells_first.get(task) and cells_second.get(task)]
        dropped = [task for task in tasks if not (cells_first.get(task) and cells_second.get(task))]
        if dropped and unpaired == "error":
            only_first = [task for task in dropped if cells_first.get(task)]
            only_second = [task for task in dropped if cells_second.get(task)]
            neither = [task for task in dropped if task not in only_first + only_second]
            parts = [
                f"{len(dropped)} of {len(tasks)} tasks are not paired between {first!r} and "
                f"{second!r}:"
            ]
            if only_first:
                parts.append(
                    f"{len(only_first)} have rewards under {first!r} only (e.g. {only_first[:5]!r});"
                )
            if only_second:
                parts.append(
                    f"{len(only_second)} have rewards under {second!r} only (e.g. {only_second[:5]!r});"
                )
            if neither:
                parts.append(
                    f"{len(neither)} have every trial excluded under both (e.g. {neither[:5]!r});"
                )
            parts.append(
                f"pass unpaired='drop' to analyse the {len(kept)} paired tasks and report the "
                "dropped ones"
            )
            raise UnpairedTasksError(" ".join(parts))
        if not kept:
            raise ValueError(f"no task has analysed rewards under both {first!r} and {second!r}")
        ids = tuple(kept)
        return PairedScores(
            TaskScores._from_rows_unchecked(ids, _rows_for(cells_first, kept), first),
            TaskScores._from_rows_unchecked(ids, _rows_for(cells_second, kept), second),
            tuple(dropped),
            unpaired,
        )

    def __repr__(self) -> str:
        n_records = sum(item.n_records for item in self.condition_counts)
        n_unusable = sum(item.n_unusable for item in self.condition_counts)
        return (
            f"TrialTable(conditions={list(self.conditions)!r}, n_tasks={len(self.task_ids)}, "
            f"n_records={n_records}, n_unusable={n_unusable}, "
            f"invalid_policy={self.invalid_policy!r})"
        )
