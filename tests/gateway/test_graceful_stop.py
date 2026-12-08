"""``serve`` stops gracefully on SIGTERM and SIGINT: exit 0, ``gateway: stopped``, no status file left.

It used to end badly.  uvicorn ran the graceful shutdown and then **re-raised the signal with its
previous handler restored**, so SIGTERM killed the process on the spot (exit status 143, no
``gateway: stopped`` line, ``gateway.json`` left behind, because the ``finally`` that releases the
socket and unlinks the status file never ran) and SIGINT ended in a ``KeyboardInterrupt`` traceback.

These tests run a **real** ``python -m cascadebench.gateway serve`` subprocess against the suite's
fake provider (a loopback server, a fake key, a ledger in a temporary directory) and send it real
signals.  They also show what a stop must not change: a request in flight is finished or booked at
its worst case exactly as before, and a SIGKILL (which is not a stop) is still recovered by
``recover`` and by the next start.  Nothing contacts a real provider.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from gwsupport import MODELS, make_ledger
from mock_upstream import Hang, Reply, usage

from cascadebench.budget import CostSource, Ledger, Release, Reservation, Spend
from cascadebench.gateway import StopSignals
from cascadebench.gateway.server import gateway_is_running, read_status_file
from cascadebench.gateway.status import collect_status

D = Decimal
WORST = D(
    "0.0296208"
)  # the worst case of the 1,000-token request the tests send (see test_recovery)
EXACT = D("0.0014")  # 100 input and 50 output tokens of the default reply, at the table prices


def write_config(directory: Path, config: Any, *, grace_s: int = 5) -> Path:
    path = directory / "gateway.toml"
    path.write_text(
        f"""[gateway]
experiment = "{config.experiment}"
ledger = "{config.ledger}"
ceiling_usd = "17"
per_request_cap_usd = "3"
models = {json.dumps(list(MODELS))}
api_key_file = "{config.api_key_file}"
upstream_base_url = "{config.upstream_base_url}"
state_dir = "{config.state_dir}"
request_timeout_s = 120
shutdown_grace_s = {grace_s}
""",
        encoding="utf-8",
    )
    return path


def child_environment(tmp: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", "/"),
        "PYTHONUNBUFFERED": "1",
        "TMPDIR": str(tmp),
    }


class Serve:
    """A running ``serve`` subprocess: its banner so far, its URL, its token."""

    def __init__(self, process: subprocess.Popen[str], banner: list[str], config: Any) -> None:
        self.process = process
        self.banner = banner
        self.config = config
        listening = next(line for line in banner if "listening on " in line)
        self.url = listening.split("listening on ")[1].split()[0]

    def wait_serving(self, timeout: float = 20.0) -> None:
        """Until the server answers: uvicorn has taken over and its own handlers are installed."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if (
                    httpx.get(f"{self.url}/_cb/health", timeout=2, trust_env=False).status_code
                    == 200
                ):
                    return
            except httpx.HTTPError:
                time.sleep(0.05)
        raise AssertionError("the gateway never answered /_cb/health")

    def post(self, *, max_tokens: int = 1000, timeout: float = 60.0) -> httpx.Response:
        token = self.config.token_path.read_text("ascii").strip()
        return httpx.post(
            f"{self.url}/v1/messages",
            headers={"x-api-key": token, "content-type": "application/json"},
            content=json.dumps(
                {
                    "model": "claude-opus-5-5",
                    "max_tokens": max_tokens,
                    "messages": [{"role": "user", "content": "hello"}],
                }
            ),
            timeout=timeout,
            trust_env=False,
        )

    def finish(self, timeout: float = 60.0) -> tuple[int, str]:
        """Wait for the process to end; return its exit status and everything it printed."""
        try:
            rest = self.process.communicate(timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            self.process.kill()
            rest = self.process.communicate()[0]
            raise AssertionError("the gateway did not end after the signal:\n" + rest) from None
        return self.process.returncode, "\n".join(self.banner) + "\n" + (rest or "")


@contextmanager
def serving(config_path: Path, config: Any, tmp: Path) -> Iterator[Serve]:
    process = subprocess.Popen(
        [sys.executable, "-m", "cascadebench.gateway", "serve", "--config", str(config_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=child_environment(tmp),
    )
    assert process.stdout is not None
    banner: list[str] = []
    deadline = time.monotonic() + 40
    try:
        while time.monotonic() < deadline:
            line = process.stdout.readline()
            if not line:
                break
            banner.append(line.rstrip())
            if "request log" in line:  # the last line of the banner
                break
        else:
            raise AssertionError("the gateway did not start:\n" + "\n".join(banner))
        if not any("listening on" in line for line in banner):
            raise AssertionError("the gateway did not start:\n" + "\n".join(banner))
        yield Serve(process, banner, config)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(30)
        if process.stdout is not None:
            process.stdout.close()


@pytest.fixture
def setup(tmp_path: Path, make_config: Callable[..., Any]) -> tuple[Any, Path]:
    config = make_config()
    make_ledger(config.ledger)
    return config, write_config(tmp_path, config)


def state_file(config: Any) -> Path:
    return config.status_path


# ------------------------------------------------------------------------- the stop itself


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT"])
def test_a_signal_stops_serve_gracefully(
    setup: tuple[Any, Path], tmp_path: Path, name: str
) -> None:
    config, config_path = setup
    with serving(config_path, config, tmp_path) as gateway:
        gateway.wait_serving()
        assert state_file(config).exists() and gateway_is_running(config)
        gateway.process.send_signal(getattr(signal, name))
        code, output = gateway.finish()
    assert code == 0, output  # a graceful stop: not 143 (SIGTERM) and not 130 (SIGINT)
    assert f"gateway: {name} received" in output
    assert output.rstrip().endswith("gateway: stopped"), output
    assert "Traceback" not in output
    assert not state_file(config).exists()  # the status file is removed
    assert not gateway_is_running(config)  # the kernel's instance lock is free
    assert read_status_file(config) is None
    status = collect_status(config)
    assert status["running"] is False and status["gateway"] is None
    assert status["reserved_usd"] == "0" and status["open_gateway_reservations"] == {}
    assert Ledger(config.ledger).verify().ok


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT"])
def test_a_signal_sent_the_moment_the_banner_is_printed_is_not_lost(
    setup: tuple[Any, Path], tmp_path: Path, name: str
) -> None:
    """Between the last line of the banner and the server answering, uvicorn's own handlers are
    not installed yet.  A signal in that window must neither be swallowed (a gateway that goes on
    serving after SIGTERM) nor kill it (a status file left behind)."""
    config, config_path = setup
    for _ in range(3):
        with serving(config_path, config, tmp_path) as gateway:
            gateway.process.send_signal(getattr(signal, name))  # no wait_serving()
            code, output = gateway.finish()
        assert code == 0, output
        assert output.rstrip().endswith("gateway: stopped"), output
        assert "Traceback" not in output
        assert not state_file(config).exists() and not gateway_is_running(config)


def test_a_second_signal_while_it_stops_changes_nothing(
    setup: tuple[Any, Path], tmp_path: Path, mock: Any
) -> None:
    config, config_path = setup
    mock.script(Reply(delay=1.0, usage=usage(100, 50)))
    with serving(config_path, config, tmp_path) as gateway:
        gateway.wait_serving()
        answers: list[Any] = []
        worker = threading.Thread(target=lambda: answers.append(gateway.post()))
        worker.start()
        wait_until(lambda: Ledger(config.ledger).state().total.reserved > 0)
        gateway.process.send_signal(signal.SIGTERM)
        gateway.process.send_signal(signal.SIGTERM)
        code, output = gateway.finish()
        worker.join(30)
    assert code == 0 and output.rstrip().endswith("gateway: stopped"), output
    assert answers and answers[0].status_code == 200
    assert Ledger(config.ledger).state().total.spent == EXACT


# ------------------------------------------------ what a stop must not change: money in flight


def wait_until(condition: Callable[[], bool], timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("the condition did not become true")
        time.sleep(0.05)


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT"])
def test_a_request_that_finishes_within_the_grace_period_is_settled_at_its_real_cost(
    setup: tuple[Any, Path], tmp_path: Path, mock: Any, name: str
) -> None:
    config, config_path = setup
    mock.script(Reply(delay=1.5, usage=usage(100, 50)))
    with serving(config_path, config, tmp_path) as gateway:
        gateway.wait_serving()
        answers: list[Any] = []
        worker = threading.Thread(target=lambda: answers.append(gateway.post()))
        worker.start()
        wait_until(lambda: Ledger(config.ledger).state().total.reserved == WORST)
        gateway.process.send_signal(getattr(signal, name))
        code, output = gateway.finish()
        worker.join(30)
    assert code == 0 and output.rstrip().endswith("gateway: stopped"), output
    assert answers and answers[0].status_code == 200  # the client got its answer
    total = Ledger(config.ledger).state().total
    assert total.reserved == 0 and total.spent == EXACT  # settled exactly: the real usage
    spends = [e.body for e in Ledger(config.ledger).entries() if isinstance(e.body, Spend)]
    assert [s.source for s in spends] == [CostSource.PRICE_TABLE]
    assert not state_file(config).exists()


def test_a_request_still_in_flight_after_the_grace_period_is_booked_at_its_worst_case(
    tmp_path: Path, make_config: Callable[..., Any], mock: Any
) -> None:
    config = make_config(shutdown_grace_s=1.0)
    make_ledger(config.ledger)
    config_path = write_config(tmp_path, config, grace_s=1)
    mock.script(Hang(seconds=60))
    with serving(config_path, config, tmp_path) as gateway:
        gateway.wait_serving()
        failures: list[BaseException] = []

        def call() -> None:
            try:
                gateway.post(timeout=60)
            except Exception as exc:  # the connection is cut when the gateway goes away
                failures.append(exc)

        worker = threading.Thread(target=call)
        worker.start()
        wait_until(lambda: Ledger(config.ledger).state().total.reserved == WORST)
        started = time.monotonic()
        gateway.process.send_signal(signal.SIGTERM)
        code, output = gateway.finish()
        elapsed = time.monotonic() - started
        worker.join(30)
    assert code == 0 and output.rstrip().endswith("gateway: stopped"), output
    assert elapsed < 30  # the grace period (1 s) and uvicorn's extra seconds, not the 60 s hang
    total = Ledger(config.ledger).state().total
    assert total.reserved == 0 and total.spent == WORST  # the full worst case, as spent
    spends = [e.body for e in Ledger(config.ledger).entries() if isinstance(e.body, Spend)]
    assert [s.source for s in spends] == [CostSource.ASSUMED_WORST_CASE]
    assert not [e for e in Ledger(config.ledger).entries() if isinstance(e.body, Release)]
    assert not state_file(config).exists()


# -------------------------------------------------- a SIGKILL is not a stop: recovery as before


def test_a_killed_gateway_is_recovered_by_recover_as_before(
    setup: tuple[Any, Path], tmp_path: Path, mock: Any
) -> None:
    config, config_path = setup
    mock.script(Hang(seconds=60))
    with serving(config_path, config, tmp_path) as gateway:
        gateway.wait_serving()
        worker = threading.Thread(target=lambda: _quietly(gateway.post))
        worker.start()
        wait_until(lambda: Ledger(config.ledger).state().total.reserved == WORST)
        gateway.process.send_signal(signal.SIGKILL)
        code, _ = gateway.finish()
        worker.join(30)
    assert code == -signal.SIGKILL  # no handler ran: this is a crash, not a stop
    assert state_file(config).exists()  # a crash leaves the status file ...
    status = collect_status(config)
    assert status["running"] is False  # ... but the kernel dropped the lock and the pid is dead
    assert status["open_gateway_reservations"], "the request was in flight when it died"
    assert Ledger(config.ledger).state().total.reserved == WORST

    done = subprocess.run(
        [sys.executable, "-m", "cascadebench.gateway", "recover", "--config", str(config_path)],
        capture_output=True,
        text=True,
        check=False,
        env=child_environment(tmp_path),
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "booked 1 open reservation(s) as spent: 0.0296208 USD" in done.stdout
    entries = Ledger(config.ledger).entries()
    total = Ledger(config.ledger).state().total
    assert total.reserved == 0 and total.spent == WORST  # booked as spent, never released
    assert not [e for e in entries if isinstance(e.body, Release)]
    assert sum(isinstance(e.body, Reservation) for e in entries) == 1
    again = subprocess.run(
        [sys.executable, "-m", "cascadebench.gateway", "recover", "--config", str(config_path)],
        capture_output=True,
        text=True,
        check=False,
        env=child_environment(tmp_path),
    )
    assert "booked 0 open reservation(s)" in again.stdout  # idempotent

    # the next start rewrites the stale status file, and its stop removes it
    with serving(config_path, config, tmp_path) as successor:
        successor.wait_serving()
        assert read_status_file(config)["pid"] == successor.process.pid  # type: ignore[index]
        successor.process.send_signal(signal.SIGTERM)
        code, output = successor.finish()
    assert code == 0 and output.rstrip().endswith("gateway: stopped")
    assert not state_file(config).exists()


def _quietly(call: Callable[[], Any]) -> None:
    try:
        call()
    except Exception:
        return


# ---------------------------------------------------------------------- the signal guard itself


def test_the_guard_notes_a_signal_and_restores_the_previous_handlers() -> None:
    before = {n: signal.getsignal(n) for n in StopSignals.SIGNALS}
    with StopSignals() as guard:
        assert not guard.requested and guard.names == []
        signal.raise_signal(signal.SIGTERM)  # synchronous: the handler has run when it returns
        assert guard.requested and guard.names == ["SIGTERM"]
    assert {n: signal.getsignal(n) for n in StopSignals.SIGNALS} == before


def test_a_second_signal_before_the_gateway_serves_abandons_the_start() -> None:
    with StopSignals() as guard:
        signal.raise_signal(signal.SIGTERM)
        with pytest.raises(KeyboardInterrupt):
            signal.raise_signal(signal.SIGINT)
        assert guard.names == ["SIGTERM", "SIGINT"]


def test_once_the_server_is_attached_a_signal_asks_it_to_stop_instead() -> None:
    class FakeServer:
        should_exit = False

    server = FakeServer()
    with StopSignals() as guard:
        guard.serving(server)  # type: ignore[arg-type]
        assert server.should_exit is False
        signal.raise_signal(signal.SIGTERM)
        assert server.should_exit is True and guard.requested
        signal.raise_signal(signal.SIGTERM)  # the signals uvicorn re-raises after its shutdown
        signal.raise_signal(signal.SIGINT)  # ... are absorbed, never an exception


def test_a_signal_that_came_during_the_start_is_applied_when_the_server_is_attached() -> None:
    class FakeServer:
        should_exit = False

    server = FakeServer()
    with StopSignals() as guard:
        signal.raise_signal(signal.SIGINT)
        guard.serving(server)  # type: ignore[arg-type]
        assert server.should_exit is True


def test_the_guard_does_nothing_outside_the_main_thread() -> None:
    """Handlers can only be installed from the main thread: elsewhere it must not raise."""
    seen: list[Any] = []

    def run() -> None:
        before = signal.getsignal(signal.SIGTERM)
        with StopSignals() as guard:
            seen.append(signal.getsignal(signal.SIGTERM) is before)
            seen.append(guard.requested)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(10)
    assert seen == [True, False]
