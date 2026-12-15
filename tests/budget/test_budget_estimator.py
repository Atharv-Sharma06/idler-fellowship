"""Cost estimates: pilot statistics, and assumption-based figures that say what they are."""

from __future__ import annotations

import math
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cascadebench.budget import (
    ASSUMPTION_LABEL,
    DEFAULT_QUANTILES,
    DEFAULT_UPPER_QUANTILE,
    AgentLoopAssumption,
    CostModel,
    CostSource,
    EstimateBasis,
    EstimateError,
    GroupEstimate,
    Ledger,
    MissingEstimateError,
    Observation,
    PriceTable,
    UnknownModelError,
    Usage,
    estimate_from_assumptions,
    estimate_from_pilot,
    estimate_from_usages,
    estimate_plan,
    observations_from_ledger,
    record_authorization,
)
from cascadebench.budget.estimator import nearest_rank_quantile, order_statistic_confidence

D = Decimal
FAST = settings(database=None, deadline=None, max_examples=150)

# The three trial shapes of docs/research/api_costs.md, section 6.1 (all of them assumptions).
SHORT = AgentLoopAssumption(
    requests=15,
    prefix_tokens=20_000,
    tool_result_tokens=900,
    output_tokens=300,
    uncached_input_tokens=50,
    cache_write_ttl="5m",
)
MEDIUM = AgentLoopAssumption(
    requests=50,
    prefix_tokens=20_000,
    tool_result_tokens=1_500,
    output_tokens=500,
    uncached_input_tokens=50,
    cache_write_ttl="5m",
)
LONG = AgentLoopAssumption(
    requests=150,
    prefix_tokens=20_000,
    tool_result_tokens=1_400,
    output_tokens=600,
    uncached_input_tokens=50,
    cache_write_ttl="5m",
)


def observations(group: str, *costs: str) -> list[Observation]:
    return [Observation(group, D(cost)) for cost in costs]


# -------------------------------------------------------------------------------- quantiles


def test_nearest_rank_quantile_known_answers() -> None:
    one_to_ten = [D(n) for n in range(1, 11)]
    assert nearest_rank_quantile(one_to_ten, D("0.9")) == 9
    assert nearest_rank_quantile(one_to_ten, D("0.95")) == 10
    assert nearest_rank_quantile(one_to_ten, D("0.5")) == 5
    assert nearest_rank_quantile(one_to_ten, D("0.05")) == 1
    assert nearest_rank_quantile(one_to_ten, D("0.91")) == 10
    assert nearest_rank_quantile(one_to_ten, D("1")) == 10
    assert nearest_rank_quantile([D("2.5")], D("0.9")) == D("2.5")
    assert nearest_rank_quantile([D(1), D(2), D(3)], D("0.9")) == 3
    one_to_twenty = [D(n) for n in range(1, 21)]
    assert nearest_rank_quantile(one_to_twenty, D("0.95")) == 19
    assert nearest_rank_quantile(one_to_twenty, D("0.9")) == 18


def test_the_rank_is_computed_exactly_not_in_binary_floating_point() -> None:
    # In binary floating point 0.55 * 100 is 55.00000000000001, whose ceiling is 56.
    assert math.ceil(0.55 * 100) == 56
    one_to_hundred = [D(n) for n in range(1, 101)]
    assert nearest_rank_quantile(one_to_hundred, D("0.55")) == 55


@pytest.mark.parametrize("level", [D("0"), D("-0.1"), D("1.01"), D("NaN"), 0.9, "0.9", None, True])
def test_quantile_levels_must_be_decimals_in_range(level: object) -> None:
    with pytest.raises(EstimateError):
        nearest_rank_quantile([D(1), D(2)], level)  # type: ignore[arg-type]
    with pytest.raises(EstimateError):
        estimate_from_pilot(observations("g", "1", "2"), upper_quantile=level)  # type: ignore[arg-type]


def test_quantile_of_nothing_is_an_error() -> None:
    with pytest.raises(EstimateError, match="no observations"):
        nearest_rank_quantile([], D("0.9"))


def direct_confidence(count: int, rank: int, level: Fraction) -> Fraction:
    return sum(
        (
            math.comb(count, successes) * level**successes * (1 - level) ** (count - successes)
            for successes in range(rank)
        ),
        Fraction(0),
    )


def test_order_statistic_confidence_known_answers() -> None:
    # The largest of 3 trials is at least the true 0.9 quantile with probability 1 - 0.9^3.
    assert order_statistic_confidence(3, 3, D("0.9")) == Fraction(271, 1000)
    assert order_statistic_confidence(1, 1, D("0.9")) == Fraction(1, 10)
    assert order_statistic_confidence(22, 22, D("0.9")) == 1 - Fraction(9, 10) ** 22
    # 22 is the smallest pilot whose maximum covers the 0.9 quantile with 90 percent confidence.
    assert order_statistic_confidence(21, 21, D("0.9")) < Fraction(9, 10)
    assert order_statistic_confidence(22, 22, D("0.9")) > Fraction(9, 10)
    # P(Binomial(10, 0.9) <= 8) = 1 - 10 * 0.9^9 * 0.1 - 0.9^10
    assert order_statistic_confidence(10, 9, D("0.9")) == (
        1 - 10 * Fraction(9, 10) ** 9 * Fraction(1, 10) - Fraction(9, 10) ** 10
    )
    assert order_statistic_confidence(5, 5, D("1")) == 0
    assert order_statistic_confidence(4, 1, D("0.5")) == Fraction(1, 16)


def test_order_statistic_confidence_matches_the_binomial_sum() -> None:
    for count in range(1, 13):
        for rank in range(1, count + 1):
            for level in (D("0.5"), D("0.9"), D("0.95"), D("0.99"), D("0.123")):
                assert order_statistic_confidence(count, rank, level) == direct_confidence(
                    count, rank, Fraction(level)
                )


@pytest.mark.parametrize(("count", "rank"), [(0, 1), (3, 0), (3, 4), (True, 1), (3, 2.0)])
def test_order_statistic_confidence_rejects_bad_ranks(count: object, rank: object) -> None:
    with pytest.raises(EstimateError):
        order_statistic_confidence(count, rank, D("0.9"))  # type: ignore[arg-type]


# ------------------------------------------------------------------------------ pilot data


def test_pilot_estimates_by_group() -> None:
    pilot = [
        *observations("claude-opus-5-5", "1.00", "2.00", "1.50"),
        *observations("claude-haiku-5-5", "0.02", "0.01"),
    ]
    estimates = estimate_from_pilot(pilot)
    assert list(estimates) == ["claude-opus-5-5", "claude-haiku-5-5"]

    opus = estimates["claude-opus-5-5"]
    assert opus.basis is EstimateBasis.PILOT
    assert not opus.is_assumption
    assert opus.label == "pilot: 3 observed trial(s)"
    assert opus.n_observations == 3
    assert opus.expected == D("1.5")
    assert (opus.minimum, opus.maximum) == (D("1"), D("2"))
    assert opus.upper_quantile == DEFAULT_UPPER_QUANTILE == D("0.9")
    assert opus.upper == D("2")
    assert opus.upper_confidence == D("0.271")
    assert dict(opus.quantiles) == {D("0.5"): D("1.5"), D("0.9"): D("2"), D("0.95"): D("2")}
    assert tuple(opus.quantiles) == DEFAULT_QUANTILES
    assert opus.assumptions == ()
    assert len(opus.warnings) == 1
    assert "largest of only 3 observation(s)" in opus.warnings[0]
    assert "1 new trial in 4" in opus.warnings[0]

    haiku = estimates["claude-haiku-5-5"]
    assert haiku.expected == D("0.015")
    assert haiku.upper == D("0.02")
    assert haiku.upper_confidence == D("0.19")  # 1 - 0.9^2


def test_pilot_estimates_can_be_grouped_by_condition() -> None:
    pilot = [
        *observations("opus/effort-medium", "0.80", "0.90"),
        *observations("opus/effort-high", "1.30", "1.50"),
    ]
    estimates = estimate_from_pilot(pilot, upper_quantile=D("0.5"), quantiles=())
    assert set(estimates) == {"opus/effort-medium", "opus/effort-high"}
    high = estimates["opus/effort-high"]
    # 0.5 quantile of two values is the first; the mean (1.40) is larger and is used instead.
    assert high.quantiles == {D("0.5"): D("1.3")}
    assert high.expected == D("1.4")
    assert high.upper == D("1.4")
    assert any("mean" in warning for warning in high.warnings)


def test_a_large_pilot_resolves_the_quantile_without_a_warning() -> None:
    pilot = observations("g", *[str(n) for n in range(1, 21)])
    estimate = estimate_from_pilot(pilot)["g"]
    assert estimate.expected == D("10.5")
    assert estimate.upper == D("18")  # observation number ceil(0.9 * 20)
    # P(Binomial(20, 0.9) <= 17) = 0.32307..., rounded down
    assert estimate.upper_confidence == D("0.323")
    assert estimate.quantiles[D("0.95")] == D("19")
    assert estimate.warnings == ()


def test_the_mean_is_rounded_up_to_a_millionth() -> None:
    estimate = estimate_from_pilot(observations("g", "1", "1", "2"))["g"]
    assert estimate.expected == D("1.333334")
    exact = estimate_from_pilot(observations("g", "0.10", "0.20", "0.30"))["g"]
    assert exact.expected == D("0.2")


def test_a_dominant_trial_cannot_push_the_reserve_below_the_mean() -> None:
    pilot = observations("g", *(["1"] * 9), "1000")
    estimate = estimate_from_pilot(pilot)["g"]
    assert estimate.quantiles[D("0.9")] == D("1")  # nine of ten trials cost 1
    assert estimate.expected == D("100.9")
    assert estimate.upper == D("100.9")
    assert estimate.maximum == D("1000")
    assert any(
        "mean (100.9) exceeds the 0.9 quantile (1)" in warning for warning in estimate.warnings
    )


def test_a_single_observation_is_reported_for_what_it_is() -> None:
    estimate = estimate_from_pilot(observations("g", "3.75"))["g"]
    assert (estimate.expected, estimate.upper, estimate.n_observations) == (D("3.75"), D("3.75"), 1)
    assert estimate.upper_confidence == D("0.1")
    assert "largest of only 1 observation(s)" in estimate.warnings[0]
    assert "1 new trial in 2" in estimate.warnings[0]


def test_no_observations_means_no_estimate_not_a_zero() -> None:
    assert estimate_from_pilot([]) == {}
    model = CostModel(estimate_from_pilot(observations("seen", "1")))
    with pytest.raises(MissingEstimateError) as caught:
        model.upper("unseen")
    assert caught.value.group == "unseen"
    assert caught.value.known == ("seen",)
    assert "not costed at zero" in str(caught.value)
    with pytest.raises(MissingEstimateError):
        model.expected("unseen")
    with pytest.raises(MissingEstimateError):
        estimate_plan({"seen": 1, "unseen": 0}, model)


@pytest.mark.parametrize(
    "make",
    [
        lambda: Observation("g", 1.5),  # type: ignore[arg-type]
        lambda: Observation("g", D("-0.01")),
        lambda: Observation("g", D("NaN")),
        lambda: Observation("", D("1")),
        lambda: Observation(None, D("1")),  # type: ignore[arg-type]
        lambda: estimate_from_pilot([("g", D("1"))]),  # type: ignore[list-item]
    ],
)
def test_observations_are_validated(make: object) -> None:
    with pytest.raises(EstimateError):
        make()  # type: ignore[operator]


costs = st.integers(min_value=0, max_value=5_000_000).map(lambda micro: D(micro) / 1_000_000)


@FAST
@given(
    st.lists(costs, min_size=1, max_size=40),
    st.sampled_from([D("0.5"), D("0.75"), D("0.9"), D("0.95"), D("0.99"), D("1")]),
)
def test_pilot_statistics_are_ordered_and_bounded(values: list[Decimal], level: Decimal) -> None:
    estimate = estimate_from_pilot(
        [Observation("g", value) for value in values], upper_quantile=level
    )["g"]
    assert estimate.minimum == min(values)
    assert estimate.maximum == max(values)
    assert estimate.n_observations == len(values)
    # The mean lies within the data (up to its upward rounding).
    assert estimate.minimum <= estimate.expected <= estimate.maximum + D("0.000001")
    assert Fraction(estimate.expected) >= Fraction(sum(values, D(0))) / len(values)
    assert Fraction(estimate.expected) - Fraction(sum(values, D(0))) / len(values) < Fraction(
        1, 10**6
    )
    # Quantiles are observed values, non-decreasing in the level.
    levels = sorted(estimate.quantiles)
    picked = [estimate.quantiles[item] for item in levels]
    assert all(value in values for value in picked)
    assert picked == sorted(picked)
    # The reserve is never below the mean nor below the requested quantile.
    assert estimate.upper >= estimate.expected
    assert estimate.upper >= estimate.quantiles[level]
    assert estimate.upper_confidence is not None
    assert 0 <= estimate.upper_confidence <= 1
    # At least that share of the pilot itself is at or below the quantile.
    at_or_below = sum(1 for value in values if value <= estimate.quantiles[level])
    assert Fraction(at_or_below, len(values)) >= Fraction(level)


# ------------------------------------------------------------------- stated assumptions


@pytest.mark.parametrize(
    ("shape", "totals"),
    [
        (SHORT, Usage(750, 4_500, 389_200, 36_800)),
        (MEDIUM, Usage(2_500, 25_000, 3_332_000, 118_000)),
        (LONG, Usage(7_500, 90_000, 25_032_000, 318_000)),
    ],
)
def test_agent_loop_token_totals_match_the_research_document(
    shape: AgentLoopAssumption, totals: Usage
) -> None:
    usages = shape.request_usages()
    assert len(usages) == shape.requests
    assert Usage.total(usages) == totals
    # Closed form from the research document.
    count, prefix = shape.requests, shape.prefix_tokens
    appended = shape.tool_result_tokens + shape.output_tokens
    assert (
        totals.cache_read_tokens == (count - 1) * prefix + appended * (count - 1) * (count - 2) // 2
    )
    assert totals.cache_write_5m_tokens == prefix + (count - 1) * appended
    assert totals.output_tokens == count * shape.output_tokens
    # The first request writes the prefix and reads nothing.
    assert usages[0] == Usage(50, shape.output_tokens, 0, prefix, 0)
    assert usages[1].cache_read_tokens == prefix
    assert usages[1].cache_write_5m_tokens == appended


@pytest.mark.parametrize(
    ("model", "short", "medium", "long"),
    [
        # Hand check of the medium Sonnet trial: 2,500 x 2 + 25,000 x 10 + 3,332,000 x 0.10
        # + 118,000 x 2.50 = 883,200 millionths. The others follow the same arithmetic and
        # equal the per-trial costs printed in the research document (section 6.2) once
        # rounded to four decimals.
        ("claude-sonnet-5-5", "0.17742", "0.8832", "4.2132"),
        ("claude-opus-5-5", "0.35484", "1.7664", "8.4264"),
        ("claude-fable-5-2", "0.63184", "2.8664", "11.8464"),
        # Haiku 5.5 pays its higher price list on every request whose prompt exceeds 100,000
        # tokens: none in the short trial, 10 of 50 in the medium one, 110 of 150 in the long.
        # Medium by hand: 60,820 millionths at base rates plus 4 x 15,750 for those 10 requests.
        ("claude-haiku-5-5", "0.010817", "0.12382", "1.49082"),
    ],
)
def test_assumed_trial_costs_reproduce_the_worked_example(
    price_table: PriceTable, model: str, short: str, medium: str, long: str
) -> None:
    for shape, expected in ((SHORT, short), (MEDIUM, medium), (LONG, long)):
        assert price_table.requests_cost(model, shape.request_usages()) == D(expected)


def test_haiku_requests_over_the_threshold_are_counted_as_in_the_research_document() -> None:
    over = [
        sum(1 for usage in shape.request_usages() if usage.prompt_tokens > 100_000)
        for shape in (SHORT, MEDIUM, LONG)
    ]
    assert over == [0, 10, 110]


def test_one_hour_cache_writes_cost_more(price_table: PriceTable) -> None:
    one_hour = AgentLoopAssumption(
        requests=50,
        prefix_tokens=20_000,
        tool_result_tokens=1_500,
        output_tokens=500,
        uncached_input_tokens=50,
        cache_write_ttl="1h",
    )
    usages = one_hour.request_usages()
    assert Usage.total(usages) == Usage(2_500, 25_000, 3_332_000, 0, 118_000)
    # 118,000 written tokens at 8 instead of 5 per million on Opus 5.5: + 354,000 millionths.
    assert price_table.requests_cost("claude-opus-5-5", usages) == D("2.1204")
    assert price_table.requests_cost("claude-sonnet-5-5", usages) == D("1.0602")
    assert price_table.requests_cost("claude-fable-5-2", usages) == D("3.5744")


def test_an_assumption_based_estimate_is_labelled_as_one(price_table: PriceTable) -> None:
    estimate = estimate_from_assumptions(
        price_table, group="opus", model="claude-opus-5-5", typical=MEDIUM, pessimistic=LONG
    )
    assert estimate.basis is EstimateBasis.ASSUMPTION
    assert estimate.is_assumption
    assert estimate.label.startswith(ASSUMPTION_LABEL)
    assert estimate.label.startswith("ASSUMPTION (not measured)")
    assert estimate.expected == D("1.7664")
    assert estimate.upper == D("8.4264")
    # Nothing here was observed, and the output says so.
    assert estimate.n_observations == 0
    assert estimate.upper_quantile is None
    assert estimate.upper_confidence is None
    assert estimate.minimum is None
    assert estimate.maximum is None
    assert estimate.quantiles == {}

    text = " | ".join(estimate.assumptions)
    assert "not from observed trials" in text
    assert "claude-opus-5-5" in text
    assert str(price_table.as_of) in text  # the date of the price table
    assert "typical trial: 50 model requests" in text
    assert "pessimistic trial: 150 model requests" in text
    assert "fixed prefix of 20000 tokens" in text
    assert "1500 tool-result tokens" in text
    assert "500 output tokens" in text
    assert "cache writes at the 5m rate" in text
    assert "no cache miss" in text
    assert (
        "not included in the figures: web_search, fast_mode, batch_api, us_only_inference" in text
    )


def test_assumption_based_estimates_use_the_alias_and_the_tier(price_table: PriceTable) -> None:
    estimate = estimate_from_assumptions(
        price_table,
        group="cheap",
        model="anthropic/claude-haiku-5-5",
        typical=SHORT,
        pessimistic=MEDIUM,
    )
    assert (estimate.expected, estimate.upper) == (D("0.010817"), D("0.12382"))
    assert "claude-haiku-5-5" in estimate.label


def test_assumptions_must_be_stated_and_consistent(price_table: PriceTable) -> None:
    with pytest.raises(EstimateError, match="cheaper than the typical"):
        estimate_from_assumptions(
            price_table, group="g", model="claude-opus-5-5", typical=LONG, pessimistic=SHORT
        )
    with pytest.raises(UnknownModelError):
        estimate_from_assumptions(
            price_table, group="g", model="no-such-model", typical=SHORT, pessimistic=LONG
        )
    with pytest.raises(EstimateError, match="AgentLoopAssumption"):
        estimate_from_assumptions(
            price_table,
            group="g",
            model="claude-opus-5-5",
            typical=SHORT,
            pessimistic=None,  # type: ignore[arg-type]
        )
    one = [Usage(1_000, 500)]
    for bad in ([], [""], ["ok", " "], ["ok", 3]):
        with pytest.raises(EstimateError, match="assumptions"):
            estimate_from_usages(
                price_table,
                group="g",
                model="claude-opus-5-5",
                typical=one,
                pessimistic=one,
                assumptions=bad,  # type: ignore[arg-type]
            )
    with pytest.raises(EstimateError, match="at least one request"):
        estimate_from_usages(
            price_table,
            group="g",
            model="claude-opus-5-5",
            typical=[],
            pessimistic=one,
            assumptions=["stated"],
        )


def test_explicit_token_counts_can_be_stated_directly(price_table: PriceTable) -> None:
    typical = [Usage(10_000, 15_000, 40_000)]  # the pricing page example: 0.348 on Opus 5.5
    pessimistic = [Usage(10_000, 15_000, 40_000), Usage(10_000, 15_000, 40_000)]
    estimate = estimate_from_usages(
        price_table,
        group="judge",
        model="claude-opus-5-5",
        typical=typical,
        pessimistic=pessimistic,
        assumptions=["one judging request per trial, two if the first answer is unparseable"],
    )
    assert (estimate.expected, estimate.upper) == (D("0.348"), D("0.696"))
    assert estimate.is_assumption
    assert "one judging request per trial" in " ".join(estimate.assumptions)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"requests": 0},
        {"requests": 2.0},
        {"prefix_tokens": -1},
        {"tool_result_tokens": 1.5},
        {"output_tokens": True},
        {"uncached_input_tokens": "50"},
        {"cache_write_ttl": "24h"},
    ],
)
def test_agent_loop_assumption_fields_are_validated(kwargs: dict[str, object]) -> None:
    arguments: dict[str, object] = {
        "requests": 5,
        "prefix_tokens": 100,
        "tool_result_tokens": 10,
        "output_tokens": 10,
        "uncached_input_tokens": 1,
        "cache_write_ttl": "5m",
    }
    arguments.update(kwargs)
    with pytest.raises(EstimateError):
        AgentLoopAssumption(**arguments)  # type: ignore[arg-type]


def test_every_field_of_an_agent_loop_assumption_must_be_stated() -> None:
    with pytest.raises(TypeError):
        AgentLoopAssumption(requests=5, prefix_tokens=100)  # type: ignore[call-arg]


def test_a_hand_made_estimate_cannot_hide_that_it_is_an_assumption() -> None:
    with pytest.raises(EstimateError, match="must state its assumptions"):
        GroupEstimate(
            group="g",
            basis=EstimateBasis.ASSUMPTION,
            label=f"{ASSUMPTION_LABEL}: guess",
            expected=D("1"),
            upper=D("2"),
        )
    with pytest.raises(EstimateError, match="must start with"):
        GroupEstimate(
            group="g",
            basis=EstimateBasis.ASSUMPTION,
            label="our estimate",
            expected=D("1"),
            upper=D("2"),
            assumptions=("a guess",),
        )
    with pytest.raises(EstimateError, match="at least one observation"):
        GroupEstimate(
            group="g", basis=EstimateBasis.PILOT, label="pilot", expected=D("1"), upper=D("2")
        )
    with pytest.raises(EstimateError, match="below its expected cost"):
        GroupEstimate(
            group="g",
            basis=EstimateBasis.PILOT,
            label="pilot",
            expected=D("2"),
            upper=D("1"),
            n_observations=3,
        )
    with pytest.raises(EstimateError):
        GroupEstimate(
            group="g",
            basis=EstimateBasis.PILOT,
            label="pilot",
            expected=1.0,
            upper=D("2"),  # type: ignore[arg-type]
            n_observations=3,
        )
    with pytest.raises(EstimateError, match="basis"):
        GroupEstimate(group="g", basis="hunch", label="x", expected=D("1"), upper=D("2"))  # type: ignore[arg-type]


# -------------------------------------------------------------------------- plan estimates


def test_plan_estimate_from_pilot_data() -> None:
    model = CostModel(
        estimate_from_pilot(
            [
                *observations("claude-opus-5-5", "1.00", "2.00", "1.50"),
                *observations("claude-haiku-5-5", "0.02", "0.01"),
            ]
        )
    )
    plan = estimate_plan({"claude-opus-5-5": 30, "claude-haiku-5-5": 30}, model)
    assert plan.units == 60
    # expected: 30 x 1.50 + 30 x 0.015 = 45.45; upper: 30 x 2.00 + 30 x 0.02 = 60.60
    assert plan.expected_total == D("45.45")
    assert plan.upper_total == D("60.6")
    assert not plan.contains_assumptions
    assert plan.assumption_groups == ()
    assert plan.label == "pilot-based estimate for 2 group(s)"
    opus_line = plan.lines[0]
    assert (opus_line.group, opus_line.units, opus_line.basis) == (
        "claude-opus-5-5",
        30,
        EstimateBasis.PILOT,
    )
    assert (opus_line.expected_per_unit, opus_line.upper_per_unit) == (D("1.5"), D("2"))
    assert (opus_line.expected_total, opus_line.upper_total) == (D("45"), D("60"))
    assert len(plan.warnings) == 2  # both groups rest on a very small pilot
    assert isinstance(plan.expected_total, Decimal)
    # The plan at each reported quantile: every trial at its own quantile of that level.
    # opus quantiles are 1.50 / 2.00 / 2.00, haiku 0.01 / 0.02 / 0.02, 30 trials each.
    assert dict(opus_line.quantile_totals) == {
        D("0.5"): D("45"),
        D("0.9"): D("60"),
        D("0.95"): D("60"),
    }
    assert dict(plan.quantile_totals) == {
        D("0.5"): D("45.3"),
        D("0.9"): D("60.6"),
        D("0.95"): D("60.6"),
    }


def test_plan_quantile_totals_cover_only_levels_every_group_reports() -> None:
    narrow = estimate_from_pilot(observations("a", "1", "2", "3", "4"), quantiles=(D("0.5"),))
    wide = estimate_from_pilot(observations("b", "10", "20"))
    model = CostModel({**narrow, **wide})
    assert tuple(narrow["a"].quantiles) == (D("0.5"), D("0.9"))
    plan = estimate_plan({"a": 2, "b": 3}, model)
    # a: 0.5 -> 2, 0.9 -> 4;  b: 0.5 -> 10, 0.9 -> 20, 0.95 -> 20
    assert dict(plan.quantile_totals) == {D("0.5"): D("34"), D("0.9"): D("68")}
    # A group without planned trials does not restrict the levels.
    only_b = estimate_plan({"a": 0, "b": 3}, model)
    assert dict(only_b.quantile_totals) == {
        D("0.5"): D("30"),
        D("0.9"): D("60"),
        D("0.95"): D("60"),
    }


def test_a_plan_that_mixes_in_assumptions_is_labelled_as_an_assumption(
    price_table: PriceTable,
) -> None:
    measured = CostModel(
        estimate_from_pilot(observations("claude-opus-5-5", "1.00", "2.00", "1.50"))
    )
    assumed = estimate_from_assumptions(
        price_table,
        group="claude-fable-5-2",
        model="claude-fable-5-2",
        typical=MEDIUM,
        pessimistic=LONG,
    )
    model = measured.with_estimates(assumed)
    assert model.groups == ("claude-opus-5-5", "claude-fable-5-2")
    assert model.assumption_groups == ("claude-fable-5-2",)
    assert measured.assumption_groups == ()  # the original model is unchanged

    plan = estimate_plan({"claude-opus-5-5": 10, "claude-fable-5-2": 10}, model)
    assert plan.contains_assumptions
    assert plan.assumption_groups == ("claude-fable-5-2",)
    assert plan.label.startswith("ASSUMPTION (not measured)")
    assert "claude-fable-5-2" in plan.label
    assert "1 of 2 group(s)" in plan.label
    # expected: 10 x 1.50 + 10 x 2.8664; upper: 10 x 2.00 + 10 x 11.8464
    assert plan.expected_total == D("43.664")
    assert plan.upper_total == D("138.464")
    assert plan.lines[1].label.startswith("ASSUMPTION (not measured)")
    # An assumed group has no quantiles, so the plan as a whole reports none.
    assert dict(plan.lines[1].quantile_totals) == {}
    assert dict(plan.quantile_totals) == {}


def test_plan_counts_are_validated() -> None:
    model = CostModel(estimate_from_pilot(observations("g", "1")))
    for bad in (-1, 1.5, True, "3"):
        with pytest.raises(EstimateError, match="number of trials"):
            estimate_plan({"g": bad}, model)  # type: ignore[dict-item]
    empty = estimate_plan({}, model)
    assert (empty.units, empty.expected_total, empty.upper_total) == (0, 0, 0)
    zero = estimate_plan({"g": 0}, model)
    assert zero.expected_total == 0
    assert zero.warnings == ()  # no trials planned for the group, so nothing to warn about
    assert dict(empty.quantile_totals) == {}
    assert dict(zero.quantile_totals) == {}


def test_cost_model_checks_its_keys() -> None:
    estimate = estimate_from_pilot(observations("g", "1"))["g"]
    with pytest.raises(EstimateError, match="holds the estimate of group"):
        CostModel({"other": estimate})
    with pytest.raises(EstimateError, match="not a GroupEstimate"):
        CostModel({"g": D("1")})  # type: ignore[dict-item]
    model = CostModel({"g": estimate})
    assert model.estimate("g") is estimate
    with pytest.raises(TypeError):
        model.estimates["h"] = estimate  # type: ignore[index]


# ------------------------------------------------------------- pilot data from the ledger


def pilot_ledger(tmp_path: Path) -> Ledger:
    ledger = Ledger(tmp_path / "pilot" / "ledger.jsonl")
    ledger.grant(amount=D("200"), source="test credit", ref="grant-1")
    record_authorization(
        ledger, experiment="pilot", limit=D("50"), approved_by="tester", instruction="unit test"
    )
    return ledger


def record(ledger: Ledger, unit: str, model: str, amount: str, source: CostSource) -> None:
    ledger.record_spend(
        experiment="pilot",
        unit=unit,
        amount=D(amount),
        model=model,
        source=source,
        source_ref=f"jobs/pilot/{unit}/{model}",
    )


def test_pilot_observations_are_read_back_from_the_ledger(tmp_path: Path) -> None:
    ledger = pilot_ledger(tmp_path)
    estimate = CostSource.CLAUDE_CODE_ESTIMATE
    record(ledger, "t1/opus", "claude-opus-5-5", "1.00", estimate)
    record(ledger, "t2/opus", "claude-opus-5-5", "1.40", estimate)
    # This trial fell back to another model part of the way: two spends, one trial.
    record(ledger, "t2/opus", "claude-opus-5", "0.60", estimate)
    record(ledger, "t1/haiku", "claude-haiku-5-5", "0.02", estimate)
    record(ledger, "not-part-of-the-pilot", "claude-opus-5-5", "9.99", estimate)
    ledger.adjust(amount=D("0.05"), reason="console", evidence="test", experiment="pilot")

    groups = {"t1/opus": "opus", "t2/opus": "opus", "t1/haiku": "haiku"}
    observed = observations_from_ledger(ledger.entries(), experiment="pilot", groups=groups)
    assert observed == [
        Observation("opus", D("1")),
        Observation("opus", D("2")),  # 1.40 + 0.60
        Observation("haiku", D("0.02")),
    ]
    estimates = estimate_from_pilot(observed)
    assert estimates["opus"].expected == D("1.5")
    assert estimates["opus"].n_observations == 2
    # Another experiment sees none of these.
    with pytest.raises(EstimateError, match="no spend is recorded"):
        observations_from_ledger(ledger.entries(), experiment="main", groups=groups)
    assert observations_from_ledger(ledger.entries(), experiment="pilot", groups={}) == []


def test_a_missing_or_assumed_cost_is_never_used_as_an_observation(tmp_path: Path) -> None:
    ledger = pilot_ledger(tmp_path)
    record(ledger, "t1/opus", "claude-opus-5-5", "1.00", CostSource.CLAUDE_CODE_ESTIMATE)
    with pytest.raises(EstimateError, match=r"no spend is recorded for unit\(s\) \['t2/opus'\]"):
        observations_from_ledger(
            ledger.entries(), experiment="pilot", groups={"t1/opus": "opus", "t2/opus": "opus"}
        )
    # A trial that crashed was booked at its full reservation: that is not what it cost.
    record(ledger, "t2/opus", "claude-opus-5-5", "5.00", CostSource.ASSUMED_WORST_CASE)
    with pytest.raises(EstimateError, match="assumed worst-case amount"):
        observations_from_ledger(
            ledger.entries(), experiment="pilot", groups={"t1/opus": "opus", "t2/opus": "opus"}
        )
    # Left out explicitly, the rest of the pilot is usable.
    assert observations_from_ledger(
        ledger.entries(), experiment="pilot", groups={"t1/opus": "opus"}
    ) == [Observation("opus", D("1"))]
