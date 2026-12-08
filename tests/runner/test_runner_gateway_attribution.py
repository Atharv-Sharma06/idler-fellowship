"""How the runner reads the reviewed gateway's refusals and attributes its log to trials.

The whole control loop (journal, reconciliation, ``results.jsonl``) runs with a fake Harbor and a
fake gateway client; the refusal texts are built by the gateway's own code (``route_fakes``).  What
is checked here (docs/GATEWAY.md 5.8, 10.1, 15; docs/ERROR_POLICY.md section 6):

* a trial's log lines and per-session record are found by **session key** (its summarisation and
  continuation calls included), never by ``client_session``;
* ``session_cap_exceeded`` alone is the agent's (reward 0, flagged, the run goes on);
* every other final refusal, the provider's account error (visible only in the log), a refusal
  without a code and a code nobody knows stop the run, and the unit stays pending;
* a cap the gateway's own records do not show is not believed.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from route_fakes import (
    FakeGateway,
    gateway_condition,
    gateway_files,
    log_row,
    real_refusal_text,
)
from runner_fakes import FakeHarbor, no_sweep

from cascadebench.budget import Ledger, record_authorization
from cascadebench.checkpoint import UnitState, replay_journal
from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.runner import ConditionSpec, ExperimentSpec, RouteChecks, resume, run

BUDGET = "BUDGET"


@pytest.fixture
def ledger(tmp_path: Path) -> Ledger:
    book = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    book.grant(amount=Decimal("50"), source="test grant", ref="tmp")
    record_authorization(
        book,
        experiment="rt-gw",
        limit=Decimal("17"),
        approved_by="pytest",
        instruction="test fixture on a temporary ledger",
    )
    return book


def spec_for(
    tmp_path: Path, tasks: list[Path], *, all_tasks: bool = False, **extra: Any
) -> ExperimentSpec:
    params: dict[str, Any] = {
        "name": "rt-gw",
        "tasks": tuple(tasks if all_tasks else tasks[:1]),
        "conditions": (ConditionSpec(id="oracle", agent="oracle"), gateway_condition()),
        "attempts": 1,
        "routes": gateway_files(tmp_path).routes,
    }
    params.update(extra)
    return ExperimentSpec(**params)


def decide(decision: Any) -> Any:
    return lambda _c, _s, _t, agent: decision if agent.name == "terminus-2" else "VALID"


def go(
    spec: ExperimentSpec,
    tmp_path: Path,
    settings: Settings,
    ledger: Ledger,
    gateway: FakeGateway,
    decision: Any,
    *,
    run_dir: str = "run",
) -> tuple[Any, FakeHarbor]:
    fake = FakeHarbor(decide(decision))
    report = run(
        spec,
        run_dir=tmp_path / run_dir,
        settings=settings,
        launcher=fake,
        sweeper=no_sweep,
        ledger=ledger,
        route_checks=RouteChecks(gateway=gateway),
    )
    return report, fake


def rows(run_dir: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in (run_dir / "results.jsonl").read_text().splitlines()]


def gateway_row(run_dir: Path) -> dict[str, Any]:
    return next(r for r in rows(run_dir) if r["condition"] == "opus-gw")


def pending(run_dir: Path) -> list[Any]:
    state = replay_journal(run_dir / "journal.jsonl")
    return [r for r in state.units.values() if r.state is not UnitState.DONE]


def exception(text: str, session: str = "s-1", name: str = "AuthenticationError") -> Any:
    return (f"EXC:{name}", {"exception_message": text, "session_id": session})


# ----------------------------------------------------------------------- attribution by key


def test_summarisation_and_continuation_calls_belong_to_the_trial_by_session_key(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [
        log_row("s-1", booked_usd="0.10"),
        log_row("s-1-summarization-1-summary", key="s-1", booked_usd="0.05"),
        log_row("s-1-summarization-1-questions", key="s-1", booked_usd="0.04"),
        log_row("s-1-cont-1", key="s-1", booked_usd="0.20"),
        log_row("s-2", booked_usd="9"),
    ]
    go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        ("VALID", {"session_id": "s-1"}),
    )
    row = gateway_row(tmp_path / "run")
    assert row["cost_usd"] == "0.39" and row["cost_source"] == "gateway_log"
    assert row["gateway_requests"] == 4 and row["gateway_session_key"] == "s-1"
    assert row["gateway_attributed"] is True


def test_the_recorded_id_of_a_continuation_still_finds_the_trials_lines(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [log_row("s-1", booked_usd="0.10"), log_row("s-1-cont-1", key="s-1")]
    go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        ("VALID", {"session_id": "s-1-cont-1"}),
    )
    assert gateway_row(tmp_path / "run")["gateway_session_key"] == "s-1"


def test_log_lines_that_carry_only_a_client_session_are_not_attributed(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    old = log_row("s-1", booked_usd="5")
    del old["session_key"]  # a log line without the key the reviewed gateway writes
    gateway.rows = [old]
    go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        ("VALID", {"session_id": "s-1", "cost": "0.7", "tokens": 4000}),
    )
    row = gateway_row(tmp_path / "run")
    assert row["gateway_attributed"] is False
    assert row["cost_source"] != "gateway_log" and row["cost_usd"] == "0.7"


def test_a_trial_that_spent_tokens_but_has_no_line_in_the_log_is_flagged(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        ("VALID", {"session_id": "nobody-logged-me", "tokens": 500}),
    )
    row = gateway_row(tmp_path / "run")
    assert row["gateway_attributed"] is False and row["gateway_session_key"] == "nobody-logged-me"
    quiet = gateway_row(tmp_path / "run")
    assert quiet["status"] == "VALID"  # flagged, not failed


def test_two_trials_with_one_session_key_cannot_be_told_apart(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [log_row("dup", booked_usd="1")]
    spec = spec_for(tmp_path, tasks, all_tasks=True, batch_size=10)  # two trials, one batch
    go(spec, tmp_path, settings, ledger, gateway, ("VALID", {"session_id": "dup", "tokens": 10}))
    events = [e for e in read_events(tmp_path / "run" / "events.jsonl")]
    assert [e for e in events if e["event"] == "gateway.session_collision"]
    for row in rows(tmp_path / "run"):
        if row["condition"] == "opus-gw":
            assert row["cost_source"] != "gateway_log" and row["gateway_attributed"] is False


def test_the_per_session_record_of_the_status_goes_into_the_row(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [log_row("s-1", booked_usd="0.35")]
    gateway.sessions["s-1"] = {
        "spent_usd": "0.35",
        "committed_usd": "0.35",
        "cap_usd": "4",
        "refused_for_cap": False,
    }
    go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        ("VALID", {"session_id": "s-1"}),
    )
    row = gateway_row(tmp_path / "run")
    assert row["gateway_ledger_spent_usd"] == "0.35" and row["gateway_cap_usd"] == "4"
    assert row["gateway_committed_usd"] == "0.35"


def test_an_unreadable_status_after_the_batch_is_reported_and_the_log_still_decides(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.status_error = "its status document has schema version 2"
    gateway.rows = [log_row("s-1", outcome="refused", status=401, refusal="ceiling_exhausted")]
    report, _ = go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        exception("litellm.AuthenticationError: invalid x-api-key"),
    )
    assert report.stopped and "ceiling_exhausted" in report.stop_reason
    events = [e["event"] for e in read_events(tmp_path / "run" / "events.jsonl")]
    assert "gateway.status_unreadable" in events


# ------------------------------------------------- a paid trial that cannot be attributed stops the run


def test_a_paid_trial_that_is_not_in_the_gateways_log_stops_the_run_before_more_is_spent(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    spec = spec_for(tmp_path, tasks, attempts=2)  # two batches: the second must not start
    report, fake = go(
        spec,
        tmp_path,
        settings,
        ledger,
        gateway,
        ("VALID", {"session_id": "ghost__AbCdEfG__agent", "tokens": 900}),
    )
    assert report.stopped and not report.complete and len(fake.calls) == 1
    assert report.stop_reason.startswith("gateway attribution stop: 1 paid trial(s)")
    assert "X-Session-ID" in report.stop_reason and "no log line" in report.stop_reason
    row = gateway_row(tmp_path / "run")
    assert row["status"] == "VALID" and row["gateway_attributed"] is False  # the result stands
    events = [e["event"] for e in read_events(tmp_path / "run" / "events.jsonl")]
    assert "gateway.unattributed_trial" in events and "run.attribution_stop" in events
    assert not any(r.error and r.error.startswith(BUDGET) for r in pending(tmp_path / "run"))
    # once the gateway's log has the trial's lines, the run goes on (the pending unit runs)
    gateway.rows = [log_row("ghost__AbCdEfG__agent", booked_usd="0.2")]
    again = FakeHarbor(decide(("VALID", {"session_id": "ghost__AbCdEfG__agent", "tokens": 900})))
    final = resume(
        tmp_path / "run",
        settings=settings,
        launcher=again,
        sweeper=no_sweep,
        ledger=ledger,
        route_checks=RouteChecks(gateway=gateway),
    )
    assert final.complete and len(again.calls) == 1


def test_two_trials_with_one_key_that_made_calls_stop_the_run(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [log_row("dup", booked_usd="1")]
    spec = spec_for(tmp_path, tasks, all_tasks=True, batch_size=10)
    report, _ = go(
        spec, tmp_path, settings, ledger, gateway, ("VALID", {"session_id": "dup", "tokens": 10})
    )
    assert report.stop_reason.startswith("gateway attribution stop: 2 paid trial(s)")
    assert "shared session key" in report.stop_reason


def test_a_trial_that_made_no_model_call_is_not_an_attribution_failure(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")  # an empty log, and no tokens spent
    report, _ = go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        ("VALID", {"session_id": "never-called"}),
    )
    assert report.complete and report.stop_reason is None


def test_an_unreadable_log_is_not_mistaken_for_an_unattributed_trial(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.log_error = "its request log cannot be read"
    report, _ = go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        ("VALID", {"session_id": "s-1", "tokens": 900}),
    )
    assert report.complete and report.stop_reason is None  # nothing can be said without the log
    events = [e["event"] for e in read_events(tmp_path / "run" / "events.jsonl")]
    assert "gateway.log_unreadable" in events


# ----------------------------------------------------------------- what stops the run


def stopped_on(
    tmp_path: Path,
    tasks: list[Path],
    settings: Settings,
    ledger: Ledger,
    gateway: Any,
    decision: Any,
) -> tuple[Any, dict[str, Any]]:
    report, fake = go(spec_for(tmp_path, tasks), tmp_path, settings, ledger, gateway, decision)
    run_dir = tmp_path / "run"
    assert report.stopped and not report.complete and len(fake.calls) == 1  # never retried
    assert [r["condition"] for r in rows(run_dir)] == ["oracle"]  # the refused unit has no result
    waiting = pending(run_dir)
    assert len(waiting) == 1 and waiting[0].state is UnitState.FAILED and waiting[0].retryable
    assert waiting[0].error.startswith(f"{BUDGET}:")
    batch = json.loads((run_dir / "batches" / "rt-gw-b0001.json").read_text())
    return report, batch["outcome"]["budget_stops"][0]


@pytest.mark.parametrize(
    ("exception_name", "status", "message"),
    [
        (
            "BadRequestError",
            400,
            "litellm.BadRequestError: You have reached your specified API usage limits",
        ),
        ("AuthenticationError", 401, "litellm.AuthenticationError: invalid x-api-key"),
        ("PermissionDeniedError", 403, "litellm.PermissionDeniedError: not allowed"),
    ],
)
def test_the_providers_account_error_is_a_budget_stop_that_only_the_log_reveals(
    tmp_path: Path,
    tasks: list[Path],
    settings: Settings,
    ledger: Ledger,
    exception_name: str,
    status: int,
    message: str,
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [
        log_row("s-1", outcome="unbilled_error", status=status, refusal="provider_account_error"),
        log_row("s-1", outcome="refused", status=401, refusal="halted"),
    ]
    report, stop = stopped_on(
        tmp_path, tasks, settings, ledger, gateway, exception(message, name=exception_name)
    )
    assert stop["key"] == "budget.provider_account" and stop["code"] == "provider_account_error"
    assert "provider_account_error" in report.stop_reason
    # a later run, after the owner fixed the account, takes the pending unit up again
    again = FakeHarbor()
    final = resume(
        tmp_path / "run",
        settings=settings,
        launcher=again,
        sweeper=no_sweep,
        ledger=ledger,
        route_checks=RouteChecks(gateway=FakeGateway(tmp_path, experiment="rt-gw")),
    )
    assert final.complete and len(again.calls) == 1


def test_without_a_line_in_the_log_the_providers_own_error_is_a_credential_fault(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    """The log is the only witness; if it is silent the exception alone decides (and the next
    batch's status check, which finds the gateway halted, stops the run)."""
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    report, fake = go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        exception("litellm.AuthenticationError: invalid x-api-key"),
    )
    assert report.complete and len(fake.calls) == 1
    row = gateway_row(tmp_path / "run")
    assert row["status"] == "unresolved-infra" and row["outcome_key"] == "infra.credentials"


@pytest.mark.parametrize(
    "message",
    [
        "litellm.AuthenticationError: AnthropicException - cascadebench-gateway refused this request",
        "litellm.AuthenticationError: cascadebench-gateway refused this request []: no code",
        real_refusal_text("a_code_from_the_future"),
    ],
)
def test_a_refusal_with_no_code_or_an_unknown_code_stops_the_run(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger, message: str
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    report, stop = stopped_on(tmp_path, tasks, settings, ledger, gateway, exception(message))
    assert stop["key"] == "budget.gateway_refused"
    assert (
        "budget stop" in report.stop_reason and "nothing was retried" in report.stop_reason.lower()
    )


def test_an_unknown_code_in_the_log_stops_the_run_too(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [log_row("s-1", outcome="refused", status=401, refusal="a_code_from_the_future")]
    _, stop = stopped_on(
        tmp_path,
        tasks,
        settings,
        ledger,
        gateway,
        exception("litellm.AuthenticationError: invalid x-api-key"),
    )
    assert stop["code"] == "a_code_from_the_future"


@pytest.mark.parametrize(
    "code",
    [
        "ceiling_exhausted",
        "authorization_exhausted",
        "grant_exhausted",
        "request_too_costly",
        "halted",
        "bad_token",
    ],
)
def test_every_budget_refusal_text_the_gateway_builds_stops_the_run(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger, code: str
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    _, stop = stopped_on(
        tmp_path, tasks, settings, ledger, gateway, exception(real_refusal_text(code))
    )
    assert stop["code"] == code and stop["key"] == "budget.gateway_refused"


def test_a_refusal_in_the_log_wins_over_a_cap_refusal_of_the_same_trial(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [
        log_row("s-1", outcome="refused", status=401, refusal="session_cap_exceeded"),
        log_row("s-1", outcome="refused", status=401, refusal="ceiling_exhausted"),
    ]
    _, stop = stopped_on(
        tmp_path,
        tasks,
        settings,
        ledger,
        gateway,
        exception(real_refusal_text("session_cap_exceeded")),
    )
    assert stop["code"] == "ceiling_exhausted" and stop["key"] == "budget.gateway_refused"


# --------------------------------------------------------------- the trial's own cap


def test_a_trial_that_hits_its_own_cap_is_a_failed_trial_and_the_run_goes_on(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [
        log_row("s-1", booked_usd="0.3"),
        log_row("s-1", outcome="refused", status=401, refusal="session_cap_exceeded"),
    ]
    gateway.refused_for_cap("s-1")
    report, fake = go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        exception(real_refusal_text("session_cap_exceeded")),
    )
    assert report.complete and not report.stopped and len(fake.calls) == 1  # never retried
    row = gateway_row(tmp_path / "run")
    assert row["status"] == "TRIAL_CAP_EXCEEDED" and row["outcome_class"] == "agent"
    assert row["reward"] == 0.0 and row["reward_source"] == "runner"
    assert row["trial_cap_exceeded"] is True and row["valid"] is True
    assert row["gateway_cap_usd"] == "4" and row["cost_usd"] == "0.3"


def test_a_cap_the_gateways_own_records_do_not_show_is_not_believed(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    """The text says "cap", but the log has lines for this trial's key and none refused for the
    cap, and the session record does not show it: the refusal may have been charged elsewhere."""
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [log_row("s-1", booked_usd="0.3")]
    _, stop = stopped_on(
        tmp_path,
        tasks,
        settings,
        ledger,
        gateway,
        exception(real_refusal_text("session_cap_exceeded")),
    )
    assert stop["key"] == "budget.gateway_refused" and stop["code"] == "session_cap_exceeded"


def test_a_cap_is_believed_when_the_gateway_has_no_records_to_contradict_it(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")  # no log lines, no session records
    report, _ = go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        exception(real_refusal_text("session_cap_exceeded")),
    )
    assert report.complete and gateway_row(tmp_path / "run")["status"] == "TRIAL_CAP_EXCEEDED"


def test_the_per_session_record_alone_can_show_that_a_trial_hit_its_cap(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.refused_for_cap("s-1")  # sessions.json names the trial; its log lines were lost
    report, _ = go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        exception("litellm.AuthenticationError: invalid x-api-key"),
    )
    assert report.complete
    row = gateway_row(tmp_path / "run")
    assert row["status"] == "TRIAL_CAP_EXCEEDED" and row["reward"] == 0.0


def test_a_session_that_another_trial_hit_does_not_excuse_this_one(
    tmp_path: Path, tasks: list[Path], settings: Settings, ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.refused_for_cap("someone-else")
    report, _ = go(
        spec_for(tmp_path, tasks),
        tmp_path,
        settings,
        ledger,
        gateway,
        exception("litellm.AuthenticationError: invalid x-api-key"),
    )
    assert report.complete and gateway_row(tmp_path / "run")["outcome_key"] == "infra.credentials"
