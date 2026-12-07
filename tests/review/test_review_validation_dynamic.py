"""Review (round 2): Docker gates and the Harbor adapter, driven by fabricated trials.

No container is started: ``_harbor.run_job`` is replaced by a fake that
returns trial records chosen by each test, and trial directories are written
by hand.  Defects that are not fixed are marked ``xfail(strict=True)`` with a
``REVIEW:`` reason.
"""

from __future__ import annotations

import json
import math
import shutil
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tests" / "validation") not in sys.path:
    sys.path.insert(0, str(REPO / "tests" / "validation"))

from validation_defects import materialize  # noqa: E402

from cascadebench.validation import Status, ValidationSettings, Validator, _harbor  # noqa: E402
from cascadebench.validation.session import isolate_network  # noqa: E402

# (rewards, reward_valid, exception_type) for one trial of ``agent`` on ``task_path``.
Policy = Callable[[str, Path], tuple[dict[str, Any] | None, bool, str | None]]


@pytest.fixture
def ws() -> Iterator[Path]:
    path = REPO / ".scratch" / "rev2" / "val" / "pytest" / f"dynamic-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _fake_harbor(monkeypatch, policy: Policy, *, n_trials: int | None = None,
                 digest: str | None = "auto") -> list[str]:  # fmt: skip
    """Replace Harbor's job runner; returns the list of agents it was asked to run."""
    calls: list[str] = []

    def run_job(request, *, tmp_dir, cwd, timeout_s, backend="auto"):
        calls.append(request.agent)
        trials = []
        for path in request.task_paths:
            count = request.n_samples if n_trials is None else n_trials
            for index in range(count):
                rewards, valid, exception = policy(request.agent, Path(path))
                if valid and not exception:
                    status = "ok"
                elif valid:
                    status = "graded_with_exception"
                else:
                    status = "invalid"
                trials.append(_harbor.TrialRecord(
                    trial_name=f"{Path(path).name}__{index}", trial_dir=str(path), status=status,
                    task_name="t", task_path=str(path),
                    task_digest=_harbor.harbor_digest(Path(path)) if digest == "auto" else digest,
                    agent=request.agent, rewards=rewards, reward_valid=valid,
                    exception_type=exception,
                    durations={"agent_execution": 1.0, "verifier": 1.0, "environment_setup": 1.0},
                ))  # fmt: skip
        return _harbor.JobOutcome(job_dir=request.jobs_dir / request.job_name, returncode=0,
                                  timed_out=False, wall_s=1.0, log_path=request.jobs_dir / "log",
                                  trials=tuple(trials))  # fmt: skip

    monkeypatch.setattr(_harbor, "run_job", run_job)
    return calls


def _honest(agent: str, path: Path) -> tuple[dict[str, Any] | None, bool, str | None]:
    """Oracle solves, nop, controls and tamper scripts earn 0."""
    solved = agent == "oracle" and not path.name.startswith(("ctl-", "tamper-"))
    return {"reward": 1.0 if solved else 0.0}, True, None


def _validator(root: Path, *, cache: bool = False, **settings: Any) -> Validator:
    return Validator(ValidationSettings(job_prefix="r2", n_concurrent=2, **settings), root=REPO,
                     work_dir=root / "work", cache_dir=(root / "cache") if cache else None,
                     controls_dir=root / "controls", docker=True)  # fmt: skip


# ----------------------------------------------------------------------------- sound behaviour


def test_errored_nop_trial_does_not_count_as_earning_nothing(ws: Path, monkeypatch) -> None:
    def policy(agent, path):
        return (None, False, "VerifierTimeoutError") if agent == "nop" else _honest(agent, path)

    _fake_harbor(monkeypatch, policy)
    task = materialize(None, ws)
    assert _validator(ws).validate_task(task, ["T03a"]).status_of("T03a") is Status.FAIL


def test_oracle_needs_exactly_r_trials(ws: Path, monkeypatch) -> None:
    _fake_harbor(monkeypatch, _honest, n_trials=2)
    task = materialize(None, ws)
    validator = _validator(ws, cache=True, repeats=3)
    outcome = validator.validate_task(task, ["T02a"]).outcome("T02a")
    assert outcome.result.status is Status.FAIL and "expected 3 trial(s)" in outcome.result.message
    assert not validator.validate_task(task, ["T02a"]).outcome("T02a").cached


def test_lock_digest_mismatch_fails_the_oracle_gate(ws: Path, monkeypatch) -> None:
    _fake_harbor(monkeypatch, _honest, digest="sha256:" + "0" * 64)
    task = materialize(None, ws)
    outcome = _validator(ws).validate_task(task, ["T02a"]).outcome("T02a")
    assert outcome.result.status is Status.FAIL and "lock.json" in outcome.result.message


def test_crashing_negative_control_counts_as_not_rejected(ws: Path, monkeypatch) -> None:
    def policy(agent, path):
        if path.name.startswith("ctl-"):
            return None, False, "RewardFileNotFoundError"
        return _honest(agent, path)

    _fake_harbor(monkeypatch, policy)
    task = materialize(None, ws)
    assert _validator(ws).validate_task(task, ["T04a"]).status_of("T04a") is Status.FAIL


def test_honest_fake_task_passes_every_docker_gate_except_regrade(ws: Path, monkeypatch) -> None:
    """Control for the fakes above: with honest trials the gates pass."""
    _fake_harbor(monkeypatch, _honest)
    task = materialize(None, ws)
    report = _validator(ws).validate_task(task, ["T02a", "T02b", "T03a", "T04a", "T05b", "T06b",
                                                 "T08c", "T09c"])  # fmt: skip
    assert report.failed_ids() == []


# ----------------------------------------------------------------------------- tamper (reported)


def test_t06b_does_not_pass_when_the_tamper_scripts_never_produced_a_reward(
    ws: Path, monkeypatch
) -> None:
    def policy(agent, path):
        if path.name.startswith("tamper-"):
            return None, False, "EnvironmentStartTimeoutError"  # the tamper script never ran
        return _honest(agent, path)

    _fake_harbor(monkeypatch, policy)
    task = materialize(None, ws)
    report = _validator(ws, cache=True).validate_task(task, ["T06b"])
    assert report.status_of("T06b") is not Status.PASS


# ----------------------------------------------------------------------------- infra fails cached


def test_infrastructure_invalid_trials_are_not_cached(ws: Path, monkeypatch) -> None:
    def policy(agent, path):
        return (None, False, "DockerDaemonError") if agent == "nop" else _honest(agent, path)

    _fake_harbor(monkeypatch, policy)
    task = materialize(None, ws)
    validator = _validator(ws, cache=True)
    assert validator.validate_task(task, ["T03a"]).status_of("T03a") is Status.FAIL
    _fake_harbor(monkeypatch, _honest)  # the daemon is back
    again = validator.validate_task(task, ["T03a"]).outcome("T03a")
    assert not again.cached


# ----------------------------------------------------------------------------- non-finite rewards


def test_nan_reward_never_counts_as_full_or_as_zero(ws: Path, monkeypatch) -> None:
    def policy(agent, path):
        return {"reward": math.nan}, True, None

    _fake_harbor(monkeypatch, policy)
    task = materialize(None, ws)
    report = _validator(ws).validate_task(task, ["T02a", "T03a", "T08c"])
    assert report.status_of("T02a") is Status.FAIL
    assert report.status_of("T03a") is Status.FAIL
    assert report.status_of("T08c") is Status.FAIL


def _trial_dir(job: Path, name: str, result: dict | str | None, *, lock: bool = True) -> None:
    trial = job / name
    trial.mkdir(parents=True)
    if lock:
        (trial / "lock.json").write_text(json.dumps({"task": {"digest": "sha256:abc"}}))
    else:
        (trial / "config.json").write_text(json.dumps({"agent": {"name": "oracle"}}))
    if isinstance(result, dict):
        (trial / "result.json").write_text(json.dumps({"trial_name": name, **result}))
    elif isinstance(result, str):
        (trial / "result.json").write_text(result)


def test_cli_loader_rejects_non_finite_rewards_and_non_bool_validity(ws: Path) -> None:
    job = ws / "job"
    nan = '{"trial_name": "a__1", "verifier_result": {"rewards": {"reward": NaN}}, "reward_valid": true}'
    _trial_dir(job, "a__1", nan)
    _trial_dir(
        job, "a__2", {"verifier_result": {"rewards": {"reward": 1.0}}, "reward_valid": "false"}
    )
    _trial_dir(job, "a__3", {"verifier_result": {"rewards": {"reward": 1.0}}, "reward_valid": 1})
    records = {r.trial_name: r for r in _harbor.load_trials(job, backend="cli")}
    for name in ("a__1", "a__2", "a__3"):
        assert records[name].reward() is None, (name, records[name])
        assert records[name].status != "ok", name


def test_cli_loader_keeps_trial_directories_without_lock_json(ws: Path) -> None:
    """A killed trial may have config.json but no lock.json; it must still be counted."""
    job = ws / "job"
    _trial_dir(job, "a__1", {"verifier_result": {"rewards": {"reward": 1.0}}, "reward_valid": True})
    _trial_dir(job, "a__2", None, lock=False)
    cli = {r.trial_name: r.status for r in _harbor.load_trials(job, backend="cli")}
    module = {r.trial_name: r.status for r in _harbor.load_trials(job, backend="module")}
    assert cli == module == {"a__1": "ok", "a__2": "incomplete"}


# ----------------------------------------------------------------------------- digest unavailable


def test_oracle_gate_fails_when_the_task_digest_cannot_be_computed(ws: Path, monkeypatch) -> None:
    """T02a promises every trial ran the hashed content; without a digest that is unverified."""
    _fake_harbor(monkeypatch, _honest, digest="sha256:" + "1" * 64)
    monkeypatch.setattr(_harbor, "harbor_digest", lambda _path: None)
    task = materialize(None, ws)
    outcome = _validator(ws).validate_task(task, ["T02a"]).outcome("T02a")
    assert outcome.result.status is Status.FAIL, outcome.result.message


# ----------------------------------------------------------------------------- network overlay


def test_network_overlay_cuts_every_network_main_joins(ws: Path) -> None:
    snapshot = ws / "snap"
    (snapshot / "environment").mkdir(parents=True)
    (snapshot / "environment/docker-compose.yaml").write_text(
        "services:\n  main:\n    networks: [outside]\n  side:\n    image: x\n"
        "networks:\n  outside: {}\n"
    )
    isolate_network(snapshot)
    data = yaml.safe_load((snapshot / "environment/docker-compose.yaml").read_text())
    main = data["services"]["main"]
    joined = main.get("networks") or ["default"]
    networks = data.get("networks") or {}
    assert main.get("network_mode") == "none" or all(
        (networks.get(name) or {}).get("internal") is True for name in joined
    ), data
