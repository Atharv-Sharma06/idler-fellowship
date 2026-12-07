"""Run one Harbor job for profiling and read back what happened.

This is the only place where the profiler touches Harbor.  Two backends:

* ``api``: :mod:`cascadebench.harbor` (the project's job runner:
  ``JobSpec(...)`` and ``run_job(spec, *, tmp_dir, stop_event, log_path,
  timeout_s)``), used when it is importable and its signature fits;
* ``cli``: the ``harbor`` executable, started as
  ``harbor run -c <config.json> -y --quiet`` with stdin from ``/dev/null``, a
  clean environment, its own ``TMPDIR`` and its own session, stopped with a
  single SIGINT on timeout (SIGKILL only after a long grace period).

``auto`` picks ``api`` when available, otherwise ``cli``.  Whatever the
backend, the results are read the same way: from each trial's
``result.json`` in the job directory (``docs/harbor/jobs.md`` section 4.3).
Harbor's exit code and job-level counters are recorded but never trusted.

Only the ``oracle`` and ``nop`` agents are accepted: profiling must never
spend money.
"""

from __future__ import annotations

import importlib
import inspect
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from cascadebench.profiling.readers import CommandRunner, run_command

__all__ = [
    "ALLOWED_AGENTS",
    "TIMEOUT_EXCEPTIONS",
    "Backend",
    "HarborJobSpec",
    "JobRun",
    "TrialObservation",
    "api_backend_status",
    "build_cli_command",
    "classify_trial",
    "clean_environment",
    "cleanup_job_projects",
    "harbor_job_config",
    "job_container_filter",
    "job_container_projects",
    "load_job_trials",
    "load_trial",
    "preflight_dry_run",
    "run_harbor_job",
    "sanitize_project_name",
]

#: Agents that cost nothing.  Anything else is refused.
ALLOWED_AGENTS: frozenset[str] = frozenset({"oracle", "nop"})

#: Harbor exceptions that mean a phase ran out of time.
TIMEOUT_EXCEPTIONS: frozenset[str] = frozenset(
    {
        "AgentTimeoutError",
        "AgentSetupTimeoutError",
        "EnvironmentStartTimeoutError",
        "VerifierTimeoutError",
    }
)

#: Phase names in a trial ``result.json``.
PHASES: tuple[str, ...] = ("environment_setup", "agent_setup", "agent_execution", "verifier")

Backend = Literal["auto", "api", "cli"]

TrialCategory = Literal["ok", "timeout", "infra_error", "agent_error"]


# --------------------------------------------------------------------------- spec


@dataclass(frozen=True)
class HarborJobSpec:
    """One Harbor job: every task in ``task_paths`` run ``n_samples`` times by ``agent``."""

    task_paths: tuple[Path, ...]
    agent: str
    job_name: str
    jobs_dir: Path
    n_concurrent: int
    n_samples: int = 1

    def __post_init__(self) -> None:
        if self.agent not in ALLOWED_AGENTS:
            raise ValueError(
                f"agent {self.agent!r} is not allowed for profiling; use one of {sorted(ALLOWED_AGENTS)}"
            )
        if not self.task_paths:
            raise ValueError("task_paths must not be empty")
        if self.n_concurrent < 1 or self.n_samples < 1:
            raise ValueError("n_concurrent and n_samples must be at least 1")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", self.job_name):
            raise ValueError(f"invalid job name {self.job_name!r}")
        object.__setattr__(self, "task_paths", tuple(Path(p).resolve() for p in self.task_paths))
        object.__setattr__(self, "jobs_dir", Path(self.jobs_dir).resolve())

    @property
    def job_dir(self) -> Path:
        return self.jobs_dir / self.job_name

    @property
    def n_planned(self) -> int:
        return len(self.task_paths) * self.n_samples


def harbor_job_config(spec: HarborJobSpec) -> dict[str, Any]:
    """The ``JobConfig`` (schema version 2) passed to ``harbor run -c``."""
    return {
        "schema_version": 2,
        "job_name": spec.job_name,
        "jobs_dir": str(spec.jobs_dir),
        "n_samples": spec.n_samples,
        "n_concurrent_trials": spec.n_concurrent,
        "quiet": True,
        "agents": [{"name": spec.agent}],
        "tasks": [{"path": str(path)} for path in spec.task_paths],
    }


# --------------------------------------------------------------------------- results


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _duration(phase: Any) -> float | None:
    if not isinstance(phase, Mapping):
        return None
    start = _parse_time(phase.get("started_at"))
    end = _parse_time(phase.get("finished_at"))
    if start is None or end is None:
        return None
    return (end - start).total_seconds()


@dataclass(frozen=True)
class TrialObservation:
    """What one trial's ``result.json`` says, reduced to what profiling needs."""

    trial_name: str
    task_name: str | None
    agent_name: str | None
    reward: float | None
    reward_valid: bool
    exception_type: str | None
    exception_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    phases: Mapping[str, float | None]
    total_s: float | None

    @property
    def overhead_s(self) -> float | None:
        """Trial time outside the four recorded phases (log copies, teardown)."""
        if self.total_s is None:
            return None
        return self.total_s - math.fsum(v for v in self.phases.values() if v is not None)


def load_trial(result_path: Path) -> TrialObservation:
    """Read one trial ``result.json``.

    Raises:
        ValueError: If the file is not a JSON object (for example truncated).
    """
    try:
        data = json.loads(Path(result_path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{result_path}: not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{result_path}: not a JSON object")
    verifier = data.get("verifier_result") or {}
    rewards = verifier.get("rewards") if isinstance(verifier, Mapping) else None
    reward: float | None = None
    if isinstance(rewards, Mapping) and rewards:
        raw = rewards.get("reward", next(iter(rewards.values())) if len(rewards) == 1 else None)
        if isinstance(raw, int | float) and not isinstance(raw, bool):
            reward = float(raw)
    exception = data.get("exception_info") or {}
    exception_type = exception.get("exception_type") if isinstance(exception, Mapping) else None
    message = exception.get("exception_message") if isinstance(exception, Mapping) else None
    if isinstance(message, str):
        message = message.strip().splitlines()[0][:300] if message.strip() else ""
    agent_info = data.get("agent_info") or {}
    started = _parse_time(data.get("started_at"))
    finished = _parse_time(data.get("finished_at"))
    total = (finished - started).total_seconds() if started and finished else None
    reward_valid = data.get("reward_valid")
    if not isinstance(reward_valid, bool):
        reward_valid = reward is not None and exception_type is None
    return TrialObservation(
        trial_name=str(data.get("trial_name") or Path(result_path).parent.name),
        task_name=data.get("task_name"),
        agent_name=agent_info.get("name") if isinstance(agent_info, Mapping) else None,
        reward=reward,
        reward_valid=reward_valid,
        exception_type=exception_type,
        exception_message=message,
        started_at=started,
        finished_at=finished,
        phases={phase: _duration(data.get(phase)) for phase in PHASES},
        total_s=total,
    )


def load_job_trials(job_dir: Path) -> tuple[list[TrialObservation], list[str]]:
    """All trials of a job directory, and the names of trial directories without a usable result.

    A trial directory is any subdirectory; one without ``result.json`` (killed
    or still running) or with an unparsable one is listed in the second value.
    """
    trials: list[TrialObservation] = []
    incomplete: list[str] = []
    if not Path(job_dir).is_dir():
        return trials, incomplete
    for entry in sorted(Path(job_dir).iterdir()):
        if not entry.is_dir():
            continue
        result_path = entry / "result.json"
        if not result_path.is_file():
            incomplete.append(entry.name)
            continue
        try:
            trials.append(load_trial(result_path))
        except ValueError:
            incomplete.append(entry.name)
    return trials, incomplete


@dataclass(frozen=True)
class TrialStatus:
    """Profiling classification of one trial."""

    category: TrialCategory
    wrong_reward: bool

    @property
    def correct(self) -> bool:
        """Finished cleanly with the expected reward."""
        return self.category == "ok" and not self.wrong_reward


def classify_trial(trial: TrialObservation, expected_reward: float | None) -> TrialStatus:
    """Classify a trial for profiling.

    * ``timeout``: the recorded exception is one of :data:`TIMEOUT_EXCEPTIONS`;
    * ``infra_error``: any other exception without a valid reward (Docker or
      Compose failures, cancellations, missing reward files), or no reward at
      all;
    * ``agent_error``: an exception that still has a valid reward (for the
      oracle: its solution script exited non-zero, for example when it was
      killed for exceeding its memory limit);
    * ``ok``: no exception and a valid reward.

    ``wrong_reward`` is true when a valid reward differs from ``expected_reward``.
    """
    has_valid_reward = trial.reward_valid and trial.reward is not None
    if trial.exception_type in TIMEOUT_EXCEPTIONS:
        category: TrialCategory = "timeout"
    elif not has_valid_reward:
        category = "infra_error"
    elif trial.exception_type is not None:
        category = "agent_error"
    else:
        category = "ok"
    wrong = (
        expected_reward is not None
        and trial.reward_valid
        and trial.reward is not None
        and abs(trial.reward - expected_reward) > 1e-9
    )
    return TrialStatus(category=category, wrong_reward=wrong)


@dataclass(frozen=True)
class JobRun:
    """The outcome of one Harbor job as seen by the profiler."""

    spec: HarborJobSpec
    backend: str
    backend_note: str
    wall_s: float
    exit_code: int | None
    interrupted: str | None
    error: str | None
    trials: tuple[TrialObservation, ...]
    incomplete_trials: tuple[str, ...]
    started_unix: float
    finished_unix: float
    leftover_projects: tuple[str, ...] = field(default=())

    @property
    def n_missing(self) -> int:
        """Planned trials without a usable ``result.json``."""
        return max(self.spec.n_planned - len(self.trials), 0)


# --------------------------------------------------------------------------- docker leftovers


def sanitize_project_name(name: str) -> str:
    """Harbor's Compose project naming: lower case, ``[^a-z0-9_-]`` replaced by ``-``."""
    return re.sub(r"[^a-z0-9_-]", "-", name.lower())


def _trial_prefixes(job_dir: Path) -> list[str]:
    if not job_dir.is_dir():
        return []
    return [
        sanitize_project_name(entry.name) + "__" for entry in job_dir.iterdir() if entry.is_dir()
    ]


def job_container_filter(job_dir: Path) -> Callable[[str], bool]:
    """A ``container_filter`` that accepts containers belonging to trials of ``job_dir``.

    Harbor names a trial's Compose project ``<trial name>__env`` (or
    ``<trial name>__verifier__<key>``), sanitized, and its containers
    ``<project>-main-1``.  Trial names end in a random 7-character suffix, so
    the match is specific to this job.  The trial directories are re-listed on
    every call because they appear while the job runs.
    """
    path = Path(job_dir)

    def accept(name: str) -> bool:
        lowered = name.lower()
        return any(lowered.startswith(prefix) for prefix in _trial_prefixes(path))

    return accept


def job_container_projects(job_dir: Path, runner: CommandRunner = run_command) -> list[str]:
    """Compose projects of ``job_dir``'s trials that still have a container (running or not)."""
    prefixes = _trial_prefixes(Path(job_dir))
    if not prefixes:
        return []
    output = runner(
        ["docker", "ps", "-a", "--format", '{{.Label "com.docker.compose.project"}}'], 60.0
    )
    if output.returncode != 0:
        raise RuntimeError(f"docker ps failed: {output.stderr.strip()[:200]}")
    projects = {line.strip() for line in output.stdout.splitlines() if line.strip()}
    return sorted(p for p in projects if any(p.startswith(prefix) for prefix in prefixes))


def cleanup_job_projects(projects: Sequence[str], runner: CommandRunner = run_command) -> list[str]:
    """``docker compose -p P down --rmi local --volumes --remove-orphans`` for each project.

    Only call this with projects from :func:`job_container_projects`, after the
    job's Harbor process has exited.  Returns the projects whose ``down`` failed.
    """
    failed: list[str] = []
    for project in projects:
        output = runner(
            [
                "docker",
                "compose",
                "-p",
                project,
                "down",
                "--rmi",
                "local",
                "--volumes",
                "--remove-orphans",
            ],
            300.0,
        )
        if output.returncode != 0:
            failed.append(project)
    return failed


# --------------------------------------------------------------------------- backends


_PASS_THROUGH_ENV = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "DOCKER_HOST",
    "DOCKER_CONFIG",
    "DOCKER_CONTEXT",
)


def clean_environment(tmp_dir: Path, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """A minimal environment for the Harbor process.

    Only ``PATH``, ``HOME``, the user name, the shell and Docker client
    settings are passed through; no API keys or other secrets.  ``TMPDIR``
    points at ``tmp_dir``; telemetry is off and LiteLLM uses its bundled price
    table (no network at import).
    """
    source = os.environ if base is None else base
    env = {name: source[name] for name in _PASS_THROUGH_ENV if name in source}
    env.update(
        {
            "TMPDIR": str(Path(tmp_dir).resolve()),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
            "HARBOR_TELEMETRY": "0",
            "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        }
    )
    return env


def find_harbor_executable() -> str:
    """The ``harbor`` executable next to the running interpreter, else on ``PATH``."""
    candidate = Path(sys.executable).parent / "harbor"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    found = shutil.which("harbor")
    if found is None:
        raise FileNotFoundError("the harbor executable was not found")
    return found


def build_cli_command(config_path: Path, harbor_exe: str) -> list[str]:
    """``harbor run -c CONFIG -y --quiet``."""
    return [harbor_exe, "run", "-c", str(config_path), "-y", "--quiet"]


def preflight_dry_run(
    spec: HarborJobSpec, *, tmp_dir: Path, timeout_s: float = 180.0
) -> tuple[bool, str]:
    """``harbor run -c CONFIG --dry-run``: validates the config strictly (unknown keys
    are errors only under ``--dry-run``) and the tasks' metadata; runs no trial and
    creates no job directory.  Returns (ok, last lines of output)."""
    tmp_dir = Path(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    config_path = tmp_dir / f"{spec.job_name}.dry-run.json"
    config_path.write_text(json.dumps(harbor_job_config(spec), indent=2) + "\n", encoding="utf-8")
    argv = [find_harbor_executable(), "run", "-c", str(config_path), "--dry-run"]
    try:
        completed = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            env=clean_environment(tmp_dir),
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"harbor --dry-run did not finish within {timeout_s:.0f} s"
    finally:
        config_path.unlink(missing_ok=True)
    tail = "\n".join((completed.stdout + completed.stderr).strip().splitlines()[-5:])
    return completed.returncode == 0 and "Dry run OK" in completed.stdout + completed.stderr, tail


def api_backend_status() -> tuple[bool, str]:
    """Whether :mod:`cascadebench.harbor` offers ``JobSpec`` and a compatible ``run_job``."""
    try:
        module = importlib.import_module("cascadebench.harbor")
    except ImportError as exc:
        return False, f"cascadebench.harbor is not importable ({exc})"
    missing = [name for name in ("JobSpec", "run_job") if not hasattr(module, name)]
    if missing:
        return False, f"cascadebench.harbor lacks {', '.join(missing)}"
    try:
        signature = inspect.signature(module.run_job)
    except (TypeError, ValueError) as exc:
        return False, f"cannot inspect cascadebench.harbor.run_job ({exc})"
    for name in ("tmp_dir", "stop_event", "log_path", "timeout_s"):
        if name not in signature.parameters:
            return False, f"cascadebench.harbor.run_job has no {name!r} parameter"
    return True, "cascadebench.harbor"


def _api_job_spec(spec: HarborJobSpec) -> Any:
    module = importlib.import_module("cascadebench.harbor")
    return module.JobSpec(
        task_paths=list(spec.task_paths),
        agent=spec.agent,
        job_name=spec.job_name,
        jobs_dir=spec.jobs_dir,
        n_concurrent=spec.n_concurrent,
        n_samples=spec.n_samples,
    )


def _run_api(
    job_spec: Any,
    *,
    tmp_dir: Path,
    log_path: Path | None,
    timeout_s: float | None,
    stop_event: threading.Event | None,
) -> tuple[int | None, str | None, str | None]:
    module = importlib.import_module("cascadebench.harbor")
    outcome = module.run_job(
        job_spec, tmp_dir=tmp_dir, stop_event=stop_event, log_path=log_path, timeout_s=timeout_s
    )
    exit_code = getattr(outcome, "exit_code", getattr(outcome, "returncode", None))
    interrupted = None
    for attribute in ("timed_out", "interrupted", "cancelled", "stopped"):
        value = getattr(outcome, attribute, None)
        if value:
            interrupted = attribute if value is True else str(value)
            break
    error = getattr(outcome, "error", None)
    return (
        (exit_code if isinstance(exit_code, int) else None),
        interrupted,
        (str(error) if error else None),
    )


def _run_cli(
    spec: HarborJobSpec,
    *,
    tmp_dir: Path,
    log_path: Path | None,
    timeout_s: float | None,
    stop_event: threading.Event | None,
    on_process_start: Callable[[int], None] | None,
    grace_s: float,
    cwd: Path | None,
) -> tuple[int | None, str | None, str | None]:
    config_dir = log_path.parent if log_path is not None else tmp_dir
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / f"{spec.job_name}.harbor-config.json"
    config_path.write_text(json.dumps(harbor_job_config(spec), indent=2) + "\n", encoding="utf-8")
    argv = build_cli_command(config_path, find_harbor_executable())
    env = clean_environment(tmp_dir)
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle: Any = log_path.open("ab")
    else:
        log_handle = subprocess.DEVNULL
    interrupted: str | None = None
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=str(cwd) if cwd is not None else None,
            start_new_session=True,
        )
        if on_process_start is not None:
            on_process_start(process.pid)
        started = time.monotonic()
        signalled_at: float | None = None
        while True:
            try:
                returncode = process.wait(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            if signalled_at is None:
                if stop_event is not None and stop_event.is_set():
                    interrupted = "stopped"
                elif timeout_s is not None and now - started > timeout_s:
                    interrupted = "timeout"
                if interrupted is not None:
                    # Exactly one SIGINT: Harbor cancels the trials and tears every environment down.
                    process.send_signal(signal.SIGINT)
                    signalled_at = now
            elif now - signalled_at > grace_s:
                # Last resort; this can orphan containers (docs/harbor/jobs.md 3.8).
                os.killpg(process.pid, signal.SIGKILL)
                returncode = process.wait()
                interrupted = f"{interrupted}+killed"
                break
    finally:
        if log_path is not None:
            log_handle.close()
    return returncode, interrupted, None


def run_harbor_job(
    spec: HarborJobSpec,
    *,
    tmp_dir: Path,
    log_path: Path | None = None,
    timeout_s: float | None = None,
    stop_event: threading.Event | None = None,
    backend: Backend = "auto",
    on_process_start: Callable[[int], None] | None = None,
    grace_s: float = 180.0,
    cwd: Path | None = None,
    cleanup_runner: CommandRunner = run_command,
) -> JobRun:
    """Run one Harbor job to completion and return what its trial results say.

    The job directory must not exist yet (an existing one would be resumed).
    ``tmp_dir`` becomes Harbor's ``TMPDIR``.  ``on_process_start(pid)`` is
    called with the Harbor process id (CLI backend) or this process's id (API
    backend) as soon as it is known, so a sampler can follow the process tree.
    After an interrupted run, Compose projects left behind by this job's trials
    are removed (only those; matched by trial name).
    """
    if spec.job_dir.exists():
        raise FileExistsError(f"job directory already exists (would resume): {spec.job_dir}")
    tmp_dir = Path(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    spec.jobs_dir.mkdir(parents=True, exist_ok=True)

    chosen = backend
    note = ""
    api_spec: Any = None
    if backend in ("auto", "api"):
        available, note = api_backend_status()
        if available:
            try:
                api_spec = _api_job_spec(spec)
                chosen = "api"
            except Exception as exc:  # nothing has run yet, so falling back is safe
                available = False
                note = f"cascadebench.harbor.JobSpec rejected the arguments ({type(exc).__name__}: {exc})"
        if not available:
            if backend == "api":
                raise RuntimeError(f"api backend requested but unavailable: {note}")
            chosen = "cli"
            note = f"cli (fallback: {note})"
    else:
        note = "cli (requested)"

    started_unix = time.time()
    started = time.monotonic()
    exit_code: int | None = None
    interrupted: str | None = None
    error: str | None = None
    try:
        if chosen == "api":
            if on_process_start is not None:
                on_process_start(os.getpid())
            exit_code, interrupted, error = _run_api(
                api_spec,
                tmp_dir=tmp_dir,
                log_path=log_path,
                timeout_s=timeout_s,
                stop_event=stop_event,
            )
        else:
            exit_code, interrupted, error = _run_cli(
                spec,
                tmp_dir=tmp_dir,
                log_path=log_path,
                timeout_s=timeout_s,
                stop_event=stop_event,
                on_process_start=on_process_start,
                grace_s=grace_s,
                cwd=cwd,
            )
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    wall = time.monotonic() - started
    finished_unix = time.time()

    trials, incomplete = load_job_trials(spec.job_dir)
    wrong_agent = sorted({t.agent_name for t in trials if t.agent_name not in (None, spec.agent)})
    if wrong_agent:
        error = (error + "; " if error else "") + f"trials ran with unexpected agents {wrong_agent}"

    leftovers: list[str] = []
    try:
        leftovers = job_container_projects(spec.job_dir, cleanup_runner)
        if leftovers and interrupted is not None:
            failed = cleanup_job_projects(leftovers, cleanup_runner)
            if failed:
                error = (error + "; " if error else "") + f"cleanup failed for {failed}"
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        error = (error + "; " if error else "") + f"leftover check failed: {exc}"

    return JobRun(
        spec=spec,
        backend=chosen,
        backend_note=note,
        wall_s=wall,
        exit_code=exit_code,
        interrupted=interrupted,
        error=error,
        trials=tuple(trials),
        incomplete_trials=tuple(incomplete),
        started_unix=started_unix,
        finished_unix=finished_unix,
        leftover_projects=tuple(leftovers),
    )
