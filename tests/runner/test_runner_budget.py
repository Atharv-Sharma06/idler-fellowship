"""The paid path is fail-closed: the budget gate, per-trial caps, settlement.

No test here launches a paid agent: the launcher is always ``FakeHarbor``,
which writes trial files and starts no process.  Every ledger is a temporary
file under pytest's ``tmp_path``; authorizations are recorded only on those
(as the budget package's own tests do), never on a project ledger.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, no_sweep

from cascadebench.budget import CostSource, Ledger, SpendNotAuthorized, record_authorization
from cascadebench.checkpoint import UnitState, replay_journal
from cascadebench.config import Settings
from cascadebench.harbor import FORCED_EMPTY_AGENT_ENV, JobSpec, harbor_config
from cascadebench.runner import ConditionSpec, CostAssumption, ExperimentSpec, plan, run

PAID = ConditionSpec(
    id="opus",
    agent="claude-code",
    model="anthropic/claude-opus-5-5",
    agent_version="2.1.100",
    effort="high",
    api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
    cost=CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="stated for the test"),
)


def _spec(
    tasks: list[Path], tmp_path: Path, *conditions: ConditionSpec, **extra: Any
) -> ExperimentSpec:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    params: dict[str, Any] = {
        "name": "rt-paid",
        "tasks": tuple(tasks),
        "conditions": conditions or (ConditionSpec(id="oracle", agent="oracle"), PAID),
        "attempts": 1,
        "secrets_env_file": secrets,
    }
    params.update(extra)
    return ExperimentSpec(**params)


def _ledger(tmp_path: Path, *, authorize: Decimal | None) -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("50"), source="test grant", ref="tmp")
    if authorize is not None:
        # A temporary ledger only; this is the test's own fixture, not a user approval.
        record_authorization(
            ledger,
            experiment="rt-paid",
            limit=authorize,
            approved_by="pytest",
            instruction="test fixture on a temporary ledger",
        )
    return ledger


def _never_called(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("the launcher must not be called when the gate refuses")


def test_refused_without_a_ledger(tmp_path: Path, tasks: list[Path], settings: Settings) -> None:
    run_dir = tmp_path / "run"
    with pytest.raises(SpendNotAuthorized, match="no budget ledger"):
        run(
            _spec(tasks, tmp_path),
            run_dir=run_dir,
            settings=settings,
            launcher=_never_called,
            sweeper=no_sweep,
        )
    state = replay_journal(run_dir / "journal.jsonl")
    assert all(record.state is UnitState.PENDING for record in state.units.values())
    manifest = json.loads((run_dir / "batches" / "rt-paid-b0001.json").read_text())
    assert manifest["state"] == "refused"
    assert not (run_dir / "jobs").exists()


def test_refused_without_an_authorization(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ledger = _ledger(tmp_path, authorize=None)
    before = len(ledger.entries())
    with pytest.raises(SpendNotAuthorized):
        run(
            _spec(tasks, tmp_path),
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=_never_called,
            sweeper=no_sweep,
        )
    assert len(ledger.entries()) == before  # nothing reserved


def test_refused_when_the_authorization_is_too_small(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ledger = _ledger(tmp_path, authorize=Decimal("1.00"))  # two paid units need 2.50
    with pytest.raises(SpendNotAuthorized):
        run(
            _spec(tasks, tmp_path),
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=_never_called,
            sweeper=no_sweep,
        )


def test_refused_without_a_cost_estimate(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    no_cost = PAID.model_copy(update={"cost": None})
    ledger = _ledger(tmp_path, authorize=Decimal("20"))
    with pytest.raises(SpendNotAuthorized, match="no cost estimate"):
        run(
            _spec(tasks, tmp_path, ConditionSpec(id="oracle", agent="oracle"), no_cost),
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=_never_called,
            sweeper=no_sweep,
        )


def test_dry_run_shows_cost_and_refusal_without_writing(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    lines: list[str] = []
    run_dir = tmp_path / "run"
    ledger = _ledger(tmp_path, authorize=None)
    run(
        _spec(tasks, tmp_path),
        run_dir=run_dir,
        settings=settings,
        dry_run=True,
        echo=lines.append,
        ledger=ledger,
    )
    text = "\n".join(lines)
    assert "PAID" in text
    assert "opus: 2 trial(s) x expected 0.4 / upper 1.25 USD = 0.8 / 2.50 USD" in text
    assert "ASSUMPTION" in text
    assert "WOULD REFUSE" in text
    assert "total upper (to be reserved): 2.50 USD" in text
    assert not run_dir.exists()
    authorized = _ledger(tmp_path / "other", authorize=Decimal("20"))
    planned = plan(_spec(tasks, tmp_path), settings=settings, run_dir=run_dir, ledger=authorized)
    assert planned.gate.startswith("would pass")
    assert planned.upper_total == Decimal("2.50")


def test_authorized_run_caps_each_trial_and_settles_exactly(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    def decide(call: int, spec: JobSpec, task: Path, agent: Any) -> Any:
        if agent.name != "claude-code":
            return "VALID"
        if task.name == "alpha":
            return (
                "VALID",
                {
                    "cost": "0.123456789012345678901",
                    "cost_source": "claude_code_estimate",
                    "reward": 1.0,
                },
            )
        if call == 0:
            return "SKIP"  # never started: its reservation is released and it runs again
        return ("GRADED_ERROR", {"reward": 0.0})  # no cost recorded: booked at the reserved amount

    ledger = _ledger(tmp_path, authorize=Decimal("20"))
    fake = FakeHarbor(decide)
    run_dir = tmp_path / "run"
    report = run(
        _spec(tasks, tmp_path),
        run_dir=run_dir,
        settings=settings,
        ledger=ledger,
        launcher=fake,
        sweeper=no_sweep,
    )
    assert report.complete
    first = fake.calls[0]
    assert fake.kwargs[0]["allow_paid"] is True
    paid_agent = next(agent for agent in first.agents if agent.name == "claude-code")
    assert paid_agent.kwargs["max_budget_usd"] == "1.25"  # permit.cap_for(unit)
    assert paid_agent.kwargs["version"] == "2.1.100"
    assert paid_agent.kwargs["reasoning_effort"] == "high"
    assert paid_agent.api_key_name == "CASCADEBENCH_ANTHROPIC_API_KEY"
    assert first.env_file == tmp_path / ".env.experiment"
    entry = next(a for a in harbor_config(first)["agents"] if a["name"] == "claude-code")
    assert entry["env"] == dict.fromkeys(FORCED_EMPTY_AGENT_ENV, "")

    spends = [e.body for e in ledger.entries() if e.kind.value == "spend"]
    by_unit = {s.unit: s for s in spends}
    alpha = next(s for unit, s in by_unit.items() if unit.startswith("alpha/opus/a0#"))
    assert alpha.amount == Decimal("0.123456789012345678901")  # exact, never a float
    assert alpha.source is CostSource.CLAUDE_CODE_ESTIMATE
    beta = next(s for unit, s in by_unit.items() if unit.startswith("beta/opus/a0#"))
    assert beta.amount == Decimal("1.25") and beta.source is CostSource.ASSUMED_WORST_CASE
    releases = [e.body for e in ledger.entries() if e.kind.value == "release"]
    released_units = {unit for r in releases for unit in r.units}
    assert "beta/opus/a0#1" in released_units  # the trial that never started
    state = ledger.state()
    for unit in ("alpha/opus/a0#1", "beta/opus/a0#1", "beta/opus/a0#2"):
        assert state.outstanding("rt-paid", unit) == 0
    rows = [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]
    alpha_row = next(r for r in rows if r["task_id"] == "alpha" and r["condition"] == "opus")
    assert alpha_row["cost_usd"] == "0.123456789012345678901"


def test_mixed_batch_is_refused_as_a_whole(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    """Blocks stay together: the free condition of a refused block does not run alone."""
    called: list[Any] = []
    with pytest.raises(SpendNotAuthorized):
        run(
            _spec(tasks, tmp_path),
            run_dir=tmp_path / "run",
            settings=settings,
            launcher=called.append,
            sweeper=no_sweep,
        )
    assert called == []
