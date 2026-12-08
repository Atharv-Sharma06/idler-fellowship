"""``log.refusals`` is cumulative over every session of the experiment; the status also counts per session.

The request log is appended across restarts, so after a restart ``log.refusals`` still holds the
refusals of a session that is over, and a watch rule "stop the run when ``log.refusals`` has
``ceiling_exhausted``" fires at once, on counts that no longer mean anything.  The status document
therefore has ``log.refusals_this_session`` (and ``session``, ``lines_this_session``,
``outcomes_this_session``, ``booked_usd_this_session``) next to the cumulative fields, which keep
their names and meaning: the schema version stays 1 (it changes only when a key is removed or
changes meaning, docs/GATEWAY.md 10.1).  Everything here is the suite's fake provider and a
temporary ledger.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from gwsupport import Harness

from cascadebench.gateway import cli as gateway_cli
from cascadebench.gateway.records import SCHEMA_VERSION, log_summary
from cascadebench.gateway.status import collect_status

Factory = Callable[..., Harness]
D = Decimal

#: What the runner and GATEWAY 10.1 watch for: the refusals that end a run.
STOP_CODES = {
    "ceiling_exhausted",
    "authorization_exhausted",
    "grant_exhausted",
    "provider_account_error",
}


def write_log(path: Path, rows: list[dict[str, Any]], *, tail: str = "") -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows) + tail, encoding="utf-8")


def row(session: str, *, outcome: str = "ok", refusal: str | None = None, booked: str | None = None,
        ts: str = "2026-12-08T10:00:00.000000Z") -> dict[str, Any]:  # fmt: skip
    return {
        "session": session,
        "outcome": outcome,
        "refusal": refusal,
        "booked_usd": booked,
        "ts": ts,
    }


# ------------------------------------------------------------------------------ the summary


def test_the_summary_counts_the_whole_log_and_one_session_apart(tmp_path: Path) -> None:
    path = tmp_path / "requests.jsonl"
    write_log(
        path,
        [
            row("aaaa0001", outcome="refused", refusal="ceiling_exhausted", ts="2026-12-08T09:00:00Z"),
            row("aaaa0001", outcome="ok", booked="0.5", ts="2026-12-08T09:01:00Z"),
            row("bbbb0002", outcome="ok", booked="0.25", ts="2026-12-08T10:00:00Z"),
            row("bbbb0002", outcome="refused", refusal="request_too_costly", ts="2026-12-08T10:01:00Z"),
        ],
        tail='{"torn": ',  # the last line of a killed gateway: skipped, never a crash
    )  # fmt: skip
    mine = log_summary(path, session="bbbb0002")
    # cumulative: unchanged names and meaning
    assert mine["lines"] == 4
    assert mine["outcomes"] == {"refused": 2, "ok": 2}
    assert mine["refusals"] == {"ceiling_exhausted": 1, "request_too_costly": 1}
    assert mine["booked_usd"] == "0.75" and mine["last_request_at"] == "2026-12-08T10:01:00Z"
    # this session only
    assert mine["session"] == "bbbb0002" and mine["lines_this_session"] == 2
    assert mine["outcomes_this_session"] == {"ok": 1, "refused": 1}
    assert mine["refusals_this_session"] == {"request_too_costly": 1}
    assert mine["booked_usd_this_session"] == "0.25"
    # the older session, asked for by name
    older = log_summary(path, session="aaaa0001")
    assert older["refusals_this_session"] == {"ceiling_exhausted": 1}
    assert older["booked_usd_this_session"] == "0.5"
    # without a session: the one of the last line of the log (the session that just ended)
    default = log_summary(path)
    assert default["session"] == "bbbb0002"
    assert default["refusals_this_session"] == {"request_too_costly": 1}


def test_a_session_that_has_not_logged_yet_has_empty_counts_and_the_cumulative_ones_stay(
    tmp_path: Path,
) -> None:
    path = tmp_path / "requests.jsonl"
    write_log(path, [row("aaaa0001", outcome="refused", refusal="ceiling_exhausted", booked="0")])
    fresh = log_summary(path, session="cccc0003")  # a gateway that was just started
    assert fresh["refusals"] == {"ceiling_exhausted": 1} and fresh["lines"] == 1
    assert fresh["session"] == "cccc0003" and fresh["lines_this_session"] == 0
    assert fresh["refusals_this_session"] == {} and fresh["outcomes_this_session"] == {}
    assert fresh["booked_usd_this_session"] == "0"


def test_an_empty_or_missing_log_has_no_session(tmp_path: Path) -> None:
    for summary in (log_summary(tmp_path / "missing.jsonl"), _empty(tmp_path)):
        assert summary["lines"] == 0 and summary["session"] is None
        assert summary["refusals"] == {} and summary["refusals_this_session"] == {}
        assert summary["lines_this_session"] == 0 and summary["booked_usd_this_session"] == "0"


def _empty(tmp_path: Path) -> dict[str, Any]:
    path = tmp_path / "empty.jsonl"
    path.write_text("")
    return log_summary(path)


# ------------------------------------------------------------- a real gateway that is restarted


def test_after_a_restart_the_session_counters_start_again_and_the_cumulative_ones_do_not(
    start_gateway: Factory,
) -> None:
    first = start_gateway()
    assert first.post(token="wrong").status_code == 401  # a logged refusal (bad_token)
    assert first.post().status_code == 200
    before = collect_status(first.config)
    assert before["log"]["refusals"] == before["log"]["refusals_this_session"] == {"bad_token": 1}
    assert (
        before["log"]["session"]
        == before["gateway"]["session"]
        == first.server.app.controller.session
    )
    first.server.stop()

    second = start_gateway(ledger=first.ledger)  # the same experiment, the same request log
    assert second.config.request_log_path == first.config.request_log_path
    session_two = second.server.app.controller.session
    assert session_two != before["log"]["session"]
    fresh = collect_status(second.config)
    assert fresh["running"] is True and fresh["gateway"]["session"] == session_two
    log = fresh["log"]
    assert log["lines"] == 2 and log["refusals"] == {"bad_token": 1}  # the old session, cumulative
    assert log["session"] == session_two and log["lines_this_session"] == 0
    assert log["refusals_this_session"] == {} and log["outcomes_this_session"] == {}

    assert second.post(token="wrong").status_code == 401
    assert second.post().status_code == 200
    after = collect_status(second.config)["log"]
    assert after["refusals"] == {"bad_token": 2}  # both sessions
    assert after["refusals_this_session"] == {"bad_token": 1}  # this one
    assert after["lines"] == 4 and after["lines_this_session"] == 2
    assert after["outcomes_this_session"] == {"refused": 1, "ok": 1}
    assert Decimal(after["booked_usd"]) == 2 * Decimal(after["booked_usd_this_session"])


def test_a_watch_rule_on_the_cumulative_field_fires_after_a_restart_and_on_the_new_one_does_not(
    start_gateway: Factory,
) -> None:
    """The reproduction of the defect, and the rule that replaces the old one."""
    first = start_gateway(per_request_cap_usd=D("0.0001"))
    assert first.post().status_code == 401  # request_too_costly: a refusal the runner stops for
    assert "request_too_costly" in collect_status(first.config)["log"]["refusals"]
    first.server.stop()
    second = start_gateway(ledger=first.ledger, per_request_cap_usd=D("3"))
    assert second.post().status_code == 200  # the restarted gateway works
    log = collect_status(second.config)["log"]
    stop_codes = STOP_CODES | {"request_too_costly"}
    assert stop_codes & set(log["refusals"])  # the old rule: fires on the session that is over
    assert not stop_codes & set(log["refusals_this_session"])  # the new one: nothing happened now


def test_without_a_running_gateway_this_session_is_the_one_that_ended(
    start_gateway: Factory,
) -> None:
    h = start_gateway()
    h.post(token="wrong")
    session = h.server.app.controller.session
    h.server.stop()
    log = collect_status(h.config)["log"]
    assert log["session"] == session and log["refusals_this_session"] == {"bad_token": 1}


def test_the_additions_keep_every_old_key_and_the_schema_version(start_gateway: Factory) -> None:
    h = start_gateway()
    h.post()
    status = collect_status(h.config)
    assert status["schema_version"] == SCHEMA_VERSION == 1
    assert {
        "lines",
        "outcomes",
        "refusals",
        "booked_usd",
        "last_request_at",
    } <= set(status["log"])
    assert set(status["log"]) == {
        "lines",
        "outcomes",
        "refusals",
        "booked_usd",
        "last_request_at",
        "session",
        "lines_this_session",
        "outcomes_this_session",
        "refusals_this_session",
        "booked_usd_this_session",
    }
    json.dumps(status)  # still JSON


def test_the_plain_text_status_shows_both(
    start_gateway: Factory, capsys: Any, tmp_path: Path
) -> None:
    h = start_gateway()
    h.post(token="wrong")
    config_path = tmp_path / "gateway.toml"
    config_path.write_text(
        f"""[gateway]
experiment = "{h.config.experiment}"
ledger = "{h.config.ledger}"
ceiling_usd = "17"
per_request_cap_usd = "3"
models = ["claude-opus-5-5"]
api_key_file = "{h.config.api_key_file}"
state_dir = "{h.config.state_dir}"
""",
        encoding="utf-8",
    )
    assert gateway_cli.main(["status", "--config", str(config_path)]) == 0
    text = capsys.readouterr().out
    assert "request log (all sessions of the experiment): 1 lines" in text
    assert f"this session ({h.server.app.controller.session}): 1 lines" in text
    assert "refusals {'bad_token': 1}" in text
