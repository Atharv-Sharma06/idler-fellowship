"""Review: a trial must be attributed to exactly the right unit, and never paid twice.

Attack surface: ``cascadebench.runner.reconcile.attribute_trials`` and what
``reconcile_batch`` / the engine do with a trial they cannot attribute.

Everything here uses ``FakeHarbor``-style launchers that write trial files;
no process is started and nothing is paid.  Ledgers are temporary files under
pytest's ``tmp_path``; the authorization recorded on them is a test fixture,
never a user approval.
"""

from __future__ import annotations

import contextlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, no_sweep, outcome_for, write_trial

from cascadebench.budget import Ledger, record_authorization
from cascadebench.checkpoint import UnitState, replay_journal
from cascadebench.config import Settings
from cascadebench.harbor import JobSpec
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    RunnerError,
    resume,
    run,
)
from cascadebench.runner.reconcile import attribute_trials

MODEL = "anthropic/claude-opus-5-5"
COST = CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="review fixture")


def _paid(cid: str, **extra: Any) -> ConditionSpec:
    params: dict[str, Any] = {
        "id": cid,
        "agent": "claude-code",
        "model": MODEL,
        "agent_version": "2.1.100",
        "api_key_name": "CASCADEBENCH_ANTHROPIC_API_KEY",
        "cost": COST,
    }
    params.update(extra)
    return ConditionSpec(**params)


def _spec(
    tasks: list[Path], tmp_path: Path, *conditions: ConditionSpec, **extra: Any
) -> ExperimentSpec:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    params: dict[str, Any] = {
        "name": "r1-attr",
        "tasks": tuple(tasks),
        "conditions": conditions,
        "attempts": 1,
        "secrets_env_file": secrets,
    }
    params.update(extra)
    return ExperimentSpec(**params)


def _ledger(tmp_path: Path, experiment: str = "r1-attr", limit: str = "40") -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("100"), source="review fixture grant", ref="r1")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment=experiment,
        limit=Decimal(limit),
        approved_by="pytest",
        instruction="review fixture on a temporary ledger",
    )
    return ledger


def _with_cost(*_args: Any) -> Any:
    return ("VALID", {"cost": "0.5", "cost_source": "claude_code_estimate"})


# --------------------------------------------------------------------------- unit level


def _manifest(task_path: Path, agents: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "job_name": "r1-attr-b0001",
        "tasks": [{"digest": "d" * 64, "path": str(task_path), "harbor_digest": None}],
        "agents": agents,
        "units": [
            {"unit_id": f"u-{cid}", "task": "d" * 64, "condition": cid, "attempt": 0}
            for cid in agents
        ],
    }


def test_kwargs_superset_condition_is_attributed_to_itself(tmp_path: Path) -> None:
    """Two conditions share agent and model; one has an extra kwarg.

    The trial of the condition with MORE kwargs also satisfies the "every kwarg
    of the other condition is recorded" test, so it must be matched exactly,
    not left unattributed (or, worse, given to the other condition).
    """
    task = tmp_path / "task"
    task.mkdir()
    agents = {
        "base": {"name": "claude-code", "model": MODEL, "kwargs": {"version": "2.1.100"}},
        "high": {
            "name": "claude-code",
            "model": MODEL,
            "kwargs": {"reasoning_effort": "high", "version": "2.1.100"},
        },
    }
    job = tmp_path / "job"
    for kwargs in ({"version": "2.1.100"}, {"reasoning_effort": "high", "version": "2.1.100"}):
        write_trial(
            job, task_path=task, agent="claude-code", model=MODEL, kwargs=kwargs, status="VALID"
        )
    from cascadebench.harbor import load_trials

    assigned, unattributed = attribute_trials(_manifest(task, agents), load_trials(job))
    assert [t.trial_name for t in unattributed] == []
    assert {
        unit: [t.agent_kwargs.get("reasoning_effort") for t in trials]
        for unit, trials in assigned.items()
    } == {
        "u-base": [None],
        "u-high": ["high"],
    }


# --------------------------------------------------------------------------- end to end, paid


def test_effort_vs_default_design_runs_and_books_every_dollar(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    """A paired design "default effort" vs "high effort" of the same model.

    Every trial records a cost of 0.5 USD, so the ledger must end with
    4 x 0.5 = 2.0 USD spent and every unit must have its accepted result.
    """
    spec = _spec(tasks, tmp_path, _paid("default"), _paid("high", effort="high"))
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    # Whatever the runner did, the money must be booked (inspected below).
    with contextlib.suppress(RunnerError):
        run(
            spec,
            run_dir=run_dir,
            settings=settings,
            ledger=ledger,
            launcher=FakeHarbor(_with_cost),
            sweeper=no_sweep,
        )
    spent = ledger.experiment_balance("r1-attr").spent
    assert spent == Decimal("2.0"), f"ledger books {spent} USD for trials that cost 2.0 USD"
    state = replay_journal(run_dir / "journal.jsonl")
    assert all(r.state is UnitState.DONE for r in state.units.values())


class _WrongModelHarbor:
    """Writes every trial; trials of condition ``odd`` record a model the runner did not send.

    That makes them unattributable (as a renamed model, a Harbor upgrade, or a
    hand-edited lock file would).  Each trial records a cost of 0.5 USD.
    """

    def __init__(self, odd_kwarg: str) -> None:
        self.odd_kwarg = odd_kwarg
        self.calls: list[JobSpec] = []

    def __call__(self, spec: JobSpec, **_kwargs: Any) -> Any:
        self.calls.append(spec)
        spec.job_dir.mkdir(parents=True)
        (spec.job_dir / "config.json").write_text("{}")
        for task_path in spec.task_paths:
            for agent in spec.agents:
                model = agent.model
                if self.odd_kwarg in agent.kwargs:
                    model = "claude-opus-5-5"  # provider prefix dropped
                write_trial(
                    spec.job_dir,
                    task_path=task_path,
                    agent=agent.name,
                    model=model,
                    kwargs=dict(agent.kwargs),
                    status="VALID",
                    cost="0.5",
                    cost_source="claude_code_estimate",
                )
        return outcome_for(spec)


def test_unattributed_trial_is_neither_released_nor_rerun(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    """docs/RUNNER.md 4: "A trial that cannot be attributed stops the run
    (nothing is re-run or paid twice on a guess)".

    The run must stop, the spend of the unattributed trials must stay covered
    (not released as "never started"), and a resume must not launch the
    affected units again.
    """
    spec = _spec(tasks[:1], tmp_path, _paid("default"), _paid("odd", kwargs={"max_turns": "7"}))
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    first = _WrongModelHarbor("max_turns")
    with pytest.raises(RunnerError, match="could not be attributed"):
        run(
            spec,
            run_dir=run_dir,
            settings=settings,
            ledger=ledger,
            launcher=first,
            sweeper=no_sweep,
        )
    releases = [
        unit
        for entry in ledger.entries()
        if entry.kind.value == "release" and entry.body.reason == "trial never started"
        for unit in entry.body.units
    ]
    assert releases == [], f"reservation of an unattributed (spent) trial released: {releases}"

    second = FakeHarbor(_with_cost)
    with pytest.raises(RunnerError):
        resume(run_dir, settings=settings, ledger=ledger, launcher=second, sweeper=no_sweep)
    assert second.calls == [], "resume re-ran (and paid again for) a unit whose trial exists"


def test_unattributed_batch_manifest_is_not_closed(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    """The batch with unattributable trials stays open so every later invocation stops too."""
    spec = _spec(tasks[:1], tmp_path, _paid("default"), _paid("odd", kwargs={"max_turns": "7"}))
    ledger = _ledger(tmp_path)
    run_dir = tmp_path / "run"
    with pytest.raises(RunnerError):
        run(
            spec,
            run_dir=run_dir,
            settings=settings,
            ledger=ledger,
            launcher=_WrongModelHarbor("max_turns"),
            sweeper=no_sweep,
        )
    manifest = json.loads((run_dir / "batches" / "r1-attr-b0001.json").read_text())
    assert manifest["state"] != "closed"
