"""Review: two runners that share one ledger authorization must not touch each other's money.

Ledger unit keys are ``<task>/<condition>/a<attempt>#<claim>`` and carry nothing
that identifies the run directory, so two run directories of the same
experiment (the only way to share one authorization) use the same keys.
Settlement decides "already settled" from ``outstanding(key) <= 0`` alone, and
releases whatever reservation is open under the key.

No process is started and nothing is paid: launchers write trial files, and
the ledger is a temporary file with a fixture authorization.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from runner_fakes import no_sweep, outcome_for, write_trial

from cascadebench.budget import Ledger, record_authorization
from cascadebench.config import Settings
from cascadebench.harbor import JobSpec
from cascadebench.runner import ConditionSpec, CostAssumption, ExperimentSpec, run

PAID = ConditionSpec(
    id="opus",
    agent="claude-code",
    model="anthropic/claude-opus-5-5",
    agent_version="2.1.100",
    api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
    cost=CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="review fixture"),
)


def _spec(tasks: list[Path], tmp_path: Path) -> ExperimentSpec:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    return ExperimentSpec(
        name="r1-shared",
        tasks=tuple(tasks[:1]),
        conditions=(PAID,),
        attempts=1,
        secrets_env_file=secrets,
    )


def _ledger(tmp_path: Path) -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("100"), source="review fixture grant", ref="r1")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment="r1-shared",
        limit=Decimal("40"),
        approved_by="pytest",
        instruction="review fixture on a temporary ledger",
    )
    return ledger


def _never(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("runner B must not launch while A holds the unit's reservation")


def test_second_runner_cannot_release_the_first_runners_reservation(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    """Runner A is mid-batch (its trial is spending) when runner B, on another run
    directory of the same experiment, is started and then resumed.

    A's trial costs 0.9 USD; the ledger must end with exactly that spend.
    """
    spec = _spec(tasks, tmp_path)
    ledger = _ledger(tmp_path)
    run_a, run_b = tmp_path / "run-a", tmp_path / "run-b"
    seen: dict[str, Any] = {}

    def launcher_a(job: JobSpec, **_kwargs: Any) -> Any:
        # While A's Harbor job runs: B starts on its own run directory ...
        try:
            run(
                spec,
                run_dir=run_b,
                settings=settings,
                ledger=ledger,
                launcher=_never,
                sweeper=no_sweep,
            )
        except Exception as exc:  # B must refuse; how is what this test does not prescribe
            seen["b_first"] = repr(exc)
        # ... and is resumed (recovery only, no new batch).
        run(
            spec,
            run_dir=run_b,
            settings=settings,
            ledger=ledger,
            launcher=_never,
            sweeper=no_sweep,
            max_batches=0,
        )
        seen["outstanding_after_b"] = ledger.state().outstanding_units("r1-shared")
        # A's trial finishes, having spent 0.9 USD.
        job.job_dir.mkdir(parents=True)
        (job.job_dir / "config.json").write_text("{}")
        for task_path in job.task_paths:
            agent = job.agents[0]
            write_trial(
                job.job_dir,
                task_path=task_path,
                agent=agent.name,
                model=agent.model,
                kwargs=dict(agent.kwargs),
                status="VALID",
                cost="0.9",
                cost_source="claude_code_estimate",
            )
        return outcome_for(job)

    run(
        spec, run_dir=run_a, settings=settings, ledger=ledger, launcher=launcher_a, sweeper=no_sweep
    )

    assert seen["outstanding_after_b"] == {"alpha/opus/a0#1": Decimal("1.25")}, (
        "runner B released runner A's open reservation: " + json.dumps(str(seen))
    )
    assert ledger.experiment_balance("r1-shared").spent == Decimal("0.9")
