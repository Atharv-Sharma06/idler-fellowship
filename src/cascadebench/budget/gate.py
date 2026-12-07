"""The spend gate.

Every code path that can cost money must call :func:`require_authorization`
first and may proceed only with the :class:`SpendPermit` it returns::

    permit = require_authorization(
        ledger,
        experiment="pilot-1",
        estimates={"task-3/a0/opus": Decimal("4.20")},  # worst case per unit
        basis="pilot p90, 2026-12-06",
        dry_run=config.dry_run,
    )
    if permit.dry_run:
        ...  # simulate; nothing may be spent
    else:
        cap = permit.cap_for("task-3/a0/opus")  # also a sensible per-trial budget cap
        ...  # run the unit, then ledger.settle(...)

The default answer is no.  A real (non dry-run) call succeeds only when the
ledger holds an authorization for the experiment with enough headroom *and* the
available balance covers the estimates.  On success the estimates are reserved
in the same locked step that checked them, so two processes can never both pass
the gate on the same money.  On failure :class:`SpendNotAuthorized` is raised
and nothing is written.

Dry runs never need authorization: with ``dry_run=True`` the gate does not read
or write the ledger and returns a permit that cannot be used to spend.

Right before money is spent, :func:`require_reservation` (one unit) or
:func:`require_job_reservation` (a whole job: the permit must reserve exactly
the job's units, all still open) checks the permit against the ledger again.

Authorizations enter the ledger through :func:`record_authorization` and
nowhere else.  This module never reads credentials and has no network code.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from decimal import Decimal

from cascadebench.budget.accounting import GateDecision
from cascadebench.budget.entries import Authorization, Entry, Reservation
from cascadebench.budget.errors import LedgerEntryError, SpendNotAuthorized
from cascadebench.budget.ledger import Ledger
from cascadebench.budget.money import ZERO, canonical, exact_sum

__all__ = [
    "SpendPermit",
    "check_spend",
    "record_authorization",
    "require_authorization",
    "require_job_reservation",
    "require_reservation",
    "revoke_authorization",
]


@dataclass(frozen=True, slots=True)
class SpendPermit:
    """Proof that the gate was passed, or a marker that this is a dry run.

    For a real permit, ``estimates`` are the amounts reserved per unit and
    ``reservation_seq`` / ``reservation_hash`` identify the ledger entry that
    holds the reservation.  A dry-run permit names no reservation and
    authorizes nothing.

    A permit is only as good as the ledger entry it names.  Code that is about
    to spend should pass it to :func:`require_reservation`, which checks it
    against the ledger, instead of trusting the object alone.
    """

    experiment: str
    estimates: Mapping[str, Decimal]
    dry_run: bool
    reservation_seq: int | None
    reservation_hash: str | None

    @property
    def total(self) -> Decimal:
        """Sum of the estimates."""
        return canonical(exact_sum(self.estimates.values()))

    def covers(self, unit: str) -> bool:
        """Whether real money may be spent on ``unit`` under this permit."""
        return not self.dry_run and unit in self.estimates

    def cap_for(self, unit: str) -> Decimal:
        """Return the amount reserved for ``unit``.

        Raises :class:`SpendNotAuthorized` for a dry-run permit and for a unit
        this permit does not cover.  The returned amount is the natural value
        for a per-trial hard cost cap.
        """
        if self.dry_run:
            raise SpendNotAuthorized(
                self.experiment,
                self.estimates.get(unit, ZERO),
                ("this is a dry-run permit; a dry run must not spend",),
            )
        if unit not in self.estimates:
            raise SpendNotAuthorized(
                self.experiment, ZERO, (f"unit {unit!r} is not covered by this permit",)
            )
        return self.estimates[unit]


def require_authorization(
    ledger: Ledger,
    *,
    experiment: str,
    estimates: Mapping[str, Decimal],
    basis: str,
    dry_run: bool = False,
    note: str = "",
) -> SpendPermit:
    """Pass the spend gate or raise :class:`SpendNotAuthorized`.

    ``estimates`` maps each work unit about to run to its worst-case cost in
    USD (a positive ``Decimal``).  ``basis`` says how the estimates were made
    (for example ``"pilot p90"`` or ``"ASSUMPTION: 50 requests ..."``) and is
    stored with the reservation.

    Real run (``dry_run=False``): in one locked step the ledger is verified,
    the authorization headroom and the available balance are checked against
    the sum of the estimates, and the estimates are reserved.  The returned
    permit names the reservation entry.

    Dry run (``dry_run=True``): the inputs are validated, the ledger is neither
    read nor written, and the returned permit refuses :meth:`SpendPermit.cap_for`.
    Use :func:`check_spend` to learn whether a real run would be allowed.
    """
    if type(dry_run) is not bool:
        raise TypeError("dry_run must be a bool")
    reservation = Reservation(experiment=experiment, units=estimates, basis=basis, note=note)
    if dry_run:
        return SpendPermit(
            experiment=experiment,
            estimates=reservation.units,
            dry_run=True,
            reservation_seq=None,
            reservation_hash=None,
        )
    entry = ledger.append(reservation)
    return SpendPermit(
        experiment=experiment,
        estimates=reservation.units,
        dry_run=False,
        reservation_seq=entry.seq,
        reservation_hash=entry.hash,
    )


def check_spend(ledger: Ledger, *, experiment: str, amount: Decimal) -> GateDecision:
    """Say whether :func:`require_authorization` would accept ``amount`` USD right now.

    Read-only and never raises :class:`SpendNotAuthorized`; the decision lists
    the reasons for a refusal.  The answer can be out of date as soon as it is
    returned, so it is for planning and reporting, not a substitute for the gate.
    """
    return ledger.state().evaluate_spend(experiment, amount)


def require_reservation(ledger: Ledger, permit: SpendPermit, unit: str) -> Decimal:
    """Re-check, just before a unit starts, that its permit is still good.

    Returns the unit's open reservation.  Raises :class:`SpendNotAuthorized` if
    the permit is a dry-run permit, does not cover the unit, does not belong to
    this ledger, if the unit's reservation was already settled or released, or
    if the experiment's authorization was lowered or revoked below what is
    already spent and reserved.  Long-running schedulers should call this
    before each launch so that a revocation takes effect at the next unit.
    """
    cap = permit.cap_for(unit)
    view = ledger.read()
    reasons: list[str] = []
    seq = permit.reservation_seq
    if (
        seq is None
        or seq > len(view.entries)
        or view.entries[seq - 1].hash != permit.reservation_hash
    ):
        reasons.append("the permit's reservation entry is not in this ledger")
    else:
        if view.state.outstanding(permit.experiment, unit) <= 0:
            reasons.append(
                f"unit {unit!r} no longer holds an open reservation (it was settled or released)"
            )
        headroom = view.state.experiment(permit.experiment).headroom
        if headroom is None or headroom < 0:
            reasons.append(
                "the authorization no longer covers what is already spent and reserved "
                "(it was lowered or revoked)"
            )
    if reasons:
        raise SpendNotAuthorized(permit.experiment, cap, reasons)
    return view.state.outstanding(permit.experiment, unit)


def require_job_reservation(
    ledger: Ledger, permit: SpendPermit, units: Collection[str], *, job: str | None = None
) -> Decimal:
    """Check, right before a paid job starts, that ``permit`` reserves exactly ``units``.

    This is the check a launcher makes for a whole job (``cascadebench.harbor.run_job`` makes
    it for every paid Harbor job).  It passes only if all of the following hold, and raises
    :class:`SpendNotAuthorized` listing every failed condition otherwise:

    * ``permit`` is a real (not dry-run) :class:`SpendPermit`;
    * ``units`` is not empty, names no unit twice and is *exactly* the set of units the
      permit covers (no unit more, no unit less);
    * the permit's reservation entry is in this ledger (same sequence number and hash), is a
      reservation of ``permit.experiment``, and reserves exactly the permit's amounts;
    * when ``job`` is given, that reservation's note names the job (one of its
      whitespace-separated words is ``job``), so a permit serves the one job it was made for;
    * every unit still holds an open reservation (none settled or released);
    * the experiment's authorization still covers what is spent and reserved (not lowered
      or revoked).

    Returns the total amount still reserved for ``units``.
    """
    if not isinstance(permit, SpendPermit):
        raise SpendNotAuthorized("?", ZERO, (f"not a SpendPermit: {type(permit).__name__}",))
    wanted = list(units)
    reasons: list[str] = []
    if permit.dry_run:
        reasons.append("this is a dry-run permit; a dry run must not spend")
    if not wanted:
        reasons.append("the job names no unit")
    if len(set(wanted)) != len(wanted):
        reasons.append("the job names a unit twice")
    covered = set(permit.estimates)
    if set(wanted) != covered:
        missing = sorted(set(wanted) - covered)
        extra = sorted(covered - set(wanted))
        if missing:
            reasons.append(f"unit(s) {missing} are not covered by this permit")
        if extra:
            reasons.append(f"the permit also covers unit(s) {extra} that this job does not run")
    if reasons:
        raise SpendNotAuthorized(permit.experiment, permit.total, reasons)
    view = ledger.read()
    seq = permit.reservation_seq
    entry = None
    if seq is not None and 0 < seq <= len(view.entries):
        entry = view.entries[seq - 1]
    if entry is None or entry.hash != permit.reservation_hash:
        reasons.append("the permit's reservation entry is not in this ledger")
    else:
        body = entry.body
        if not isinstance(body, Reservation) or body.experiment != permit.experiment:
            reasons.append("the permit's entry is not a reservation of its experiment")
        elif dict(body.units) != dict(permit.estimates):
            reasons.append("the permit's amounts differ from its reservation entry")
        elif job is not None and job not in body.note.split():
            reasons.append(f"the reservation's note does not name the job {job!r}")
        else:
            closed = sorted(u for u in wanted if view.state.outstanding(permit.experiment, u) <= 0)
            if closed:
                reasons.append(
                    f"unit(s) {closed} no longer hold an open reservation (settled or released)"
                )
            headroom = view.state.experiment(permit.experiment).headroom
            if headroom is None or headroom < 0:
                reasons.append(
                    "the authorization no longer covers what is already spent and reserved "
                    "(it was lowered or revoked)"
                )
    if reasons:
        raise SpendNotAuthorized(permit.experiment, permit.total, reasons)
    return canonical(exact_sum(view.state.outstanding(permit.experiment, u) for u in wanted))


def record_authorization(
    ledger: Ledger,
    *,
    experiment: str,
    limit: Decimal,
    approved_by: str,
    instruction: str,
    note: str = "",
) -> Entry:
    """Record that the user approved spending up to ``limit`` USD on ``experiment``.

    THIS FUNCTION MAY ONLY BE CALLED ON THE USER'S EXPLICIT INSTRUCTION.

    It is the only way an authorization enters the ledger, and an authorization
    is what lets the gate release real money.  Never call it from a test
    against the project's real ledger, from a default code path, as a
    convenience, or because an agent, a script or a configuration file asked
    for it.  The person who owns the budget must have stated, in their own
    message, the experiment and the amount.

    ``limit`` is the total the user approved for this experiment, in USD,
    counting everything already spent or reserved under it.  It replaces any
    earlier limit for the same experiment; it is not added to it.  Recording
    the same approval twice therefore changes nothing.

    ``approved_by`` names the person who gave the approval and ``instruction``
    quotes their words or says exactly where they can be found (both are
    required and stored in the ledger).
    """
    return ledger.append(
        Authorization(
            experiment=experiment,
            limit=limit,
            approved_by=approved_by,
            instruction=instruction,
            note=note,
        )
    )


def revoke_authorization(ledger: Ledger, *, experiment: str, revoked_by: str, reason: str) -> Entry:
    """Withdraw the authorization of ``experiment`` by setting its limit to zero.

    Always safe to call: it can only stop spending.  Open reservations stay on
    the books until they are settled or released, and :func:`require_reservation`
    refuses to start further units of the experiment.
    """
    if not isinstance(reason, str) or not reason.strip():
        raise LedgerEntryError("a revocation needs a reason")
    return ledger.append(
        Authorization(
            experiment=experiment,
            limit=ZERO,
            approved_by=revoked_by,
            instruction=f"REVOKED: {reason}",
        )
    )
