"""The gateway as an ASGI application.

Request pipeline for ``POST /v1/messages`` (every step before the reservation can refuse, and a
refusal sends nothing to the provider):

1. **authenticate** the per-run bearer token (``x-api-key`` or ``Authorization: Bearer``);
2. refuse when the gateway is *halted* (an anomaly or an unverifiable ledger stopped it), shutting
   down, or has served ``max_requests_total`` requests;
3. read the body (size-limited) and **validate** it against the allow-list (``request``);
4. apply the **request-rate cap** (transient refusal: HTTP 429 with ``retry-after``);
5. check the **price table is fresh**;
6. take a slot of the **concurrency limit** (and look at step 2 again);
7. obtain the **input-token bound** (provider count, else the byte bound), look at step 2 once
   more (the count can take seconds), compute the **worst-case cost** (``bounds``) and check it
   against the **per-request cap**;
8. **reserve** the worst case atomically on the ledger (``admission``), which refuses while the
   ledger's head anchor cannot be written;
9. look at step 2 a last time (a halt that came while the reservation was written gives the
   reservation back, unspent), forward to the provider, and **settle**:

   =============================================  ========================================
   provider answer                                 booked
   =============================================  ========================================
   2xx with valid, fully modelled usage            cost of the usage, rest released
   2xx whose usage is missing or malformed         full reservation (``assumed_worst_case``)
   2xx reporting unmodelled usage                  full reservation, gateway halts
   cost above the reservation (anomaly)            the cost, gateway halts
   provider error with a well-formed error body    nothing (released) if its status is in
   and status in ``unbilled_error_statuses``       ``unbilled_error_statuses``
   any other status (502, 503, 504, redirects...)  full reservation
   transport failure, timeout, reset, cancel,     full reservation
   truncated or malformed stream
   =============================================  ========================================

Who owns a request, from the reservation on (docs/GATEWAY.md 5.9):

* the **handler** (the task the ASGI server runs) owns it only until the reservation exists; a
  cancellation before that point gives back the slot, and a reservation that was being written is
  released (nothing was sent);
* the **request task** (``_run_admitted``) owns it from the reservation on: the handler only waits
  for it behind ``asyncio.shield``, so a client that leaves, or a server that cancels the handler,
  does not reach it.  Only ``shutdown`` cancels it, and only while it waits for the provider; it
  then books the worst case;
* the **settlement** (``_start_settlement``) is the booking: the ledger write and what follows it
  (request record, log line, counters, halting rules).  It runs in a task of its own that nothing
  cancels, exactly once per request: whoever else ends the request (a cancelled task, a response
  nobody reads) joins it instead of booking again.

If the ledger itself cannot record a settlement the reservation simply stays open (it still counts
against the ceiling), the gateway halts, and the next start books it as spent.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import hmac
import json
import re
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Final

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from cascadebench.budget import Ledger, PriceTable, load_price_table
from cascadebench.budget.money import ZERO, exact_add
from cascadebench.budget.pricing import default_pricing_path
from cascadebench.gateway.admission import (
    BudgetController,
    Settlement,
    SettlementFailed,
    Ticket,
)
from cascadebench.gateway.bounds import (
    ActualCost,
    input_token_bound,
    price_usage,
    worst_case_cost,
)
from cascadebench.gateway.config import GatewayConfig
from cascadebench.gateway.credentials import Scrubber, Secret
from cascadebench.gateway.errors import REFUSAL_HEADER, Refusal, error_envelope
from cascadebench.gateway.records import (
    read_sessions_record,
    record_halt,
    write_sessions_record,
)
from cascadebench.gateway.reqlog import RequestLog, utc_stamp
from cascadebench.gateway.request import DEFAULT_SESSION_KEY, AnalyzedRequest, analyze_request
from cascadebench.gateway.upstream import FORWARDED_RESPONSE_HEADERS, Upstream

__all__ = ["ACCOUNT_ERROR_CODE", "GatewayApp", "RuntimeState"]

_ALL_METHODS: Final = ["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"]
#: The ``refusal`` field of the request-log line of the one request that made the gateway halt
#: because of the provider's answer about the account (it is passed on to the client as the
#: provider sent it, so the client cannot tell it from the agent's own failure; the log can).
ACCOUNT_ERROR_CODE: Final = "provider_account_error"
#: What the provider says when the account itself is out of money: the owner-set spend limit of a
#: workspace or organization (HTTP 400, docs/research/api_costs.md section 2.3) or an empty credit
#: balance.  Every later request will fail the same way, so the gateway stops instead of letting
#: each remaining trial end in an error that looks like the agent's.
_ACCOUNT_LIMIT: Final = re.compile(
    r"you have reached your specified|credit balance is too low", re.IGNORECASE
)
#: ``error.details.error_code`` values that say the same thing without a sentence: the usage tier's
#: monthly spend cap is reached (HTTP 429 ``rate_limit_error``, no ``retry-after``: "Retries cannot
#: succeed", docs/research/api_costs.md section 2.3).  It is a 429, so without this it would be
#: taken for a rate limit that passes: released as an unbilled error, never counted as a failure, and
#: the run would go on asking.  Matched exactly and only at ``error.details.error_code`` of a
#: well-formed provider error envelope: ``ramp_limit_exceeded`` (a rate that passes) and every
#: other code, and the code anywhere else in the body, are not this.
_ACCOUNT_ERROR_CODES: Final = frozenset({"enforced_spend_limit_reached"})
_EVENT_END: Final = re.compile(rb"\r?\n\r?\n")
_MAX_EVENT_BUFFER: Final = 4 * 1024 * 1024


@dataclass
class RuntimeState:
    """What the gateway knows about itself while running."""

    halted: str | None = None
    closing: bool = False
    consecutive_failures: int = 0
    counters: dict[str, int] = field(default_factory=dict)

    def count(self, name: str) -> None:
        """Increase counter ``name`` by one."""
        self.counters[name] = self.counters.get(name, 0) + 1


class _StreamTracker:
    """Follows the events of a Messages API stream and remembers what billing needs."""

    def __init__(self) -> None:
        self._buffer = b""
        self.start_usage: dict[str, Any] | None = None
        #: Everything the ``message_delta`` events reported, later values over earlier ones.
        self.delta_usage: dict[str, Any] = {}
        #: What the *last* ``message_delta`` itself reported: the usage of a stream is cumulative,
        #: so the final count is the one in the final event, and nowhere else.
        self.final_usage: dict[str, Any] | None = None
        self.model: str | None = None
        self.stopped = False
        self.error = False
        self.malformed = False

    def feed(self, chunk: bytes) -> list[bytes]:
        """Add received bytes; return the complete events (raw, with their blank line)."""
        self._buffer += chunk
        if len(self._buffer) > _MAX_EVENT_BUFFER:
            self.malformed = True
            self._buffer = b""
            return []
        events: list[bytes] = []
        while True:
            match = _EVENT_END.search(self._buffer)
            if match is None:
                return events
            raw, self._buffer = self._buffer[: match.end()], self._buffer[match.end() :]
            self._inspect(raw)
            events.append(raw)

    @property
    def incomplete_tail(self) -> bool:
        """Whether bytes of an unfinished event are pending."""
        return bool(self._buffer.strip())

    def _inspect(self, raw: bytes) -> None:
        data_lines = [line[5:].strip() for line in raw.splitlines() if line.startswith(b"data:")]
        if not data_lines:
            return
        try:
            event = json.loads(b"\n".join(data_lines))
        except ValueError:
            self.malformed = True
            return
        if not isinstance(event, dict):
            self.malformed = True
            return
        kind = event.get("type")
        if kind == "message_start":
            message = event.get("message")
            usage = message.get("usage") if isinstance(message, dict) else None
            if isinstance(usage, dict):
                self.start_usage = dict(usage)
            else:
                self.malformed = True
            if isinstance(message, dict) and isinstance(message.get("model"), str):
                self.model = message["model"]
        elif kind == "message_delta":
            usage = event.get("usage")
            if isinstance(usage, dict):
                reported = {k: v for k, v in usage.items() if v is not None}
                before, after = self.delta_usage.get("output_tokens"), reported.get("output_tokens")
                if type(before) is int and type(after) is int and after < before:
                    self.malformed = True  # cumulative counts never go down: not to be trusted
                self.delta_usage.update(reported)
                self.final_usage = reported
            else:
                self.malformed = True
        elif kind == "message_stop":
            self.stopped = True
        elif kind == "error":
            self.error = True

    def merged_usage(self) -> dict[str, Any] | None:
        """The usage object of the whole stream, or ``None`` if it cannot be trusted.

        ``None`` makes the settlement uncertain: the whole reservation is booked.  That is also the
        answer when the final ``message_delta`` does not carry the output count itself.  An earlier
        delta that did is only a lower bound of what was generated, and priced alone it would book
        less than the provider billed.
        """
        if self.start_usage is None or self.final_usage is None or self.malformed or self.error:
            return None
        if not self.stopped:
            return None
        if "output_tokens" not in self.final_usage:
            # message_start only carries the output tokens counted so far (a placeholder), and an
            # earlier message_delta only the ones counted by then; the final count is in the final
            # message_delta.  Without it the output would be priced as less than it was.
            return None
        return {**self.start_usage, **self.delta_usage}


def _provider_message(body: bytes) -> str:
    """The ``error.message`` of a well-formed provider error body, else an empty string."""
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    error = data.get("error") if isinstance(data, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message if isinstance(message, str) else ""


def _provider_error(body: bytes) -> bool:
    """Whether ``body`` is a well-formed Anthropic error envelope."""
    try:
        data = json.loads(body)
    except ValueError:
        return False
    return (
        isinstance(data, dict)
        and data.get("type") == "error"
        and isinstance(data.get("error"), dict)
        and isinstance(data["error"].get("type"), str)
    )


def _provider_error_code(body: bytes) -> str:
    """The ``error.details.error_code`` of a well-formed provider error body, else ``""``."""
    if not _provider_error(body):
        return ""
    details = json.loads(body)["error"].get("details")
    code = details.get("error_code") if isinstance(details, dict) else None
    return code if isinstance(code, str) else ""


def _account_limit_reason(body: bytes, status: int) -> str | None:
    """Why the provider's answer means that the account itself can spend no more, or ``None``.

    Three answers do: the owner-set spend limit of an organization or workspace and an empty credit
    balance (recognised by their documented sentences, whatever the status), and the usage tier's
    monthly spend cap (recognised by its documented error code).  Every later request would fail
    the same way, so the gateway stops instead of letting each remaining trial end in an error that
    looks like the agent's.
    """
    if _ACCOUNT_LIMIT.search(_provider_message(body)):
        return (
            f"the provider reports that the account's spend limit is reached or its credit "
            f"is exhausted (HTTP {status}); raise the limit or add credit, then restart the "
            "gateway"
        )
    code = _provider_error_code(body)
    if code in _ACCOUNT_ERROR_CODES:
        return (
            f"the provider reports that the account's monthly spend cap (its usage tier) is "
            f"reached (HTTP {status}, {code}): no request can succeed before the cap resets at "
            "00:00 UTC on the first day of the next month; wait for it or ask for a higher tier, "
            "then restart the gateway"
        )
    return None


class _StreamResponse(StreamingResponse):
    """A streaming response that tells the gateway when the server is done with it.

    The body generator books the request when it ends or is cancelled.  A generator that never
    started has no ``finally`` to run, though: a server that cancels the handler while the
    provider is still answering never reads the response, and one that is cancelled while it sends
    the first bytes never iterates the body.  ``finished`` is called in both cases (and after a
    normal end, when it has nothing left to do), so that the request is booked and its slot and
    connection are given back whichever way the response ends.
    """

    def __init__(
        self, content: AsyncIterator[bytes], *, finished: Callable[[], None], **kwargs: Any
    ) -> None:
        super().__init__(content, **kwargs)
        self.finished = finished

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.finished()


class GatewayApp:
    """The gateway: validation, admission, forwarding, settlement, logging."""

    def __init__(
        self,
        config: GatewayConfig,
        *,
        api_key: Secret,
        token: str,
        prices: PriceTable | None = None,
        ledger: Ledger | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        today: Callable[[], date] | None = None,
        session: str | None = None,
    ) -> None:
        self.config = config
        self.prices = (
            prices
            if prices is not None
            else load_price_table(
                config.pricing_path if config.pricing_path is not None else default_pricing_path()
            )
        )
        self.ledger = (
            ledger
            if ledger is not None
            else Ledger(config.ledger, lock_timeout_s=config.ledger_lock_timeout_s)
        )
        extra: dict[str, Any] = {}
        if today is not None:
            extra["today"] = today
        self.controller = BudgetController(
            config=config, ledger=self.ledger, prices=self.prices, session=session, **extra
        )
        self.scrubber = Scrubber([api_key, token])
        self.state = RuntimeState()
        self._token = token.encode("utf-8")
        self._log = RequestLog(config.request_log_path, self.scrubber)
        self._upstream = Upstream(config, api_key, transport=transport)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gateway-ledger")
        self._semaphore: asyncio.Semaphore | None = None
        self._semaphore_loop: asyncio.AbstractEventLoop | None = None
        self._admitted: deque[float] = deque()
        self._pending: set[asyncio.Task[Any]] = set()
        #: The tasks in ``_pending`` that are settlements (or the release of an unsent
        #: reservation): ``shutdown`` waits for them and never cancels them.
        self._settlements: set[asyncio.Task[Any]] = set()
        self._total_admitted = 0
        self._monotonic = time.monotonic
        # Sessions (trials) refused for their own cost cap: kept across restarts, because the
        # trial they name is over (records.py).
        self._cap_refused: dict[str, dict[str, Any]] = read_sessions_record(config)
        # What was booked as spent without knowing whether the provider billed it (a reset, a
        # timeout, a 5xx, malformed usage) since this start: "phantom" spend, bounded by
        # ``max_uncertain_spend_usd`` because the failure breaker only counts consecutive failures.
        self._uncertain_booked = ZERO

    # ------------------------------------------------------------------------ lifecycle

    def asgi(self) -> Starlette:
        """Return the ASGI application."""
        return Starlette(
            routes=[
                Route("/v1/messages", self._messages, methods=_ALL_METHODS),
                Route("/_cb/health", self._health, methods=_ALL_METHODS),
                Route("/_cb/status", self._status, methods=_ALL_METHODS),
                Route("/{path:path}", self._not_served, methods=_ALL_METHODS),
            ],
            lifespan=self._lifespan,
        )

    @asynccontextmanager
    async def _lifespan(self, app: Starlette) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await self.shutdown()

    async def shutdown(self) -> None:
        """Stop admitting, let settlements finish (up to the grace period), close everything."""
        self.state.closing = True
        pending = {task for task in self._pending if not task.done()}
        if pending:
            _, still = await asyncio.wait(pending, timeout=self.config.shutdown_grace_s)
            # What is still running now waits for the provider: it is cancelled, and books its
            # worst case.  A settlement is the booking itself and is never cancelled.
            for task in still - self._settlements:
                task.cancel()
            for _ in range(3):  # the bookings of the cancelled requests start only now
                outstanding = {task for task in self._pending if not task.done()}
                if not outstanding:
                    break
                await asyncio.wait(outstanding, timeout=10.0)
        await self._upstream.aclose()
        self._pool.shutdown(wait=True)
        self._log.close()

    def close_unstarted(self) -> None:
        """Release the files and threads of an app that never served (startup refused)."""
        self._pool.shutdown(wait=False)
        self._log.close()

    def _slot(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._semaphore is None or self._semaphore_loop is not loop:
            self._semaphore = asyncio.Semaphore(self.config.max_concurrent)
            self._semaphore_loop = loop
        return self._semaphore

    def _spawn(self, coroutine: Awaitable[Any], *, settlement: bool = False) -> asyncio.Task[Any]:
        task = asyncio.ensure_future(coroutine)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        if settlement:
            self._settlements.add(task)
            task.add_done_callback(self._settlements.discard)
        return task

    def _start_settlement(
        self, record: dict[str, Any], work: Coroutine[Any, Any, Any]
    ) -> asyncio.Task[Any]:
        """Start the settlement of a request, or return the one that is already under way.

        A settlement is the booking: the ledger write and everything that follows it (the request
        record, the log line, the counters, the halting rules).  It runs in a task of its own that
        nothing cancels.  The task that waits for it can be cancelled, and so can the handler, and
        ``shutdown`` leaves it alone; so a request is booked once and logged as what was booked,
        however the tasks around it end.  A second caller (a request whose task was cancelled while
        its settlement was under way) joins the task that exists instead of booking again.  Only a
        settlement that ended without booking anything (the ledger could not record it) is tried
        again.
        """
        task: asyncio.Task[Any] | None = record.get("_settling")
        if task is not None and (not task.done() or record.get("_settled")):
            work.close()
            return task
        task = self._spawn(work, settlement=True)
        record["_settling"] = task
        return task

    async def _settling(self, record: dict[str, Any], work: Coroutine[Any, Any, Any]) -> Any:
        """Run ``work`` as the settlement of a request and wait for it, shielded."""
        return await asyncio.shield(self._start_settlement(record, work))

    async def _in_ledger(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, functools.partial(function, *args, **kwargs))

    def halt(self, reason: str) -> None:
        """Stop admitting requests until the process is restarted."""
        if self.state.halted is None:
            self.state.halted = self.scrubber.text(reason)
            record_halt(self.config, reason=self.state.halted, session=self.controller.session)

    # ----------------------------------------------------------------------------- helpers

    def _log_line(self, record: dict[str, Any], started: float, **extra: Any) -> None:
        record.update(extra)
        record["latency_ms"] = int((self._monotonic() - started) * 1000)
        record["ts"] = utc_stamp()
        if "reason" in record and record["reason"] is not None:
            record["reason"] = self.scrubber.text(str(record["reason"]))[:300]
        self._log.write(record)

    def _json_response(
        self, status: int, message: str, request_id: str, headers: dict[str, str] | None = None
    ) -> Response:
        body = json.dumps(error_envelope(status, message, request_id)).encode("utf-8")
        merged = {"x-cascadebench-request-id": request_id}
        merged.update(headers or {})
        return Response(body, status_code=status, media_type="application/json", headers=merged)

    def _refusal_response(self, refusal: Refusal, request_id: str) -> Response:
        headers = {REFUSAL_HEADER: refusal.code}
        if refusal.retryable:
            headers["retry-after"] = str(refusal.retry_after_s or 5)
        else:
            headers["x-should-retry"] = "false"
        return self._json_response(
            refusal.http_status, self.scrubber.text(refusal.client_text), request_id, headers
        )

    def _authenticate(self, request: Request) -> None:
        presented = request.headers.get("x-api-key")
        if presented is None:
            authorization = request.headers.get("authorization", "")
            if authorization[:7].lower() == "bearer ":
                presented = authorization[7:].strip()
        if presented is None or not hmac.compare_digest(
            presented.encode("utf-8", "replace"), self._token
        ):
            raise Refusal("bad_token", "the bearer token is missing or wrong", status=401)

    def _check_running(self) -> None:
        """Refuse a request when the gateway has halted or is stopping.

        Checked when a request arrives and again when it gets its concurrency slot: a halt is the
        order to stop admitting, and it has to reach the requests that were queued behind the slots
        when it was given, not only the ones that arrive afterwards.
        """
        if self.state.closing:
            raise Refusal("shutting_down", "the gateway is shutting down")
        if self.state.halted is not None:
            raise Refusal("halted", f"the gateway stopped admitting requests: {self.state.halted}")

    def _check_serving(self) -> None:
        self._check_running()
        limit = self.config.max_requests_total
        if limit is not None and self._total_admitted >= limit:
            raise Refusal(
                "request_limit", f"the configured limit of {limit} requests per run is used up"
            )

    def _rate_check(self) -> None:
        now = self._monotonic()
        window = self._admitted
        while window and now - window[0] >= 60.0:
            window.popleft()
        if len(window) >= self.config.max_requests_per_minute:
            wait = max(1, int(60.0 - (now - window[0])) + 1)
            raise Refusal(
                "rate_cap",
                f"more than {self.config.max_requests_per_minute} requests in one minute",
                retryable=True,
                retry_after_s=wait,
            )
        window.append(now)
        self._total_admitted += 1

    async def _read_body(self, request: Request) -> bytes:
        limit = self.config.max_request_bytes
        declared = request.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            raise Refusal("body_too_large", f"the request body is above {limit} bytes")
        chunks: list[bytes] = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise Refusal("body_too_large", f"the request body is above {limit} bytes")
            chunks.append(chunk)
        return b"".join(chunks)

    # ---------------------------------------------------------------------------- endpoints

    async def _health(self, request: Request) -> Response:
        body = {"ok": True, "halted": self.state.halted is not None}
        return Response(json.dumps(body), media_type="application/json")

    async def _status(self, request: Request) -> Response:
        rid = self.controller.new_request_id()
        try:
            self._authenticate(request)
        except Refusal as refusal:
            return self._refusal_response(refusal, rid)
        budget: dict[str, Any] | None
        try:
            snapshot = await self._in_ledger(self.controller.snapshot)
        except Exception as exc:  # report the problem instead of failing: this is a status page
            budget = None
            ledger_error: str | None = type(exc).__name__
        else:
            ledger_error = None
            budget = {
                "ceiling_usd": str(snapshot.ceiling),
                "spent_usd": str(snapshot.spent),
                "reserved_usd": str(snapshot.reserved),
                "available_under_ceiling_usd": str(snapshot.under_ceiling),
                "experiment_limit_usd": (
                    None if snapshot.experiment_limit is None else str(snapshot.experiment_limit)
                ),
                "ledger_head_seq": snapshot.ledger_head_seq,
            }
        body = {
            "session": self.controller.session,
            "halted": self.state.halted,
            "closing": self.state.closing,
            "counters": dict(self.state.counters),
            "in_flight": len(
                [t for t in self._pending if not t.done() and t not in self._settlements]
            ),
            "experiment": self.config.experiment,
            "budget": budget,
            "ledger_error": ledger_error,
            # Whether the ledger's head anchor can be written.  While it cannot, new requests are
            # refused with `ledger_anchor_unwritable`; the gateway admits again by itself.
            "ledger_anchor": self.controller.anchor_status(),
            "per_session_cap_usd": (
                None
                if self.config.per_session_cap_usd is None
                else str(self.config.per_session_cap_usd)
            ),
            "limits": self.config.enforced_limits(),
            "sessions_refused_for_cap": sorted(self._cap_refused),
        }
        return Response(json.dumps(body), media_type="application/json")

    async def _not_served(self, request: Request) -> Response:
        rid = self.controller.new_request_id()
        started = self._monotonic()
        refusal = Refusal(
            "not_served",
            f"this gateway serves only POST /v1/messages ({request.method} "
            f"{request.url.path[:60]} is not served)",
            status=404,
        )
        self.state.count("refused")
        try:
            self._authenticate(request)
        except Refusal:
            # Anybody who can reach the loopback port may ask for any path: only a client that
            # holds the token gets a line in the request log, so the log cannot be grown by a
            # stranger.
            self.state.count("unauthenticated")
            return self._refusal_response(refusal, rid)
        self._log_line(
            {
                "request_id": rid,
                "session": self.controller.session,
                "endpoint": request.url.path[:80],
                "outcome": "refused",
                "status": 404,
                "refusal": refusal.code,
                "reason": refusal.message,
                "billing": "none",
            },
            started,
        )
        return self._refusal_response(refusal, rid)

    # ----------------------------------------------------------------- POST /v1/messages

    async def _messages(self, request: Request) -> Response:
        request_id = self.controller.new_request_id()
        started = self._monotonic()
        record: dict[str, Any] = {
            "request_id": request_id,
            "session": self.controller.session,
            "endpoint": "messages",
            "billing": "none",
        }
        slot_held = False
        ticket: Ticket | None = None
        job: asyncio.Task[Any] | None = None
        try:
            if request.method != "POST":
                raise Refusal(
                    "method_not_allowed",
                    f"{request.method} is not served here; use POST",
                    status=405,
                )
            self.state.count("requests")
            self._authenticate(request)
            self._check_serving()
            raw = await self._read_body(request)
            analyzed = analyze_request(raw, request.headers, config=self.config, prices=self.prices)
            record.update(
                model=analyzed.model,
                stream=analyzed.stream,
                max_tokens=analyzed.max_tokens,
                client_session=analyzed.client_session,
                session_key=analyzed.session_key,
            )
            self._rate_check()
            self.controller.check_prices_fresh()
            await self._slot().acquire()
            slot_held = True
            self._check_running()  # the gateway may have halted while this request waited
            counted = await self._upstream.count_tokens(analyzed)
            # ... or while the free token count was under way (up to count_timeout_s): a halt is
            # the order to stop admitting, and nothing may be reserved or sent after it.
            self._check_running()
            bound, source = input_token_bound(
                byte_bound=analyzed.byte_bound_tokens,
                counted=counted,
                margin_factor=self.config.count_margin_factor,
                margin_tokens=self.config.count_margin_tokens,
                extra_tokens=analyzed.uncounted_bytes,
            )
            worst = worst_case_cost(
                self.prices,
                analyzed.model,
                input_tokens=bound,
                max_tokens=analyzed.max_tokens,
                multiplier=self.config.worst_case_multiplier,
            )
            record.update(
                input_bound_tokens=bound, input_bound_source=source, reserved_usd=str(worst)
            )
            if worst > self.config.per_request_cap_usd:
                raise Refusal(
                    "request_too_costly",
                    f"the worst-case cost of this request is {worst} USD "
                    f"(input bound {bound} tokens by {source}, max_tokens "
                    f"{analyzed.max_tokens}), above the per-request cap of "
                    f"{self.config.per_request_cap_usd} USD",
                )
            ticket = await self._reserve(
                request_id=request_id,
                model=analyzed.model,
                amount=worst,
                input_bound=bound,
                max_tokens=analyzed.max_tokens,
                session_key=analyzed.session_key,
                basis=(
                    f"gateway worst case: input <= {bound} tokens ({source}), "
                    f"max_tokens {analyzed.max_tokens}, model {analyzed.model}"
                ),
            )
            record.update(ledger_unit=ticket.unit, ledger_seq=ticket.reservation_seq)
            # The reservation exists: from here on a task, not this handler, owns the request, its
            # settlement and its slot.  Nothing may come between the reservation and this line.
            self.state.count("admitted")
            job = self._spawn(self._run_admitted(request_id, record, started, analyzed, ticket))
        except Refusal as refusal:
            self._give_back(slot_held, ticket)
            return self._finish_refusal(refusal, request_id, record, started)
        except BaseException:
            if job is None:
                self._give_back(slot_held, ticket)
            raise
        try:
            return await asyncio.shield(job)
        except asyncio.CancelledError:
            # The client left, or the server cancelled this handler, while the task works.  The
            # task goes on and books the request; a stream it hands back will be read by nobody.
            job.add_done_callback(self._drop_unread_stream)
            raise

    def _give_back(self, slot_held: bool, ticket: Ticket | None) -> None:
        """End a request that has no task: free its slot and the reservation it may have written.

        Nothing was sent to the provider before the task starts, so a reservation can be released
        without a spend.
        """
        if slot_held:
            self._slot().release()
        if ticket is not None:
            self._spawn(self._release_unsent(ticket), settlement=True)

    @staticmethod
    def _drop_unread_stream(job: asyncio.Task[Any]) -> None:
        """The handler was cancelled before it could take the task's response: a stream in it is
        read by nobody, so the request has to be booked now."""
        if job.cancelled() or job.exception() is not None:
            return
        response = job.result()
        if isinstance(response, _StreamResponse):
            response.finished()

    def _finish_refusal(
        self, refusal: Refusal, request_id: str, record: dict[str, Any], started: float
    ) -> Response:
        if refusal.halt:
            self.halt(f"{refusal.code}: {refusal.message}")
        if refusal.code == "session_cap_exceeded":
            self._note_cap_refusal(record, refusal)
        self.state.count("refused")
        self._log_line(
            record,
            started,
            outcome="refused",
            status=refusal.http_status,
            refusal=refusal.code,
            reason=refusal.message,
        )
        return self._refusal_response(refusal, request_id)

    def _note_cap_refusal(self, record: dict[str, Any], refusal: Refusal) -> None:
        """Remember that a trial was stopped by its own cost cap (and write the record)."""
        key = str(record.get("session_key") or DEFAULT_SESSION_KEY)
        now = utc_stamp()
        entry = self._cap_refused.setdefault(key, {"refusals": 0, "first_refused_at": now})
        entry["refusals"] = int(entry.get("refusals", 0)) + 1
        entry["last_refused_at"] = now
        entry["client_session"] = record.get("client_session")
        entry["gateway_session"] = self.controller.session
        for name, value in (refusal.details or {}).items():
            if name != "session_key":
                entry[name] = value
        write_sessions_record(self.config, self._cap_refused, session=self.controller.session)
        self.state.count("session_cap_refused")

    async def _reserve(self, **kwargs: Any) -> Ticket:
        future = asyncio.ensure_future(self._in_ledger(self.controller.reserve, **kwargs))
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # The client left while the reservation was being written.  Nothing was sent, so the
            # reservation can be released as soon as it exists.
            def cleanup(done: asyncio.Future[Ticket]) -> None:
                if done.cancelled() or done.exception() is not None:
                    return
                self._spawn(self._release_unsent(done.result()), settlement=True)

            future.add_done_callback(cleanup)
            raise

    async def _release_unsent(self, ticket: Ticket) -> None:
        try:
            await self._in_ledger(
                self.controller.release_unbilled,
                ticket,
                reason="the client left before the request was sent; nothing was forwarded",
            )
        except SettlementFailed:
            self.halt("a reservation could not be released")

    async def _release_unsent_booking(
        self, record: dict[str, Any], ticket: Ticket, reason: str
    ) -> None:
        """Give back the reservation of a request that was refused after it had one (a settlement).

        Marks the record as settled (nothing booked) so that nothing books it a second time.
        """
        try:
            await asyncio.shield(
                self._in_ledger(self.controller.release_unbilled, ticket, reason=reason)
            )
        except SettlementFailed:
            self.halt("a reservation could not be released")
            record["reason"] = f"{reason}; release failed, the reservation stays open"
        else:
            record["booked_usd"] = "0"
            record["_settled"] = True

    # -------------------------------------------------------------------- after admission

    async def _run_admitted(
        self,
        request_id: str,
        record: dict[str, Any],
        started: float,
        analyzed: AnalyzedRequest,
        ticket: Ticket,
    ) -> Response:
        released = False

        def release_slot() -> None:
            nonlocal released
            if not released:
                released = True
                self._slot().release()

        try:
            try:
                # Immediately before forwarding: the gateway may have halted, or started to stop,
                # while the reservation was being written (the ledger lock can be held for up to
                # ledger_lock_timeout_s).  Nothing has been sent yet, so the reservation is given
                # back and the request is refused; after a halt no new request reaches the provider.
                self._check_running()
            except Refusal as refusal:
                self.state.count("released_unsent")
                await self._settling(
                    record,
                    self._release_unsent_booking(
                        record, ticket, f"{refusal.code}: nothing was forwarded"
                    ),
                )
                return self._finish_refusal(refusal, request_id, record, started)
            if analyzed.stream:
                return await self._run_stream(
                    request_id, record, started, analyzed, ticket, release_slot
                )
            return await self._run_json(request_id, record, started, analyzed, ticket)
        except asyncio.CancelledError:
            if not record.get("_settled"):
                # Joins the settlement if one is under way (the answer was in hand): then the
                # request is booked once, at what it reported, not a second time at the worst case.
                await self._settling(
                    record,
                    self._book_uncertain(
                        ticket,
                        record,
                        started,
                        "the gateway was stopped while the request was in flight",
                    ),
                )
            raise
        except BaseException as exc:  # never leave a reservation behind
            if not record.get("_settled"):
                await self._settling(
                    record,
                    self._book_uncertain(
                        ticket,
                        record,
                        started,
                        f"unexpected {type(exc).__name__} inside the gateway",
                    ),
                )
            self.halt(f"unexpected {type(exc).__name__} inside the gateway")
            return self._json_response(
                502, "the gateway failed while handling this request", request_id
            )
        finally:
            if not record.get("_stream_open"):
                release_slot()

    async def _run_json(
        self,
        request_id: str,
        record: dict[str, Any],
        started: float,
        analyzed: AnalyzedRequest,
        ticket: Ticket,
    ) -> Response:
        try:
            upstream = await self._upstream.post(analyzed)
        except (httpx.HTTPError, OSError) as exc:
            return await self._settling(
                record, self._transport_failure(request_id, record, started, ticket, exc)
            )
        record["upstream_status"] = upstream.status_code
        body = upstream.content
        headers = self._pass_headers(upstream.headers)
        if self.config.log_content_hashes:
            record["body_sha256"] = analyzed.body_sha256
            record["response_sha256"] = hashlib.sha256(body).hexdigest()
        await self._settling(
            record, self._settle_response(upstream.status_code, body, record, started, ticket)
        )
        headers["x-cascadebench-request-id"] = request_id
        return Response(self.scrubber.data(body), status_code=upstream.status_code, headers=headers)

    def _pass_headers(self, upstream_headers: httpx.Headers) -> dict[str, str]:
        passed: dict[str, str] = {}
        for name in FORWARDED_RESPONSE_HEADERS:
            value = upstream_headers.get(name)
            if value is not None:
                passed[name] = self.scrubber.text(value)
        for name, value in upstream_headers.items():
            if name.lower().startswith("anthropic-ratelimit-"):
                passed[name.lower()] = self.scrubber.text(value)
        return passed

    async def _transport_failure(
        self,
        request_id: str,
        record: dict[str, Any],
        started: float,
        ticket: Ticket,
        exc: BaseException,
    ) -> Response:
        timed_out = isinstance(exc, httpx.TimeoutException)
        reason = f"the provider connection failed after the request was sent: {type(exc).__name__}"
        status = 504 if timed_out else 502
        record["status"] = status
        await self._book_uncertain(ticket, record, started, reason)
        self._upstream_failed()
        return self._json_response(
            status,
            "the model provider could not be reached or did not answer in time",
            request_id,
        )

    def _upstream_failed(self) -> None:
        self.state.consecutive_failures += 1
        limit = self.config.max_consecutive_upstream_failures
        if self.state.consecutive_failures >= limit:
            self.halt(f"{limit} provider failures in a row; check the provider before restarting")

    def _note_uncertain(self, booked: Decimal) -> None:
        """Add to the phantom-spend total and halt when it passes ``max_uncertain_spend_usd``."""
        self._uncertain_booked = exact_add(self._uncertain_booked, booked)
        limit = self.config.max_uncertain_spend_usd
        if limit is not None and self._uncertain_booked > limit:
            self.halt(
                f"{self._uncertain_booked} USD was booked as spent for requests whose billing could "
                f"not be established, above max_uncertain_spend_usd ({limit} USD); the provider or "
                "the network needs a look before the gateway is restarted"
            )

    async def _book_uncertain(
        self, ticket: Ticket, record: dict[str, Any], started: float, reason: str
    ) -> Settlement | None:
        """Book the full reservation as spent (billing cannot be established)."""
        settlement: Settlement | None = None
        try:
            settlement = await asyncio.shield(
                self._in_ledger(self.controller.settle_assumed, ticket, reason=reason)
            )
        except SettlementFailed:
            self.halt("the ledger could not record a settlement")
            record["reason"] = f"{reason}; settlement failed, the reservation stays open"
        else:
            record["billing"] = "assumed_worst_case"
            record["booked_usd"] = str(settlement.booked)
            record["_settled"] = True
            self._note_uncertain(settlement.booked)
        self.state.count("uncertain")
        self._log_line(
            record,
            started,
            outcome="uncertain",
            status=record.get("status") or 502,
            reason=record.get("reason") or reason,
        )
        return settlement

    async def _settle_response(
        self,
        status: int,
        body: bytes,
        record: dict[str, Any],
        started: float,
        ticket: Ticket,
    ) -> str:
        """Settle a complete (non-streamed) provider answer; returns the outcome name."""
        config = self.config
        record["status"] = status
        if 200 <= status < 300:
            try:
                data = json.loads(body)
                usage = data["usage"]
                if not isinstance(usage, dict):
                    raise TypeError("usage")
                answered = data.get("model")
                actual = price_usage(
                    self.prices,
                    ticket.model,
                    usage,
                    response_model=answered if isinstance(answered, str) else None,
                )
            except (ValueError, TypeError, KeyError, ArithmeticError, LookupError) as exc:
                await self._book_uncertain(
                    ticket,
                    record,
                    started,
                    f"the provider answered but its usage is missing or malformed "
                    f"({type(exc).__name__})",
                )
                self._upstream_failed()
                return "uncertain"
            return await self._settle_exact(actual, record, started, ticket)
        if config.halt_on_account_error and status in (401, 403):
            # The provider refuses the gateway's own credentials (a revoked key, a workspace out
            # of credit or limit, a model that is not permitted).  Every request will fail the
            # same way, and each trial would end as an AuthenticationError that looks like the
            # agent's failure: stop, and say why.  Nothing was billed (or it is booked below).
            self.halt(
                f"the provider rejected the gateway's credentials with HTTP {status}: the key "
                "may be revoked, the workspace out of credit or at its spend limit, or a "
                "permission missing; fix it, then restart the gateway"
            )
            record["refusal"] = ACCOUNT_ERROR_CODE
        elif config.halt_on_account_error and (reason := _account_limit_reason(body, status)):
            self.halt(reason)
            record["refusal"] = ACCOUNT_ERROR_CODE
        if status in config.unbilled_error_statuses and _provider_error(body):
            return await self._settle_unbilled(status, record, started, ticket)
        await self._book_uncertain(
            ticket,
            record,
            started,
            f"the provider answered HTTP {status}; billing cannot be established",
        )
        if status >= 500:
            self._upstream_failed()
        return "uncertain"

    async def _settle_unbilled(
        self, status: int, record: dict[str, Any], started: float, ticket: Ticket
    ) -> str:
        reason = f"the provider rejected the request with HTTP {status} before generating output"
        try:
            await asyncio.shield(
                self._in_ledger(self.controller.release_unbilled, ticket, reason=reason)
            )
        except SettlementFailed:
            self.halt("the ledger could not record a settlement")
            record["reason"] = f"{reason}; release failed, the reservation stays open"
        else:
            record["booked_usd"] = "0"
            record["_settled"] = True
        if status >= 500:
            self._upstream_failed()
        elif status != 429:
            self.state.consecutive_failures = 0
        self.state.count("unbilled_error")
        self._log_line(
            record,
            started,
            outcome="unbilled_error",
            upstream_status=status,
            reason=record.get("reason") or reason,
        )
        return "unbilled_error"

    async def _settle_exact(
        self, actual: ActualCost, record: dict[str, Any], started: float, ticket: Ticket
    ) -> str:
        usage = actual.usage
        record["tokens"] = {
            "input": usage.uncached_input_tokens,
            "cache_read": usage.cache_read_tokens,
            "cache_write_5m": usage.cache_write_5m_tokens,
            "cache_write_1h": usage.cache_write_1h_tokens,
            "output": usage.output_tokens,
        }
        record["actual_usd"] = str(actual.cost)
        anomalies: list[str] = []
        if actual.unmodelled:
            anomalies.append(f"the response reports unmodelled usage: {list(actual.unmodelled)}")
        if usage.prompt_tokens > ticket.input_bound:
            anomalies.append(
                f"the prompt had {usage.prompt_tokens} tokens, above the bound of "
                f"{ticket.input_bound} used for the reservation"
            )
        if usage.output_tokens > ticket.max_tokens:
            anomalies.append(
                f"the response billed {usage.output_tokens} output tokens, above max_tokens "
                f"{ticket.max_tokens}"
            )
        if actual.cost > ticket.reserved:
            anomalies.append(
                f"the cost {actual.cost} USD is above the reservation {ticket.reserved} USD"
            )
        try:
            if actual.unmodelled:
                settlement = await asyncio.shield(
                    self._in_ledger(
                        self.controller.settle_assumed,
                        ticket,
                        reason="usage that the price table does not model: " + anomalies[0],
                        amount=actual.cost,
                    )
                )
                record["billing"] = "assumed_worst_case"
            else:
                settlement = await asyncio.shield(
                    self._in_ledger(
                        self.controller.settle_exact, ticket, amount=actual.cost, usage=usage
                    )
                )
                record["billing"] = "exact"
        except SettlementFailed:
            self.halt("the ledger could not record a settlement")
            record["reason"] = "settlement failed, the reservation stays open"
            self.state.count("uncertain")
            self._log_line(record, started, outcome="uncertain")
            return "uncertain"
        record["booked_usd"] = str(settlement.booked)
        record["_settled"] = True
        self.state.consecutive_failures = 0
        if anomalies:
            reason = "; ".join(anomalies)
            self.state.count("anomaly")
            if self.config.halt_on_anomaly:
                self.halt(reason)
            self._log_line(record, started, outcome="anomaly", reason=reason)
            return "anomaly"
        self.state.count("ok")
        self._log_line(record, started, outcome="ok")
        return "ok"

    # ------------------------------------------------------------------------ streaming

    async def _run_stream(
        self,
        request_id: str,
        record: dict[str, Any],
        started: float,
        analyzed: AnalyzedRequest,
        ticket: Ticket,
        release_slot: Callable[[], None],
    ) -> Response:
        try:
            upstream = await self._upstream.open_stream(analyzed)
        except (httpx.HTTPError, OSError) as exc:
            return await self._settling(
                record, self._transport_failure(request_id, record, started, ticket, exc)
            )
        record["upstream_status"] = upstream.status_code
        if not (200 <= upstream.status_code < 300):
            body = await upstream.aread()
            await upstream.aclose()
            await self._settling(
                record, self._settle_response(upstream.status_code, body, record, started, ticket)
            )
            headers = self._pass_headers(upstream.headers)
            headers["x-cascadebench-request-id"] = request_id
            return Response(
                self.scrubber.data(body), status_code=upstream.status_code, headers=headers
            )
        record["_stream_open"] = True
        headers = self._pass_headers(upstream.headers)
        headers["x-cascadebench-request-id"] = request_id
        headers.setdefault("content-type", "text/event-stream; charset=utf-8")
        headers["cache-control"] = "no-cache"
        return _StreamResponse(
            self._stream_body(request_id, record, started, ticket, upstream, release_slot),
            finished=functools.partial(
                self._abandon_stream, record, started, ticket, upstream, release_slot
            ),
            status_code=upstream.status_code,
            headers=headers,
        )

    def _abandon_stream(
        self,
        record: dict[str, Any],
        started: float,
        ticket: Ticket,
        upstream: httpx.Response,
        release_slot: Callable[[], None],
    ) -> None:
        """The server is done with a stream response: book the request if nothing has yet.

        When the body ran to its end, or was cancelled in the middle, its ``finally`` has booked the
        request and there is nothing to do.  Otherwise the body never started, or was left
        suspended and dropped: the request was sent and nobody read the answer, so billing cannot
        be established, and the full reservation is booked.  The slot and the connection come back.
        """
        if record.get("_settling") is not None:
            return
        self._spawn(self._close_upstream(upstream), settlement=True)
        self._start_settlement(
            record,
            self._settle_stream(
                record,
                started,
                ticket,
                _StreamTracker(),
                "the client left before the stream was read to its end",
                release_slot,
            ),
        )

    async def _stream_body(
        self,
        request_id: str,
        record: dict[str, Any],
        started: float,
        ticket: Ticket,
        upstream: httpx.Response,
        release_slot: Callable[[], None],
    ) -> AsyncIterator[bytes]:
        tracker = _StreamTracker()
        failure: str | None = None
        client_left = False
        try:
            async for chunk in upstream.aiter_raw():
                for event in tracker.feed(chunk):
                    yield self.scrubber.data(event)
            if tracker.incomplete_tail:
                failure = "the provider closed the stream in the middle of an event"
        except asyncio.CancelledError:
            client_left = True
            failure = "the client left before the stream finished"
            raise
        except Exception as exc:
            failure = f"the provider stream failed: {type(exc).__name__}"
        finally:
            settle = self._start_settlement(
                record, self._settle_stream(record, started, ticket, tracker, failure, release_slot)
            )
            with _suppress_cancel():
                await asyncio.shield(self._close_upstream(upstream))
            if not client_left:
                with _suppress_cancel():
                    await asyncio.shield(settle)
        if failure is not None:
            error = {
                "type": "error",
                "error": {"type": "api_error", "message": "the stream ended before it completed"},
            }
            yield f"event: error\ndata: {json.dumps(error)}\n\n".encode()

    @staticmethod
    async def _close_upstream(upstream: httpx.Response) -> None:
        try:
            await upstream.aclose()
        except Exception:  # the connection may already be gone
            return

    async def _settle_stream(
        self,
        record: dict[str, Any],
        started: float,
        ticket: Ticket,
        tracker: _StreamTracker,
        failure: str | None,
        release_slot: Callable[[], None],
    ) -> None:
        try:
            record["status"] = 200
            usage = None if failure is not None else tracker.merged_usage()
            if usage is None:
                reason = failure or (
                    "the stream did not carry complete, well-formed usage "
                    "(no message_stop, a malformed event or an error event)"
                )
                await self._book_uncertain(ticket, record, started, reason)
                self._upstream_failed()
                return
            try:
                actual = price_usage(self.prices, ticket.model, usage, response_model=tracker.model)
            except (ValueError, TypeError, ArithmeticError, LookupError) as exc:
                await self._book_uncertain(
                    ticket,
                    record,
                    started,
                    f"the stream's usage is malformed ({type(exc).__name__})",
                )
                self._upstream_failed()
                return
            await self._settle_exact(actual, record, started, ticket)
        finally:
            release_slot()


class _suppress_cancel:
    """Context manager that swallows a CancelledError raised by an await inside it."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type: type[BaseException] | None, *_: object) -> bool:
        return exc_type is not None and issubclass(exc_type, asyncio.CancelledError)
