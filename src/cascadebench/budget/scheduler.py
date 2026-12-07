"""Budget-aware admission of work, and a rule for halting a run.  Pure; no I/O.

Blocks
------
A *block* is every condition of one task at one attempt index.  A paired design
compares conditions within a task, so a block is admitted whole or not at all:
admitting three of four conditions would leave a task that cannot be compared.

Admission
---------
:func:`admit_blocks` walks the blocks in the order given (their priority) and
reserves, for each unit, the *upper* per-trial cost of its group from the cost
model.  A block is admitted while the running total of reserved amounts stays
at or below ``cap * (1 - safety_margin)``.

* ``AdmissionPolicy.PREFIX`` (default): stop at the first block that does not
  fit.  The admitted set is then always a prefix of the priority order, so
  which tasks get run never depends on which ones happen to be cheap.
* ``AdmissionPolicy.FIRST_FIT``: skip a block that does not fit and keep
  trying later ones.  Uses more of the budget but can favour cheap blocks.

The function is pure: ``cap`` is a number the caller supplies, normally
``ledger.experiment_balance(name).available``.  The reservations it returns are
what to hand to :func:`cascadebench.budget.gate.require_authorization`, which
checks them against the ledger again, atomically.  Units whose upper cost is
zero are admitted with their block but need no reservation; a plan that holds
only such units has ``needs_authorization == False`` and must not be taken to
the gate (the gate rejects an empty or zero estimate on purpose).

Halting
-------
:class:`HaltingRule` fires when actual spend on the units finished so far
exceeds ``factor`` times their expected cost.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType

from cascadebench.budget.errors import MoneyError, SchedulerError
from cascadebench.budget.estimator import CostModel
from cascadebench.budget.money import ZERO, canonical, exact_add, exact_mul, exact_sub, to_money

__all__ = [
    "AdmissionPlan",
    "AdmissionPolicy",
    "Block",
    "BlockDecision",
    "BlockOutcome",
    "HaltDecision",
    "HaltingRule",
    "WorkUnit",
    "admit_blocks",
    "check_plan_spend",
    "group_into_blocks",
]


def _label(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SchedulerError(f"{what} must be a non-empty string, got {value!r}")
    return value


def _money(value: object, what: str) -> Decimal:
    try:
        return to_money(value, what=what)
    except MoneyError as exc:
        raise SchedulerError(str(exc)) from exc


@dataclass(frozen=True, slots=True)
class WorkUnit:
    """One trial to run: one condition of one task at one attempt index.

    ``group`` is the key under which the cost model holds this unit's estimate:
    the model id when costs are estimated by model, the condition label when
    they are estimated by condition.
    """

    unit_id: str
    task: str
    attempt: int
    condition: str
    group: str

    def __post_init__(self) -> None:
        _label(self.unit_id, "unit_id")
        _label(self.task, "task")
        _label(self.condition, "condition")
        _label(self.group, "group")
        if type(self.attempt) is not int or self.attempt < 0:
            raise SchedulerError(f"attempt must be a non-negative int, got {self.attempt!r}")


@dataclass(frozen=True, slots=True)
class Block:
    """Every condition of one task at one attempt index."""

    task: str
    attempt: int
    units: tuple[WorkUnit, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "units", tuple(self.units))
        if not self.units:
            raise SchedulerError(f"block ({self.task!r}, {self.attempt}) has no units")
        for unit in self.units:
            if not isinstance(unit, WorkUnit):
                raise SchedulerError("a block holds WorkUnit values only")
            if unit.task != self.task or unit.attempt != self.attempt:
                raise SchedulerError(
                    f"unit {unit.unit_id!r} belongs to ({unit.task!r}, {unit.attempt}), "
                    f"not to block ({self.task!r}, {self.attempt})"
                )
        if len({unit.unit_id for unit in self.units}) != len(self.units):
            raise SchedulerError(f"block ({self.task!r}, {self.attempt}) repeats a unit id")
        if len({unit.condition for unit in self.units}) != len(self.units):
            raise SchedulerError(f"block ({self.task!r}, {self.attempt}) repeats a condition")

    @property
    def key(self) -> tuple[str, int]:
        """``(task, attempt)``."""
        return (self.task, self.attempt)

    @property
    def conditions(self) -> frozenset[str]:
        """The conditions this block contains."""
        return frozenset(unit.condition for unit in self.units)

    @property
    def unit_ids(self) -> tuple[str, ...]:
        """Ids of the block's units, in order."""
        return tuple(unit.unit_id for unit in self.units)


def group_into_blocks(
    units: Iterable[WorkUnit], *, require_same_conditions: bool = True
) -> tuple[Block, ...]:
    """Group units into blocks by ``(task, attempt)`` and put the blocks in a default priority order.

    Order: attempt index ascending, then tasks in order of first appearance.
    Every task therefore gets its first attempt before any task gets a second,
    which keeps the number of attempts per task balanced when the budget runs
    out.  Reorder the result if another priority is wanted.

    With ``require_same_conditions`` (the default) every block must contain the
    same set of conditions; a block that lacks one is an error, because it
    could not be part of a paired comparison.
    """
    grouped: dict[tuple[str, int], list[WorkUnit]] = {}
    task_order: dict[str, int] = {}
    seen_ids: set[str] = set()
    for unit in units:
        if not isinstance(unit, WorkUnit):
            raise SchedulerError(f"expected a WorkUnit, got {type(unit).__name__}")
        if unit.unit_id in seen_ids:
            raise SchedulerError(f"unit id {unit.unit_id!r} appears more than once")
        seen_ids.add(unit.unit_id)
        task_order.setdefault(unit.task, len(task_order))
        grouped.setdefault((unit.task, unit.attempt), []).append(unit)
    blocks = [
        Block(task=task, attempt=attempt, units=tuple(members))
        for (task, attempt), members in grouped.items()
    ]
    blocks.sort(key=lambda block: (block.attempt, task_order[block.task]))
    if require_same_conditions and blocks:
        reference = blocks[0].conditions
        for block in blocks:
            if block.conditions != reference:
                raise SchedulerError(
                    f"block {block.key} has conditions {sorted(block.conditions)} but block "
                    f"{blocks[0].key} has {sorted(reference)}; every block must hold every condition"
                )
    return tuple(blocks)


class AdmissionPolicy(StrEnum):
    """What to do with a block that does not fit under the cap."""

    PREFIX = "prefix"
    FIRST_FIT = "first_fit"


class BlockOutcome(StrEnum):
    """Why a block was or was not admitted."""

    ADMITTED = "admitted"
    OVER_CAP = "over_cap"
    AFTER_STOP = "after_stop"


@dataclass(frozen=True, slots=True)
class BlockDecision:
    """The admission decision for one block, with the amounts it would reserve."""

    block: Block
    outcome: BlockOutcome
    reserve: Decimal
    expected: Decimal

    @property
    def admitted(self) -> bool:
        """Whether the whole block was admitted."""
        return self.outcome is BlockOutcome.ADMITTED


@dataclass(frozen=True, slots=True)
class AdmissionPlan:
    """Result of :func:`admit_blocks`.

    ``reservations`` maps every admitted unit that needs money to the amount to
    reserve for it; it is exactly what the spend gate expects.  Admitted units
    whose upper cost is zero (a condition that calls no paid model) need no
    reservation and no permit; they are listed in ``free_unit_ids`` instead.
    ``expected_by_unit`` holds the expected cost of every admitted unit, free
    ones included.

    ``reserved_total`` never exceeds ``usable_cap``; when ``usable_cap`` is
    negative nothing is admitted and ``reserved_total`` is zero.
    ``assumption_groups`` names the groups, among the admitted units, whose
    costs rest on assumptions instead of pilot data; when it is not empty the
    whole plan must be presented as an assumption.
    """

    cap: Decimal
    safety_margin: Decimal
    usable_cap: Decimal
    policy: AdmissionPolicy
    decisions: tuple[BlockDecision, ...]
    reservations: Mapping[str, Decimal]
    free_unit_ids: tuple[str, ...]
    expected_by_unit: Mapping[str, Decimal]
    reserved_total: Decimal
    expected_total: Decimal
    assumption_groups: tuple[str, ...]

    @property
    def admitted(self) -> tuple[Block, ...]:
        """Admitted blocks, in priority order."""
        return tuple(decision.block for decision in self.decisions if decision.admitted)

    @property
    def unit_ids(self) -> tuple[str, ...]:
        """Ids of every admitted unit, paid or free, in priority order."""
        return tuple(unit_id for block in self.admitted for unit_id in block.unit_ids)

    @property
    def needs_authorization(self) -> bool:
        """Whether any admitted unit needs money, and therefore the spend gate."""
        return bool(self.reservations)

    @property
    def deferred(self) -> tuple[Block, ...]:
        """Blocks that were not admitted, in priority order."""
        return tuple(decision.block for decision in self.decisions if not decision.admitted)

    @property
    def unused(self) -> Decimal:
        """Part of the usable cap left unreserved."""
        return canonical(exact_sub(self.usable_cap, self.reserved_total))

    @property
    def contains_assumptions(self) -> bool:
        """Whether any admitted unit is costed from assumptions."""
        return bool(self.assumption_groups)

    @property
    def basis(self) -> str:
        """A one-line description of where the amounts come from, for the reservation record."""
        if self.assumption_groups:
            return (
                "ASSUMPTION (not measured) for group(s) "
                + ", ".join(self.assumption_groups)
                + "; upper per-trial cost reserved per unit"
            )
        return "pilot data; upper per-trial cost reserved per unit"


def admit_blocks(
    blocks: Sequence[Block],
    cost_model: CostModel,
    *,
    cap: Decimal,
    safety_margin: Decimal,
    policy: AdmissionPolicy = AdmissionPolicy.PREFIX,
) -> AdmissionPlan:
    """Admit whole blocks, in the order given, while their reserved total fits under the cap.

    ``cap`` is the money that may be committed, in USD.  ``safety_margin`` is
    the fraction of the cap to hold back, at least 0 and less than 1; the
    reserved total stays at or below ``cap * (1 - safety_margin)``.  Each unit
    reserves ``cost_model.upper(unit.group)``.

    Never admits part of a block.  Raises
    :class:`~cascadebench.budget.errors.MissingEstimateError` if any unit's
    group has no estimate, whether or not its block would be admitted, and
    :class:`~cascadebench.budget.errors.SchedulerError` for malformed input.
    """
    limit = _money(cap, "cap")
    margin = _money(safety_margin, "safety_margin")
    if not (0 <= margin < 1):
        raise SchedulerError(f"safety_margin must be at least 0 and less than 1, got {margin}")
    try:
        chosen = AdmissionPolicy(policy)
    except ValueError:
        raise SchedulerError(f"unknown admission policy {policy!r}") from None
    usable = canonical(exact_mul(limit, exact_sub(Decimal(1), margin)))

    seen_keys: set[tuple[str, int]] = set()
    seen_ids: set[str] = set()
    for block in blocks:
        if not isinstance(block, Block):
            raise SchedulerError(f"expected a Block, got {type(block).__name__}")
        if block.key in seen_keys:
            raise SchedulerError(f"block {block.key} appears more than once")
        seen_keys.add(block.key)
        for unit_id in block.unit_ids:
            if unit_id in seen_ids:
                raise SchedulerError(f"unit id {unit_id!r} appears in more than one block")
            seen_ids.add(unit_id)

    decisions: list[BlockDecision] = []
    reservations: dict[str, Decimal] = {}
    free_unit_ids: list[str] = []
    expected_by_unit: dict[str, Decimal] = {}
    assumed: dict[str, None] = {}
    reserved_total = ZERO
    expected_total = ZERO
    stopped = False
    for block in blocks:
        uppers = {unit.unit_id: cost_model.upper(unit.group) for unit in block.units}
        expecteds = {unit.unit_id: cost_model.expected(unit.group) for unit in block.units}
        reserve = ZERO
        expected = ZERO
        for unit_id in block.unit_ids:
            reserve = exact_add(reserve, uppers[unit_id])
            expected = exact_add(expected, expecteds[unit_id])
        if stopped:
            outcome = BlockOutcome.AFTER_STOP
        elif exact_add(reserved_total, reserve) <= usable:
            outcome = BlockOutcome.ADMITTED
            reserved_total = exact_add(reserved_total, reserve)
            expected_total = exact_add(expected_total, expected)
            for unit_id, upper in uppers.items():
                if upper > 0:
                    reservations[unit_id] = upper
                else:
                    free_unit_ids.append(unit_id)
            expected_by_unit.update(expecteds)
            for unit in block.units:
                if cost_model.estimate(unit.group).is_assumption:
                    assumed.setdefault(unit.group)
        else:
            outcome = BlockOutcome.OVER_CAP
            stopped = chosen is AdmissionPolicy.PREFIX
        decisions.append(
            BlockDecision(
                block=block,
                outcome=outcome,
                reserve=canonical(reserve),
                expected=canonical(expected),
            )
        )
    return AdmissionPlan(
        cap=canonical(limit),
        safety_margin=margin,
        usable_cap=usable,
        policy=chosen,
        decisions=tuple(decisions),
        reservations=MappingProxyType(reservations),
        free_unit_ids=tuple(free_unit_ids),
        expected_by_unit=MappingProxyType(expected_by_unit),
        reserved_total=canonical(reserved_total),
        expected_total=canonical(expected_total),
        assumption_groups=tuple(assumed),
    )


@dataclass(frozen=True, slots=True)
class HaltDecision:
    """Outcome of a :class:`HaltingRule` check.  All amounts in USD."""

    halt: bool
    actual: Decimal
    expected: Decimal
    threshold: Decimal
    completed_units: int
    reason: str


@dataclass(frozen=True, slots=True)
class HaltingRule:
    """Halt when actual spend runs ahead of the estimate by more than ``factor``.

    The rule fires when ``actual > factor * expected``, where both figures cover
    the same finished units, once at least ``min_completed_units`` units have
    finished.  ``factor`` is a ``Decimal`` of at least 1: ``Decimal("1.5")``
    halts a run that costs more than 150 percent of what was expected for the
    work done so far.  A single expensive trial can trip the rule when few
    units have finished; raise ``min_completed_units`` to wait for more.
    """

    factor: Decimal
    min_completed_units: int = 1

    def __post_init__(self) -> None:
        factor = _money(self.factor, "factor")
        if factor < 1:
            raise SchedulerError(f"factor must be at least 1, got {factor}")
        object.__setattr__(self, "factor", factor)
        if type(self.min_completed_units) is not int or self.min_completed_units < 1:
            raise SchedulerError("min_completed_units must be an int of at least 1")

    def evaluate(self, *, actual: Decimal, expected: Decimal, completed_units: int) -> HaltDecision:
        """Compare ``actual`` spend with the ``expected`` cost of the same finished units."""
        spent = _money(actual, "actual")
        planned = _money(expected, "expected")
        if spent < 0 or planned < 0:
            raise SchedulerError("actual and expected spend must not be negative")
        if type(completed_units) is not int or completed_units < 0:
            raise SchedulerError("completed_units must be a non-negative int")
        threshold = canonical(exact_mul(planned, self.factor))
        if completed_units < self.min_completed_units:
            halt = False
            reason = (
                f"{completed_units} unit(s) finished; the rule waits for {self.min_completed_units}"
            )
        elif spent > threshold:
            halt = True
            reason = (
                f"actual spend {spent} USD on {completed_units} finished unit(s) exceeds "
                f"{self.factor} x the expected {planned} USD (= {threshold} USD)"
            )
        else:
            halt = False
            reason = (
                f"actual spend {spent} USD on {completed_units} finished unit(s) is within "
                f"{self.factor} x the expected {planned} USD (= {threshold} USD)"
            )
        return HaltDecision(
            halt=halt,
            actual=canonical(spent),
            expected=canonical(planned),
            threshold=threshold,
            completed_units=completed_units,
            reason=reason,
        )


def check_plan_spend(
    plan: AdmissionPlan, actual_by_unit: Mapping[str, Decimal], rule: HaltingRule
) -> HaltDecision:
    """Apply ``rule`` to the units of ``plan`` that have finished.

    ``actual_by_unit`` maps each finished unit to what it actually cost.  The
    expected figure is the sum of the plan's expected costs for exactly those
    units.  A unit that is not part of the plan is an error.
    """
    actual = ZERO
    expected = ZERO
    for unit_id, cost in actual_by_unit.items():
        if unit_id not in plan.expected_by_unit:
            raise SchedulerError(f"unit {unit_id!r} is not an admitted unit of this plan")
        amount = _money(cost, f"actual cost of {unit_id!r}")
        if amount < 0:
            raise SchedulerError(f"actual cost of {unit_id!r} must not be negative")
        actual = exact_add(actual, amount)
        expected = exact_add(expected, plan.expected_by_unit[unit_id])
    return rule.evaluate(actual=actual, expected=expected, completed_units=len(actual_by_unit))
