"""Review: every path that could launch a non-free agent goes through the budget gate.

Checked: agent names that differ from ``oracle``/``nop`` only in case or
white space, free agents carrying a model or kwargs, ``extra_agents``, direct
``run_job`` use, a corrupted ledger, a zero estimate, a revocation between the
gate and the launch.  No real Harbor and no paid agent is ever started: the
launchers are fakes (Python callables or a fake ``harbor`` script).
"""

from __future__ import annotations

import contextlib
import json
import sys
import textwrap
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from runner_fakes import FakeHarbor, no_sweep

import cascadebench.runner.engine as engine
from cascadebench.budget import (
    CostModel,
    EstimateBasis,
    EstimateError,
    GroupEstimate,
    Ledger,
    LedgerCorruptError,
    SpendNotAuthorized,
    record_authorization,
    revoke_authorization,
)
from cascadebench.config import Settings
from cascadebench.harbor import AgentSpec, JobSpec, JobSpecError, PaidJobRefusedError, run_job
from cascadebench.runner import ConditionSpec, CostAssumption, ExperimentSpec, SpecError, run

REPO = Path(__file__).resolve().parents[2]
SMOKE_TASK = REPO / "tasks" / "smoke" / "hello-smoke"
PAID = ConditionSpec(
    id="opus",
    agent="claude-code",
    model="anthropic/claude-opus-5-5",
    agent_version="2.1.100",
    api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
    cost=CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="review fixture"),
)

FAKE_HARBOR = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys
    from pathlib import Path

    here = Path(__file__).resolve().parent
    (here / "launched.json").write_text(json.dumps({{"argv": sys.argv, "env": dict(os.environ)}}))
    jobs_dir = Path(sys.argv[sys.argv.index("-o") + 1])
    job = sys.argv[sys.argv.index("--job-name") + 1]
    (jobs_dir / job).mkdir(parents=True, exist_ok=True)
    """
)


def _fake_harbor(root: Path) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    harbor = root / "harbor"
    harbor.write_text(FAKE_HARBOR.format(python=sys.executable))
    harbor.chmod(0o755)
    docker = root / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n")
    docker.chmod(0o755)
    return harbor, docker


def _secrets(tmp_path: Path) -> Path:
    path = tmp_path / ".env.experiment"
    path.write_text("CASCADEBENCH_ANTHROPIC_API_KEY=sk-never-used\n")
    return path


def _spec(tasks: list[Path], tmp_path: Path, **extra: Any) -> ExperimentSpec:
    params: dict[str, Any] = {
        "name": "r1-paths",
        "tasks": tuple(tasks[:1]),
        "conditions": (ConditionSpec(id="oracle", agent="oracle"), PAID),
        "attempts": 1,
        "secrets_env_file": _secrets(tmp_path),
    }
    params.update(extra)
    return ExperimentSpec(**params)


def _ledger(tmp_path: Path, limit: str = "40") -> Ledger:
    ledger = Ledger(tmp_path / "ledger" / "ledger.jsonl")
    ledger.grant(amount=Decimal("100"), source="review fixture grant", ref="r1")
    # Temporary ledger owned by this test: a fixture, not a user approval.
    record_authorization(
        ledger,
        experiment="r1-paths",
        limit=Decimal(limit),
        approved_by="pytest",
        instruction="review fixture on a temporary ledger",
    )
    return ledger


def _never(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("nothing may be launched")


# --------------------------------------------------------------------------- free or paid? (sound)


@pytest.mark.parametrize(
    "name", ["Oracle", "NOP", "oracle ", " nop", "oracle\t", "nop:Agent", "oracle-x"]
)
def test_near_free_names_are_paid_and_need_everything_a_paid_agent_needs(name: str) -> None:
    with pytest.raises(ValueError, match="must set model"):
        ConditionSpec(id="c", agent=name)
    with pytest.raises(JobSpecError):
        JobSpec(
            task_paths=(SMOKE_TASK,),
            agent=name,
            job_name="r1-x",
            jobs_dir=Path("/nonexistent"),
            n_concurrent=1,
        )
    assert AgentSpec(name=name, api_key_name="K").paid


def test_free_agent_with_model_and_kwargs_gets_no_secrets(tmp_path: Path) -> None:
    harbor, docker = _fake_harbor(tmp_path / "bin")
    spec = JobSpec(
        task_paths=(SMOKE_TASK,),
        agent="oracle",
        model="anthropic/claude-opus-5-5",
        agent_kwargs={"max_turns": "3"},
        job_name="r1-free",
        jobs_dir=tmp_path / "jobs",
        n_concurrent=1,
        env_file=_secrets(tmp_path),
    )
    assert not spec.paid
    run_job(spec, tmp_dir=tmp_path / "tmp", harbor_bin=harbor, docker=str(docker), poll_s=0.05)
    launched = json.loads((tmp_path / "bin" / "launched.json").read_text())
    assert "CASCADEBENCH_ANTHROPIC_API_KEY" not in launched["env"]


def test_a_paid_extra_agent_makes_the_whole_job_paid(tmp_path: Path) -> None:
    harbor, docker = _fake_harbor(tmp_path / "bin")
    spec = JobSpec(
        task_paths=(SMOKE_TASK,),
        agent="oracle",
        job_name="r1-extra",
        jobs_dir=tmp_path / "jobs",
        n_concurrent=1,
        env_file=_secrets(tmp_path),
        extra_agents=(
            AgentSpec(name="claude-code", model="m", api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY"),
        ),
    )
    with pytest.raises(PaidJobRefusedError):
        run_job(spec, tmp_dir=tmp_path / "tmp", harbor_bin=harbor, docker=str(docker))
    assert not (tmp_path / "bin" / "launched.json").exists()


def test_run_job_does_not_launch_a_paid_job_without_a_reservation(tmp_path: Path) -> None:
    harbor, docker = _fake_harbor(tmp_path / "bin")
    spec = JobSpec(
        task_paths=(SMOKE_TASK,),
        agent="claude-code",
        model="anthropic/claude-opus-5-5",
        api_key_name="CASCADEBENCH_ANTHROPIC_API_KEY",
        job_name="r1-direct",
        jobs_dir=tmp_path / "jobs",
        n_concurrent=1,
        env_file=_secrets(tmp_path),
    )
    with contextlib.suppress(Exception):
        run_job(
            spec,
            tmp_dir=tmp_path / "tmp",
            harbor_bin=harbor,
            docker=str(docker),
            allow_paid=True,
            poll_s=0.05,
        )
    assert not (tmp_path / "bin" / "launched.json").exists(), (
        "a paid job was launched with no budget check"
    )


# --------------------------------------------------------------------------- the runner's gate


def test_corrupted_ledger_refuses_the_batch(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ledger = _ledger(tmp_path)
    lines = ledger.path.read_bytes().splitlines(keepends=True)
    ledger.path.write_bytes(lines[0] + lines[1].replace(b'"40"', b'"400"'))
    run_dir = tmp_path / "run"
    with pytest.raises(Exception, match="ledger"):
        run(
            _spec(tasks, tmp_path),
            run_dir=run_dir,
            settings=settings,
            ledger=ledger,
            launcher=_never,
            sweeper=no_sweep,
        )
    manifest = json.loads((run_dir / "batches" / "r1-paths-b0001.json").read_text())
    assert manifest["state"] == "refused"


def test_deleted_ledger_with_its_anchor_left_refuses(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    ledger = _ledger(tmp_path)
    ledger.path.unlink()
    with pytest.raises(LedgerCorruptError, match=r"truncat|removed"):
        run(
            _spec(tasks, tmp_path),
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=_never,
            sweeper=no_sweep,
        )


def test_zero_estimate_refuses_the_batch_cleanly(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    zero = GroupEstimate(
        group="opus",
        basis=EstimateBasis.PILOT,
        label="pilot: all trials cost nothing",
        expected=Decimal("0"),
        upper=Decimal("0"),
        n_observations=3,
    )
    run_dir = tmp_path / "run"
    with pytest.raises(Exception, match="positive"):
        run(
            _spec(tasks, tmp_path),
            run_dir=run_dir,
            settings=settings,
            ledger=_ledger(tmp_path),
            cost_model=CostModel({"opus": zero}),
            launcher=_never,
            sweeper=no_sweep,
        )
    manifest = json.loads((run_dir / "batches" / "r1-paths-b0001.json").read_text())
    assert manifest["state"] == "refused"


def test_revocation_between_gate_and_launch_stops_the_launch(
    tmp_path: Path, tasks: list[Path], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _ledger(tmp_path)
    original = engine.require_authorization

    def gate_then_revoke(*args: Any, **kwargs: Any) -> Any:
        permit = original(*args, **kwargs)
        revoke_authorization(ledger, experiment="r1-paths", revoked_by="pytest", reason="review")
        return permit

    monkeypatch.setattr(engine, "require_authorization", gate_then_revoke)
    with pytest.raises(SpendNotAuthorized):
        run(
            _spec(tasks, tmp_path),
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=_never,
            sweeper=no_sweep,
        )
    balance = ledger.experiment_balance("r1-paths")
    assert balance.reserved == 0 and balance.spent == 0


def test_retry_batch_goes_through_the_gate_again(
    tmp_path: Path, tasks: list[Path], settings: Settings
) -> None:
    """An INFRA_ERROR retry is a new reservation; with the authorization used up it is refused."""

    def decide(_call: int, _spec: JobSpec, _task: Path, agent: Any) -> Any:
        if agent.name == "claude-code":
            return ("INFRA_ERROR", {"cost": "1.0", "cost_source": "claude_code_estimate"})
        return "VALID"

    ledger = _ledger(tmp_path, limit="2.0")  # first reservation 1.25, then 1.0 spent: 1.0 left
    fake = FakeHarbor(decide)
    with pytest.raises(SpendNotAuthorized):
        run(
            _spec(tasks, tmp_path),
            run_dir=tmp_path / "run",
            settings=settings,
            ledger=ledger,
            launcher=fake,
            sweeper=no_sweep,
        )
    assert len(fake.calls) == 1
    assert ledger.experiment_balance("r1-paths").spent == Decimal("1.0")


def test_float_costs_are_refused_everywhere() -> None:
    with pytest.raises(ValueError):
        CostAssumption(expected_usd=0.4, upper_usd="1", assumption="x")  # type: ignore[arg-type]
    with pytest.raises(EstimateError):
        GroupEstimate(
            group="g",
            basis=EstimateBasis.PILOT,
            label="l",
            expected=0.1,
            upper=Decimal(1),
            n_observations=1,
        )  # type: ignore[arg-type]
    with pytest.raises(SpecError):
        from cascadebench.runner import spec_from_mapping

        spec_from_mapping(
            {
                "name": "x",
                "tasks": [str(SMOKE_TASK)],
                "secrets_env_file": "/x",
                "conditions": [
                    {
                        "id": "c",
                        "agent": "claude-code",
                        "model": "m",
                        "agent_version": "1",
                        "api_key_name": "K",
                        "cost": {"expected_usd": 0.4, "upper_usd": 1.0, "assumption": "x"},
                    }
                ],
            },
            base_dir=Path("/"),
        )


def test_environment_is_not_inherited_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run_job's default parent_env is os.environ: only the base names may pass."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "developer")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "developer")
    harbor, docker = _fake_harbor(tmp_path / "bin")
    spec = JobSpec(
        task_paths=(SMOKE_TASK,),
        agent="nop",
        job_name="r1-envdef",
        jobs_dir=tmp_path / "jobs",
        n_concurrent=1,
    )
    run_job(spec, tmp_dir=tmp_path / "tmp", harbor_bin=harbor, docker=str(docker), poll_s=0.05)
    env = json.loads((tmp_path / "bin" / "launched.json").read_text())["env"]
    assert "ANTHROPIC_API_KEY" not in env and "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["TMPDIR"] == str((tmp_path / "tmp").absolute())
