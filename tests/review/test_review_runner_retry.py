"""Review: exactly-once results and retry limits across crashes, timeouts and odd trial files.

Launchers write trial files only (``FakeHarbor`` and friends); nothing is
paid and no process is started.  "Crashes" are exceptions injected at a
chosen point of the engine, followed by a fresh invocation, which is what a
SIGKILL followed by ``resume()`` amounts to for the files on disk.
"""

from __future__ import annotations

import contextlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, no_sweep, outcome_for

import cascadebench.runner.engine as engine
from cascadebench.budget import CostSource, Ledger, record_authorization
from cascadebench.checkpoint import UnitState, replay_journal
from cascadebench.config import Settings
from cascadebench.harbor import JobOutcome, JobSpec
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    HarborJobAbortedError,
    RetryPolicy,
    resume,
    run,
)

PAID = ConditionSpec(
    id="opus",
    agent="claude-code",
    model="anthropic/claude-opus-5-5",
    agent_version="2.1.100",
    api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
    cost=CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="review fixture"),
)


def _spec(tasks: list[Path], tmp_path: Path, **extra: Any) -> ExperimentSpec:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    params: dict[str, Any] = {
        "name": "r1-retry",
        "tasks": tuple(tasks[:1]),
        "conditions": (ConditionSpec(id="oracle", agent="oracle"), PAID),
        "attempts": 1,
        "secrets_env_file": secrets,
    }
    params.update(extra)
    return ExperimentSpec(**params)


def _ledger(tmp_path: Path, limit: str = "40") -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("100"), source="review fixture grant", ref="r1")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment="r1-retry",
        limit=Decimal(limit),
        approved_by="pytest",
        instruction="review fixture on a temporary ledger",
    )
    return ledger


class _Crash(Exception):
    """Stands in for SIGKILL of the runner at the injection point."""


def _crash_on_first_close(monkeypatch: pytest.MonkeyPatch) -> None:
    original = engine._close
    fired: list[bool] = []

    def close(paths: Any, manifest: dict[str, Any], state: str, **extra: Any) -> None:
        recovering = "recovered_by" in (extra.get("outcome") or {})
        if state == "closed" and not fired and not recovering:
            fired.append(True)
            raise _Crash("runner killed after reconciling, before closing the batch")
        original(paths, manifest, state, **extra)

    monkeypatch.setattr(engine, "_close", close)


# --------------------------------------------------------------------------- crash windows (sound)


def test_crash_between_reconcile_and_close_books_and_completes_once(
    tmp_path: Path, tasks: list[Path], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def costed(*_args: Any) -> Any:
        return ("VALID", {"cost": "0.7", "cost_source": "claude_code_estimate"})

    spec = _spec(tasks, tmp_path)
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    _crash_on_first_close(monkeypatch)
    with pytest.raises(_Crash):
        run(
            spec,
            run_dir=run_dir,
            settings=settings,
            ledger=ledger,
            launcher=FakeHarbor(costed),
            sweeper=no_sweep,
        )
    monkeypatch.undo()
    again = FakeHarbor(costed)
    report = resume(run_dir, settings=settings, ledger=ledger, launcher=again, sweeper=no_sweep)
    assert report.complete and again.calls == []
    spends = [e.body for e in ledger.entries() if e.kind.value == "spend"]
    assert [(s.unit, s.amount) for s in spends] == [("alpha/opus/a0#1", Decimal("0.7"))]
    assert ledger.experiment_balance("r1-retry").reserved == 0
    done = [
        r
        for r in replay_journal(run_dir / "journal.jsonl").units.values()
        if r.state is UnitState.DONE
    ]
    assert len(done) == 2


def test_retry_limit_survives_a_crash_after_each_failure(
    tmp_path: Path, tasks: list[Path], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INFRA_ERROR every time, max_attempts = 2, the runner dies after every reconcile."""
    spec = _spec(
        tasks,
        tmp_path,
        conditions=(ConditionSpec(id="oracle", agent="oracle"),),
        retry=RetryPolicy(max_attempts=2),
    )
    run_dir = tmp_path / "run"
    launches = 0
    for _ in range(6):
        fake = FakeHarbor(lambda *_: "INFRA_ERROR")
        _crash_on_first_close(monkeypatch)
        with contextlib.suppress(_Crash):
            run(spec, run_dir=run_dir, settings=settings, launcher=fake, sweeper=no_sweep)
        monkeypatch.undo()
        launches += len(fake.calls)
    assert launches == 2
    (record,) = replay_journal(run_dir / "journal.jsonl").units.values()
    assert record.state is UnitState.DONE and record.result["final_failure"] is True


# --------------------------------------------------------------------------- odd cost values


def test_negative_recorded_cost_is_booked_conservatively(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    """A negative ``cost_usd`` is not a cost.  It must neither be booked (the ledger
    refuses it, and the whole reconciliation then dies on every resume) nor give
    money back: book the reservation as for a trial without a cost."""

    def negative(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        if agent.name == "claude-code":
            return ("VALID", {"cost": "-5", "cost_source": "claude_code_estimate"})
        return "VALID"

    ledger = _ledger(tmp_path)
    report = run(
        _spec(tasks, tmp_path),
        run_dir=tmp_path / "run",
        settings=settings,
        ledger=ledger,
        launcher=FakeHarbor(negative),
        sweeper=no_sweep,
    )
    assert report.complete
    (spend,) = [e.body for e in ledger.entries() if e.kind.value == "spend"]
    assert spend.amount == Decimal("1.25") and spend.source is CostSource.ASSUMED_WORST_CASE


# --------------------------------------------------------------------------- R6, R8, R9 (resolved in fix3)


class _TimedOutNothingStarted:
    """Every batch hits batch_timeout_s before Harbor created any trial directory."""

    def __init__(self, guard: int) -> None:
        self.calls = 0
        self.guard = guard

    def __call__(self, spec: JobSpec, **_kwargs: Any) -> JobOutcome:
        self.calls += 1
        if self.calls > self.guard:
            raise RuntimeError(f"guard: the runner relaunched {self.guard} times without progress")
        spec.job_dir.mkdir(parents=True)
        outcome = outcome_for(spec, exit_code=130, stopped=True)
        return JobOutcome(**{**outcome.__dict__, "timed_out": True})


def test_batch_timeout_before_any_trial_does_not_loop(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    spec = _spec(
        tasks,
        tmp_path,
        conditions=(ConditionSpec(id="oracle", agent="oracle"),),
        batch_timeout_s=1.0,
    )
    launcher = _TimedOutNothingStarted(guard=20)
    with pytest.raises(HarborJobAbortedError):
        run(spec, run_dir=tmp_path / "run", settings=settings, launcher=launcher, sweeper=no_sweep)


def test_paid_unit_cancelled_by_batch_timeout_is_not_paid_more_than_max_attempts(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def always_cancelled(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        return "CANCELLED" if agent.name == "claude-code" else "VALID"

    class TimedOut(FakeHarbor):
        def __call__(self, spec: JobSpec, **kwargs: Any) -> JobOutcome:
            outcome = super().__call__(spec, **kwargs)
            return JobOutcome(
                **{**outcome.__dict__, "stopped": True, "timed_out": True, "exit_code": 130}
            )

    ledger = _ledger(tmp_path, limit="40")
    fake = TimedOut(always_cancelled)
    run(
        _spec(tasks, tmp_path, batch_timeout_s=60.0),
        run_dir=tmp_path / "run",
        settings=settings,
        ledger=ledger,
        launcher=fake,
        sweeper=no_sweep,
    )
    paid_launches = sum(1 for call in fake.calls if call.paid)
    spent = ledger.experiment_balance("r1-retry").spent
    assert paid_launches <= RetryPolicy().max_attempts, (
        f"{paid_launches} paid launches of one unit, {spent} USD booked"
    )


def test_cost_of_a_duplicate_trial_is_booked(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    class Twice(FakeHarbor):
        def __call__(self, spec: JobSpec, **kwargs: Any) -> JobOutcome:
            outcome = super().__call__(spec, **kwargs)
            super_decide = self.decide
            self.decide = lambda *a: super_decide(*a) if a[3].name == "claude-code" else "SKIP"
            self.calls.pop()
            spec_dir = spec.job_dir
            spec_dir.rename(spec_dir.with_name(spec_dir.name + ".first"))
            super().__call__(spec, **kwargs)
            for child in spec_dir.with_name(spec_dir.name + ".first").iterdir():
                if child.is_dir():
                    child.rename(spec_dir / child.name)
            self.decide = super_decide
            return outcome

    def costed(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        if agent.name == "claude-code":
            return ("VALID", {"cost": "0.5", "cost_source": "claude_code_estimate"})
        return "VALID"

    ledger = _ledger(tmp_path)
    run(
        _spec(tasks, tmp_path),
        run_dir=tmp_path / "run",
        settings=settings,
        ledger=ledger,
        launcher=Twice(costed),
        sweeper=no_sweep,
    )
    events = [
        json.loads(line) for line in (tmp_path / "run" / "events.jsonl").read_text().splitlines()
    ]
    assert any(
        e.get("event") == "reconcile.duplicate" or e.get("type") == "reconcile.duplicate"
        for e in events
    )
    assert ledger.experiment_balance("r1-retry").spent == Decimal("1.0")
