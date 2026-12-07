"""Harbor adapter: specs, clean environment, result parsing, classification, and the CLI
backend end to end against a fake ``harbor`` executable (no Docker)."""

from __future__ import annotations

import json
import stat
import sys
import threading
from pathlib import Path

import pytest

from cascadebench.profiling import harbor_adapter
from cascadebench.profiling.harbor_adapter import (
    HarborJobSpec,
    build_cli_command,
    classify_trial,
    clean_environment,
    harbor_job_config,
    job_container_filter,
    job_container_projects,
    load_job_trials,
    load_trial,
    run_harbor_job,
    sanitize_project_name,
)
from cascadebench.profiling.readers import CommandOutput


def _spec(
    tmp_path: Path, agent: str = "oracle", name: str = "pf-test-job", **kwargs
) -> HarborJobSpec:
    tasks = []
    for task in kwargs.pop("tasks", ("pf-a", "pf-b")):
        path = tmp_path / "tasks" / task
        path.mkdir(parents=True, exist_ok=True)
        (path / "task.toml").write_text("", encoding="utf-8")
        tasks.append(path)
    return HarborJobSpec(
        task_paths=tuple(tasks),
        agent=agent,
        job_name=name,
        jobs_dir=tmp_path / "jobs",
        n_concurrent=2,
        **kwargs,
    )


@pytest.mark.parametrize("agent", ["claude-code", "terminus-2", "openhands", "Oracle", ""])
def test_spec_refuses_paid_or_unknown_agents(tmp_path: Path, agent: str) -> None:
    with pytest.raises(ValueError, match="not allowed for profiling"):
        _spec(tmp_path, agent=agent)


def test_spec_and_config(tmp_path: Path) -> None:
    spec = _spec(tmp_path, agent="nop", n_samples=3)
    assert spec.n_planned == 6
    assert spec.job_dir == (tmp_path / "jobs" / "pf-test-job").resolve()
    config = harbor_job_config(spec)
    assert config == {
        "schema_version": 2,
        "job_name": "pf-test-job",
        "jobs_dir": str(spec.jobs_dir),
        "n_samples": 3,
        "n_concurrent_trials": 2,
        "quiet": True,
        "agents": [{"name": "nop"}],
        "tasks": [{"path": str(p)} for p in spec.task_paths],
    }
    with pytest.raises(ValueError, match="invalid job name"):
        _spec(tmp_path, name="../escape")
    with pytest.raises(ValueError, match="at least 1"):
        HarborJobSpec(
            task_paths=spec.task_paths,
            agent="oracle",
            job_name="x",
            jobs_dir=tmp_path,
            n_concurrent=0,
        )


def test_clean_environment_passes_no_secrets(tmp_path: Path) -> None:
    base = {
        "PATH": "/usr/bin",
        "HOME": "/home/u",
        "USER": "u",
        "ANTHROPIC_API_KEY": "sk-secret",
        "OPENAI_API_KEY": "sk-other",
        "DOCKER_HOST": "unix:///var/run/docker.sock",
        "TMPDIR": "/tmp",
    }
    env = clean_environment(tmp_path / "t", base)
    assert "ANTHROPIC_API_KEY" not in env and "OPENAI_API_KEY" not in env
    assert env["TMPDIR"] == str((tmp_path / "t").resolve())
    assert env["HARBOR_TELEMETRY"] == "0"
    assert env["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
    assert env["DOCKER_HOST"] == base["DOCKER_HOST"]
    assert env["PATH"] == "/usr/bin"


def test_build_cli_command(tmp_path: Path) -> None:
    assert build_cli_command(tmp_path / "c.json", "/x/harbor") == [
        "/x/harbor",
        "run",
        "-c",
        str(tmp_path / "c.json"),
        "-y",
        "--quiet",
    ]


def test_load_trial_parses_phases(tmp_path: Path, write_trial) -> None:
    path = write_trial(
        tmp_path / "job", "pf-cpu__AbCdEfG", env_s=2.5, agent_s=11.0, verifier_s=6.25, total_s=24.0
    )
    trial = load_trial(path)
    assert trial.trial_name == "pf-cpu__AbCdEfG"
    assert trial.task_name == "cascadebench-profiling/pf-cpu"
    assert (trial.agent_name, trial.reward, trial.reward_valid, trial.exception_type) == (
        "oracle",
        1.0,
        True,
        None,
    )
    assert trial.phases == {
        "environment_setup": pytest.approx(2.5),
        "agent_setup": pytest.approx(0.0),
        "agent_execution": pytest.approx(11.0),
        "verifier": pytest.approx(6.25),
    }
    assert trial.total_s == pytest.approx(24.0)
    assert trial.overhead_s == pytest.approx(24.0 - 2.5 - 11.0 - 6.25)


def test_load_job_trials_skips_incomplete(tmp_path: Path, write_trial) -> None:
    job = tmp_path / "job"
    write_trial(job, "pf-a__1111111")
    (job / "pf-a__2222222").mkdir()
    (job / "pf-a__2222222" / "config.json").write_text("{}")
    broken = job / "pf-a__3333333"
    broken.mkdir()
    (broken / "result.json").write_text('{"trial_name": "pf-a__33')
    (job / "result.json").write_text("{}")  # the job-level file is not a trial
    trials, incomplete = load_job_trials(job)
    assert [t.trial_name for t in trials] == ["pf-a__1111111"]
    assert incomplete == ["pf-a__2222222", "pf-a__3333333"]
    assert load_job_trials(tmp_path / "missing") == ([], [])


@pytest.mark.parametrize(
    ("kwargs", "expected", "category", "wrong", "correct"),
    [
        ({"reward": 1.0}, 1.0, "ok", False, True),
        ({"reward": 0.0}, 1.0, "ok", True, False),
        ({"reward": 0.0}, 0.0, "ok", False, True),  # nop scoring 0 is correct
        ({"reward": 1.0}, None, "ok", False, True),
        (
            {"reward": 0.0, "exception_type": "AgentTimeoutError", "reward_valid": True},
            1.0,
            "timeout",
            True,
            False,
        ),
        ({"reward": None, "exception_type": "VerifierTimeoutError"}, 1.0, "timeout", False, False),
        ({"reward": None, "exception_type": "RuntimeError"}, 1.0, "infra_error", False, False),
        ({"reward": None, "exception_type": "CancelledError"}, 1.0, "infra_error", False, False),
        (
            {"reward": None, "exception_type": "RewardFileNotFoundError"},
            1.0,
            "infra_error",
            False,
            False,
        ),
        ({"reward": None}, 1.0, "infra_error", False, False),
        (
            {"reward": 0.0, "exception_type": "NonZeroAgentExitCodeError", "reward_valid": True},
            1.0,
            "agent_error",
            True,
            False,
        ),
    ],
)
def test_classify_trial(
    tmp_path: Path, write_trial, kwargs, expected, category, wrong, correct
) -> None:
    trial = load_trial(write_trial(tmp_path / "job", "pf-a__1234567", **kwargs))
    status = classify_trial(trial, expected)
    assert (status.category, status.wrong_reward, status.correct) == (category, wrong, correct)


def test_sanitize_and_container_filter(tmp_path: Path) -> None:
    assert sanitize_project_name("Hello.World__AbC") == "hello-world__abc"
    job = tmp_path / "job"
    (job / "pf-cpu__AbCdEfG").mkdir(parents=True)
    accept = job_container_filter(job)
    assert accept("pf-cpu__abcdefg__env-main-1")
    assert accept("pf-cpu__abcdefg__verifier__main-main-1")
    assert not accept("pf-cpu__zzzzzzz__env-main-1")
    assert not accept("hello-smoke__abcdefg__env-main-1")
    (job / "pf-io__XyZ1234").mkdir()  # trial directories that appear later are picked up
    assert accept("pf-io__xyz1234__env-main-1")


def test_job_container_projects_uses_labels(tmp_path: Path) -> None:
    job = tmp_path / "job"
    (job / "pf-cpu__AbCdEfG").mkdir(parents=True)
    output = "pf-cpu__abcdefg__env\npf-cpu__abcdefg__verifier__main\nother__aaaaaaa__env\n\n"

    def runner(argv, timeout_s):
        assert argv[:3] == ["docker", "ps", "-a"]
        return CommandOutput(0, output, "")

    assert job_container_projects(job, runner) == [
        "pf-cpu__abcdefg__env",
        "pf-cpu__abcdefg__verifier__main",
    ]
    assert job_container_projects(tmp_path / "empty", runner) == []


def test_run_refuses_existing_job_dir(tmp_path: Path) -> None:
    spec = _spec(tmp_path)
    spec.job_dir.mkdir(parents=True)
    with pytest.raises(FileExistsError, match="would resume"):
        run_harbor_job(spec, tmp_dir=tmp_path / "tmp", backend="cli")


# --------------------------------------------------------------------------- CLI backend, fake harbor

FAKE_HARBOR = """\
#!{python}
# A stand-in for `harbor run -c CONFIG -y --quiet`: records how it was started,
# then writes one result.json per planned trial.
import json, os, signal, sys, time
from pathlib import Path

assert sys.argv[1:2] == ["run"] and sys.argv[2] == "-c", sys.argv
config = json.loads(Path(sys.argv[3]).read_text())
tmp = Path(os.environ["TMPDIR"])
(tmp / "fake-harbor-start.json").write_text(json.dumps({{
    "argv": sys.argv[1:], "env": dict(os.environ), "stdin": sys.stdin.read(),
    "sid_is_pid": os.getsid(0) == os.getpid(),
}}))
job_dir = Path(config["jobs_dir"]) / config["job_name"]
job_dir.mkdir(parents=True)
agent = config["agents"][0]["name"]

def write(index, task, exception=None):
    name = f"{{Path(task).name}}__{{index:07d}}"
    (job_dir / name).mkdir()
    result = {{
        "trial_name": name, "task_name": Path(task).name, "agent_info": {{"name": agent}},
        "verifier_result": None if exception else {{"rewards": {{"reward": 1.0 if agent == "oracle" else 0.0}}}},
        "exception_info": {{"exception_type": exception}} if exception else None,
        "started_at": "2026-12-05T21:00:00Z", "finished_at": "2026-12-05T21:00:10Z",
        "reward_valid": exception is None,
    }}
    (job_dir / name / "result.json").write_text(json.dumps(result))

tasks = [t["path"] for t in config["tasks"]] * config["n_samples"]
if any("slow" in t for t in tasks):
    def on_sigint(signum, frame):
        for i, t in enumerate(tasks):
            write(i, t, "CancelledError")
        sys.exit(130)
    signal.signal(signal.SIGINT, on_sigint)
    time.sleep(60)
    sys.exit(0)
for i, t in enumerate(tasks):
    write(i, t)
"""


@pytest.fixture
def fake_harbor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "bin" / "harbor"
    path.parent.mkdir()
    path.write_text(FAKE_HARBOR.format(python=sys.executable), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(harbor_adapter, "find_harbor_executable", lambda: str(path))
    monkeypatch.setenv("SECRET_PROFILING_TOKEN", "do-not-leak")
    return path


def _no_docker(argv, timeout_s):
    return CommandOutput(0, "", "")


def test_cli_backend_end_to_end(tmp_path: Path, fake_harbor: Path) -> None:
    spec = _spec(tmp_path, n_samples=2)
    started: list[int] = []
    run = run_harbor_job(
        spec,
        tmp_dir=tmp_path / "tmp",
        log_path=tmp_path / "logs" / "job.log",
        backend="cli",
        on_process_start=started.append,
        cleanup_runner=_no_docker,
    )
    assert run.backend == "cli" and run.backend_note == "cli (requested)"
    assert (run.exit_code, run.interrupted, run.error) == (0, None, None)
    assert len(run.trials) == 4 and run.n_missing == 0
    assert all(classify_trial(t, 1.0).correct for t in run.trials)
    assert len(started) == 1 and run.wall_s > 0
    record = json.loads((tmp_path / "tmp" / "fake-harbor-start.json").read_text())
    assert record["argv"][3:] == ["-y", "--quiet"]
    assert record["stdin"] == ""
    assert record["sid_is_pid"] is True  # own session, so a terminal Ctrl-C does not reach it
    assert "SECRET_PROFILING_TOKEN" not in record["env"]
    assert record["env"]["TMPDIR"] == str((tmp_path / "tmp").resolve())
    config = json.loads((tmp_path / "logs" / "pf-test-job.harbor-config.json").read_text())
    assert config["n_concurrent_trials"] == 2 and config["n_samples"] == 2


def test_cli_backend_timeout_sends_one_sigint(tmp_path: Path, fake_harbor: Path) -> None:
    spec = _spec(tmp_path, tasks=("pf-slow",))
    run = run_harbor_job(
        spec, tmp_dir=tmp_path / "tmp", timeout_s=1.0, backend="cli", cleanup_runner=_no_docker
    )
    assert (run.exit_code, run.interrupted) == (130, "timeout")
    assert [t.exception_type for t in run.trials] == ["CancelledError"]
    assert classify_trial(run.trials[0], 1.0).category == "infra_error"
    assert run.wall_s < 30


def test_cli_backend_stop_event(tmp_path: Path, fake_harbor: Path) -> None:
    spec = _spec(tmp_path, tasks=("pf-slow",))
    stop = threading.Event()
    timer = threading.Timer(0.5, stop.set)
    timer.start()
    try:
        run = run_harbor_job(
            spec,
            tmp_dir=tmp_path / "tmp",
            stop_event=stop,
            backend="cli",
            cleanup_runner=_no_docker,
        )
    finally:
        timer.cancel()
    assert (run.exit_code, run.interrupted) == (130, "stopped")


def test_unexpected_agent_in_results_is_an_error(
    tmp_path: Path, fake_harbor: Path, monkeypatch
) -> None:
    # A backend that ignored the requested agent would be caught by the agent check.
    spec = _spec(tmp_path)
    original = harbor_adapter.harbor_job_config
    monkeypatch.setattr(
        harbor_adapter,
        "harbor_job_config",
        lambda s: {**original(s), "agents": [{"name": "claude-code"}]},
    )
    run = run_harbor_job(spec, tmp_dir=tmp_path / "tmp", backend="cli", cleanup_runner=_no_docker)
    assert run.error is not None and "unexpected agents ['claude-code']" in run.error


def test_auto_backend_falls_back_to_cli_when_api_rejects(
    tmp_path: Path, fake_harbor: Path, monkeypatch
) -> None:
    monkeypatch.setattr(harbor_adapter, "api_backend_status", lambda: (True, "cascadebench.harbor"))

    def reject(spec):
        raise TypeError("unexpected keyword")

    monkeypatch.setattr(harbor_adapter, "_api_job_spec", reject)
    run = run_harbor_job(
        _spec(tmp_path), tmp_dir=tmp_path / "tmp", backend="auto", cleanup_runner=_no_docker
    )
    assert run.backend == "cli"
    assert "JobSpec rejected the arguments" in run.backend_note
    with pytest.raises(RuntimeError, match="api backend requested but unavailable"):
        run_harbor_job(_spec(tmp_path, name="pf-other"), tmp_dir=tmp_path / "tmp", backend="api")


def test_api_backend_status_matches_installed_runner() -> None:
    available, note = harbor_adapter.api_backend_status()
    try:
        import cascadebench.harbor  # noqa: F401
    except ImportError:
        assert not available
    else:
        assert available, note
