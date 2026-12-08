"""Billing that cannot be established is booked at the full reservation; failures pass through.

"Uncertain" means: the request may have been sent and processed, and the gateway cannot read a
trustworthy usage report.  The rule is to book the whole reservation as spent.  The tests check
the ledger entry itself (amount and source), not just the balance.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from gwsupport import Harness
from mock_upstream import Hang, Reply, Reset, Stream, Truncated, usage

from cascadebench.budget import CostSource, Spend

D = Decimal
Factory = Callable[..., Harness]


def spends(h: Harness) -> list[Spend]:
    return [entry.body for entry in h.ledger.entries() if isinstance(entry.body, Spend)]


def assert_booked_in_full(h: Harness, *, count: int = 1) -> None:
    booked = spends(h)
    assert len(booked) == count
    for spend in booked:
        assert spend.source is CostSource.ASSUMED_WORST_CASE
    reserved = [
        D(line["reserved_usd"]) for line in h.log() if line["billing"] == "assumed_worst_case"
    ]
    assert sorted(s.amount for s in booked) == sorted(reserved)
    assert h.reserved() == 0
    assert h.spent() == sum(reserved, D(0))


# ----------------------------------------------------------------------- transport failures


def test_a_reset_after_the_request_was_sent_books_the_full_reservation(gateway: Harness) -> None:
    gateway.mock.script(Reset())
    response = gateway.post()
    assert response.status_code == 502
    assert_booked_in_full(gateway)
    (line,) = gateway.log()
    assert line["outcome"] == "uncertain" and line["billing"] == "assumed_worst_case"
    assert D(line["booked_usd"]) == D(line["reserved_usd"]) > 0


def test_a_provider_that_never_answers_times_out_and_books_in_full(start_gateway: Factory) -> None:
    h = start_gateway(request_timeout_s=0.5)
    h.mock.script(Hang(seconds=3))
    started = time.monotonic()
    response = h.post()
    assert response.status_code == 504
    assert time.monotonic() - started < 2.5
    assert_booked_in_full(h)


def test_a_response_cut_in_the_middle_books_in_full(gateway: Harness) -> None:
    gateway.mock.script(Truncated())
    assert gateway.post().status_code == 502
    assert_booked_in_full(gateway)


def test_a_slow_answer_inside_the_timeout_is_settled_exactly(gateway: Harness) -> None:
    gateway.mock.script(Reply(delay=0.4, usage=usage(100, 50)))
    assert gateway.post().status_code == 200
    assert gateway.spent() == D("0.0014")


def test_a_client_that_gives_up_still_has_its_request_settled(gateway: Harness) -> None:
    gateway.mock.script(Reply(delay=1.0, usage=usage(100, 50)))
    impatient = httpx.Client(base_url=gateway.base_url, timeout=0.2, trust_env=False)
    gateway.extra_clients.append(impatient)
    with pytest.raises(httpx.TimeoutException):
        impatient.post(
            "/v1/messages",
            content=json.dumps(gateway.body()),
            headers={"x-api-key": gateway.token, "content-type": "application/json"},
        )
    deadline = time.monotonic() + 10
    while gateway.reserved() != 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    # The provider answered after the client had left; its cost is on the ledger, once.
    assert gateway.reserved() == 0
    assert gateway.spent() == D("0.0014")
    assert len(spends(gateway)) == 1


def test_consecutive_provider_failures_stop_the_gateway(start_gateway: Factory) -> None:
    h = start_gateway(max_consecutive_upstream_failures=3)
    h.mock.script(Reset(), Reset(), Reset())
    assert [h.post().status_code for _ in range(3)] == [502, 502, 502]
    fourth = h.post()
    assert fourth.status_code == 401
    assert fourth.headers["x-cascadebench-refusal"] == "halted"
    assert h.mock.total_requests == 3
    assert h.status()["halted"]


# ----------------------------------------------------------------------- malformed usage


@pytest.mark.parametrize(
    "reply",
    [
        Reply(omit_usage=True),
        Reply(body={"type": "message", "content": []}),
        Reply(body=b"this is not json"),
        Reply(body=[1, 2, 3]),
        Reply(usage={"input_tokens": "100", "output_tokens": 5}),
        Reply(usage={"input_tokens": 100.5, "output_tokens": 5}),
        Reply(usage={"input_tokens": -1, "output_tokens": 5}),
        Reply(usage={"input_tokens": 100}),
        Reply(usage={"input_tokens": None, "output_tokens": None}),
        Reply(usage={"input_tokens": True, "output_tokens": 5}),
        Reply(
            usage={
                "input_tokens": 1,
                "output_tokens": 1,
                "cache_creation_input_tokens": 9,
                "cache_creation": {"ephemeral_5m_input_tokens": 1, "ephemeral_1h_input_tokens": 1},
            }
        ),
        Reply(usage="a lot"),
    ],
    ids=[
        "no-usage",
        "no-usage-field",
        "not-json",
        "json-list",
        "string-count",
        "float-count",
        "negative-count",
        "no-output-count",
        "null-counts",
        "bool-count",
        "cache-split-disagrees",
        "usage-not-an-object",
    ],
)
def test_malformed_usage_books_the_full_reservation(gateway: Harness, reply: Reply) -> None:
    gateway.mock.script(reply)
    response = gateway.post()
    assert response.status_code == 200  # the provider's answer is passed through unchanged
    assert_booked_in_full(gateway)


def test_unmodelled_usage_books_in_full_and_stops_the_gateway(gateway: Harness) -> None:
    gateway.mock.script(Reply(usage=usage(100, 50, speed="fast")))
    assert gateway.post().status_code == 200
    assert_booked_in_full(gateway)
    assert gateway.status()["halted"] is not None
    again = gateway.post()
    assert again.headers["x-cascadebench-refusal"] == "halted"
    assert gateway.mock.total_requests == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"service_tier": "priority"},
        {"service_tier": "batch"},
        {"speed": "fast"},
        {"inference_geo": "eu"},
        {"server_tool_use": {"web_search_requests": 2}},
        {"iterations": [{"type": "compaction"}]},
    ],
    ids=["priority", "batch", "fast", "geo-eu", "web-search", "iterations"],
)
def test_every_unmodelled_usage_attribute_is_caught(
    gateway: Harness, extra: dict[str, Any]
) -> None:
    gateway.mock.script(Reply(usage=usage(100, 50, **extra)))
    assert gateway.post().status_code == 200
    assert_booked_in_full(gateway)


def test_us_only_inference_is_priced_with_its_multiplier(gateway: Harness) -> None:
    gateway.mock.script(Reply(usage=usage(100, 50, inference_geo="us")))
    assert gateway.post().status_code == 200
    assert gateway.spent() == D("0.0014") * D("1.1")
    assert gateway.status()["halted"] is None


# ----------------------------------------------------------------------------- anomalies


def test_a_prompt_larger_than_the_bound_is_booked_and_stops_the_gateway(gateway: Harness) -> None:
    gateway.mock.default_reply = Reply(usage=usage(5000, 10))  # the mock counted only 321
    assert gateway.post().status_code == 200
    assert gateway.spent() == D("5000") * 4 / 1_000_000 + D("10") * 20 / 1_000_000
    (line,) = gateway.log()
    assert line["outcome"] == "anomaly" and "above the bound" in line["reason"]
    assert gateway.status()["halted"] is not None


def test_a_cost_above_the_reservation_is_booked_in_full_and_stops_the_gateway(
    gateway: Harness,
) -> None:
    gateway.mock.default_reply = Reply(usage=usage(200_000, 900))
    assert gateway.post().status_code == 200
    actual = D(200_000) * 4 / 1_000_000 + D(900) * 20 / 1_000_000
    assert gateway.spent() == actual
    assert actual > D(gateway.log()[0]["reserved_usd"])
    balance = gateway.state().experiment("pilot")
    assert balance.overrun > 0  # the ledger shows the overrun
    assert gateway.status()["halted"] is not None


def test_anomalies_need_not_stop_the_gateway_when_so_configured(start_gateway: Factory) -> None:
    h = start_gateway(halt_on_anomaly=False)
    h.mock.default_reply = Reply(usage=usage(5000, 10))
    assert h.post().status_code == 200
    assert h.post().status_code == 200
    assert h.log()[-1]["outcome"] == "anomaly"
    assert h.status()["halted"] is None


# ------------------------------------------------------------------ provider error answers


def provider_error(kind: str, message: str = "x") -> dict[str, Any]:
    return {"type": "error", "error": {"type": kind, "message": message}, "request_id": "req_1"}


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, "invalid_request_error"),
        (401, "authentication_error"),
        (403, "permission_error"),
        (404, "not_found_error"),
        (413, "request_too_large"),
        (429, "rate_limit_error"),
        (500, "api_error"),
        (529, "overloaded_error"),
    ],
)
def test_provider_rejections_pass_through_and_cost_nothing(
    gateway: Harness, status: int, kind: str
) -> None:
    body = provider_error(kind, "the provider says no")
    gateway.mock.script(
        Reply(
            status=status,
            body=body,
            headers={
                "retry-after": "7",
                "anthropic-ratelimit-requests-remaining": "0",
                "set-cookie": "session=secret",
                "anthropic-organization-id": "org-1",
            },
        )
    )
    response = gateway.post()
    assert response.status_code == status
    assert response.json() == body
    assert response.headers["retry-after"] == "7"
    assert response.headers["anthropic-ratelimit-requests-remaining"] == "0"
    assert "set-cookie" not in response.headers
    assert "anthropic-organization-id" not in response.headers
    assert gateway.spent() == 0 and gateway.reserved() == 0
    (line,) = gateway.log()
    assert line["outcome"] == "unbilled_error" and line["upstream_status"] == status
    assert line["booked_usd"] == "0"


@pytest.mark.parametrize("status", [502, 503, 504])
def test_gateway_style_provider_failures_are_booked_in_full(gateway: Harness, status: int) -> None:
    body = provider_error("api_error", "upstream hiccup")
    gateway.mock.script(Reply(status=status, body=body))
    response = gateway.post()
    assert response.status_code == status and response.json() == body
    assert_booked_in_full(gateway)


def test_an_error_status_without_a_provider_error_body_is_booked_in_full(gateway: Harness) -> None:
    gateway.mock.script(Reply(status=500, body=b"<html>proxy error</html>"))
    assert gateway.post().status_code == 500
    assert_booked_in_full(gateway)


def test_the_unbilled_statuses_are_configurable_down_to_none(start_gateway: Factory) -> None:
    h = start_gateway(unbilled_error_statuses=())
    h.mock.script(Reply(status=429, body=provider_error("rate_limit_error")))
    assert h.post().status_code == 429
    assert_booked_in_full(h)


def test_rate_limit_answers_do_not_trip_the_breaker(start_gateway: Factory) -> None:
    h = start_gateway(max_consecutive_upstream_failures=2)
    h.mock.script(*[Reply(status=429, body=provider_error("rate_limit_error")) for _ in range(5)])
    assert [h.post().status_code for _ in range(5)] == [429] * 5
    assert h.status()["halted"] is None


def test_the_real_key_being_rejected_is_passed_on_and_costs_nothing(gateway: Harness) -> None:
    gateway.mock.key = "a-different-key-than-the-gateway-holds"
    response = gateway.post()
    assert response.status_code == 401  # the provider's own answer, not a gateway refusal
    assert "x-cascadebench-refusal" not in response.headers
    assert gateway.spent() == 0


# ---------------------------------------------------------------------------------- streams


def read_stream(h: Harness, **fields: Any) -> tuple[int, list[str]]:
    lines: list[str] = []
    with h.client.stream(
        "POST",
        "/v1/messages",
        content=json.dumps(h.body(stream=True, **fields)),
        headers={"x-api-key": h.token, "content-type": "application/json"},
    ) as response:
        try:
            lines.extend(response.iter_lines())
        except httpx.HTTPError as exc:  # a reset or an aborted stream
            lines.append(f"CLIENT-ERROR {type(exc).__name__}")
        return response.status_code, lines


def test_a_complete_stream_is_settled_from_its_usage_events(gateway: Harness) -> None:
    gateway.mock.script(Stream(usage_start=usage(100, 1), output_tokens=77))
    status, lines = read_stream(gateway)
    assert status == 200
    assert "event: message_start" in lines and "event: message_stop" in lines
    assert gateway.spent() == D(100) * 4 / 1_000_000 + D(77) * 20 / 1_000_000
    assert gateway.reserved() == 0
    (line,) = gateway.log()
    assert line["outcome"] == "ok" and line["stream"] is True and line["billing"] == "exact"


@pytest.mark.parametrize(
    "stream",
    [
        Stream(cut_after=3, reset=True),
        Stream(cut_after=3),
        Stream(cut_after=3, clean_cut=True),
        Stream(cut_after=5, clean_cut=True),  # everything but message_stop
        Stream(malformed_event=True),
        Stream(error_event=True),
    ],
    ids=[
        "reset-mid-stream",
        "closed-mid-stream",
        "clean-cut",
        "no-message-stop",
        "malformed",
        "error-event",
    ],
)
def test_an_interrupted_or_damaged_stream_books_the_full_reservation(
    gateway: Harness, stream: Stream
) -> None:
    gateway.mock.script(stream)
    read_stream(gateway)
    deadline = time.monotonic() + 5
    while not spends(gateway) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert_booked_in_full(gateway)


def test_a_provider_failure_inside_a_stream_ends_it_with_an_error_event(gateway: Harness) -> None:
    gateway.mock.script(Stream(cut_after=3, reset=True))
    _, lines = read_stream(gateway)
    assert any(line.startswith("event: error") for line in lines)


def test_a_stream_the_provider_refuses_is_passed_through(gateway: Harness) -> None:
    gateway.mock.script(Reply(status=429, body=provider_error("rate_limit_error")))
    status, lines = read_stream(gateway)
    assert status == 429 and json.loads("".join(lines))["error"]["type"] == "rate_limit_error"
    assert gateway.spent() == 0 and gateway.reserved() == 0


# --------------------------------------------------------------------- the input-token bound


def logged_bound(h: Harness) -> tuple[int, str]:
    line = h.log()[-1]
    return line["input_bound_tokens"], line["input_bound_source"]


def test_the_provider_count_is_inflated_by_the_margin(gateway: Harness) -> None:
    gateway.mock.count_value = 1000
    assert gateway.post().status_code == 200
    assert logged_bound(gateway) == (1100 + 512, "count_tokens")


@pytest.mark.parametrize("failure", ["404", "500", "garbage", "negative", "string", "timeout"])
def test_without_a_usable_count_the_byte_bound_is_used(
    start_gateway: Factory, failure: str
) -> None:
    h = start_gateway(count_timeout_s=0.3)
    if failure == "404":
        h.mock.count_value = None
    elif failure == "500":
        h.mock.count_status = 500
    elif failure == "garbage":
        h.mock.count_body_override = b"nope"
    elif failure == "negative":
        h.mock.count_body_override = b'{"input_tokens": -5}'
    elif failure == "string":
        h.mock.count_body_override = b'{"input_tokens": "12"}'
    else:
        h.mock.count_delay = 1.5
    assert h.post().status_code == 200
    bound, source = logged_bound(h)
    assert source == "bytes"
    assert bound == len(json.dumps(h.body())) + 8192  # request bytes plus the fixed overhead


def test_a_huge_provider_count_is_capped_by_the_byte_bound(gateway: Harness) -> None:
    gateway.mock.count_value = 10**8
    assert gateway.post().status_code == 200
    bound, source = logged_bound(gateway)
    assert source == "bytes" and bound < 10_000


def test_counting_can_be_switched_off(start_gateway: Factory) -> None:
    h = start_gateway(count_tokens="off")
    assert h.post().status_code == 200
    assert h.mock.counts == []
    assert logged_bound(h)[1] == "bytes"


def test_a_dead_count_endpoint_is_skipped_after_three_failures(start_gateway: Factory) -> None:
    h = start_gateway()
    h.mock.count_value = None
    for _ in range(6):
        assert h.post().status_code == 200
    assert len(h.mock.counts) == 3  # then paused for a minute


# ----------------------------------------------------------- which model answered, cache lifetimes


def test_cache_writes_without_a_lifetime_split_are_priced_at_the_dearest_rate(
    gateway: Harness,
) -> None:
    body = message_without_split(input_tokens=100, output_tokens=50, written=500)
    gateway.mock.script(Reply(body=body))
    assert gateway.post().status_code == 200
    # Opus 5.5: 500 written tokens at the 1-hour rate (8 USD/MTok), not the 5-minute rate (5).
    assert gateway.spent() == (D(100) * 4 + D(500) * 8 + D(50) * 20) / 1_000_000


def message_without_split(*, input_tokens: int, output_tokens: int, written: int) -> dict[str, Any]:
    return {
        "id": "msg_x",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": "ok"}],
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_creation_input_tokens": written,
            "cache_read_input_tokens": 0,
        },
    }


@pytest.mark.parametrize(
    "answered", ["claude-opus-5-5", "claude-opus-5-5-20261101", "anthropic/claude-opus-5-5"]
)
def test_the_same_model_under_another_name_is_not_an_anomaly(
    gateway: Harness, answered: str
) -> None:
    body = message_without_split(input_tokens=100, output_tokens=50, written=0)
    body["model"] = answered
    body["usage"]["cache_creation_input_tokens"] = 0
    gateway.mock.script(Reply(body=body))
    assert gateway.post().status_code == 200
    assert gateway.log()[0]["outcome"] == "ok"
    assert gateway.spent() == D("0.0014")


def test_an_answer_from_a_dearer_model_is_booked_at_least_at_its_own_price(
    gateway: Harness,
) -> None:
    body = message_without_split(input_tokens=866, output_tokens=1000, written=0)
    body["model"] = "claude-fable-5-2"  # twice the price of the requested Opus 5.5
    gateway.mock.script(Reply(body=body))
    assert gateway.post().status_code == 200
    fable = (D(866) * 8 + D(1000) * 40) / 1_000_000
    assert gateway.spent() == fable > D(gateway.log()[0]["reserved_usd"])
    assert gateway.log()[0]["outcome"] == "anomaly"
    assert gateway.status()["halted"] is not None


def test_an_answer_from_an_unknown_model_is_booked_in_full_and_stops_the_gateway(
    gateway: Harness,
) -> None:
    body = message_without_split(input_tokens=100, output_tokens=50, written=0)
    body["model"] = "some-other-model"
    gateway.mock.script(Reply(body=body))
    assert gateway.post().status_code == 200
    assert_booked_in_full(gateway)
    assert gateway.status()["halted"] is not None
