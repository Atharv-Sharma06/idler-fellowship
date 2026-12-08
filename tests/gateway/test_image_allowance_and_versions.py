"""Inline images are charged by their pixels, and only listed API versions pass.

Independent review, second round: R2-F1 (with ``image`` allowed, the byte bound of a request was
below the tokens of small, highly compressed images: the bound is per request, the image charge per
image) and the observation that the gateway forwarded whatever ``anthropic-version`` the client sent
(2026-10-21 rejects ``temperature``, ``top_p`` and ``top_k`` on every model, and every bound of the
gateway was checked against the 2023-06-01 that LiteLLM sends).  Nothing here contacts a provider:
the fake provider of the test suite answers.
"""

from __future__ import annotations

import base64
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from gwsupport import MODELS, Harness

from cascadebench.budget import PriceTable, load_price_table
from cascadebench.gateway import ConfigError, GatewayConfig, Refusal, load_config
from cascadebench.gateway.bounds import MIN_IMAGE_ALLOWANCE_TOKENS, input_token_bound
from cascadebench.gateway.config import DEFAULT_ANTHROPIC_VERSIONS
from cascadebench.gateway.request import analyze_request

D = Decimal
PRICES: PriceTable = load_price_table(
    Path(__file__).resolve().parents[2] / "configs" / "pricing.toml"
)
#: A few bytes that stand for an image: what the bytes say about the tokens is nothing at all.
TINY = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * 40).decode()
#: One 1,568 x 1,568 image at ceil(1568 / 28) squared tokens (the lossless one-colour WebP of the
#: reviewer's test is about 150 bytes).
TOKENS_OF_ONE_BIG_IMAGE = 56 * 56
WITH_IMAGES = ("text", "tool_use", "tool_result", "image", "document")


def config(**overrides: Any) -> GatewayConfig:
    values: dict[str, Any] = {
        "experiment": "pilot",
        "ledger": Path("/tmp/none/ledger.jsonl"),
        "ceiling_usd": D("17"),
        "per_request_cap_usd": D("3"),
        "models": MODELS,
        "api_key_env": "X_KEY",
        "count_tokens": "off",
    }
    values.update(overrides)
    return GatewayConfig(**values)


def image(data: str = TINY, **source: Any) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": data, **source},
    }


def raw(content: Any = "hi") -> bytes:
    return json.dumps(
        {
            "model": "claude-opus-5-5",
            "max_tokens": 100,
            "messages": [{"role": "user", "content": content}],
        }
    ).encode()


def analyze(body: bytes, headers: dict[str, str] | None = None, **cfg: Any):  # type: ignore[no-untyped-def]
    return analyze_request(body, headers or {}, config=config(**cfg), prices=PRICES)


# ------------------------------------------------------------------------------------- images


def test_images_are_off_by_default() -> None:
    with pytest.raises(Refusal, match="not accepted"):
        analyze(raw([image()]))


def test_the_default_allowance_is_the_most_one_image_can_cost() -> None:
    assert MIN_IMAGE_ALLOWANCE_TOKENS == 4_784
    assert config().image_allowance_tokens == MIN_IMAGE_ALLOWANCE_TOKENS


@pytest.mark.parametrize("count", [1, 2, 7, 60])
def test_every_inline_image_adds_the_allowance_to_the_byte_bound(count: int) -> None:
    body = raw([image()] * count)
    analyzed = analyze(body, allowed_content_types=WITH_IMAGES)
    overhead = config().fallback_overhead_tokens
    assert analyzed.images == count
    assert analyzed.byte_bound_tokens == len(body) + overhead + count * MIN_IMAGE_ALLOWANCE_TOKENS


def test_a_configured_allowance_above_the_floor_is_the_one_used() -> None:
    body = raw([image(), image(), image()])
    analyzed = analyze(body, allowed_content_types=WITH_IMAGES, image_allowance_tokens=6_000)
    assert analyzed.byte_bound_tokens == len(body) + config().fallback_overhead_tokens + 3 * 6_000


def test_a_request_without_images_is_bounded_as_before() -> None:
    body = raw("é" * 1000)
    analyzed = analyze(body, allowed_content_types=WITH_IMAGES)
    assert analyzed.images == 0
    assert analyzed.byte_bound_tokens == len(body) + config().fallback_overhead_tokens


def test_text_blocks_and_tool_blocks_are_not_images() -> None:
    content = [
        {"type": "text", "text": "image"},
        {"type": "tool_use", "id": "t1", "name": "image", "input": {"type": "image"}},
    ]
    assert analyze(raw(content), allowed_content_types=WITH_IMAGES).images == 0


def test_images_nested_in_tool_results_and_documents_are_counted_too() -> None:
    nested = [
        {"type": "tool_result", "tool_use_id": "t1", "content": [image(), image()]},
        image(),
        {
            "type": "document",
            "source": {"type": "content", "content": [image(), {"type": "text", "text": "x"}]},
        },
        {"type": "tool_result", "tool_use_id": "t2", "content": "plain text, no image"},
    ]
    body = raw(nested)
    analyzed = analyze(body, allowed_content_types=WITH_IMAGES)
    assert analyzed.images == 4
    expected = len(body) + config().fallback_overhead_tokens + 4 * MIN_IMAGE_ALLOWANCE_TOKENS
    assert analyzed.byte_bound_tokens == expected


def test_images_in_several_messages_are_all_counted() -> None:
    body = json.dumps(
        {
            "model": "claude-opus-5-5",
            "max_tokens": 100,
            "messages": [
                {"role": "user", "content": [image(), image()]},
                {"role": "assistant", "content": "seen"},
                {"role": "user", "content": [image()]},
            ],
        }
    ).encode()
    assert analyze(body, allowed_content_types=WITH_IMAGES).images == 3


def test_an_image_the_provider_fetches_is_refused_whatever_the_allowance() -> None:
    by_url = {"type": "image", "source": {"type": "url", "url": "https://example.test/a.png"}}
    stored = {"type": "image", "source": {"type": "file", "file_id": "file_x"}}
    for block in (by_url, stored, {"type": "image"}):
        with pytest.raises(Refusal, match="inline base64"):
            analyze(raw([block]), allowed_content_types=WITH_IMAGES, image_allowance_tokens=99_999)


def test_a_pdf_is_refused_whatever_the_allowance() -> None:
    pdf = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf"}}
    with pytest.raises(Refusal, match="plain text"):
        analyze(raw([pdf]), allowed_content_types=WITH_IMAGES)


def test_the_reviewers_scenario_a_flood_of_tiny_images_is_bounded() -> None:
    """R2-F1: 60 images whose bytes are almost nothing still cost 60 x their pixel tokens."""
    body = raw([image()] * 60)
    analyzed = analyze(body, allowed_content_types=WITH_IMAGES)
    assert analyzed.byte_bound_tokens >= 60 * TOKENS_OF_ONE_BIG_IMAGE
    assert len(body) + config().fallback_overhead_tokens < 60 * TOKENS_OF_ONE_BIG_IMAGE  # before


def test_the_allowance_keeps_the_providers_own_count_from_being_capped_below_it() -> None:
    """With the count endpoint, the byte bound is still the ceiling of the input bound."""
    count = 20
    body = raw([image()] * count)
    analyzed = analyze(body, allowed_content_types=WITH_IMAGES)
    real = count * TOKENS_OF_ONE_BIG_IMAGE  # what the provider's count endpoint would say
    margin = {"margin_factor": D("1.10"), "margin_tokens": 512}
    bound, source = input_token_bound(byte_bound=analyzed.byte_bound_tokens, counted=real, **margin)
    assert source == "count_tokens" and bound >= real
    # The byte bound without the allowance caps the same count below the real prompt: the case
    # R2-F1 describes (the bound is per request, the image charge per image).
    without = len(body) + config().fallback_overhead_tokens
    capped, capped_source = input_token_bound(byte_bound=without, counted=real, **margin)
    assert capped_source == "bytes" and capped < real


# --------------------------------------------------------------- through the running gateway


def test_the_running_gateway_reserves_for_the_images_of_a_request(start_gateway: Any) -> None:
    h = start_gateway(allowed_content_types=WITH_IMAGES, count_tokens="off")
    body = json.dumps(h.body(messages=[{"role": "user", "content": [image()] * 3}])).encode()
    assert h.post(body).status_code == 200
    record = h.log()[-1]
    expected = len(body) + h.config.fallback_overhead_tokens + 3 * MIN_IMAGE_ALLOWANCE_TOKENS
    assert record["input_bound_source"] == "bytes" and record["input_bound_tokens"] == expected


def test_a_flood_of_images_is_too_costly_before_anything_is_forwarded(start_gateway: Any) -> None:
    """60 images x 4,784 tokens bound the prompt at 287,000+ tokens: over a 0.05 USD request cap."""
    h = start_gateway(
        allowed_content_types=WITH_IMAGES, count_tokens="off", per_request_cap_usd=D("0.05")
    )
    body = json.dumps(h.body(messages=[{"role": "user", "content": [image()] * 60}])).encode()
    response = h.post(body)
    assert response.status_code == 401
    assert response.headers["x-cascadebench-refusal"] == "request_too_costly"
    assert h.mock.total_requests == 0 and h.spent() == 0 and h.reserved() == 0


# ------------------------------------------------------------------------- the configuration


def test_an_allowance_below_the_most_one_image_can_cost_is_refused() -> None:
    for value in (0, 1, 1_568, MIN_IMAGE_ALLOWANCE_TOKENS - 1):
        with pytest.raises(ConfigError, match="image_allowance_tokens must be at least 4784"):
            config(image_allowance_tokens=value)
    assert config(image_allowance_tokens=MIN_IMAGE_ALLOWANCE_TOKENS).image_allowance_tokens == (
        4_784
    )
    assert config(image_allowance_tokens=100_000).image_allowance_tokens == 100_000


GOOD = """
[gateway]
experiment = "pilot-1"
ledger = "state/ledger.jsonl"
ceiling_usd = "17"
per_request_cap_usd = "2.5"
models = ["claude-opus-5-5"]
api_key_env = "CASCADEBENCH_ANTHROPIC_API_KEY"
"""


def load(tmp_path: Path, extra: str = "") -> GatewayConfig:
    path = tmp_path / "gateway.toml"
    path.write_text(GOOD + extra, encoding="utf-8")
    return load_config(path)


def test_the_toml_keys_are_read_and_checked(tmp_path: Path) -> None:
    default = load(tmp_path)
    assert default.image_allowance_tokens == MIN_IMAGE_ALLOWANCE_TOKENS
    assert default.allowed_anthropic_versions == DEFAULT_ANTHROPIC_VERSIONS == ("2023-06-01",)
    changed = load(
        tmp_path,
        'image_allowance_tokens = 6000\nallowed_anthropic_versions = ["2023-06-01", "2026-10-21"]\n',
    )
    assert changed.image_allowance_tokens == 6_000
    assert changed.allowed_anthropic_versions == ("2023-06-01", "2026-10-21")
    with pytest.raises(ConfigError, match="at least 4784"):
        load(tmp_path, "image_allowance_tokens = 4000\n")
    for bad in ('"6000"', "true", "6000.5", "[6000]"):
        with pytest.raises(ConfigError, match="image_allowance_tokens must be an integer"):
            load(tmp_path, f"image_allowance_tokens = {bad}\n")


def test_the_public_summary_shows_both_settings(tmp_path: Path) -> None:
    summary = load(tmp_path, 'allowed_anthropic_versions = ["2023-06-01"]\n').public_summary()
    assert summary["image_allowance_tokens"] == MIN_IMAGE_ALLOWANCE_TOKENS
    assert summary["allowed_anthropic_versions"] == ["2023-06-01"]


# ------------------------------------------------------------------------------- the versions


@pytest.mark.parametrize("version", ["2026-10-21", "2023-01-01", "2024-10-22", "2099-12-31"])
def test_a_version_that_is_not_listed_is_refused_by_default(version: str) -> None:
    with pytest.raises(Refusal) as raised:
        analyze(raw(), {"anthropic-version": version})
    assert raised.value.code == "unsupported_version"
    assert version in str(raised.value) and "2023-06-01" in str(raised.value)


def test_the_version_litellm_sends_passes_with_or_without_the_header() -> None:
    assert analyze(raw(), {"anthropic-version": "2023-06-01"}).anthropic_version == "2023-06-01"
    assert analyze(raw(), {"anthropic-version": " 2023-06-01 "}).anthropic_version == "2023-06-01"
    assert analyze(raw()).anthropic_version == "2023-06-01"


def test_a_malformed_version_is_a_bad_request_not_an_unsupported_one() -> None:
    for text in ("latest", "2023-6-1", "20230601", "2023-06-01x", ""):
        with pytest.raises(Refusal) as raised:
            analyze(raw(), {"anthropic-version": text})
        assert raised.value.code == "bad_request", text


def test_a_configuration_can_list_more_versions_and_only_those() -> None:
    both = ("2023-06-01", "2026-10-21")
    for version in both:
        listed = analyze(raw(), {"anthropic-version": version}, allowed_anthropic_versions=both)
        assert listed.anthropic_version == version
    with pytest.raises(Refusal) as raised:
        analyze(raw(), {"anthropic-version": "2025-01-01"}, allowed_anthropic_versions=both)
    assert raised.value.code == "unsupported_version"


def test_a_request_without_the_header_is_sent_as_2023_06_01_and_that_must_be_listed() -> None:
    with pytest.raises(Refusal) as raised:
        analyze(raw(), allowed_anthropic_versions=("2026-10-21",))
    assert raised.value.code == "unsupported_version"


@pytest.mark.parametrize("bad", [(), ("latest",), ("2023-6-1",), ("2023-06-01", "soon"), ("",)])
def test_the_list_of_versions_must_be_dates_and_not_empty(bad: tuple[str, ...]) -> None:
    with pytest.raises(ConfigError, match="allowed_anthropic_versions"):
        config(allowed_anthropic_versions=bad)


def test_the_toml_list_of_versions_must_be_a_list_of_strings(tmp_path: Path) -> None:
    for bad in ('"2023-06-01"', "[5]", "[[1]]", "[]", '["latest"]'):
        with pytest.raises(ConfigError, match="allowed_anthropic_versions"):
            load(tmp_path, f"allowed_anthropic_versions = {bad}\n")


# ------------------------------------------------------------------- through the running gateway


def test_the_running_gateway_forwards_nothing_for_an_unlisted_version(gateway: Harness) -> None:
    response = gateway.post(headers={"anthropic-version": "2026-10-21"})
    assert response.status_code == 401
    assert response.headers["x-cascadebench-refusal"] == "unsupported_version"
    assert "unsupported_version" in response.json()["error"]["message"]
    assert gateway.mock.total_requests == 0 and gateway.mock.counts == []
    assert gateway.spent() == 0 and gateway.reserved() == 0
    last = gateway.log()[-1]
    assert last["refusal"] == "unsupported_version" and last["outcome"] == "refused"


def test_the_running_gateway_sends_2023_06_01_to_the_provider(gateway: Harness) -> None:
    assert gateway.post().status_code == 200
    assert gateway.mock.messages[0].headers["anthropic-version"] == "2023-06-01"


def test_a_version_the_configuration_lists_is_forwarded_as_the_client_sent_it(
    start_gateway: Any,
) -> None:
    wider = start_gateway(allowed_anthropic_versions=("2023-06-01", "2026-10-21"))
    assert wider.post(headers={"anthropic-version": "2026-10-21"}).status_code == 200
    assert wider.mock.messages[-1].headers["anthropic-version"] == "2026-10-21"
    refused = wider.post(headers={"anthropic-version": "2025-05-05"})
    assert refused.status_code == 401
    assert refused.headers["x-cascadebench-refusal"] == "unsupported_version"
    assert wider.mock.total_requests == 1
