"""Shared helpers for the profiling tests: fake readers and synthetic Harbor trial results."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


class ConstReader:
    """A reader that always returns the same values."""

    def __init__(self, name: str, interval_s: float, values: dict[str, Any]) -> None:
        self.name = name
        self.interval_s = interval_s
        self.values = values
        self.calls = 0

    def read(self) -> dict[str, Any]:
        self.calls += 1
        return dict(self.values)


class PrimedConstReader(ConstReader):
    """A constant reader with ``prime()``: the sampler always takes a final sample at stop,
    so even an instantaneous job has at least one sample."""

    def prime(self) -> None:
        pass


class SequenceReader:
    """A reader that returns the given samples in order, then repeats the last one."""

    def __init__(self, name: str, interval_s: float, samples: list[dict[str, Any]]) -> None:
        self.name = name
        self.interval_s = interval_s
        self.samples = samples
        self.calls = 0

    def read(self) -> dict[str, Any]:
        sample = self.samples[min(self.calls, len(self.samples) - 1)]
        self.calls += 1
        return dict(sample)


@pytest.fixture
def const_reader() -> type[ConstReader]:
    return ConstReader


@pytest.fixture
def primed_reader() -> type[PrimedConstReader]:
    return PrimedConstReader


@pytest.fixture
def sequence_reader() -> type[SequenceReader]:
    return SequenceReader


def _phase(start: datetime, seconds: float) -> dict[str, str]:
    return {
        "started_at": start.isoformat().replace("+00:00", "Z"),
        "finished_at": (start + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z"),
    }


def build_result(
    trial_name: str,
    *,
    agent: str = "oracle",
    reward: float | None = 1.0,
    exception_type: str | None = None,
    reward_valid: bool | None = None,
    start: datetime | None = None,
    env_s: float = 2.0,
    agent_s: float = 10.0,
    verifier_s: float = 6.0,
    total_s: float = 22.0,
) -> dict[str, Any]:
    """A trial ``result.json`` in Harbor 0.28.0's format (docs/harbor/jobs.md 4.3)."""
    t0 = start or datetime(2026, 12, 5, 21, 0, 0, tzinfo=UTC)
    if reward_valid is None:
        reward_valid = reward is not None and exception_type is None
    env_start = t0 + timedelta(seconds=0.05)
    agent_start = env_start + timedelta(seconds=env_s)
    verifier_start = agent_start + timedelta(seconds=agent_s + 0.2)
    return {
        "schema_version": 1,
        "trial_name": trial_name,
        "task_name": "cascadebench-profiling/" + trial_name.split("__")[0],
        "agent_info": {"name": agent, "version": "1.0.0", "model_info": None},
        "verifier_result": None if reward is None else {"rewards": {"reward": reward}},
        "exception_info": None
        if exception_type is None
        else {
            "exception_type": exception_type,
            "exception_message": f"{exception_type}: boom\nmore",
            "policy": {},
        },
        "started_at": t0.isoformat().replace("+00:00", "Z"),
        "finished_at": (t0 + timedelta(seconds=total_s)).isoformat().replace("+00:00", "Z"),
        "environment_setup": _phase(env_start, env_s),
        "agent_setup": _phase(agent_start, 0.0),
        "agent_execution": _phase(agent_start, agent_s),
        "verifier": _phase(verifier_start, verifier_s),
        "reward_valid": reward_valid,
    }


@pytest.fixture
def write_trial() -> Callable[..., Path]:
    """``write_trial(job_dir, trial_name, **build_result_kwargs)`` writes ``<job>/<trial>/result.json``."""

    def write(job_dir: Path, trial_name: str, **kwargs: Any) -> Path:
        trial_dir = job_dir / trial_name
        trial_dir.mkdir(parents=True, exist_ok=True)
        path = trial_dir / "result.json"
        path.write_text(json.dumps(build_result(trial_name, **kwargs), indent=2), encoding="utf-8")
        return path

    return write
