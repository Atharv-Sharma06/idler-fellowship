"""The reservation floor: no configuration the gateway accepts reserves less than the dearest price.

A request that passed the allow-list can still be billed at the US-only price (1.1x on every token
category): the provider applies the workspace's default inference geography when the request names
none, and the request may not name one.  A reservation below 1.1x the list-price worst case could
therefore be exceeded by a response, and the ceiling would be crossed with the request answered
(independent review finding I01: ``worst_case_multiplier = 1`` ended the ledger at 17.008624 on a
ceiling of 17).  The floor is one number, :data:`MIN_WORST_CASE_MULTIPLIER`, held by

* the gateway configuration (``config.GatewayConfig``), which refuses a lower multiplier,
* the plan that ``estimate`` prices (``estimate.PlanSpec``) and the preflight that reads it
  (``runner.gateway_setup``), which never use less than the configuration that will run,
* the reservation function itself (``bounds.worst_case_cost``), the only place a reservation is
  computed.

Nothing here contacts a provider; the gateway tests use the fake provider and a temporary ledger.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from gwsupport import EXPERIMENT, MODELS, PRICING_PATH, Harness
from mock_upstream import Reply, usage
from test_estimate import plan

from cascadebench.budget import Ledger, load_price_table
from cascadebench.gateway import ConfigError, GatewayConfig, Refusal, load_plan
from cascadebench.gateway.bounds import (
    MIN_WORST_CASE_MULTIPLIER,
    dearest_cost,
    price_usage,
    worst_case_cost,
)
from cascadebench.gateway.request import analyze_request

D = Decimal
PRICES = load_price_table(PRICING_PATH)
BELOW = ["0", "0.5", "1", "1.00", "1.05", "1.09", "1.099999999"]
ACCEPTED = ["1.1", "1.10", "1.100000", "1.11", "2", "10"]
TOML = (
    '[gateway]\nexperiment = "pilot"\nledger = "ledger.jsonl"\nceiling_usd = "17"\n'
    'per_request_cap_usd = "2"\nmodels = ["claude-opus-5-5"]\napi_key_env = "SOME_VARIABLE"\n'
)


def table(**gateway: str) -> dict[str, object]:
    values: dict[str, object] = {
        "experiment": "pilot",
        "ledger": "ledger.jsonl",
        "ceiling_usd": "17",
        "per_request_cap_usd": "2",
        "models": list(MODELS),
        "api_key_env": "SOME_VARIABLE",
    }
    values.update(gateway)
    return values


def config(**changes: object) -> GatewayConfig:
    values: dict[str, object] = {
        "experiment": "pilot",
        "ledger": Path("/nonexistent/ledger.jsonl"),
        "ceiling_usd": D("17"),
        "per_request_cap_usd": D("2"),
        "models": MODELS,
        "api_key_env": "SOME_VARIABLE",
    }
    values.update(changes)
    return GatewayConfig(**values)  # type: ignore[arg-type]


# ------------------------------------------------------------------------------------ the number


def test_the_floor_is_the_documented_us_only_price_multiplier() -> None:
    assert D("1.1") == MIN_WORST_CASE_MULTIPLIER
    charge = {c.name: c for c in PRICES.unmodelled}["us_only_inference"]
    assert "1.1" in charge.detail and "inference_geo=us" in charge.detail
    # a response answered in the US is priced with the same number
    plain = usage(1000, 500)
    one = price_usage(PRICES, "claude-opus-5-5", plain).cost
    in_us = price_usage(PRICES, "claude-opus-5-5", {**plain, "inference_geo": "us"}).cost
    assert in_us == one * MIN_WORST_CASE_MULTIPLIER


def test_the_default_multiplier_is_the_floor() -> None:
    assert config().worst_case_multiplier == MIN_WORST_CASE_MULTIPLIER
    kwargs = {"input_tokens": 10_000, "max_tokens": 4_000}
    assert worst_case_cost(PRICES, "claude-opus-5-5", **kwargs) == D("0.176")


def test_every_listed_surcharge_is_covered_by_the_floor_or_refused_outright() -> None:
    """A new ``[[unmodelled]]`` entry fails here until somebody decides how it is covered."""
    covered = {
        "us_only_inference": "the floor",
        "fast_mode": "speed",
        "batch_api": "service_tier",
        "web_search": "tools",
    }
    assert {charge.name for charge in PRICES.unmodelled} == set(covered)
    base = {
        "model": "claude-opus-5-5",
        "max_tokens": 10,
        "messages": [{"role": "user", "content": "x"}],
    }
    refused = {
        "speed": {**base, "speed": "fast"},
        "service_tier": {**base, "service_tier": "batch"},
        "tools": {**base, "tools": [{"type": "web_search_20250305", "name": "web_search"}]},
        "inference_geo": {**base, "inference_geo": "us"},
    }
    for field, body in refused.items():
        with pytest.raises(Refusal) as raised:
            analyze_request(json.dumps(body).encode(), {}, config=config(), prices=PRICES)
        assert raised.value.code == "unsupported_option", field


# --------------------------------------------------------------------------- what is accepted


@pytest.mark.parametrize("value", BELOW)
def test_a_configuration_below_the_floor_is_refused_however_it_is_built(
    value: str, tmp_path: Path
) -> None:
    message = "worst_case_multiplier must be at least 1.1"
    with pytest.raises(ConfigError, match=message):
        GatewayConfig.from_mapping(table(worst_case_multiplier=value), base_dir=tmp_path)
    with pytest.raises(ConfigError, match=message):
        GatewayConfig.from_toml(TOML + f'worst_case_multiplier = "{value}"\n', base_dir=tmp_path)
    with pytest.raises(ConfigError, match=message):
        config(worst_case_multiplier=D(value))
    with pytest.raises(ConfigError, match=message):
        config().with_overrides(worst_case_multiplier=D(value))


@pytest.mark.parametrize("value", ACCEPTED)
def test_the_floor_itself_and_anything_above_it_is_accepted(value: str, tmp_path: Path) -> None:
    loaded = GatewayConfig.from_mapping(table(worst_case_multiplier=value), base_dir=tmp_path)
    assert loaded.worst_case_multiplier == D(value) >= MIN_WORST_CASE_MULTIPLIER


def test_an_unset_multiplier_loads_as_the_floor(tmp_path: Path) -> None:
    loaded = GatewayConfig.from_mapping(table(), base_dir=tmp_path)
    assert loaded.worst_case_multiplier == MIN_WORST_CASE_MULTIPLIER


@pytest.mark.parametrize("value", BELOW)
def test_the_reservation_function_refuses_a_multiplier_below_the_floor(value: str) -> None:
    with pytest.raises(ValueError, match=r"below 1.1"):
        worst_case_cost(
            PRICES, "claude-opus-5-5", input_tokens=10, max_tokens=10, multiplier=D(value)
        )


@pytest.mark.parametrize("model", PRICES.model_ids)
def test_a_reservation_covers_a_response_billed_at_the_us_only_price(model: str) -> None:
    for input_tokens, max_tokens in ((0, 1), (1000, 1000), (100_000, 500), (100_001, 500)):
        raw = dearest_cost(PRICES, model, input_tokens=input_tokens, max_tokens=max_tokens)
        reserved = worst_case_cost(PRICES, model, input_tokens=input_tokens, max_tokens=max_tokens)
        assert reserved >= raw * D("1.1")


# --------------------------------------------------------------- the estimate and the preflight


@pytest.mark.parametrize("value", BELOW)
def test_a_plan_with_a_multiplier_below_the_floor_is_refused(value: str, tmp_path: Path) -> None:
    message = "worst_case_multiplier must be at least 1.1"
    with pytest.raises(ConfigError, match=message):
        plan(worst_case_multiplier=D(value))
    path = tmp_path / "plan.toml"
    path.write_text(
        "[plan]\n"
        'ceiling_usd = "17"\n'
        f'worst_case_multiplier = "{value}"\n'
        "[[conditions]]\n"
        'id = "a"\nmodel = "claude-opus-5-5"\ntrials = 1\nmax_tokens = 100\n'
        "measured_costs = [0.1]\nmax_prompt_tokens = 1000\n"
    )
    with pytest.raises(ConfigError, match=message):
        load_plan(path)


def test_a_plan_cannot_assume_a_smaller_count_margin_than_a_gateway_can_have() -> None:
    with pytest.raises(ConfigError, match="count_margin_factor"):
        plan(count_margin_factor=D("0.9"))
    with pytest.raises(ConfigError, match="count_margin_factor"):
        plan(count_margin_tokens=-1)
    assert plan(count_margin_factor=D(1), count_margin_tokens=0).count_margin_factor == 1


# ------------------------------------------------------------------- the gateway, end to end


@pytest.mark.parametrize(
    ("room", "admitted"),
    [("1", False), ("1.0999", False), ("1.1", True), ("1.2", True)],
)
def test_the_ceiling_holds_when_a_response_is_billed_at_the_us_only_price(
    start_gateway: Callable[..., Harness], room: str, admitted: bool
) -> None:
    """``room`` x the list-price worst case is what is left under the ceiling of 17 USD.

    Under 1.1x the request is refused (the reservation does not fit), from 1.1x it is admitted and
    answered at the US price, which the reservation covers: the ledger ends at 17 and not above,
    with no anomaly and no halt.
    """
    body = (
        b'{"model":"claude-opus-5-5","max_tokens":1000,"messages":[{"role":"user","content":"x"}]}'
    )
    bound = len(body) + 8192
    raw = (D(bound) * 8 + D(1000) * 20) / 1_000_000

    def already_spent(ledger: Ledger) -> None:
        ledger.record_spend(
            experiment=EXPERIMENT,
            unit="prior",
            amount=D(17) - raw * D(room),
            model="claude-opus-5-5",
            source="price_table",
            source_ref="test fixture",
        )

    h = start_gateway(grant="17", limit="17", count_tokens="off", prepare_ledger=already_spent)
    h.mock.script(Reply(usage=usage(0, 1000, cache_write_1h=bound, inference_geo="us")))
    response = h.post(body)
    assert h.spent() <= D(17)
    if admitted:
        assert response.status_code == 200 and len(h.mock.messages) == 1
        record = h.log()[-1]
        assert record["outcome"] == "ok" and record["reserved_usd"] == str(raw * D("1.1"))
        assert record["actual_usd"] == str(raw * D("1.1"))
        assert not h.status()["halted"]
    else:
        assert response.headers["x-cascadebench-refusal"] in ("ceiling_exhausted", "budget_busy")
        assert not h.mock.messages
