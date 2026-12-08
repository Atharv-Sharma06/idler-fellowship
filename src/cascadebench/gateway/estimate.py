"""Cost of a pilot plan, and whether the gateway's ceiling can be respected while running it.

This module prices a plan; it never touches the network, the ledger (unless asked to read the
spent amount from one) or a key.  It reuses :mod:`cascadebench.budget` for the arithmetic:
per-trial costs come from :func:`~cascadebench.budget.estimate_from_assumptions` (stated
agent-loop shapes, labelled as assumptions) or from :func:`~cascadebench.budget.estimate_from_pilot`
(measured trial costs), totals from :func:`~cascadebench.budget.estimate_plan`, and the
per-request worst case from :func:`cascadebench.gateway.bounds.worst_case_cost`, the same
function the gateway uses to reserve.

Verdict
-------
The gateway **always** respects the ceiling; what a plan can fail to do is *finish inside it*.
``can_respect_ceiling`` is true only when all of these hold:

* the expected total, with the expected share of re-run trials, is within the remaining ceiling;
* the upper-bound total, with the pessimistic share of re-run trials, is within the remaining
  ceiling (otherwise the gateway would stop the run early, by design);
* the worst-case reservation of one request fits under the per-request cap and under the
  remaining ceiling;
* ``concurrency x worst-case reservation`` fits inside the remaining ceiling: otherwise requests
  in flight at the same time would hold more than the ceiling and the gateway would refuse some
  of them although the money would not have been spent;
* the headroom left after the expected spend still holds ``concurrency x worst-case
  reservation``: otherwise the last trials would be starved by the reservations of requests that
  have not yet finished;
* with a per-session (per-trial) cost cap: the cap holds the worst-case reservation of one
  request (``TRIAL_CAP_BELOW_RESERVATION``), the expected cost of a trial
  (``TRIAL_CAP_BELOW_EXPECTED``), and, less strictly, that cost plus one reservation, because a
  trial's last requests are admitted only if their worst case fits under what it has already
  spent (``TRIAL_CAP_TOO_TIGHT``) and the pessimistic cost of a trial (``TRIAL_CAP_BELOW_UPPER``).

The verdict is ``OK`` (all hold), ``AT_RISK`` (the expected plan fits, but only the first, second
or last condition above fails) or ``NOT_FEASIBLE`` (the expected plan, or a single request, or
the expected trial, does not fit).  Flags name each failed condition.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from cascadebench.budget import (
    AgentLoopAssumption,
    CostModel,
    EstimateBasis,
    GroupEstimate,
    MoneyError,
    Observation,
    PriceTable,
    estimate_from_assumptions,
    estimate_from_pilot,
    estimate_plan,
    loads_exact,
    to_money,
)
from cascadebench.budget.money import canonical, exact_add, exact_mul, exact_sub
from cascadebench.gateway.bounds import (
    MIN_WORST_CASE_MULTIPLIER,
    input_token_bound,
    worst_case_cost,
)
from cascadebench.gateway.errors import ConfigError

__all__ = [
    "ConditionReport",
    "ConditionSpec",
    "PlanReport",
    "PlanSpec",
    "attach_measurements",
    "evaluate_plan",
    "load_plan",
    "measured_costs_from_results",
    "reservations_from_gateway_log",
]

Verdict = Literal["OK", "AT_RISK", "NOT_FEASIBLE"]

_VERDICT_TEXT: dict[str, str] = {
    "OK": "the plan fits inside the ceiling, also at the pessimistic assumptions, and the "
    "reservations of the requests in flight fit too",
    "AT_RISK": "the plan is expected to fit, but the ceiling or the reservations of requests in "
    "flight may stop it before it completes (the ceiling itself stays respected)",
    "NOT_FEASIBLE": "the plan does not fit: the gateway would refuse requests or the ceiling "
    "would be reached before it completes",
}


@dataclass(frozen=True)
class ConditionSpec:
    """One experimental condition of the plan (a model, a reasoning setting, a number of trials).

    Per-trial cost comes from ``typical`` and ``pessimistic`` agent-loop shapes (stated
    assumptions) unless ``measured_costs`` (observed trial costs in USD) is given, which then
    takes precedence.  ``max_prompt_tokens`` is the largest prompt one request can have; if it
    is omitted it is taken from the pessimistic shape.
    """

    id: str
    model: str
    trials: int
    max_tokens: int
    typical: AgentLoopAssumption | None = None
    pessimistic: AgentLoopAssumption | None = None
    measured_costs: tuple[Decimal, ...] = ()
    max_prompt_tokens: int | None = None
    effort: str | None = None
    measured_reservation: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ConfigError("a condition needs an id")
        if self.trials < 0 or self.max_tokens < 1:
            raise ConfigError(f"condition {self.id!r}: trials >= 0 and max_tokens >= 1 required")
        if not self.measured_costs and (self.typical is None or self.pessimistic is None):
            raise ConfigError(
                f"condition {self.id!r} needs typical and pessimistic loop shapes, or measured costs"
            )


@dataclass(frozen=True)
class PlanSpec:
    """A pilot plan.  ``spent_usd`` is what the ledger already holds as spent plus reserved."""

    name: str
    ceiling_usd: Decimal
    conditions: tuple[ConditionSpec, ...]
    concurrency: int = 4
    retry_fraction: Decimal = Decimal("0.10")
    max_retry_fraction: Decimal = Decimal("0.30")
    spent_usd: Decimal = Decimal(0)
    per_request_cap_usd: Decimal | None = None
    count_margin_factor: Decimal = Decimal("1.10")
    count_margin_tokens: int = 512
    worst_case_multiplier: Decimal = Decimal("1.10")
    per_session_cap_usd: Decimal | None = None

    def __post_init__(self) -> None:
        if self.ceiling_usd <= 0 or self.spent_usd < 0:
            raise ConfigError("ceiling_usd must be positive and spent_usd non-negative")
        if self.per_session_cap_usd is not None and self.per_session_cap_usd <= 0:
            raise ConfigError("per_session_cap_usd must be positive")
        if self.concurrency < 1:
            raise ConfigError("concurrency must be at least 1")
        # The plan states the margins of the gateway that will run it.  They follow the same rules
        # as the gateway's own configuration (config.py): a plan that assumed a smaller
        # reservation than a gateway can make would pass an estimate that the gateway refuses.
        if self.worst_case_multiplier < MIN_WORST_CASE_MULTIPLIER:
            raise ConfigError(
                f"worst_case_multiplier must be at least {MIN_WORST_CASE_MULTIPLIER} (the price "
                f"multiplier of US-only inference), got {self.worst_case_multiplier}"
            )
        if self.count_margin_factor < 1 or self.count_margin_tokens < 0:
            raise ConfigError(
                "count_margin_factor must be at least 1, count_margin_tokens 0 or more"
            )
        if not (0 <= self.retry_fraction <= self.max_retry_fraction):
            raise ConfigError("need 0 <= retry_fraction <= max_retry_fraction")
        if not self.conditions:
            raise ConfigError("a plan needs at least one condition")
        ids = [c.id for c in self.conditions]
        if len(set(ids)) != len(ids):
            raise ConfigError("condition ids must be unique")


@dataclass(frozen=True)
class ConditionReport:
    """Costs of one condition."""

    id: str
    model: str
    trials: int
    basis: EstimateBasis
    expected_per_trial: Decimal
    upper_per_trial: Decimal
    expected_total: Decimal
    upper_total: Decimal
    max_prompt_tokens: int | None
    input_bound_tokens: int | None
    worst_case_reservation: Decimal
    reservation_source: str


@dataclass(frozen=True)
class PlanReport:
    """The evaluation of a plan."""

    name: str
    lines: tuple[ConditionReport, ...]
    ceiling: Decimal
    already_committed: Decimal
    remaining: Decimal
    expected_total: Decimal
    upper_total: Decimal
    worst_case_reservation: Decimal
    in_flight_reservation: Decimal
    max_safe_concurrency: int
    concurrency: int
    verdict: Verdict
    can_respect_ceiling: bool
    flags: tuple[str, ...]
    notes: tuple[str, ...]
    label: str
    retry_fraction: Decimal
    max_retry_fraction: Decimal
    extras: Mapping[str, Any] = field(default_factory=dict)
    per_session_cap: Decimal | None = None

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form (amounts as strings)."""
        return {
            "name": self.name,
            "verdict": self.verdict,
            "can_respect_ceiling": self.can_respect_ceiling,
            "flags": list(self.flags),
            "label": self.label,
            "ceiling_usd": str(self.ceiling),
            "already_committed_usd": str(self.already_committed),
            "remaining_usd": str(self.remaining),
            "expected_total_usd": str(self.expected_total),
            "upper_total_usd": str(self.upper_total),
            "worst_case_reservation_usd": str(self.worst_case_reservation),
            "in_flight_reservation_usd": str(self.in_flight_reservation),
            "concurrency": self.concurrency,
            "max_safe_concurrency": self.max_safe_concurrency,
            "retry_fraction": str(self.retry_fraction),
            "max_retry_fraction": str(self.max_retry_fraction),
            "per_session_cap_usd": None
            if self.per_session_cap is None
            else str(self.per_session_cap),
            "conditions": [
                {
                    "id": line.id,
                    "model": line.model,
                    "trials": line.trials,
                    "basis": line.basis.value,
                    "expected_per_trial_usd": str(line.expected_per_trial),
                    "upper_per_trial_usd": str(line.upper_per_trial),
                    "expected_total_usd": str(line.expected_total),
                    "upper_total_usd": str(line.upper_total),
                    "max_prompt_tokens": line.max_prompt_tokens,
                    "input_bound_tokens": line.input_bound_tokens,
                    "worst_case_reservation_usd": str(line.worst_case_reservation),
                    "reservation_source": line.reservation_source,
                }
                for line in self.lines
            ],
            "notes": list(self.notes),
        }

    def render(self) -> str:
        """Human-readable report."""
        out = [
            f"Plan {self.name!r}: {self.label}",
            f"  ceiling {self.ceiling} USD; already spent or reserved {self.already_committed} "
            f"USD; remaining {self.remaining} USD",
            "",
            f"  {'condition':<24}{'model':<22}{'trials':>7}{'expected':>12}{'upper':>12}"
            f"{'reservation/request':>22}",
        ]
        for line in self.lines:
            out.append(
                f"  {line.id:<24}{line.model:<22}{line.trials:>7}{line.expected_total!s:>12}"
                f"{line.upper_total!s:>12}{line.worst_case_reservation!s:>22}"
            )
        out += [
            "",
            f"  expected total, with {self.retry_fraction} re-runs : {self.expected_total} USD",
            f"  upper total, with {self.max_retry_fraction} re-runs    : {self.upper_total} USD",
            f"  worst-case reservation per request : {self.worst_case_reservation} USD",
            f"  in flight at concurrency {self.concurrency:<3}       : {self.in_flight_reservation} USD"
            f" (largest safe concurrency: {self.max_safe_concurrency})",
            "  per-session (per-trial) cost cap    : "
            + ("none" if self.per_session_cap is None else f"{self.per_session_cap} USD"),
            "",
            f"  VERDICT: {self.verdict}: {_VERDICT_TEXT[self.verdict]}",
        ]
        out += [f"  FLAG {flag}" for flag in self.flags]
        out += [f"  note: {note}" for note in self.notes]
        return "\n".join(out)


# ------------------------------------------------------------------------------- loading


def _decimal(value: object, what: str) -> Decimal:
    try:
        return to_money(value, what=what)
    except MoneyError as exc:
        raise ConfigError(str(exc)) from exc


def _shape(raw: Mapping[str, Any], where: str) -> AgentLoopAssumption:
    try:
        return AgentLoopAssumption(
            requests=raw["requests"],
            prefix_tokens=raw["prefix_tokens"],
            tool_result_tokens=raw["tool_result_tokens"],
            output_tokens=raw["output_tokens"],
            uncached_input_tokens=raw["uncached_input_tokens"],
            cache_write_ttl=raw.get("cache_write_ttl", "5m"),
        )
    except KeyError as exc:
        raise ConfigError(f"{where} is missing {exc.args[0]!r}") from None
    except Exception as exc:
        raise ConfigError(f"{where}: {exc}") from None


def load_plan(path: str | Path) -> PlanSpec:
    """Read a plan from TOML (see docs/GATEWAY.md section 9 for the format)."""
    location = Path(path)
    try:
        data = tomllib.loads(location.read_text(encoding="utf-8"), parse_float=Decimal)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read the plan {location}: {exc}") from None
    plan = data.get("plan")
    raw_conditions = data.get("conditions")
    if not isinstance(plan, dict) or not isinstance(raw_conditions, list):
        raise ConfigError("a plan needs a [plan] table and one or more [[conditions]]")
    conditions = []
    for index, raw in enumerate(raw_conditions):
        where = f"conditions[{index}]"
        typical = raw.get("typical")
        pessimistic = raw.get("pessimistic")
        conditions.append(
            ConditionSpec(
                id=str(raw["id"]),
                model=str(raw["model"]),
                trials=int(raw["trials"]),
                max_tokens=int(raw["max_tokens"]),
                typical=None if typical is None else _shape(typical, f"{where}.typical"),
                pessimistic=(
                    None if pessimistic is None else _shape(pessimistic, f"{where}.pessimistic")
                ),
                measured_costs=tuple(
                    _decimal(item, f"{where}.measured_costs")
                    for item in raw.get("measured_costs", [])
                ),
                max_prompt_tokens=raw.get("max_prompt_tokens"),
                effort=raw.get("effort"),
            )
        )
    optional: dict[str, Any] = {}
    for key in ("retry_fraction", "max_retry_fraction", "spent_usd", "per_request_cap_usd"):
        if key in plan:
            optional[key] = _decimal(plan[key], key)
    if "count_margin_factor" in plan:
        optional["count_margin_factor"] = _decimal(
            plan["count_margin_factor"], "count_margin_factor"
        )
    if "worst_case_multiplier" in plan:
        optional["worst_case_multiplier"] = _decimal(
            plan["worst_case_multiplier"], "worst_case_multiplier"
        )
    if "per_session_cap_usd" in plan:
        optional["per_session_cap_usd"] = _decimal(
            plan["per_session_cap_usd"], "per_session_cap_usd"
        )
    for key in ("concurrency", "count_margin_tokens"):
        if key in plan:
            optional[key] = int(plan[key])
    return PlanSpec(
        name=str(plan.get("name", location.stem)),
        ceiling_usd=_decimal(plan["ceiling_usd"], "ceiling_usd"),
        conditions=tuple(conditions),
        **optional,
    )


def measured_costs_from_results(results_dir: Path) -> dict[str, tuple[Decimal, ...]]:
    """Read per-condition trial costs from a runner run directory's ``results.jsonl``.

    Only rows with a recorded ``cost_usd`` count; a trial without a cost is not read as zero.
    """
    path = Path(results_dir) / "results.jsonl"
    costs: dict[str, list[Decimal]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = loads_exact(line)
        cost = row.get("cost_usd")
        condition = row.get("condition")
        if cost is None or not isinstance(condition, str):
            continue
        costs.setdefault(condition, []).append(_decimal(cost, "cost_usd"))
    return {condition: tuple(values) for condition, values in costs.items()}


def reservations_from_gateway_log(path: Path) -> dict[str, Decimal]:
    """Return the largest reservation per model seen in a gateway request log."""
    largest: dict[str, Decimal] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        model, reserved = row.get("model"), row.get("reserved_usd")
        if not isinstance(model, str) or not isinstance(reserved, str):
            continue
        amount = _decimal(reserved, "reserved_usd")
        if amount > largest.get(model, Decimal(0)):
            largest[model] = amount
    return largest


def attach_measurements(
    plan: PlanSpec,
    *,
    costs: Mapping[str, Sequence[Decimal]] | None = None,
    reservations: Mapping[str, Decimal] | None = None,
) -> PlanSpec:
    """Return ``plan`` with measured trial costs and reservations attached to its conditions."""
    updated = []
    for condition in plan.conditions:
        measured = tuple(costs.get(condition.id, ())) if costs else ()
        reserved = reservations.get(condition.model) if reservations else None
        updated.append(
            ConditionSpec(
                id=condition.id,
                model=condition.model,
                trials=condition.trials,
                max_tokens=condition.max_tokens,
                typical=condition.typical,
                pessimistic=condition.pessimistic,
                measured_costs=measured or condition.measured_costs,
                max_prompt_tokens=condition.max_prompt_tokens,
                effort=condition.effort,
                measured_reservation=reserved,
            )
        )
    return PlanSpec(
        name=plan.name,
        ceiling_usd=plan.ceiling_usd,
        conditions=tuple(updated),
        concurrency=plan.concurrency,
        retry_fraction=plan.retry_fraction,
        max_retry_fraction=plan.max_retry_fraction,
        spent_usd=plan.spent_usd,
        per_request_cap_usd=plan.per_request_cap_usd,
        count_margin_factor=plan.count_margin_factor,
        count_margin_tokens=plan.count_margin_tokens,
        worst_case_multiplier=plan.worst_case_multiplier,
        per_session_cap_usd=plan.per_session_cap_usd,
    )


# ----------------------------------------------------------------------------- evaluation


def _estimate(condition: ConditionSpec, prices: PriceTable) -> GroupEstimate:
    if condition.measured_costs:
        observations = [Observation(condition.id, cost) for cost in condition.measured_costs]
        return estimate_from_pilot(observations)[condition.id]
    assert condition.typical is not None and condition.pessimistic is not None
    return estimate_from_assumptions(
        prices,
        group=condition.id,
        model=condition.model,
        typical=condition.typical,
        pessimistic=condition.pessimistic,
    )


def _max_prompt(condition: ConditionSpec) -> int | None:
    if condition.max_prompt_tokens is not None:
        return condition.max_prompt_tokens
    if condition.pessimistic is not None:
        return max(usage.prompt_tokens for usage in condition.pessimistic.request_usages())
    return None


def evaluate_plan(plan: PlanSpec, prices: PriceTable) -> PlanReport:
    """Price ``plan`` and decide whether the gateway can run it inside the ceiling."""
    estimates: dict[str, GroupEstimate] = {}
    lines: list[ConditionReport] = []
    notes: list[str] = []
    flags: list[str] = []
    for condition in plan.conditions:
        estimates[condition.id] = _estimate(condition, prices)
    model = CostModel(estimates)
    counts = {condition.id: condition.trials for condition in plan.conditions}
    totals = estimate_plan(counts, model)

    worst_overall = Decimal(0)
    for condition in plan.conditions:
        estimate = estimates[condition.id]
        prompt = _max_prompt(condition)
        bound: int | None = None
        source = "gateway formula on the stated prompt size"
        if prompt is not None:
            bound, _ = input_token_bound(
                byte_bound=10**12,
                counted=prompt,
                margin_factor=plan.count_margin_factor,
                margin_tokens=plan.count_margin_tokens,
            )
            reservation = worst_case_cost(
                prices,
                condition.model,
                input_tokens=bound,
                max_tokens=condition.max_tokens,
                multiplier=plan.worst_case_multiplier,
            )
        elif condition.measured_reservation is not None:
            reservation = condition.measured_reservation
            source = "largest reservation in the gateway log"
        else:
            raise ConfigError(
                f"condition {condition.id!r} needs max_prompt_tokens (or a gateway log) to bound "
                "its reservation"
            )
        if (
            condition.measured_reservation is not None
            and prompt is not None
            and condition.measured_reservation > reservation
        ):
            reservation = condition.measured_reservation
            source = "largest reservation in the gateway log (above the formula)"
        worst_overall = max(worst_overall, reservation)
        lines.append(
            ConditionReport(
                id=condition.id,
                model=condition.model,
                trials=condition.trials,
                basis=estimate.basis,
                expected_per_trial=estimate.expected,
                upper_per_trial=estimate.upper,
                expected_total=canonical(exact_mul(estimate.expected, condition.trials)),
                upper_total=canonical(exact_mul(estimate.upper, condition.trials)),
                max_prompt_tokens=prompt,
                input_bound_tokens=bound,
                worst_case_reservation=reservation,
                reservation_source=source,
            )
        )
    notes.extend(totals.warnings)

    one = Decimal(1)
    expected_total = canonical(
        exact_mul(totals.expected_total, exact_add(one, plan.retry_fraction))
    )
    upper_total = canonical(exact_mul(totals.upper_total, exact_add(one, plan.max_retry_fraction)))
    remaining = canonical(exact_sub(plan.ceiling_usd, plan.spent_usd))
    in_flight = canonical(exact_mul(worst_overall, plan.concurrency))
    safe = int(remaining // worst_overall) if worst_overall > 0 and remaining > 0 else 0
    headroom_after = exact_sub(remaining, expected_total)

    blocking = False
    if remaining <= 0:
        flags.append("NOTHING_LEFT: the ceiling is already used up")
        blocking = True
    if expected_total > remaining:
        flags.append(
            f"EXPECTED_COST_ABOVE_CEILING: expected {expected_total} USD with re-runs exceeds the "
            f"remaining {remaining} USD"
        )
        blocking = True
    if worst_overall > remaining:
        flags.append(
            f"RESERVATION_ABOVE_REMAINING: one request reserves up to {worst_overall} USD, more "
            f"than the {remaining} USD left; the gateway would refuse it"
        )
        blocking = True
    if plan.per_request_cap_usd is not None and worst_overall > plan.per_request_cap_usd:
        flags.append(
            f"REQUEST_OVER_CAP: a request reserves up to {worst_overall} USD, above the "
            f"per-request cap of {plan.per_request_cap_usd} USD; the gateway would refuse it"
        )
        blocking = True
    if in_flight > remaining:
        flags.append(
            f"CONCURRENCY_TOO_HIGH: {plan.concurrency} requests in flight reserve up to "
            f"{in_flight} USD, more than the {remaining} USD left; the gateway would pause or "
            f"refuse requests (largest safe concurrency: {safe})"
        )
    elif headroom_after < in_flight and not blocking:
        flags.append(
            f"TAIL_STARVATION: after the expected spend only {max(headroom_after, Decimal(0))} USD "
            f"remain, less than the {in_flight} USD that {plan.concurrency} requests in flight "
            "reserve; the last trials may be paused or refused"
        )
    if upper_total > remaining and not blocking:
        flags.append(
            f"UPPER_COST_ABOVE_CEILING: at the pessimistic assumptions the plan costs "
            f"{upper_total} USD and the gateway would stop it at the ceiling"
        )
    cap = plan.per_session_cap_usd
    if cap is not None:
        for line in lines:
            if line.worst_case_reservation > cap:
                flags.append(
                    f"TRIAL_CAP_BELOW_RESERVATION: condition {line.id!r} can reserve "
                    f"{line.worst_case_reservation} USD for one request, above the per-session "
                    f"cap of {cap} USD; the gateway would refuse its largest requests with "
                    "session_cap_exceeded"
                )
                blocking = True
            if line.expected_per_trial > cap:
                flags.append(
                    f"TRIAL_CAP_BELOW_EXPECTED: condition {line.id!r} is expected to cost "
                    f"{line.expected_per_trial} USD per trial, above the per-session cap of "
                    f"{cap} USD; a typical trial would be stopped by its own cap"
                )
                blocking = True
            elif exact_add(line.expected_per_trial, line.worst_case_reservation) > cap:
                flags.append(
                    f"TRIAL_CAP_TOO_TIGHT: condition {line.id!r} expects {line.expected_per_trial}"
                    f" USD per trial and one request reserves up to {line.worst_case_reservation}"
                    f" USD; together they pass the per-session cap of {cap} USD, so the last "
                    "requests of a typical trial may be refused"
                )
            if line.upper_per_trial > cap:
                flags.append(
                    f"TRIAL_CAP_BELOW_UPPER: condition {line.id!r} costs up to "
                    f"{line.upper_per_trial} USD per trial at the pessimistic assumptions, above "
                    f"the per-session cap of {cap} USD; such trials would be stopped"
                )
        if cap > plan.ceiling_usd:
            notes.append(
                f"the per-session cap ({cap} USD) is above the ceiling ({plan.ceiling_usd} USD) "
                "and has no effect"
            )

    if blocking:
        verdict: Verdict = "NOT_FEASIBLE"
    elif flags:
        verdict = "AT_RISK"
    else:
        verdict = "OK"
    can = verdict == "OK"
    if totals.contains_assumptions:
        notes.append(
            "costs rest on stated assumptions, not on measured trials; replace them with measured "
            "values from a free or tiny paid run before relying on this verdict"
        )
    if prices.unverified():
        notes.append(f"unverified prices in the table: {list(prices.unverified())}")
    notes.append(
        "not modelled: web search, fast mode, batch discount, regional pricing "
        f"({', '.join(charge.name for charge in prices.unmodelled)}); the gateway refuses requests "
        "that would use them.  Regional (US-only) inference is the one it cannot refuse, because "
        "the workspace's default applies when a request names none: every reservation here carries "
        f"the multiplier of at least {MIN_WORST_CASE_MULTIPLIER} that covers it, but the expected "
        "and upper totals above are at list price and do not"
    )
    return PlanReport(
        name=plan.name,
        lines=tuple(lines),
        ceiling=plan.ceiling_usd,
        already_committed=plan.spent_usd,
        remaining=remaining,
        expected_total=expected_total,
        upper_total=upper_total,
        worst_case_reservation=worst_overall,
        in_flight_reservation=in_flight,
        max_safe_concurrency=safe,
        concurrency=plan.concurrency,
        verdict=verdict,
        can_respect_ceiling=can,
        flags=tuple(flags),
        notes=tuple(dict.fromkeys(notes)),
        label=totals.label,
        retry_fraction=plan.retry_fraction,
        max_retry_fraction=plan.max_retry_fraction,
        extras={"as_of": str(prices.as_of), "generated": datetime.now(tz=UTC).isoformat()},
        per_session_cap=plan.per_session_cap_usd,
    )


def iter_models(plan: PlanSpec) -> Iterable[str]:
    """The models a plan uses (to check them against a gateway allow-list)."""
    return dict.fromkeys(condition.model for condition in plan.conditions)
