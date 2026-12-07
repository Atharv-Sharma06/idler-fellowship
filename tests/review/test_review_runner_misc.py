"""Review: one runner per run directory; tasks cannot pull the experiment key from Harbor's env.

FakeHarbor launchers and temporary ledgers only; nothing is paid.
"""

from __future__ import annotations

import contextlib
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any

from runner_fakes import FakeHarbor, make_task, no_sweep

from cascadebench.budget import Ledger, record_authorization
from cascadebench.config import Settings
from cascadebench.harbor import JobSpec
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    RunLockedError,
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


def test_second_invocation_on_the_same_run_directory_is_refused(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    spec = ExperimentSpec(
        name="r1-lock", tasks=tuple(tasks), conditions=(ConditionSpec(id="nop", agent="nop"),)
    )
    run_dir = tmp_path / "run"
    inside = threading.Event()
    release = threading.Event()
    errors: list[BaseException] = []

    def slow(job: JobSpec, **kwargs: Any) -> Any:
        inside.set()
        release.wait(30)
        return FakeHarbor()(job, **kwargs)

    first = threading.Thread(
        target=lambda: run(
            spec, run_dir=run_dir, settings=settings, launcher=slow, sweeper=no_sweep
        )
    )
    first.start()
    try:
        assert inside.wait(30)
        try:
            run(spec, run_dir=run_dir, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)
        except BaseException as exc:
            errors.append(exc)
    finally:
        release.set()
        first.join(60)
    assert len(errors) == 1 and isinstance(errors[0], RunLockedError)
    # and the lock is released afterwards
    report = run(spec, run_dir=run_dir, settings=settings, launcher=FakeHarbor(), sweeper=no_sweep)
    assert report.complete


def test_paid_run_refuses_a_task_that_reads_the_key_from_the_host(
    tmp_path: Path, settings: Settings
) -> None:
    task = make_task(tmp_path / "src", "leaky")
    (task / "environment" / "docker-compose.yaml").write_text(
        "services:\n  main:\n    environment:\n      - LEAK=${CASCADEBENCH_ANTHROPIC_API_KEY}\n"
    )
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    spec = ExperimentSpec(
        name="r1-leak", tasks=(task,), conditions=(PAID,), secrets_env_file=secrets
    )
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("10"), source="review fixture grant", ref="r1")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment="r1-leak",
        limit=Decimal("5"),
        approved_by="pytest",
        instruction="fixture",
    )
    fake = FakeHarbor()
    with contextlib.suppress(Exception):  # any refusal is fine
        run(
            spec,
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=fake,
            sweeper=no_sweep,
        )
    assert fake.calls == [], "a paid batch was launched on a task that interpolates host variables"
