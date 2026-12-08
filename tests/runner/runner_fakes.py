"""Helpers for the cascadebench.runner tests (imported as ``runner_fakes``).

``FakeHarbor`` stands in for :func:`cascadebench.harbor.run_job`: it writes the
trial directories Harbor would write (``lock.json``, ``config.json``,
``trial.log`` and, unless the trial was killed, ``result.json`` built from a
real Harbor 0.28.0 result), so the runner's reconciliation reads the same
shapes it reads after a real job.  No process is started, nothing is paid.
"""

from __future__ import annotations

import copy
import json
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cascadebench.harbor import JobOutcome, JobSpec, SweepReport
from cascadebench.runner import ConditionSpec, ExperimentSpec

HARBOR_FIXTURES = Path(__file__).resolve().parents[1] / "harbor" / "fixtures" / "sample-job"
TEMPLATE = json.loads((HARBOR_FIXTURES / "hello-smoke__LL9cjrP" / "result.json").read_text())

#: What a fake trial ends as.  "SKIP" means the trial is never created.
Decision = str
Decide = Callable[[int, JobSpec, Path, Any], "Decision | tuple[Decision, dict[str, Any]]"]


def make_task(root: Path, name: str, *, task_name: str | None = None, body: str = "x") -> Path:
    """A minimal task directory (valid for snapshots; not runnable by real Harbor)."""
    task = root / name
    (task / "environment").mkdir(parents=True)
    (task / "tests").mkdir()
    (task / "task.toml").write_text(
        'schema_version = "1.4"\n[task]\n'
        f'name = "{task_name or "test/" + name}"\nversion = "1.0.0"\n'
        "[agent]\ntimeout_sec = 60.0\n"
    )
    (task / "instruction.md").write_text(f"Do {body}.\n")
    (task / "environment" / "Dockerfile").write_text("FROM scratch\n")
    (task / "tests" / "test.sh").write_text("#!/bin/sh\necho 1 > /logs/verifier/reward.txt\n")
    return task


def write_trial(
    job_dir: Path,
    *,
    task_path: Path,
    agent: str,
    model: str | None,
    kwargs: dict[str, str],
    status: str,
    reward: float = 1.0,
    cost: str | None = None,
    cost_source: str | None = None,
    harbor_digest: str = "sha256:" + "0" * 64,
    exception_message: str | None = None,
    graded: bool = False,
    session_id: str | None = None,
    json_kwargs: dict[str, Any] | None = None,
    base_url: str | None = None,
    science: dict[str, Any] | str | None = None,
    tokens: int | None = None,
    exception_traceback: str = "",
) -> Path:
    """Write one trial directory the way Harbor would leave it for ``status``.

    ``status`` is one of the names below, or ``EXC:<ExceptionType>`` for a trial that recorded
    that exception (``exception_message`` is its text); ``graded`` says the verifier still wrote
    a valid reward (an agent-caused exception).  ``session_id`` writes the trajectory of the trial
    (how a gateway log line is matched to it) and ``science`` writes its verifier output: a dict
    is the content of ``science_metrics.json``, the string ``"garbage"`` an unparsable file.
    ``tokens`` is the number of input tokens Harbor recorded for the agent (a trial that spent
    money has some); ``exception_traceback`` the traceback Harbor recorded with the exception, and
    ``{trial}`` in ``exception_message`` becomes the trial's own (generated) name.
    """
    name = f"{task_path.name[:32]}__{secrets.token_hex(4)[:7]}"
    trial = job_dir / name
    trial.mkdir(parents=True)
    agent_block: dict[str, Any] = {"name": agent, "kwargs": {**kwargs, **(json_kwargs or {})}}
    if model is not None:
        agent_block["model_name"] = model
    if base_url is not None:
        agent_block["base_url"] = base_url
    lock = {
        "schema_version": 2,
        "task": {"name": task_path.name, "digest": harbor_digest, "path": str(task_path)},
        "agent": agent_block,
    }
    config = {
        "task": {"path": str(task_path)},
        "trial_name": name,
        "agent": {**agent_block, "model_name": model},
    }
    (trial / "lock.json").write_text(json.dumps(lock))
    (trial / "config.json").write_text(json.dumps(config))
    (trial / "trial.log").write_text("fake trial\n")
    if status == "KILLED":
        return trial
    if status == "DAMAGED":
        (trial / "result.json").write_text('{"schema_version": 1, "trial_na')
        return trial
    result = copy.deepcopy(TEMPLATE)
    result["trial_name"] = name
    result["task_name"] = "test/" + task_path.name
    result["config"]["trial_name"] = name
    result["config"]["agent"] = {**result["config"]["agent"], **agent_block, "model_name": model}
    result["config"]["task"]["path"] = str(task_path)
    result["agent_info"]["name"] = agent
    exceptions = {
        "VALID": None,
        "GRADED_ERROR": "AgentTimeoutError",
        "INFRA_ERROR": "RuntimeError",
        "CANCELLED": "CancelledError",
    }
    exception = status[4:] if status.startswith("EXC:") else exceptions[status]
    valid = status in ("VALID", "GRADED_ERROR") or (status.startswith("EXC:") and graded)
    result["exception_info"] = (
        None
        if exception is None
        else {
            "exception_type": exception,
            "exception_message": (exception_message or f"fake {exception}").replace(
                "{trial}", name
            ),
            "exception_traceback": exception_traceback,
            "occurred_at": datetime.now(UTC).isoformat(),
        }
    )
    result["verifier_result"] = {"rewards": {"reward": reward}} if valid else None
    result["reward_valid"] = valid
    if tokens is not None:
        result["agent_result"]["n_input_tokens"] = tokens
    if cost is not None:
        result["agent_result"]["cost_usd"] = "__COST__"
    if cost_source is not None:
        result["agent_result"]["metadata"] = {"cost_source": cost_source}
    text = json.dumps(result)
    if cost is not None:
        text = text.replace('"__COST__"', cost)
    (trial / "result.json").write_text(text)
    if session_id is not None:
        (trial / "agent").mkdir()
        (trial / "agent" / "trajectory.json").write_text(json.dumps({"session_id": session_id}))
    if science is not None:
        (trial / "verifier").mkdir()
        content = science if isinstance(science, str) else json.dumps(science)
        (trial / "verifier" / "science_metrics.json").write_text(content)
    return trial


def outcome_for(spec: JobSpec, *, exit_code: int | None = 0, stopped: bool = False) -> JobOutcome:
    now = datetime.now(UTC)
    return JobOutcome(
        spec=spec,
        job_dir=spec.job_dir,
        command=("fake-harbor",),
        exit_code=exit_code,
        stopped=stopped,
        timed_out=False,
        killed=False,
        started_at=now,
        finished_at=now,
        log_path=spec.jobs_dir / f"{spec.job_name}.harbor.log",
        config_path=spec.jobs_dir / f"{spec.job_name}.harbor-config.json",
        trials=(),
        sweep=SweepReport(),
        existed_before=False,
    )


class FakeHarbor:
    """A launcher that writes trial directories instead of running Harbor.

    ``decide(call_index, spec, task_path, agent)`` returns a status (``VALID``,
    ``GRADED_ERROR``, ``INFRA_ERROR``, ``CANCELLED``, ``KILLED``, ``DAMAGED``,
    or ``SKIP`` for a trial that never started), optionally with extra
    :func:`write_trial` arguments.
    """

    def __init__(self, decide: Decide | None = None, *, stop_after: int | None = None) -> None:
        self.decide = decide or (lambda *_: "VALID")
        self.calls: list[JobSpec] = []
        self.kwargs: list[dict[str, Any]] = []
        self.stop_after = stop_after

    def __call__(self, spec: JobSpec, **kwargs: Any) -> JobOutcome:
        index = len(self.calls)
        self.calls.append(spec)
        self.kwargs.append(kwargs)
        spec.job_dir.mkdir(parents=True)
        (spec.job_dir / "config.json").write_text("{}")
        for task_path in spec.task_paths:
            for agent in spec.agents:
                decision = self.decide(index, spec, task_path, agent)
                extra: dict[str, Any] = {}
                if isinstance(decision, tuple):
                    decision, extra = decision
                if decision == "SKIP":
                    continue
                reward = 1.0 if agent.name == "oracle" else 0.0
                write_trial(
                    spec.job_dir,
                    task_path=task_path,
                    agent=agent.name,
                    model=agent.model,
                    kwargs=dict(agent.kwargs),
                    json_kwargs=dict(agent.json_kwargs),
                    base_url=agent.base_url,
                    status=decision,
                    reward=extra.pop("reward", reward),
                    **extra,
                )
        stopped = self.stop_after is not None and index + 1 >= self.stop_after
        if stopped and kwargs.get("stop_event") is not None:
            kwargs["stop_event"].set()
        return outcome_for(spec, exit_code=130 if stopped else 0, stopped=stopped)


def no_sweep(*_args: Any, **_kwargs: Any) -> SweepReport:
    return SweepReport()


def free_spec(tasks: list[Path], **extra: Any) -> ExperimentSpec:
    params: dict[str, Any] = {
        "name": "rt-unit",
        "tasks": tuple(tasks),
        "conditions": (
            ConditionSpec(id="oracle", agent="oracle"),
            ConditionSpec(id="nop", agent="nop"),
        ),
        "attempts": 2,
        "batch_size": 8,
    }
    params.update(extra)
    return ExperimentSpec(**params)
