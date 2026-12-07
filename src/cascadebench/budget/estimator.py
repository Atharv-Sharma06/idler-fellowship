"""Cost estimates for a plan.  Pure; no I/O.

Two sources, never mixed silently:

* **Pilot** (:func:`estimate_from_pilot`): observed per-trial costs, grouped by
  model or by condition.  For each group the estimate gives the mean and
  upper quantiles.  :func:`observations_from_ledger` reads those costs back
  from the spends a pilot recorded, and refuses amounts that were assumed
  instead of observed.
* **Assumption** (:func:`estimate_from_assumptions`,
  :func:`estimate_from_usages`): when no pilot exists, costs computed from token
  counts somebody *stated*.  Such an estimate has ``basis ==
  EstimateBasis.ASSUMPTION``, a label that starts with ``"ASSUMPTION"``, and
  carries every assumption as text; plans and schedules built on it repeat the
  label.

Statistics used for pilot data
------------------------------
*Quantile.*  Nearest rank (the inverted empirical CDF): the ``q`` quantile of
``n`` sorted observations is observation number ``ceil(q * n)``.  It is always
one of the observed costs, so no interpolation and no rounding are involved.

*Small samples.*  With few observations a high quantile is simply the largest
observation.  Each estimate therefore reports ``upper_confidence``: the
probability that the reported value is at least the true ``q`` quantile,
``P(Binomial(n, q) <= rank - 1)``.  It holds for any continuous cost
distribution as long as trials are independent and alike, and it is computed
exactly.  For the largest of ``n`` observations it is ``1 - q**n``: with 3
pilot trials and ``q = 0.9`` that is 0.271, which is why a pilot of 3 should
not be read as a 90th percentile.

*Upper value.*  ``upper`` is the ``upper_quantile`` order statistic, or the
mean if the mean is larger (possible when one trial dominates).  It is the
amount the scheduler reserves per unit.

*Rounding.*  The mean is rounded up to a millionth of a dollar; confidences
are rounded down to four decimals.  Everything else is exact.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from types import MappingProxyType
from typing import Final, Literal

from cascadebench.budget.entries import CostSource, Entry, Spend
from cascadebench.budget.errors import EstimateError, MissingEstimateError, MoneyError
from cascadebench.budget.money import (
    MICRO_USD,
    ZERO,
    canonical,
    divide,
    exact_add,
    exact_mul,
    exact_sum,
    to_money,
)
from cascadebench.budget.pricing import PriceTable, Usage

__all__ = [
    "ASSUMPTION_LABEL",
    "DEFAULT_QUANTILES",
    "DEFAULT_UPPER_QUANTILE",
    "AgentLoopAssumption",
    "CostModel",
    "EstimateBasis",
    "GroupEstimate",
    "Observation",
    "PlanEstimate",
    "PlanLine",
    "estimate_from_assumptions",
    "estimate_from_pilot",
    "estimate_from_usages",
    "estimate_plan",
    "nearest_rank_quantile",
    "observations_from_ledger",
    "order_statistic_confidence",
]

#: Quantiles reported for every pilot group.
DEFAULT_QUANTILES: Final = (Decimal("0.5"), Decimal("0.9"), Decimal("0.95"))
#: Quantile reserved per unit by default (docs/research/api_costs.md, section 6.6,
#: recommends sizing the budget on the 90th percentile of pilot trials).
DEFAULT_UPPER_QUANTILE: Final = Decimal("0.9")
#: Prefix of the label of every assumption-based estimate.
ASSUMPTION_LABEL: Final = "ASSUMPTION (not measured)"

_CONFIDENCE_QUANTUM: Final = Decimal("0.0001")


class EstimateBasis(StrEnum):
    """Where an estimate comes from."""

    PILOT = "pilot"
    ASSUMPTION = "assumption"


def _group_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EstimateError(f"group must be a non-empty string, got {value!r}")
    return value


def _cost(value: object, what: str) -> Decimal:
    try:
        cost = to_money(value, what=what)
    except MoneyError as exc:
        raise EstimateError(str(exc)) from exc
    if cost < 0:
        raise EstimateError(f"{what} must not be negative, got {cost}")
    return canonical(cost)


def _quantile_level(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise EstimateError(
            f"a quantile level must be a Decimal such as Decimal('0.9'), got {value!r}"
        )
    if not value.is_finite() or not (0 < value <= 1):
        raise EstimateError(f"a quantile level must be greater than 0 and at most 1, got {value}")
    return value


@dataclass(frozen=True, slots=True)
class Observation:
    """The observed cost in USD of one pilot trial belonging to ``group``.

    ``group`` is whatever the plan is costed by: a model id, a condition label,
    or a combination such as ``"claude-opus-5-5/effort-high"``.
    """

    group: str
    cost: Decimal

    def __post_init__(self) -> None:
        _group_name(self.group)
        object.__setattr__(self, "cost", _cost(self.cost, "observed cost"))


def observations_from_ledger(
    entries: Iterable[Entry], *, experiment: str, groups: Mapping[str, str]
) -> list[Observation]:
    """Turn the spends a pilot recorded in the ledger into one observation per unit.

    ``groups`` maps each pilot unit id to the group it is costed under (its
    model or its condition).  A unit's observed cost is the sum of its spend
    entries in ``experiment``; a unit that used several models has several.
    Units that are not in ``groups`` are ignored, and adjustments are not
    included because they are not attributed to units.

    Raises :class:`~cascadebench.budget.errors.EstimateError` if a listed unit
    has no spend entry (a missing cost is never read as zero), or if one of its
    spends has the source ``assumed_worst_case``: that is a reservation booked
    as spent because the real cost is unknown, not an observation, and it would
    bias the statistics.
    """
    totals: dict[str, Decimal] = {}
    placeholders: set[str] = set()
    for entry in entries:
        body = entry.body
        if not isinstance(body, Spend) or body.experiment != experiment or body.unit not in groups:
            continue
        totals[body.unit] = exact_add(totals.get(body.unit, ZERO), body.amount)
        if body.source is CostSource.ASSUMED_WORST_CASE:
            placeholders.add(body.unit)
    missing = [unit for unit in groups if unit not in totals]
    if missing:
        raise EstimateError(
            f"no spend is recorded for unit(s) {missing} of experiment {experiment!r}"
        )
    if placeholders:
        raise EstimateError(
            f"unit(s) {sorted(placeholders)} of experiment {experiment!r} carry an assumed "
            "worst-case amount, not an observed cost; leave them out of the pilot data"
        )
    return [Observation(groups[unit], totals[unit]) for unit in groups]


def nearest_rank_quantile(sorted_costs: Sequence[Decimal], level: Decimal) -> Decimal:
    """Return observation number ``ceil(level * n)`` of ``sorted_costs`` (ascending)."""
    if not sorted_costs:
        raise EstimateError("cannot take a quantile of no observations")
    count = len(sorted_costs)
    rank = _rank(count, _quantile_level(level))
    return sorted_costs[rank - 1]


def _rank(count: int, level: Decimal) -> int:
    return max(1, math.ceil(Fraction(level) * count))


def order_statistic_confidence(count: int, rank: int, level: Decimal) -> Fraction:
    """Return ``P(Binomial(count, level) <= rank - 1)`` exactly.

    This is the probability that the ``rank``-th smallest of ``count``
    independent draws from one continuous distribution is at least that
    distribution's ``level`` quantile.
    """
    if type(count) is not int or count < 1:
        raise EstimateError("count must be a positive int")
    if type(rank) is not int or not (1 <= rank <= count):
        raise EstimateError("rank must be between 1 and count")
    probability = Fraction(_quantile_level(level))
    numerator, denominator = probability.numerator, probability.denominator
    miss = denominator - numerator
    if miss == 0:
        # level == 1: no finite sample reaches the top of the distribution.
        return Fraction(0)
    # term(i) = C(count, i) * numerator**i * miss**(count - i), all over denominator**count
    term = miss**count
    total = 0
    for successes in range(rank):
        if successes > 0:
            term = term * (count - successes + 1) * numerator // (successes * miss)
        total += term
    return Fraction(total, denominator**count)


@dataclass(frozen=True, slots=True)
class GroupEstimate:
    """Per-trial cost estimate for one group, in USD.

    ``expected`` and ``upper`` are per trial.  For a pilot estimate ``upper`` is
    tied to ``upper_quantile`` and qualified by ``upper_confidence``; for an
    assumption-based estimate it is the stated pessimistic case and both of
    those fields are ``None``.  ``label`` is meant to be shown wherever the
    numbers are shown.
    """

    group: str
    basis: EstimateBasis
    label: str
    expected: Decimal
    upper: Decimal
    upper_quantile: Decimal | None = None
    upper_confidence: Decimal | None = None
    n_observations: int = 0
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    quantiles: Mapping[Decimal, Decimal] = field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _group_name(self.group)
        if not isinstance(self.label, str) or not self.label.strip():
            raise EstimateError("an estimate needs a non-empty label")
        try:
            object.__setattr__(self, "basis", EstimateBasis(self.basis))
        except ValueError:
            raise EstimateError(f"unknown estimate basis {self.basis!r}") from None
        object.__setattr__(self, "expected", _cost(self.expected, "expected cost"))
        object.__setattr__(self, "upper", _cost(self.upper, "upper cost"))
        if self.upper < self.expected:
            raise EstimateError(
                f"upper cost {self.upper} of group {self.group!r} is below its expected cost "
                f"{self.expected}"
            )
        object.__setattr__(self, "quantiles", MappingProxyType(dict(self.quantiles)))
        object.__setattr__(self, "assumptions", tuple(self.assumptions))
        object.__setattr__(self, "warnings", tuple(self.warnings))
        if self.basis is EstimateBasis.ASSUMPTION:
            if not self.assumptions:
                raise EstimateError("an assumption-based estimate must state its assumptions")
            if not self.label.startswith(ASSUMPTION_LABEL):
                raise EstimateError(
                    f"the label of an assumption-based estimate must start with {ASSUMPTION_LABEL!r}"
                )
        elif self.n_observations < 1:
            raise EstimateError("a pilot estimate needs at least one observation")

    @property
    def is_assumption(self) -> bool:
        """Whether this estimate rests on stated assumptions instead of observed trials."""
        return self.basis is EstimateBasis.ASSUMPTION


def estimate_from_pilot(
    observations: Iterable[Observation],
    *,
    upper_quantile: Decimal = DEFAULT_UPPER_QUANTILE,
    quantiles: Sequence[Decimal] = DEFAULT_QUANTILES,
) -> dict[str, GroupEstimate]:
    """Summarize observed per-trial costs into one :class:`GroupEstimate` per group.

    Groups appear in the result in order of first appearance.  A group with no
    observation is simply absent, and asking a :class:`CostModel` for it later
    raises :class:`~cascadebench.budget.errors.MissingEstimateError`.
    """
    upper_level = _quantile_level(upper_quantile)
    levels = tuple(dict.fromkeys((*(_quantile_level(level) for level in quantiles), upper_level)))
    grouped: dict[str, list[Decimal]] = {}
    for observation in observations:
        if not isinstance(observation, Observation):
            raise EstimateError(f"expected an Observation, got {type(observation).__name__}")
        grouped.setdefault(observation.group, []).append(observation.cost)

    estimates: dict[str, GroupEstimate] = {}
    for group, costs in grouped.items():
        ordered = sorted(costs)
        count = len(ordered)
        mean = divide(exact_sum(ordered), count, quantum=MICRO_USD, rounding="up")
        rank = _rank(count, upper_level)
        at_rank = ordered[rank - 1]
        confidence = order_statistic_confidence(count, rank, upper_level)
        warnings: list[str] = []
        if rank == count:
            warnings.append(
                f"group {group!r}: the {upper_level} quantile is the largest of only {count} "
                f"observation(s); if trials are independent and alike, about 1 new trial in "
                f"{count + 1} costs more than that"
            )
        if mean > at_rank:
            warnings.append(
                f"group {group!r}: the mean ({mean}) exceeds the {upper_level} quantile "
                f"({at_rank}) because a few trials dominate; the mean is used as the upper value"
            )
        estimates[group] = GroupEstimate(
            group=group,
            basis=EstimateBasis.PILOT,
            label=f"pilot: {count} observed trial(s)",
            expected=mean,
            upper=max(at_rank, mean),
            upper_quantile=upper_level,
            upper_confidence=divide(
                confidence.numerator,
                confidence.denominator,
                quantum=_CONFIDENCE_QUANTUM,
                rounding="down",
            ),
            n_observations=count,
            minimum=ordered[0],
            maximum=ordered[-1],
            quantiles={level: nearest_rank_quantile(ordered, level) for level in levels},
            warnings=tuple(warnings),
        )
    return estimates


@dataclass(frozen=True, slots=True)
class AgentLoopAssumption:
    """An ASSUMED shape of one trial's agent loop.  Not a measurement.

    The model is the one worked through in ``docs/research/api_costs.md``,
    section 6: a trial makes ``requests`` model requests in one conversation.
    The first request writes a fixed prefix of ``prefix_tokens`` to the prompt
    cache.  Every later request reads everything the previous request
    contained from the cache and writes only what was appended since, namely
    the previous response (``output_tokens``) plus one tool result
    (``tool_result_tokens``).  Each request also sends ``uncached_input_tokens``
    after the last cache breakpoint and produces ``output_tokens``.

    There is no default for any field: every number must be stated.
    """

    requests: int
    prefix_tokens: int
    tool_result_tokens: int
    output_tokens: int
    uncached_input_tokens: int
    cache_write_ttl: Literal["5m", "1h"]

    def __post_init__(self) -> None:
        if type(self.requests) is not int or self.requests < 1:
            raise EstimateError("requests must be an int of at least 1")
        for name in (
            "prefix_tokens",
            "tool_result_tokens",
            "output_tokens",
            "uncached_input_tokens",
        ):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise EstimateError(f"{name} must be a non-negative int, got {value!r}")
        if self.cache_write_ttl not in ("5m", "1h"):
            raise EstimateError(
                f"cache_write_ttl must be '5m' or '1h', got {self.cache_write_ttl!r}"
            )

    def request_usages(self) -> tuple[Usage, ...]:
        """Return the usage of each request of the assumed trial, in order."""
        appended = self.tool_result_tokens + self.output_tokens
        usages = []
        for number in range(1, self.requests + 1):
            if number == 1:
                read, written = 0, self.prefix_tokens
            else:
                read, written = self.prefix_tokens + (number - 2) * appended, appended
            usages.append(
                Usage(
                    uncached_input_tokens=self.uncached_input_tokens,
                    output_tokens=self.output_tokens,
                    cache_read_tokens=read,
                    cache_write_5m_tokens=written if self.cache_write_ttl == "5m" else 0,
                    cache_write_1h_tokens=written if self.cache_write_ttl == "1h" else 0,
                )
            )
        return tuple(usages)

    def describe(self) -> str:
        """Return the assumption as one sentence."""
        return (
            f"{self.requests} model requests in one conversation; fixed prefix of "
            f"{self.prefix_tokens} tokens written to the cache by the first request; per request "
            f"{self.tool_result_tokens} tool-result tokens appended, {self.output_tokens} output "
            f"tokens and {self.uncached_input_tokens} uncached input tokens; cache writes at the "
            f"{self.cache_write_ttl} rate"
        )


def estimate_from_usages(
    table: PriceTable,
    *,
    group: str,
    model: str,
    typical: Sequence[Usage],
    pessimistic: Sequence[Usage],
    assumptions: Sequence[str],
) -> GroupEstimate:
    """Cost a group from explicitly stated per-request token counts.

    ``typical`` and ``pessimistic`` each list the usage of every request of one
    assumed trial; they become the ``expected`` and the ``upper`` cost.
    ``assumptions`` must say, in words, what those token counts assume.  The
    result is labelled as an assumption.
    """
    stated = tuple(assumptions)
    if not stated or not all(isinstance(text, str) and text.strip() for text in stated):
        raise EstimateError("assumptions must be a non-empty sequence of non-empty strings")
    _group_name(group)
    typical = tuple(typical)
    pessimistic = tuple(pessimistic)
    if not typical or not pessimistic:
        raise EstimateError("both the typical and the pessimistic trial need at least one request")
    price = table.price(model)
    expected = table.requests_cost(model, typical)
    upper = table.requests_cost(model, pessimistic)
    if upper < expected:
        raise EstimateError(
            f"the pessimistic trial ({upper} USD) is cheaper than the typical one ({expected} USD)"
        )
    notes = [
        f"costs for group {group!r} are computed from stated token counts, not from observed trials",
        f"prices: model {price.model_id}, list prices as of {table.as_of} from {table.source}",
        *stated,
    ]
    if table.unmodelled:
        notes.append(
            "not included in the figures: " + ", ".join(charge.name for charge in table.unmodelled)
        )
    warnings = []
    if not price.all_verified_live:
        warnings.append(
            f"some prices of {price.model_id} were not verified against the live pricing page"
        )
    return GroupEstimate(
        group=group,
        basis=EstimateBasis.ASSUMPTION,
        label=f"{ASSUMPTION_LABEL}: stated token counts priced for {price.model_id}",
        expected=expected,
        upper=upper,
        assumptions=tuple(notes),
        warnings=tuple(warnings),
    )


def estimate_from_assumptions(
    table: PriceTable,
    *,
    group: str,
    model: str,
    typical: AgentLoopAssumption,
    pessimistic: AgentLoopAssumption,
) -> GroupEstimate:
    """Cost a group from two stated agent-loop shapes, a typical and a pessimistic one.

    Use this only when no pilot data exists.  The result is labelled as an
    assumption and lists every assumption, including what the agent-loop model
    leaves out.
    """
    if not isinstance(typical, AgentLoopAssumption) or not isinstance(
        pessimistic, AgentLoopAssumption
    ):
        raise EstimateError("typical and pessimistic must be AgentLoopAssumption values")
    return estimate_from_usages(
        table,
        group=group,
        model=model,
        typical=typical.request_usages(),
        pessimistic=pessimistic.request_usages(),
        assumptions=(
            f"typical trial: {typical.describe()}",
            f"pessimistic trial: {pessimistic.describe()}",
            "every request after the first reads the whole earlier context from the cache and "
            "writes only what was appended; no cache miss, no compaction, no subagent, no retry, "
            "no refusal and no fallback to another model",
        ),
    )


@dataclass(frozen=True, slots=True)
class CostModel:
    """Per-trial cost estimates keyed by group (a model id or a condition label)."""

    estimates: Mapping[str, GroupEstimate]

    def __post_init__(self) -> None:
        frozen = dict(self.estimates)
        for group, estimate in frozen.items():
            if not isinstance(estimate, GroupEstimate):
                raise EstimateError(f"estimate for {group!r} is not a GroupEstimate")
            if estimate.group != group:
                raise EstimateError(f"key {group!r} holds the estimate of group {estimate.group!r}")
        object.__setattr__(self, "estimates", MappingProxyType(frozen))

    @property
    def groups(self) -> tuple[str, ...]:
        """Groups that have an estimate."""
        return tuple(self.estimates)

    @property
    def assumption_groups(self) -> tuple[str, ...]:
        """Groups whose estimate rests on assumptions instead of observed trials."""
        return tuple(group for group, estimate in self.estimates.items() if estimate.is_assumption)

    def estimate(self, group: str) -> GroupEstimate:
        """Return the estimate of ``group`` or raise :class:`MissingEstimateError`."""
        try:
            return self.estimates[group]
        except (KeyError, TypeError):
            raise MissingEstimateError(str(group), self.groups) from None

    def expected(self, group: str) -> Decimal:
        """Expected cost in USD of one trial of ``group``."""
        return self.estimate(group).expected

    def upper(self, group: str) -> Decimal:
        """Upper (reserved) cost in USD of one trial of ``group``."""
        return self.estimate(group).upper

    def with_estimates(self, *more: GroupEstimate) -> CostModel:
        """Return a model with ``more`` added; an estimate replaces one of the same group."""
        merged = dict(self.estimates)
        for estimate in more:
            merged[estimate.group] = estimate
        return CostModel(merged)


@dataclass(frozen=True, slots=True)
class PlanLine:
    """Estimated cost of all planned trials of one group, in USD.

    ``quantile_totals`` maps each quantile level reported for the group to
    ``units`` times the per-trial quantile.  It is empty for a group costed
    from assumptions, which has no quantiles.
    """

    group: str
    units: int
    basis: EstimateBasis
    label: str
    expected_per_unit: Decimal
    upper_per_unit: Decimal
    expected_total: Decimal
    upper_total: Decimal
    quantile_totals: Mapping[Decimal, Decimal]


@dataclass(frozen=True, slots=True)
class PlanEstimate:
    """Estimated cost of a plan, in USD.

    ``expected_total`` is the sum of expected per-trial costs.  ``upper_total``
    adds up every trial at its upper value at once, which is what the scheduler
    reserves.

    ``quantile_totals`` maps a quantile level to the plan's cost *if every
    trial cost its own quantile at that level*.  It is a planning figure, not
    the quantile of the plan's total cost.  It is given for the levels that
    every group with planned trials reports, and it is empty as soon as one of
    those groups is costed from assumptions.

    ``label`` starts with ``"ASSUMPTION"`` as soon as one group is costed from
    assumptions.
    """

    lines: tuple[PlanLine, ...]
    units: int
    expected_total: Decimal
    upper_total: Decimal
    quantile_totals: Mapping[Decimal, Decimal]
    assumption_groups: tuple[str, ...]
    label: str
    warnings: tuple[str, ...]

    @property
    def contains_assumptions(self) -> bool:
        """Whether any part of this estimate rests on assumptions."""
        return bool(self.assumption_groups)


def estimate_plan(unit_counts: Mapping[str, int], cost_model: CostModel) -> PlanEstimate:
    """Estimate a plan given the number of planned trials per group.

    Raises :class:`~cascadebench.budget.errors.MissingEstimateError` if a group
    with planned trials has no estimate.
    """
    lines: list[PlanLine] = []
    warnings: list[str] = []
    for group, count in unit_counts.items():
        if type(count) is not int or count < 0:
            raise EstimateError(f"the number of trials of {group!r} must be a non-negative int")
        estimate = cost_model.estimate(group)
        lines.append(
            PlanLine(
                group=group,
                units=count,
                basis=estimate.basis,
                label=estimate.label,
                expected_per_unit=estimate.expected,
                upper_per_unit=estimate.upper,
                expected_total=canonical(exact_mul(estimate.expected, count)),
                upper_total=canonical(exact_mul(estimate.upper, count)),
                quantile_totals=MappingProxyType(
                    {
                        level: canonical(exact_mul(value, count))
                        for level, value in estimate.quantiles.items()
                    }
                ),
            )
        )
        if count:
            warnings.extend(estimate.warnings)
    # Levels that every group with planned trials reports.  A group costed from
    # assumptions reports none, so its presence empties the mapping.
    active = [line for line in lines if line.units > 0]
    shared: dict[Decimal, Decimal] = {}
    if active:
        shared = {
            level: canonical(exact_sum(line.quantile_totals[level] for line in active))
            for level in active[0].quantile_totals
            if all(level in line.quantile_totals for line in active)
        }
    assumed = tuple(line.group for line in lines if line.basis is EstimateBasis.ASSUMPTION)
    measured = len(lines) - len(assumed)
    if assumed:
        label = (
            f"{ASSUMPTION_LABEL}: {len(assumed)} of {len(lines)} group(s) are costed from "
            f"stated assumptions ({', '.join(assumed)}); {measured} from pilot data"
        )
    else:
        label = f"pilot-based estimate for {len(lines)} group(s)"
    return PlanEstimate(
        lines=tuple(lines),
        units=sum(line.units for line in lines),
        expected_total=canonical(exact_sum(line.expected_total for line in lines)),
        upper_total=canonical(exact_sum(line.upper_total for line in lines)),
        quantile_totals=MappingProxyType(shared),
        assumption_groups=assumed,
        label=label,
        warnings=tuple(dict.fromkeys(warnings)),
    )
