"""Second independent review of the gateway: worst-case arithmetic, settlement, request surface.

Offline: a fake provider on 127.0.0.1, temporary ledgers, a fake key.  See
docs/reviews/gateway_independent_review.md (R2-*).
"""

# ruff: noqa: F405

from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_review_gateway_support import *  # noqa: F403

from cascadebench.budget import Ledger, load_price_table
from cascadebench.gateway.bounds import price_usage, worst_case_cost
from cascadebench.gateway.request import analyze_request

ROOT = Path(__file__).resolve().parents[2]
PRICES = load_price_table(ROOT / "configs" / "pricing.toml")
PILOT_MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")
#: Rates read independently of the code (configs/pricing.toml, USD per million tokens):
#: input, output, 5-minute write, 1-hour write, cache read.
SONNET = (D("2"), D("10"), D("2.50"), D("4"), D("0.10"))


# --------------------------------------------------------------------------- Q1: arithmetic


@pytest.mark.parametrize(
    ("model", "prompt", "max_tokens", "expected"),
    [
        # 100,000 prompt tokens: base card.  (100,000 x 0.20 + 1,000 x 0.50) / 1e6 x 1.1
        ("claude-haiku-5-5", 100_000, 1_000, "0.02255"),
        # one token more: the long-prompt card for every token, output included.
        # (100,001 x 1 + 1,000 x 2.50) / 1e6 x 1.1
        ("claude-haiku-5-5", 100_001, 1_000, "0.1127511"),
        # (10,000 x 4 + 4,096 x 10) / 1e6 x 1.1
        ("claude-sonnet-5-5", 10_000, 4_096, "0.089056"),
        # (866 x 8 + 1,000 x 20) / 1e6 x 1.1 (docs/GATEWAY.md 5.2)
        ("claude-opus-5-5", 866, 1_000, "0.0296208"),
    ],
)
def test_worst_case_by_hand(model: str, prompt: int, max_tokens: int, expected: str) -> None:
    worst = worst_case_cost(PRICES, model, input_tokens=prompt, max_tokens=max_tokens)
    assert worst == D(expected)


@settings(max_examples=300, deadline=None, database=None)
@given(
    model=st.sampled_from(PILOT_MODELS),
    bound=st.integers(0, 250_000),
    max_tokens=st.integers(1, 32_000),
    shares=st.tuples(*(st.integers(0, 1_000) for _ in range(4))),
    output_share=st.integers(0, 1_000),
    geo=st.sampled_from([None, "global", "us", "not_available"]),
    split=st.booleans(),
)
def test_no_usage_within_the_bounds_costs_more_than_the_default_reservation(
    model: str,
    bound: int,
    max_tokens: int,
    shares: tuple[int, int, int, int],
    output_share: int,
    geo: str | None,
    split: bool,
) -> None:
    total = sum(shares) or 1
    parts = [bound * share // total for share in shares]
    uncached, read, write_5m, write_1h = parts
    output = max_tokens * output_share // 1_000
    reply = usage(
        uncached, output, cache_read=read, cache_write_5m=write_5m, cache_write_1h=write_1h
    )
    if geo is not None:
        reply["inference_geo"] = geo
    if not split:
        del reply["cache_creation"]
    actual = price_usage(PRICES, model, reply)
    assert not actual.unmodelled
    assert actual.cost <= worst_case_cost(PRICES, model, input_tokens=bound, max_tokens=max_tokens)


def test_us_inference_at_the_ceiling_with_the_default_margin(start_gateway: Factory) -> None:
    """Candidate I01 with the shipped multiplier (1.10): a US-routed answer that uses the whole
    bound costs exactly the reservation, and the ledger ends at the ceiling, not above it."""
    body = (
        b'{"model":"claude-opus-5-5","max_tokens":1000,"messages":[{"role":"user","content":"x"}]}'
    )
    bound = len(body) + 8192
    reservation = (D(bound) * 8 + D(1000) * 20) / 1_000_000 * D("1.1")

    def already_spent(ledger: Ledger) -> None:
        ledger.record_spend(
            experiment=EXPERIMENT,
            unit="prior",
            amount=D(17) - reservation,
            model="claude-opus-5-5",
            source="price_table",
            source_ref="review fixture",
        )

    h = start_gateway(grant="17", limit="17", count_tokens="off", prepare_ledger=already_spent)
    h.mock.script(Reply(usage=usage(0, 1000, cache_write_1h=bound, inference_geo="us")))
    response = h.post(body)
    assert response.status_code == 200
    line = h.log()[-1]
    assert D(line["reserved_usd"]) == reservation == D(line["actual_usd"])
    assert h.spent() == D(17) and h.reserved() == 0


@pytest.mark.parametrize(
    "fields",
    [
        {"fallbacks": "default"},
        {"fallbacks": [{"model": "claude-opus-5-5"}]},
        {"thread": {"id": "thread_review"}},
        {"inference_geo": "us"},
        {"speed": "fast"},
        {"service_tier": "priority"},
        {"container": {"skills": []}},
        {"context_management": {"edits": [{"type": "clear_tool_uses_20250919"}]}},
        {"mcp_servers": [{"type": "url", "url": "https://x.example", "name": "x"}]},
        {"output_config": {"effort": "high", "task_budget": {"type": "tokens", "total": 20000}}},
        {"tools": [{"type": "web_search_20260318", "name": "web_search"}]},
        {"tools": [{"type": "web_fetch_20260318", "name": "web_fetch"}]},
        {"tools": [{"type": "code_execution_20260521", "name": "code_execution"}]},
        {"tools": [{"type": "mcp_toolset", "mcp_server_name": "x"}]},
        {"tools": [{"type": "advisor_20260301", "name": "advisor", "model": "claude-opus-5-5"}]},
        {"thinking": {"type": "adaptive", "block_binding": "x"}},
        {"metadata": {"user_id": "u", "tier": "x"}},
        {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "document", "source": {"type": "file", "file_id": "file_1"}}
                    ],
                }
            ]
        },
    ],
)
def test_price_changing_options_of_the_current_api_are_refused_before_anything_is_sent(
    start_gateway: Factory, fields: dict[str, object]
) -> None:
    h = start_gateway(grant="17")
    response = h.post(**fields)
    assert response.status_code == 401
    assert not h.mock.messages and not h.mock.counts
    assert h.reserved() == 0 and h.spent() == 0


@pytest.mark.parametrize(
    "beta",
    [
        "server-side-fallback-2026-07-01",
        "message-threads-2026-08-12",
        "fast-mode-2026-02-01",
        "task-budgets-2026-03-13",
        "compact-2026-01-12",
    ],
)
def test_price_changing_betas_are_refused(start_gateway: Factory, beta: str) -> None:
    h = start_gateway(grant="17")
    response = h.post(headers={"anthropic-beta": beta})
    assert response.headers["x-cascadebench-refusal"] == "unsupported_beta"
    assert not h.mock.messages and not h.mock.counts


@pytest.mark.parametrize(
    ("tokens", "read", "w5", "w1h", "out"),
    [(1200, 0, 0, 0, 300), (40, 9000, 0, 0, 1), (10, 0, 500, 700, 4000), (0, 0, 0, 3000, 0)],
)
def test_settlement_books_exactly_the_independently_priced_usage(
    start_gateway: Factory, tokens: int, read: int, w5: int, w1h: int, out: int
) -> None:
    h = start_gateway(grant="17")
    h.mock.script(
        Reply(usage=usage(tokens, out, cache_read=read, cache_write_5m=w5, cache_write_1h=w1h))
    )
    assert h.post(model="claude-sonnet-5-5", max_tokens=4096).status_code == 200
    rates = SONNET
    expected = (
        tokens * rates[0] + out * rates[1] + w5 * rates[2] + w1h * rates[3] + read * rates[4]
    ) / 1_000_000
    assert h.spent() == expected
    assert h.reserved() == 0
    assert h.log()[-1]["billing"] == "exact"


@pytest.mark.parametrize(
    "bad",
    [
        {"input_tokens": None},
        {"output_tokens": "12"},
        {"output_tokens": 1.5},
        {"output_tokens": True},
        {"input_tokens": -1},
        {"cache_creation_input_tokens": 5},
    ],
)
def test_malformed_usage_is_booked_at_the_full_reservation(
    start_gateway: Factory, bad: dict[str, object]
) -> None:
    h = start_gateway(grant="17")
    h.mock.script(Reply(usage={**usage(100, 50), **bad}))
    assert h.post().status_code == 200
    line = h.log()[-1]
    assert line["billing"] == "assumed_worst_case"
    assert h.spent() == D(line["reserved_usd"])


def test_the_byte_bound_counts_utf8_bytes_of_the_raw_body(make_config) -> None:
    config = make_config(count_tokens="off")
    text = "é漢字🙂" * 500
    for ensure_ascii in (False, True):
        raw = json.dumps(
            {
                "model": "claude-opus-5-5",
                "max_tokens": 10,
                "messages": [{"role": "user", "content": text}],
            },
            ensure_ascii=ensure_ascii,
        ).encode()
        analyzed = analyze_request(raw, {}, config=config, prices=PRICES)
        assert analyzed.byte_bound_tokens == len(raw) + config.fallback_overhead_tokens
        assert analyzed.byte_bound_tokens >= len(text.encode("utf-8"))
        assert len(analyzed.forward_body) <= len(raw)


def _blank_webp(side: int) -> bytes:
    """A lossless WebP of side x side white pixels: about 150 bytes at 1568 x 1568."""
    image_module = pytest.importorskip("PIL.Image")
    buffer = io.BytesIO()
    image_module.new("L", (side, side), 255).save(buffer, "WEBP", lossless=True)
    return buffer.getvalue()


# REVIEW R2-F1 (fixed): with image allowed, the byte bound was below the image tokens of small,
# highly compressed images (the bound is per request, the image charge per image).  The byte bound
# now adds ``image_allowance_tokens`` for every inline image (docs/GATEWAY.md 5.2).
def test_the_byte_bound_covers_inline_images_when_they_are_allowed(make_config) -> None:
    config = make_config(count_tokens="off", allowed_content_types=("text", "image"))
    image = base64.b64encode(_blank_webp(1568)).decode()
    source = {"type": "base64", "media_type": "image/webp", "data": image}
    block = {"type": "image", "source": source}
    count = 60
    raw = json.dumps(
        {
            "model": "claude-opus-5-5",
            "max_tokens": 10,
            "messages": [{"role": "user", "content": [block] * count}],
        }
    ).encode()
    analyzed = analyze_request(raw, {}, config=config, prices=PRICES)
    # The gateway's own figure (bounds.py): "an image costs at most about 1,600 tokens".
    assert analyzed.byte_bound_tokens >= count * 1_600, (len(image), analyzed.byte_bound_tokens)


# REVIEW R2-F2 (fixed): the same 10 percent was claimed for US routing and for a price rise.
# docs/GATEWAY.md section 3 now says that with US routing nothing is left for a rise.
def test_the_margin_is_not_claimed_twice() -> None:
    text = (ROOT / "docs" / "GATEWAY.md").read_text(encoding="utf-8")
    assert "margin absorbs a small rise" not in text
    assert "reservation margin absorbs" not in text
    assert "is **not** a margin for a price rise" in text
