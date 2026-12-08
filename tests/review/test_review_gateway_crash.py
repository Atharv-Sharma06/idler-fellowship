"""Review of the gateway, area 3: a SIGKILL at every step of admit, forward and settle.

``serve`` runs in a subprocess whose code is patched (by a tiny launcher script, never the
source tree) to kill itself with SIGKILL at one chosen point.  Afterwards the ledger must be
recoverable, no reservation may stay open once ``recover`` has run, and the ledger must never
show *less* spent than the fake provider could have billed.  ``recover`` must be idempotent.
"""

# ruff: noqa: F403, F405

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest
from test_review_gateway_support import *

from cascadebench.budget import CostSource, Ledger, Release, Spend
from cascadebench.gateway import load_config
from cascadebench.gateway.cli import main as gateway_main

LAUNCHER = textwrap.dedent(
    """
    import os, signal, sys

    step, config = sys.argv[1], sys.argv[2]


    def die(*_a, **_k):
        os.kill(os.getpid(), signal.SIGKILL)


    if step == "after_reserve":
        from cascadebench.gateway import admission

        original = admission.BudgetController.reserve

        def reserve(self, **kw):
            original(self, **kw)
            die()

        admission.BudgetController.reserve = reserve
    elif step == "before_send":
        from cascadebench.gateway import upstream

        async def post(self, request):
            die()

        upstream.Upstream.post = post
    elif step == "answer_received":
        from cascadebench.gateway import app

        async def settle(self, *a, **k):
            die()

        app.GatewayApp._settle_response = settle
    elif step == "mid_settlement":
        from cascadebench.budget import ledger

        original = ledger._write_all

        def torn(fd, data):
            blob = bytes(data)
            if blob.count(b"\\n") >= 2:  # a spend followed by a release
                first = blob.index(b"\\n") + 1
                original(fd, blob[: first + 10])
                die()
            original(fd, data)

        ledger._write_all = torn
    elif step == "after_settlement":
        from cascadebench.gateway import app

        original = app.GatewayApp._log_line

        def log_line(self, record, started, **extra):
            if extra.get("outcome") == "ok":
                die()
            return original(self, record, started, **extra)

        app.GatewayApp._log_line = log_line
    from cascadebench.gateway.cli import main

    raise SystemExit(main(["serve", "--config", config]))
    """
)

CONFIG = """
[gateway]
experiment = "pilot"
ledger = "{ledger}"
ceiling_usd = "17"
per_request_cap_usd = "3"
models = ["claude-opus-5-5"]
api_key_file = "{key}"
upstream_base_url = "{upstream}"
state_dir = "{state}"
request_timeout_s = 20
shutdown_grace_s = 2
"""


def wait_for(predicate, timeout: float = 20.0, what: str = "condition") -> None:  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def start_serve(tmp_path: Path, step: str, mock, key_file: Path):  # type: ignore[no-untyped-def]
    ledger_path = tmp_path / "ledger" / "ledger.jsonl"
    ledger = make_ledger(ledger_path)
    config_path = tmp_path / "gateway.toml"
    config_path.write_text(
        CONFIG.format(
            ledger=ledger_path,
            key=key_file,
            upstream=mock.base_url,
            state=tmp_path / "run",
        )
    )
    launcher = tmp_path / "launcher.py"
    launcher.write_text(LAUNCHER)
    process = subprocess.Popen(
        [sys.executable, str(launcher), step, str(config_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    config = load_config(config_path)
    wait_for(lambda: config.status_path.exists(), what="the gateway to start")
    info = json.loads(config.status_path.read_text())
    token = config.token_path.read_text().strip()
    return process, config, config_path, ledger, info, token


@pytest.mark.parametrize(
    ("step", "sent_to_provider", "expect_exact"),
    [
        ("after_reserve", False, False),
        ("before_send", False, False),
        ("answer_received", True, False),
        ("mid_settlement", True, False),
        ("after_settlement", True, True),
    ],
)
def test_a_kill_at_every_step_never_leaves_less_spent_than_the_provider_may_have_billed(
    tmp_path: Path,
    mock: MockUpstream,
    key_file: Path,
    capsys: pytest.CaptureFixture[str],
    step: str,
    sent_to_provider: bool,
    expect_exact: bool,
) -> None:
    mock.default_reply = Reply(usage=usage(100, 50))
    process, _config, config_path, ledger, info, token = start_serve(tmp_path, step, mock, key_file)
    try:
        body = {
            "model": "claude-opus-5-5",
            "max_tokens": 1000,
            "messages": [{"role": "user", "content": "hello"}],
        }
        with httpx.Client(timeout=30, trust_env=False) as client, pytest.raises(httpx.HTTPError):
            client.post(
                f"http://127.0.0.1:{info['port']}/v1/messages",
                content=json.dumps(body),
                headers={"x-api-key": token, "content-type": "application/json"},
            )
        process.wait(timeout=20)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=20)
        output = process.stdout.read().decode(errors="replace") if process.stdout else ""
    assert process.returncode == -signal.SIGKILL, output
    assert mock.total_requests == (1 if sent_to_provider else 0)
    # The key and the token are in nothing the dying process printed.
    assert FAKE_KEY not in output and token not in output

    before = ledger.state()
    assert Ledger(ledger.path).verify().ok
    # The request is either exactly settled, or still reserved: never silently gone.
    if expect_exact:
        assert before.total.reserved == 0
        assert before.total.spent == D("0.0014")
    else:
        assert before.total.reserved > 0 or before.total.spent > 0

    assert gateway_main(["recover", "--config", str(config_path)]) == 0
    after = Ledger(ledger.path).state()
    assert after.total.reserved == 0, "a reservation survived recovery"
    entries = [e.body for e in Ledger(ledger.path).entries()]
    spends = [e for e in entries if isinstance(e, Spend)]
    if expect_exact:
        assert [s.source for s in spends] == [CostSource.PRICE_TABLE]
        assert after.total.spent == D("0.0014")
    else:
        # The whole worst case is booked, and nothing was released instead of booked.
        assert all(
            s.source in (CostSource.PRICE_TABLE, CostSource.ASSUMED_WORST_CASE) for s in spends
        )
        assert after.total.spent >= D("0.0014")
        reservation_total = D(0)
        for entry in entries:
            if getattr(entry, "units", None) and type(entry).__name__ == "Reservation":
                reservation_total += entry.amount
        assert after.total.spent <= reservation_total
        released = [e for e in entries if isinstance(e, Release)]
        for rel in released:
            for unit, amount in rel.units.items():
                # a release may only hand back the unused part of an exactly settled request
                spent_on_unit = sum((s.amount for s in spends if s.unit == unit), D(0))
                assert spent_on_unit > 0, (
                    f"{unit}: {amount} USD released although it was never booked"
                )

    # Recovery is idempotent.
    assert gateway_main(["recover", "--config", str(config_path)]) == 0
    again = Ledger(ledger.path).state()
    assert again.total == after.total
    capsys.readouterr()


def test_two_recoveries_racing_book_each_reservation_once(
    tmp_path: Path, mock: MockUpstream, key_file: Path
) -> None:
    """Two ``recover`` processes at the same moment: one is refused, the other books once."""
    mock.default_reply = Reply(usage=usage(100, 50))
    process, _config, config_path, ledger, info, token = start_serve(
        tmp_path, "answer_received", mock, key_file
    )
    try:
        with httpx.Client(timeout=30, trust_env=False) as client, pytest.raises(httpx.HTTPError):
            client.post(
                f"http://127.0.0.1:{info['port']}/v1/messages",
                content=json.dumps(
                    {
                        "model": "claude-opus-5-5",
                        "max_tokens": 1000,
                        "messages": [{"role": "user", "content": "x"}],
                    }
                ),
                headers={"x-api-key": token, "content-type": "application/json"},
            )
        process.wait(timeout=20)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=20)
    reserved = Ledger(ledger.path).state().total.reserved
    assert reserved > 0
    commands = [
        [sys.executable, "-m", "cascadebench.gateway", "recover", "--config", str(config_path)]
        for _ in range(4)
    ]
    running = [
        subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for c in commands
    ]
    codes = [p.wait(timeout=60) for p in running]
    assert set(codes) <= {0, 2}
    assert codes.count(0) >= 1
    final = Ledger(ledger.path)
    assert final.verify().ok
    spends = [e.body for e in final.entries() if isinstance(e.body, Spend)]
    assert len(spends) == 1, "a reservation was booked more than once"
    assert spends[0].amount == reserved
    assert final.state().total.reserved == 0
