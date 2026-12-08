"""Unit tests for the hardening of docs/reviews/gateway_review.md: one test per fixed finding."""

from __future__ import annotations

import json
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest
from filelock import FileLock
from gwsupport import MODELS, PRICING_PATH

from cascadebench.budget import load_price_table
from cascadebench.gateway import ConfigError, GatewayConfig, Refusal, StartupError
from cascadebench.gateway.bounds import KNOWN_USAGE_KEYS, input_token_bound, price_usage
from cascadebench.gateway.request import (
    DEFAULT_SESSION_KEY,
    analyze_request,
    session_key,
    session_unit_part,
)
from cascadebench.gateway.server import acquire_instance_lock

D = Decimal
PRICES = load_price_table(PRICING_PATH)


def config(tmp_path: Path, **overrides: object) -> GatewayConfig:
    values: dict[str, object] = {
        "experiment": "pilot",
        "ledger": tmp_path / "ledger" / "ledger.jsonl",
        "ceiling_usd": D("17"),
        "per_request_cap_usd": D("3"),
        "models": MODELS,
        "api_key_env": "SOME_KEY",
    }
    values.update(overrides)
    return GatewayConfig(**values)  # type: ignore[arg-type]


def body(**fields: object) -> bytes:
    base: dict[str, object] = {
        "model": "claude-opus-5-5",
        "max_tokens": 100,
        "messages": [{"role": "user", "content": "hi"}],
    }
    base.update(fields)
    return json.dumps(base).encode()


# ------------------------------------------------------------------ session keys


@pytest.mark.parametrize(
    ("client", "key"),
    [
        (None, DEFAULT_SESSION_KEY),
        ("trial-1", "trial-1"),
        ("0b8f2f9e-5c1d-4e0a-9c3a-1d2e3f4a5b6c", "0b8f2f9e-5c1d-4e0a-9c3a-1d2e3f4a5b6c"),
        ("abc-cont-2", "abc"),
        ("abc-cont-12", "abc"),
        ("abc-summarization-3-summary", "abc"),
        ("abc-summarization-3-questions", "abc"),
        ("abc-cont-1-summarization-2-answers", "abc"),
        ("-cont-1", DEFAULT_SESSION_KEY),
        ("a-continue-1", "a-continue-1"),  # only the exact markers of Terminus-2
        ("job/1/trial", "job/1/trial"),
    ],
)
def test_the_session_key_is_the_trial_a_terminus_2_id_belongs_to(
    client: str | None, key: str
) -> None:
    assert session_key(client) == key


def test_a_session_key_is_one_path_segment_of_a_ledger_unit() -> None:
    assert session_unit_part("job/1/trial") == "job~1~trial"
    assert "/" not in session_unit_part(session_key("a/b-cont-1"))


def test_a_malformed_session_header_is_no_session_and_the_body_field_wins(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    plain = analyze_request(body(), {"x-session-id": "ok-1"}, config=cfg, prices=PRICES)
    assert (plain.client_session, plain.session_key) == ("ok-1", "ok-1")
    bad = analyze_request(body(), {"x-session-id": "not valid!"}, config=cfg, prices=PRICES)
    assert (bad.client_session, bad.session_key) == (None, DEFAULT_SESSION_KEY)
    both = analyze_request(
        body(session_id="from-body-cont-1"),
        {"x-session-id": "from-header"},
        config=cfg,
        prices=PRICES,
    )
    assert (both.client_session, both.session_key) == ("from-body-cont-1", "from-body")


# ---------------------------------------------------------------------- G3: content


def messages(*blocks: dict) -> bytes:  # type: ignore[type-arg]
    return body(messages=[{"role": "user", "content": list(blocks)}])


def analyze(raw: bytes, cfg: GatewayConfig):  # type: ignore[no-untyped-def]
    return analyze_request(raw, {}, config=cfg, prices=PRICES)


def refused(raw: bytes, cfg: GatewayConfig) -> str:
    with pytest.raises(Refusal) as caught:
        analyze(raw, cfg)
    return caught.value.code


def test_text_and_tool_blocks_are_the_default(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    ok = messages(
        {"type": "text", "text": "a"},
        {"type": "tool_use", "id": "t", "name": "n", "input": {}},
        {"type": "tool_result", "tool_use_id": "t", "content": "plain"},
        {"type": "tool_result", "tool_use_id": "t", "content": [{"type": "text", "text": "x"}]},
        {"type": "thinking", "thinking": "h", "signature": "s"},
        {"type": "redacted_thinking", "data": "d"},
    )
    assert analyze(ok, cfg).n_messages == 1


def test_an_image_or_a_document_needs_the_owner_to_allow_the_type(tmp_path: Path) -> None:
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AA"}}
    assert refused(messages(image), config(tmp_path)) == "unsupported_option"
    allowed = config(tmp_path, allowed_content_types=("text", "image", "document"))
    assert analyze(messages(image), allowed).model == "claude-opus-5-5"
    # ... but never one the provider fetches, and never a PDF
    for source in (
        {"type": "url", "url": "https://example.invalid/a.png"},
        {"type": "file", "file_id": "file_1"},
    ):
        assert refused(messages({"type": "image", "source": source}), allowed) == (
            "unsupported_option"
        )
    pdf = {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}
    assert refused(messages({"type": "document", "source": pdf}), allowed) == "unsupported_option"
    text_doc = {"type": "text", "media_type": "text/plain", "data": "hello"}
    assert analyze(messages({"type": "document", "source": text_doc}), allowed).n_messages == 1
    nested = {"type": "content", "content": [{"type": "text", "text": "x"}]}
    assert analyze(messages({"type": "document", "source": nested}), allowed).n_messages == 1
    bad_nested = {"type": "content", "content": [{"type": "image", "source": {"type": "url"}}]}
    assert refused(messages({"type": "document", "source": bad_nested}), allowed) == (
        "unsupported_option"
    )


def test_blocks_nested_in_a_tool_result_are_checked_too(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    nested = {
        "type": "tool_result",
        "tool_use_id": "t",
        "content": [{"type": "document", "source": {"type": "url", "url": "https://x.invalid"}}],
    }
    assert refused(messages(nested), cfg) == "unsupported_option"
    deep: object = [{"type": "text", "text": "x"}]
    for _ in range(8):
        deep = [{"type": "tool_result", "tool_use_id": "t", "content": deep}]
    assert refused(body(messages=[{"role": "user", "content": deep}]), cfg) in (
        "bad_request",
        "unsupported_option",
    )


def test_system_blocks_must_be_text(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    assert analyze(body(system=[{"type": "text", "text": "s"}]), cfg).model == "claude-opus-5-5"
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A"}}
    assert refused(body(system=[image]), cfg) == "unsupported_option"


def test_an_unknown_or_unlisted_content_type_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        config(tmp_path, allowed_content_types=("text", "web_search_tool_result"))
    with pytest.raises(ConfigError):
        config(tmp_path, allowed_content_types=())


def test_the_bytes_of_output_config_are_added_to_the_count_based_bound(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    request = analyze(
        body(output_config={"format": {"type": "json_schema", "schema": schema}}), cfg
    )
    expected = len(json.dumps({"format": {"type": "json_schema", "schema": schema}}).encode())
    assert request.uncounted_bytes == expected > 0
    assert analyze(body(), cfg).uncounted_bytes == 0
    plain, source = input_token_bound(
        byte_bound=10**9, counted=100, margin_factor=D("1.1"), margin_tokens=512
    )
    extra, _ = input_token_bound(
        byte_bound=10**9, counted=100, margin_factor=D("1.1"), margin_tokens=512, extra_tokens=700
    )
    assert source == "count_tokens" and extra == plain + 700
    capped, source = input_token_bound(
        byte_bound=800, counted=100, margin_factor=D("1.1"), margin_tokens=512, extra_tokens=700
    )
    assert (capped, source) == (800, "bytes")  # still never above the byte bound


# ---------------------------------------------------------------- G2: usage fields


def priced(**usage: object):  # type: ignore[no-untyped-def]
    base = {"input_tokens": 10, "output_tokens": 5}
    base.update(usage)
    return price_usage(PRICES, "claude-opus-5-5", base)


def test_the_documented_usage_keys_are_modelled() -> None:
    assert not priced().unmodelled
    documented = {
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0},
        "service_tier": "standard",
        "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0},
        "inference_geo": "global",
        "speed": "standard",
        "output_tokens_details": {"thinking_tokens": 3},
        "iterations": [],
    }
    assert set(documented) | {"input_tokens", "output_tokens"} == KNOWN_USAGE_KEYS
    assert not priced(**documented).unmodelled


def test_a_usage_key_that_is_not_documented_is_unmodelled_not_zero() -> None:
    result = priced(search_result_tokens=9000)
    assert any("search_result_tokens" in item for item in result.unmodelled)
    assert any(
        "ephemeral_24h" in item
        for item in priced(
            cache_creation_input_tokens=0,
            cache_creation={
                "ephemeral_5m_input_tokens": 0,
                "ephemeral_1h_input_tokens": 0,
                "ephemeral_24h_input_tokens": 5,
            },
        ).unmodelled
    )


# ----------------------------------------------------------------- G1: the lock


def test_the_single_instance_lock_belongs_to_the_ledger_and_the_experiment(tmp_path: Path) -> None:
    here = config(tmp_path, state_dir=tmp_path / "a")
    elsewhere = config(tmp_path, state_dir=tmp_path / "b")
    assert here.lock_path == elsewhere.lock_path
    assert here.lock_path.parent == (tmp_path / "ledger").resolve()
    assert config(tmp_path, experiment="other").lock_path != here.lock_path
    other_ledger = config(tmp_path, ledger=tmp_path / "second" / "ledger.jsonl")
    assert other_ledger.lock_path != here.lock_path
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "ledger", target_is_directory=True)
    assert config(tmp_path, ledger=link / "ledger.jsonl").lock_path == here.lock_path
    assert here.run_dir != elsewhere.run_dir  # state_dir still decides where the rest lives


# ------------------------------------------------------------ the dead knob is gone


def test_a_knob_that_never_did_anything_is_no_longer_accepted(tmp_path: Path) -> None:
    toml = (
        "[gateway]\nexperiment = 'p'\nledger = 'l.jsonl'\nceiling_usd = '17'\n"
        "per_request_cap_usd = '2'\nmodels = ['claude-opus-5-5']\napi_key_env = 'K'\n"
        "max_count_requests_per_minute = 5\n"
    )
    with pytest.raises(ConfigError, match="unknown key"):
        GatewayConfig.from_toml(toml, base_dir=tmp_path)


# --------------------------------------------------------- G12: a null cache split


def test_g12_a_null_or_absent_cache_split_is_priced_at_the_one_hour_rate() -> None:
    base = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 1000}
    absent = price_usage(PRICES, "claude-opus-5-5", dict(base))
    null = price_usage(PRICES, "claude-opus-5-5", {**base, "cache_creation": None})
    for result in (absent, null):
        assert (
            result.usage.cache_write_1h_tokens == 1000 and result.usage.cache_write_5m_tokens == 0
        )
        assert result.cost == D("0.008")  # 1,000 tokens at 8 USD/MTok, not 5
    honest = price_usage(
        PRICES,
        "claude-opus-5-5",
        {
            **base,
            "cache_creation": {"ephemeral_5m_input_tokens": 1000, "ephemeral_1h_input_tokens": 0},
        },
    )
    assert honest.cost == D("0.005")  # a stated split is honoured


# ------------------------------------------------ G13: a status probe vs a starting gateway


def test_g13_a_start_that_coincides_with_a_status_probe_waits_instead_of_failing(
    tmp_path: Path,
) -> None:
    cfg = config(tmp_path)
    cfg.lock_path.parent.mkdir(parents=True)
    holding = threading.Event()

    def probe() -> None:  # what gateway_is_running does: hold the lock for an instant
        with FileLock(str(cfg.lock_path)):
            holding.set()
            time.sleep(0.4)

    thread = threading.Thread(target=probe)
    thread.start()
    assert holding.wait(10)
    started = time.monotonic()
    lock = acquire_instance_lock(cfg)  # refused at once before the review; now waits and wins
    lock.release()
    thread.join(10)
    assert 0.2 < time.monotonic() - started < 2.0


def test_g13_a_real_second_gateway_is_still_refused(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    cfg.lock_path.parent.mkdir(parents=True)
    held = FileLock(str(cfg.lock_path))
    held.acquire()
    try:
        started = time.monotonic()
        with pytest.raises(StartupError, match="already serves"):
            acquire_instance_lock(cfg)
        assert time.monotonic() - started < 10
    finally:
        held.release()


# ----------------------------------------------------- a ledger unit stays within its limit


def test_the_longest_unit_the_gateway_builds_fits_the_ledgers_name_limit() -> None:
    """``gw/<8>/<8>/<model>/<128-character key>`` for the longest priced model id."""
    longest_model = max(len(model) for model in PRICES.model_ids)
    assert 3 + 8 + 1 + 8 + 1 + longest_model + 1 + 128 <= 200


def test_the_phantom_spend_bound_is_validated(tmp_path: Path) -> None:
    assert config(tmp_path).max_uncertain_spend_usd is None
    assert config(tmp_path, max_uncertain_spend_usd=D("2")).max_uncertain_spend_usd == D("2")
    for bad in (D("0"), D("-1"), D("18")):
        with pytest.raises(ConfigError):
            config(tmp_path, max_uncertain_spend_usd=bad)
