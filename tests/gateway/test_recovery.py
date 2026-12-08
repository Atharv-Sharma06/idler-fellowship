"""A gateway that dies leaves reservations open; the next one books them as spent, never frees them.

Two levels: in-process (a controller that reserves and is then abandoned) and a real
``python -m cascadebench.gateway serve`` subprocess that is killed with SIGKILL while a request
is in flight.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from gwsupport import EXPERIMENT, MODELS, Harness, TickingClock, make_ledger
from mock_upstream import FAKE_KEY, Hang, Reply, usage

from cascadebench.budget import (
    CostSource,
    Ledger,
    Release,
    Reservation,
    Spend,
    load_price_table,
    record_authorization,
)
from cascadebench.gateway import BudgetController, GatewayServer, StartupError

D = Decimal
Factory = Callable[..., Harness]
WORST = D("0.0296208")


def controller_for(h_config: Any, ledger: Ledger, session: str) -> BudgetController:
    return BudgetController(
        config=h_config,
        ledger=ledger,
        prices=load_price_table(Path(__file__).resolve().parents[2] / "configs" / "pricing.toml"),
        session=session,
    )


def reserve_and_abandon(controller: BudgetController, amount: str) -> str:
    request_id = controller.new_request_id()
    ticket = controller.reserve(
        request_id=request_id,
        model="claude-opus-5-5",
        amount=D(amount),
        input_bound=1000,
        max_tokens=1000,
        basis="test",
    )
    return ticket.unit


def test_reservations_of_a_dead_session_are_booked_as_spent_on_restart(
    make_config: Callable[..., Any],
) -> None:
    config = make_config()
    ledger = make_ledger(config.ledger)
    dead = controller_for(config, ledger, "dead0001")
    units = [reserve_and_abandon(dead, "0.5"), reserve_and_abandon(dead, "0.25")]
    assert ledger.state().total.reserved == D("0.75")

    server = GatewayServer(config, ledger=Ledger(config.ledger, clock=TickingClock()))
    server.start()
    try:
        assert sorted(r.unit for r in server.recovered) == sorted(units)
        total = ledger.state().total
        assert total.reserved == 0 and total.spent == D("0.75")
        spent = [e.body for e in ledger.entries() if isinstance(e.body, Spend)]
        assert {s.unit for s in spent} == set(units)
        assert all(s.source is CostSource.ASSUMED_WORST_CASE for s in spent)
        assert all(s.source_ref == f"recovery-{server.app.controller.session}" for s in spent)
        assert all(s.model == "claude-opus-5-5" for s in spent)
        # Booked, not released: no release entry exists for these units.
        assert not [e for e in ledger.entries() if isinstance(e.body, Release)]
    finally:
        server.stop()


def test_recovery_leaves_everything_that_is_not_a_gateway_unit_alone(
    make_config: Callable[..., Any],
) -> None:
    config = make_config()
    ledger = make_ledger(config.ledger)
    record_authorization(ledger, experiment="other", limit=D("5"), approved_by="t", instruction="t")
    # A runner-style unit of the same experiment, and a gateway-looking unit of another one.
    ledger.reserve(experiment=EXPERIMENT, units={"task/cond/a0#1": D("1")}, basis="runner")
    ledger.reserve(
        experiment="other", units={"gw/zzzz/00000001/claude-opus-5-5": D("1")}, basis="x"
    )
    reserve_and_abandon(controller_for(config, ledger, "dead0002"), "0.5")

    server = GatewayServer(config, ledger=Ledger(config.ledger, clock=TickingClock()))
    server.start()
    try:
        state = ledger.state()
        assert state.outstanding(EXPERIMENT, "task/cond/a0#1") == D("1")
        assert state.outstanding("other", "gw/zzzz/00000001/claude-opus-5-5") == D("1")
        assert state.experiment(EXPERIMENT).spent == D("0.5")
    finally:
        server.stop()


def test_a_gateway_does_not_start_when_its_own_dead_reservations_fill_the_ceiling(
    make_config: Callable[..., Any],
) -> None:
    """Booking a dead reservation as spent leaves spend plus reservations unchanged, so a gateway
    that cannot start with it open cannot start after recovery either: it refuses, and says why."""
    config = make_config()
    ledger = make_ledger(config.ledger)
    reserve_and_abandon(controller_for(config, ledger, "dead0004"), "2.5")
    tight = config.with_overrides(ceiling_usd=D("2.5"), per_request_cap_usd=D("1"))
    with pytest.raises(StartupError, match="already reached"):
        GatewayServer(tight, ledger=Ledger(config.ledger, clock=TickingClock())).prepare()
    assert ledger.state().total.reserved == D("2.5")  # nothing was booked, nothing released
    # With a ceiling that leaves room the same ledger starts, and the reservation is booked.
    server = GatewayServer(config, ledger=Ledger(config.ledger, clock=TickingClock())).start()
    server.stop()
    assert ledger.state().total.spent == D("2.5") and ledger.state().total.reserved == 0


def test_a_second_restart_finds_nothing_more_to_recover(make_config: Callable[..., Any]) -> None:
    config = make_config()
    ledger = make_ledger(config.ledger)
    reserve_and_abandon(controller_for(config, ledger, "dead0003"), "0.4")
    for expected in (1, 0):
        server = GatewayServer(config, ledger=Ledger(config.ledger, clock=TickingClock()))
        server.start()
        try:
            assert len(server.recovered) == expected
        finally:
            server.stop()
    assert ledger.state().total.spent == D("0.4")


def test_only_one_gateway_may_serve_an_experiment(start_gateway: Factory) -> None:
    h = start_gateway()
    rival = GatewayServer(h.config, ledger=Ledger(h.config.ledger))
    with pytest.raises(StartupError, match="another gateway"):
        rival.start()
    h.server.stop()
    # The lock is released with the gateway: a successor may start.
    successor = GatewayServer(h.config, ledger=Ledger(h.config.ledger)).start()
    successor.stop()


def test_a_gateway_that_stops_gracefully_settles_what_it_can(start_gateway: Factory) -> None:
    h = start_gateway()
    h.mock.script(Reply(delay=0.8, usage=usage(100, 50)))
    results: list[Any] = []
    thread = threading.Thread(target=lambda: results.append(h.post()))
    thread.start()
    time.sleep(0.3)
    h.server.stop()  # SIGTERM-like: stop accepting, let the request finish, settle it
    thread.join(30)
    assert results and results[0].status_code == 200
    assert h.ledger.state().total.spent == D("0.0014")
    assert h.ledger.state().total.reserved == 0


def test_a_request_still_in_flight_at_shutdown_is_booked_in_full(start_gateway: Factory) -> None:
    h = start_gateway(shutdown_grace_s=0.5)
    h.mock.script(Hang(seconds=60))
    errors: list[BaseException] = []

    def call() -> None:
        try:
            h.post()
        except Exception as exc:  # the connection is cut when the gateway goes away
            errors.append(exc)

    thread = threading.Thread(target=call)
    thread.start()
    time.sleep(0.5)
    started = time.monotonic()
    h.server.stop()
    assert time.monotonic() - started < 30
    thread.join(30)
    total = h.ledger.state().total
    assert total.reserved == 0 and total.spent == WORST  # the full worst case, as spent
    spent = [e.body for e in h.ledger.entries() if isinstance(e.body, Spend)]
    assert [s.source for s in spent] == [CostSource.ASSUMED_WORST_CASE]


# ------------------------------------------------------------------- a real crash (SIGKILL)


def write_config(directory: Path, config: Any) -> Path:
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
shutdown_grace_s = 5
""",
        encoding="utf-8",
    )
    return path


def start_process(config_path: Path, tmp: Path) -> tuple[subprocess.Popen[str], str]:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", "/"),
        "PYTHONUNBUFFERED": "1",
        "TMPDIR": str(tmp),
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "cascadebench.gateway", "serve", "--config", str(config_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    assert process.stdout is not None
    lines: list[str] = []
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        line = process.stdout.readline()
        if not line:
            break
        lines.append(line.rstrip())
        if "listening on" in line:
            return process, "\n".join(lines)
    process.kill()
    raise AssertionError("the gateway process did not start:\n" + "\n".join(lines))


def test_a_killed_gateway_is_recovered_by_the_next_one(
    make_config: Callable[..., Any], tmp_path: Path, mock: Any
) -> None:
    config = make_config()
    make_ledger(config.ledger)
    config_path = write_config(tmp_path, config)
    process, banner = start_process(config_path, tmp_path)
    try:
        url = banner.split("listening on ")[1].split()[0]
        assert FAKE_KEY not in banner and "cbgw-" not in banner  # no credential is ever printed
        cmdline = Path(f"/proc/{process.pid}/cmdline").read_bytes().decode()
        assert FAKE_KEY not in cmdline
        token = config.token_path.read_text("ascii").strip()
        assert oct(config.token_path.stat().st_mode & 0o777) == "0o600"

        mock.script(Hang(seconds=60))
        failure: list[BaseException] = []

        def call() -> None:
            try:
                httpx.post(
                    f"{url}/v1/messages",
                    headers={"x-api-key": token, "content-type": "application/json"},
                    content=json.dumps(
                        {
                            "model": "claude-opus-5-5",
                            "max_tokens": 1000,
                            "messages": [{"role": "user", "content": "hello"}],
                        }
                    ),
                    timeout=60,
                    trust_env=False,
                )
            except Exception as exc:
                failure.append(exc)

        thread = threading.Thread(target=call)
        thread.start()
        ledger = Ledger(config.ledger)
        deadline = time.monotonic() + 30
        while ledger.state().total.reserved == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ledger.state().total.reserved == WORST  # the request is in flight, reserved
        assert mock.total_requests == 1

        process.send_signal(signal.SIGKILL)
        process.wait(30)
        thread.join(30)
        assert failure, "the client must see the connection die"
    finally:
        if process.poll() is None:
            process.kill()
        if process.stdout is not None:
            process.stdout.close()

    # Dead gateway: its reservation is still open (and still counts against the ceiling).
    total = Ledger(config.ledger).state().total
    assert total.reserved == WORST and total.spent == 0
    status = subprocess.run(
        [sys.executable, "-m", "cascadebench.gateway", "status", "--config", str(config_path)],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", "/"),
            "TMPDIR": str(tmp_path),
        },
    )
    assert status.returncode == 0 and "WARNING: 1 reservation(s)" in status.stdout

    # The next gateway books it as spent.
    process2, banner2 = start_process(config_path, tmp_path)
    try:
        assert "booked 1 reservation(s) of a dead session as spent" in banner2
    finally:
        process2.send_signal(signal.SIGTERM)
        process2.wait(30)
        if process2.stdout is not None:
            process2.stdout.close()
    after = Ledger(config.ledger).state().total
    assert after.reserved == 0 and after.spent == WORST
    entries = Ledger(config.ledger).entries()
    assert not [e for e in entries if isinstance(e.body, Release)]
    assert sum(isinstance(e.body, Reservation) for e in entries) == 1
