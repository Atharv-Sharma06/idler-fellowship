"""Resolution of review findings R5, R6, R8-R11 (docs/reviews/runner_budget_review.md), the
env-file allow-list, blocked-batch resolution, the halting rule, and the stop API.

Launchers are fakes (``FakeHarbor`` or a fake ``harbor`` executable); ledgers are temporary
files whose authorizations are test fixtures.  Nothing is paid, no Docker.
"""

from __future__ import annotations

import functools
import json
import os
import sys
import textwrap
import threading
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, free_spec, make_task, no_sweep, outcome_for, write_trial

from cascadebench.budget import Ledger, record_authorization
from cascadebench.config import Settings
from cascadebench.eventlog import read_events
from cascadebench.harbor import JobOutcome, JobSpec, TrialStatus, run_job
from cascadebench.hashing import canonical_json, sha256_bytes
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    HarborJobAbortedError,
    NoProgressError,
    PaidBatchRefusedError,
    RetryPolicy,
    RunLimits,
    RunLockedError,
    RunnerError,
    TrialDecision,
    decide,
    lock_owner,
    request_stop,
    resolve_blocked,
    resume,
    run,
    spec_hash,
    status,
)
from cascadebench.runner.layout import run_lock

PAID = ConditionSpec(
    id="opus",
    agent="claude-code",
    model="anthropic/claude-opus-5-5",
    agent_version="2.1.100",
    api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
    cost=CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="fix3 fixture"),
)
NAME = "rt-fix3"


def _paid_spec(tasks: list[Path], tmp_path: Path, **extra: Any) -> ExperimentSpec:
    secrets = tmp_path / ".env.experiment"
    if not secrets.exists():
        secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    params: dict[str, Any] = {
        "name": NAME,
        "tasks": tuple(tasks[:1]),
        "conditions": (ConditionSpec(id="oracle", agent="oracle"), PAID),
        "attempts": 1,
        "secrets_env_file": secrets,
        "limits": RunLimits(halt_factor="100"),
    }
    params.update(extra)
    return ExperimentSpec(**params)


def _ledger(tmp_path: Path, limit: str = "40") -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("100"), source="fix3 test grant", ref="fix3")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment=NAME,
        limit=Decimal(limit),
        approved_by="pytest",
        instruction="fix3 fixture on a temporary ledger",
    )
    return ledger


def _events(run_dir: Path) -> list[dict[str, Any]]:
    return list(read_events(run_dir / "events.jsonl"))


def _rows(run_dir: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]


class TimedOut(FakeHarbor):
    """Every batch is stopped by batch_timeout_s (after its trials were written)."""

    def __call__(self, spec: JobSpec, **kwargs: Any) -> JobOutcome:
        outcome = super().__call__(spec, **kwargs)
        return JobOutcome(
            **{**outcome.__dict__, "stopped": True, "timed_out": True, "exit_code": 130}
        )


# --------------------------------------------------------------------------- R6: paid retries


def test_decide_counts_paid_failures_against_max_paid_reruns() -> None:
    policy = RetryPolicy()  # max_paid_reruns = 1
    none: Counter[str] = Counter()
    one_interrupt: Counter[str] = Counter({"INTERRUPTED": 1})
    assert decide(TrialStatus.CANCELLED, "CancelledError", policy, none, paid=True) == (
        "fail",
        "INTERRUPTED",
    )
    assert decide(TrialStatus.CANCELLED, None, policy, one_interrupt, paid=True) == ("final", None)
    assert decide(TrialStatus.KILLED, None, policy, Counter({"RETRY": 1}), paid=True) == (
        "final",
        None,
    )
    assert decide(TrialStatus.INFRA_ERROR, "RuntimeError", policy, one_interrupt, paid=True) == (
        "final",
        None,
    )
    # never started: never counted, paid or not
    assert decide(None, None, policy, Counter({"INTERRUPTED": 9}), paid=True) == (
        "fail",
        "NOT_STARTED",
    )
    # free units keep max_interruptions and max_attempts
    assert decide(TrialStatus.CANCELLED, None, policy, Counter({"INTERRUPTED": 9}))[0] == "fail"
    assert decide(TrialStatus.INFRA_ERROR, "E", policy, Counter({"RETRY": 1})) == ("fail", "RETRY")


@pytest.mark.parametrize(("reruns", "launches"), [(1, 2), (0, 1), (2, 3)])
def test_paid_trial_cancelled_by_batch_timeout_is_a_consumed_attempt(
    tmp_path: Path, tasks: list[Path], settings: Settings, reruns: int, launches: int
) -> None:
    fake = TimedOut(lambda *a: "CANCELLED" if a[3].name == "claude-code" else "VALID")
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    report = run(
        _paid_spec(
            tasks,
            tmp_path,
            batch_timeout_s=60.0,
            retry=RetryPolicy(max_paid_reruns=reruns),
            # a lone cancelled unit per batch makes no progress; let the paid limit decide here
            limits=RunLimits(halt_factor="100", max_no_progress_batches=5),
        ),
        run_dir=run_dir,
        settings=settings,
        ledger=ledger,
        launcher=fake,
        sweeper=no_sweep,
    )
    assert report.complete
    assert sum(1 for call in fake.calls if call.paid) == launches
    # no cost recorded: every cancelled paid trial is booked at its full reservation
    assert ledger.experiment_balance(NAME).spent == Decimal("1.25") * launches
    assert ledger.experiment_balance(NAME).reserved == 0
    row = next(r for r in _rows(run_dir) if r["condition"] == "opus")
    assert row["status"] == "CANCELLED" and row["final_failure"] is True


def test_free_cancellations_keep_max_interruptions(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def decide_(call: int, _spec: JobSpec, task: Path, agent: Any) -> str:
        if task.name == "alpha" and agent.name == "oracle" and call < 3:
            return "CANCELLED"
        return "VALID"

    fake = FakeHarbor(decide_)
    report = run(
        free_spec(
            tasks,
            attempts=1,
            retry=RetryPolicy(max_paid_reruns=0),
            limits=RunLimits(max_no_progress_batches=5),
        ),
        run_dir=tmp_path / "run",
        settings=settings,
        launcher=fake,
        sweeper=no_sweep,
        max_batches=10,
    )
    assert report.complete and len(fake.calls) == 4  # re-run three times, then VALID


def test_paid_infra_errors_are_limited_by_max_paid_reruns(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def infra(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        if agent.name == "claude-code":
            return ("INFRA_ERROR", {"cost": "0.3", "cost_source": "claude_code_estimate"})
        return "VALID"

    fake = FakeHarbor(infra)
    ledger = _ledger(tmp_path)
    run(
        _paid_spec(tasks, tmp_path, retry=RetryPolicy(max_attempts=3)),
        run_dir=tmp_path / "run",
        settings=settings,
        ledger=ledger,
        launcher=fake,
        sweeper=no_sweep,
    )
    assert sum(1 for call in fake.calls if call.paid) == 2  # max_attempts alone would allow 3
    assert ledger.experiment_balance(NAME).spent == Decimal("0.6")


# --------------------------------------------------------------------------- R8: no progress


class NothingStarted:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, spec: JobSpec, **_kwargs: Any) -> JobOutcome:
        self.calls += 1
        if self.calls > 20:
            raise RuntimeError("guard: relaunched without progress")
        spec.job_dir.mkdir(parents=True)
        outcome = outcome_for(spec, exit_code=130, stopped=True)
        return JobOutcome(**{**outcome.__dict__, "timed_out": True})


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_no_progress_limit_is_configurable(
    tmp_path: Path, tasks: list[Path], settings: Settings, limit: int
) -> None:
    launcher = NothingStarted()
    spec = free_spec(tasks, batch_timeout_s=1.0, limits=RunLimits(max_no_progress_batches=limit))
    with pytest.raises(NoProgressError, match="consecutive"):
        run(spec, run_dir=tmp_path / "run", settings=settings, launcher=launcher, sweeper=no_sweep)
    assert launcher.calls == limit
    assert any(e["event"] == "run.aborted" for e in _events(tmp_path / "run"))


def test_batches_whose_trials_are_all_cancelled_make_no_progress(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    fake = TimedOut(lambda *_: "CANCELLED")
    with pytest.raises(NoProgressError):
        run(
            free_spec(tasks, attempts=1, batch_timeout_s=5.0),
            run_dir=tmp_path / "run",
            settings=settings,
            launcher=fake,
            sweeper=no_sweep,
        )
    assert len(fake.calls) == 2  # the default limit
    assert issubclass(NoProgressError, HarborJobAbortedError)


# --------------------------------------------------------------------------- R9: duplicates


def test_duplicate_without_a_cost_is_booked_at_the_worst_case_once(
    tmp_path: Path, tasks: list[Path], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Twice(FakeHarbor):
        def __call__(self, spec: JobSpec, **kwargs: Any) -> JobOutcome:
            outcome = super().__call__(spec, **kwargs)
            paid = next(a for a in spec.agents if a.paid)
            write_trial(
                spec.job_dir,
                task_path=spec.task_paths[0],
                agent=paid.name,
                model=paid.model,
                kwargs=dict(paid.kwargs),
                status="KILLED",
            )
            return outcome

    def costed(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        if agent.name == "claude-code":
            return ("VALID", {"cost": "0.5", "cost_source": "claude_code_estimate"})
        return "VALID"

    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    run(
        _paid_spec(tasks, tmp_path),
        run_dir=run_dir,
        settings=settings,
        ledger=ledger,
        launcher=Twice(costed),
        sweeper=no_sweep,
    )
    spends = [e.body for e in ledger.entries() if e.kind.value == "spend"]
    by_unit = {s.unit: s for s in spends}
    assert by_unit["alpha/opus/a0#1"].amount == Decimal("0.5")
    (dup,) = [s for u, s in by_unit.items() if "~duplicate~" in u]
    assert dup.amount == Decimal("1.25") and "duplicate" in dup.note
    assert ledger.experiment_balance(NAME).spent == Decimal("1.75")
    manifest = json.loads((run_dir / "batches" / f"{NAME}-b0001.json").read_text())
    assert dup.unit in manifest["outcome"]["extra_spends"]
    row = next(r for r in _rows(run_dir) if r["condition"] == "opus")
    assert row["status"] == "VALID" and row["cost_usd"] == "0.5"  # the accepted trial


# --------------------------------------------------------------------------- R10: balance


def test_unbalanced_block_in_report_status_and_plan(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def decide_(_call: int, _spec: JobSpec, task: Path, agent: Any) -> str:
        return "INFRA_ERROR" if task.name == "alpha" and agent.name == "nop" else "VALID"

    run_dir = tmp_path / "run"
    report = run(
        free_spec(tasks, attempts=1, retry=RetryPolicy(max_attempts=1)),
        run_dir=run_dir,
        settings=settings,
        launcher=FakeHarbor(decide_),
        sweeper=no_sweep,
    )
    assert report.complete
    (block,) = report.unbalanced_blocks
    assert block["block"] == "alpha/a0" and block["done"] == ["oracle"]
    assert block["final_failure"] == ["nop"] and block["missing"] == {}
    summary = status(run_dir)
    assert [b["block"] for b in summary.unbalanced_blocks] == ["alpha/a0"]
    assert any("unbalanced block alpha/a0" in note for note in summary.notes)
    plan = json.loads((run_dir / "plan.json").read_text())
    assert plan["conditions"] == ["oracle", "nop"] and plan["attempts"] == 1
    assert {t["task_id"] for t in plan["tasks"]} == {"alpha", "beta"}
    assert plan["n_units"] == 4 and len(plan["units"]) == 4
    assert [b["block"] for b in plan["unbalanced_blocks"]] == ["alpha/a0"]
    assert any(e["event"] == "run.unbalanced" for e in _events(run_dir))


def test_plan_lists_units_without_a_result(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    run(
        free_spec(tasks),
        run_dir=run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
        max_batches=1,
    )
    plan = json.loads((run_dir / "plan.json").read_text())
    absent = [u for u in plan["units"] if not u["in_results"]]
    assert len(absent) == 4 and {u["state"] for u in absent} == {"pending"}
    assert len(_rows(run_dir)) == plan["n_results"] == 4


# --------------------------------------------------------------------------- R11: host variables


def _leaky_task(root: Path) -> Path:
    task = make_task(root, "leaky")
    (task / "environment" / "docker-compose.yaml").write_text(
        "services:\n  main:\n    environment:\n      - LEAK=${CASCADEBENCH_ANTHROPIC_API_KEY}\n"
    )
    return task


def test_paid_batch_on_a_leaky_task_is_refused_before_the_gate(
    tmp_path: Path, settings: Settings
) -> None:
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    fake = FakeHarbor()
    with pytest.raises(PaidBatchRefusedError, match="CASCADEBENCH_ANTHROPIC_API_KEY"):
        run(
            _paid_spec([_leaky_task(tmp_path / "src")], tmp_path),
            run_dir=run_dir,
            settings=settings,
            ledger=ledger,
            launcher=fake,
            sweeper=no_sweep,
        )
    assert fake.calls == []
    assert not [e for e in ledger.entries() if e.kind.value == "reservation"]
    manifest = json.loads((run_dir / "batches" / f"{NAME}-b0001.json").read_text())
    assert manifest["state"] == "refused"


def test_free_run_on_a_leaky_task_warns_and_runs(tmp_path: Path, settings: Settings) -> None:
    lines: list[str] = []
    run_dir = tmp_path / "run"
    report = run(
        free_spec([_leaky_task(tmp_path / "src")], attempts=1),
        run_dir=run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
        echo=lines.append,
    )
    assert report.complete
    assert any("leaky" in line and "warning" in line for line in lines)
    (event,) = [e for e in _events(run_dir) if e["event"] == "task.host_interpolation"]
    assert (
        event["fields"]["paid"] is False
        and "CASCADEBENCH_ANTHROPIC_API_KEY" in event["fields"]["references"][0]
    )


def test_paid_batch_refused_when_the_key_name_is_not_in_the_env_file(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CB_SOMETHING_ELSE=x\n")
    ledger = _ledger(tmp_path)
    with pytest.raises(PaidBatchRefusedError, match="api_key_name"):
        run(
            _paid_spec(tasks, tmp_path),
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=FakeHarbor(),
            sweeper=no_sweep,
        )
    assert not [e for e in ledger.entries() if e.kind.value == "reservation"]


# --------------------------------------------------------------------------- env allow-list

FAKE_HARBOR = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys
    from pathlib import Path

    here = Path(__file__).resolve().parent
    (here / "harbor-env.json").write_text(json.dumps(dict(os.environ)))
    jobs_dir = Path(sys.argv[sys.argv.index("-o") + 1])
    job = sys.argv[sys.argv.index("--job-name") + 1]
    (jobs_dir / job).mkdir(parents=True, exist_ok=True)
    (jobs_dir / job / "config.json").write_text("{{}}")
    """
)


def test_only_allow_listed_env_file_variables_reach_harbor(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    harbor = bin_dir / "harbor"
    harbor.write_text(FAKE_HARBOR.format(python=sys.executable))
    harbor.chmod(0o755)
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n")
    docker.chmod(0o755)
    secrets = tmp_path / ".env.experiment"
    secrets.write_text(
        "CASCADEBENCH_ANTHROPIC_API_KEY=sk-fix3-key\nCB_EXTRA=extra\nCB_UNUSED=unused-fix3-value\n"
    )
    spec = _paid_spec(tasks, tmp_path, conditions=(PAID,), env_allow=("CB_EXTRA",))
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    launcher = functools.partial(run_job, harbor_bin=harbor, docker=str(docker), poll_s=0.05)
    with pytest.raises(HarborJobAbortedError):  # the fake runs no trial
        run(spec, run_dir=run_dir, settings=settings, ledger=ledger, launcher=launcher)
    env = json.loads((bin_dir / "harbor-env.json").read_text())
    assert env["CASCADEBENCH_ANTHROPIC_API_KEY"] == "sk-fix3-key" and env["CB_EXTRA"] == "extra"
    assert "CB_UNUSED" not in env
    (event,) = [e for e in _events(run_dir) if e["event"] == "env.ignored"]
    assert event["fields"]["names"] == ["CB_UNUSED"]
    assert "unused-fix3-value" not in (run_dir / "events.jsonl").read_text()
    assert ledger.experiment_balance(NAME).reserved == 0  # never started: released


def test_spec_validates_the_allow_list_and_key_names(tasks: list[Path], tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="secrets_env_file"):
        free_spec(tasks, env_allow=("CB_X",))
    with pytest.raises(ValueError, match="may not come from"):
        _paid_spec(tasks, tmp_path, env_allow=("ANTHROPIC_BASE_URL",))
    with pytest.raises(ValueError, match="may not come from"):
        _paid_spec(tasks, tmp_path, env_allow=("MAIN_IMAGE_NAME",))
    with pytest.raises(ValueError, match="may not come from"):
        _paid_spec(
            tasks, tmp_path, conditions=(PAID.model_copy(update={"api_key_name": "DOCKER_HOST"}),)
        )
    with pytest.raises(ValueError, match="at least 1"):
        RunLimits(halt_factor="0.5")


# --------------------------------------------------------------------------- spec hash


def test_spec_hash_is_unchanged_for_specs_written_before_the_new_fields(
    tasks: list[Path],
) -> None:
    spec = free_spec(tasks)
    old = spec.model_dump(mode="json")
    del old["limits"], old["env_allow"], old["retry"]["max_paid_reruns"], old["preregistered"]
    # fields that were added later are not part of an old document (and stay out of the hash)
    del old["routes"]
    for name in ("backoff", "backoff_initial_s", "backoff_factor", "backoff_max_s"):
        del old["retry"][name]
    for condition in old["conditions"]:
        for name in (
            "route",
            "base_url",
            "api_key_value",
            "sampling",
            "model_info",
            "record_terminal_session",
        ):
            del condition[name]
    assert spec_hash(spec) == sha256_bytes(canonical_json(old))
    assert ExperimentSpec.model_validate(old) == spec  # an old spec.json still loads
    assert spec_hash(free_spec(tasks, limits=RunLimits(halt_factor="7"))) == spec_hash(spec)
    assert spec_hash(free_spec(tasks, retry=RetryPolicy(max_paid_reruns=2))) != spec_hash(spec)


# --------------------------------------------------------------------------- halting rule


def test_halting_rule_stops_paid_batches_and_a_raised_factor_continues(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def expensive(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        return ("VALID", {"cost": "1.0", "cost_source": "claude_code_estimate"})

    spec = _paid_spec(
        tasks,
        tmp_path,
        conditions=(PAID,),
        attempts=3,
        limits=RunLimits(halt_factor="2", halt_min_completed=1),
    )
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    fake = FakeHarbor(expensive)
    report = run(
        spec, run_dir=run_dir, settings=settings, ledger=ledger, launcher=fake, sweeper=no_sweep
    )
    assert len(fake.calls) == 1 and report.stopped and not report.complete
    assert report.stop_reason is not None and report.stop_reason.startswith("budget halting rule")
    (halt,) = [e for e in _events(run_dir) if e["event"] == "budget.halted"]
    assert Decimal(halt["fields"]["actual"]) == Decimal("1.0") and Decimal(
        halt["fields"]["expected"]
    ) == Decimal("0.4")
    assert len(list((run_dir / "batches").glob("*.json"))) == 1  # nothing written for a 2nd batch
    # resume() keeps the frozen limits: still halted
    again = resume(run_dir, settings=settings, ledger=ledger, launcher=fake, sweeper=no_sweep)
    assert again.stopped and len(fake.calls) == 1
    # a human raises the factor: same experiment (same hash), the run continues
    raised = spec.model_copy(update={"limits": RunLimits(halt_factor="10", halt_min_completed=1)})
    final = run(
        raised, run_dir=run_dir, settings=settings, ledger=ledger, launcher=fake, sweeper=no_sweep
    )
    assert final.complete and len(fake.calls) == 3
    assert json.loads((run_dir / "spec.json").read_text())["limits"]["halt_factor"] == "10"
    assert any(e["event"] == "spec.limits_changed" for e in _events(run_dir))


def test_halting_rule_waits_for_min_completed(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def expensive(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        return ("VALID", {"cost": "1.0", "cost_source": "claude_code_estimate"})

    spec = _paid_spec(
        tasks, tmp_path, conditions=(PAID,), attempts=3, limits=RunLimits(halt_min_completed=2)
    )
    fake = FakeHarbor(expensive)
    report = run(
        spec,
        run_dir=tmp_path / "run",
        settings=settings,
        ledger=_ledger(tmp_path),
        launcher=fake,
        sweeper=no_sweep,
    )
    assert len(fake.calls) == 2 and report.stopped  # halted once two trials had finished


# --------------------------------------------------------------------------- blocked batches


class Stranger(FakeHarbor):
    """Also writes one trial whose agent entry matches no condition of the batch."""

    def __init__(self, decide_: Any, *, agent: str, model: str | None, **extra: Any) -> None:
        super().__init__(decide_)
        self.stranger = (agent, model, extra)

    def __call__(self, spec: JobSpec, **kwargs: Any) -> JobOutcome:
        outcome = super().__call__(spec, **kwargs)
        if len(self.calls) == 1:
            agent, model, extra = self.stranger
            write_trial(
                spec.job_dir,
                task_path=spec.task_paths[0],
                agent=agent,
                model=model,
                kwargs={},
                status="VALID",
                **extra,
            )
        return outcome


def _blocked_free_run(tmp_path: Path, tasks: list[Path], settings: Settings) -> Path:
    run_dir = tmp_path / "run"
    fake = Stranger(
        lambda *a: "SKIP" if a[3].name == "nop" else "VALID", agent="mystery", model=None
    )
    with pytest.raises(RunnerError, match="blocked"):
        run(
            free_spec(tasks[:1], attempts=1),
            run_dir=run_dir,
            settings=settings,
            launcher=fake,
            sweeper=no_sweep,
        )
    return run_dir


def test_status_shows_the_unattributed_trials_with_their_evidence(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = _blocked_free_run(tmp_path, tasks, settings)
    summary = status(run_dir)
    assert summary.blocked_batches == ("rt-unit-b0001",)
    (trial,) = summary.unattributed_trials
    assert trial["agent"] == "mystery" and trial["status"] == "VALID"
    assert trial["candidates"] == ["alpha/nop/a0"]
    assert any("BLOCKED" in note and "resolve_blocked" in note for note in summary.notes)
    with pytest.raises(RunnerError, match="blocked"):  # every invocation stops again
        resume(run_dir, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)


def test_resolve_blocked_refuses_anything_not_explicitly_decided(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = _blocked_free_run(tmp_path, tasks, settings)
    trial = status(run_dir).unattributed_trials[0]["trial"]
    job = "rt-unit-b0001"
    good = TrialDecision(job, trial, "attribute", unit="alpha/nop/a0", reason="checked by hand")
    with pytest.raises(RunnerError, match="decided_by"):
        resolve_blocked(run_dir, [good], decided_by=" ")
    with pytest.raises(RunnerError, match="reason"):
        resolve_blocked(
            run_dir, [TrialDecision(job, trial, "discard")], decided_by="pytest", settings=settings
        )
    with pytest.raises(RunnerError, match="not unattributed"):
        resolve_blocked(
            run_dir,
            [good, TrialDecision(job, "other__abc", "discard", reason="x")],
            decided_by="pytest",
            settings=settings,
        )
    with pytest.raises(RunnerError, match="already has a trial"):
        resolve_blocked(
            run_dir,
            [TrialDecision(job, trial, "attribute", unit="alpha/oracle/a0", reason="x")],
            decided_by="pytest",
            settings=settings,
        )
    with pytest.raises(RunnerError, match="no batch"):
        resolve_blocked(
            run_dir,
            [TrialDecision("rt-unit-b0002", trial, "discard", reason="x")],
            decided_by="pytest",
            settings=settings,
        )
    assert status(run_dir).blocked_batches == ("rt-unit-b0001",)  # nothing changed


def test_resolve_blocked_attributes_a_trial_by_decision(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = _blocked_free_run(tmp_path, tasks, settings)
    trial = status(run_dir).unattributed_trials[0]["trial"]
    report = resolve_blocked(
        run_dir,
        [
            {
                "job": "rt-unit-b0001",
                "trial": trial,
                "action": "attribute",
                "unit": "alpha/nop/a0",
                "reason": "its lock.json was edited by hand; it is nop's trial",
            }
        ],
        decided_by="pytest (fixture)",
        settings=settings,
    )
    assert report.attributed == {f"rt-unit-b0001/{trial}": "alpha/nop/a0"}
    summary = status(run_dir)
    assert summary.complete and not summary.blocked_batches
    manifest = json.loads((run_dir / "batches" / "rt-unit-b0001.json").read_text())
    assert manifest["state"] == "closed"
    assert manifest["outcome"]["resolution"]["decided_by"] == "pytest (fixture)"
    row = next(r for r in _rows(run_dir) if r["condition"] == "nop")
    assert row["trial"] == trial
    fake = FakeHarbor()
    assert resume(run_dir, settings=settings, launcher=fake, sweeper=no_sweep).complete
    assert fake.calls == []
    assert any(e["event"] == "batch.resolved" for e in _events(run_dir))
    with pytest.raises(RunnerError, match="not blocked"):  # a resolved batch stays resolved
        resolve_blocked(
            run_dir,
            [TrialDecision("rt-unit-b0001", trial, "discard", reason="again")],
            decided_by="pytest",
            settings=settings,
        )


def test_resolve_blocked_discards_a_paid_trial_with_its_cost_booked(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    spec = _paid_spec(tasks, tmp_path)
    fake = Stranger(
        lambda *a: "SKIP" if a[3].name == "claude-code" else "VALID",
        agent="claude-code",
        model="anthropic/some-other-model",
        cost="0.3",
        cost_source="claude_code_estimate",
    )
    with pytest.raises(RunnerError, match="blocked"):
        run(
            spec, run_dir=run_dir, settings=settings, ledger=ledger, launcher=fake, sweeper=no_sweep
        )
    assert ledger.state().outstanding(NAME, "alpha/opus/a0#1") == Decimal("1.25")  # kept open
    (trial,) = [t["trial"] for t in status(run_dir).unattributed_trials]
    decision = TrialDecision(f"{NAME}-b0001", trial, "discard", reason="wrong model; not ours")
    with pytest.raises(RunnerError, match="ledger"):
        resolve_blocked(run_dir, [decision], decided_by="pytest", settings=settings)
    report = resolve_blocked(
        run_dir, [decision], decided_by="pytest", ledger=ledger, settings=settings
    )
    assert report.discarded == {f"{NAME}-b0001/{trial}": "0.3"}
    assert report.released == ("alpha/opus/a0#1",) and report.rerun == ("alpha/opus/a0",)
    (spend,) = [e.body for e in ledger.entries() if e.kind.value == "spend"]
    assert spend.amount == Decimal("0.3") and "~discarded~" in spend.unit
    again = FakeHarbor(lambda *a: ("VALID", {"cost": "0.5", "cost_source": "claude_code_estimate"}))
    final = resume(run_dir, settings=settings, ledger=ledger, launcher=again, sweeper=no_sweep)
    assert final.complete and len(again.calls) == 1
    assert ledger.experiment_balance(NAME).spent == Decimal("0.8")
    assert ledger.experiment_balance(NAME).reserved == 0


# --------------------------------------------------------------------------- lock owner, stop


def test_lock_records_its_owner_and_request_stop_stops_gracefully(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    inside = threading.Event()
    seen: dict[str, Any] = {}

    def waits_for_stop(spec: JobSpec, **kwargs: Any) -> JobOutcome:
        inside.set()
        seen["stopped"] = kwargs["stop_event"].wait(30)  # run_job: exactly one SIGINT here
        spec.job_dir.mkdir(parents=True)
        return outcome_for(spec, exit_code=130, stopped=True)

    reports: list[Any] = []
    worker = threading.Thread(
        target=lambda: reports.append(
            run(
                free_spec(tasks),
                run_dir=run_dir,
                settings=settings,
                launcher=waits_for_stop,
                sweeper=no_sweep,
            )
        )
    )
    worker.start()
    try:
        assert inside.wait(30)
        owner = lock_owner(run_dir)
        assert owner is not None and owner["pid"] == os.getpid() and owner["purpose"] == "run"
        with pytest.raises(RunLockedError, match=f"pid {os.getpid()}"):
            run(free_spec(tasks), run_dir=run_dir, settings=settings, launcher=FakeHarbor())
        request = request_stop(run_dir, reason="test")
        assert request.owner is not None and request.owner["session"] == owner["session"]
    finally:
        worker.join(60)
    (report,) = reports
    assert seen["stopped"] is True
    assert report.stopped and report.stop_reason == "stop requested"
    assert report.session_id == owner["session"]
    assert not (run_dir / "stop.request").exists()
    assert lock_owner(run_dir) is None  # released: the lock file is emptied
    assert any(e["event"] == "run.stop_requested" for e in _events(run_dir))
    final = resume(run_dir, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)
    assert final.complete


def test_a_stale_stop_request_does_not_stop_a_later_run(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    run_dir = tmp_path / "run"
    run(free_spec(tasks), run_dir=run_dir, settings=settings, launcher=FakeHarbor(), max_batches=0)
    request = request_stop(run_dir)
    assert request.owner is None  # nobody was running
    report = run(
        free_spec(tasks),
        run_dir=run_dir,
        settings=settings,
        launcher=FakeHarbor(),
        sweeper=no_sweep,
    )
    assert report.complete and not report.stopped
    assert not (run_dir / "stop.request").exists()


def test_lock_owner_ignores_a_record_left_by_a_dead_process(tmp_path: Path) -> None:
    lock = tmp_path / "runner.lock"
    with run_lock(lock, owner={"session": "s1"}):
        assert lock_owner(tmp_path)["session"] == "s1"  # type: ignore[index]
    assert lock_owner(tmp_path) is None
    lock.write_text(json.dumps({"pid": os.getpid(), "pid_start_ticks": -1, "session": "old"}))
    assert lock_owner(tmp_path) is None  # same pid, other process start: a reused pid
