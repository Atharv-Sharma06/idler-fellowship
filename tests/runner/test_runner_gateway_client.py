"""The runner's gateway client against the gateway's real status document (schema version 1).

``cascadebench.gateway.status.collect_status`` is the single readiness check (docs/GATEWAY.md
10.1).  These tests do not fake it: they build what a running gateway leaves on disk (its
single-instance lock, ``gateway.json``, the token file, a verified ledger with an authorization,
``halted.json``, the request log) in a temporary directory, so the real function reads them.
Nothing is served, no socket is opened, no provider is contacted, and the ledger is a temporary
one.  Faults of the document itself (another version, a missing key) are injected by replacing
``collect_status``.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from route_fakes import GATEWAY_URL, gateway_files, log_row

from cascadebench.budget import Ledger, record_authorization
from cascadebench.gateway.config import GatewayConfig, load_config
from cascadebench.gateway.records import record_halt, write_sessions_record
from cascadebench.gateway.server import acquire_instance_lock
from cascadebench.gateway.status import collect_status
from cascadebench.runner import GatewayUnavailable, PackageGatewayClient
from cascadebench.runner.gateway_client import (
    STATUS_SCHEMA_VERSION,
    summarize_session,
    trial_session_key,
    validate_status,
)

EXPERIMENT = "rt-gw"


@dataclass
class Running:
    """A gateway as it looks on disk while it runs (no process, no socket)."""

    config_path: Path
    config: GatewayConfig
    ledger: Ledger
    lock: Any

    def release(self) -> None:
        self.lock.release()


def start(
    tmp_path: Path, *, authorize: str | None = "17", port: int = 18435, **files: Any
) -> Running:
    made = gateway_files(tmp_path, experiment=EXPERIMENT, **files)
    config = load_config(made.config)
    ledger = Ledger(config.ledger)
    ledger.grant(amount=Decimal("50"), source="test grant", ref="tmp")
    if authorize is not None:
        record_authorization(
            ledger,
            experiment=EXPERIMENT,
            limit=Decimal(authorize),
            approved_by="pytest",
            instruction="test fixture on a temporary ledger",
        )
    lock = acquire_instance_lock(config)  # what a running gateway holds
    config.token_path.write_text("a-token-for-tests\n")
    config.token_path.chmod(0o600)
    config.status_path.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "session": "ab12cd34",
                "host": "127.0.0.1",
                "port": port,
                "experiment": EXPERIMENT,
                "ledger": str(config.ledger),
                "started": "2026-12-07T00:00:00.000000Z",
                "token_file": str(config.token_path),
                # what the process enforces: it recorded it when it started (server._write_status)
                "limits": config.enforced_limits(),
            }
        )
    )
    return Running(made.config, config, ledger, lock)


@pytest.fixture
def running(tmp_path: Path) -> Iterator[Running]:
    gateway = start(tmp_path)
    yield gateway
    gateway.release()


def attest(gateway: Running, **changes: Any) -> Any:
    params: dict[str, Any] = {
        "base_url": GATEWAY_URL,
        "experiment": EXPERIMENT,
        "ledger": gateway.config.ledger,
    }
    params.update(changes)
    return PackageGatewayClient().attest(gateway.config_path, **params)


# ------------------------------------------------------------------ the real document is accepted


def test_the_real_status_document_is_what_the_runner_reads_exactly(running: Running) -> None:
    document = collect_status(running.config)
    assert document["schema_version"] == STATUS_SCHEMA_VERSION == 1
    assert validate_status(document) == document
    assert document["ready"] is True and document["running"] is True and not document["halted"]
    assert document["per_session_cap_usd"] == "4" and document["authorization_usd"] == "17"


def test_a_ready_gateway_is_attested_with_the_facts_the_decision_rested_on(
    running: Running,
) -> None:
    report = attest(running)
    assert report.attestation.base_url == GATEWAY_URL
    assert report.attestation.session == "ab12cd34"
    assert report.attestation.token_file == running.config.token_path
    assert report.attestation.ledger == str(running.config.ledger)
    assert report.available_under_ceiling_usd == Decimal("17")
    assert report.ceiling_usd == Decimal("17") and report.per_session_cap_usd == Decimal("4")
    assert report.authorization_usd == Decimal("17") and report.halted is False
    assert report.request_log == running.config.request_log_path
    assert report.status["schema_version"] == 1 and report.status["ready"] is True
    assert report.status["gateway_session"] == "ab12cd34"
    assert "token" not in json.dumps(report.status)  # nothing secret in what is recorded
    assert report.warnings == ()


def test_a_missing_max_uncertain_spend_is_a_warning_of_the_report(tmp_path: Path) -> None:
    gateway = start(tmp_path, uncertain=None)
    try:
        assert any("max_uncertain_spend_usd" in w for w in attest(gateway).warnings)
    finally:
        gateway.release()


def test_the_status_of_a_gateway_that_is_not_ready_is_still_readable(tmp_path: Path) -> None:
    gateway = start(tmp_path, authorize=None)  # no authorization recorded: not ready
    try:
        document = PackageGatewayClient().status(gateway.config_path)
        assert document["ready"] is False
        assert any("authorization" in reason for reason in document["not_ready_reasons"])
        with pytest.raises(GatewayUnavailable, match=r"not ready: .*authorization"):
            attest(gateway)
    finally:
        gateway.release()


# ------------------------------------------------------------------------- what is refused


def test_no_gateway_running_is_refused(tmp_path: Path) -> None:
    gateway = start(tmp_path)
    gateway.release()
    with pytest.raises(GatewayUnavailable, match="no gateway is running"):
        attest(gateway)


def test_a_halted_gateway_is_refused_with_its_reason_even_after_the_process_ended(
    tmp_path: Path,
) -> None:
    gateway = start(tmp_path)
    try:
        record_halt(gateway.config, reason="the ledger could not record a settlement", session="s")
        with pytest.raises(GatewayUnavailable, match=r"halted.*could not record a settlement"):
            attest(gateway)
    finally:
        gateway.release()
    with pytest.raises(GatewayUnavailable, match="halted"):  # not running any more, still halted
        attest(gateway)


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"experiment": "another"}, "serves experiment 'rt-gw', this run is 'another'"),
        ({"base_url": "http://127.0.0.1:18999"}, "listens on 127.0.0.1:18435"),
        ({"ledger": Path("/nonexistent/other-ledger.jsonl")}, "uses the ledger"),
    ],
)
def test_a_gateway_that_is_not_the_one_this_run_points_at_is_refused(
    running: Running, changes: dict[str, Any], match: str
) -> None:
    with pytest.raises(GatewayUnavailable, match=match):
        attest(running, **changes)


def test_a_gateway_without_a_per_trial_cap_is_refused(tmp_path: Path) -> None:
    gateway = start(tmp_path, cap=None)
    try:
        with pytest.raises(GatewayUnavailable, match="no per_session_cap_usd"):
            attest(gateway)
    finally:
        gateway.release()


def test_a_gateway_that_would_not_halt_on_an_account_error_is_refused(tmp_path: Path) -> None:
    gateway = start(tmp_path, halt_on_account_error=False)
    try:
        with pytest.raises(GatewayUnavailable, match="halt_on_account_error = false"):
            attest(gateway)
    finally:
        gateway.release()


def test_a_token_file_others_can_read_is_refused(running: Running) -> None:
    running.config.token_path.chmod(0o644)
    with pytest.raises(GatewayUnavailable, match="readable by others"):
        attest(running)


def test_a_gateway_configuration_that_cannot_be_read_is_refused(tmp_path: Path) -> None:
    with pytest.raises(GatewayUnavailable, match="gateway not available: its configuration"):
        PackageGatewayClient().attest(
            tmp_path / "missing.toml", base_url=GATEWAY_URL, experiment=EXPERIMENT, ledger=None
        )
    with pytest.raises(GatewayUnavailable, match="gateway not available"):
        PackageGatewayClient().status(tmp_path / "missing.toml")


# ------------------------------------------------------- fail closed on any other document


def broken(running: Running, monkeypatch: pytest.MonkeyPatch, **changes: Any) -> None:
    """Make ``collect_status`` return the real document with ``changes`` (None deletes a key)."""
    real = collect_status(running.config)
    for key, value in changes.items():
        if value is None and key != "per_session_cap_usd":
            real.pop(key, None)
        else:
            real[key] = value
    monkeypatch.setattr("cascadebench.gateway.status.collect_status", lambda _config: dict(real))


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"schema_version": 2}, "schema version 2"),
        ({"schema_version": 0}, "schema version 0"),
        ({"schema_version": "1"}, "schema version '1'"),
        ({"schema_version": True}, "schema version True"),
        ({"schema_version": None}, "schema version None"),
        ({"ready": None}, "lacks 'ready'"),
        ({"halted": None}, "lacks 'halted'"),
        ({"sessions": None}, "lacks 'sessions'"),
        ({"available_under_ceiling_usd": None}, "lacks 'available_under_ceiling_usd'"),
        ({"ready": "yes"}, "unusable 'ready'"),
        ({"halted": 0}, "unusable 'halted'"),
        ({"sessions": []}, "unusable 'sessions'"),
        ({"ceiling_usd": 17}, "unusable 'ceiling_usd'"),
    ],
)
def test_any_other_status_document_is_refused_not_guessed_at(
    running: Running, monkeypatch: pytest.MonkeyPatch, changes: dict[str, Any], match: str
) -> None:
    broken(running, monkeypatch, **changes)
    with pytest.raises(GatewayUnavailable, match=match):
        attest(running)
    with pytest.raises(GatewayUnavailable, match=match):
        PackageGatewayClient().status(running.config_path)  # also the post-batch reading


def test_a_status_that_is_not_an_object_or_cannot_be_read_is_refused(
    running: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cascadebench.gateway.status.collect_status", lambda _config: ["not", "it"])
    with pytest.raises(GatewayUnavailable, match="not a JSON object"):
        attest(running)

    def explode(_config: Any) -> Any:
        raise OSError("disk on fire")

    monkeypatch.setattr("cascadebench.gateway.status.collect_status", explode)
    with pytest.raises(GatewayUnavailable, match=r"status cannot be read.*disk on fire"):
        attest(running)


def test_a_readiness_the_document_denies_is_not_overridden_by_anything_else(
    running: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken(running, monkeypatch, ready=False, not_ready_reasons=["the price table is stale"])
    with pytest.raises(GatewayUnavailable, match="not ready: the price table is stale"):
        attest(running)


def test_a_document_that_says_halted_stops_it_whatever_else_it_says(
    running: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken(running, monkeypatch, halted=True, halt_reason="anomaly")
    with pytest.raises(GatewayUnavailable, match="halted \\(anomaly"):
        attest(running)


# ------------------------------------------------------------- per-session records and the log


def test_the_per_session_records_come_with_the_status_by_session_key(running: Running) -> None:
    write_sessions_record(
        running.config,
        {
            "trial-1": {
                "refusals": 1,
                "first_refused_at": "t",
                "last_refused_at": "t",
                "client_session": "trial-1",
            }
        },
        session="ab12cd34",
    )
    sessions = PackageGatewayClient().status(running.config_path)["sessions"]
    assert sessions["trial-1"]["refused_for_cap"] is True and sessions["trial-1"]["cap_usd"] == "4"


def test_the_request_log_is_read_and_a_damaged_line_is_skipped(running: Running) -> None:
    log = running.config.request_log_path
    log.write_text(
        json.dumps(log_row("a", booked_usd="0.1"))
        + "\nthis is not json\n[1, 2]\n"
        + json.dumps(log_row("b"))
        + "\n"
    )
    rows = PackageGatewayClient().request_log(running.config_path)
    assert [r["client_session"] for r in rows] == ["a", "b"]
    log.unlink()
    assert PackageGatewayClient().request_log(running.config_path) == []


# ------------------------------------------------------------------------- session keys


def test_a_trials_session_key_is_the_gateways_own(running: Running) -> None:
    assert trial_session_key(None) is None and trial_session_key("") is None
    plain = "fertilizer-0-d66a8cec__paPKotp__agent"
    assert trial_session_key(plain) == plain
    assert trial_session_key(f"{plain}-cont-2") == plain
    assert trial_session_key(f"{plain}-summarization-3-questions") == plain


def test_lines_are_attributed_by_session_key_never_by_client_session() -> None:
    trial = "t__AbCdEfG__agent"
    rows = [
        log_row(trial, booked_usd="0.10"),
        log_row(f"{trial}-summarization-1-summary", key=trial, booked_usd="0.05"),
        log_row(f"{trial}-cont-1", key=trial, booked_usd="0.20"),
        log_row("other__ZzZzZzZ__agent", booked_usd="9"),
        # a line that names the trial only as its client session, under another key: not its own
        log_row(trial, key="(no-session)", booked_usd="7"),
    ]
    summary = summarize_session(rows, f"{trial}-cont-1")  # the recorded id may be a continuation
    assert summary.known and summary.key == trial
    assert summary.n_requests == 3 and summary.booked_usd == Decimal("0.35")
    assert not summarize_session(rows, "never-seen").known
    assert not summarize_session(rows, None).known


def test_final_refusals_are_those_no_retry_can_change() -> None:
    trial = "t__AbCdEfG__agent"
    rows = [
        log_row(trial, outcome="refused", status=429, refusal="budget_busy"),
        log_row(trial, outcome="refused", status=401, refusal="ceiling_exhausted"),
        log_row(trial, outcome="refused", status=401, refusal="session_cap_exceeded"),
        log_row(trial, outcome="refused", status=401, refusal="ceiling_exhausted"),
    ]
    summary = summarize_session(rows, trial)
    assert summary.refusals == ("budget_busy", "ceiling_exhausted", "session_cap_exceeded")
    assert summary.final_refusals == ("ceiling_exhausted", "session_cap_exceeded")


@pytest.mark.parametrize("status", [400, 401, 403])
def test_the_provider_account_error_is_final_whatever_status_the_provider_sent(
    status: int,
) -> None:
    trial = "t__AbCdEfG__agent"
    row = log_row(trial, outcome="unbilled_error", status=status, refusal="provider_account_error")
    assert summarize_session([row], trial).final_refusals == ("provider_account_error",)
    plain = log_row(trial, outcome="unbilled_error", status=status)
    assert summarize_session([plain], trial).final_refusals == ()
