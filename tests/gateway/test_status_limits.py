"""The status document and the attestation report what the RUNNING gateway enforces, not the file.

A gateway reads its configuration once, when it starts.  The file can be edited afterwards and
nothing changes until a restart, so a status that read the cap or the ceiling from the file would
attest to limits that no process enforces (independent review finding I04: a ``per_session_cap_usd``
edited from 2 to 1 was reported as live).  The running gateway therefore records the limits it
enforces in ``gateway.json`` (``server._write_status``), its live ``/_cb/status`` says the same,
and ``collect_status`` takes them from there and compares them with the file:

* equal: ``ready`` is unaffected and ``limits.source`` is ``running gateway``;
* different: not ready, one reason per limit, the value shown is the running gateway's;
* a running gateway that recorded nothing: not ready (its limits cannot be told);
* no gateway running: the file's values, labelled as such.

Nothing here contacts a provider: the gateway is the one of the test harness with a fake provider.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from gwsupport import EXPERIMENT, Harness

from cascadebench.gateway.config import ENFORCED_LIMITS, GatewayConfig, limits_differences
from cascadebench.gateway.status import collect_status
from cascadebench.runner.gateway_client import GatewayUnavailable, PackageGatewayClient

D = Decimal


def attest(h: Harness, config: GatewayConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """Attest with ``config`` as the file on disk (a different one from what is running)."""
    client = PackageGatewayClient()
    monkeypatch.setattr(client, "_config", lambda _path: config)
    return client.attest(
        tmp_path / "test.toml", base_url=h.base_url, experiment=EXPERIMENT, ledger=h.ledger.path
    )


# ------------------------------------------------------------------- what the gateway records


def test_the_running_gateway_records_the_limits_it_enforces(
    start_gateway: Callable[..., Harness],
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"), max_uncertain_spend_usd=D("1.5"))
    recorded = json.loads(h.config.status_path.read_text())["limits"]
    assert recorded == h.config.enforced_limits()
    assert set(recorded) == set(ENFORCED_LIMITS)
    assert recorded["per_session_cap_usd"] == "2" and recorded["max_uncertain_spend_usd"] == "1.5"
    assert recorded["ceiling_usd"] == "17" and recorded["halt_on_account_error"] is True
    # the live status says the same thing, from the same object
    assert h.status()["limits"] == recorded
    assert "key" not in json.dumps(recorded).lower()  # nothing secret: numbers and one flag


def test_money_is_compared_as_numbers_and_a_missing_limit_is_a_difference() -> None:
    file = {
        "ceiling_usd": "17",
        "per_request_cap_usd": "3",
        "per_session_cap_usd": "4.00",
        "max_uncertain_spend_usd": None,
        "worst_case_multiplier": "1.10",
        "halt_on_account_error": True,
    }
    same = {
        **file,
        "ceiling_usd": "17.0",
        "per_session_cap_usd": "4",
        "worst_case_multiplier": "1.1",
    }
    assert limits_differences(same, file) == {}
    without = {k: v for k, v in same.items() if k != "halt_on_account_error"}
    assert limits_differences(without, file) == {"halt_on_account_error": ("(not reported)", True)}
    assert limits_differences({**same, "per_session_cap_usd": None}, file) == {
        "per_session_cap_usd": (None, "4.00")
    }
    assert limits_differences({**same, "per_session_cap_usd": "4.01"}, file) == {
        "per_session_cap_usd": ("4.01", "4.00")
    }
    assert limits_differences({**same, "halt_on_account_error": False}, file) == {
        "halt_on_account_error": (False, True)
    }
    assert limits_differences({**same, "max_uncertain_spend_usd": "1"}, file) == {
        "max_uncertain_spend_usd": ("1", None)
    }


# ----------------------------------------------------------------- the status document


def test_a_status_of_a_gateway_that_agrees_with_its_file_is_ready_and_says_whose_limits(
    start_gateway: Callable[..., Harness],
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    status = collect_status(h.config)
    assert status["ready"] is True and status["not_ready_reasons"] == []
    assert status["limits"]["source"] == "running gateway"
    assert status["limits"]["enforced"] == status["limits"]["configuration_file"]
    assert status["per_session_cap_usd"] == "2" and status["ceiling_usd"] == "17"


def test_an_edited_session_cap_is_reported_as_the_running_gateways_and_is_not_ready(
    start_gateway: Callable[..., Harness],
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    edited = h.config.with_overrides(per_session_cap_usd=D("1"))
    status = collect_status(edited)
    assert status["per_session_cap_usd"] == "2"  # what runs, not what the file says
    assert status["limits"]["configuration_file"]["per_session_cap_usd"] == "1"
    assert status["ready"] is False
    (reason,) = [r for r in status["not_ready_reasons"] if "per_session_cap_usd" in r]
    assert "enforces per_session_cap_usd = 2" in reason and "file says 1" in reason
    assert "restart" in reason


def test_an_edited_ceiling_is_shown_as_the_running_gateways_and_the_room_follows_it(
    start_gateway: Callable[..., Harness],
) -> None:
    """The ceiling is the limit that matters most: the room under it is computed from the live one."""
    h = start_gateway(grant="50", ceiling_usd=D("10"), per_request_cap_usd=D("3"))
    wider = h.config.with_overrides(ceiling_usd=D("40"))  # a file that now says 40
    status = collect_status(wider)
    assert status["ceiling_usd"] == "10" and status["available_under_ceiling_usd"] == "10"
    assert status["ready"] is False
    assert any("ceiling_usd = 10" in r and "file says 40" in r for r in status["not_ready_reasons"])
    narrower = collect_status(h.config.with_overrides(ceiling_usd=D("5")))
    assert narrower["ceiling_usd"] == "10" and narrower["ready"] is False


def test_every_limit_that_differs_has_its_own_reason(
    start_gateway: Callable[..., Harness],
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    edited = h.config.with_overrides(
        per_session_cap_usd=D("1"),
        per_request_cap_usd=D("2"),
        max_uncertain_spend_usd=D("1"),
        halt_on_account_error=False,
        worst_case_multiplier=D("2"),
    )
    reasons = collect_status(edited)["not_ready_reasons"]
    for name in (
        "per_session_cap_usd",
        "per_request_cap_usd",
        "max_uncertain_spend_usd",
        "halt_on_account_error",
        "worst_case_multiplier",
    ):
        assert any(f"enforces {name} =" in r for r in reasons), (name, reasons)


def test_a_status_without_a_running_gateway_shows_the_file_and_says_so(
    start_gateway: Callable[..., Harness],
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    h.server.stop()
    status = collect_status(h.config.with_overrides(per_session_cap_usd=D("1")))
    assert status["running"] is False and status["limits"]["source"] == "configuration file"
    assert status["per_session_cap_usd"] == "1"
    assert not any("enforces" in r for r in status["not_ready_reasons"])  # no process to disagree


def test_a_running_gateway_that_recorded_no_limits_is_not_ready(
    start_gateway: Callable[..., Harness],
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    record = json.loads(h.config.status_path.read_text())
    del record["limits"]  # a gateway of an older version, or a file edited by hand
    h.config.status_path.write_text(json.dumps(record))
    status = collect_status(h.config)
    assert status["ready"] is False and status["limits"]["source"] == "configuration file"
    assert any("has not recorded the limits" in r for r in status["not_ready_reasons"])


def test_the_sessions_of_the_status_use_the_running_gateways_cap(
    start_gateway: Callable[..., Harness],
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    assert h.post(headers={"x-session-id": "a"}).status_code == 200
    rows = collect_status(h.config.with_overrides(per_session_cap_usd=D("1")))["sessions"]
    assert rows["a"]["cap_usd"] == "2" and D(rows["a"]["cap_remaining_usd"]) == D("2") - D(
        rows["a"]["committed_usd"]
    )


# ------------------------------------------------------------------------- the attestation


def test_an_attestation_refuses_a_file_that_no_longer_matches_the_running_gateway(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))
    edited = h.config.with_overrides(per_session_cap_usd=D("1"))
    with pytest.raises(GatewayUnavailable, match=r"enforces per_session_cap_usd = 2.*file says 1"):
        attest(h, edited, tmp_path, monkeypatch)


def test_an_attestation_of_an_unedited_file_reports_the_running_gateways_limits(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"), max_uncertain_spend_usd=D("1"))
    report = attest(h, h.config, tmp_path, monkeypatch)
    assert report.per_session_cap_usd == D("2") and report.ceiling_usd == D("17")
    assert report.status["limits_source"] == "running gateway"
    assert not any("max_uncertain_spend_usd" in w for w in report.warnings)


def test_the_attestation_warns_when_the_running_gateway_has_no_uncertain_spend_cap(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    h = start_gateway(per_session_cap_usd=D("2"))  # no max_uncertain_spend_usd
    report = attest(h, h.config, tmp_path, monkeypatch)
    assert any("max_uncertain_spend_usd" in w for w in report.warnings)


def test_the_attestation_refuses_a_running_gateway_that_does_not_halt_on_account_errors(
    start_gateway: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The rule is the running gateway's (the file agrees here, or the status would not be ready)."""
    h = start_gateway(per_session_cap_usd=D("2"), halt_on_account_error=False)
    with pytest.raises(GatewayUnavailable, match="halt_on_account_error = false"):
        attest(h, h.config, tmp_path, monkeypatch)
