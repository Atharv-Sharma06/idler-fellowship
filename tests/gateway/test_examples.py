"""The shipped examples must stay valid: they are what a person copies."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from gwsupport import PRICING_PATH

from cascadebench.budget import load_price_table
from cascadebench.gateway import evaluate_plan, load_config, load_plan

EXAMPLES = Path(__file__).resolve().parents[2] / "src" / "cascadebench" / "gateway" / "examples"


def test_the_example_configuration_loads_and_names_only_priced_models() -> None:
    config = load_config(EXAMPLES / "gateway.example.toml")
    assert config.ceiling_usd == Decimal("17") and config.experiment == "pilot-1"
    prices = load_price_table(PRICING_PATH)
    assert all(prices.has_model(model) for model in config.models)
    assert config.api_key_file is not None and config.api_key_file.is_absolute()
    assert config.max_output_tokens == 8192


def test_the_example_plan_loads_and_is_evaluated() -> None:
    plan = load_plan(EXAMPLES / "plan.example.toml")
    report = evaluate_plan(plan, load_price_table(PRICING_PATH))
    assert [line.id for line in report.lines] == ["sonnet-high", "opus-medium"]
    assert "ASSUMPTION" in report.label
    assert report.verdict in ("OK", "AT_RISK", "NOT_FEASIBLE")
