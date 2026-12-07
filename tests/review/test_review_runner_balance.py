"""Review: paired-design balance (blocks = all conditions of one task at one attempt).

FakeHarbor launchers and temporary ledgers only; nothing is paid.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, no_sweep

from cascadebench.budget import (
    AdmissionPolicy,
    CostModel,
    EstimateBasis,
    GroupEstimate,
    Ledger,
    SpendNotAuthorized,
    WorkUnit,
    admit_blocks,
    group_into_blocks,
    record_authorization,
)
from cascadebench.config import Settings
from cascadebench.harbor import JobSpec
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    plan_batches,
    run,
    status,
)
from cascadebench.runner.planning import make_units
from cascadebench.runner.snapshot import TaskSnapshot

PAID = ConditionSpec(
    id="opus",
    agent="claude-code",
    model="anthropic/claude-opus-5-5",
    agent_version="2.1.100",
    api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
    cost=CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="review fixture"),
)


def _snap(name: str) -> TaskSnapshot:
    return TaskSnapshot(
        source=Path("/x") / name,
        dir_name=name,
        task_name=name,
        digest=name * 8,
        path=Path("/s") / name,
    )


def test_batches_never_split_a_block() -> None:
    units = make_units("e", [_snap(n) for n in "abcde"], ["c1", "c2", "c3"], 3)
    for size in (1, 2, 4, 7):
        for batch in plan_batches(units, batch_size=size):
            assert {u.condition for u in batch.units} == {"c1", "c2", "c3"}
            assert len(batch.units) == 3 * len(batch.tasks)


def test_partially_done_rows_are_batched_with_their_own_condition_set_only() -> None:
    units = make_units("e", [_snap(n) for n in "ab"], ["c1", "c2"], 1)
    runnable = [u for u in units if not (u.task.dir_name == "a" and u.condition == "c1")]
    batches = plan_batches(runnable, batch_size=8)
    assert [(tuple(t.dir_name for t in b.tasks), b.conditions) for b in batches] == [
        (("a",), ("c2",)),
        (("b",), ("c1", "c2")),
    ]


def test_admission_is_whole_blocks_only() -> None:
    est = GroupEstimate(
        group="g",
        basis=EstimateBasis.PILOT,
        label="p",
        expected=Decimal("1"),
        upper=Decimal("1"),
        n_observations=3,
    )
    model = CostModel({"g": est})
    units = [
        WorkUnit(unit_id=f"{t}{c}", task=t, attempt=0, condition=c, group="g")
        for t in "abc"
        for c in "xy"
    ]
    blocks = group_into_blocks(units)
    for policy in AdmissionPolicy:
        plan = admit_blocks(
            blocks, model, cap=Decimal("5"), safety_margin=Decimal("0"), policy=policy
        )
        admitted = set(plan.reservations)
        for block in blocks:
            ids = set(block.unit_ids)
            assert ids <= admitted or not ids & admitted


def test_a_half_done_block_is_reported(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    spec = ExperimentSpec(
        name="r1-bal",
        tasks=tuple(tasks[:1]),
        conditions=(ConditionSpec(id="oracle", agent="oracle"), PAID),
        attempts=1,
        secrets_env_file=secrets,
    )
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("10"), source="review fixture grant", ref="r1")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment="r1-bal",
        limit=Decimal("2.0"),
        approved_by="pytest",
        instruction="fixture",
    )

    def decide(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        if agent.name == "claude-code":
            return ("INFRA_ERROR", {"cost": "1.0", "cost_source": "claude_code_estimate"})
        return "VALID"

    run_dir = tmp_path / "run"
    with pytest.raises(SpendNotAuthorized):
        run(
            spec,
            run_dir=run_dir,
            settings=settings,
            ledger=ledger,
            launcher=FakeHarbor(decide),
            sweeper=no_sweep,
        )
    rows = [json.loads(line) for line in (run_dir / "results.jsonl").read_text().splitlines()]
    assert [r["condition"] for r in rows] == ["oracle"]  # the paired opus unit has no row
    report = status(run_dir)
    assert any("alpha" in note and "opus" in note for note in report.notes), report.notes
