"""The gateway's only contact with the ledger: reserve, settle, release, recover.

Everything here is synchronous and blocking (file locks, fsync).  The HTTP layer calls it from
one dedicated thread, so ledger operations of one gateway never contend with each other; the
ledger's own file lock still arbitrates with other processes (the experiment runner, a second
tool).

Admission rule (``reserve``)
----------------------------
One request becomes one *unit* ``gw/<gateway session>/<n>/<model>/<trial>`` of the configured
experiment (``<trial>`` is the client's session key, see ``request.session_key``).  Its
worst-case cost is reserved in a single locked ledger step by
:meth:`cascadebench.budget.Ledger.reserve_under_ceiling`, which refuses unless all of these
hold at that instant:

1. the experiment has an authorization with enough headroom;
2. the ledger's available balance covers it;
3. ``spent + reserved + this reservation <= ceiling`` for the whole ledger;
4. with a per-session cap: ``spent + reserved`` of the trial's units plus this reservation is
   at most ``per_session_cap_usd`` (refusal code ``session_cap_exceeded``).

Anything else that goes wrong (corrupt, truncated or tampered ledger; a missing head anchor;
an I/O error) refuses the request too, and nothing is forwarded.

The head anchor (``<ledger>.head``) is what reveals a ledger that was cut back to an earlier
state, which would make the gateway forget what it had spent.  An append commits its entries
first and writes the anchor last; when that last step fails the entries are safe but the anchor
lags, and the newest entries are unprotected.  So a request is not admitted while the anchor cannot
be written: before reserving, a known lag is repaired or the request is refused
(``ledger_anchor_unwritable``, transient); after reserving, a reservation whose own anchor write
failed is released unspent and the request is refused the same way.  Settlements are never refused
for this: what was spent is always booked.  The gateway admits again as soon as an anchor write
succeeds, with no restart.

Settlement (``settle_*``)
-------------------------
* ``settle_exact``: the cost computed from the reported usage is booked as spent, the unused
  part of the reservation is released.  If the cost exceeds the reservation (an anomaly) it is
  booked in full and the overrun is reported.
* ``settle_assumed``: billing is uncertain; the full reservation is booked as spent
  (source ``assumed_worst_case``).
* ``release_unbilled``: the provider rejected the request before generating anything; the
  reservation is released without a spend.

Recovery (``recover_dead_sessions``)
------------------------------------
A gateway that dies leaves its open reservations in the ledger.  The next gateway, holding the
single-instance lock, books each of them as spent at its full reserved amount, never releases
it: the dead gateway may have sent the request, and the provider may have billed it.
"""

from __future__ import annotations

import itertools
import secrets as _secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Final, Literal

from cascadebench.budget import (
    AnchorFault,
    CostSource,
    GroupLimit,
    Ledger,
    LedgerAnchorError,
    LedgerCorruptError,
    LedgerEntryError,
    LedgerError,
    LedgerInvariantError,
    LedgerLockTimeout,
    PriceTable,
    ReservationDenied,
    Spend,
    StalePriceTableError,
    Usage,
)
from cascadebench.budget.money import ZERO, exact_sub
from cascadebench.gateway.config import GatewayConfig
from cascadebench.gateway.errors import Refusal, StartupError
from cascadebench.gateway.request import DEFAULT_SESSION_KEY, session_unit_part

__all__ = [
    "ANCHOR_REFUSAL_CODE",
    "UNIT_PREFIX",
    "BudgetController",
    "BudgetSnapshot",
    "InspectReport",
    "RecoveredUnit",
    "Settlement",
    "SettlementFailed",
    "Ticket",
    "unit_model",
    "unit_session_key",
]

UNIT_PREFIX: Final = "gw/"
#: Refusal code of a request that arrives while the ledger's head anchor cannot be written.
ANCHOR_REFUSAL_CODE: Final = "ledger_anchor_unwritable"
_ANCHOR_RETRY_S: Final = 10
_SETTLE_ATTEMPTS: Final = 4
_SETTLE_PAUSE_S: Final = 0.25


class SettlementFailed(RuntimeError):
    """The ledger could not record a settlement.  The reservation stays open (conservative)."""


@dataclass(frozen=True, slots=True)
class Ticket:
    """Proof that a request's worst case is reserved on the ledger."""

    request_id: str
    unit: str
    model: str
    reserved: Decimal
    reservation_seq: int
    input_bound: int
    max_tokens: int


@dataclass(frozen=True, slots=True)
class Settlement:
    """What a settlement recorded."""

    kind: Literal["exact", "assumed", "unbilled"]
    booked: Decimal
    released: Decimal
    overrun: Decimal


@dataclass(frozen=True, slots=True)
class RecoveredUnit:
    """A reservation of a dead gateway session that was booked as spent."""

    unit: str
    amount: Decimal
    model: str


@dataclass(frozen=True, slots=True)
class BudgetSnapshot:
    """The numbers a status display needs, read from one verified ledger state."""

    ceiling: Decimal
    spent: Decimal
    reserved: Decimal
    experiment_limit: Decimal | None
    experiment_spent: Decimal
    experiment_reserved: Decimal
    ledger_head_seq: int

    @property
    def under_ceiling(self) -> Decimal:
        """What may still be reserved before the gateway's own ceiling is reached."""
        return exact_sub(exact_sub(self.ceiling, self.spent), self.reserved)


@dataclass(frozen=True, slots=True)
class InspectReport:
    """Result of the read-only startup inspection."""

    entries: int
    snapshot: BudgetSnapshot
    dead_units: dict[str, Decimal] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def unit_model(unit: str) -> str:
    """The model named in a gateway unit id (``unknown-model`` for any other unit)."""
    parts = unit.split("/", 4)
    return parts[3] if len(parts) >= 4 and parts[3] else "unknown-model"


def unit_session_key(unit: str) -> str | None:
    """The client session key of a gateway unit id, or ``None`` for a unit without one."""
    parts = unit.split("/", 4)
    if len(parts) == 5 and parts[0] == "gw" and parts[4]:
        return parts[4].replace("~", "/")
    return None


def _unit_of_session(unit: str, part: str) -> bool:
    return unit.startswith(UNIT_PREFIX) and unit.rsplit("/", 1)[-1] == part


_model_of = unit_model


def _utc_today() -> date:
    return datetime.now(tz=UTC).date()


class BudgetController:
    """Reserves and settles gateway requests on the ledger.  Blocking; one thread at a time."""

    def __init__(
        self,
        *,
        config: GatewayConfig,
        ledger: Ledger,
        prices: PriceTable,
        today: Callable[[], date] = _utc_today,
        sleep: Callable[[float], None] = time.sleep,
        session: str | None = None,
    ) -> None:
        self._cfg = config
        self._ledger = ledger
        self._prices = prices
        self._today = today
        self._sleep = sleep
        self.session = session or _secrets.token_hex(4)
        self._numbers = itertools.count(1)

    # --------------------------------------------------------------------------- startup

    def check_prices_fresh(self) -> None:
        """Raise a final :class:`Refusal` if the price table is stale (unless configured not to)."""
        if self._cfg.allow_stale_prices:
            return
        try:
            self._prices.ensure_fresh(
                today=self._today(), max_age_days=self._cfg.max_price_age_days
            )
        except StalePriceTableError as exc:
            raise Refusal(
                "stale_prices",
                f"{exc} Re-verify configs/pricing.toml, or set allow_stale_prices after "
                "reading docs/GATEWAY.md.",
            ) from None

    def snapshot(self) -> BudgetSnapshot:
        """Read the ledger (verified) and return the budget numbers."""
        view = self._ledger.read()
        mine = view.state.experiment(self._cfg.experiment)
        return BudgetSnapshot(
            ceiling=self._cfg.ceiling_usd,
            spent=view.state.total.spent,
            reserved=view.state.total.reserved,
            experiment_limit=mine.authorized_limit,
            experiment_spent=mine.spent,
            experiment_reserved=mine.reserved,
            ledger_head_seq=view.state.head.seq,
        )

    def inspect(self) -> InspectReport:
        """Check, without writing anything, that serving is possible; raise StartupError if not."""
        cfg = self._cfg
        try:
            report = self._ledger.verify()
        except LedgerError as exc:
            raise StartupError(f"the ledger cannot be verified: {exc}") from None
        except OSError as exc:
            raise StartupError(f"the ledger cannot be read: {type(exc).__name__}") from None
        if not report.ok:
            shown = "; ".join(report.problems[:3])
            raise StartupError(f"the ledger failed verification: {shown}")
        if report.entries == 0:
            raise StartupError(
                f"the ledger {cfg.ledger} is empty or missing: record the credit grant and "
                "the experiment's authorization first (budget.record_authorization)"
            )
        for model in cfg.models:
            if not self._prices.has_model(model):
                raise StartupError(f"allow-listed model {model!r} has no price in the price table")
        try:
            self.check_prices_fresh()
        except Refusal as refusal:
            raise StartupError(refusal.message) from None
        snap = self.snapshot()
        warnings: list[str] = []
        if snap.experiment_limit is None:
            raise StartupError(
                f"no authorization is recorded for experiment {cfg.experiment!r}; only the "
                "budget owner may record one (budget.record_authorization)"
            )
        if snap.experiment_limit == 0:
            raise StartupError(f"the authorization of experiment {cfg.experiment!r} is revoked")
        if snap.under_ceiling <= 0:
            raise StartupError(
                f"the ceiling of {cfg.ceiling_usd} USD is already reached "
                f"({snap.spent} spent, {snap.reserved} reserved)"
            )
        if snap.experiment_limit > cfg.ceiling_usd:
            warnings.append(
                f"the authorization ({snap.experiment_limit} USD) is above the gateway ceiling "
                f"({cfg.ceiling_usd} USD); the ceiling decides"
            )
        if cfg.per_session_cap_usd is None:
            warnings.append(
                "no per_session_cap_usd is configured: one trial can use the whole ceiling"
            )
        if report.torn_tail_bytes:
            warnings.append(f"the ledger ends with {report.torn_tail_bytes} unfinished bytes")
        open_units = self._ledger.state().outstanding_units(cfg.experiment)
        dead = {
            unit: amount
            for unit, amount in open_units.items()
            if unit.startswith(UNIT_PREFIX) and not unit.startswith(f"{UNIT_PREFIX}{self.session}/")
        }
        if dead:
            warnings.append(
                f"{len(dead)} reservation(s) of an earlier gateway session are still open "
                f"({sum(dead.values(), ZERO)} USD); starting books them as spent"
            )
        return InspectReport(
            entries=report.entries, snapshot=snap, dead_units=dead, warnings=tuple(warnings)
        )

    def recover_dead_sessions(self) -> list[RecoveredUnit]:
        """Book every open reservation of another gateway session as spent, in full.

        Call only while holding the single-instance lock: then every other session is dead.
        """
        open_units = self._ledger.state().outstanding_units(self._cfg.experiment)
        victims = {
            unit: amount
            for unit, amount in open_units.items()
            if unit.startswith(UNIT_PREFIX) and not unit.startswith(f"{UNIT_PREFIX}{self.session}/")
        }
        if not victims:
            return []
        note = (
            "a gateway session ended without settling this request; the provider may have "
            "billed it, so the whole reservation is booked as spent"
        )
        bodies = [
            Spend(
                experiment=self._cfg.experiment,
                unit=unit,
                amount=amount,
                model=_model_of(unit),
                source=CostSource.ASSUMED_WORST_CASE,
                source_ref=f"recovery-{self.session}",
                usage=None,
                note=note,
            )
            for unit, amount in sorted(victims.items())
        ]
        self._ledger.append_many(bodies)
        return [
            RecoveredUnit(unit, amount, _model_of(unit)) for unit, amount in sorted(victims.items())
        ]

    # ------------------------------------------------------------------------ per request

    def new_request_id(self) -> str:
        """Return the id of the next request: ``gw-<session>-<n>``."""
        return f"gw-{self.session}-{next(self._numbers):08d}"

    def reserve(
        self,
        *,
        request_id: str,
        model: str,
        amount: Decimal,
        input_bound: int,
        max_tokens: int,
        basis: str,
        session_key: str = DEFAULT_SESSION_KEY,
    ) -> Ticket:
        """Reserve ``amount`` for one request or raise a :class:`Refusal`; never both."""
        part = session_unit_part(session_key)
        unit = f"{UNIT_PREFIX}{self.session}/{request_id.rsplit('-', 1)[-1]}/{model}/{part}"
        cap = self._cfg.per_session_cap_usd
        limits = (
            ()
            if cap is None
            else (
                GroupLimit(
                    name=f"session:{session_key}",
                    limit=cap,
                    includes=lambda candidate, wanted=part: _unit_of_session(candidate, wanted),
                ),
            )
        )
        try:
            self._repair_anchor()  # refuses, writing nothing, while a lagging anchor cannot be fixed
            entry = self._ledger.reserve_under_ceiling(
                experiment=self._cfg.experiment,
                units={unit: amount},
                basis=basis,
                ceiling=self._cfg.ceiling_usd,
                note=request_id,
                group_limits=limits,
            )
        except ReservationDenied as denied:
            raise _refusal_for(denied, session_key) from None
        except LedgerAnchorError as exc:
            raise _anchor_refusal(exc.why) from None
        except LedgerLockTimeout:
            raise Refusal(
                "ledger_busy",
                "the ledger is locked by another process; try again shortly",
                retryable=True,
                retry_after_s=2,
            ) from None
        except (LedgerCorruptError, LedgerInvariantError, LedgerEntryError) as exc:
            raise Refusal(
                "ledger_unverifiable",
                f"the ledger failed verification ({type(exc).__name__}); the gateway stops "
                "admitting requests until a person has checked it",
                halt=True,
            ) from None
        except (LedgerError, OSError) as exc:
            raise Refusal(
                "ledger_unavailable",
                f"the ledger cannot be written ({type(exc).__name__}); the gateway stops "
                "admitting requests",
                halt=True,
            ) from None
        except Exception as exc:  # fail closed on anything unexpected
            raise Refusal(
                "internal_error",
                f"unexpected {type(exc).__name__} while reserving; the gateway stops admitting "
                "requests",
                halt=True,
            ) from None
        ticket = Ticket(
            request_id=request_id,
            unit=unit,
            model=model,
            reserved=amount,
            reservation_seq=entry.seq,
            input_bound=input_bound,
            max_tokens=max_tokens,
        )
        fault = self._ledger.anchor_fault
        if fault is not None:
            # The reservation is committed but the anchor behind it could not be written: the
            # request must not go on.  Nothing was sent, so the reservation is given back (that
            # entry may lag the anchor too, and the next request repairs both, or is refused).
            self._give_back_after_anchor_fault(ticket, fault)
        return ticket

    def _give_back_after_anchor_fault(self, ticket: Ticket, fault: AnchorFault) -> None:
        reason = "the ledger's head anchor could not be written; the request was not forwarded"
        try:
            self.release_unbilled(ticket, reason=reason)
        except SettlementFailed:
            raise Refusal(
                "ledger_unavailable",
                "the ledger cannot be written; the gateway stops admitting requests",
                halt=True,
            ) from None
        raise _anchor_refusal(fault.error)

    def _repair_anchor(self) -> None:
        """Write a head anchor that is known to lag, or raise :class:`LedgerAnchorError`.

        Free when nothing is known to be wrong (one attribute read).  After a failed anchor write
        every request calls it, so the gateway admits again by itself the moment the anchor can be
        written, and writes nothing else until then.
        """
        if self._ledger.anchor_fault is not None:
            self._ledger.sync_anchor()

    def anchor_for_start(self) -> None:
        """Make the head anchor current before serving: it may lag after a crash.

        Raises :class:`StartupError` when it cannot be written: a gateway that could not anchor
        its own reservations would have to refuse every request.
        """
        try:
            self._ledger.sync_anchor()
        except LedgerAnchorError as exc:
            raise StartupError(
                f"the ledger's head anchor cannot be written ({exc.why}): the gateway would have "
                "to refuse every request, so it does not start; free the disk space or fix the "
                "permissions, then start it again"
            ) from None
        except (LedgerError, OSError) as exc:
            raise StartupError(
                f"the ledger's head anchor cannot be checked ({type(exc).__name__}: {exc})"
            ) from None

    def anchor_status(self) -> dict[str, object]:
        """What the status document says about the head anchor (no I/O: what was last seen)."""
        fault = self._ledger.anchor_fault
        if fault is None:
            return {"ok": True}
        return {
            "ok": False,
            "error": fault.error,
            "since": fault.since,
            "head_seq": fault.head.seq,
            "refusal": ANCHOR_REFUSAL_CODE,
        }

    def _retrying(self, action: Callable[[], object]) -> None:
        last: Exception | None = None
        for attempt in range(_SETTLE_ATTEMPTS):
            try:
                action()
                return
            except LedgerInvariantError as exc:
                # A repeated settlement of the same request: the first one already recorded it.
                if "already recorded" in str(exc):
                    return
                last = exc
            except (LedgerLockTimeout, OSError) as exc:
                last = exc
            except LedgerError as exc:
                last = exc
                break
            if attempt + 1 < _SETTLE_ATTEMPTS:
                self._sleep(_SETTLE_PAUSE_S * (attempt + 1))
        raise SettlementFailed(
            f"the ledger could not record a settlement ({type(last).__name__})"
        ) from None

    def settle_exact(self, ticket: Ticket, *, amount: Decimal, usage: Usage) -> Settlement:
        """Book ``amount`` (the cost of the reported usage) and release the rest."""
        self._retrying(
            lambda: self._ledger.settle(
                experiment=self._cfg.experiment,
                unit=ticket.unit,
                amount=amount,
                model=ticket.model,
                source=CostSource.PRICE_TABLE,
                source_ref=ticket.request_id,
                usage=usage,
            )
        )
        overrun = ZERO if amount <= ticket.reserved else exact_sub(amount, ticket.reserved)
        released = exact_sub(ticket.reserved, min(amount, ticket.reserved))
        return Settlement("exact", booked=amount, released=released, overrun=overrun)

    def settle_assumed(
        self, ticket: Ticket, *, reason: str, amount: Decimal | None = None
    ) -> Settlement:
        """Billing is uncertain: book the whole reservation as spent.

        ``amount`` may name a larger sum (never a smaller one) when the response itself shows
        that the reservation was too low, for example because another, dearer model answered.
        """
        booked = ticket.reserved if amount is None else max(amount, ticket.reserved)
        self._retrying(
            lambda: self._ledger.settle(
                experiment=self._cfg.experiment,
                unit=ticket.unit,
                amount=booked,
                model=ticket.model,
                source=CostSource.ASSUMED_WORST_CASE,
                source_ref=ticket.request_id,
                usage=None,
                note=reason[:500],
            )
        )
        overrun = exact_sub(booked, ticket.reserved)
        return Settlement("assumed", booked=booked, released=ZERO, overrun=overrun)

    def release_unbilled(self, ticket: Ticket, *, reason: str) -> Settlement:
        """The provider rejected the request before generating anything: free the reservation."""
        self._retrying(
            lambda: self._ledger.release(
                experiment=self._cfg.experiment,
                units=[ticket.unit],
                reason=reason[:500],
                note=ticket.request_id,
            )
        )
        return Settlement("unbilled", booked=ZERO, released=ticket.reserved, overrun=ZERO)


def _anchor_refusal(why: str) -> Refusal:
    # The code is written out (and not named by ANCHOR_REFUSAL_CODE) so that the drift guard of
    # tests/harbor/test_harbor_outcomes.py, which reads the refusal codes from the source, sees it.
    return Refusal(
        "ledger_anchor_unwritable",
        f"the ledger's head anchor cannot be written ({why}): the gateway takes on no new "
        "spending until it can, and admits requests again by itself when it can",
        retryable=True,
        retry_after_s=_ANCHOR_RETRY_S,
    )


def _refusal_for(denied: ReservationDenied, session_key: str = DEFAULT_SESSION_KEY) -> Refusal:
    kinds = denied.kinds
    if "no_authorization" in kinds:
        return Refusal(
            "no_authorization",
            "no authorization is recorded for this experiment on the ledger; only the budget "
            "owner can record one",
        )
    if "authorization_revoked" in kinds:
        return Refusal("authorization_revoked", "the authorization for this experiment was revoked")
    if denied.transient:
        return Refusal(
            "budget_busy",
            f"the budget is momentarily held by requests in flight "
            f"({denied.reserved} USD reserved, {denied.spent} USD spent, ceiling "
            f"{denied.ceiling} USD)",
            retryable=True,
            retry_after_s=5,
        )
    if "ceiling_exhausted" in kinds:
        return Refusal(
            "ceiling_exhausted",
            f"this request's worst case ({denied.requested} USD) does not fit under the "
            f"ceiling of {denied.ceiling} USD ({denied.spent} USD spent)",
        )
    if "authorization_exhausted" in kinds:
        return Refusal(
            "authorization_exhausted",
            f"this request's worst case ({denied.requested} USD) does not fit in what is left "
            "of the experiment's authorization",
        )
    if "grant_exhausted" not in kinds and denied.groups:
        group = denied.groups[0]
        return Refusal(
            "session_cap_exceeded",
            f"this trial's own cost cap is reached: of {group.limit} USD allowed to session "
            f"{session_key!r}, {group.spent} USD is spent and {group.reserved} USD is reserved, "
            f"and this request's worst case is {group.requested} USD. The run's ceiling is not "
            "affected: only this trial is stopped",
            details={
                "session_key": session_key,
                "cap_usd": str(group.limit),
                "spent_usd": str(group.spent),
                "reserved_usd": str(group.reserved),
                "requested_usd": str(group.requested),
            },
        )
    return Refusal(
        "grant_exhausted",
        f"this request's worst case ({denied.requested} USD) does not fit in the remaining "
        "credit recorded on the ledger",
    )
