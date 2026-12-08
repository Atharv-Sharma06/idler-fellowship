"""Configuration validation, request analysis and the pure bounds functions (no network, no server)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from gwsupport import MODELS

from cascadebench.budget import PriceTable, Usage, load_price_table
from cascadebench.gateway import ConfigError, GatewayConfig, Refusal, load_config, price_usage
from cascadebench.gateway.bounds import input_token_bound
from cascadebench.gateway.request import analyze_request

D = Decimal
PRICES: PriceTable = load_price_table(
    Path(__file__).resolve().parents[2] / "configs" / "pricing.toml"
)

GOOD = """
[gateway]
experiment = "pilot-1"
ledger = "state/ledger.jsonl"
ceiling_usd = "17"
per_request_cap_usd = 2.5
models = ["claude-opus-5-5", "claude-sonnet-5-5"]
api_key_env = "CASCADEBENCH_ANTHROPIC_API_KEY"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "gateway.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_configuration_loads_with_relative_paths_and_exact_decimals(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, GOOD))
    assert config.ledger == (tmp_path / "state" / "ledger.jsonl").resolve()
    assert config.ceiling_usd == D("17") and config.per_request_cap_usd == D("2.5")
    assert config.host == "127.0.0.1" and config.upstream_base_url == "https://api.anthropic.com"
    assert config.run_dir == config.ledger.parent / "gateway" / "pilot-1"
    assert config.source == tmp_path / "gateway.toml"


def test_the_public_summary_names_the_key_source_and_nothing_secret(tmp_path: Path) -> None:
    summary = load_config(write(tmp_path, GOOD)).public_summary()
    assert summary["api_key_source"] == {"env": "CASCADEBENCH_ANTHROPIC_API_KEY"}
    text = json.dumps(summary)
    assert "cbgw-" not in text and "sk-ant" not in text


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda t: t.replace('ceiling_usd = "17"\n', ""), "ceiling_usd"),
        (lambda t: t.replace("per_request_cap_usd = 2.5\n", ""), "per_request_cap_usd"),
        (lambda t: t.replace('models = ["claude-opus-5-5", "claude-sonnet-5-5"]\n', ""), "models"),
        (lambda t: t.replace('ceiling_usd = "17"', 'ceiling_usd = "0"'), "positive"),
        (lambda t: t.replace('ceiling_usd = "17"', 'ceiling_usd = "-3"'), "positive"),
        (lambda t: t.replace('ceiling_usd = "17"', 'ceiling_usd = "1e3"'), "plain decimal"),
        (lambda t: t.replace("per_request_cap_usd = 2.5", "per_request_cap_usd = 20"), "at most"),
        (lambda t: t + 'api_key_file = "k"\n', "exactly one"),
        (
            lambda t: t.replace('api_key_env = "CASCADEBENCH_ANTHROPIC_API_KEY"\n', ""),
            "exactly one",
        ),
        (lambda t: t + 'host = "0.0.0.0"\n', "loopback"),
        (lambda t: t + 'host = "192.168.1.5"\n', "loopback"),
        (lambda t: t + 'upstream_base_url = "http://api.anthropic.com"\n', "https"),
        (lambda t: t + 'upstream_base_url = "https://user:pw@api.anthropic.com"\n', "credentials"),
        (lambda t: t + 'upstream_base_url = "ftp://x"\n', "http"),
        (lambda t: t + "surprise = 1\n", "unknown key"),
        (lambda t: t + 'count_tokens = "sometimes"\n', "auto"),
        (lambda t: t + "unbilled_error_statuses = [200]\n", "success"),
        (lambda t: t + "max_concurrent = 0\n", "at least 1"),
        (lambda t: t + 'experiment = "x"\n', "not valid TOML"),  # duplicate key
        (lambda t: t.replace('"pilot-1"', '"has space"'), "experiment"),
    ],
)
def test_unsafe_or_incomplete_configurations_are_refused(
    tmp_path: Path, edit: Any, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        load_config(write(tmp_path, edit(GOOD)))


def test_a_configuration_file_must_have_exactly_one_gateway_table(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="one \\[gateway\\] table"):
        load_config(write(tmp_path, GOOD + "\n[other]\nx = 1\n"))
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "missing.toml")


def test_loopback_upstreams_may_use_plain_http_for_tests(tmp_path: Path) -> None:
    text = GOOD + 'upstream_base_url = "http://127.0.0.1:9999"\n'
    assert load_config(write(tmp_path, text)).upstream_base_url == "http://127.0.0.1:9999"


# ------------------------------------------------------------------------------ requests


def config(**overrides: Any) -> GatewayConfig:
    values: dict[str, Any] = {
        "experiment": "pilot",
        "ledger": Path("/tmp/none/ledger.jsonl"),
        "ceiling_usd": D("17"),
        "per_request_cap_usd": D("3"),
        "models": MODELS,
        "api_key_env": "X_KEY",
    }
    values.update(overrides)
    return GatewayConfig(**values)


def raw(**fields: Any) -> bytes:
    body: dict[str, Any] = {
        "model": "claude-opus-5-5",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": "hi"}],
    }
    body.update(fields)
    return json.dumps({k: v for k, v in body.items() if v is not None}).encode()


def analyze(body: bytes, headers: dict[str, str] | None = None, **cfg: Any):  # type: ignore[no-untyped-def]
    return analyze_request(body, headers or {}, config=config(**cfg), prices=PRICES)


def test_an_alias_is_forwarded_under_the_canonical_model_id() -> None:
    request = analyze(raw(model="anthropic/claude-opus-5-5"))
    assert request.model == "claude-opus-5-5"
    assert json.loads(request.forward_body)["model"] == "claude-opus-5-5"


def test_the_forwarded_body_is_what_was_validated_and_session_id_is_removed() -> None:
    request = analyze(raw(session_id="trial-1", temperature=0.5, stop_sequences=["x"]))
    forwarded = json.loads(request.forward_body)
    assert "session_id" not in forwarded and forwarded["temperature"] == 0.5
    assert request.session_id == "trial-1"
    assert request.body_sha256 and len(request.body_sha256) == 64


def test_the_byte_bound_covers_the_raw_request_plus_a_fixed_overhead() -> None:
    body = raw(messages=[{"role": "user", "content": "é" * 1000}])
    request = analyze(body, fallback_overhead_tokens=500)
    assert request.byte_bound_tokens == len(body) + 500
    # Every token covers at least one byte of the text it was cut from, and the JSON syntax adds
    # bytes that are not tokenized: the body is longer than the text, so the bound holds.
    assert len(body) >= len("é" * 1000)


def test_only_custom_tools_are_accepted() -> None:
    tool = {"name": "calc", "input_schema": {"type": "object"}, "description": "d"}
    assert analyze(raw(tools=[tool])).n_messages == 1
    assert analyze(raw(tools=[{**tool, "type": "custom"}]))
    with pytest.raises(Refusal, match="typed tool"):
        analyze(raw(tools=[{"type": "bash_20250124", "name": "bash"}]))


@pytest.mark.parametrize("version", ["2023-06-01", "2026-10-21"])
def test_anthropic_version_is_passed_when_well_formed_and_listed(version: str) -> None:
    # 2023-06-01 is what LiteLLM sends; any other version needs the configuration to list it
    # (tests/gateway/test_image_allowance_and_versions.py has the refusals).
    listed = analyze(
        raw(), {"anthropic-version": version}, allowed_anthropic_versions=("2023-06-01", version)
    )
    assert listed.anthropic_version == version
    assert analyze(raw()).anthropic_version == "2023-06-01"
    with pytest.raises(Refusal):
        analyze(raw(), {"anthropic-version": "latest"})


def test_the_beta_allow_list_is_configurable() -> None:
    with pytest.raises(Refusal, match="allow-list"):
        analyze(raw(), {"anthropic-beta": "new-thing-2027-01-01"})
    ok = analyze(
        raw(),
        {"anthropic-beta": "new-thing-2027-01-01, effort-2025-11-24"},
        allowed_betas=("new-thing-2027-01-01", "effort-2025-11-24"),
    )
    assert ok.anthropic_beta == ("new-thing-2027-01-01", "effort-2025-11-24")


def test_the_session_id_must_be_a_short_identifier() -> None:
    with pytest.raises(Refusal):
        analyze(raw(session_id="a b"))
    with pytest.raises(Refusal):
        analyze(raw(session_id=5))
    with pytest.raises(Refusal):
        analyze(raw(session_id="x" * 200))


# -------------------------------------------------------------------------------- bounds


def test_the_input_bound_uses_the_count_only_when_it_is_below_the_byte_bound() -> None:
    assert input_token_bound(
        byte_bound=9000, counted=None, margin_factor=D("1.1"), margin_tokens=512
    ) == (9000, "bytes")
    assert input_token_bound(
        byte_bound=9000, counted=1000, margin_factor=D("1.1"), margin_tokens=512
    ) == (1612, "count_tokens")
    assert input_token_bound(
        byte_bound=1000, counted=1000, margin_factor=D("1.1"), margin_tokens=512
    ) == (1000, "bytes")
    # Rounded up, never down.
    assert (
        input_token_bound(byte_bound=10**6, counted=1, margin_factor=D("1.1"), margin_tokens=0)[0]
        == 2
    )


def test_price_usage_prices_each_field_at_its_own_rate_and_flags_the_unmodelled() -> None:
    api = {
        "input_tokens": 1000,
        "output_tokens": 100,
        "cache_read_input_tokens": 4000,
        "cache_creation_input_tokens": 600,
        "cache_creation": {"ephemeral_5m_input_tokens": 500, "ephemeral_1h_input_tokens": 100},
        "service_tier": "standard",
        "speed": "standard",
        "inference_geo": "global",
        "server_tool_use": {"web_search_requests": 0},
    }
    actual = price_usage(PRICES, "claude-opus-5-5", api)
    assert actual.unmodelled == ()
    assert actual.usage == Usage(1000, 100, 4000, 500, 100)
    expected = (
        D(1000) * 4 + D(4000) * D("0.2") + D(500) * 5 + D(100) * 8 + D(100) * 20
    ) / 1_000_000
    assert actual.cost == expected
    assert price_usage(PRICES, "claude-opus-5-5", {**api, "speed": "fast"}).unmodelled == ("speed",)
    assert price_usage(
        PRICES, "claude-opus-5-5", {**api, "server_tool_use": {"web_search_requests": 1}}
    ).unmodelled == ("server_tool_use",)
    assert price_usage(
        PRICES, "claude-opus-5-5", {**api, "inference_geo": "us"}
    ).cost == expected * D("1.1")


def test_haiku_prices_a_long_prompt_at_the_long_prompt_rates() -> None:
    short = price_usage(
        PRICES, "claude-haiku-5-5", {"input_tokens": 100_000, "output_tokens": 1000}
    )
    long = price_usage(PRICES, "claude-haiku-5-5", {"input_tokens": 100_001, "output_tokens": 1000})
    assert short.cost == (D(100_000) * D("0.10") + D(1000) * D("0.50")) / 1_000_000
    assert long.cost == (D(100_001) * D("0.50") + D(1000) * D("2.50")) / 1_000_000


def test_same_model_recognises_aliases_and_dated_snapshots() -> None:
    from cascadebench.gateway.bounds import same_model

    assert same_model(PRICES, "claude-opus-5-5", "claude-opus-5-5")
    assert same_model(PRICES, "claude-opus-5-5", "anthropic/claude-opus-5-5")
    assert same_model(PRICES, "claude-opus-5-5", "claude-opus-5-5-20261101")
    assert not same_model(PRICES, "claude-opus-5-5", "claude-opus-5-5-latest")
    assert not same_model(PRICES, "claude-opus-5-5", "claude-opus-5")
    assert not same_model(PRICES, "claude-opus-5-5", "claude-sonnet-5-5")
    assert not same_model(PRICES, "claude-opus-5-5", "unknown")
