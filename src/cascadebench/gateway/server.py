"""Running the gateway: single-instance lock, recovery, a loopback socket, uvicorn.

The order of startup matters and is part of the safety argument:

1. **inspect** (read-only): the ledger verifies, an authorization exists, the ceiling is not
   reached, prices are fresh, every allow-listed model is priced.  Any failure refuses to start.
2. take the **single-instance lock** (``<ledger>.gateway-<experiment>.lock`` next to the real
   ledger file: an ``flock`` that the kernel drops when the process dies, independent of
   ``state_dir`` and of how the ledger path is spelled).  Only now is it certain that every other
   gateway session of this experiment is dead;
3. **recover**: forget the halt record of the previous run (a restart is the decision to continue),
   make the ledger's head anchor current (a crash can leave it behind the last entry; if it cannot
   be written the gateway does not start) and book every reservation left open by a dead session
   as spent, in full;
4. bind a socket on loopback (port 0 picks a free port) and start serving;
5. write the per-run token (mode 0600) and the status file.

The status file holds the pid, session, address, start time and the limits this process enforces,
never a credential.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import FrameType
from typing import Any

import httpx
import uvicorn
from filelock import FileLock, Timeout

from cascadebench.budget import Ledger, PriceTable
from cascadebench.gateway.admission import InspectReport, RecoveredUnit
from cascadebench.gateway.app import GatewayApp
from cascadebench.gateway.config import GatewayConfig
from cascadebench.gateway.credentials import (
    Secret,
    generate_token,
    load_api_key,
    write_token_file,
)
from cascadebench.gateway.errors import StartupError
from cascadebench.gateway.records import clear_halt
from cascadebench.gateway.reqlog import utc_stamp

__all__ = [
    "GatewayServer",
    "StopSignals",
    "acquire_instance_lock",
    "gateway_is_running",
    "read_status_file",
]

_LOCK_WAIT_S = 2.0


class StopSignals:
    """SIGINT and SIGTERM mean "stop gracefully" for as long as the ``with`` block lasts.

    Without this, a signal ended ``serve`` badly: uvicorn runs the graceful shutdown (in-flight
    requests are settled or booked at their worst case by the application's own shutdown) and then
    **re-raises the signal with the previous handler restored**, so SIGTERM killed the process on
    the spot (exit status 143, no ``gateway: stopped`` line, ``gateway.json`` left behind: the
    ``finally`` that releases the socket and unlinks the status file never ran) and SIGINT raised a
    ``KeyboardInterrupt`` with a traceback.  Here the previous handler *is* this one, so the
    re-raised signal lands in :meth:`_handle`, which only notes it; the shutdown that uvicorn did
    stays exactly what it was, and the caller's ``finally`` runs.

    Three phases, one rule each:

    * before the gateway serves (``prepare()``: inspection, the instance lock, recovery, the
      status file) the first signal is only noted; the start finishes and then serves nothing
      (:attr:`requested`), so a stop never leaves a half-finished recovery or a status file
      behind.  A *second* signal in this phase raises ``KeyboardInterrupt`` into the start, which
      cleans up after itself and ends it (a stuck start can be abandoned);
    * from :meth:`serving` on, a signal also tells the uvicorn server to stop (``should_exit``), so
      one that arrives before uvicorn has installed its own handlers is not lost; once uvicorn
      runs, its handlers do the graceful shutdown (a second SIGINT forces it, as uvicorn
      documents; the application's shutdown still settles what is in flight);
    * afterwards the signals uvicorn re-raised arrive here and are noted in :attr:`received`.

    Handlers can only be installed from the main thread; from another thread this does nothing.
    """

    SIGNALS = (signal.SIGINT, signal.SIGTERM)

    def __init__(self) -> None:
        self.received: list[int] = []
        self._server: uvicorn.Server | None = None
        self._previous: dict[int, Any] = {}

    @property
    def requested(self) -> bool:
        """Whether a stop was asked for (a signal arrived) since the block was entered."""
        return bool(self.received)

    @property
    def names(self) -> list[str]:
        """The signals received, as names, once each, in order (``["SIGTERM"]``)."""
        seen: list[str] = []
        for number in self.received:
            name = signal.Signals(number).name
            if name not in seen:
                seen.append(name)
        return seen

    def serving(self, server: uvicorn.Server) -> None:
        """Call right before ``server`` runs: from now on a signal also asks it to stop.

        A signal that came earlier (during the start) is applied now, so that the server starts
        and stops at once, gracefully, instead of serving on as if nothing had been asked.
        """
        self._server = server
        if self.received:
            server.should_exit = True

    def __enter__(self) -> StopSignals:
        if threading.current_thread() is threading.main_thread():
            for number in self.SIGNALS:
                self._previous[number] = signal.signal(number, self._handle)
        return self

    def __exit__(self, *exc: object) -> None:
        for number, handler in self._previous.items():
            signal.signal(number, handler)
        self._previous.clear()

    def _handle(self, number: int, frame: FrameType | None) -> None:
        self.received.append(number)
        if self._server is not None:
            self._server.should_exit = True
        elif len(self.received) > 1:
            raise KeyboardInterrupt  # the operator insists during the start: abandon it


def acquire_instance_lock(config: GatewayConfig) -> FileLock:
    """Take the single-instance lock of ``config``'s (ledger, experiment) or raise StartupError."""
    config.run_dir.mkdir(parents=True, exist_ok=True)
    config.lock_path.parent.mkdir(parents=True, exist_ok=True)
    # A few seconds, not zero: `status` probes this lock (gateway_is_running) for an instant, and
    # a start that coincides with a probe must not be mistaken for a second gateway.
    lock = FileLock(str(config.lock_path), timeout=_LOCK_WAIT_S)
    try:
        lock.acquire()
    except Timeout:
        owner = read_status_file(config)
        who = f" (pid {owner['pid']}, session {owner['session']})" if owner else ""
        raise StartupError(
            f"another gateway already serves experiment {config.experiment!r} on this ledger{who}"
        ) from None
    return lock


def gateway_is_running(config: GatewayConfig) -> bool:
    """Whether some process currently holds the single-instance lock (without taking it)."""
    if not config.lock_path.exists():
        return False
    probe = FileLock(str(config.lock_path), timeout=0)
    try:
        probe.acquire()
    except Timeout:
        return True
    probe.release()
    return False


def read_status_file(config: GatewayConfig) -> dict[str, Any] | None:
    """Return the content of ``gateway.json`` or ``None`` when it is missing or unreadable."""
    try:
        data = json.loads(config.status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class GatewayServer:
    """A gateway bound to a loopback port.  Use :meth:`start` (thread) or :meth:`run_forever`."""

    def __init__(
        self,
        config: GatewayConfig,
        *,
        api_key: Secret | None = None,
        token: str | None = None,
        prices: PriceTable | None = None,
        ledger: Ledger | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        today: Callable[[], date] | None = None,
        session: str | None = None,
        environ: dict[str, str] | None = None,
    ) -> None:
        self.config = config
        self._key = (
            api_key
            if api_key is not None
            else load_api_key(file=config.api_key_file, env=config.api_key_env, environ=environ)
        )
        self.token = token if token is not None else generate_token()
        self.app = GatewayApp(
            config,
            api_key=self._key,
            token=self.token,
            prices=prices,
            ledger=ledger,
            transport=transport,
            today=today,
            session=session,
        )
        self.inspected: InspectReport | None = None
        self.recovered: list[RecoveredUnit] = []
        self._lock: FileLock | None = None
        self._socket: socket.socket | None = None
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self.port = 0

    @property
    def base_url(self) -> str:
        """The URL clients must use (``--base-url``)."""
        return f"http://{self.config.host}:{self.port}"

    # ---------------------------------------------------------------------------- startup

    def prepare(self) -> None:
        """Inspect, lock, recover and bind.  Raises :class:`StartupError` when serving is unsafe."""
        controller = self.app.controller
        try:
            self.inspected = controller.inspect()
            self._lock = acquire_instance_lock(self.config)
        except BaseException:
            self.app.close_unstarted()
            raise
        try:
            clear_halt(self.config)  # restarting is the decision to continue
            controller.anchor_for_start()  # a crash can leave the head anchor behind the ledger
            self.recovered = controller.recover_dead_sessions()
            self._socket = socket.socket(
                socket.AF_INET6 if ":" in self.config.host else socket.AF_INET, socket.SOCK_STREAM
            )
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._socket.bind((self.config.host, self.config.port))
            self._socket.listen(2048)
            self._socket.set_inheritable(False)
            self.port = self._socket.getsockname()[1]
            write_token_file(self.config.token_path, self.token)
            self._write_status()
        except BaseException:
            self._release()
            self.app.close_unstarted()
            raise

    def _write_status(self) -> None:
        record = {
            "pid": os.getpid(),
            "session": self.app.controller.session,
            "host": self.config.host,
            "port": self.port,
            "experiment": self.config.experiment,
            "ledger": str(self.config.ledger),
            "started": utc_stamp(),
            "token_file": str(self.config.token_path),
            # What this process enforces (it read its configuration once, when it started).  The
            # configuration file can be edited later; the status document takes these values, and
            # says so when the file no longer agrees with them (status.collect_status).
            "limits": self.config.enforced_limits(),
        }
        temporary = self.config.status_path.with_name("gateway.json.tmp")
        temporary.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.config.status_path)

    def _uvicorn(self) -> uvicorn.Server:
        settings = uvicorn.Config(
            self.app.asgi(),
            log_level="warning",
            access_log=False,
            lifespan="on",
            limit_concurrency=1024,
            timeout_graceful_shutdown=int(self.config.shutdown_grace_s) + 5,
            server_header=False,
            date_header=False,
        )
        self._server = uvicorn.Server(settings)
        return self._server

    def run_forever(self, signals: StopSignals | None = None) -> None:
        """Serve in the calling (main) thread until SIGINT or SIGTERM, then stop gracefully.

        A signal makes uvicorn stop accepting, let the requests in flight finish (up to
        ``shutdown_grace_s``) and run the application's own shutdown, which books every request
        that did not finish at its worst case.  Then this returns normally, so the caller's
        ``finally`` runs (the socket is closed, the single-instance lock released and
        ``gateway.json`` removed) and the process can say it stopped and exit 0.

        ``signals`` is the :class:`StopSignals` the caller already holds around :meth:`prepare`
        (so that a stop asked for during the start is not lost); without it a private one is used.
        A stop asked for before the gateway serves ends it without serving a request.
        """
        with contextlib.ExitStack() as stack:
            guard = signals if signals is not None else stack.enter_context(StopSignals())
            if self._socket is None:
                self.prepare()
            assert self._socket is not None
            if guard.requested:
                self.abandon()  # asked to stop before the first request: serve nothing
                return
            try:
                server = self._uvicorn()
                guard.serving(server)
                server.run(sockets=[self._socket])
            finally:
                self._release()

    def abandon(self) -> None:
        """Release a prepared gateway that will not serve: socket, lock, status file, log."""
        self._release()
        self.app.close_unstarted()

    def start(self, *, timeout_s: float = 15.0) -> GatewayServer:
        """Serve in a background thread; return when the socket accepts connections."""
        if self._socket is None:
            self.prepare()
        assert self._socket is not None
        server = self._uvicorn()
        sock = self._socket
        self._thread = threading.Thread(
            target=lambda: server.run(sockets=[sock]), name="gateway-server", daemon=True
        )
        self._thread.start()
        deadline = time.monotonic() + timeout_s
        while not server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                self._release()
                raise StartupError("the gateway server did not start")
            time.sleep(0.01)
        return self

    def stop(self) -> None:
        """Stop serving gracefully (settling in-flight requests) and release the lock."""
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=self.config.shutdown_grace_s + 20)
        self._release()

    def _release(self) -> None:
        if self._socket is not None:
            with contextlib.suppress(OSError):
                self._socket.close()
            self._socket = None
        if self._lock is not None:
            with contextlib.suppress(Exception):
                self._lock.release()
            self._lock = None
        with contextlib.suppress(OSError):
            Path(self.config.status_path).unlink()

    def __enter__(self) -> GatewayServer:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def __repr__(self) -> str:
        return (
            f"GatewayServer(experiment={self.config.experiment!r}, port={self.port}, "
            "key=<redacted>, token=<redacted>)"
        )
