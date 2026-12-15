"""The machine-readable status (``python -m cascadebench.gateway status --json``).

The runner reads it to decide whether to start a batch, stop a run, or score a trial as a failure
of its own making.  Every key documented in docs/GATEWAY.md section 10 is checked here, and the
document is checked against the code.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from filelock import FileLock
from gwsupport import EXPERIMENT, PRICES_AS_OF, REPO_ROOT, Harness, make_ledger
from mock_upstream import FAKE_KEY, Hang, Reset
from test_cli import write_config

from cascadebench.budget import revoke_authorization
from cascadebench.gateway.cli import main
from cascadebench.gateway.status import collect_status

D = Decimal
Factory = Callable[..., Harness]
WORST = D("0.0296208")

#: The top-level keys of the status document, as docs/GATEWAY.md section 10 lists them.
STATUS_KEYS = {
    "schema_version",
    "generated_at",
    "experiment",
    "ready",
    "not_ready_reasons",
    "warnings",
    "running",
    "gateway",
    "halted",
    "halt_reason",
    "halted_at",
    "ceiling_usd",
    "spent_usd",
    "reserved_usd",
    "available_usd",
    "available_under_ceiling_usd",
    "authorization_usd",
    "experiment_spent_usd",
    "experiment_reserved_usd",
    "experiment_headroom_usd",
    "open_reservations",
    "open_gateway_reservations",
    "per_session_cap_usd",
    "limits",
    "sessions",
    "sessions_refused_for_cap",
    "last_request_at",
    "ledger",
    "prices_as_of",
    "log",
}


def trial(h: Harness, name: str, **fields: Any):  # type: ignore[no-untyped-def]
    return h.post(headers={"x-session-id": name}, **fields)


def test_a_gateway_that_is_not_running_is_not_ready(tmp_path: Path, make_config) -> None:  # type: ignore[no-untyped-def]
    config = make_config()
    make_ledger(config.ledger)
    status = collect_status(config)
    assert status["running"] is False and status["ready"] is False
    assert "no gateway is running" in status["not_ready_reasons"][0]
    assert status["spent_usd"] == "0" and status["available_usd"] == "17"
    assert status["sessions"] == {} and status["open_reservations"] == []
    assert set(status) == STATUS_KEYS


def test_a_healthy_gateway_is_ready_and_reports_the_budget(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    assert trial(h, "a").status_code == 200
    status = collect_status(h.config)
    assert status["ready"] is True and status["not_ready_reasons"] == []
    assert status["running"] is True and status["gateway"]["session"]
    assert status["halted"] is False and status["halt_reason"] is None
    assert (status["ceiling_usd"], status["spent_usd"], status["reserved_usd"]) == (
        "17",
        "0.0014",
        "0",
    )
    assert status["available_usd"] == status["available_under_ceiling_usd"] == "16.9986"
    assert status["authorization_usd"] == "17" and status["experiment_headroom_usd"] == "16.9986"
    assert status["per_session_cap_usd"] == "2"
    assert status["ledger"] == {
        "ok": True,
        "busy": False,
        "entries": 5,
        "head_seq": 5,
        "anchor_lag": 0,
        "problems": [],
    }
    assert status["prices_as_of"] == PRICES_AS_OF.isoformat()
    assert status["last_request_at"] == h.log()[-1]["ts"]
    assert status["log"]["outcomes"] == {"ok": 1}
    assert set(status) == STATUS_KEYS


def test_the_open_reservations_of_a_request_in_flight_are_listed(start_gateway: Factory) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    h.mock.script(Hang(seconds=6.0))
    worker = threading.Thread(target=lambda: trial(h, "slow-trial"), daemon=True)
    worker.start()
    deadline = time.monotonic() + 10
    while h.reserved() == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    status = collect_status(h.config)
    (row,) = status["open_reservations"]
    assert row["kind"] == "gateway" and row["model"] == "claude-opus-5-5"
    assert row["session_key"] == "slow-trial" and D(row["amount_usd"]) == WORST
    assert status["open_gateway_reservations"] == {row["unit"]: row["amount_usd"]}
    session = status["sessions"]["slow-trial"]
    assert session["reserved_usd"] == str(WORST) and session["spent_usd"] == "0"
    assert session["committed_usd"] == str(WORST)
    assert session["cap_remaining_usd"] == str(D("2") - WORST)
    worker.join(timeout=30)
    after = collect_status(h.config)
    assert after["open_reservations"] == []
    assert after["sessions"]["slow-trial"]["reserved_usd"] == "0"
    assert D(after["sessions"]["slow-trial"]["spent_usd"]) == D(after["spent_usd"]) > 0


def test_a_halt_is_reported_survives_the_process_and_ends_with_a_restart(
    start_gateway: Factory,
) -> None:
    h = start_gateway(max_consecutive_upstream_failures=1)
    h.mock.script(Reset())
    assert h.post().status_code == 502
    status = collect_status(h.config)
    assert status["halted"] is True and "provider failures in a row" in status["halt_reason"]
    assert status["halted_at"] and status["ready"] is False
    assert any("halted" in reason for reason in status["not_ready_reasons"])
    assert (h.config.run_dir / "halted.json").exists()
    state_dir = h.config.state_dir
    h.server.stop()  # the process is gone; the fact that it halted is not
    gone = collect_status(h.config)
    assert gone["running"] is False and gone["halted"] is True
    again = start_gateway(ledger=h.ledger, state_dir=state_dir)
    restarted = collect_status(again.config)
    assert restarted["halted"] is False and restarted["ready"] is True


def test_the_reasons_a_gateway_is_not_ready(start_gateway: Factory) -> None:
    h = start_gateway()
    revoke_authorization(h.ledger, experiment=EXPERIMENT, revoked_by="t", reason="test")
    revoked = collect_status(h.config)
    assert revoked["ready"] is False
    assert any("revoked" in reason for reason in revoked["not_ready_reasons"])

    stale = collect_status(h.config, today=PRICES_AS_OF + timedelta(days=178))
    assert any("price table is stale" in reason for reason in stale["not_ready_reasons"])


def test_a_ceiling_that_is_reached_is_a_reason(tmp_path: Path, make_config) -> None:  # type: ignore[no-untyped-def]
    config = make_config(ceiling_usd=D("16.5"), per_request_cap_usd=D("1"))
    ledger = make_ledger(config.ledger)
    ledger.record_spend(
        experiment=EXPERIMENT,
        unit="earlier",
        amount=D("16.5"),
        model="claude-opus-5-5",
        source="price_table",
        source_ref="e",
    )
    status = collect_status(config)
    assert status["ready"] is False and status["available_usd"] == "0"
    assert any(
        "ceiling" in reason and "reached" in reason for reason in status["not_ready_reasons"]
    )


def test_a_ledger_that_does_not_verify_is_reported_not_raised(
    start_gateway: Factory, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    h = start_gateway()
    path = write_config(tmp_path, h.config)
    h.config.ledger.write_bytes(h.config.ledger.read_bytes() + b"garbage\n")
    status = collect_status(h.config)
    assert status["ledger"]["ok"] is False and status["ready"] is False
    assert status["spent_usd"] is None and status["sessions"] == {}
    assert main(["status", "--config", str(path), "--json"]) == 1
    document = json.loads(capsys.readouterr().out)  # still valid JSON for the runner
    assert document["ledger"]["ok"] is False
    assert main(["status", "--config", str(path)]) == 1
    assert "cannot be read" in capsys.readouterr().err


def test_status_json_from_the_command_line_has_every_documented_key(
    start_gateway: Factory, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The file must say what the running gateway enforces: otherwise the status is not ready
    # (test_status_limits.py), and the cap shown is the running gateway's, not the file's.
    h = start_gateway(per_session_cap_usd=D("2"))
    trial(h, "x")
    path = write_config(tmp_path, h.config, per_session_cap_usd='"2"')
    assert main(["status", "--config", str(path), "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert set(document) == STATUS_KEYS
    assert document["schema_version"] == 1
    assert document["sessions"]["x"]["requests"] == 1
    assert main(["status", "--config", str(path)]) == 0
    text = capsys.readouterr().out
    assert "ready: yes" in text and "per-session cap 2 USD" in text


def test_reading_the_status_changes_nothing_and_shows_no_secret(start_gateway: Factory) -> None:
    h = start_gateway()
    trial(h, "x")
    before = {p: p.read_bytes() for p in (h.config.ledger, h.config.request_log_path) if p.exists()}
    files_before = sorted(p.name for p in h.config.run_dir.iterdir())
    text = json.dumps(collect_status(h.config))
    assert FAKE_KEY not in text and h.token not in text
    assert {p: p.read_bytes() for p in before} == before
    assert sorted(p.name for p in h.config.run_dir.iterdir()) == files_before


def test_the_document_lists_every_key_of_the_status() -> None:
    """docs/GATEWAY.md section 10 is the contract of this document: keep it complete."""
    text = (REPO_ROOT / "docs" / "GATEWAY.md").read_text(encoding="utf-8")
    missing = sorted(key for key in STATUS_KEYS if f"`{key}`" not in text)
    assert not missing, f"docs/GATEWAY.md does not document the status keys {missing}"
    for key in (
        "spent_usd",
        "committed_usd",
        "cap_remaining_usd",
        "refused_for_cap",
        "cap_refusals",
        "first_cap_refusal_at",
        "last_cap_refusal_at",
        "session_cap_exceeded",
    ):
        assert f"`{key}`" in text, key


def test_a_busy_ledger_is_reported_not_waited_for(start_gateway: Factory) -> None:
    """The runner polls this: it must not hang for the ledger's own 60-second lock timeout."""
    h = start_gateway()
    holding, release = threading.Event(), threading.Event()

    def hold() -> None:
        with FileLock(str(h.ledger.lock_path)):
            holding.set()
            release.wait(30)

    thread = threading.Thread(target=hold)
    thread.start()
    assert holding.wait(10)
    try:
        started = time.monotonic()
        status = collect_status(h.config, lock_timeout_s=1)
        elapsed = time.monotonic() - started
    finally:
        release.set()
        thread.join(10)
    assert elapsed < 8
    assert status["ledger"]["busy"] is True and status["ledger"]["ok"] is False
    assert status["ready"] is False and status["spent_usd"] is None
    assert any("another process holds it" in reason for reason in status["not_ready_reasons"])
