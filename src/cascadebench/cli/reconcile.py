"""``cb budget reconcile``: the budget owner's comparison of the ledger with the Console's figures.

The Console (the provider's own account of what was billed) is the authority; the ledger is ours.
This module only *compares*: it reads a verified ledger through :class:`cascadebench.budget.Ledger`
and never writes.  Booking the difference is done by ``Ledger.reconcile_total`` in
:mod:`cascadebench.cli.budget`, after a typed confirmation, exactly like ``grant`` and ``authorize``.

**Cost.**  Let ``L`` be the spend the ledger records (spends plus adjustments, for the whole ledger
or one experiment), ``P`` the part of it that is *phantom* (spends booked at a worst case because
billing could not be established: source ``assumed_worst_case``, a reservation of a dead gateway
session, a connection that failed after the request was sent) and ``C`` the Console's cost.
``tolerance`` is two cents by default (the Console shows cents, and each end rounds once).

* ``OK``    ``L - P - tolerance <= C <= L + tolerance``: the provider billed what the ledger holds,
  give or take phantom spend;
* ``OVER``  ``C > L + tolerance``: the provider charged MORE than the ledger records; the premise
  of the ceiling is broken (stop, tell the owner);
* ``UNDER`` ``C < L - P - tolerance``: the provider charged less than even the exact spends (the
  price table is too high, a credit applies, or the Console is not final yet: wait, look again).

**Tokens.**  The ledger's token counts are those of the requests it booked from the provider's own
``usage`` (``uncached_input_tokens`` and ``output_tokens`` of every spend that carries a usage); a
spend booked at a worst case carries none.  The Console's figures are the Usage page's *uncached
input* and *output* tokens (cache reads and writes are separate columns there and not part of
either number), for the model given with ``--model`` or for every model.  They must be equal; the
Console may have MORE only up to the requests the ledger booked at a worst case (their tokens are
unknown to the ledger), and never fewer.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from cascadebench.budget import Adjustment, CostSource, Spend
from cascadebench.budget.money import canonical, exact_add, exact_sub, exact_sum

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cascadebench.budget import Entry, LedgerState

__all__ = [
    "DEFAULT_TOLERANCE",
    "Comparison",
    "LogCheck",
    "TokenLine",
    "compare",
    "read_request_log",
    "render",
]

#: Two cents: the Console shows cents and the ledger rounds its own end once.
DEFAULT_TOLERANCE: Final = Decimal("0.02")
_ZERO: Final = Decimal(0)


@dataclass(frozen=True)
class TokenLine:
    """One token column (input or output): the ledger's count against the Console's."""

    name: str
    ledger: int
    console: int
    #: ``match``, ``more-explained`` (the Console has more, up to phantom requests) or ``differs``.
    status: str
    note: str

    @property
    def problem(self) -> bool:
        """Whether this column contradicts the ledger."""
        return self.status == "differs"


@dataclass(frozen=True)
class LogCheck:
    """The ledger's gateway spends against the gateway's request log (``--request-log``).

    Every spend the gateway booked has ``source_ref = <request id>`` (``gw-<session>-<n>``) and
    the request log has a line with that ``request_id`` and the amount it booked.  The two must
    agree request by request.  A spend of a *recovered* dead session (``source_ref`` starts with
    ``recovery-``) has no log line and is left out: the next gateway's start explains it.
    """

    ledger_requests: int
    ledger_total: Decimal
    logged_requests: int
    logged_total: Decimal
    only_ledger: tuple[str, ...]
    only_log: tuple[str, ...]
    differs: tuple[str, ...]
    unbilled: int
    uncertain: int

    @property
    def ok(self) -> bool:
        """Whether every booked request is in both, with the same amount."""
        return not (self.only_ledger or self.only_log or self.differs)


def read_request_log(path: Path) -> list[dict[str, Any]]:
    """The well-formed lines of a gateway request log (a torn last line is skipped)."""
    rows: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _log_amount(row: Mapping[str, Any]) -> Decimal | None:
    value = row.get("booked_usd")
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount > 0 else None


def _check_log(spends: Sequence[Spend], rows: Sequence[Mapping[str, Any]]) -> LogCheck:
    in_ledger = {s.source_ref: s.amount for s in spends if str(s.source_ref).startswith("gw-")}
    logged: dict[str, Decimal] = {}
    for row in rows:
        amount = _log_amount(row)
        if amount is not None and isinstance(row.get("request_id"), str):
            logged[row["request_id"]] = amount
    return LogCheck(
        ledger_requests=len(in_ledger),
        ledger_total=exact_sum(in_ledger.values()),
        logged_requests=len(logged),
        logged_total=exact_sum(logged.values()),
        only_ledger=tuple(sorted(set(in_ledger) - set(logged))),
        only_log=tuple(sorted(set(logged) - set(in_ledger))),
        differs=tuple(sorted(k for k in set(in_ledger) & set(logged) if in_ledger[k] != logged[k])),
        unbilled=sum(1 for row in rows if row.get("outcome") == "unbilled_error"),
        uncertain=sum(1 for row in rows if row.get("outcome") in ("uncertain", "anomaly")),
    )


@dataclass(frozen=True)
class Comparison:
    """The ledger against the Console, for one scope (the whole ledger or one experiment)."""

    scope: str
    experiment: str | None
    model: str | None
    spends: Decimal
    adjustments: Decimal
    recorded: Decimal
    phantom: Decimal
    phantom_requests: int
    console_cost: Decimal
    tolerance: Decimal
    difference: Decimal
    cost_verdict: str
    tokens: tuple[TokenLine, ...]
    log: LogCheck | None = None

    @property
    def tokens_ok(self) -> bool:
        """Whether no token column contradicts the ledger."""
        return not any(line.problem for line in self.tokens)

    @property
    def verdict(self) -> str:
        """``OK``, ``OVER``, ``UNDER``, ``TOKENS_DIFFER`` or ``LOG_DIFFERS``.

        The cost verdict comes first, then the tokens, then (with ``--request-log``) the
        agreement of the ledger with the gateway's own log.
        """
        if self.cost_verdict != "OK":
            return self.cost_verdict
        if not self.tokens_ok:
            return "TOKENS_DIFFER"
        return "OK" if self.log is None or self.log.ok else "LOG_DIFFERS"

    @property
    def ok(self) -> bool:
        """Whether the Console is consistent with the ledger in cost and in tokens."""
        return self.verdict == "OK"


def _token_line(name: str, ledger: int, console: int, phantom_requests: int) -> TokenLine:
    gap = console - ledger
    if gap == 0:
        return TokenLine(name, ledger, console, "match", "equal")
    if gap > 0 and phantom_requests > 0:
        return TokenLine(
            name,
            ledger,
            console,
            "more-explained",
            f"the Console has {gap} more; {phantom_requests} request(s) were booked at a worst case"
            " and their tokens are unknown to the ledger",
        )
    if gap > 0:
        return TokenLine(
            name,
            ledger,
            console,
            "differs",
            f"the Console has {gap} more tokens than the ledger's billed requests and no request"
            " was booked at a worst case: requests outside the gateway, or another model/key",
        )
    return TokenLine(
        name,
        ledger,
        console,
        "differs",
        f"the Console has {-gap} fewer tokens than the ledger saw billed: not final yet, or another"
        " model or period",
    )


def compare(
    entries: Sequence[Entry],
    state: LedgerState,
    *,
    console_cost: Decimal,
    console_input_tokens: int,
    console_output_tokens: int,
    model: str | None = None,
    experiment: str | None = None,
    tolerance: Decimal = DEFAULT_TOLERANCE,
    request_log: Sequence[Mapping[str, Any]] | None = None,
) -> Comparison:
    """Compare a verified ledger with the Console's cost and token figures (reads, never writes).

    ``entries`` and ``state`` come from one ``Ledger.read()``.  ``experiment`` narrows the cost to
    one experiment's recorded spend (its spends and the adjustments attributed to it); the default
    is the whole ledger.  ``model`` narrows the *token* comparison (the cost is the Console's
    total).  With ``request_log`` (the rows of the gateway's request log) the ledger's gateway
    spends are also checked against it, request by request.
    """
    spends = [e.body for e in entries if isinstance(e.body, Spend)]
    adjustments = [e.body for e in entries if isinstance(e.body, Adjustment)]
    if experiment is not None:
        spends = [s for s in spends if s.experiment == experiment]
        adjustments = [a for a in adjustments if a.experiment == experiment]
    spent = _ZERO
    phantom = _ZERO
    for spend in spends:
        spent = exact_add(spent, spend.amount)
        if spend.source is CostSource.ASSUMED_WORST_CASE:
            phantom = exact_add(phantom, spend.amount)
    adjusted = _ZERO
    for adjustment in adjustments:
        adjusted = exact_add(adjusted, adjustment.amount)
    recorded = state.total.spent if experiment is None else state.experiment(experiment).spent
    high = exact_add(recorded, tolerance)
    low = exact_sub(exact_sub(recorded, phantom), tolerance)
    if console_cost > high:
        verdict = "OVER"
    elif console_cost < low:
        verdict = "UNDER"
    else:
        verdict = "OK"
    in_scope = [s for s in spends if model is None or s.model == model]
    phantom_requests = sum(1 for s in in_scope if s.source is CostSource.ASSUMED_WORST_CASE)
    ledger_input = sum(s.usage.uncached_input_tokens for s in in_scope if s.usage is not None)
    ledger_output = sum(s.usage.output_tokens for s in in_scope if s.usage is not None)
    return Comparison(
        scope="the whole ledger" if experiment is None else f"experiment {experiment}",
        experiment=experiment,
        model=model,
        spends=spent,
        adjustments=adjusted,
        recorded=recorded,
        phantom=phantom,
        phantom_requests=phantom_requests,
        console_cost=console_cost,
        tolerance=tolerance,
        difference=exact_sub(console_cost, recorded),
        cost_verdict=verdict,
        tokens=(
            _token_line("input", ledger_input, console_input_tokens, phantom_requests),
            _token_line("output", ledger_output, console_output_tokens, phantom_requests),
        ),
        log=None if request_log is None else _check_log(spends, request_log),
    )


_MEANING: Final = {
    "OK": "the Console is within the ledger's range (the provider billed what the ledger holds,"
    " give or take phantom spend)",
    "OVER": "the provider charged MORE than the ledger records; the premise of the ceiling is"
    " broken: stop, tell the owner, do not report the pilot as within its ceiling",
    "UNDER": "the provider charged less than even the exact spends: the price table is too high,"
    " a credit applies, or the Console is not final yet (wait, then look again)",
    "TOKENS_DIFFER": "the cost agrees but the token counts do not: requests outside the gateway,"
    " another model or period, or a Console that is not final yet",
    "LOG_DIFFERS": "the Console agrees with the ledger but the ledger and the gateway's request log"
    " disagree about a request (a spend with no log line, or the reverse: unexplained spend)",
}


def _ids(label: str, ids: Sequence[str]) -> str:
    shown = ", ".join(ids[:5]) + (" ..." if len(ids) > 5 else "")
    return f"  PROBLEM {len(ids)} request(s) {label}: {shown}"


def render(result: Comparison) -> list[str]:
    """The comparison as lines of text (what ``--compare`` prints and booking shows first)."""
    lines = [
        f"scope: {result.scope}",
        f"the ledger records {result.recorded} USD spent (spends {result.spends} + adjustments"
        f" {result.adjustments}), of which PHANTOM (booked at a worst case) {result.phantom} USD",
        f"the Console says {result.console_cost} USD (tolerance {result.tolerance} USD)",
        f"difference Console - ledger: {canonical(result.difference):+f} USD",
        "tokens of the requests the ledger booked from the provider's own usage, against the"
        f" Console ({result.model or 'all models'}):",
    ]
    for line in result.tokens:
        lines.append(
            f"  {line.name}: ledger {line.ledger}, Console {line.console}: {line.status}"
            f" ({line.note})"
        )
    if result.log is not None:
        log = result.log
        lines.append(
            f"gateway: {log.ledger_requests} spend(s) in the ledger ({log.ledger_total} USD),"
            f" {log.logged_requests} booked request(s) in the request log ({log.logged_total} USD);"
            f" rejected and booked as zero {log.unbilled}; booked as uncertain or anomalous"
            f" {log.uncertain}"
        )
        for label, ids in (
            ("in the ledger but not in the log", log.only_ledger),
            ("in the log but not in the ledger", log.only_log),
            ("with different amounts", log.differs),
        ):
            if ids:
                lines.append(_ids(label, ids))
    lines.append(f"VERDICT {result.verdict}: {_MEANING[result.verdict]}")
    return lines
