"""After a halt nothing new reaches the provider, and only a complete final usage is billed exactly.

Two rules of the gateway, each stated by the independent review (findings I07 and I08) and each
checked here at every await point and with every stream shape that can break it.

**A halt reaches every request that has not been sent yet** (docs/GATEWAY.md 5.5).  A request
waits at three places before it is forwarded: for a concurrency slot, for the provider's free
token count (up to ``count_timeout_s``) and for its reservation to be written (up to
``ledger_lock_timeout_s`` if another process holds the ledger).  A halt or a stop that comes while
it waits must refuse it: before the reservation nothing was written, and after it the reservation
is given back, since nothing was sent.  A request that was already sent runs on to its settlement.

**A stream is billed exactly only from its final event** (docs/GATEWAY.md 5.4).  The usage of
``message_delta`` is cumulative, so the output count of the *last* ``message_delta`` is the final
one.  An earlier event that carried the count is only a lower bound of what was generated; when the
last event lacks it the outcome is uncertain and the whole reservation is booked.

Nothing here contacts a provider: the provider is an in-process double (``test_cancellation``).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from mock_upstream import message, usage
from test_cancellation import (
    ACTUAL,
    WAIT_S,
    WORST,
    Provider,
    Rig,
    StreamBody,
    only,
    run,
    running,
)

from cascadebench.budget import CostSource
from cascadebench.gateway import GatewayConfig
from cascadebench.gateway.app import _StreamTracker

D = Decimal
CHANGES = ["halts", "stops"]


def change(rig: Rig, what: str) -> str:
    """Halt the gateway or start its stop; return the refusal code a request is told."""
    if what == "halts":
        rig.app.halt("an anomaly on another request")
        return "halted"
    rig.app.state.closing = True
    return "shutting_down"


# ------------------------------------------------------------------------ I07: the halt


@pytest.mark.parametrize("what", CHANGES)
def test_a_request_waiting_for_its_token_count_is_refused_when_the_gateway_halts_or_stops(
    make_config: Callable[..., GatewayConfig], what: str
) -> None:
    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.count_gate = asyncio.Event()
            call = rig.call()
            await asyncio.wait_for(rig.provider.count_arrived.wait(), WAIT_S)
            head = rig.ledger.head()
            code = change(rig, what)
            rig.provider.count_gate.set()
            await call.finished()
            assert call.status == 401 and call.header("x-cascadebench-refusal") == code
            await rig.idle()
            # Nothing was reserved, nothing was sent, and the slot is back.
            assert rig.provider.messages == 0 and rig.ledger.head() == head
            rig.assert_closed(spent=[], halted=what == "halts")
            assert only(rig.log())["refusal"] == code

    run(scenario)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("what", CHANGES)
def test_a_request_whose_reservation_is_being_written_is_given_back_after_a_halt_or_a_stop(
    make_config: Callable[..., GatewayConfig], what: str, stream: bool
) -> None:
    async def scenario() -> None:
        async with running(make_config) as rig:
            hold = rig.hold("reserve")  # the ledger thread stops inside the reservation
            call = rig.call(stream=stream)
            await hold.reached()
            code = change(rig, what)
            hold.release()
            await call.finished()
            assert call.status == 401 and call.header("x-cascadebench-refusal") == code
            await rig.idle()
            # The reservation was written (the halt came while it was) and is released unspent;
            # the provider never saw the request, and nothing is booked as spent.
            assert len(rig.reservations()) == 1 and len(rig.releases()) == 1
            assert rig.provider.messages == 0
            rig.assert_closed(spent=[], halted=what == "halts")
            line = only(rig.log())
            assert line["refusal"] == code and line["booked_usd"] == "0"
            assert line["outcome"] == "refused" and line["billing"] == "none"
            assert rig.app.state.counters.get("released_unsent") == 1

    run(scenario)


def test_a_request_that_was_already_sent_is_not_cut_off_by_a_halt(
    make_config: Callable[..., GatewayConfig],
) -> None:
    """The halt stops *new* requests: the one at the provider runs to its settlement."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            call = rig.call()
            await asyncio.wait_for(rig.provider.message_arrived.wait(), WAIT_S)
            rig.app.halt("an anomaly on another request")
            rig.provider.message_gate.set()
            await call.finished()
            assert call.status == 200
            await rig.idle()
            rig.assert_closed(spent=[ACTUAL], sources=[CostSource.PRICE_TABLE], halted=True)

    run(scenario)


# ---------------------------------------------------------------------- I08: the final delta


def sse(name: str, data: dict[str, Any]) -> bytes:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n".encode()


def stream_events(*deltas: dict[str, Any], stop: bool = True) -> list[bytes]:
    start = {**message("claude-opus-5-5", "", None), "usage": usage(100, 1)}
    body: list[bytes] = [
        sse("message_start", {"type": "message_start", "message": start}),
        sse(
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        sse(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "ok"},
            },
        ),
        sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
    ]
    body += [sse("message_delta", {"type": "message_delta", "usage": delta}) for delta in deltas]
    if stop:
        body.append(sse("message_stop", {"type": "message_stop"}))
    return body


def answer_with(provider: Provider, chunks: list[bytes]) -> None:
    provider.answer = lambda request: httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        stream=StreamBody(provider, chunks, None, None),
    )


def booked_for(deltas: list[dict[str, Any]], make_config: Callable[..., GatewayConfig]) -> Any:
    async def scenario() -> Any:
        async with running(make_config) as rig:
            answer_with(rig.provider, stream_events(*deltas))
            call = rig.call(stream=True)
            await call.finished()
            assert call.status == 200
            await rig.idle()
            assert rig.ledger.verify().ok and rig.ledger.state().total.reserved == 0
            return only(rig.spends())

    outcome: list[Any] = []

    async def collect() -> None:
        outcome.append(await scenario())

    asyncio.run(collect())
    return outcome[0]


@pytest.mark.parametrize(
    "deltas",
    [
        pytest.param(
            [{"output_tokens": 10}, {}], id="an earlier delta had the count, the last has none"
        ),
        pytest.param([{"output_tokens": 10}, {"output_tokens": None}], id="the last count is null"),
        pytest.param(
            [{"output_tokens": 10}, {"input_tokens": 100}], id="the last has other fields"
        ),
        pytest.param([{}], id="a single empty delta"),
        pytest.param(
            [{"output_tokens": 50}, {"output_tokens": 40}], id="a cumulative count goes down"
        ),
    ],
)
def test_a_stream_without_a_complete_final_usage_is_booked_at_its_whole_reservation(
    make_config: Callable[..., GatewayConfig], deltas: list[dict[str, Any]]
) -> None:
    spend = booked_for(deltas, make_config)
    assert spend.source is CostSource.ASSUMED_WORST_CASE and spend.amount == WORST


@pytest.mark.parametrize(
    ("deltas", "output"),
    [
        pytest.param([{"output_tokens": 50}], 50, id="one delta"),
        pytest.param([{"output_tokens": 10}, {"output_tokens": 50}], 50, id="the count grows"),
        pytest.param([{"output_tokens": 50}, {"output_tokens": 50}], 50, id="the same count twice"),
        pytest.param(
            [{"output_tokens": 10}, {"output_tokens": 50, "input_tokens": 100}],
            50,
            id="the last repeats the input",
        ),
    ],
)
def test_a_stream_with_a_complete_final_usage_is_billed_exactly_from_its_last_event(
    make_config: Callable[..., GatewayConfig], deltas: list[dict[str, Any]], output: int
) -> None:
    spend = booked_for(deltas, make_config)
    assert spend.source is CostSource.PRICE_TABLE
    assert spend.amount == (D(100) * 4 + D(output) * 20) / 1_000_000 == ACTUAL


# --------------------------------------------------------------------------- the tracker alone


def feed(*events: dict[str, Any]) -> _StreamTracker:
    tracker = _StreamTracker()
    for event in events:
        tracker.feed(f"data: {json.dumps(event)}\n\n".encode())
    return tracker


START = {"type": "message_start", "message": {"model": "claude-opus-5-5", "usage": usage(100, 1)}}
STOP = {"type": "message_stop"}


def delta(**fields: Any) -> dict[str, Any]:
    return {"type": "message_delta", "usage": fields}


def test_the_tracker_takes_the_output_count_from_the_last_delta_only() -> None:
    tracker = feed(START, delta(output_tokens=10), delta(output_tokens=50), STOP)
    assert tracker.merged_usage() is not None and tracker.merged_usage()["output_tokens"] == 50  # type: ignore[index]
    assert feed(START, delta(output_tokens=10), delta(), STOP).merged_usage() is None
    assert feed(START, delta(), delta(output_tokens=10), STOP).merged_usage() is not None


def test_the_tracker_needs_the_stream_to_have_stopped_and_not_to_have_failed() -> None:
    assert feed(START, delta(output_tokens=10)).merged_usage() is None  # no message_stop
    assert feed(START, STOP).merged_usage() is None  # no message_delta at all
    error = {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}
    assert feed(START, delta(output_tokens=10), error, STOP).merged_usage() is None
    assert feed(delta(output_tokens=10), STOP).merged_usage() is None  # no message_start
