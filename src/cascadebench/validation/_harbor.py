"""The only module of the validation framework that touches Harbor.

Two kinds of access go through here:

* **static helpers**, run in-process on Harbor's own code: ``harbor lint``'s
  rules, the ``TaskConfig`` model, the canary stripping applied to
  instructions, Harbor's task-validity test and its content digest.  None of
  them starts a container or calls a model.
* **execution**: Harbor jobs, single-trial regrades and dry runs.  Jobs go to
  the project's launcher ``cascadebench.harbor.run_job`` when that module is
  importable (``backend="auto"``, the default), and trial directories are then
  classified by its ``load_trials``.  Otherwise, and always for ``harbor trial
  regrade`` and ``harbor run --dry-run`` (which the launcher does not offer),
  this module invokes the ``harbor`` command-line program itself, the way
  ``docs/harbor/jobs.md`` section 10 recommends: a cleaned environment
  (``HARBOR_TELEMETRY=0``, ``TMPDIR`` on disk, no credentials), ``-y --quiet``,
  stdin from ``/dev/null``, its own process group, a working directory with
  no ``.env.local``, exactly one SIGINT on timeout, and a sweep of the Compose
  projects of our own trials if a job ends abnormally.

Only the ``oracle`` and ``nop`` agents can be run: any other agent name is
refused before a process is started, so the framework cannot spend money
(``cascadebench.harbor.run_job`` refuses paid agents too).
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

__all__ = [
    "ALLOWED_AGENTS",
    "HARBOR_VERSION",
    "JobOutcome",
    "JobRequest",
    "RegradeOutcome",
    "TrialRecord",
    "dry_run_count",
    "find_trial_projects",
    "harbor_digest",
    "is_valid_task_dir",
    "lint",
    "lint_rules",
    "load_trial",
    "load_trials",
    "regrade_trial",
    "run_job",
    "strip_canary",
    "sweep_trial_projects",
    "task_config_model",
    "validate_task_config",
]

HARBOR_VERSION: Final = importlib.metadata.version("harbor")

#: The only agents this module will run: both are local and free.
ALLOWED_AGENTS: Final = frozenset({"oracle", "nop"})

#: Seconds to wait after the single SIGINT before escalating to SIGKILL.
_STOP_GRACE_S: Final = 120.0

#: Environment variables passed through to Harbor; everything else is dropped.
_PASS_THROUGH: Final = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
    "XDG_RUNTIME_DIR",
    "WSL_DISTRO_NAME",
    "WSL_INTEROP",
)

_DRY_RUN_RE: Final = re.compile(r"Dry run OK\D*?(\d+) trial")


# =============================================================================== static helpers


def lint_rules() -> list[str]:
    """Names of all built-in ``harbor lint`` rules."""
    from harbor.lint.models import LintRule

    return sorted(rule.value for rule in LintRule)


def lint(task_dir: Path, *, ignore: Iterable[str] = ()) -> list[dict[str, Any]]:
    """``harbor lint --select ALL --ignore ...`` on one task, in-process.

    The task's own ``[metadata.harbor.lint]`` settings are deliberately not
    applied: the selection is exactly "every rule minus ``ignore``".

    Raises:
        ValueError: If ``ignore`` names a rule Harbor does not have.
    """
    from harbor.lint.runner import lint_task

    known = set(lint_rules())
    ignored = set(ignore)
    unknown = sorted(ignored - known)
    if unknown:
        raise ValueError(f"unknown harbor lint rules in the ignore list: {', '.join(unknown)}")
    findings = lint_task(Path(task_dir), selected_rules=known - ignored)
    return [finding.model_dump(mode="json") for finding in findings]


def task_config_model() -> type[Any]:
    """Harbor's ``TaskConfig`` pydantic model."""
    from harbor.models.task.config import TaskConfig

    return TaskConfig


def validate_task_config(data: Mapping[str, Any]) -> tuple[Any | None, str | None]:
    """Validate parsed task.toml data with Harbor's model: ``(config, None)`` or ``(None, error)``."""
    from pydantic import ValidationError

    try:
        return task_config_model().model_validate(dict(data)), None
    except (ValidationError, ValueError, TypeError) as exc:
        return None, str(exc)


def strip_canary(text: str) -> str:
    """The instruction text as Harbor hands it to an agent (leading canary lines removed)."""
    from harbor.models.task.task import strip_canary as harbor_strip_canary

    return harbor_strip_canary(text)


def is_valid_task_dir(task_dir: Path) -> bool:
    """Harbor's own test of whether a directory is a runnable task."""
    from harbor.models.task.task import Task

    try:
        return bool(Task.is_valid_dir(task_dir))
    except Exception:  # Harbor's test itself failing means "not runnable".
        return False


def harbor_digest(task_dir: Path) -> str | None:
    """Harbor's content digest of a task, as recorded in each trial's ``lock.json``."""
    from harbor.publisher.packager import Packager

    try:
        digest, _files = Packager.compute_content_hash(Path(task_dir))
    except Exception:
        return None
    return f"sha256:{digest}"


# =============================================================================== trial records


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _phase_seconds(phase: Any) -> float | None:
    if not isinstance(phase, Mapping):
        return None
    start, end = _parse_time(phase.get("started_at")), _parse_time(phase.get("finished_at"))
    if start is None or end is None:
        return None
    return (end - start).total_seconds()


@dataclass(frozen=True, slots=True)
class TrialRecord:
    """What the gates need from one Harbor trial directory.

    ``status`` classifies the trial (``docs/harbor/jobs.md`` section 10):

    * ``ok``: valid reward, no exception;
    * ``graded_with_exception``: an exception that keeps the reward valid
      (for example ``AgentTimeoutError``, ``NonZeroAgentExitCodeError``);
    * ``invalid``: no valid reward (verifier or infrastructure failure);
    * ``incomplete``: no ``result.json`` (killed or never finished);
    * ``unreadable``: a ``result.json`` that does not parse.
    """

    trial_name: str
    trial_dir: str
    status: str
    task_name: str | None = None
    task_path: str | None = None
    task_digest: str | None = None
    agent: str | None = None
    rewards: Mapping[str, Any] | None = None
    reward_valid: bool = False
    exception_type: str | None = None
    exception_message: str | None = None
    durations: Mapping[str, float | None] = field(default_factory=dict)

    def reward(self, key: str = "reward") -> float | None:
        """The reward under ``key`` if the trial has a valid one."""
        if not self.reward_valid or not self.rewards:
            return None
        value = self.rewards.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        # NaN compares false with everything, so it would pass "== full" and "<= 0" checks.
        return float(value) if math.isfinite(value) else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "trial_name": self.trial_name,
            "trial_dir": self.trial_dir,
            "status": self.status,
            "task_name": self.task_name,
            "task_path": self.task_path,
            "task_digest": self.task_digest,
            "agent": self.agent,
            "rewards": dict(self.rewards) if self.rewards is not None else None,
            "reward_valid": self.reward_valid,
            "exception_type": self.exception_type,
            "exception_message": self.exception_message,
            "durations": dict(self.durations),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TrialRecord:
        return cls(
            trial_name=str(data["trial_name"]),
            trial_dir=str(data.get("trial_dir", "")),
            status=str(data["status"]),
            task_name=data.get("task_name"),
            task_path=data.get("task_path"),
            task_digest=data.get("task_digest"),
            agent=data.get("agent"),
            rewards=data.get("rewards"),
            reward_valid=bool(data.get("reward_valid", False)),
            exception_type=data.get("exception_type"),
            exception_message=data.get("exception_message"),
            durations=dict(data.get("durations") or {}),
        )


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_trial(trial_dir: Path) -> TrialRecord:
    """Read one trial directory (written by a job or by ``harbor trial regrade``)."""
    trial_dir = Path(trial_dir)
    digest = None
    lock_path = trial_dir / "lock.json"
    if lock_path.is_file():
        with contextlib.suppress(OSError, ValueError):
            task = (_read_json(lock_path) or {}).get("task") or {}
            digest = task.get("digest")
    result_path = trial_dir / "result.json"
    if not result_path.is_file():
        return TrialRecord(trial_dir.name, str(trial_dir), "incomplete", task_digest=digest)
    try:
        data = _read_json(result_path)
        if not isinstance(data, Mapping):
            raise ValueError("result.json is not an object")
    except (OSError, ValueError):
        return TrialRecord(trial_dir.name, str(trial_dir), "unreadable", task_digest=digest)
    verifier = data.get("verifier_result") or {}
    rewards = verifier.get("rewards") if isinstance(verifier, Mapping) else None
    exception = data.get("exception_info") or {}
    exception_type = exception.get("exception_type") if isinstance(exception, Mapping) else None
    # As cascadebench.harbor classifies: the stored flag must be the boolean true, and the
    # rewards a non-empty mapping of finite numbers (Harbor itself rejects anything else).
    reward_valid = (
        data.get("reward_valid") is True
        and isinstance(rewards, Mapping)
        and bool(rewards)
        and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in rewards.values()
        )
    )
    if exception_type is None:
        status = "ok" if reward_valid else "invalid"
    else:
        status = "graded_with_exception" if reward_valid else "invalid"
    durations = {
        phase: _phase_seconds(data.get(phase))
        for phase in ("environment_setup", "agent_setup", "agent_execution", "verifier")
    }
    durations["total"] = _phase_seconds(data)
    agent_info = data.get("agent_info") or {}
    task_id = data.get("task_id") or {}
    return TrialRecord(
        trial_name=str(data.get("trial_name") or trial_dir.name),
        trial_dir=str(trial_dir),
        status=status,
        task_name=data.get("task_name"),
        task_path=task_id.get("path") if isinstance(task_id, Mapping) else None,
        task_digest=digest,
        agent=agent_info.get("name") if isinstance(agent_info, Mapping) else None,
        rewards=dict(rewards) if isinstance(rewards, Mapping) else None,
        reward_valid=reward_valid,
        exception_type=exception_type,
        exception_message=(exception.get("exception_message") if exception_type else None),
        durations=durations,
    )


def load_trials(job_dir: Path, *, backend: str = "auto") -> list[TrialRecord]:
    """Every trial directory of a Harbor job, sorted by name.

    With ``backend`` ``auto`` or ``module`` and ``cascadebench.harbor``
    available, its loader classifies the trials (one classification for the
    whole project); otherwise the reader in this module does.
    """
    job_dir = Path(job_dir)
    if not job_dir.is_dir():
        return []
    if backend_name(backend) == "cascadebench.harbor":
        return [_from_module_record(r) for r in module_backend().load_trials(job_dir)]
    # Any trial marker counts (as in cascadebench.harbor): a trial killed before Harbor
    # wrote lock.json must still be counted, as incomplete, not silently dropped.
    markers = ("result.json", "config.json", "lock.json", "trial.log")
    trials = [
        load_trial(child)
        for child in sorted(job_dir.iterdir())
        if child.is_dir()
        and not child.is_symlink()
        and "__" in child.name
        and any((child / marker).exists() for marker in markers)
    ]
    return trials


# =============================================================================== execution


@dataclass(frozen=True, slots=True)
class JobRequest:
    """One Harbor job: a fixed list of task directories, one free agent.

    With the CLI backend several task directories must be exactly the
    subdirectories of one parent (Harbor then runs the parent as a dataset).
    """

    task_paths: tuple[Path, ...]
    agent: str
    job_name: str
    jobs_dir: Path
    n_concurrent: int
    n_samples: int = 1

    def __post_init__(self) -> None:
        if self.agent not in ALLOWED_AGENTS:
            raise ValueError(
                f"agent {self.agent!r} refused: only {sorted(ALLOWED_AGENTS)} may be run"
            )
        if self.n_concurrent < 1 or self.n_samples < 1:
            raise ValueError("n_concurrent and n_samples must be >= 1")
        if "/" in self.job_name or not self.job_name:
            raise ValueError(f"invalid job name {self.job_name!r}")
        paths = tuple(Path(p).resolve() for p in self.task_paths)
        if not paths:
            raise ValueError("a job needs at least one task directory")
        object.__setattr__(self, "task_paths", paths)

    @property
    def n_trials(self) -> int:
        return len(self.task_paths) * self.n_samples


@dataclass(frozen=True, slots=True)
class JobOutcome:
    """What happened to one Harbor job."""

    job_dir: Path
    returncode: int | None
    timed_out: bool
    wall_s: float
    log_path: Path
    trials: tuple[TrialRecord, ...]
    swept_projects: tuple[str, ...] = ()
    backend: str = "harbor-cli"

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


@dataclass(frozen=True, slots=True)
class RegradeOutcome:
    """What happened to one ``harbor trial regrade``."""

    source_trial: str
    returncode: int | None
    timed_out: bool
    wall_s: float
    trial: TrialRecord | None
    log_tail: str = ""


def _harbor_executable() -> str:
    candidate = Path(sys.executable).parent / "harbor"
    if candidate.is_file():
        return str(candidate)
    return "harbor"


def _clean_env(tmp_dir: Path) -> dict[str, str]:
    env = {key: os.environ[key] for key in _PASS_THROUGH if key in os.environ}
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = os.pathsep.join([venv_bin, env.get("PATH", "/usr/local/bin:/usr/bin:/bin")])
    env["HARBOR_TELEMETRY"] = "0"
    env["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    env["TMPDIR"] = str(tmp_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_cli(
    args: Sequence[str], *, tmp_dir: Path, cwd: Path, log_path: Path, timeout_s: float
) -> tuple[int | None, bool, float]:
    """Run ``harbor <args>``; return (returncode, timed_out, wall seconds)."""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    cwd.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    timed_out = False
    with log_path.open("ab") as log:
        log.write(f"$ harbor {' '.join(args)}\n".encode())
        log.flush()
        process = subprocess.Popen(
            [_harbor_executable(), *args],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=_clean_env(tmp_dir),
            cwd=cwd,
            start_new_session=True,
        )
        try:
            returncode: int | None = process.wait(timeout=timeout_s)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            timed_out = isinstance(exc, subprocess.TimeoutExpired)
            returncode = _stop(process)
            if not timed_out:
                raise
    return returncode, timed_out, time.monotonic() - started


def _stop(process: subprocess.Popen[bytes]) -> int | None:
    """One SIGINT to the process group, a grace period, then SIGKILL as a last resort."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGINT)
    try:
        return process.wait(timeout=_STOP_GRACE_S)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        return process.wait()


def _docker(*args: str, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def find_trial_projects(trial_names: Iterable[str]) -> list[str]:
    """Compose projects of the given trials that still have a container or a network.

    The same name rule as :func:`sweep_trial_projects` (``<trial name, lower case>__``), but
    nothing is removed.  A trial that Harbor tore down cleanly leaves none.
    """
    prefixes = tuple(f"{name.lower()}__" for name in trial_names)
    if not prefixes:
        return []
    found: set[str] = set()
    containers = _docker("ps", "-a", "--format", '{{.Label "com.docker.compose.project"}}')
    networks = _docker("network", "ls", "--format", '{{.Label "com.docker.compose.project"}}')
    for listing in (containers, networks):
        found.update(line.strip() for line in listing.stdout.splitlines() if line.strip())
    return sorted(project for project in found if project.startswith(prefixes))


def sweep_trial_projects(trial_names: Iterable[str]) -> list[str]:
    """Remove the Compose projects (containers, networks, images) of the given trials.

    Only projects whose name starts with ``<trial name, lower case>__`` are
    touched, so other users' containers are never affected.  Used only after
    a job ended abnormally (timeout, kill); Harbor tears down normal trials.
    """
    prefixes = tuple(f"{name.lower()}__" for name in trial_names)
    if not prefixes:
        return []
    listing = _docker("ps", "-a", "--format", '{{.Label "com.docker.compose.project"}}')
    projects = sorted({line.strip() for line in listing.stdout.splitlines() if line.strip()})
    removed = []
    for project in projects:
        if project.startswith(prefixes):
            _docker(
                "compose", "-p", project, "down", "--rmi", "local", "--volumes",
                "--remove-orphans", timeout=300.0,
            )  # fmt: skip
            removed.append(project)
    return removed


def module_backend() -> Any | None:
    """``cascadebench.harbor`` (the project's job launcher) if it is importable and complete."""
    try:
        module = importlib.import_module("cascadebench.harbor")
    except ImportError:
        return None
    needed = ("JobSpec", "run_job", "load_trials", "load_trial", "TrialStatus")
    return module if all(hasattr(module, name) for name in needed) else None


def backend_name(choice: str = "auto") -> str:
    """The backend ``run_job`` uses for ``choice`` (``auto``, ``module`` or ``cli``)."""
    if choice == "cli":
        return "harbor-cli"
    if module_backend() is not None:
        return "cascadebench.harbor"
    if choice == "module":
        raise RuntimeError("settings.harbor_backend = 'module' but cascadebench.harbor is unusable")
    return "harbor-cli"


_MODULE_STATUS: Final = {
    "VALID": "ok",
    "GRADED_ERROR": "graded_with_exception",
    "INFRA_ERROR": "invalid",
    "CANCELLED": "invalid",
    "KILLED": "incomplete",
    "DAMAGED": "unreadable",
}


def _from_module_record(record: Any) -> TrialRecord:
    """Convert a ``cascadebench.harbor.TrialRecord`` into this module's record."""
    status = getattr(record.status, "value", str(record.status))
    rewards = dict(record.rewards or {})
    return TrialRecord(
        trial_name=record.trial_name,
        trial_dir=str(record.trial_dir),
        status=_MODULE_STATUS.get(status, "unreadable"),
        task_name=record.task_name,
        task_path=record.task_path,
        task_digest=record.task_digest,
        agent=record.agent,
        rewards=rewards or None,
        reward_valid=bool(record.reward_valid),
        exception_type=record.exception_type,
        exception_message=record.exception_message,
        durations={
            "environment_setup": record.environment_setup_s,
            "agent_setup": record.agent_setup_s,
            "agent_execution": record.agent_execution_s,
            "verifier": record.verifier_s,
            "total": record.duration_s,
        },
    )


def _run_job_module(
    module: Any, request: JobRequest, *, tmp_dir: Path, timeout_s: float
) -> JobOutcome:
    spec = module.JobSpec(
        task_paths=request.task_paths,
        agent=request.agent,
        job_name=request.job_name,
        jobs_dir=request.jobs_dir.resolve(),
        n_concurrent=request.n_concurrent,
        n_samples=request.n_samples,
    )
    # A private TMPDIR per job: the launcher requires its working directory there to be empty.
    outcome = module.run_job(spec, tmp_dir=Path(tmp_dir) / request.job_name, timeout_s=timeout_s)
    return JobOutcome(
        job_dir=Path(outcome.job_dir),
        returncode=outcome.exit_code,
        timed_out=bool(outcome.timed_out),
        wall_s=float(outcome.duration_s),
        log_path=Path(outcome.log_path),
        trials=tuple(_from_module_record(r) for r in outcome.trials),
        swept_projects=tuple(getattr(outcome.sweep, "removed", ()) or ()),
        backend="cascadebench.harbor",
    )


def run_job(
    request: JobRequest, *, tmp_dir: Path, cwd: Path, timeout_s: float, backend: str = "auto"
) -> JobOutcome:
    """Run one Harbor job and read its trials.

    ``backend``: ``auto`` uses ``cascadebench.harbor.run_job`` when that module
    is importable and falls back to invoking the CLI here; ``module`` and
    ``cli`` force one or the other.
    """
    if backend_name(backend) == "cascadebench.harbor":
        return _run_job_module(module_backend(), request, tmp_dir=tmp_dir, timeout_s=timeout_s)
    return _run_job_cli(request, tmp_dir=tmp_dir, cwd=cwd, timeout_s=timeout_s)


def _cli_path(request: JobRequest) -> Path:
    if len(request.task_paths) == 1:
        return request.task_paths[0]
    parent = request.task_paths[0].parent
    children = {p for p in parent.iterdir() if p.is_dir() and not p.name.startswith(".")}
    if children != set(request.task_paths):
        raise ValueError(
            "the CLI backend runs several tasks only as all subdirectories of one parent"
        )
    return parent


def _run_job_cli(request: JobRequest, *, tmp_dir: Path, cwd: Path, timeout_s: float) -> JobOutcome:
    jobs_dir = request.jobs_dir.resolve()
    jobs_dir.mkdir(parents=True, exist_ok=True)
    job_dir = jobs_dir / request.job_name
    log_path = jobs_dir / f"{request.job_name}.console.log"
    args = [
        "run",
        "-p", str(_cli_path(request)),
        "-a", request.agent,
        "-o", str(jobs_dir),
        "--job-name", request.job_name,
        "-n", str(request.n_concurrent),
        "-k", str(request.n_samples),
        "-y",
        "--quiet",
    ]  # fmt: skip
    returncode, timed_out, wall = _run_cli(
        args, tmp_dir=tmp_dir, cwd=cwd, log_path=log_path, timeout_s=timeout_s
    )
    trials = load_trials(job_dir)
    swept: list[str] = []
    if timed_out or returncode not in (0, None):
        swept = sweep_trial_projects(t.trial_name for t in trials)
    return JobOutcome(
        job_dir=job_dir,
        returncode=returncode,
        timed_out=timed_out,
        wall_s=wall,
        log_path=log_path,
        trials=tuple(trials),
        swept_projects=tuple(swept),
    )


def regrade_trial(
    trial_dir: Path,
    task_path: Path,
    *,
    out_dir: Path,
    trial_name: str,
    tmp_dir: Path,
    cwd: Path,
    timeout_s: float,
) -> RegradeOutcome:
    """``harbor trial regrade``: re-run only the verifier on a recorded trial's artifacts."""
    out_dir = out_dir.resolve()
    log_path = out_dir / f"{trial_name}.console.log"
    args = [
        "trial", "regrade", str(Path(trial_dir).resolve()),
        "-p", str(Path(task_path).resolve()),
        "-o", str(out_dir),
        "--trial-name", trial_name,
    ]  # fmt: skip
    returncode, timed_out, wall = _run_cli(
        args, tmp_dir=tmp_dir, cwd=cwd, log_path=log_path, timeout_s=timeout_s
    )
    new_dir = out_dir / trial_name
    trial = load_trial(new_dir) if (new_dir / "result.json").is_file() else None
    if timed_out or returncode not in (0, None):
        sweep_trial_projects([trial_name])
    tail = ""
    with contextlib.suppress(OSError):
        tail = "\n".join(log_path.read_text(errors="replace").splitlines()[-15:])
    return RegradeOutcome(
        source_trial=Path(trial_dir).name,
        returncode=returncode,
        timed_out=timed_out,
        wall_s=wall,
        trial=trial,
        log_tail=tail,
    )


def dry_run_count(path: Path, *, tmp_dir: Path, cwd: Path, log_path: Path) -> int | None:
    """Trials ``harbor run -p PATH -a nop --dry-run`` would plan, or None if it failed."""
    args = ["run", "-p", str(Path(path).resolve()), "-a", "nop", "--dry-run", "-y"]
    before = log_path.stat().st_size if log_path.exists() else 0
    returncode, _timed_out, _wall = _run_cli(
        args, tmp_dir=tmp_dir, cwd=cwd, log_path=log_path, timeout_s=300.0
    )
    with log_path.open("rb") as handle:
        handle.seek(before)
        output = handle.read().decode(errors="replace")
    match = _DRY_RUN_RE.search(output)
    if returncode != 0 or match is None:
        return None
    return int(match.group(1))
