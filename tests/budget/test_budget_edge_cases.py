"""Defensive checks: malformed arguments get a clear error instead of a wrong number."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import cascadebench.budget.ledger as ledger_module
from cascadebench.budget import (
    Block,
    CostBounds,
    EstimateBasis,
    EstimateError,
    Grant,
    GroupEstimate,
    LedgerEntryError,
    ModelPrice,
    MoneyError,
    PriceTable,
    PriceTableError,
    PromptTier,
    Rate,
    RateCard,
    SchedulerError,
    Usage,
    estimate_from_usages,
)
from cascadebench.budget.entries import canonical_json, entry_hash
from cascadebench.budget.money import exact_add, exact_mul

D = Decimal

TABLE_WITHOUT_EXTRAS = """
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


def card(rate: str = "1") -> RateCard:
    one = Rate(D(rate), True)
    return RateCard(input=one, output=one, cache_write_5m=one, cache_write_1h=one, cache_read=one)


# ------------------------------------------------------------------------------- entries


def test_free_text_has_a_length_limit() -> None:
    Grant(amount=D("1"), source="s", ref="r", note="x" * 10_000)
    with pytest.raises(LedgerEntryError, match="longer than 10000 characters"):
        Grant(amount=D("1"), source="s", ref="r", note="x" * 10_001)


def test_canonical_json_refuses_what_it_cannot_write_exactly() -> None:
    assert canonical_json({"b": 1, "a": "x"}) == b'{"a":"x","b":1}'
    with pytest.raises(LedgerEntryError, match="canonical JSON"):
        canonical_json({"amount": D("1.5")})  # amounts must already be strings
    with pytest.raises(LedgerEntryError, match="canonical JSON"):
        canonical_json({"x": float("nan")})
    with pytest.raises(LedgerEntryError, match="must not contain a 'hash' key"):
        entry_hash({"seq": 1, "hash": "0" * 64})


# --------------------------------------------------------------------------------- money


def test_arithmetic_rejects_non_finite_operands_and_overflow() -> None:
    for bad in (D("NaN"), D("Infinity"), D("-Infinity")):
        with pytest.raises(MoneyError, match="finite"):
            exact_add(bad, D(1))
    with pytest.raises(MoneyError):
        exact_mul(D("1E+999999"), D("1E+999999"))


# ------------------------------------------------------------------------------- pricing


def test_usage_adapters_need_mappings() -> None:
    with pytest.raises(TypeError, match="must be a mapping"):
        Usage.from_api_usage("input_tokens=5")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="must be a mapping"):
        Usage.from_claude_code_model_usage([1, 2, 3, 4], cache_write_ttl="5m")  # type: ignore[arg-type]


def test_price_value_types_are_checked() -> None:
    with pytest.raises(TypeError, match="verified_live"):
        Rate(D("1"), "yes")  # type: ignore[arg-type]
    with pytest.raises(MoneyError, match="float"):
        Rate(1.5, True)  # type: ignore[arg-type]
    with pytest.raises(MoneyError, match="negative"):
        Rate(D("-1"), True)
    with pytest.raises(ValueError, match="prompt_tokens_over"):
        PromptTier(prompt_tokens_over=-1, threshold_verified_live=True, rates=card(), rule="r")
    with pytest.raises(ValueError, match="prompt_tokens_over"):
        PromptTier(prompt_tokens_over=True, threshold_verified_live=True, rates=card(), rule="r")
    with pytest.raises(TypeError, match="threshold_verified_live"):
        PromptTier(prompt_tokens_over=10, threshold_verified_live="yes", rates=card(), rule="r")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="exceeds upper bound"):
        CostBounds(D("2"), D("1"))


def test_a_price_table_built_by_hand_is_checked_like_a_loaded_one() -> None:
    model = ModelPrice(model_id="m-1", display_name="Model One", rates=card("2"))
    table = PriceTable(
        as_of=date(2026, 1, 2), source="s", evidence="e", scope="sc", models={"m-1": model}
    )
    assert table.request_cost("m-1", Usage(uncached_input_tokens=500_000)) == D("1")
    with pytest.raises(PriceTableError, match="as_of must be a date"):
        PriceTable(as_of="2026-01-02", source="s", evidence="e", scope="sc", models={"m-1": model})  # type: ignore[arg-type]
    with pytest.raises(PriceTableError, match="does not match"):
        PriceTable(
            as_of=date(2026, 1, 2), source="s", evidence="e", scope="sc", models={"other": model}
        )
    with pytest.raises(PriceTableError, match="no models"):
        PriceTable(as_of=date(2026, 1, 2), source="s", evidence="e", scope="sc", models={})
    # The table does not alias the dictionary it was built from.
    models = {"m-1": model}
    table = PriceTable(as_of=date(2026, 1, 2), source="s", evidence="e", scope="sc", models=models)
    models["m-2"] = model
    assert table.model_ids == ("m-1",)
    with pytest.raises(TypeError):
        table.models["m-3"] = model  # type: ignore[index]


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('[models."m-1"]', '[models.""]', "model id must be a non-empty string"),
        (
            'display_name = "Model One"',
            'display_name = "Model One"\naliases = ["ok", ""]',
            "aliases must be non-empty strings",
        ),
        (
            'display_name = "Model One"',
            'display_name = "Model One"\naliases = ["ok", 3]',
            "aliases must be non-empty strings",
        ),
        (
            'input          = { usd_per_mtok = "3", verified_live = true }',
            'input          = "3"',
            "must be of type dict",
        ),
    ],
)
def test_more_malformed_pricing_files(old: str, new: str, message: str) -> None:
    assert old in TABLE_WITHOUT_EXTRAS
    with pytest.raises(PriceTableError, match=message):
        PriceTable.from_toml(TABLE_WITHOUT_EXTRAS.replace(old, new, 1))


def test_tables_are_required_where_tables_are_expected() -> None:
    with pytest.raises(PriceTableError, match="must be a table"):
        PriceTable.from_mapping(["not", "a", "table"])  # type: ignore[arg-type]
    broken = TABLE_WITHOUT_EXTRAS.replace(
        'scope = "unit test"', 'scope = "unit test"\nunmodelled = ["web_search"]'
    )
    with pytest.raises(PriceTableError, match=r"unmodelled\[0\] must be a table"):
        PriceTable.from_toml(broken)


# ----------------------------------------------------------------------------- estimator


def test_an_estimate_needs_a_label() -> None:
    with pytest.raises(EstimateError, match="non-empty label"):
        GroupEstimate(
            group="g",
            basis=EstimateBasis.PILOT,
            label=" ",
            expected=D("1"),
            upper=D("2"),
            n_observations=3,
        )


def test_unverified_prices_are_flagged_in_assumption_based_estimates() -> None:
    table = PriceTable.from_toml(TABLE_WITHOUT_EXTRAS)  # its output price is not verified live
    assert table.unverified() == ("m-1.output",)
    assert table.unmodelled == ()
    one = [Usage(uncached_input_tokens=1_000, output_tokens=1_000)]
    estimate = estimate_from_usages(
        table, group="g", model="m-1", typical=one, pessimistic=one, assumptions=["stated"]
    )
    # 1,000 x 3 + 1,000 x 15 = 18,000 millionths
    assert estimate.expected == D("0.018")
    assert estimate.warnings == (
        "some prices of m-1 were not verified against the live pricing page",
    )
    assert not any("not included" in text for text in estimate.assumptions)


# ----------------------------------------------------------------------------- scheduler


def test_a_block_holds_work_units_only() -> None:
    with pytest.raises(SchedulerError, match="WorkUnit values only"):
        Block("t1", 0, ("t1/a0/haiku",))  # type: ignore[arg-type]


# -------------------------------------------------------------------------------- ledger


def test_directory_sync_is_best_effort(tmp_path: Path) -> None:
    ledger_module._fsync_directory(tmp_path)  # works on a real directory
    ledger_module._fsync_directory(tmp_path / "does-not-exist")  # and is silent otherwise
