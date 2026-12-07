"""Turning ledger entries into balances, and the rules every entry must obey.  Pure; no I/O.

Definitions
-----------
For the whole ledger:

* ``granted``   = sum of grants
* ``spent``     = sum of spends + sum of adjustments
* ``reserved``  = reservations still open (see below)
* ``available`` = ``granted - spent - reserved``

For one experiment:

* ``authorized_limit`` = limit of its most recent authorization (``None`` if none)
* ``spent``     = its spends + the adjustments attributed to it
* ``reserved``  = its reservations still open
* ``headroom``  = ``authorized_limit - spent - reserved``
* ``available`` = the largest new estimate the gate would accept right now:
  ``min(headroom, total available)``, where ``headroom`` counts as zero while
  there is no authorization

Open reservations are tracked per unit, in entry order: a reservation adds to
the unit's open amount, a spend consumes it (the part of a spend that is not
covered is the unit's *overrun*), a release hands the rest back.  A unit whose
spend stayed within its reservation therefore never changes ``available`` when
it is spent, only when its unused remainder is released.

Rules checked by :meth:`Book.apply`
-----------------------------------
* a grant ``ref`` is used once;
* a reservation needs an authorization for its experiment with enough headroom
  *and* enough available balance for its total (this is the spend gate), and
  none of its units may already hold an open reservation;
* a spend's ``(experiment, unit, model, source_ref)`` is recorded once;
* a release never exceeds the unit's open reservation;
* an adjustment never drives recorded spend below zero.

A spend is never refused for lack of balance or authorization: the money is
already gone and the ledger has to say so.  Negative ``available`` or
``headroom`` is how an overrun shows up, and the gate then refuses new work.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from cascadebench.budget.chain import EMPTY_HEAD, Head, scan
from cascadebench.budget.entries import (
    Adjustment,
    Authorization,
    Entry,
    EntryBody,
    Grant,
    Release,
    Reservation,
    Spend,
)
from cascadebench.budget.errors import (
    LedgerEntryError,
    LedgerInvariantError,
    MoneyError,
    SpendNotAuthorized,
)
from cascadebench.budget.money import ZERO, canonical, exact_add, exact_sub, to_money

__all__ = [
    "Balance",
    "Book",
    "ExperimentBalance",
    "GateDecision",
    "LedgerState",
    "UnitBalance",
    "VerificationReport",
    "replay",
    "verify_ledger",
]


@dataclass(frozen=True, slots=True)
class Balance:
    """Totals for the whole ledger, in USD."""

    granted: Decimal
    spent: Decimal
    reserved: Decimal
    available: Decimal


@dataclass(frozen=True, slots=True)
class ExperimentBalance:
    """Totals for one experiment, in USD."""

    experiment: str
    authorized_limit: Decimal | None
    spent: Decimal
    reserved: Decimal
    headroom: Decimal | None
    available: Decimal
    overrun: Decimal

    @property
    def authorized(self) -> bool:
        """Whether an authorization is on record (its limit may be zero)."""
        return self.authorized_limit is not None

    @property
    def granted(self) -> Decimal:
        """What the user made available to this experiment: the authorized limit, or zero."""
        return ZERO if self.authorized_limit is None else self.authorized_limit


@dataclass(frozen=True, slots=True)
class UnitBalance:
    """Running figures for one work unit, in USD."""

    experiment: str
    unit: str
    reserved_total: Decimal
    released_total: Decimal
    spent: Decimal
    outstanding: Decimal
    overrun: Decimal


@dataclass(frozen=True, slots=True)
class GateDecision:
    """Whether a new estimate of ``requested`` USD may be reserved for ``experiment``."""

    allowed: bool
    experiment: str
    requested: Decimal
    authorized_limit: Decimal | None
    headroom: Decimal | None
    available: Decimal
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LedgerState:
    """Immutable snapshot of all balances after the entry at ``head``."""

    head: Head
    total: Balance
    experiments: Mapping[str, ExperimentBalance]
    units: Mapping[tuple[str, str], UnitBalance]
    unattributed_adjustments: Decimal

    def experiment(self, name: str) -> ExperimentBalance:
        """Return the balance of ``name``; an experiment the ledger never saw has none of anything."""
        known = self.experiments.get(name)
        if known is not None:
            return known
        return ExperimentBalance(
            experiment=name,
            authorized_limit=None,
            spent=ZERO,
            reserved=ZERO,
            headroom=None,
            available=min(ZERO, self.total.available),
            overrun=ZERO,
        )

    def unit(self, experiment: str, unit: str) -> UnitBalance | None:
        """Return the figures of one unit, or ``None`` if the ledger never saw it."""
        return self.units.get((experiment, unit))

    def outstanding(self, experiment: str, unit: str) -> Decimal:
        """Return the open reservation of one unit (zero if none)."""
        found = self.units.get((experiment, unit))
        return ZERO if found is None else found.outstanding

    def outstanding_units(self, experiment: str) -> dict[str, Decimal]:
        """Return every unit of ``experiment`` that still holds an open reservation."""
        return {
            unit: balance.outstanding
            for (name, unit), balance in self.units.items()
            if name == experiment and balance.outstanding > 0
        }

    def evaluate_spend(self, experiment: str, amount: Decimal) -> GateDecision:
        """Say whether a new estimate of ``amount`` USD could be reserved for ``experiment`` now."""
        return _decide(
            experiment=experiment,
            requested=_positive_estimate(amount),
            limit=self.experiment(experiment).authorized_limit,
            headroom=self.experiment(experiment).headroom,
            total=self.total,
        )


def _positive_estimate(amount: object) -> Decimal:
    try:
        value = to_money(amount, what="estimate")
    except MoneyError as exc:
        raise LedgerEntryError(str(exc)) from exc
    if value <= 0:
        raise LedgerEntryError(
            f"an estimate must be positive, got {value}: a paid action cannot have a zero worst case"
        )
    return value


def _decide(
    *,
    experiment: str,
    requested: Decimal,
    limit: Decimal | None,
    headroom: Decimal | None,
    total: Balance,
) -> GateDecision:
    reasons: list[str] = []
    if limit is None or headroom is None:
        reasons.append(
            f"no authorization is on record for experiment {experiment!r} "
            "(recording one requires the user's explicit instruction)"
        )
    elif limit == 0:
        reasons.append(
            f"the authorization for experiment {experiment!r} has a limit of 0 USD "
            "(revoked), so nothing may be spent"
        )
    elif requested > headroom:
        reasons.append(
            f"authorization headroom is {headroom} USD (limit {limit} USD minus what is "
            f"already spent or reserved), less than the {requested} USD requested"
        )
    if requested > total.available:
        reasons.append(
            f"available balance is {total.available} USD (granted {total.granted}, spent "
            f"{total.spent}, reserved {total.reserved}), less than the {requested} USD requested"
        )
    return GateDecision(
        allowed=not reasons,
        experiment=experiment,
        requested=requested,
        authorized_limit=limit,
        headroom=headroom,
        available=total.available,
        reasons=tuple(reasons),
    )


class _Unit:
    __slots__ = ("outstanding", "overrun", "released_total", "reserved_total", "spent")

    def __init__(self) -> None:
        self.reserved_total = ZERO
        self.released_total = ZERO
        self.spent = ZERO
        self.outstanding = ZERO
        self.overrun = ZERO


class _Experiment:
    __slots__ = ("limit", "overrun", "reserved", "spent")

    def __init__(self) -> None:
        self.limit: Decimal | None = None
        self.spent = ZERO
        self.reserved = ZERO
        self.overrun = ZERO


class Book:
    """Running totals.  :meth:`apply` adds one entry body and enforces the rules.

    A failed :meth:`apply` raises before it changes anything, so a book stays
    usable after a refused entry.
    """

    def __init__(self) -> None:
        self._granted = ZERO
        self._spent = ZERO
        self._reserved = ZERO
        self._unattributed = ZERO
        self._experiments: dict[str, _Experiment] = {}
        self._units: dict[tuple[str, str], _Unit] = {}
        self._grant_refs: set[str] = set()
        self._spend_keys: set[tuple[str, str, str, str]] = set()

    # ------------------------------------------------------------------ queries

    @property
    def available(self) -> Decimal:
        """``granted - spent - reserved`` right now."""
        return exact_sub(exact_sub(self._granted, self._spent), self._reserved)

    def _total(self) -> Balance:
        return Balance(
            granted=canonical(self._granted),
            spent=canonical(self._spent),
            reserved=canonical(self._reserved),
            available=canonical(self.available),
        )

    def _headroom(self, experiment: _Experiment | None) -> Decimal | None:
        if experiment is None or experiment.limit is None:
            return None
        return exact_sub(exact_sub(experiment.limit, experiment.spent), experiment.reserved)

    def gate(self, experiment: str, amount: Decimal) -> GateDecision:
        """Decide whether ``amount`` USD may be newly reserved for ``experiment``."""
        found = self._experiments.get(experiment)
        headroom = self._headroom(found)
        return _decide(
            experiment=experiment,
            requested=_positive_estimate(amount),
            limit=None if found is None else found.limit,
            headroom=None if headroom is None else canonical(headroom),
            total=self._total(),
        )

    def outstanding(self, experiment: str, unit: str) -> Decimal:
        """Return the open reservation of one unit (zero if none)."""
        found = self._units.get((experiment, unit))
        return ZERO if found is None else found.outstanding

    def spent_total(self) -> Decimal:
        """Recorded spend of the whole ledger, adjustments included."""
        return canonical(self._spent)

    def spent_for(self, experiment: str) -> Decimal:
        """Recorded spend of one experiment, its adjustments included."""
        found = self._experiments.get(experiment)
        return ZERO if found is None else canonical(found.spent)

    # ------------------------------------------------------------------- update

    def apply(self, body: EntryBody) -> None:
        """Add one entry body.

        Raises :class:`~cascadebench.budget.errors.SpendNotAuthorized` when a
        reservation fails the spend gate and
        :class:`~cascadebench.budget.errors.LedgerInvariantError` for every
        other broken rule.
        """
        if isinstance(body, Grant):
            self._apply_grant(body)
        elif isinstance(body, Authorization):
            self._experiment(body.experiment).limit = body.limit
        elif isinstance(body, Reservation):
            self._apply_reservation(body)
        elif isinstance(body, Spend):
            self._apply_spend(body)
        elif isinstance(body, Release):
            self._apply_release(body)
        elif isinstance(body, Adjustment):
            self._apply_adjustment(body)
        else:
            raise LedgerInvariantError(f"not a ledger entry body: {type(body).__name__}")

    def _experiment(self, name: str) -> _Experiment:
        found = self._experiments.get(name)
        if found is None:
            found = self._experiments[name] = _Experiment()
        return found

    def _unit(self, experiment: str, unit: str) -> _Unit:
        key = (experiment, unit)
        found = self._units.get(key)
        if found is None:
            found = self._units[key] = _Unit()
        return found

    def _apply_grant(self, body: Grant) -> None:
        if body.ref in self._grant_refs:
            raise LedgerInvariantError(
                f"grant ref {body.ref!r} is already recorded; the same credit cannot be granted twice"
            )
        self._grant_refs.add(body.ref)
        self._granted = exact_add(self._granted, body.amount)

    def _apply_reservation(self, body: Reservation) -> None:
        held = sorted(unit for unit in body.units if self.outstanding(body.experiment, unit) > 0)
        if held:
            raise LedgerInvariantError(
                f"unit(s) {held} of experiment {body.experiment!r} already hold an open "
                "reservation; settle or release them before reserving again"
            )
        decision = self.gate(body.experiment, body.amount)
        if not decision.allowed:
            raise SpendNotAuthorized(body.experiment, decision.requested, decision.reasons)
        experiment = self._experiment(body.experiment)
        for unit, amount in body.units.items():
            state = self._unit(body.experiment, unit)
            state.reserved_total = exact_add(state.reserved_total, amount)
            state.outstanding = exact_add(state.outstanding, amount)
        experiment.reserved = exact_add(experiment.reserved, body.amount)
        self._reserved = exact_add(self._reserved, body.amount)

    def _apply_spend(self, body: Spend) -> None:
        key = (body.experiment, body.unit, body.model, body.source_ref)
        if key in self._spend_keys:
            raise LedgerInvariantError(
                f"a spend for unit {body.unit!r} of experiment {body.experiment!r}, model "
                f"{body.model!r} and source_ref {body.source_ref!r} is already recorded"
            )
        self._spend_keys.add(key)
        experiment = self._experiment(body.experiment)
        state = self._unit(body.experiment, body.unit)
        covered = min(state.outstanding, body.amount)
        uncovered = exact_sub(body.amount, covered)
        state.outstanding = exact_sub(state.outstanding, covered)
        state.spent = exact_add(state.spent, body.amount)
        state.overrun = exact_add(state.overrun, uncovered)
        experiment.spent = exact_add(experiment.spent, body.amount)
        experiment.reserved = exact_sub(experiment.reserved, covered)
        experiment.overrun = exact_add(experiment.overrun, uncovered)
        self._spent = exact_add(self._spent, body.amount)
        self._reserved = exact_sub(self._reserved, covered)

    def _apply_release(self, body: Release) -> None:
        for unit, amount in body.units.items():
            open_amount = self.outstanding(body.experiment, unit)
            if amount > open_amount:
                raise LedgerInvariantError(
                    f"cannot release {amount} USD for unit {unit!r} of experiment "
                    f"{body.experiment!r}: only {open_amount} USD is reserved"
                )
        experiment = self._experiment(body.experiment)
        for unit, amount in body.units.items():
            state = self._unit(body.experiment, unit)
            state.outstanding = exact_sub(state.outstanding, amount)
            state.released_total = exact_add(state.released_total, amount)
        experiment.reserved = exact_sub(experiment.reserved, body.amount)
        self._reserved = exact_sub(self._reserved, body.amount)

    def _apply_adjustment(self, body: Adjustment) -> None:
        if exact_add(self._spent, body.amount) < 0:
            raise LedgerInvariantError(
                f"adjustment of {body.amount} USD would make total recorded spend negative"
            )
        if body.experiment is None:
            self._unattributed = exact_add(self._unattributed, body.amount)
        else:
            found = self._experiments.get(body.experiment)
            current = ZERO if found is None else found.spent
            if exact_add(current, body.amount) < 0:
                raise LedgerInvariantError(
                    f"adjustment of {body.amount} USD would make the recorded spend of "
                    f"experiment {body.experiment!r} negative"
                )
            experiment = self._experiment(body.experiment)
            experiment.spent = exact_add(experiment.spent, body.amount)
        self._spent = exact_add(self._spent, body.amount)

    # ----------------------------------------------------------------- snapshot

    def snapshot(self, head: Head = EMPTY_HEAD) -> LedgerState:
        """Return an immutable copy of the current balances."""
        total = self._total()
        experiments: dict[str, ExperimentBalance] = {}
        for name in sorted(self._experiments):
            found = self._experiments[name]
            headroom = self._headroom(found)
            gate_room = ZERO if headroom is None else headroom
            experiments[name] = ExperimentBalance(
                experiment=name,
                authorized_limit=found.limit,
                spent=canonical(found.spent),
                reserved=canonical(found.reserved),
                headroom=None if headroom is None else canonical(headroom),
                available=canonical(min(gate_room, total.available)),
                overrun=canonical(found.overrun),
            )
        units = {
            key: UnitBalance(
                experiment=key[0],
                unit=key[1],
                reserved_total=canonical(state.reserved_total),
                released_total=canonical(state.released_total),
                spent=canonical(state.spent),
                outstanding=canonical(state.outstanding),
                overrun=canonical(state.overrun),
            )
            for key, state in sorted(self._units.items())
        }
        return LedgerState(
            head=head,
            total=total,
            experiments=MappingProxyType(experiments),
            units=MappingProxyType(units),
            unattributed_adjustments=canonical(self._unattributed),
        )


def replay(entries: Iterable[Entry]) -> Book:
    """Apply ``entries`` in order to a fresh :class:`Book`.

    Raises :class:`~cascadebench.budget.errors.LedgerInvariantError`, naming the
    entry, if the history breaks a rule.  That includes a reservation that was
    not covered by an authorization and by the balance when it was made.
    """
    book = Book()
    for entry in entries:
        try:
            book.apply(entry.body)
        except SpendNotAuthorized as exc:
            raise LedgerInvariantError(
                f"entry {entry.seq} ({entry.kind.value}) was not authorized when it was "
                f"recorded: {'; '.join(exc.reasons)}"
            ) from exc
        except LedgerInvariantError as exc:
            raise LedgerInvariantError(f"entry {entry.seq} ({entry.kind.value}): {exc}") from exc
    return book


@dataclass(frozen=True, slots=True)
class VerificationReport:
    """Result of verifying a ledger.

    ``ok`` is true only when the chain is intact, every anchor that was supplied
    matches, and the entries obey the accounting rules.  ``anchored`` says
    whether a head anchor was available and matched; without one, removal of
    entries from the end cannot be detected.  ``torn_tail_bytes`` counts bytes
    of an unfinished final line, which are ignored.
    """

    ok: bool
    entries: int
    head: Head
    anchored: bool
    torn_tail_bytes: int
    problems: tuple[str, ...]


def verify_ledger(
    data: bytes, *, anchor: Head | None = None, expected_head: Head | None = None
) -> VerificationReport:
    """Check the hash chain and the accounting rules of ledger ``data``.  Never raises for bad content."""
    result = scan(data, anchor=anchor, expected_head=expected_head)
    problems = list(result.problems)
    if not problems:
        try:
            replay(result.entries)
        except LedgerInvariantError as exc:
            problems.append(str(exc))
    return VerificationReport(
        ok=not problems,
        entries=len(result.entries),
        head=result.head,
        anchored=result.anchored and not problems,
        torn_tail_bytes=len(result.torn_tail),
        problems=tuple(problems),
    )
