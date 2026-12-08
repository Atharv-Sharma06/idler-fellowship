"""The errored-trial policy in the runner: retries, backoff, unresolved units, budget stops.

``tests/harbor/test_harbor_outcomes.py`` checks the table row by row; here every class goes through
the real control loop (journal, reconciliation, ``results.jsonl``) with a fake Harbor and, for the
gateway, a fake gateway client and request log.  Nothing is launched, nothing is paid.
"""

from __future__ import annotations

import json
import time
from collections import Counter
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
from runner_fakes import FakeHarbor, free_spec, no_sweep

from cascadebench.budget import Ledger, record_authorization
from cascadebench.checkpoint import UnitState, read_journal, replay_journal
from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.harbor import TrialStatus
from cascadebench.runner import (
    ConditionSpec,
    ExperimentSpec,
    RetryPolicy,
    RouteChecks,
    RunLimits,
    resume,
    retry_not_before,
    run,
    status,
)
from cascadebench.runner.reconcile import BUDGET, RETRY, decide

NO_WAIT = {"backoff_initial_s": 0, "backoff_max_s": 0}


def refusal(code: str) -> str:
    """The text LiteLLM raises for the gateway's own refusal (built by the gateway's code)."""
    return real_refusal_text(code)


def rows_of(run_dir: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in (run_dir / "results.jsonl").read_text().splitlines()]


def go(spec: Any, tmp_path: Path, settings: Settings, fake: Any, **kw: Any):  # type: ignore[no-untyped-def]
    return run(
        spec, run_dir=tmp_path / "run", settings=settings, launcher=fake, sweeper=no_sweep, **kw
    )


def alpha_oracle(decision: Any) -> Any:
    def decide_(_call: int, _spec: Any, task: Path, agent: Any) -> Any:
        return decision if task.name == "alpha" and agent.name == "oracle" else "VALID"

    return decide_


# --------------------------------------------------------------------------- the table, in the loop


# (the decision the fake trial ends in, launches of the unit, the status of its row)
CASES = {
    "agent.verified": ("VALID", 1, "VALID"),
    "agent.timeout": (
        ("EXC:AgentTimeoutError", {"graded": True, "reward": 0.0}),
        1,
        "GRADED_ERROR",
    ),
    "agent.context_overflow": (
        ("EXC:ContextLengthExceededError", {"graded": True, "reward": 0.0}),
        1,
        "GRADED_ERROR",
    ),
    "agent.refusal": (
        ("EXC:AgentSafetyRefusalError", {"graded": True, "reward": 0.0}),
        1,
        "GRADED_ERROR",
    ),
    "infra.environment": (("EXC:EnvironmentStartTimeoutError", {}), 3, "unresolved-infra"),
    "infra.docker": (
        ("EXC:RuntimeError", {"exception_message": "Docker compose command failed"}),
        3,
        "unresolved-infra",
    ),
    "infra.verifier": (("EXC:RewardFileNotFoundError", {}), 3, "unresolved-infra"),
    "infra.rate_limit": (("EXC:RateLimitError", {}), 3, "unresolved-infra"),
    "infra.provider_outage": (("EXC:APIConnectionError", {}), 3, "unresolved-infra"),
    "infra.unexpected": (("EXC:ZeroDivisionError", {}), 3, "unresolved-infra"),
    # the fake records the exception after the verifier finished, with a valid reward
    "agent.late_exception": (
        ("EXC:ZeroDivisionError", {"graded": True, "reward": 0.0}),
        1,
        "GRADED_ERROR",
    ),
    "infra.damaged_result": ("DAMAGED", 3, "unresolved-infra"),
    "infra.bad_request": (("EXC:BadRequestError", {}), 1, "unresolved-infra"),
    "infra.credentials": (
        ("EXC:AuthenticationError", {"exception_message": "invalid x-api-key"}),
        1,
        "unresolved-infra",
    ),
    "infra.model_not_found": (("EXC:NotFoundError", {}), 1, "unresolved-infra"),
}


@pytest.mark.parametrize("key", sorted(CASES))
def test_each_outcome_through_the_control_loop(
    key: str, tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    decision, launches, final = CASES[key]
    fake = FakeHarbor(alpha_oracle(decision))
    spec = free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=3, **NO_WAIT))
    report = go(spec, tmp_path, settings, fake)
    assert report.complete
    alpha = [c for c in fake.calls for t in c.task_paths if t.name == "alpha"]
    assert len(alpha) == launches  # as many attempts as the table allows, never more
    row = next(
        r
        for r in rows_of(tmp_path / "run")
        if r["task_id"] == "alpha" and r["condition"] == "oracle"
    )
    assert row["status"] == final
    assert row["outcome_key"] == key
    assert row["outcome_class"] == key.split(".")[0]
    if final == "unresolved-infra":
        assert row["final_failure"] is True and row["valid"] is False and row["reward"] is None
        assert row["infra_failures"] == launches and row["trial_status"] in (
            "INFRA_ERROR",
            "DAMAGED",
        )
    else:
        assert row["final_failure"] is False and row["valid"] is True


def test_retry_exhaustion_keeps_the_unit_in_the_results_and_counts_it(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(alpha_oracle("INFRA_ERROR"))
    spec = free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=3, **NO_WAIT))
    report = go(spec, tmp_path, settings, fake)
    run_dir = tmp_path / "run"
    assert report.complete and len(fake.calls) == 3  # bounded: exactly max_attempts
    rows = rows_of(run_dir)
    assert len(rows) == 4  # never dropped: all four units have a row
    row = next(r for r in rows if r["status"] == "unresolved-infra")
    assert (row["task_id"], row["condition"]) == ("alpha", "oracle")
    assert row["infra_failures"] == 3 and row["trial_attempts"] == 3
    plan = json.loads((run_dir / "plan.json").read_text())
    unit = next(u for u in plan["units"] if u["unit_id"] == row["unit_id"])
    assert unit["in_results"] and unit["final_failure"]
    current = status(run_dir)
    assert current.by_condition["oracle"]["unresolved_infra"] == 1
    assert current.by_condition["oracle"]["final_failures"] == 1
    assert current.statuses["unresolved-infra"] == 1
    events = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert events.count("unit.retry") == 2


def test_an_agent_failure_is_never_retried_and_counts_as_a_failed_trial(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(alpha_oracle(("EXC:AgentTimeoutError", {"graded": True, "reward": 0.0})))
    report = go(free_spec(tasks, attempts=1), tmp_path, settings, fake)
    assert report.complete and len(fake.calls) == 1
    row = next(
        r
        for r in rows_of(tmp_path / "run")
        if r["task_id"] == "alpha" and r["condition"] == "oracle"
    )
    assert row["status"] == "GRADED_ERROR" and row["valid"] is True and row["reward"] == 0.0
    assert row["outcome_class"] == "agent" and row["final_failure"] is False


def test_exception_types_can_narrow_what_is_retried(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(alpha_oracle(("EXC:RateLimitError", {})))
    policy = RetryPolicy(max_attempts=3, exception_types=("APIConnectionError",), **NO_WAIT)
    go(free_spec(tasks, attempts=1, retry=policy), tmp_path, settings, fake)
    assert len([c for c in fake.calls for t in c.task_paths if t.name == "alpha"]) == 1


# --------------------------------------------------------------------------- the backoff


def test_the_backoff_schedule_is_explicit_and_bounded() -> None:
    constant = RetryPolicy(backoff="constant", backoff_initial_s=10, backoff_max_s=60)
    assert [constant.backoff_seconds(n) for n in (1, 2, 5)] == [10, 10, 10]
    exponential = RetryPolicy(backoff_initial_s=30, backoff_factor=2, backoff_max_s=100)
    assert [exponential.backoff_seconds(n) for n in (1, 2, 3, 4, 20)] == [30, 60, 100, 100, 100]
    default = RetryPolicy()
    assert (default.max_attempts, default.backoff) == (3, "exponential")
    assert (default.backoff_initial_s, default.backoff_factor, default.backoff_max_s) == (
        30,
        2,
        300,
    )
    assert default.backoff_seconds(1) == 30 and default.backoff_seconds(2) == 60
    with pytest.raises(ValueError, match="counts from 1"):
        default.backoff_seconds(0)
    for bad in (
        {"backoff_initial_s": 100, "backoff_max_s": 10},
        {"backoff_max_s": 7200},
        {"max_attempts": 0},
        {"max_attempts": 21},
        {"backoff_factor": 0.5},
    ):
        with pytest.raises(ValueError):
            RetryPolicy(**bad)


class Timed(FakeHarbor):
    def __init__(self, decide_: Any) -> None:
        super().__init__(decide_)
        self.times: list[float] = []

    def __call__(self, spec: Any, **kwargs: Any) -> Any:
        self.times.append(time.monotonic())
        return super().__call__(spec, **kwargs)


def rate_limited_once(call: int, _spec: Any, task: Path, agent: Any) -> Any:
    if call == 0 and task.name == "alpha" and agent.name == "oracle":
        return ("EXC:RateLimitError", {})
    return "VALID"


def test_an_outage_class_retry_waits_for_the_backoff(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = Timed(rate_limited_once)
    spec = free_spec(
        tasks,
        attempts=1,
        retry=RetryPolicy(
            max_attempts=3, backoff="constant", backoff_initial_s=0.6, backoff_max_s=1
        ),
    )
    report = go(spec, tmp_path, settings, fake)
    assert report.complete and len(fake.times) == 2
    assert fake.times[1] - fake.times[0] >= 0.55  # it waited
    run_dir = tmp_path / "run"
    events = list(read_events(run_dir / "events.jsonl"))
    assert any(e["event"] == "run.backoff" for e in events)
    errors = [r["error"] for r in read_journal(run_dir / "journal.jsonl") if r["type"] == "fail"]
    assert len(errors) == 1 and errors[0].startswith("RETRY:") and " until=" in errors[0]
    row = next(
        r for r in rows_of(run_dir) if r["task_id"] == "alpha" and r["condition"] == "oracle"
    )
    assert row["status"] == "VALID" and row["infra_failures"] == 1 and row["trial_attempts"] == 2


def test_the_wait_survives_a_stop_and_a_resume(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = Timed(rate_limited_once)
    spec = free_spec(
        tasks,
        attempts=1,
        retry=RetryPolicy(
            max_attempts=3, backoff="constant", backoff_initial_s=0.8, backoff_max_s=1
        ),
    )
    first = go(spec, tmp_path, settings, fake, max_batches=1)
    assert not first.complete
    state = replay_journal(tmp_path / "run" / "journal.jsonl")
    waiting = [retry_not_before(r) for r in state.units.values() if r.state is UnitState.FAILED]
    assert len(waiting) == 1 and waiting[0] is not None
    again = Timed(lambda *_: "VALID")
    final = resume(tmp_path / "run", settings=settings, launcher=again, sweeper=no_sweep)
    assert final.complete
    assert again.times[0] - fake.times[0] >= 0.75  # measured from the first failure, not the resume


def test_other_infrastructure_failures_are_retried_at_once_by_default(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = Timed(
        lambda call, _s, task, agent: (
            "INFRA_ERROR"
            if call == 0 and task.name == "alpha" and agent.name == "oracle"
            else "VALID"
        )
    )
    go(free_spec(tasks, attempts=1), tmp_path, settings, fake)  # the default 30 s backoff
    assert len(fake.times) == 2 and fake.times[1] - fake.times[0] < 5  # a Docker error: no wait


# --------------------------------------------------------------------------- the halt on a systemic outage


def test_a_streak_of_infrastructure_only_batches_stops_the_run(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = FakeHarbor(lambda *_: "INFRA_ERROR")
    spec = free_spec(
        tasks,
        attempts=4,
        batch_size=1,
        conditions=(ConditionSpec(id="oracle", agent="oracle"),),
        retry=RetryPolicy(max_attempts=1),
        limits=RunLimits(max_infra_batches=3),
    )
    report = go(spec, tmp_path, settings, fake)
    assert (
        report.stopped and "consecutive batches ended only in infrastructure" in report.stop_reason
    )
    assert len(fake.calls) == 3  # not 8: it stopped, it did not fill the results with failures
    assert not report.complete
    assert Counter(r["status"] for r in rows_of(tmp_path / "run")) == {"unresolved-infra": 3}


# --------------------------------------------------------------------------- decide()


def test_decide_for_each_kind() -> None:
    policy = RetryPolicy(max_attempts=2)
    infra = TrialStatus.INFRA_ERROR
    assert decide(infra, "X", policy, Counter()) == ("fail", RETRY)
    assert decide(infra, "X", policy, Counter({RETRY: 1})) == ("final", None)
    assert decide(infra, "X", policy, Counter(), retryable=False) == ("final", None)
    assert decide(TrialStatus.BUDGET_STOP, None, policy, Counter({RETRY: 5})) == ("fail", BUDGET)
    assert decide(TrialStatus.TRIAL_CAP_EXCEEDED, None, policy, Counter()) == ("complete", None)
    assert decide(TrialStatus.GRADED_ERROR, "AgentTimeoutError", policy, Counter()) == (
        "complete",
        None,
    )


# --------------------------------------------------------------------------- the gateway, in the loop


@pytest.fixture
def gw_ledger(tmp_path: Path) -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("50"), source="test grant", ref="tmp")
    record_authorization(
        ledger,
        experiment="rt-gw",
        limit=Decimal("17"),
        approved_by="pytest",
        instruction="test fixture on a temporary ledger",
    )
    return ledger


def gw_spec(tmp_path: Path, tasks: list[Path], **extra: Any) -> ExperimentSpec:
    params: dict[str, Any] = {
        "name": "rt-gw",
        "tasks": tuple(tasks[:1]),
        "conditions": (ConditionSpec(id="oracle", agent="oracle"), gateway_condition()),
        "attempts": 1,
        "routes": gateway_files(tmp_path).routes,
    }
    params.update(extra)
    return ExperimentSpec(**params)


def gateway_decide(decision: Any) -> Any:
    return lambda _c, _s, _t, agent: decision if agent.name == "terminus-2" else "VALID"


def test_a_gateway_refusal_is_a_budget_stop_never_a_retry_never_a_failure(
    tmp_path: Path, tasks: list[Path], settings: Settings, gw_ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    decision = (
        "EXC:AuthenticationError",
        {"exception_message": refusal("ceiling_exhausted"), "session_id": "sess-1"},
    )
    fake = FakeHarbor(gateway_decide(decision))
    report = go(
        gw_spec(tmp_path, tasks),
        tmp_path,
        settings,
        fake,
        ledger=gw_ledger,
        route_checks=RouteChecks(gateway=gateway),
    )
    run_dir = tmp_path / "run"
    assert report.stopped and not report.complete
    assert report.stop_reason.startswith("budget stop: the gateway refused 1 trial(s)")
    assert (
        "ceiling_exhausted" in report.stop_reason
        and "nothing was retried" in report.stop_reason.lower()
    )
    assert len(fake.calls) == 1  # never retried
    rows = rows_of(run_dir)
    assert [r["condition"] for r in rows] == [
        "oracle"
    ]  # the refused unit has no result (not a failure)
    state = replay_journal(run_dir / "journal.jsonl")
    pending = [r for r in state.units.values() if r.state is not UnitState.DONE]
    assert len(pending) == 1 and pending[0].state is UnitState.FAILED and pending[0].retryable
    assert pending[0].error.startswith(f"{BUDGET}:")
    batch = json.loads((run_dir / "batches" / "rt-gw-b0001.json").read_text())
    assert batch["outcome"]["budget_stops"][0]["code"] == "ceiling_exhausted"
    events = [e["event"] for e in read_events(run_dir / "events.jsonl")]
    assert "run.budget_stop" in events
    # a later authorized run continues: the unit is still pending and is simply run
    again = FakeHarbor()
    final = resume(
        run_dir,
        settings=settings,
        launcher=again,
        sweeper=no_sweep,
        ledger=gw_ledger,
        route_checks=RouteChecks(gateway=gateway),
    )
    assert final.complete and len(again.calls) == 1
    assert Counter(r["status"] for r in rows_of(run_dir)) == {"VALID": 2}


def test_the_gateway_log_not_the_exception_name_decides(
    tmp_path: Path, tasks: list[Path], settings: Settings, gw_ledger: Ledger
) -> None:
    decision = (
        "EXC:AuthenticationError",
        {
            "exception_message": "litellm.AuthenticationError: invalid x-api-key",
            "session_id": "s-9",
        },
    )
    # the same exception, but the gateway's own log shows it refused this trial: a budget stop
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [log_row("s-9", outcome="refused", refusal="halted", status=401)]
    report = go(
        gw_spec(tmp_path, tasks),
        tmp_path / "a",
        settings,
        FakeHarbor(gateway_decide(decision)),
        ledger=gw_ledger,
        route_checks=RouteChecks(gateway=gateway),
    )
    assert report.stopped and "halted" in report.stop_reason
    # without a refusal in the log it is a credential problem: infrastructure, not retried
    quiet = FakeGateway(tmp_path, experiment="rt-gw")
    fake = FakeHarbor(gateway_decide(decision))
    report = go(
        gw_spec(tmp_path, tasks),
        tmp_path / "b",
        settings,
        fake,
        ledger=gw_ledger,
        route_checks=RouteChecks(gateway=quiet),
    )
    assert report.complete and len(fake.calls) == 1
    row = next(r for r in rows_of(tmp_path / "b" / "run") if r["condition"] == "opus-gw")
    assert row["status"] == "unresolved-infra" and row["outcome_key"] == "infra.credentials"


def test_a_trial_that_reaches_its_cost_cap_is_a_failed_trial_flagged_apart(
    tmp_path: Path, tasks: list[Path], settings: Settings, gw_ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [
        log_row("s-cap", booked_usd="0.10"),
        log_row("s-cap", booked_usd="0.2000001"),
        log_row("s-cap", outcome="refused", status=401, refusal="session_cap_exceeded"),
        log_row("other", booked_usd="9"),
    ]
    decision = (
        "EXC:AuthenticationError",
        {"exception_message": refusal("session_cap_exceeded"), "session_id": "s-cap"},
    )
    report = go(
        gw_spec(tmp_path, tasks),
        tmp_path,
        settings,
        FakeHarbor(gateway_decide(decision)),
        ledger=gw_ledger,
        route_checks=RouteChecks(gateway=gateway),
    )
    assert report.complete and not report.stopped  # an agent failure, not a stop of the run
    row = next(r for r in rows_of(tmp_path / "run") if r["condition"] == "opus-gw")
    assert row["status"] == "TRIAL_CAP_EXCEEDED" and row["outcome_class"] == "agent"
    assert row["reward"] == 0.0 and row["rewards"] == {"reward": 0.0} and row["valid"] is True
    assert row["reward_source"] == "runner" and row["trial_cap_exceeded"] is True
    assert row["final_failure"] is False and row["science_file"] == "not-run"
    assert (
        row["cost_usd"] == "0.3000001" and row["cost_source"] == "gateway_log"
    )  # the gateway's own
    assert row["gateway_requests"] == 3 and row["gateway_refusals"] == ["session_cap_exceeded"]
    assert status(tmp_path / "run").by_condition["opus-gw"]["trial_cap_exceeded"] == 1


def test_the_cost_of_a_gateway_trial_is_the_gateways_booking(
    tmp_path: Path, tasks: list[Path], settings: Settings, gw_ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [
        log_row("s-1", booked_usd="0.1"),
        log_row("s-1-summarization-1-summary", key="s-1", booked_usd="0.25"),
    ]
    fake = FakeHarbor(gateway_decide(("VALID", {"session_id": "s-1", "cost": "9.99"})))
    go(
        gw_spec(tmp_path, tasks),
        tmp_path,
        settings,
        fake,
        ledger=gw_ledger,
        route_checks=RouteChecks(gateway=gateway),
    )
    row = next(r for r in rows_of(tmp_path / "run") if r["condition"] == "opus-gw")
    assert row["status"] == "VALID"
    assert row["cost_usd"] == "0.35" and row["harbor_cost_usd"] == "9.99"
    assert row["cost_source"] == "gateway_log"


def test_the_gateway_halting_rule_counts_the_gateways_booking(
    tmp_path: Path, tasks: list[Path], settings: Settings, gw_ledger: Ledger
) -> None:
    gateway = FakeGateway(tmp_path, experiment="rt-gw")
    gateway.rows = [log_row(f"s-{i}", booked_usd="3") for i in range(3)]
    spec = gw_spec(
        tmp_path,
        tasks,
        attempts=4,
        batch_size=1,
        conditions=(gateway_condition(),),
        limits=RunLimits(halt_factor="2", halt_min_completed=3),
    )
    counter = iter(range(100))
    fake = FakeHarbor(lambda *_: ("VALID", {"session_id": f"s-{next(counter) % 3}"}))
    report = go(
        spec, tmp_path, settings, fake, ledger=gw_ledger, route_checks=RouteChecks(gateway=gateway)
    )
    assert (
        report.stopped and "halting rule" in report.stop_reason
    )  # 9 USD booked against 1.2 expected
    assert len(fake.calls) == 3
