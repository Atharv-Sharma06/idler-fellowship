"""Review of the gateway, area 3: accounting paths, client disconnects, retries and idempotence.

Property: every reservation the gateway makes is, in the end, booked as spent (exactly or in full)
or released because the provider provably did not process the request; and no failure of the
client ever leaves one open or loses a concurrency slot.
"""

# ruff: noqa: F403, F405

from __future__ import annotations

import json
import socket
import struct
import time
from pathlib import Path

import httpx
import pytest
from test_review_gateway_support import *

from cascadebench.budget import CostSource, Spend


def send_and_vanish(h: Harness, body: dict, *, wait: float = 0.05, reset: bool = False) -> None:
    """Send a complete request on a raw socket, then drop the connection without reading."""
    payload = json.dumps(body).encode()
    request = (
        "POST /v1/messages HTTP/1.1\r\nhost: gateway\r\ncontent-type: application/json\r\n"
        f"x-api-key: {h.token}\r\nanthropic-version: 2023-06-01\r\n"
        f"content-length: {len(payload)}\r\n\r\n"
    ).encode() + payload
    connection = socket.create_connection(("127.0.0.1", h.server.port))
    connection.sendall(request)
    time.sleep(wait)
    if reset:
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    connection.close()


def wait_until(predicate, timeout: float = 15.0) -> bool:  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


@pytest.mark.parametrize("reset", [False, True], ids=["fin", "rst"])
def test_g4_a_stream_whose_client_left_before_the_first_byte_is_still_settled(
    start_gateway: Factory, reset: bool
) -> None:
    """The client vanishes while the gateway waits for the provider's headers (stream request)."""
    h = start_gateway(max_concurrent=2)
    h.mock.default_reply = Reply()
    h.mock.script(Stream(delay=0.5, output_tokens=40), Stream(delay=0.5, output_tokens=40))
    for _ in range(2):
        send_and_vanish(h, h.body(stream=True), reset=reset)
    assert wait_until(lambda: h.mock.total_requests == 2)
    time.sleep(1.5)  # the provider has answered by now
    settled = wait_until(lambda: h.reserved() == 0, timeout=10)
    assert settled, f"reservation(s) of {h.reserved()} USD stay open after the provider answered"
    assert h.spent() > 0, "the provider answered and nothing was booked"
    # and neither concurrency slot was lost: two normal requests still go through at once
    h.mock.script(Reply(), Reply())
    started = time.monotonic()
    first = h.post()
    second = h.post()
    assert (first.status_code, second.status_code) == (200, 200)
    assert time.monotonic() - started < 5


def test_a_nonstream_client_that_left_is_settled_exactly_once(start_gateway: Factory) -> None:
    h = start_gateway(max_concurrent=1)
    h.mock.script(Reply(delay=0.5, usage=usage(100, 50)))
    send_and_vanish(h, h.body(), reset=True)
    assert wait_until(lambda: h.reserved() == 0 and h.spent() > 0)
    assert h.spent() == D("0.0014")
    assert h.post().status_code == 200


def test_every_reservation_is_booked_or_released_with_a_reason(gateway: Harness) -> None:
    """Mixed outcomes: afterwards nothing is open and every unit is explained by an entry."""
    gateway.mock.script(
        Reply(),
        Reply(
            status=400,
            body={"type": "error", "error": {"type": "invalid_request_error", "message": "x"}},
        ),
        Reset(),
        Reply(omit_usage=True),
        Reply(
            status=529,
            body={"type": "error", "error": {"type": "overloaded_error", "message": "x"}},
        ),
        Reply(),
    )
    codes = [gateway.post().status_code for _ in range(6)]
    assert codes == [200, 400, 502, 200, 529, 200]
    state = gateway.ledger.state()
    assert state.total.reserved == 0
    for unit, balance in ((u, b) for (_, u), b in state.units.items()):
        assert balance.outstanding == 0, unit
        assert balance.spent > 0 or balance.released_total == balance.reserved_total, unit
    sources = [e.body.source for e in gateway.ledger.entries() if isinstance(e.body, Spend)]
    assert sources.count(CostSource.ASSUMED_WORST_CASE) == 2  # the reset and the usage-less 200


def test_a_reservation_is_never_released_when_the_provider_may_have_billed_it(
    gateway: Harness,
) -> None:
    """Statuses the provider can return after doing work are booked in full, never released."""
    body = {"type": "error", "error": {"type": "api_error", "message": "x"}}
    for status in (301, 302, 307, 408, 409, 418, 424, 451, 501, 502, 503, 504, 520, 522, 524):
        gateway.mock.script(Reply(status=status, body=body))
        gateway.post()
    entries = [e.body for e in gateway.ledger.entries()]
    spends = [e for e in entries if isinstance(e, Spend)]
    assert len(spends) == 15
    assert all(s.source is CostSource.ASSUMED_WORST_CASE for s in spends)


def test_a_provider_error_inside_a_200_stream_after_output_is_booked_in_full(
    gateway: Harness,
) -> None:
    gateway.mock.script(Stream(error_event=True))
    with gateway.client.stream(
        "POST",
        "/v1/messages",
        content=json.dumps(gateway.body(stream=True)),
        headers={"x-api-key": gateway.token, "content-type": "application/json"},
    ) as response:
        list(response.iter_lines())
    assert wait_until(lambda: gateway.reserved() == 0)
    (spend,) = [e.body for e in gateway.ledger.entries() if isinstance(e.body, Spend)]
    assert spend.source is CostSource.ASSUMED_WORST_CASE


def test_retries_by_the_client_are_separate_reservations_and_all_booked(
    start_gateway: Factory,
) -> None:
    """LiteLLM retries a 502: each attempt reserves, forwards and books on its own."""
    h = start_gateway(max_consecutive_upstream_failures=100)
    h.mock.script(*[Reset() for _ in range(5)], Reply())
    codes = [h.post().status_code for _ in range(6)]
    assert codes == [502] * 5 + [200]
    assert h.mock.total_requests == 6
    spends = [e.body for e in h.ledger.entries() if isinstance(e.body, Spend)]
    assert len(spends) == 6
    assert len({s.unit for s in spends}) == 6
    assert len({s.source_ref for s in spends}) == 6


def test_settlement_waits_for_a_busy_ledger_instead_of_giving_up(
    start_gateway: Factory,
) -> None:
    """Another process holds the ledger lock while a request is in flight: still booked."""
    from filelock import FileLock

    h = start_gateway()
    h.mock.script(Reply(delay=0.6, usage=usage(100, 50)))
    results: list[httpx.Response] = []

    import threading

    worker = threading.Thread(target=lambda: results.append(h.post()), daemon=True)
    worker.start()
    assert wait_until(lambda: h.reserved() > 0)
    with FileLock(h.ledger.lock_path):
        time.sleep(1.5)  # the answer arrives while the ledger is locked by someone else
    worker.join(timeout=30)
    assert results and results[0].status_code == 200
    assert h.reserved() == 0
    assert h.spent() == D("0.0014")
    assert h.status()["halted"] is None


def test_a_ledger_that_stays_locked_halts_instead_of_losing_the_settlement(
    tmp_path: Path, mock: MockUpstream, make_config
) -> None:  # type: ignore[no-untyped-def]
    import threading

    from filelock import FileLock

    from cascadebench.budget import Ledger
    from cascadebench.gateway import GatewayServer

    config = make_config(ledger_lock_timeout_s=1)
    ledger = make_ledger(config.ledger)
    server = GatewayServer(
        config, ledger=Ledger(config.ledger, lock_timeout_s=1, clock=TickingClock())
    ).start()
    client = httpx.Client(base_url=server.base_url, timeout=60, trust_env=False)
    headers = {"x-api-key": server.token, "content-type": "application/json"}
    body = json.dumps(
        {
            "model": "claude-opus-5-5",
            "max_tokens": 1000,
            "messages": [{"role": "user", "content": "x"}],
        }
    )
    try:
        mock.script(Reply(delay=0.3, usage=usage(100, 50)))
        results: list[httpx.Response] = []
        worker = threading.Thread(
            target=lambda: results.append(
                client.post("/v1/messages", content=body, headers=headers)
            ),
            daemon=True,
        )
        worker.start()
        assert wait_until(lambda: mock.total_requests == 1)
        with FileLock(ledger.lock_path):
            worker.join(timeout=40)
            halted = client.get("/_cb/status", headers=headers).json()["halted"]
        # The settlement could not be written: the reservation stays open and the gateway halts.
        assert halted, "a settlement that could not be written did not stop the gateway"
        assert ledger.state().total.reserved > 0
        refused = client.post("/v1/messages", content=body, headers=headers)
        assert refused.headers["x-cascadebench-refusal"] == "halted"
        assert mock.total_requests == 1
    finally:
        client.close()
        server.stop()


# ------------------------------------------- D1: phantom spend and the breaker that cannot see it


def test_d1_phantom_spend_is_bounded_even_when_failures_alternate(start_gateway: Factory) -> None:
    """The breaker counts consecutive failures only; ``max_uncertain_spend_usd`` counts them all."""
    h = start_gateway(max_uncertain_spend_usd=D("0.05"), max_consecutive_upstream_failures=100)
    h.mock.script(Reset(), Reply(), Reset(), Reply())
    codes = [h.post().status_code for _ in range(3)]
    assert codes == [502, 200, 502]  # a failure, a success, a failure: no breaker would trip
    halted = h.status()["halted"]
    assert halted and "max_uncertain_spend_usd" in halted
    refused = h.post()
    assert refused.headers["x-cascadebench-refusal"] == "halted"
    assert h.mock.total_requests == 3
    phantom = [
        e.body.amount
        for e in h.ledger.entries()
        if isinstance(e.body, Spend) and e.body.source is CostSource.ASSUMED_WORST_CASE
    ]
    assert len(phantom) == 2 and sum(phantom, D(0)) > D("0.05")


def test_d1_without_the_option_the_same_outage_goes_on(start_gateway: Factory) -> None:
    """The alternative, and the default: no bound on phantom spend (documented in 14.13)."""
    h = start_gateway(max_consecutive_upstream_failures=100)
    h.mock.script(Reset(), Reply(), Reset(), Reply())
    assert [h.post().status_code for _ in range(4)] == [502, 200, 502, 200]
    assert h.status()["halted"] is None


def test_d1_exact_bookings_do_not_count_as_phantom_spend(start_gateway: Factory) -> None:
    h = start_gateway(max_uncertain_spend_usd=D("0.05"))
    assert [h.post().status_code for _ in range(20)] == [200] * 20
    assert h.status()["halted"] is None
