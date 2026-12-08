"""The normal path: a request is priced, reserved, forwarded, settled and logged."""

from __future__ import annotations

import json
from decimal import Decimal

from gwsupport import Harness
from mock_upstream import FAKE_KEY, Reply, usage

from cascadebench.gateway.admission import unit_model, unit_session_key

D = Decimal


def test_successful_request_is_forwarded_and_settled(gateway: Harness) -> None:
    gateway.mock.default_reply = Reply(usage=usage(100, 50))

    response = gateway.post()

    assert response.status_code == 200
    assert response.json()["usage"]["output_tokens"] == 50
    # 100 input tokens at 4 USD/MTok + 50 output tokens at 20 USD/MTok, computed by hand.
    assert gateway.spent() == D("0.0004") + D("0.001")
    assert gateway.reserved() == 0

    # Exactly one billable request reached the provider, with the real key, never the token.
    assert gateway.mock.total_requests == 1
    seen = gateway.mock.messages[0]
    assert seen.headers["x-api-key"] == FAKE_KEY
    assert gateway.token not in json.dumps(seen.headers)
    assert seen.json()["model"] == "claude-opus-5-5"
    assert len(gateway.mock.counts) == 1  # the free token count that bounded the input

    (line,) = gateway.log()
    assert line["outcome"] == "ok" and line["status"] == 200 and line["billing"] == "exact"
    assert line["input_bound_source"] == "count_tokens"
    assert D(line["actual_usd"]) == D("0.0014") == D(line["booked_usd"])
    assert D(line["reserved_usd"]) > D(line["actual_usd"])
    assert line["tokens"] == {
        "input": 100,
        "cache_read": 0,
        "cache_write_5m": 0,
        "cache_write_1h": 0,
        "output": 50,
    }
    assert line["request_id"].startswith("gw-")
    assert line["ledger_unit"].startswith("gw/")
    assert unit_model(line["ledger_unit"]) == "claude-opus-5-5"
    assert unit_session_key(line["ledger_unit"]) == "(no-session)"  # no session id was sent


def test_cache_tokens_are_priced_by_their_own_rates(gateway: Harness) -> None:
    gateway.mock.default_reply = Reply(
        usage=usage(10, 20, cache_read=1000, cache_write_5m=200, cache_write_1h=100)
    )
    assert gateway.post().status_code == 200
    # Opus 5.5 per MTok: input 4, 5m write 5, 1h write 8, read 0.20, output 20.
    expected = (D(10) * 4 + D(200) * 5 + D(100) * 8 + D(1000) * D("0.20") + D(20) * 20) / 1_000_000
    assert gateway.spent() == expected


def test_status_endpoint_needs_the_token_and_shows_the_budget(gateway: Harness) -> None:
    assert gateway.post().status_code == 200
    assert gateway.client.get("/_cb/status").status_code == 401
    status = gateway.status()
    assert status["halted"] is None
    assert status["budget"]["ceiling_usd"] == "17"
    assert D(status["budget"]["spent_usd"]) == gateway.spent()
    assert status["counters"]["ok"] == 1


def test_bearer_authorization_header_is_accepted_too(gateway: Harness) -> None:
    body = json.dumps(gateway.body())
    response = gateway.client.post(
        "/v1/messages",
        content=body,
        headers={"authorization": f"Bearer {gateway.token}", "content-type": "application/json"},
    )
    assert response.status_code == 200


def test_session_id_is_removed_before_forwarding_and_logged(gateway: Harness) -> None:
    response = gateway.post(gateway.body(session_id="trial-7"), headers={"x-session-id": "trial-7"})
    assert response.status_code == 200
    assert "session_id" not in gateway.mock.messages[0].json()
    assert gateway.log()[0]["client_session"] == "trial-7"


def test_only_short_identifiers_are_logged_as_the_client_session(gateway: Harness) -> None:
    for value in ("trial one", "x" * 300, "a;b"):
        gateway.post(headers={"x-session-id": value})
    gateway.post(headers={"x-session-id": "0b8f2f9e-5c1d-4e0a-9c3a-1d2e3f4a5b6c"})
    sessions = [line["client_session"] for line in gateway.log()]
    assert sessions == [None, None, None, "0b8f2f9e-5c1d-4e0a-9c3a-1d2e3f4a5b6c"]
