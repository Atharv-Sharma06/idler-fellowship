"""Price table and cost arithmetic.

Known answers are worked by hand in the comments, from the prices in
``configs/pricing.toml`` (USD per million tokens).  Several of them are also
published figures: the pricing page's worked example, the cost-optimization
page's cache figures and the Claude Code documentation's ``/usage`` example, all
quoted in ``docs/research/api_costs.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cascadebench.budget import (
    BudgetError,
    CostBounds,
    PriceTable,
    PriceTableError,
    StalePriceTableError,
    TierAmbiguityError,
    UnknownModelError,
    Usage,
    default_pricing_path,
    load_price_table,
)
from cascadebench.budget.pricing import RATE_NAMES

D = Decimal
FAST = settings(database=None, deadline=None, max_examples=200)
REPO_ROOT = Path(__file__).resolve().parents[2]

CURRENT_MODELS = ("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")

# (input, output, cache_write_5m, cache_write_1h, cache_read), as in the researcher's report.
EXPECTED_RATES = {
    "claude-fable-5-2": ("8", "40", "10", "16", "0.20"),
    "claude-opus-5-5": ("4", "20", "5", "8", "0.20"),
    "claude-sonnet-5-5": ("2", "10", "2.50", "4", "0.10"),
    "claude-haiku-5-5": ("0.10", "0.50", "0.125", "0.20", "0.01"),
    "claude-mythos-5-2": ("8", "40", "10", "16", "0.20"),
    "claude-fable-5-1": ("10", "50", "12.50", "20", "0.25"),
    "claude-mythos-5-1": ("10", "50", "12.50", "20", "0.25"),
    "claude-fable-5": ("10", "50", "12.50", "20", "1"),
    "claude-mythos-5": ("10", "50", "12.50", "20", "1"),
    "claude-opus-5": ("5", "25", "6.25", "10", "0.50"),
    "claude-opus-4-8": ("5", "25", "6.25", "10", "0.50"),
    "claude-opus-4-7": ("5", "25", "6.25", "10", "0.50"),
    "claude-opus-4-6": ("5", "25", "6.25", "10", "0.50"),
    "claude-opus-4-5": ("5", "25", "6.25", "10", "0.50"),
    "claude-sonnet-5": ("2", "10", "2.50", "4", "0.20"),
    "claude-sonnet-4-6": ("3", "15", "3.75", "6", "0.30"),
    "claude-haiku-4-5": ("1", "5", "1.25", "2", "0.10"),
}
HAIKU_LONG_RATES = ("0.50", "2.50", "0.625", "1", "0.05")


# ----------------------------------------------------------------------- the shipped file


def test_default_pricing_path_is_the_repository_file() -> None:
    assert default_pricing_path() == REPO_ROOT / "configs" / "pricing.toml"
    assert default_pricing_path().is_file()


def test_file_records_provenance(price_table: PriceTable) -> None:
    # first read 2026-12-05; re-read on the live page on the day of a run (PILOT_RUNBOOK 0.4)
    assert price_table.as_of >= date(2026, 12, 5)
    assert price_table.currency == "USD"
    assert price_table.unit == "usd_per_million_tokens"
    assert price_table.source == "https://platform.claude.com/docs/en/about-claude/pricing"
    assert "docs/research/api_costs.md" in price_table.evidence
    assert price_table.schema_version == 1


def test_file_lists_exactly_the_researched_models(price_table: PriceTable) -> None:
    assert set(price_table.model_ids) == set(EXPECTED_RATES)
    assert price_table.model_ids[:4] == CURRENT_MODELS


@pytest.mark.parametrize("model", sorted(EXPECTED_RATES))
def test_every_rate_matches_the_researched_value(price_table: PriceTable, model: str) -> None:
    card = price_table.price(model).rates
    actual = tuple(getattr(card, name).usd_per_mtok for name in RATE_NAMES)
    assert actual == tuple(D(text) for text in EXPECTED_RATES[model])
    assert all(isinstance(value, Decimal) for value in actual)


def test_every_number_in_the_file_is_flagged_and_verified_live(price_table: PriceTable) -> None:
    for model in price_table.model_ids:
        price = price_table.price(model)
        for name in RATE_NAMES:
            assert getattr(price.rates, name).verified_live is True
        assert price.all_verified_live
    assert price_table.unverified() == ()


def test_haiku_5_5_carries_the_prompt_length_tier(price_table: PriceTable) -> None:
    tier = price_table.price("claude-haiku-5-5").long_prompt
    assert tier is not None
    assert tier.prompt_tokens_over == 100_000
    assert tier.threshold_verified_live is True
    actual = tuple(getattr(tier.rates, name).usd_per_mtok for name in RATE_NAMES)
    assert actual == tuple(D(text) for text in HAIKU_LONG_RATES)
    assert "100,000" in tier.rule
    others = [m for m in price_table.model_ids if m != "claude-haiku-5-5"]
    assert all(price_table.price(m).long_prompt is None for m in others)


def test_charges_that_are_not_computed_are_listed(price_table: PriceTable) -> None:
    names = {charge.name for charge in price_table.unmodelled}
    assert names == {"web_search", "fast_mode", "batch_api", "us_only_inference"}
    assert all(charge.detail for charge in price_table.unmodelled)


def test_aliases_resolve_to_the_same_prices(price_table: PriceTable) -> None:
    for model in price_table.model_ids:
        assert price_table.price(f"anthropic/{model}") is price_table.price(model)
    assert price_table.price("claude-opus-4-5-20251101").model_id == "claude-opus-4-5"
    assert price_table.price("claude-haiku-4-5-20251001").model_id == "claude-haiku-4-5"
    assert price_table.has_model("anthropic/claude-opus-5-5")
    assert not price_table.has_model("claude-opus-9")


# ----------------------------------------------------------------- exact known answers


@pytest.mark.parametrize(
    ("model", "usage", "expected"),
    [
        # Pricing page example: 10,000 uncached x 4 + 40,000 read x 0.20 + 15,000 out x 20
        # = 40,000 + 8,000 + 300,000 = 348,000 millionths.
        ("claude-opus-5-5", Usage(10_000, 15_000, 40_000), "0.348"),
        # Cost-optimization page: writing 100,000 tokens with the 1-hour lifetime on Opus 5.5
        # is 100,000 x 8 = 0.80; reading them is 100,000 x 0.20 = 0.02.
        ("claude-opus-5-5", Usage(cache_write_1h_tokens=100_000), "0.80"),
        ("claude-opus-5-5", Usage(cache_read_tokens=100_000), "0.02"),
        ("claude-opus-5-5", Usage(cache_write_5m_tokens=100_000), "0.50"),
        # Claude Code docs example at Sonnet 4.6 prices: 1,200 x 3 + 5,300 x 15 + 940,000 x 0.30
        # + 50,000 x 3.75 = 3,600 + 79,500 + 282,000 + 187,500 = 552,600 millionths.
        ("claude-sonnet-4-6", Usage(1_200, 5_300, 940_000, 50_000), "0.5526"),
        # Prompt-caching page example at Sonnet 5.5 prices: 2,048 x 2 + 503 x 10 + 1,800 x 0.10
        # + 148 x 2.50 + 100 x 4 = 4,096 + 5,030 + 180 + 370 + 400 = 10,076 millionths.
        ("claude-sonnet-5-5", Usage(2_048, 503, 1_800, 148, 100), "0.010076"),
        # One token of each kind on Fable 5.2: 8 + 40 + 0.20 + 10 + 16 = 74.2 millionths.
        ("claude-fable-5-2", Usage(1, 1, 1, 1, 1), "0.0000742"),
        # A single cache-read token on Haiku 5.5: 0.01 millionths of a dollar.
        ("claude-haiku-5-5", Usage(cache_read_tokens=1), "0.00000001"),
        # Scenario M totals of the research doc (2,500 / 25,000 / 3,332,000 / 118,000):
        # Sonnet 5.5: 5,000 + 250,000 + 333,200 + 295,000 = 883,200 millionths.
        ("claude-sonnet-5-5", Usage(2_500, 25_000, 3_332_000, 118_000), "0.8832"),
        # Opus 5.5: 10,000 + 500,000 + 666,400 + 590,000 = 1,766,400.
        ("claude-opus-5-5", Usage(2_500, 25_000, 3_332_000, 118_000), "1.7664"),
        # Fable 5.2: 20,000 + 1,000,000 + 666,400 + 1,180,000 = 2,866,400.
        ("claude-fable-5-2", Usage(2_500, 25_000, 3_332_000, 118_000), "2.8664"),
        ("claude-fable-5-2", Usage(), "0"),
    ],
)
def test_known_answer_costs(
    price_table: PriceTable, model: str, usage: Usage, expected: str
) -> None:
    cost = price_table.request_cost(model, usage)
    assert isinstance(cost, Decimal)
    assert cost == D(expected)
    # Without a tier the same usage read as a sum over requests costs the same.
    assert price_table.aggregate_cost(model, usage) == D(expected)


@pytest.mark.parametrize("model", sorted(EXPECTED_RATES))
def test_one_million_tokens_of_each_kind_costs_exactly_the_listed_rate(
    price_table: PriceTable, model: str
) -> None:
    card = price_table.price(model).rates  # base card; a million-token prompt would hit a tier
    million = 1_000_000
    assert card.cost(Usage(uncached_input_tokens=million)) == card.input.usd_per_mtok
    assert card.cost(Usage(output_tokens=million)) == card.output.usd_per_mtok
    assert card.cost(Usage(cache_read_tokens=million)) == card.cache_read.usd_per_mtok
    assert card.cost(Usage(cache_write_5m_tokens=million)) == card.cache_write_5m.usd_per_mtok
    assert card.cost(Usage(cache_write_1h_tokens=million)) == card.cache_write_1h.usd_per_mtok


def test_cost_text_is_canonical(price_table: PriceTable) -> None:
    cost = price_table.request_cost("claude-opus-5-5", Usage(10_000, 15_000, 40_000))
    assert str(cost) == "0.348"


# ------------------------------------------------------------------------- unknown models


@pytest.mark.parametrize(
    "model",
    [
        "claude-opus-9",
        "gpt-4o",
        "",
        "CLAUDE-OPUS-5-5",
        "claude-opus-5-5 ",
        "bedrock/claude-opus-5-5",
        "vertex_ai/claude-opus-5-5",
        "claude-opus-5-5-20270101",
        "claude-opus-5-5[1m]",
        "opus",
    ],
)
def test_unknown_model_is_an_error_never_zero(price_table: PriceTable, model: str) -> None:
    usage = Usage(1_000, 1_000)
    for call in (
        lambda: price_table.price(model),
        lambda: price_table.request_cost(model, usage),
        lambda: price_table.requests_cost(model, [usage]),
        lambda: price_table.cost_bounds(model, usage),
        lambda: price_table.aggregate_cost(model, usage),
    ):
        with pytest.raises(UnknownModelError) as caught:
            call()
        assert caught.value.model == model
        assert "claude-opus-5-5" in caught.value.known


def test_unknown_model_error_explains_itself() -> None:
    error = UnknownModelError("mystery-1", ["a", "b"])
    assert isinstance(error, BudgetError)
    assert isinstance(error, LookupError)
    assert "mystery-1" in str(error)
    assert "not priced at zero" in str(error)


def test_unknown_model_is_an_error_even_for_empty_usage(price_table: PriceTable) -> None:
    with pytest.raises(UnknownModelError):
        price_table.request_cost("no-such-model", Usage())


# ---------------------------------------------------------------- Haiku prompt-length tier


def test_haiku_tier_switches_strictly_above_the_threshold(price_table: PriceTable) -> None:
    # Prompt of exactly 100,000 tokens (50 uncached + 99,950 read): base rates.
    # 50 x 0.10 + 99,950 x 0.01 + 100 x 0.50 = 5 + 999.5 + 50 = 1,054.5 millionths.
    at = Usage(uncached_input_tokens=50, output_tokens=100, cache_read_tokens=99_950)
    assert at.prompt_tokens == 100_000
    assert price_table.request_cost("claude-haiku-5-5", at) == D("0.0010545")
    # One more prompt token: every token of the request, output included, at the higher rates.
    # 51 x 0.50 + 99,950 x 0.05 + 100 x 2.50 = 25.5 + 4,997.5 + 250 = 5,273 millionths.
    over = Usage(uncached_input_tokens=51, output_tokens=100, cache_read_tokens=99_950)
    assert over.prompt_tokens == 100_001
    assert price_table.request_cost("claude-haiku-5-5", over) == D("0.005273")


def test_haiku_tier_counts_cache_writes_toward_the_prompt_and_not_output(
    price_table: PriceTable,
) -> None:
    # 60,000 written (5m) + 40,001 written (1h) = 100,001 prompt tokens: higher rates.
    # 60,000 x 0.625 + 40,001 x 1.00 = 37,500 + 40,001 = 77,501 millionths.
    writes = Usage(cache_write_5m_tokens=60_000, cache_write_1h_tokens=40_001)
    assert price_table.request_cost("claude-haiku-5-5", writes) == D("0.077501")
    # A huge output with a short prompt stays on the base rates: 1,000,000 x 0.50.
    big_output = Usage(uncached_input_tokens=10, output_tokens=1_000_000)
    assert price_table.request_cost("claude-haiku-5-5", big_output) == D("0.500001")


def test_haiku_summed_usage_gives_bounds_not_a_guess(price_table: PriceTable) -> None:
    # Two requests: one long (150,000 read), one short (1,000 uncached).
    long_request = Usage(output_tokens=500, cache_read_tokens=150_000)
    short_request = Usage(uncached_input_tokens=1_000, output_tokens=500)
    # long:  150,000 x 0.05 + 500 x 2.50 = 7,500 + 1,250 = 8,750 millionths
    # short: 1,000 x 0.10 + 500 x 0.50   =   100 +   250 =   350 millionths
    exact = price_table.requests_cost("claude-haiku-5-5", [long_request, short_request])
    assert exact == D("0.0091")

    total = long_request + short_request
    bounds = price_table.cost_bounds("claude-haiku-5-5", total)
    # lower: everything at base rates  = 100 + 1,500 + 500   = 2,100 millionths
    # upper: everything at long rates  = 500 + 7,500 + 2,500 = 10,500 millionths
    assert bounds == CostBounds(D("0.0021"), D("0.0105"))
    assert not bounds.is_exact
    assert bounds.exact is None
    assert bounds.lower <= exact <= bounds.upper

    with pytest.raises(TierAmbiguityError) as caught:
        price_table.aggregate_cost("claude-haiku-5-5", total)
    assert caught.value.lower == D("0.0021")
    assert caught.value.upper == D("0.0105")
    assert price_table.aggregate_cost("claude-haiku-5-5", total, if_ambiguous="upper") == D(
        "0.0105"
    )
    assert price_table.aggregate_cost("claude-haiku-5-5", total, if_ambiguous="lower") == D(
        "0.0021"
    )
    with pytest.raises(ValueError, match="if_ambiguous"):
        price_table.aggregate_cost("claude-haiku-5-5", total, if_ambiguous="guess")  # type: ignore[arg-type]


def test_haiku_summed_usage_within_the_threshold_is_exact(price_table: PriceTable) -> None:
    # If the summed prompt is within the threshold, no single request can exceed it.
    total = Usage(uncached_input_tokens=40_000, output_tokens=9_000, cache_read_tokens=60_000)
    assert total.prompt_tokens == 100_000
    bounds = price_table.cost_bounds("claude-haiku-5-5", total)
    # 40,000 x 0.10 + 60,000 x 0.01 + 9,000 x 0.50 = 4,000 + 600 + 4,500 = 9,100 millionths
    assert bounds.is_exact
    assert bounds.exact == D("0.0091")
    assert price_table.aggregate_cost("claude-haiku-5-5", total) == D("0.0091")


request_usages = st.builds(
    Usage,
    uncached_input_tokens=st.integers(0, 5_000),
    output_tokens=st.integers(0, 20_000),
    cache_read_tokens=st.integers(0, 400_000),
    cache_write_5m_tokens=st.integers(0, 60_000),
    cache_write_1h_tokens=st.integers(0, 60_000),
)


@FAST
@given(requests=st.lists(request_usages, min_size=1, max_size=12))
def test_bounds_always_contain_the_per_request_total(
    price_table: PriceTable, requests: list[Usage]
) -> None:
    table = price_table
    total = Usage.total(requests)
    for model in ("claude-haiku-5-5", "claude-opus-5-5"):
        exact = table.requests_cost(model, requests)
        bounds = table.cost_bounds(model, total)
        assert bounds.lower <= exact <= bounds.upper
        if table.price(model).long_prompt is None:
            # Linear prices: the sum of the parts is the price of the sum.
            assert bounds.is_exact
            assert exact == bounds.lower == table.aggregate_cost(model, total)


@FAST
@given(first=request_usages, second=request_usages)
def test_cost_is_additive_and_monotone_on_one_rate_card(
    price_table: PriceTable, first: Usage, second: Usage
) -> None:
    card = price_table.price("claude-fable-5-2").rates
    assert card.cost(first + second) == card.cost(first) + card.cost(second)
    assert card.cost(first + second) >= card.cost(first) >= 0


# ---------------------------------------------------------------------------------- Usage


def test_usage_properties_and_addition() -> None:
    usage = Usage(
        uncached_input_tokens=1,
        output_tokens=20,
        cache_read_tokens=300,
        cache_write_5m_tokens=4_000,
        cache_write_1h_tokens=50_000,
    )
    assert usage.cache_write_tokens == 54_000
    assert usage.prompt_tokens == 54_301
    assert usage.total_tokens == 54_321
    assert usage + usage == Usage(2, 40, 600, 8_000, 100_000)
    assert Usage.total([usage, usage, Usage()]) == Usage(2, 40, 600, 8_000, 100_000)
    assert Usage.total([]) == Usage()
    assert Usage.from_record(usage.to_record()) == usage
    with pytest.raises(TypeError):
        _ = usage + 1  # type: ignore[operator]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"uncached_input_tokens": -1},
        {"output_tokens": 1.0},
        {"cache_read_tokens": True},
        {"cache_write_5m_tokens": "5"},
        {"cache_write_1h_tokens": None},
        {"output_tokens": Decimal(5)},
    ],
)
def test_usage_rejects_anything_but_non_negative_ints(kwargs: dict[str, object]) -> None:
    with pytest.raises((TypeError, ValueError)):
        Usage(**kwargs)  # type: ignore[arg-type]


def test_usage_record_must_have_exactly_the_five_fields() -> None:
    record = Usage(1, 2, 3, 4, 5).to_record()
    assert record == {
        "uncached_input_tokens": 1,
        "output_tokens": 2,
        "cache_read_tokens": 3,
        "cache_write_5m_tokens": 4,
        "cache_write_1h_tokens": 5,
    }
    with pytest.raises(ValueError, match="exactly the keys"):
        Usage.from_record({**record, "extra": 1})
    with pytest.raises(ValueError, match="exactly the keys"):
        Usage.from_record({"output_tokens": 2})
    with pytest.raises(TypeError):
        Usage.from_record([1, 2, 3, 4, 5])


def test_usage_from_api_usage_reads_the_documented_fields() -> None:
    # The prompt-caching page's example response.
    api = {
        "input_tokens": 2_048,
        "cache_read_input_tokens": 1_800,
        "cache_creation_input_tokens": 248,
        "output_tokens": 503,
        "cache_creation": {"ephemeral_5m_input_tokens": 148, "ephemeral_1h_input_tokens": 100},
        "service_tier": "standard",
    }
    assert Usage.from_api_usage(api) == Usage(2_048, 503, 1_800, 148, 100)


def test_usage_from_api_usage_without_a_split_counts_writes_at_the_default_lifetime() -> None:
    api = {"input_tokens": 10, "output_tokens": 20, "cache_creation_input_tokens": 300}
    assert Usage.from_api_usage(api) == Usage(10, 20, 0, 300, 0)
    minimal = {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": None}
    assert Usage.from_api_usage(minimal) == Usage(10, 20)


@pytest.mark.parametrize(
    "api",
    [
        {"output_tokens": 5},
        {"input_tokens": 5},
        {"input_tokens": None, "output_tokens": 5},
        {"input_tokens": 5, "output_tokens": 5.0},
        {"input_tokens": -5, "output_tokens": 5},
        {
            "input_tokens": 1,
            "output_tokens": 1,
            "cache_creation_input_tokens": 999,
            "cache_creation": {"ephemeral_5m_input_tokens": 148, "ephemeral_1h_input_tokens": 100},
        },
        {"input_tokens": 1, "output_tokens": 1, "cache_creation": [148, 100]},
    ],
)
def test_usage_from_api_usage_refuses_to_guess(api: dict[str, object]) -> None:
    with pytest.raises((TypeError, ValueError)):
        Usage.from_api_usage(api)


def test_usage_from_claude_code_model_usage() -> None:
    entry = {
        "inputTokens": 1_200,
        "outputTokens": 5_300,
        "cacheReadInputTokens": 940_000,
        "cacheCreationInputTokens": 50_000,
        "webSearchRequests": 0,
        "costUSD": 0.5526,
    }
    assert Usage.from_claude_code_model_usage(entry, cache_write_ttl="5m") == Usage(
        1_200, 5_300, 940_000, 50_000, 0
    )
    assert Usage.from_claude_code_model_usage(entry, cache_write_ttl="1h") == Usage(
        1_200, 5_300, 940_000, 0, 50_000
    )
    with pytest.raises(ValueError, match="cache_write_ttl"):
        Usage.from_claude_code_model_usage(entry, cache_write_ttl="24h")  # type: ignore[arg-type]
    incomplete = {key: value for key, value in entry.items() if key != "cacheReadInputTokens"}
    with pytest.raises(ValueError, match="refusing to assume zero"):
        Usage.from_claude_code_model_usage(incomplete, cache_write_ttl="5m")


# --------------------------------------------------------------------- strict file loader

MINIMAL = """
schema_version = 1
as_of = 2026-01-02
currency = "USD"
unit = "usd_per_million_tokens"
source = "https://example.invalid/pricing"
evidence = "unit test"
scope = "unit test"

[models."m-1"]
display_name = "Model One"
source_url = "https://example.invalid/pricing"
input          = { usd_per_mtok = "3", verified_live = true }
output         = { usd_per_mtok = "15", verified_live = false }
cache_write_5m = { usd_per_mtok = "3.75", verified_live = true }
cache_write_1h = { usd_per_mtok = "6", verified_live = true }
cache_read     = { usd_per_mtok = "0.30", verified_live = true }
"""

TIER = """
[models."m-1".long_prompt]
prompt_tokens_over = { tokens = 1000, verified_live = false }
rule = "over 1,000 prompt tokens"
input          = { usd_per_mtok = "6", verified_live = true }
output         = { usd_per_mtok = "30", verified_live = true }
cache_write_5m = { usd_per_mtok = "7.50", verified_live = true }
cache_write_1h = { usd_per_mtok = "12", verified_live = true }
cache_read     = { usd_per_mtok = "0.60", verified_live = false }
"""


def test_minimal_table_parses_and_reports_unverified_numbers() -> None:
    table = PriceTable.from_toml(MINIMAL + TIER)
    assert table.model_ids == ("m-1",)
    assert table.as_of == date(2026, 1, 2)
    assert table.unverified() == (
        "m-1.output",
        "m-1.long_prompt.prompt_tokens_over",
        "m-1.long_prompt.cache_read",
    )
    assert not table.price("m-1").all_verified_live
    assert table.request_cost("m-1", Usage(1_000_000)) == D(6)  # over the tier threshold
    assert table.request_cost("m-1", Usage(1_000)) == D("0.003")  # at the threshold: base


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            'usd_per_mtok = "3", verified_live = true',
            "usd_per_mtok = 3.0, verified_live = true",
            "must be of type str",
        ),
        (
            'usd_per_mtok = "3", verified_live = true',
            "usd_per_mtok = 3, verified_live = true",
            "must be of type str",
        ),
        (
            'usd_per_mtok = "3", verified_live = true',
            'usd_per_mtok = "3e0", verified_live = true',
            "plain decimal",
        ),
        (
            'usd_per_mtok = "3", verified_live = true',
            'usd_per_mtok = "-3", verified_live = true',
            "negative",
        ),
        (
            'usd_per_mtok = "3", verified_live = true',
            'usd_per_mtok = "NaN", verified_live = true',
            "plain decimal",
        ),
        (
            'usd_per_mtok = "3", verified_live = true',
            'usd_per_mtok = "3"',
            "missing key 'verified_live'",
        ),
        (
            'usd_per_mtok = "3", verified_live = true',
            'usd_per_mtok = "3", verified_live = "yes"',
            "must be of type bool",
        ),
        (
            'usd_per_mtok = "3", verified_live = true',
            'usd_per_mtok = "3", verified_live = true, batch = "1.5"',
            "unknown key",
        ),
        (
            'cache_read     = { usd_per_mtok = "0.30", verified_live = true }',
            "",
            "missing key 'cache_read'",
        ),
        (
            'display_name = "Model One"',
            'display_name = "Model One"\ncolour = "blue"',
            "unknown key",
        ),
        ('display_name = "Model One"', "", "missing key 'display_name'"),
        ('currency = "USD"', 'currency = "EUR"', "currency must be 'USD'"),
        ('unit = "usd_per_million_tokens"', 'unit = "usd_per_token"', "unit must be"),
        ("schema_version = 1", "schema_version = 2", "unsupported pricing schema_version"),
        ("schema_version = 1", "schema_version = true", "must be of type int"),
        ("as_of = 2026-01-02", 'as_of = "2026-01-02"', "must be of type date"),
        ("as_of = 2026-01-02", "as_of = 2026-01-02T00:00:00Z", "must be of type date"),
        ("as_of = 2026-01-02", "", "missing key 'as_of'"),
        ('evidence = "unit test"', 'evidence = " "', "must not be empty"),
        ('scope = "unit test"', 'scope = "unit test"\nsurprise = 1', "unknown key"),
    ],
)
def test_loader_is_strict(old: str, new: str, message: str) -> None:
    assert old in MINIMAL
    with pytest.raises(PriceTableError, match=message):
        PriceTable.from_toml(MINIMAL.replace(old, new, 1))


def test_loader_rejects_invalid_toml_empty_tables_and_name_clashes() -> None:
    with pytest.raises(PriceTableError, match="not valid TOML"):
        PriceTable.from_toml("as_of = ")
    header = MINIMAL.split("[models")[0]
    with pytest.raises(PriceTableError, match="missing key 'models'"):
        PriceTable.from_toml(header)
    with pytest.raises(PriceTableError, match="no models"):
        PriceTable.from_toml(header + "\n[models]\n")
    clash = MINIMAL + MINIMAL.split('[models."m-1"]')[1].join(['\n[models."m-2"]', ""])
    clash = clash.replace(
        'display_name = "Model One"', 'display_name = "Model"\naliases = ["shared"]'
    )
    with pytest.raises(PriceTableError, match="used by both"):
        PriceTable.from_toml(clash)


def test_loader_rejects_a_bad_tier() -> None:
    with pytest.raises(PriceTableError, match="must be of type int"):
        PriceTable.from_toml(MINIMAL + TIER.replace("tokens = 1000", 'tokens = "1000"'))
    with pytest.raises(PriceTableError, match="negative"):
        PriceTable.from_toml(MINIMAL + TIER.replace("tokens = 1000", "tokens = -1"))
    with pytest.raises(PriceTableError, match="missing key 'rule'"):
        PriceTable.from_toml(MINIMAL + TIER.replace('rule = "over 1,000 prompt tokens"', ""))
    with pytest.raises(PriceTableError, match="missing key 'output'"):
        PriceTable.from_toml(
            MINIMAL
            + TIER.replace('output         = { usd_per_mtok = "30", verified_live = true }', "")
        )


def test_load_price_table_reports_the_file(tmp_path: Path) -> None:
    missing = tmp_path / "nope.toml"
    with pytest.raises(PriceTableError, match="cannot read pricing file"):
        load_price_table(missing)
    broken = tmp_path / "broken.toml"
    broken.write_text(MINIMAL.replace('currency = "USD"', 'currency = "EUR"'), encoding="utf-8")
    with pytest.raises(PriceTableError, match=r"broken\.toml"):
        load_price_table(broken)
    good = tmp_path / "good.toml"
    good.write_text(MINIMAL, encoding="utf-8")
    assert load_price_table(good) == PriceTable.from_toml(MINIMAL)
    assert load_price_table(str(good)).model_ids == ("m-1",)


def test_explicit_zero_price_is_allowed_but_only_when_written_down() -> None:
    free = MINIMAL.replace(
        'usd_per_mtok = "3", verified_live = true', 'usd_per_mtok = "0", verified_live = true'
    )
    table = PriceTable.from_toml(free)
    assert table.request_cost("m-1", Usage(uncached_input_tokens=1_000_000)) == D(0)
    with pytest.raises(UnknownModelError):
        table.request_cost("m-2", Usage(uncached_input_tokens=1_000_000))


# ------------------------------------------------------------------------------ freshness


def test_age_and_freshness(price_table: PriceTable) -> None:
    as_of = price_table.as_of
    assert price_table.age_days(as_of) == 0
    assert price_table.age_days(as_of + timedelta(days=20)) == 20
    price_table.ensure_fresh(today=as_of + timedelta(days=20), max_age_days=30)
    with pytest.raises(StalePriceTableError, match="Re-verify"):
        price_table.ensure_fresh(today=as_of + timedelta(days=58), max_age_days=30)
    with pytest.raises(StalePriceTableError, match="after today"):
        price_table.ensure_fresh(today=as_of - timedelta(days=4), max_age_days=30)
