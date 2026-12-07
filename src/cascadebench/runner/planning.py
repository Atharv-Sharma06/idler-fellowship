"""Work units, blocks and batches.

*Unit*: one (task digest, condition id, attempt index).  Its id is the
:class:`cascadebench.checkpoint.WorkUnit` id of the payload
``{"experiment", "task", "condition", "attempt"}``, so the same unit has the
same id in every invocation.

*Block*: all conditions of one task at one attempt index.  Paired designs
compare conditions within a block, so blocks are kept together: units of one
block are always planned into the same batch.

*Batch*: one Harbor job.  A Harbor job runs every task with every agent
(jobs.md 2.1), so a batch is a rectangle: a set of tasks x a set of conditions,
with ``n_samples = 1``.

How attempt indices map to Harbor trials
----------------------------------------
Each batch contains each (task, condition) pair **at most once**, and always
with ``-k 1``.  Attempt ``a`` of (task, condition) is therefore simply "the
trial of that pair in the batch the unit was planned into", and attributing a
trial to its unit needs only the trial's task path and agent entry, both
recorded in its ``lock.json``.  Harbor's own samples (``-k K``) are not used:
they are indistinguishable on disk (a ``TrialConfig`` carries no sample index,
jobs.md 4.4), so the mapping would be arbitrary, and a partly failed set of
samples could not be re-run as a rectangle.  Attempts are exchangeable, so
nothing is lost by realising them as separate batches; it also keeps the
budget package's priority order (every task's attempt 0 before any task's
attempt 1).

Batches are cut from the runnable units in priority order (attempt index, then
task order, then condition order): consecutive rows (task, attempt) that need
the same set of conditions and do not repeat a task form one batch of at most
``batch_size`` rows.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from cascadebench.checkpoint import WorkUnit
from cascadebench.runner.snapshot import TaskSnapshot

__all__ = ["BatchPlan", "Unit", "make_units", "plan_batches", "unit_payload"]


def unit_payload(experiment: str, task_digest: str, condition: str, attempt: int) -> dict[str, Any]:
    """The journal payload that identifies a unit."""
    return {
        "experiment": experiment,
        "task": task_digest,
        "condition": condition,
        "attempt": attempt,
    }


@dataclass(frozen=True)
class Unit:
    """One trial to obtain: (task, condition, attempt index)."""

    experiment: str
    task: TaskSnapshot
    condition: str
    attempt: int
    task_index: int
    condition_index: int

    @property
    def payload(self) -> dict[str, Any]:
        """The journal payload."""
        return unit_payload(self.experiment, self.task.digest, self.condition, self.attempt)

    @property
    def work_unit(self) -> WorkUnit:
        """The journal's :class:`WorkUnit`."""
        return WorkUnit(self.payload)

    @property
    def unit_id(self) -> str:
        """The journal unit id (hex SHA-256 of the payload)."""
        return self.work_unit.unit_id

    @property
    def label(self) -> str:
        """Readable name: ``<task dir>/<condition>/a<attempt>``."""
        return f"{self.task.dir_name}/{self.condition}/a{self.attempt}"

    @property
    def priority(self) -> tuple[int, int, int]:
        """Sort key: attempt index, then task order, then condition order."""
        return (self.attempt, self.task_index, self.condition_index)


def make_units(
    experiment: str, tasks: Sequence[TaskSnapshot], conditions: Sequence[str], attempts: int
) -> list[Unit]:
    """Every unit of the experiment, in priority order."""
    units = [
        Unit(experiment, task, condition, attempt, task_index, condition_index)
        for attempt in range(attempts)
        for task_index, task in enumerate(tasks)
        for condition_index, condition in enumerate(conditions)
    ]
    units.sort(key=lambda unit: unit.priority)
    return units


@dataclass(frozen=True)
class BatchPlan:
    """The units of one Harbor job: ``tasks`` x ``conditions``, one trial each."""

    tasks: tuple[TaskSnapshot, ...]
    conditions: tuple[str, ...]
    units: tuple[Unit, ...]

    @property
    def n_trials(self) -> int:
        """Number of trials (= units)."""
        return len(self.units)

    def unit_for(self, task_digest: str, condition: str) -> Unit | None:
        """The unit of (task, condition) in this batch, if any."""
        for unit in self.units:
            if unit.task.digest == task_digest and unit.condition == condition:
                return unit
        return None


def plan_batches(units: Iterable[Unit], *, batch_size: int) -> list[BatchPlan]:
    """Cut runnable units into rectangular batches; see the module docstring."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    rows: dict[tuple[int, int], list[Unit]] = {}
    for unit in sorted(units, key=lambda item: item.priority):
        rows.setdefault((unit.attempt, unit.task_index), []).append(unit)
    batches: list[BatchPlan] = []
    current: list[list[Unit]] = []
    current_conditions: tuple[str, ...] | None = None
    current_tasks: set[str] = set()

    def flush() -> None:
        if current:
            members = [unit for row in current for unit in row]
            tasks = tuple(row[0].task for row in current)
            batches.append(
                BatchPlan(tasks=tasks, conditions=current_conditions or (), units=tuple(members))
            )

    for key in sorted(rows):
        row = sorted(rows[key], key=lambda unit: unit.condition_index)
        conditions = tuple(unit.condition for unit in row)
        task = row[0].task.digest
        if current and (
            conditions != current_conditions or task in current_tasks or len(current) >= batch_size
        ):
            flush()
            current, current_tasks = [], set()
        current.append(row)
        current_conditions = conditions
        current_tasks.add(task)
    flush()
    return batches
