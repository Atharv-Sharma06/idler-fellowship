"""Review of the gateway: boundaries of the anomaly rules, streams, redirects and proxies.

Several of these tests exist because a one-character change (``>`` to ``>=``, a followed
redirect, an environment proxy) in the gateway would not be noticed by the gateway's own suite.
They pass on the code as reviewed; they fail when the property they name is broken
(``tests/gateway/tools/mutation_review.py`` applies those breakages and records the result).
"""

# ruff: noqa: F403, F405

from __future__ import annotations

import json
import socket
import threading
import time

import httpx
import pytest
from test_review_gateway_support import *

from cascadebench.budget import CostSource, Spend


def spends(h: Harness) -> list[Spend]:
    return [e.body for e in h.ledger.entries() if isinstance(e.body, Spend)]


# ----------------------------------------------------------- the anomaly rules at their edge


def test_a_prompt_exactly_at_the_bound_is_not_an_anomaly_one_above_is(gateway: Harness) -> None:
    gateway.mock.count_value = lambda body: 321  # bound = ceil(321 x 1.1) + 512 = 866
    gateway.mock.script(Reply(usage=usage(866, 10)), Reply(usage=usage(867, 10)))
    assert gateway.post().status_code == 200
    assert gateway.status()["halted"] is None
    assert [line["outcome"] for line in gateway.log()] == ["ok"]
    assert gateway.post().status_code == 200
    assert gateway.log()[-1]["outcome"] == "anomaly"
    assert "867" in gateway.status()["halted"] and "866" in gateway.status()["halted"]


def test_an_answer_that_ends_at_max_tokens_is_normal_one_above_is_not(gateway: Harness) -> None:
    gateway.mock.script(Reply(usage=usage(100, 1000)), Reply(usage=usage(100, 1001)))
    assert gateway.post().status_code == 200  # max_tokens is 1000: a truncated answer
    assert gateway.status()["halted"] is None and gateway.log()[-1]["outcome"] == "ok"
    assert gateway.post().status_code == 200
    assert gateway.log()[-1]["outcome"] == "anomaly"


def test_the_most_expensive_legitimate_answer_costs_exactly_its_reservation(
    gateway: Harness,
) -> None:
    """All of the bound in 1-hour cache writes, the full max_tokens, US inference: cost == worst."""
    gateway.mock.script(
        Reply(usage=usage(0, 1000, cache_write_1h=866, inference_geo="us")),
    )
    assert gateway.post().status_code == 200
    (line,) = gateway.log()
    assert line["outcome"] == "ok", line
    assert D(line["actual_usd"]) == D(line["reserved_usd"]) == D("0.0296208")
    assert gateway.status()["halted"] is None
    (spend,) = spends(gateway)
    assert spend.amount == D("0.0296208") and spend.source is CostSource.PRICE_TABLE
    assert gateway.reserved() == 0


# --------------------------------------------------------------------------------- streams


def read(h: Harness) -> list[str]:
    with h.client.stream(
        "POST",
        "/v1/messages",
        content=json.dumps(h.body(stream=True)),
        headers={"x-api-key": h.token, "content-type": "application/json"},
    ) as response:
        return list(response.iter_lines())


def wait_settled(h: Harness) -> None:
    deadline = time.monotonic() + 10
    while (h.reserved() != 0 or not spends(h)) and time.monotonic() < deadline:
        time.sleep(0.02)


def test_g7_a_stream_whose_final_usage_has_no_output_count_is_booked_in_full(
    gateway: Harness,
) -> None:
    """The output tokens of message_start are a placeholder; without the final count, book it all."""
    gateway.mock.script(Stream(usage_start=usage(100, 1), delta_usage={"input_tokens": 100}))
    read(gateway)
    wait_settled(gateway)
    (spend,) = spends(gateway)
    assert spend.source is CostSource.ASSUMED_WORST_CASE
    assert spend.amount == D(gateway.log()[0]["reserved_usd"])


def test_a_stream_with_a_cumulative_final_usage_is_priced_from_the_last_event(
    gateway: Harness,
) -> None:
    gateway.mock.script(
        Stream(usage_start=usage(100, 1), delta_usage={"output_tokens": 77, "input_tokens": 100})
    )
    read(gateway)
    wait_settled(gateway)
    assert gateway.spent() == D(100) * 4 / 1_000_000 + D(77) * 20 / 1_000_000


# --------------------------------------------------------- redirects, proxies, client headers


def test_a_redirect_from_the_provider_is_never_followed(gateway: Harness) -> None:
    """A redirect could carry the real key to another host: it is booked as uncertain instead."""
    with MockUpstream() as elsewhere:
        gateway.mock.script(
            Reply(status=307, body=b"", headers={"location": elsewhere.base_url + "/v1/messages"})
        )
        response = gateway.post()
        assert response.status_code == 307
        assert elsewhere.messages == [] and elsewhere.counts == [] and elsewhere.other == []
    assert gateway.spent() > 0 and gateway.reserved() == 0
    assert "location" not in response.headers


class Listener:
    """A socket that accepts and counts connections: stands in for an environment proxy."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.connections = 0
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        self.sock.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            self.connections += 1
            conn.close()

    def close(self) -> None:
        self._stop = True
        self.sock.close()


def test_environment_proxies_are_ignored_by_the_upstream_client(
    monkeypatch: pytest.MonkeyPatch, start_gateway: Factory
) -> None:
    """The real key must go to the configured provider, not to whatever HTTP_PROXY names."""
    spy = Listener()
    try:
        for name in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
        ):
            monkeypatch.setenv(name, f"http://127.0.0.1:{spy.port}")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        h = start_gateway()
        assert h.post().status_code == 200
        assert h.mock.total_requests == 1
        assert spy.connections == 0
    finally:
        spy.close()


def test_the_provider_sees_only_the_headers_the_gateway_chose(gateway: Harness) -> None:
    response = gateway.post(
        headers={
            "x-session-id": "trial-9",
            "cookie": "session=abc",
            "authorization": "Bearer something",
            "x-forwarded-for": "10.0.0.1",
            "user-agent": "litellm/1.0",
            "anthropic-beta": "effort-2025-11-24",
            "anthropic-dangerous-direct-browser-access": "true",
        }
    )
    assert response.status_code == 200
    seen = {name.lower(): value for name, value in gateway.mock.messages[0].headers.items()}
    allowed = {
        "host",
        "x-api-key",
        "anthropic-version",
        "anthropic-beta",
        "content-type",
        "content-length",
        "accept",
        "accept-encoding",
        "user-agent",
        "connection",
    }
    assert set(seen) <= allowed, set(seen) - allowed
    assert seen["user-agent"].startswith("cascadebench-gateway/")
    assert seen["anthropic-beta"] == "effort-2025-11-24"
    assert gateway.token not in " ".join(seen.values())


def test_a_second_beta_header_cannot_add_a_beta_after_the_first_was_checked(
    gateway: Harness,
) -> None:
    request = gateway.client.build_request(
        "POST",
        "/v1/messages",
        content=json.dumps(gateway.body()),
        headers=[
            ("x-api-key", gateway.token),
            ("content-type", "application/json"),
            ("anthropic-beta", "effort-2025-11-24"),
            ("anthropic-beta", "fast-mode-2026-02-01"),
        ],
    )
    gateway.client.send(request)
    if gateway.mock.messages:
        assert "fast-mode" not in gateway.mock.messages[0].headers.get("anthropic-beta", "")


def test_an_unlisted_beta_is_refused_whatever_its_case_or_spacing(gateway: Harness) -> None:
    for value in ("fast-mode-2026-02-01", "Effort-2025-11-24", "effort-2025-11-24, extra", "x,y"):
        response = gateway.post(headers={"anthropic-beta": value})
        assert response.status_code == 401 and (
            response.headers["x-cascadebench-refusal"] == "unsupported_beta"
        ), value
    assert gateway.mock.total_requests == 0


def test_a_http_error_to_a_count_call_is_not_a_billed_request(gateway: Harness) -> None:
    """The free count endpoint failing must not cost anything or stop the request."""
    gateway.mock.count_status = 500
    assert gateway.post().status_code == 200
    assert gateway.log()[0]["input_bound_source"] == "bytes"
    assert gateway.mock.total_requests == 1


def test_the_forwarded_request_to_the_provider_is_http_to_the_configured_host_only(
    gateway: Harness,
) -> None:
    assert gateway.post().status_code == 200
    assert {r.path for r in gateway.mock.messages} == {"/v1/messages"}
    assert {r.path for r in gateway.mock.counts} == {"/v1/messages/count_tokens"}
    assert gateway.mock.other == []
    with pytest.raises(httpx.HTTPError):
        httpx.get("http://127.0.0.1:1/", timeout=1)  # sanity: the fixture is not the whole network


def test_max_tokens_exactly_at_the_gateways_limit_is_admitted_one_above_is_not(
    start_gateway: Factory,
) -> None:
    h = start_gateway(max_output_tokens=2000, per_request_cap_usd=D("3"))
    assert h.post(h.body(max_tokens=2000)).status_code == 200
    over = h.post(h.body(max_tokens=2001))
    assert over.status_code == 401
    assert over.headers["x-cascadebench-refusal"] == "max_tokens_over_limit"
    assert h.mock.total_requests == 1
