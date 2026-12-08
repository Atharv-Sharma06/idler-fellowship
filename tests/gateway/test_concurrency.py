"""Many requests at once: the ceiling holds and the provider sees only what was admitted.

The clients are real concurrent HTTP connections to a real gateway process thread, not calls
into the controller.  The ceiling is set so that only a handful of worst-case reservations fit,
and the provider's answers are made expensive so that spending (not only reserving) uses it up.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import Counter
from collections.abc import Callable
from decimal import Decimal

import httpx
import pytest
from gwsupport import Harness
from mock_upstream import Reply, usage

from cascadebench.budget import Reservation, Spend

D = Decimal
Factory = Callable[..., Harness]

# The standard request (count of 321 tokens, max_tokens 1000 on Opus 5.5) reserves 0.0296208 USD.
WORST = D("0.0296208")
EXPENSIVE = usage(866, 1000)  # 866 x 4/MTok + 1000 x 20/MTok = 0.023464 USD


async def fire(h: Harness, count: int, *, body: dict | None = None) -> list[httpx.Response]:
    payload = json.dumps(body or h.body())
    limits = httpx.Limits(max_connections=count + 8, max_keepalive_connections=count + 8)
    async with httpx.AsyncClient(
        base_url=h.base_url, timeout=120.0, limits=limits, trust_env=False
    ) as client:
        headers = {"x-api-key": h.token, "content-type": "application/json"}
        return list(
            await asyncio.gather(
                *[
                    client.post("/v1/messages", content=payload, headers=headers)
                    for _ in range(count)
                ]
            )
        )


class Monitor:
    """Reads the ledger in a loop and records the largest committed amount it ever saw."""

    def __init__(self, h: Harness) -> None:
        self._h = h
        self._stop = threading.Event()
        self.largest = D(0)
        self.reads = 0
        self.errors: list[str] = []
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                total = self._h.ledger.state().total
            except Exception as exc:  # pragma: no cover - would fail the test below
                self.errors.append(f"{type(exc).__name__}: {exc}")
                return
            self.largest = max(self.largest, total.spent + total.reserved)
            self.reads += 1
            time.sleep(0.002)

    def __enter__(self) -> Monitor:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(10)


@pytest.mark.parametrize("max_concurrent", [256, 3], ids=["unbounded", "three-at-a-time"])
def test_two_hundred_and_forty_requests_against_a_ceiling_for_a_handful(
    start_gateway: Factory, max_concurrent: int
) -> None:
    ceiling = WORST * D("5.5")
    h = start_gateway(ceiling_usd=ceiling, per_request_cap_usd=WORST, max_concurrent=max_concurrent)
    h.mock.default_reply = Reply(usage=EXPENSIVE, delay=0.15)

    with Monitor(h) as monitor:
        responses = asyncio.run(fire(h, 240))

    codes = Counter(response.status_code for response in responses)
    assert set(codes) <= {200, 401, 429}, codes
    admitted = codes[200]
    assert 1 <= admitted <= 6, codes  # a handful: the ceiling cannot hold more answers than this

    # The provider saw exactly the admitted requests, no more.
    assert h.mock.total_requests == admitted
    entries = h.ledger.entries()
    assert sum(isinstance(e.body, Reservation) for e in entries) == admitted
    assert sum(isinstance(e.body, Spend) for e in entries) == admitted

    # The ceiling was never exceeded, at any instant a reader could look.
    assert monitor.errors == [] and monitor.reads > 20
    assert monitor.largest <= ceiling
    final = h.ledger.state().total
    assert final.reserved == 0
    assert final.spent == admitted * D("0.023464") <= ceiling

    # Refusals came with the right class: final ones are 401, contention is 429 with retry-after.
    for response in responses:
        if response.status_code == 429:
            assert response.headers["x-cascadebench-refusal"] == "budget_busy"
            assert int(response.headers["retry-after"]) >= 1
        elif response.status_code == 401:
            assert response.headers["x-cascadebench-refusal"] == "ceiling_exhausted"
    assert h.ledger.verify().ok


def test_every_request_is_admitted_when_the_ceiling_allows(start_gateway: Factory) -> None:
    h = start_gateway(max_concurrent=64)
    h.mock.default_reply = Reply(usage=usage(100, 50), delay=0.05)
    responses = asyncio.run(fire(h, 200))
    assert {response.status_code for response in responses} == {200}
    assert h.mock.total_requests == 200
    assert h.mock.max_in_flight > 1  # the requests really were concurrent at the provider
    state = h.ledger.state().total
    assert state.spent == 200 * D("0.0014") and state.reserved == 0
    assert h.ledger.verify().ok
    assert len({line["request_id"] for line in h.log()}) == 200


def test_contention_is_retryable_but_exhaustion_is_final(start_gateway: Factory) -> None:
    h = start_gateway(ceiling_usd=WORST * D("1.5"), per_request_cap_usd=WORST)
    h.mock.script(Reply(delay=1.0, usage=usage(100, 50)))  # the first request holds its reservation
    first: list[httpx.Response] = []
    thread = threading.Thread(target=lambda: first.append(h.post()))
    thread.start()
    time.sleep(0.4)
    waiting = h.post()  # would fit if the first were released: contention
    assert waiting.status_code == 429
    assert waiting.headers["x-cascadebench-refusal"] == "budget_busy"
    assert h.mock.total_requests == 1
    thread.join(30)
    assert first[0].status_code == 200
    retried = h.post()  # the first has settled at its actual cost; there is room again
    assert retried.status_code == 200
    assert h.mock.total_requests == 2


def settle_down(h: Harness, *, quiet_s: float = 1.0, timeout_s: float = 60.0) -> None:
    """Return when the gateway has done nothing for ``quiet_s`` seconds and holds nothing.

    "Nothing reserved" at one instant does not mean "nothing left to do".  uvicorn does not cancel
    the handler of a client that has gone: its request waits for a slot, is reserved, forwarded and
    booked like any other.  So while a queue of such requests drains, the ledger passes through
    zero between one request and the next (an answer has been settled and the request queued
    behind it has not reserved yet, a few milliseconds), and a test that stops waiting at the
    first zero reads two reservations on its very next look (0.0592416 USD = 2 x 0.0296208, the
    two slots).  The queue never stays silent for a second: what is looked at is the ledger's head,
    the provider's request counts, the gateway's counters and its requests in flight.
    """
    deadline = time.monotonic() + timeout_s
    last: tuple[object, ...] | None = None
    since = time.monotonic()
    while True:
        status = h.status()
        state = h.ledger.state()
        look = (
            state.head.seq,
            h.mock.total_requests,
            len(h.mock.counts),
            status["in_flight"],
            tuple(sorted(status["counters"].items())),
        )
        now = time.monotonic()
        if look != last:
            last, since = look, now
        elif now - since >= quiet_s and state.total.reserved == 0 and status["in_flight"] == 0:
            return
        assert now < deadline, f"the gateway did not settle down: {look}"
        time.sleep(0.05)


def test_the_semaphore_does_not_lose_requests_under_cancellation(start_gateway: Factory) -> None:
    """Clients that vanish while queued must not leave a reservation or a slot behind.

    (The deterministic version, which cancels the handler at each await point, is
    ``test_cancellation.py``; this one is the same promise through a real server and real sockets.)
    """
    h = start_gateway(max_concurrent=2)
    h.mock.default_reply = Reply(delay=0.5, usage=usage(100, 50))

    async def impatient() -> int:
        async with httpx.AsyncClient(base_url=h.base_url, timeout=0.15, trust_env=False) as client:
            headers = {"x-api-key": h.token, "content-type": "application/json"}
            results = await asyncio.gather(
                *[
                    client.post("/v1/messages", content=json.dumps(h.body()), headers=headers)
                    for _ in range(12)
                ],
                return_exceptions=True,
            )
        # Every client that did not get its answer, however it failed (a timeout, a pool timeout,
        # a reset): they are all gone.
        return sum(isinstance(result, Exception) for result in results)

    assert asyncio.run(impatient()) >= 8
    settle_down(h)
    assert h.reserved() == 0
    assert h.ledger.verify().ok
    # The gateway still works afterwards: every slot was given back, so two requests overlap.
    h.mock.default_reply = Reply(delay=0.3, usage=usage(100, 50))
    h.mock.max_in_flight = 0
    assert {r.status_code for r in asyncio.run(fire(h, 2))} == {200}
    assert h.mock.max_in_flight == 2
    h.mock.default_reply = Reply(usage=usage(100, 50))
    assert [h.post().status_code for _ in range(4)] == [200] * 4
    spent_entries = [e for e in h.ledger.entries() if isinstance(e.body, Spend)]
    assert len(spent_entries) == h.mock.total_requests
    assert h.reserved() == 0
