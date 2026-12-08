"""A scriptable fake of the Anthropic Messages API, on a loopback port.  No real network, no key.

It is a small hand-written HTTP/1.1 server over ``asyncio`` streams so that a test controls the
exact bytes: a reply with chosen usage numbers and latency, an error status, a connection that
is reset (``SO_LINGER`` 0, so the peer sees an RST), a response cut in the middle, a request that
is never answered, an SSE stream that stops after N events, malformed usage.

Every request that reaches ``/v1/messages`` or ``/v1/messages/count_tokens`` is recorded, so a
test can assert that a refused request forwarded *nothing*.  The mock insists on its own fake
key in ``x-api-key`` (HTTP 401 otherwise), which proves the gateway sends the real key and not
the client's token.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import struct
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

FAKE_KEY = "sk-ant-api03-FAKE-KEY-for-tests-only-0123456789abcdef"


def usage(
    input_tokens: int = 100,
    output_tokens: int = 50,
    *,
    cache_read: int = 0,
    cache_write_5m: int = 0,
    cache_write_1h: int = 0,
    **extra: Any,
) -> dict[str, Any]:
    """Build the ``usage`` object of a Messages API response."""
    body: dict[str, Any] = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_creation_input_tokens": cache_write_5m + cache_write_1h,
        "cache_read_input_tokens": cache_read,
        "cache_creation": {
            "ephemeral_5m_input_tokens": cache_write_5m,
            "ephemeral_1h_input_tokens": cache_write_1h,
        },
        "service_tier": "standard",
    }
    body.update(extra)
    return body


def message(model: str, text: str, usage_object: dict[str, Any] | None) -> dict[str, Any]:
    """Build a Messages API response body."""
    body: dict[str, Any] = {
        "id": "msg_mock",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
    }
    if usage_object is not None:
        body["usage"] = usage_object
    return body


@dataclass
class Recorded:
    """One request the mock received."""

    method: str
    path: str
    headers: dict[str, str]
    body: bytes
    at: float = field(default_factory=time.monotonic)

    def json(self) -> Any:
        return json.loads(self.body)


@dataclass
class Reply:
    """A normal JSON answer."""

    status: int = 200
    body: Any = None  # dict -> JSON; bytes -> raw; None -> default message
    usage: dict[str, Any] | None = None
    omit_usage: bool = False
    text: str = "ok"
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0


@dataclass
class Reset:
    """Read the request, wait ``delay`` seconds, then reset the connection without answering."""

    delay: float = 0.0


@dataclass
class Hang:
    """Read the request and never answer (until the mock stops or ``seconds`` pass)."""

    seconds: float = 30.0


@dataclass
class Truncated:
    """Send the headers and half of the JSON body, then reset the connection."""

    usage: dict[str, Any] | None = None


@dataclass
class Stream:
    """An SSE stream.  ``cut_after`` stops after that many events; ``reset`` aborts with an RST."""

    usage_start: dict[str, Any] | None = None
    output_tokens: int = 50
    cut_after: int | None = None
    reset: bool = False
    clean_cut: bool = False  # close with a proper chunk terminator but without message_stop
    malformed_event: bool = False
    error_event: bool = False
    stall: float = 0.0
    delay: float = 0.0
    text: str = "ok"
    delta_usage: dict[str, Any] | None = None  # replaces the usage of message_delta when set


Behavior = Reply | Reset | Hang | Truncated | Stream


class MockUpstream:
    """The fake provider.  Use as a context manager or call :meth:`start` and :meth:`stop`."""

    def __init__(self, *, key: str = FAKE_KEY) -> None:
        self.key = key
        self.messages: list[Recorded] = []
        self.counts: list[Recorded] = []
        self.other: list[Recorded] = []
        self.default_reply = Reply()
        self.scripted: deque[Behavior] = deque()
        self.decide: Callable[[Recorded], Behavior | None] | None = None
        self.count_value: Callable[[Any], int] | int | None = lambda body: 321
        self.count_status = 200
        self.count_delay = 0.0
        self.count_body_override: bytes | None = None
        self.in_flight = 0
        self.max_in_flight = 0
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop: asyncio.Event | None = None
        self.port = 0

    # --------------------------------------------------------------------------- control

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def total_requests(self) -> int:
        """Requests that would be billed (``/v1/messages``); count_tokens calls are free."""
        return len(self.messages)

    def reset(self) -> None:
        with self._lock:
            self.messages.clear()
            self.counts.clear()
            self.other.clear()
            self.scripted.clear()
            self.max_in_flight = 0

    def script(self, *behaviors: Behavior) -> None:
        """Queue behaviors for the next requests, in order."""
        self.scripted.extend(behaviors)

    def start(self) -> MockUpstream:
        ready = threading.Event()

        def run() -> None:
            asyncio.run(self._serve(ready))

        self._thread = threading.Thread(target=run, name="mock-upstream", daemon=True)
        self._thread.start()
        if not ready.wait(10):
            raise RuntimeError("the mock upstream did not start")
        return self

    def stop(self) -> None:
        if self._loop is not None and self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread is not None:
            self._thread.join(timeout=10)

    def __enter__(self) -> MockUpstream:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # ---------------------------------------------------------------------------- server

    async def _serve(self, ready: threading.Event) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        server = await asyncio.start_server(self._client, "127.0.0.1", 0, backlog=1024)
        self.port = server.sockets[0].getsockname()[1]
        ready.set()
        await self._stop.wait()
        server.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(server.wait_closed(), timeout=2)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                line = await reader.readline()
                if not line:
                    return
                method, target, _ = line.decode("latin-1").split(" ", 2)
                headers: dict[str, str] = {}
                while True:
                    header_line = await reader.readline()
                    if header_line in (b"\r\n", b"\n", b""):
                        break
                    name, _, value = header_line.decode("latin-1").partition(":")
                    headers[name.strip().lower()] = value.strip()
                length = int(headers.get("content-length", "0"))
                body = await reader.readexactly(length) if length else b""
                keep = await self._dispatch(Recorded(method, target, headers, body), writer)
                if not keep:
                    return
        except (ConnectionError, asyncio.IncompleteReadError):
            return
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    async def _dispatch(self, request: Recorded, writer: asyncio.StreamWriter) -> bool:
        path = request.path.split("?")[0]
        if path == "/v1/messages/count_tokens" and request.method == "POST":
            with self._lock:
                self.counts.append(request)
            return await self._count(request, writer)
        if path != "/v1/messages" or request.method != "POST":
            with self._lock:
                self.other.append(request)
            await self._send_json(
                writer,
                404,
                {"type": "error", "error": {"type": "not_found_error", "message": "no"}},
            )
            return True
        with self._lock:
            self.messages.append(request)
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if request.headers.get("x-api-key") != self.key:
                await self._send_json(
                    writer,
                    401,
                    {
                        "type": "error",
                        "error": {"type": "authentication_error", "message": "invalid x-api-key"},
                    },
                )
                return True
            behavior = self._next(request)
            return await self._play(behavior, request, writer)
        finally:
            with self._lock:
                self.in_flight -= 1

    def _next(self, request: Recorded) -> Behavior:
        if self.decide is not None:
            chosen = self.decide(request)
            if chosen is not None:
                return chosen
        with self._lock:
            if self.scripted:
                return self.scripted.popleft()
        return self.default_reply

    async def _count(self, request: Recorded, writer: asyncio.StreamWriter) -> bool:
        if self.count_delay:
            await asyncio.sleep(self.count_delay)
        if self.count_body_override is not None:
            await self._send_raw(writer, 200, self.count_body_override)
            return True
        if self.count_value is None or self.count_status != 200:
            status = self.count_status if self.count_status != 200 else 404
            await self._send_json(
                writer,
                status,
                {"type": "error", "error": {"type": "not_found_error", "message": "unsupported"}},
            )
            return True
        value = self.count_value(request.json()) if callable(self.count_value) else self.count_value
        await self._send_json(writer, 200, {"input_tokens": value})
        return True

    async def _play(
        self, behavior: Behavior, request: Recorded, writer: asyncio.StreamWriter
    ) -> bool:
        model = (
            request.json().get("model", "claude-opus-5-5") if request.body else "claude-opus-5-5"
        )
        if isinstance(behavior, Reply):
            if behavior.delay:
                await asyncio.sleep(behavior.delay)
            if behavior.body is not None:
                payload = behavior.body
            else:
                payload = message(
                    model,
                    behavior.text,
                    None if behavior.omit_usage else (behavior.usage or usage()),
                )
            if isinstance(payload, bytes):
                await self._send_raw(writer, behavior.status, payload, behavior.headers)
            else:
                await self._send_json(writer, behavior.status, payload, behavior.headers)
            return True
        if isinstance(behavior, Reset):
            if behavior.delay:
                await asyncio.sleep(behavior.delay)
            self._reset(writer)
            return False
        if isinstance(behavior, Hang):
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._stop.wait()), timeout=behavior.seconds)  # type: ignore[union-attr]
            self._reset(writer)
            return False
        if isinstance(behavior, Truncated):
            full = json.dumps(message(model, "cut", behavior.usage or usage())).encode()
            head = (
                f"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: {len(full)}\r\n\r\n"
            ).encode()
            writer.write(head + full[: len(full) // 2])
            await writer.drain()
            await asyncio.sleep(0.05)
            self._reset(writer)
            return False
        return await self._stream(behavior, model, writer)

    async def _stream(self, behavior: Stream, model: str, writer: asyncio.StreamWriter) -> bool:
        if behavior.delay:
            await asyncio.sleep(behavior.delay)
        start = behavior.usage_start or usage(100, 1)
        events: list[tuple[str, Any]] = [
            (
                "message_start",
                {"type": "message_start", "message": {**message(model, "", None), "usage": start}},
            ),
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": behavior.text},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                    "usage": (
                        behavior.delta_usage
                        if behavior.delta_usage is not None
                        else {"output_tokens": behavior.output_tokens}
                    ),
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
        if behavior.error_event:
            events.insert(
                3,
                ("error", {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}),
            )
        head = "HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
        writer.write(head.encode())
        sent = 0
        for name, data in events:
            if behavior.cut_after is not None and sent >= behavior.cut_after:
                break
            text = (
                "{not json"
                if behavior.malformed_event and name == "content_block_delta"
                else json.dumps(data)
            )
            chunk = f"event: {name}\ndata: {text}\n\n".encode()
            writer.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            await writer.drain()
            sent += 1
            if behavior.stall:
                await asyncio.sleep(behavior.stall)
        if behavior.cut_after is not None and sent < len(events):
            if behavior.clean_cut:
                writer.write(b"0\r\n\r\n")
                await writer.drain()
                return False
            await asyncio.sleep(0.05)
            if behavior.reset:
                self._reset(writer)
            else:
                writer.close()
            return False
        writer.write(b"0\r\n\r\n")
        await writer.drain()
        return True

    # ------------------------------------------------------------------------- low level

    @staticmethod
    def _reset(writer: asyncio.StreamWriter) -> None:
        sock = writer.get_extra_info("socket")
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        writer.transport.abort()

    async def _send_json(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        payload: Any,
        headers: dict[str, str] | None = None,
    ) -> None:
        await self._send_raw(writer, status, json.dumps(payload).encode(), headers)

    @staticmethod
    async def _send_raw(
        writer: asyncio.StreamWriter,
        status: int,
        body: bytes,
        headers: dict[str, str] | None = None,
    ) -> None:
        lines = [
            f"HTTP/1.1 {status} X",
            "content-type: application/json",
            f"content-length: {len(body)}",
        ]
        lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
        await writer.drain()
