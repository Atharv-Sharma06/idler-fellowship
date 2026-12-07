"""JobSpec validation and the Harbor config/command it produces."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from harbor.models.job.config import JobConfig
from harbor.models.trial.config import AgentConfig, EnvironmentConfig, TaskConfig

from cascadebench.harbor import (
    FORCED_EMPTY_AGENT_ENV,
    AgentSpec,
    JobSpec,
    JobSpecError,
    build_child_env,
    harbor_command,
    harbor_config,
    is_free_agent,
    resolve_harbor_bin,
)

REPO = Path(__file__).resolve().parents[2]
SMOKE_TASK = REPO / "tasks" / "smoke" / "hello-smoke"


def _paid_spec(tmp_path: Path, **extra: object) -> JobSpec:
    secrets = tmp_path / ".env.experiment"
    secrets.write_text("CB_KEY=sk-test\n")
    params: dict[str, object] = {
        "task_paths": (SMOKE_TASK,),
        "agent": "claude-code",
        "job_name": "rt-paid",
        "jobs_dir": tmp_path / "jobs",
        "n_concurrent": 2,
        "model": "anthropic/claude-opus-5-5",
        "agent_kwargs": {"version": "2.10", "max_budget_usd": "2.5"},
        "api_key_name": "CB_KEY",
        "env_file": secrets,
    }
    params.update(extra)
    return JobSpec(**params)  # type: ignore[arg-type]


def test_free_and_paid_classification() -> None:
    assert is_free_agent("oracle") and is_free_agent("nop")
    assert not is_free_agent("claude-code") and not is_free_agent("terminus-2")


def test_config_uses_only_keys_harbor_knows(tmp_path: Path) -> None:
    overlay = tmp_path / "no-net.yaml"
    overlay.write_text("services: {main: {network_mode: none}}\n")
    spec = _paid_spec(
        tmp_path,
        extra_agents=(AgentSpec(name="nop"), AgentSpec(name="oracle", n_concurrent=1)),
        extra_compose=overlay,
        timeout_multiplier=2.0,
        n_concurrent_agents=2,
    )
    config = harbor_config(spec)
    JobConfig.model_validate(config)  # Harbor itself accepts it
    assert set(config) <= set(JobConfig.model_fields)
    for agent in config["agents"]:
        assert set(agent) <= set(AgentConfig.model_fields)
    for task in config["tasks"]:
        assert set(task) <= set(TaskConfig.model_fields)
    assert set(config["environment"]) <= set(EnvironmentConfig.model_fields)
    assert config["environment"]["extra_docker_compose"] == [str(overlay)]
    assert config["timeout_multiplier"] == 2.0
    assert config["quiet"] is True and config["n_samples"] == 1


def test_paid_agent_entry_selects_key_by_name_and_blanks_tokens(tmp_path: Path) -> None:
    config = harbor_config(_paid_spec(tmp_path, extra_agents=(AgentSpec(name="nop"),)))
    paid, free = config["agents"]
    assert paid["model_api_key_name"] == "CB_KEY"
    assert paid["env"] == dict.fromkeys(FORCED_EMPTY_AGENT_ENV, "")
    assert paid["kwargs"] == {"max_budget_usd": "2.5", "version": "2.10"}  # strings stay strings
    assert paid["model_name"] == "anthropic/claude-opus-5-5"
    assert "env" not in free and "model_api_key_name" not in free
    text = json.dumps(config)
    assert "sk-test" not in text  # the key value is never written, only its name


def test_command_has_the_mandatory_flags(tmp_path: Path) -> None:
    spec = JobSpec(
        task_paths=(SMOKE_TASK,), agent="oracle", job_name="rt-x", jobs_dir=tmp_path, n_concurrent=3
    )
    argv = harbor_command(spec, config_path=tmp_path / "c.json", harbor_bin="/bin/harbor")
    assert argv[:2] == ["/bin/harbor", "run"]
    pairs = {argv[i]: argv[i + 1] for i in range(2, len(argv) - 1)}
    assert pairs["-c"] == str(tmp_path / "c.json")
    assert pairs["--job-name"] == "rt-x"
    assert pairs["-o"] == str(tmp_path)
    assert pairs["-n"] == "3"
    assert pairs["-k"] == "1"
    assert "-y" in argv and argv[-1] == "--quiet"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"job_name": "bad/name"}, "job_name"),
        ({"job_name": ""}, "job_name"),
        ({"n_concurrent": 0}, "n_concurrent"),
        ({"n_samples": True}, "n_samples"),
        ({"task_paths": ()}, "at least one task"),
        ({"task_paths": (SMOKE_TASK, SMOKE_TASK)}, "twice"),
        ({"agent_kwargs": {"max_turns": 50}}, "must be a string"),
        ({"timeout_multiplier": 0}, "timeout_multiplier"),
        ({"extra_agents": (AgentSpec(name="oracle"),)}, "told apart"),
        ({"extra_agents": (AgentSpec(name="nop", n_concurrent=2),)}, "cannot exceed"),
        ({"n_concurrent_agents": 2}, "cannot exceed"),
    ],
)
def test_invalid_specs_are_refused(
    tmp_path: Path, changes: dict[str, object], message: str
) -> None:
    params: dict[str, object] = {
        "task_paths": (SMOKE_TASK,),
        "agent": "oracle",
        "job_name": "rt-ok",
        "jobs_dir": tmp_path,
        "n_concurrent": 1,
    }
    params.update(changes)
    with pytest.raises(JobSpecError, match=message):
        JobSpec(**params)  # type: ignore[arg-type]


def test_paid_agent_needs_a_key_name_and_an_env_file(tmp_path: Path) -> None:
    with pytest.raises(JobSpecError, match="api_key_name"):
        _paid_spec(tmp_path, api_key_name=None)
    with pytest.raises(JobSpecError, match="env_file"):
        _paid_spec(tmp_path, env_file=None)
    with pytest.raises(JobSpecError, match="api_key_name"):
        AgentSpec(name="terminus-2", model="x")


def test_paths_are_made_absolute(tmp_path: Path) -> None:
    spec = JobSpec(
        task_paths=(Path(os.path.relpath(SMOKE_TASK)),),
        agent="oracle",
        job_name="rt-x",
        jobs_dir=Path("jobs"),
        n_concurrent=1,
    )
    assert all(path.is_absolute() for path in spec.task_paths)
    assert spec.jobs_dir.is_absolute()
    assert spec.n_trials == 1


@pytest.mark.slow
def test_harbor_accepts_the_generated_config(tmp_path: Path) -> None:
    """``harbor run -c ... --print-config`` resolves our file and flags (no Docker, nothing runs)."""
    spec = JobSpec(
        task_paths=(SMOKE_TASK,),
        agent="oracle",
        job_name="rt-print-config",
        jobs_dir=tmp_path / "jobs",
        n_concurrent=3,
        extra_agents=(AgentSpec(name="nop"),),
    )
    config_path = tmp_path / "cfg.json"
    config_path.write_text(json.dumps(harbor_config(spec)))
    argv = [
        *harbor_command(spec, config_path=config_path, harbor_bin=resolve_harbor_bin()),
        "--print-config",
    ]
    env = build_child_env(tmp_dir=tmp_path / "t")
    done = subprocess.run(
        argv, env=env, cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False
    )
    assert done.returncode == 0, done.stderr
    resolved = json.loads(done.stdout[done.stdout.index("{") :])
    assert resolved["job_name"] == "rt-print-config"
    assert resolved["n_concurrent_trials"] == 3
    assert [agent["name"] for agent in resolved["agents"]] == ["oracle", "nop"]
    assert resolved["tasks"][0]["path"] == str(SMOKE_TASK)
    assert resolved["quiet"] is True
    assert not (tmp_path / "jobs").exists()  # nothing was run
