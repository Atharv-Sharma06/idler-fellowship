"""Reservations that also respect absolute limits, decided in the ledger's critical section.

:meth:`~cascadebench.budget.ledger.Ledger.reserve` checks two things atomically: the experiment's
authorization headroom and the ledger's available balance.  A spend-bounding component such as
the model gateway wants more, in the *same* locked step:

* an **absolute ceiling** over the whole ledger: recorded spend plus open reservations plus the
  new reservation must not exceed a number that does not come from the ledger at all (the
  research budget is an aggregate, not a per-experiment, limit); and
* **group limits**: the same bound for a *group of units* of the experiment (for example every
  request of one trial), where the group is named by a predicate over unit ids.

If these checks were made before the reservation, outside the ledger's lock, two processes could
both pass them and together overshoot.  :meth:`Ledger.reserve_under_ceiling
<cascadebench.budget.ledger.Ledger.reserve_under_ceiling>` runs :func:`check_reservation` inside
the ledger's own transaction: the exclusive file lock is held while the whole ledger is re-read
and verified, the rules below are evaluated on that verified state, and the entry is appended and
fsynced.  A refusal writes nothing.

The rules, all evaluated on one verified snapshot:

1. the experiment has an authorization with a positive limit and enough headroom
   (``no_authorization``, ``authorization_revoked``, ``authorization_exhausted``);
2. the ledger's available balance (grants minus spend minus reservations) covers the total
   (``grant_exhausted``);
3. ``recorded spend + open reservations + this total <= ceiling`` for the whole ledger
   (``ceiling_exhausted``);
4. for every :class:`GroupLimit` whose units this reservation touches, ``spent + reserved`` of
   the group's units of this experiment plus the part of this reservation that falls in the group
   is at most the group's limit (``group_exhausted``).  Spend is read from the unit's own
   recorded spend, so a unit settled above its reservation (an overrun) counts in full.

Why the ceiling holds.  A spend only converts reserved money into spent money (or records an
overrun, which is an anomaly the caller must treat as one); a release only lowers ``reserved``.
``spent + reserved`` therefore rises only through a reservation, and every reservation made
through this module was checked against the ceiling in the same critical section that recorded
it.  Reservations made by other code paths (``Ledger.reserve``) are not checked against the
ceiling here, but they are counted by it.

A refusal says whether it is *transient* (every failed rule would pass if the other open
reservations were released: the request is merely competing with requests in flight) or *final*
(the money is spent, or no authorization exists).  The classification is computed from the same
snapshot that made the decision.  This module is pure: it reads no file and no credential.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal

from cascadebench.budget.accounting import Book, LedgerState
from cascadebench.budget.entries import Reservation
from cascadebench.budget.errors import MoneyError, SpendNotAuthorized
from cascadebench.budget.money import ZERO, canonical, exact_add, to_money

__all__ = [
    "DenialKind",
    "GroupDenial",
    "GroupLimit",
    "GroupTotals",
    "ReservationDenied",
    "check_reservation",
    "group_totals",
    "validate_ceiling",
]

DenialKind = Literal[
    "no_authorization",
    "authorization_revoked",
    "authorization_exhausted",
    "grant_exhausted",
    "ceiling_exhausted",
    "group_exhausted",
]

#: Kinds that can never clear by themselves: a human has to act.
_FINAL_KINDS: Final = frozenset({"no_authorization", "authorization_revoked"})


@dataclass(frozen=True, slots=True)
class GroupLimit:
    """A limit on the committed money of a group of units of one experiment.

    ``name`` is a stable machine-readable label (it comes back in :class:`GroupDenial`).
    ``limit`` is in USD and must be positive.  ``includes`` decides, from a unit id alone,
    whether a unit belongs to the group; it must be a pure function of the id.
    """

    name: str
    limit: Decimal
    includes: Callable[[str], bool]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("a group limit needs a name")
        try:
            value = to_money(self.limit, what=f"limit of group {self.name!r}")
        except MoneyError as exc:
            raise ValueError(str(exc)) from exc
        if value <= 0:
            raise ValueError(f"the limit of group {self.name!r} must be positive, got {value}")
        if not callable(self.includes):
            raise TypeError("includes must be a function of a unit id")
        object.__setattr__(self, "limit", canonical(value))


@dataclass(frozen=True, slots=True)
class GroupTotals:
    """What a group of units holds right now, in USD."""

    spent: Decimal
    reserved: Decimal
    units: int

    @property
    def committed(self) -> Decimal:
        """``spent + reserved``: what the group has used up of its limit."""
        return exact_add(self.spent, self.reserved)


@dataclass(frozen=True, slots=True)
class GroupDenial:
    """One group limit that a refused reservation would have passed."""

    name: str
    limit: Decimal
    spent: Decimal
    reserved: Decimal
    requested: Decimal


def group_totals(
    state: LedgerState, experiment: str, includes: Callable[[str], bool]
) -> GroupTotals:
    """Return what the units of ``experiment`` selected by ``includes`` have spent and reserved.

    ``spent`` is the unit's recorded spend (an overrun included); ``reserved`` is its open
    reservation.  Reading it from the same :class:`LedgerState` that the decision used keeps the
    numbers of a status display and of a refusal identical.
    """
    spent = ZERO
    reserved = ZERO
    count = 0
    for (name, unit), balance in state.units.items():
        if name != experiment or not includes(unit):
            continue
        count += 1
        spent = exact_add(spent, balance.spent)
        reserved = exact_add(reserved, balance.outstanding)
    return GroupTotals(spent=canonical(spent), reserved=canonical(reserved), units=count)


class ReservationDenied(SpendNotAuthorized):
    """A reservation was refused; says why and whether waiting could help.

    ``transient`` is true when every failed rule would pass if all *other* open reservations
    were released (the refusal is contention with requests in flight).  It is false when at
    least one rule fails even then (the money is spent, or no authorization exists).  ``kinds``
    lists every failed rule; ``groups`` describes each failed group limit.
    """

    def __init__(
        self,
        experiment: str,
        requested: Decimal,
        reasons: Sequence[str],
        *,
        kinds: Sequence[DenialKind],
        transient: bool,
        ceiling: Decimal,
        spent: Decimal,
        reserved: Decimal,
        groups: Sequence[GroupDenial] = (),
    ) -> None:
        super().__init__(experiment, requested, reasons)
        self.kinds: tuple[DenialKind, ...] = tuple(kinds)
        self.transient = transient
        self.ceiling = ceiling
        self.spent = spent
        self.reserved = reserved
        self.groups: tuple[GroupDenial, ...] = tuple(groups)


def validate_ceiling(ceiling: object) -> Decimal:
    """Return ``ceiling`` as a positive exact amount, or raise :class:`ValueError`.

    A float, a bool, a non-finite number and anything not positive are refused: a ceiling that
    silently rounds or that is zero would make the check meaningless.
    """
    try:
        limit = to_money(ceiling, what="ceiling")
    except MoneyError as exc:
        raise ValueError(str(exc)) from exc
    if limit <= 0:
        raise ValueError(f"ceiling must be positive, got {limit}")
    return limit


def check_reservation(
    book: Book,
    reservation: Reservation,
    *,
    ceiling: Decimal,
    group_limits: Sequence[GroupLimit] = (),
) -> None:
    """Raise :class:`ReservationDenied` unless ``reservation`` passes every rule on ``book``.

    ``book`` must be the book of a verified ledger read inside the ledger's critical section
    (that is what :meth:`Ledger.reserve_under_ceiling` provides).  Nothing is changed here.
    """
    limit = validate_ceiling(ceiling)
    experiment = reservation.experiment
    amount = reservation.amount
    state = book.snapshot()
    total = state.total
    mine = state.experiment(experiment)
    kinds: list[DenialKind] = []
    reasons: list[str] = []
    transient = True

    if mine.authorized_limit is None or mine.headroom is None:
        kinds.append("no_authorization")
        reasons.append(f"no authorization is on record for experiment {experiment!r}")
        transient = False
    elif mine.authorized_limit == 0:
        kinds.append("authorization_revoked")
        reasons.append(
            f"the authorization for experiment {experiment!r} has a limit of 0 USD (revoked)"
        )
        transient = False
    elif amount > mine.headroom:
        kinds.append("authorization_exhausted")
        reasons.append(
            f"authorization headroom is {mine.headroom} USD (limit {mine.authorized_limit} "
            f"minus {mine.spent} spent and {mine.reserved} reserved), less than the "
            f"{amount} USD requested"
        )
        transient = transient and exact_add(mine.spent, amount) <= mine.authorized_limit

    if amount > total.available:
        kinds.append("grant_exhausted")
        reasons.append(
            f"available balance is {total.available} USD (granted {total.granted}, spent "
            f"{total.spent}, reserved {total.reserved}), less than the {amount} USD requested"
        )
        transient = transient and exact_add(total.spent, amount) <= total.granted

    committed = exact_add(total.spent, total.reserved)
    if exact_add(committed, amount) > limit:
        kinds.append("ceiling_exhausted")
        reasons.append(
            f"the ceiling is {limit} USD; {total.spent} USD is spent and {total.reserved} USD "
            f"is reserved, so {amount} USD more would pass it"
        )
        transient = transient and exact_add(total.spent, amount) <= limit

    denied_groups: list[GroupDenial] = []
    for group in group_limits:
        new = ZERO
        for unit, unit_amount in reservation.units.items():
            if group.includes(unit):
                new = exact_add(new, unit_amount)
        if new <= 0:
            continue
        held = group_totals(state, experiment, group.includes)
        if exact_add(held.committed, new) > group.limit:
            kinds.append("group_exhausted")
            reasons.append(
                f"group {group.name!r} has a limit of {group.limit} USD; {held.spent} USD is "
                f"spent and {held.reserved} USD is reserved, so {new} USD more would pass it"
            )
            denied_groups.append(
                GroupDenial(
                    name=group.name,
                    limit=group.limit,
                    spent=held.spent,
                    reserved=held.reserved,
                    requested=canonical(new),
                )
            )
            transient = transient and exact_add(held.spent, new) <= group.limit

    if kinds:
        raise ReservationDenied(
            experiment,
            amount,
            reasons,
            kinds=kinds,
            transient=transient and not _FINAL_KINDS.intersection(kinds),
            ceiling=canonical(limit),
            spent=total.spent,
            reserved=total.reserved,
            groups=denied_groups,
        )
