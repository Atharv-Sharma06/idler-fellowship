"""A client that vanishes, or a server that cancels the handler, at every await point of a request.

The gateway promises (docs/GATEWAY.md 5.4 and 5.9) that a request which holds a reservation ends
booked exactly once, however it ends, and that the concurrency slot it took comes back.  A
``task.cancel()`` can reach the handler at any ``await``: uvicorn only flags a disconnect (it
cancels handlers when its graceful-shutdown timeout runs out), but other ASGI servers cancel on
every disconnect, and a streaming response that nobody iterates never starts its body generator.

These tests drive the ASGI application in process, with a provider and a ledger thread that
**hold the request at a chosen await point on an event the test controls**, cancel (or let the
client leave) exactly there, and then look at the ledger, the request log and the semaphore.
Nothing depends on timing: every wait is on a condition and fails after ten seconds, not before.

Await points of ``POST /v1/messages``, in order, and the test that cancels at each:

======================================  =========================================================
waiting for a concurrency slot          ``test_a_request_that_leaves_while_it_waits_for_a_slot...``
asking the provider to count tokens     ``test_a_request_that_leaves_while_its_tokens_are_counted...``
the reservation being written           ``test_a_client_that_leaves_while_its_reservation_is_...``
handing the reservation to its task     ``test_nothing_between_the_reservation_and_the_task...``
the provider answering                  ``test_a_request_in_flight_at_the_provider_...``
the answer in hand, settlement pending  ``test_a_request_whose_settlement_is_pending_...``
the worst case being booked             ``test_a_request_booked_in_full_...``
the gateway stopping                    ``test_a_stop_does_not_interrupt_a_settlement``
a stream nobody reads                   ``test_a_stream_that_...``
======================================  =========================================================

Booked is always one of three things, and these tests pin each: the usage of the answer when the
request completed, the whole reservation when it may have reached the provider and its outcome
is unknown, and nothing only when it is certain that nothing was sent.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx
import pytest
from gwsupport import TickingClock, make_ledger
from mock_upstream import FAKE_KEY, message, usage

from cascadebench.budget import CostSource, Ledger, Release, Reservation, Spend
from cascadebench.gateway import GatewayApp, GatewayConfig, Secret, generate_token

D = Decimal
REQUEST = {
    "model": "claude-opus-5-5",
    "max_tokens": 1000,
    "messages": [{"role": "user", "content": "hello"}],
}
#: The reservation of REQUEST with a provider count of 321 tokens (tests/gateway/test_concurrency.py).
WORST = D("0.0296208")
#: What usage(100, 50) costs on Opus 5.5: 100 x 4/MTok + 50 x 20/MTok.
ACTUAL = D("0.0014")
WAIT_S = 10.0


# ----------------------------------------------------------------------------- the doubles


class SpySemaphore(asyncio.Semaphore):
    """The gateway's concurrency limit, telling the test when a request has to wait for it."""

    def __init__(self, value: int) -> None:
        super().__init__(value)
        self.blocked = asyncio.Event()

    async def acquire(self) -> bool:
        if self.locked():
            self.blocked.set()
        return await super().acquire()


class Provider(httpx.AsyncBaseTransport):
    """The provider, in process.  A gate is an event that holds the answer until the test sets it."""

    def __init__(self) -> None:
        self.counts = 0
        self.messages = 0
        self.closed = 0  # streamed answers whose connection was closed
        self.count_gate: asyncio.Event | None = None
        self.message_gate: asyncio.Event | None = None
        self.count_arrived = asyncio.Event()
        self.message_arrived = asyncio.Event()
        self.answer: Callable[[httpx.Request], httpx.Response] = self.complete

    def complete(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=message("claude-opus-5-5", "ok", usage(100, 50)))

    def stream(self, *, hold_after: int | None = None, gate: asyncio.Event | None = None) -> None:
        """Answer with an SSE stream; with ``hold_after`` it stops there until ``gate`` is set."""
        self.answer = lambda request: httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=StreamBody(self, events(), hold_after, gate),
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/count_tokens"):
            self.counts += 1
            self.count_arrived.set()
            if self.count_gate is not None:
                await self.count_gate.wait()
            return httpx.Response(200, json={"input_tokens": 321})
        self.messages += 1
        self.message_arrived.set()
        if self.message_gate is not None:
            await self.message_gate.wait()
        return self.answer(request)


def events() -> list[bytes]:
    def event(name: str, data: dict[str, Any]) -> bytes:
        return f"event: {name}\ndata: {json.dumps(data)}\n\n".encode()

    start = {**message("claude-opus-5-5", "", None), "usage": usage(100, 1)}
    return [
        event("message_start", {"type": "message_start", "message": start}),
        event(
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "ok"},
            },
        ),
        event("content_block_stop", {"type": "content_block_stop", "index": 0}),
        event(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 50},
            },
        ),
        event("message_stop", {"type": "message_stop"}),
    ]


class StreamBody(httpx.AsyncByteStream):
    """An SSE body that can stop after some events until the test lets it go on."""

    def __init__(
        self,
        provider: Provider,
        chunks: list[bytes],
        hold_after: int | None,
        gate: asyncio.Event | None,
    ) -> None:
        self._provider = provider
        self._chunks = chunks
        self._hold_after = hold_after
        self._gate = gate

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, chunk in enumerate(self._chunks):
            if self._gate is not None and index == self._hold_after:
                await self._gate.wait()
            yield chunk

    async def aclose(self) -> None:
        self._provider.closed += 1


class LedgerHold:
    """Holds the gateway's single ledger thread, so that a request is stopped *inside* the ledger.

    ``method`` names a controller method (``reserve``, ``settle_exact``, ...): the thread blocks
    there, before the real method runs.  Without a method the thread is busy with a job of its own
    and every ledger call of the gateway waits in the queue behind it.
    """

    def __init__(self, app: GatewayApp, method: str | None) -> None:
        self._app = app
        self.entered = threading.Event()
        self._open = threading.Event()
        if method is None:

            def occupy() -> None:
                self.entered.set()
                self._open.wait(WAIT_S * 3)

            app._pool.submit(occupy)
        else:
            original = getattr(app.controller, method)

            def held(*args: Any, **kwargs: Any) -> Any:
                self.entered.set()
                assert self._open.wait(WAIT_S * 3), "the test never opened the ledger"
                return original(*args, **kwargs)

            setattr(app.controller, method, held)

    async def reached(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, WAIT_S), (
            "the ledger thread was not reached"
        )

    def queued(self) -> bool:
        return self._app._pool._work_queue.qsize() >= 1  # type: ignore[attr-defined]

    def release(self) -> None:
        self._open.set()


class Call:
    """One ``POST /v1/messages`` handed to the ASGI application the way an ASGI server hands it."""

    def __init__(
        self, rig: Rig, body: dict[str, Any], hold_start: asyncio.Event | None = None
    ) -> None:
        self.messages: list[dict[str, Any]] = []
        self._gone = asyncio.Event()
        self._delivered = False
        #: A server that cannot send the response head yet (a client that does not read).
        self._hold_start = hold_start
        self.start_blocked = asyncio.Event()
        self._payload = json.dumps(body).encode()
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/v1/messages",
            "raw_path": b"/v1/messages",
            "query_string": b"",
            "root_path": "",
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 80),
            "headers": [
                (b"x-api-key", rig.token.encode()),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(self._payload)).encode()),
            ],
        }
        self.task: asyncio.Future[None] = asyncio.ensure_future(
            rig.asgi(scope, self._receive, self._send)
        )

    async def _receive(self) -> dict[str, Any]:
        if not self._delivered:
            self._delivered = True
            return {"type": "http.request", "body": self._payload, "more_body": False}
        await self._gone.wait()
        return {"type": "http.disconnect"}

    async def _send(self, event: dict[str, Any]) -> None:
        if event["type"] == "http.response.start" and self._hold_start is not None:
            self.start_blocked.set()
            await self._hold_start.wait()
        if not self._gone.is_set():  # a vanished client's bytes go nowhere, as under uvicorn
            self.messages.append(event)

    def leave(self) -> None:
        """The client closes its connection: ``receive`` now says so, ``send`` is a no-op."""
        self._gone.set()

    def cancel(self) -> None:
        """The server cancels the task that runs the handler."""
        self.task.cancel()

    @property
    def status(self) -> int | None:
        for event in self.messages:
            if event["type"] == "http.response.start":
                return int(event["status"])
        return None

    def header(self, name: str) -> str | None:
        for event in self.messages:
            if event["type"] == "http.response.start":
                for key, value in event["headers"]:
                    if key.decode().lower() == name:
                        return str(value.decode())
        return None

    async def finished(self) -> None:
        """Wait until the handler has ended, however it ended (cancelled included)."""
        await asyncio.wait({self.task}, timeout=WAIT_S)
        assert self.task.done(), "the handler did not end"


@dataclass
class Rig:
    """The gateway application, in process, with its provider, ledger and request log."""

    app: GatewayApp
    config: GatewayConfig
    provider: Provider
    slots: SpySemaphore
    token: str
    asgi: Any
    ledger: Ledger
    holds: list[LedgerHold] = field(default_factory=list)

    # ---- driving
    def call(self, *, hold_start: asyncio.Event | None = None, **fields: Any) -> Call:
        return Call(self, {**REQUEST, **fields}, hold_start)

    def hold(self, method: str | None) -> LedgerHold:
        held = LedgerHold(self.app, method)
        self.holds.append(held)
        return held

    def job(self) -> asyncio.Task[Any]:
        """The one task that owns an admitted request (``_run_admitted``)."""
        tasks = [
            task
            for task in self.app._pending
            if not task.done() and task.get_coro().__qualname__.endswith("_run_admitted")  # type: ignore[union-attr]
        ]
        assert len(tasks) == 1, tasks
        return tasks[0]

    # ---- waiting (on conditions, never on the clock)
    async def until(self, condition: Callable[[], bool], what: str) -> None:
        deadline = time.monotonic() + WAIT_S
        while not condition():
            assert time.monotonic() < deadline, f"timed out waiting for {what}"
            await asyncio.sleep(0.005)

    async def idle(self) -> None:
        """Wait until no task of the gateway is left (requests, settlements, releases)."""
        deadline = time.monotonic() + WAIT_S
        while True:
            running = [task for task in self.app._pending if not task.done()]
            if not running:
                return
            assert time.monotonic() < deadline, f"tasks still running: {running}"
            await asyncio.wait(running, timeout=0.2)

    # ---- looking
    def entries(self) -> list[Any]:
        return [entry.body for entry in self.ledger.entries()]

    def spends(self) -> list[Spend]:
        return [body for body in self.entries() if isinstance(body, Spend)]

    def releases(self) -> list[Release]:
        return [body for body in self.entries() if isinstance(body, Release)]

    def reservations(self) -> list[Reservation]:
        return [body for body in self.entries() if isinstance(body, Reservation)]

    def log(self) -> list[dict[str, Any]]:
        path = self.config.request_log_path
        text = path.read_text("utf-8") if path.exists() else ""
        return [json.loads(line) for line in text.splitlines() if line.strip()]

    def assert_closed(
        self,
        *,
        spent: list[Decimal],
        sources: list[CostSource] | None = None,
        halted: bool = False,
    ) -> None:
        """Nothing is left open: the ledger verifies, no reservation, the booked spend is as stated,
        every slot is back and the gateway halted only if the test says so."""
        assert self.ledger.verify().ok
        total = self.ledger.state().total
        assert total.reserved == 0, "a reservation is still open"
        assert [spend.amount for spend in self.spends()] == spent
        assert total.spent == sum(spent, D(0))
        if sources is not None:
            assert [spend.source for spend in self.spends()] == sources
        assert self.app._slot()._value == self.config.max_concurrent, "a concurrency slot was lost"
        assert (self.app.state.halted is not None) == halted, self.app.state.halted

    async def serves_the_next_request(self) -> None:
        """The gateway still answers (with one slot, a lost slot would make this hang)."""
        self.provider.message_gate = None
        self.provider.count_gate = None
        self.provider.answer = self.provider.complete
        again = self.call()
        await again.finished()
        assert again.status == 200
        assert self.app._slot()._value == self.config.max_concurrent


@asynccontextmanager
async def running(
    make_config: Callable[..., GatewayConfig], **overrides: Any
) -> AsyncIterator[Rig]:
    """A gateway in this event loop, a funded temporary ledger, a provider that never leaves it."""
    config = make_config(max_concurrent=1, **overrides)
    make_ledger(config.ledger)
    provider = Provider()
    token = generate_token()
    app = GatewayApp(
        config,
        api_key=Secret(FAKE_KEY),
        token=token,
        ledger=Ledger(config.ledger, lock_timeout_s=60, clock=TickingClock()),
        transport=provider,
    )
    slots = SpySemaphore(config.max_concurrent)
    app._semaphore, app._semaphore_loop = slots, asyncio.get_running_loop()
    rig = Rig(
        app, config, provider, slots, token, app.asgi(), Ledger(config.ledger, lock_timeout_s=60)
    )
    try:
        yield rig
    finally:
        # Open every gate first: a failed assertion must not leave the stop waiting for them.
        for gate in (provider.count_gate, provider.message_gate):
            if gate is not None:
                gate.set()
        for held in rig.holds:
            held.release()
        with contextlib.suppress(Exception):
            await app.shutdown()


def run(scenario: Callable[[], Any]) -> None:
    asyncio.run(scenario())


def only(items: list[Any]) -> Any:
    assert len(items) == 1, items
    return items[0]


# ------------------------------------------------------- waiting for a slot, counting, reserving


def test_a_request_that_leaves_while_it_waits_for_a_slot_leaves_nothing_behind(
    make_config: Callable[..., GatewayConfig],
) -> None:
    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            first = rig.call()
            await asyncio.wait_for(
                rig.provider.message_arrived.wait(), WAIT_S
            )  # holds the one slot
            second = rig.call()
            await asyncio.wait_for(rig.slots.blocked.wait(), WAIT_S)  # waits for it
            second.cancel()
            await second.finished()
            assert second.task.cancelled()
            # It reserved nothing and sent nothing: the first request is alone on the ledger.
            assert len(rig.reservations()) == 1
            assert (rig.provider.counts, rig.provider.messages) == (1, 1)
            rig.provider.message_gate.set()
            await first.finished()
            assert first.status == 200
            await rig.idle()
            rig.assert_closed(spent=[ACTUAL], sources=[CostSource.PRICE_TABLE])
            assert len(rig.reservations()) == 1
            await rig.serves_the_next_request()

    run(scenario)


@pytest.mark.parametrize("change", ["halts", "stops"])
def test_a_request_that_waited_for_a_slot_is_refused_when_the_gateway_halted_or_stopped_meanwhile(
    make_config: Callable[..., GatewayConfig], change: str
) -> None:
    """A halt is the order to stop admitting, and it has to reach the requests that are queued
    behind the concurrency limit, not only the ones that arrive afterwards.  Otherwise a gateway
    that halted on an anomaly goes on reserving and forwarding its queue, and the overshoot after
    that first anomaly is not the ``max_concurrent`` requests of docs/GATEWAY.md 14.16."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            first = rig.call()
            await asyncio.wait_for(rig.provider.message_arrived.wait(), WAIT_S)  # holds the slot
            second = rig.call()
            await asyncio.wait_for(rig.slots.blocked.wait(), WAIT_S)  # queued behind it
            if change == "halts":
                rig.app.halt("an anomaly on the first request")
            else:
                rig.app.state.closing = True
            rig.provider.message_gate.set()
            await first.finished()
            await second.finished()
            assert first.status == 200  # it holds a reservation: it runs to its settlement
            assert second.status == 401
            code = "halted" if change == "halts" else "shutting_down"
            assert second.header("x-cascadebench-refusal") == code
            await rig.idle()
            # Nothing was counted, reserved or sent for the queued request, and its slot is back.
            assert len(rig.reservations()) == 1
            assert (rig.provider.counts, rig.provider.messages) == (1, 1)
            rig.assert_closed(spent=[ACTUAL], halted=change == "halts")
            assert only([line for line in rig.log() if line["refusal"]])["refusal"] == code

    run(scenario)


def test_a_request_that_leaves_while_its_tokens_are_counted_gives_the_slot_back(
    make_config: Callable[..., GatewayConfig],
) -> None:
    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.count_gate = asyncio.Event()
            call = rig.call()
            await asyncio.wait_for(rig.provider.count_arrived.wait(), WAIT_S)  # the slot is taken
            call.cancel()
            await call.finished()
            assert call.task.cancelled()
            await rig.idle()
            # Counting is free and comes before the reservation: nothing is on the ledger.
            assert rig.reservations() == [] and rig.provider.messages == 0
            rig.assert_closed(spent=[])
            await rig.serves_the_next_request()
            assert len(rig.spends()) == 1

    run(scenario)


@pytest.mark.parametrize("phase", ["running", "queued"])
def test_a_client_that_leaves_while_its_reservation_is_written_gets_it_back(
    make_config: Callable[..., GatewayConfig], phase: str
) -> None:
    """The reservation is written although the client has gone; nothing was sent, so it is released."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            hold = rig.hold("reserve" if phase == "running" else None)
            if phase == "queued":
                await hold.reached()  # the ledger thread is busy with something else
            call = rig.call()
            if phase == "running":
                await hold.reached()  # inside the reservation
            else:
                await rig.until(hold.queued, "the reservation to queue behind the busy thread")
            call.cancel()
            await call.finished()
            assert call.task.cancelled()
            hold.release()
            await rig.until(lambda: rig.releases() != [], "the reservation to be released")
            await rig.idle()
            # Written and handed back, never spent; nothing reached the provider.
            assert len(rig.reservations()) == 1
            assert only(rig.releases()).units == rig.reservations()[0].units
            assert rig.provider.messages == 0
            rig.assert_closed(spent=[])
            await rig.serves_the_next_request()

    run(scenario)


def test_nothing_between_the_reservation_and_the_task_that_owns_it_can_lose_it(
    make_config: Callable[..., GatewayConfig],
) -> None:
    """Whatever fails after the reservation exists and before its task runs, it is given back."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            real = rig.app._spawn

            def failing(coroutine: Any, **kwargs: Any) -> Any:
                if coroutine.__qualname__.endswith("_run_admitted"):
                    coroutine.close()
                    raise RuntimeError("the task could not be started")
                return real(coroutine, **kwargs)

            rig.app._spawn = failing  # type: ignore[method-assign]
            call = rig.call()
            await call.finished()
            assert isinstance(call.task.exception(), RuntimeError)
            rig.app._spawn = real  # type: ignore[method-assign]
            await rig.until(lambda: rig.releases() != [], "the reservation to be released")
            await rig.idle()
            assert rig.provider.messages == 0
            rig.assert_closed(spent=[])
            await rig.serves_the_next_request()

    run(scenario)


# -------------------------------------------------------------- in flight at the provider


def test_a_request_in_flight_at_the_provider_is_booked_at_its_usage_when_only_the_client_leaves(
    make_config: Callable[..., GatewayConfig],
) -> None:
    """The handler is cancelled, the request is not: it finishes and is settled at its real cost."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            call = rig.call()
            await asyncio.wait_for(rig.provider.message_arrived.wait(), WAIT_S)
            call.cancel()
            await call.finished()
            assert call.task.cancelled()
            rig.provider.message_gate.set()
            await rig.until(lambda: rig.spends() != [], "the answer to be booked")
            await rig.idle()
            rig.assert_closed(spent=[ACTUAL], sources=[CostSource.PRICE_TABLE])
            line = only(rig.log())
            assert (line["outcome"], line["billing"], line["booked_usd"]) == (
                "ok",
                "exact",
                "0.0014",
            )
            await rig.serves_the_next_request()

    run(scenario)


@pytest.mark.parametrize("handler_too", [False, True], ids=["task-only", "handler-too"])
def test_a_request_in_flight_at_the_provider_is_booked_in_full_when_its_task_is_cancelled(
    make_config: Callable[..., GatewayConfig], handler_too: bool
) -> None:
    """Its task is stopped (the gateway stops): the request may have reached the provider, so it is
    booked at the whole reservation, once, and the slot comes back."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            call = rig.call()
            await asyncio.wait_for(rig.provider.message_arrived.wait(), WAIT_S)
            if handler_too:
                call.cancel()
            rig.job().cancel()
            await call.finished()
            await rig.idle()
            rig.assert_closed(spent=[WORST], sources=[CostSource.ASSUMED_WORST_CASE])
            assert rig.releases() == []  # not a cent handed back
            line = only(rig.log())
            assert (line["outcome"], line["billing"]) == ("uncertain", "assumed_worst_case")
            assert D(line["booked_usd"]) == WORST
            await rig.serves_the_next_request()

    run(scenario)


# ------------------------------------------------------------------------ settlement pending


def hold_the_settlement(rig: Rig, method: str, phase: str) -> tuple[LedgerHold, Any]:
    """Arrange for the ledger to be busy when the request settles, in one of the two ways."""
    if phase == "running":
        return rig.hold(method), None
    return rig.hold(None), "queued"


@pytest.mark.parametrize("phase", ["running", "queued"])
@pytest.mark.parametrize("who", ["handler", "task", "both"])
def test_a_request_whose_settlement_is_pending_is_booked_at_its_usage_once(
    make_config: Callable[..., GatewayConfig], who: str, phase: str
) -> None:
    """The answer is in hand and the ledger is busy: cancelling the handler, the task or both cannot
    stop the booking, cannot book it twice and cannot make the log say something else."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            call = rig.call()
            await asyncio.wait_for(rig.provider.message_arrived.wait(), WAIT_S)
            hold, queued = hold_the_settlement(rig, "settle_exact", phase)
            if queued:
                await hold.reached()
            rig.provider.message_gate.set()  # the answer arrives; its settlement meets the busy ledger
            if queued:
                await rig.until(hold.queued, "the settlement to queue behind the busy thread")
            else:
                await hold.reached()
            if who in ("handler", "both"):
                call.cancel()
            if who in ("task", "both"):
                rig.job().cancel()
            hold.release()
            await call.finished()
            await rig.until(lambda: rig.spends() != [], "the settlement to be written")
            await rig.idle()
            rig.assert_closed(spent=[ACTUAL], sources=[CostSource.PRICE_TABLE])
            line = only(rig.log())
            assert (line["outcome"], line["billing"], line["booked_usd"]) == (
                "ok",
                "exact",
                "0.0014",
            )
            await rig.serves_the_next_request()

    run(scenario)


@pytest.mark.parametrize("phase", ["running", "queued"])
@pytest.mark.parametrize("who", ["handler", "task", "both"])
def test_a_request_booked_in_full_is_booked_in_full_once_whatever_is_cancelled(
    make_config: Callable[..., GatewayConfig], who: str, phase: str
) -> None:
    """The provider answered 502 (billing cannot be established): the whole reservation is booked,
    once, even if the handler, the task or both are cancelled while that booking is pending."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            rig.provider.answer = lambda request: httpx.Response(
                502, json={"type": "error", "error": {"type": "api_error", "message": "x"}}
            )
            call = rig.call()
            await asyncio.wait_for(rig.provider.message_arrived.wait(), WAIT_S)
            hold, queued = hold_the_settlement(rig, "settle_assumed", phase)
            if queued:
                await hold.reached()
            rig.provider.message_gate.set()
            if queued:
                await rig.until(hold.queued, "the booking to queue behind the busy thread")
            else:
                await hold.reached()
            if who in ("handler", "both"):
                call.cancel()
            if who in ("task", "both"):
                rig.job().cancel()
            hold.release()
            await call.finished()
            await rig.until(lambda: rig.spends() != [], "the booking to be written")
            await rig.idle()
            rig.assert_closed(spent=[WORST], sources=[CostSource.ASSUMED_WORST_CASE])
            assert rig.releases() == []
            line = only(rig.log())
            assert (line["outcome"], line["billing"]) == ("uncertain", "assumed_worst_case")
            await rig.serves_the_next_request()

    run(scenario)


def test_a_provider_refusal_is_released_not_booked_even_when_the_client_has_left(
    make_config: Callable[..., GatewayConfig],
) -> None:
    """The only case in which a sent request costs nothing: a well-formed provider rejection."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            rig.provider.answer = lambda request: httpx.Response(
                400,
                json={"type": "error", "error": {"type": "invalid_request_error", "message": "x"}},
            )
            call = rig.call()
            await asyncio.wait_for(rig.provider.message_arrived.wait(), WAIT_S)
            call.cancel()
            await call.finished()
            rig.provider.message_gate.set()
            await rig.until(lambda: rig.releases() != [], "the reservation to be released")
            await rig.idle()
            rig.assert_closed(spent=[])
            assert only(rig.log())["outcome"] == "unbilled_error"
            await rig.serves_the_next_request()

    run(scenario)


# -------------------------------------------------------------------------------- stopping


def test_a_stop_does_not_interrupt_a_settlement(make_config: Callable[..., GatewayConfig]) -> None:
    """The grace period ends while the ledger is busy settling an answer that is already in hand.
    Only a request that waits for the provider is cancelled then; a settlement is left to finish,
    so the request is booked at the usage it reported, not at its worst case, and once."""

    async def scenario() -> None:
        async with running(make_config, shutdown_grace_s=0.05) as rig:
            call = rig.call()
            hold = rig.hold("settle_exact")
            await hold.reached()  # answered; the ledger thread is inside the settlement
            stopping = asyncio.ensure_future(rig.app.shutdown())
            await rig.until(lambda: rig.app.state.closing, "the gateway to start stopping")
            await asyncio.sleep(
                0.5
            )  # ten times the grace period: the request used to be cancelled here
            hold.release()
            await asyncio.wait_for(stopping, WAIT_S)
            await call.finished()
            rig.assert_closed(spent=[ACTUAL], sources=[CostSource.PRICE_TABLE])
            line = only(rig.log())
            assert (line["outcome"], line["billing"], line["booked_usd"]) == (
                "ok",
                "exact",
                "0.0014",
            )

    run(scenario)


# ---------------------------------------------------------------------------- streaming


def stream_is_booked_in_full(rig: Rig) -> None:
    rig.assert_closed(spent=[WORST], sources=[CostSource.ASSUMED_WORST_CASE])
    assert rig.releases() == []
    line = only(rig.log())
    assert (line["outcome"], line["billing"], line["stream"]) == (
        "uncertain",
        "assumed_worst_case",
        True,
    )
    assert rig.provider.closed == 1, "the connection to the provider was left open"


def test_a_stream_whose_handler_is_cancelled_before_the_provider_answers_is_still_booked(
    make_config: Callable[..., GatewayConfig],
) -> None:
    """Nobody will ever read the answer: the response the task returns is dropped unread."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.message_gate = asyncio.Event()
            rig.provider.stream()
            call = rig.call(stream=True)
            await asyncio.wait_for(rig.provider.message_arrived.wait(), WAIT_S)
            call.cancel()
            await call.finished()
            rig.provider.message_gate.set()
            await rig.until(lambda: rig.spends() != [], "the stream to be booked")
            await rig.idle()
            stream_is_booked_in_full(rig)
            await rig.serves_the_next_request()

    run(scenario)


def test_a_stream_whose_server_is_cancelled_while_it_sends_the_first_bytes_is_still_booked(
    make_config: Callable[..., GatewayConfig],
) -> None:
    """The provider has answered and the gateway's response reached the server, which is stuck
    sending its head (a client that does not read) when it is cancelled: the body generator never
    started, so it has no ``finally`` in which to book the request."""

    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.stream()
            blocked = asyncio.Event()  # never set: the head is never sent
            call = rig.call(stream=True, hold_start=blocked)
            await asyncio.wait_for(call.start_blocked.wait(), WAIT_S)
            call.cancel()
            await call.finished()
            assert call.task.cancelled()
            await rig.until(lambda: rig.spends() != [], "the stream to be booked")
            await rig.idle()
            stream_is_booked_in_full(rig)
            await rig.serves_the_next_request()

    run(scenario)


def test_an_unexpected_error_inside_the_gateway_books_the_request_in_full_and_stops_it(
    make_config: Callable[..., GatewayConfig],
) -> None:
    """Not a cancellation but the same promise: whatever ends the request, it is booked, the slot
    comes back, and the gateway stops admitting (an exception nobody expected)."""

    async def scenario() -> None:
        async with running(make_config) as rig:

            def explode(request: httpx.Request) -> httpx.Response:
                raise RuntimeError("the transport is broken in a way nobody foresaw")

            rig.provider.answer = explode
            call = rig.call()
            await call.finished()
            assert call.status == 502
            await rig.idle()
            assert rig.app.state.halted is not None
            assert [spend.amount for spend in rig.spends()] == [WORST]
            assert rig.ledger.state().total.reserved == 0
            assert rig.app._slot()._value == rig.config.max_concurrent
            line = only(rig.log())
            assert (line["outcome"], line["billing"]) == ("uncertain", "assumed_worst_case")

    run(scenario)


def test_a_stream_whose_client_leaves_in_the_middle_is_booked_in_full(
    make_config: Callable[..., GatewayConfig],
) -> None:
    async def scenario() -> None:
        async with running(make_config) as rig:
            gate = asyncio.Event()
            rig.provider.stream(hold_after=3, gate=gate)  # three events, then silence
            call = rig.call(stream=True)
            await rig.until(
                lambda: sum(1 for m in call.messages if m["type"] == "http.response.body") >= 3,
                "three events to reach the client",
            )
            call.leave()
            await call.finished()
            await rig.until(lambda: rig.spends() != [], "the stream to be booked")
            await rig.idle()
            gate.set()
            stream_is_booked_in_full(rig)
            await rig.serves_the_next_request()

    run(scenario)


def test_a_stream_that_is_read_to_its_end_is_settled_at_its_usage_once(
    make_config: Callable[..., GatewayConfig],
) -> None:
    async def scenario() -> None:
        async with running(make_config) as rig:
            rig.provider.stream()
            call = rig.call(stream=True)
            await call.finished()
            assert call.status == 200
            await rig.idle()
            rig.assert_closed(spent=[ACTUAL], sources=[CostSource.PRICE_TABLE])
            line = only(rig.log())
            assert (line["outcome"], line["billing"], line["stream"]) == ("ok", "exact", True)
            assert rig.provider.closed == 1
            await rig.serves_the_next_request()

    run(scenario)
