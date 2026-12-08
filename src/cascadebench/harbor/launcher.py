"""Run one Harbor job as a supervised subprocess: :func:`run_job`.

What :func:`run_job` guarantees (docs/harbor/jobs.md section 10, "Own the
process lifecycle"):

* **A lock of our own per job directory.**  Harbor has none; two processes on
  one job directory would both delete and re-run trials.  The lock is an
  ``flock`` on ``<jobs_dir>/<job_name>.lock`` that the Harbor process inherits,
  so it is held for as long as *either* this process *or* Harbor is alive.  A
  second :func:`run_job` on the same job fails fast with :class:`JobLockedError`.
* **Its own session and process group**, ``stdin`` from ``/dev/null``, the
  flags ``--job-name -o -n -k -y --quiet`` always given, and the working
  directory set to an empty directory under ``tmp_dir`` (Harbor silently loads
  ``./.env.local`` from its working directory, agents.md 6.5).
* **A clean environment built from scratch** (:func:`~cascadebench.harbor.env.build_child_env`).
* **Harbor dies with us.**  The child is started under ``setpriv --pdeathsig
  INT`` (or the same ``prctl`` call made directly when ``setpriv`` is missing),
  so if this process is killed, Harbor receives one SIGINT and tears down its
  containers instead of running on unsupervised.
* **Stop means exactly one SIGINT** to the process group, then waiting
  ``stop_grace_s`` for Harbor's teardown, then SIGKILL only as a last resort.
  The same happens on ``timeout_s`` and if this thread is interrupted
  (``KeyboardInterrupt``) while waiting.
* **Afterwards the job's orphaned Compose projects are swept** by label
  (:mod:`cascadebench.harbor.compose`), every time, before the lock is released.
* **The exit code is recorded, never trusted**: :class:`JobOutcome` carries the
  trial records read from disk (:func:`~cascadebench.harbor.trials.load_trials`).

Paid jobs (routes ``direct`` and ``gateway``, see :mod:`cascadebench.harbor.routes`) are
refused (:class:`PaidJobRefusedError`) unless the caller passes ``allow_paid=True`` and the
proof their route needs:

* ``direct`` agents: the budget ``permit`` and ``ledger`` of an open reservation for exactly
  this job's ``direct`` trials (one ledger unit per trial, every one still open, the
  reservation's note naming the job; checked with
  :func:`cascadebench.budget.require_job_reservation` right before launch).
* ``gateway`` agents: a :class:`GatewayAttestation`, the runner's proof that the
  spend-bounding gateway is up, not halted, and tied to this ledger and experiment.  The
  gateway reserves per request itself, so no per-trial reservation exists; the per-run token
  is read from the attestation's token file (mode 0600) at launch and put into Harbor's
  environment under the agent's key name.

``allow_paid=True`` alone launches nothing.  Paid jobs are also refused when a task or the
overlay interpolates variables of Harbor's environment (:mod:`cascadebench.harbor.hostenv`),
and only the allow-listed variables of the env file reach Harbor
(:attr:`JobSpec.env_file_names`).  Settling the reservation afterwards is the caller's job.
``local`` jobs cost nothing: they need no permit, no ledger and no env file; Harbor's
environment gets only the literal dummy key of the agent's spec.  ``free`` jobs are
unaffected by all of this.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import fcntl
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from cascadebench.budget import Ledger, SpendNotAuthorized, SpendPermit, require_job_reservation
from cascadebench.harbor.compose import SweepReport, sweep_job_orphans
from cascadebench.harbor.env import EnvFileError, build_child_env, parse_env_file
from cascadebench.harbor.hostenv import find_host_interpolation
from cascadebench.harbor.spec import JobSpec, harbor_command, harbor_config
from cascadebench.harbor.trials import TrialRecord, TrialStatus, load_trials

_LOG = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_STOP_GRACE_S",
    "GatewayAttestation",
    "JobLockedError",
    "JobOutcome",
    "PaidJobRefusedError",
    "harbor_version",
    "job_is_locked",
    "job_lock_path",
    "job_paths",
    "kill_orphaned_harbor",
    "resolve_harbor_bin",
    "run_job",
    "wait_job_unlocked",
]

#: Seconds to wait for Harbor's teardown after the one SIGINT before escalating to SIGKILL.
DEFAULT_STOP_GRACE_S: Final = 180.0
_KILL_WAIT_S: Final = 30.0
_PR_SET_PDEATHSIG: Final = 1


class JobLockedError(RuntimeError):
    """Another process (a runner or an orphaned Harbor) holds the job's lock."""


class PaidJobRefusedError(PermissionError):
    """A job with a paid agent was started without ``allow_paid=True`` and the proof its route
    needs (a budget permit for exactly its ``direct`` trials, a gateway attestation for its
    ``gateway`` trials), or on a task that reads Harbor's environment."""


@dataclass(frozen=True)
class GatewayAttestation:
    """The runner's proof that a spend-bounding gateway can take this job's requests.

    Made by the runner right before a batch (``cascadebench.runner.gateway_client``): the
    gateway at ``base_url`` answered its status check, is not halted, serves ``experiment`` on
    ``ledger``, and has room under its ceiling for the batch.  :func:`run_job` refuses a
    ``gateway`` job without one (or with an old one, or one for another URL), reads the
    per-run token from ``token_file`` and hands it to Harbor under the agent's key name.  The
    token itself is never held here.
    """

    base_url: str
    experiment: str
    ledger: str
    session: str
    token_file: Path
    checked_at: datetime
    available_under_ceiling_usd: str
    max_age_s: float = 900.0

    def fresh(self, now: datetime | None = None) -> bool:
        """Whether the check is young enough to launch on (``max_age_s`` seconds)."""
        moment = now or datetime.now(UTC)
        return 0 <= (moment - self.checked_at).total_seconds() <= self.max_age_s


def read_gateway_token(token_file: Path) -> str:
    """The gateway's per-run token, read from its file (which must be private to the owner).

    Raises:
        PaidJobRefusedError: The file is missing, empty, multi-line, or readable by others.
    """
    try:
        mode = token_file.stat().st_mode & 0o777
        text = token_file.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PaidJobRefusedError(
            f"cannot read the gateway token file {token_file}: {exc}"
        ) from exc
    if mode & 0o077:
        raise PaidJobRefusedError(
            f"the gateway token file {token_file} is readable by others (mode {mode:o}); refusing"
        )
    if not text or "\n" in text or len(text) < 8:
        raise PaidJobRefusedError(f"the gateway token file {token_file} does not hold one token")
    return text


@dataclass(frozen=True)
class JobOutcome:
    """What happened to one :func:`run_job` call.

    ``exit_code`` is Harbor's (negative for a signal); it is recorded, not
    interpreted: Harbor exits 0 with failed trials and 130 after a SIGINT.
    ``trials`` were read from disk after Harbor exited.
    """

    spec: JobSpec
    job_dir: Path
    command: tuple[str, ...]
    exit_code: int | None
    stopped: bool
    timed_out: bool
    killed: bool
    started_at: datetime
    finished_at: datetime
    log_path: Path
    config_path: Path
    trials: tuple[TrialRecord, ...]
    sweep: SweepReport
    existed_before: bool

    @property
    def duration_s(self) -> float:
        """Wall-clock seconds from launch to the end of the sweep."""
        return (self.finished_at - self.started_at).total_seconds()

    @property
    def started(self) -> bool:
        """Whether Harbor got as far as writing the job's ``config.json``."""
        return (self.job_dir / "config.json").is_file()

    def counts(self) -> dict[TrialStatus, int]:
        """Number of trials per status (every status present)."""
        tally = Counter(trial.status for trial in self.trials)
        return {status: tally.get(status, 0) for status in TrialStatus}


# --------------------------------------------------------------------------- paths and locks


def job_paths(jobs_dir: Path, job_name: str) -> dict[str, Path]:
    """The files :func:`run_job` keeps next to (never inside) a job directory."""
    return {
        "job_dir": jobs_dir / job_name,
        "lock": jobs_dir / f"{job_name}.lock",
        "config": jobs_dir / f"{job_name}.harbor-config.json",
        "log": jobs_dir / f"{job_name}.harbor.log",
        "pid": jobs_dir / f"{job_name}.harbor.pid.json",
    }


def job_lock_path(jobs_dir: str | Path, job_name: str) -> Path:
    """``<jobs_dir>/<job_name>.lock``."""
    return job_paths(Path(jobs_dir), job_name)["lock"]


def _try_lock(path: Path) -> int | None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


def job_is_locked(jobs_dir: str | Path, job_name: str) -> bool:
    """Whether a runner or a Harbor process currently holds the job's lock."""
    fd = _try_lock(job_lock_path(jobs_dir, job_name))
    if fd is None:
        return True
    os.close(fd)
    return False


def wait_job_unlocked(
    jobs_dir: str | Path, job_name: str, *, timeout_s: float, poll_s: float = 1.0
) -> bool:
    """Wait until nobody holds the job's lock; return whether that happened in time."""
    deadline = time.monotonic() + max(0.0, timeout_s)
    while True:
        if not job_is_locked(jobs_dir, job_name):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll_s)


def kill_orphaned_harbor(jobs_dir: str | Path, job_name: str) -> bool:
    """Last resort for a Harbor process whose runner died and that did not exit.

    Reads ``<job_name>.harbor.pid.json``; if that process is still alive and
    its command line is a ``harbor run`` of this job (so a reused pid is never
    hit), its process group gets SIGKILL.  It already received its one SIGINT
    from the parent-death signal.  Returns whether a signal was sent.
    """
    pid_file = job_paths(Path(jobs_dir), job_name)["pid"]
    try:
        record = json.loads(pid_file.read_text(encoding="utf-8"))
        pid = int(record["pid"])
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except (OSError, ValueError, KeyError, TypeError):
        return False
    words = [part.decode("utf-8", "replace") for part in cmdline]
    if "run" not in words or job_name not in words or not any("harbor" in w for w in words):
        return False
    _signal_group(pid, signal.SIGKILL)
    return True


# --------------------------------------------------------------------------- executables


def resolve_harbor_bin(path_env: str | None = None) -> str:
    """The ``harbor`` executable: next to the running interpreter, else on ``PATH``."""
    beside = Path(sys.executable).parent / "harbor"
    if beside.is_file() and os.access(beside, os.X_OK):
        return str(beside)
    found = shutil.which("harbor", path=path_env)
    if found is None:
        raise FileNotFoundError("cannot find the harbor executable (is the venv active?)")
    return found


def harbor_version() -> str | None:
    """The installed Harbor version, or ``None``."""
    try:
        from importlib.metadata import version

        return version("harbor")
    except Exception:
        return None


def _pdeathsig_preexec() -> Any:
    """A ``preexec_fn`` that asks the kernel to send SIGINT when our thread dies."""
    libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    prctl = libc.prctl
    parent = os.getpid()

    def preexec() -> None:  # runs in the child between fork and exec: keep it minimal
        prctl(_PR_SET_PDEATHSIG, signal.SIGINT, 0, 0, 0)
        if os.getppid() != parent:
            os.kill(os.getpid(), signal.SIGINT)

    return preexec


def _now() -> datetime:
    return datetime.now(UTC)


def _write_json_atomic(path: Path, data: Any) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


# --------------------------------------------------------------------------- run_job


def _signal_group(pgid: int, signum: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signum)


def _stop(proc: subprocess.Popen[bytes], grace_s: float, *, interrupt: bool = True) -> bool:
    """Send the one SIGINT, wait for teardown, SIGKILL if needed; return whether we killed.

    ``interrupt=False`` only waits and escalates: for a process that already got its SIGINT
    (a second SIGINT makes Harbor abandon its teardown and orphan containers, jobs.md 3.8).
    """
    if interrupt:
        _signal_group(proc.pid, signal.SIGINT)
    try:
        proc.wait(timeout=grace_s)
        return False
    except subprocess.TimeoutExpired:
        pass
    _signal_group(proc.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=_KILL_WAIT_S)
    return True


def _check_gateway_job(spec: JobSpec, gateway: GatewayAttestation | None) -> None:
    """The proof a ``gateway`` job needs: a fresh attestation for the agents' URL."""
    if not isinstance(gateway, GatewayAttestation):
        raise PaidJobRefusedError(
            f"job {spec.job_name} has a gateway agent; allow_paid=True is not enough: pass the"
            " GatewayAttestation of a running, not halted gateway (the experiment runner makes"
            " one right before every batch)"
        )
    if not gateway.fresh():
        raise PaidJobRefusedError(
            f"job {spec.job_name}: the gateway attestation is older than {gateway.max_age_s:g} s"
        )
    for agent in spec.gateway_agents:
        if agent.base_url is None or agent.base_url.rstrip("/") != gateway.base_url.rstrip("/"):
            raise PaidJobRefusedError(
                f"job {spec.job_name}: agent {agent.name!r} points at {agent.base_url!r}, but the"
                f" attested gateway is {gateway.base_url!r}"
            )
    read_gateway_token(gateway.token_file)  # refuses an unreadable or world-readable token file


def _check_paid_job(
    spec: JobSpec,
    permit: SpendPermit | None,
    ledger: Ledger | None,
    gateway: GatewayAttestation | None = None,
) -> None:
    """Everything a paid job must satisfy before anything is created or started."""
    refs = [
        ref
        for task in spec.task_paths
        for ref in find_host_interpolation(task, extra_compose=spec.extra_compose)
    ]
    if spec.reserved_agents:
        if spec.env_file is None:  # JobSpec already refuses this; never launch on a guess
            raise PaidJobRefusedError(f"job {spec.job_name} is paid but has no env_file")
        secrets = parse_env_file(spec.env_file)
        for agent in spec.reserved_agents:
            # The selected key must come from the experiment's env file.  Otherwise Harbor would
            # take whatever else the child environment holds under that name (HOME, PATH,
            # DOCKER_HOST, ...) and send it to the provider as the key.
            if agent.api_key_name not in secrets:
                raise EnvFileError(
                    f"agent {agent.name!r} selects its key with api_key_name"
                    f" {agent.api_key_name!r}, which the env file {spec.env_file} does not define"
                )
        missing = sorted(name for name in spec.env_allow if name not in secrets)
        if missing:
            raise EnvFileError(
                f"env_allow names {missing}, which the env file {spec.env_file} does not define"
            )
    if refs:
        raise PaidJobRefusedError(
            f"job {spec.job_name} is paid and its tasks read variables of Harbor's environment"
            " (which holds the experiment key or the gateway token): "
            + "; ".join(sorted({ref.describe() for ref in refs}))
        )
    if spec.gateway_agents:
        _check_gateway_job(spec, gateway)
    if not spec.reserved_agents:
        return
    if permit is None or ledger is None:
        raise PaidJobRefusedError(
            f"job {spec.job_name} has a paid agent; allow_paid=True is not enough: pass the"
            " budget permit and the ledger of an open reservation for exactly this job's paid"
            " trials (the experiment runner does)"
        )
    if not isinstance(permit, SpendPermit) or not isinstance(ledger, Ledger):
        raise PaidJobRefusedError("permit must be a SpendPermit and ledger a Ledger")
    if len(permit.estimates) != spec.n_paid_trials:
        raise PaidJobRefusedError(
            f"job {spec.job_name} has {spec.n_paid_trials} paid trial(s) but the permit reserves"
            f" {len(permit.estimates)} unit(s); one reservation per paid trial is required"
        )
    try:
        require_job_reservation(ledger, permit, tuple(permit.estimates), job=spec.job_name)
    except SpendNotAuthorized as exc:
        raise PaidJobRefusedError(f"job {spec.job_name}: {exc}") from exc


def run_job(
    spec: JobSpec,
    *,
    tmp_dir: Path,
    stop_event: threading.Event | None = None,
    log_path: Path | None = None,
    timeout_s: float | None = None,
    allow_paid: bool = False,
    harbor_bin: str | Path | None = None,
    docker: str = "docker",
    stop_grace_s: float = DEFAULT_STOP_GRACE_S,
    poll_s: float = 0.5,
    parent_env: dict[str, str] | None = None,
    permit: SpendPermit | None = None,
    ledger: Ledger | None = None,
    gateway: GatewayAttestation | None = None,
) -> JobOutcome:
    """Run ``spec`` with Harbor and return what happened.

    Args:
        spec: The job.
        tmp_dir: ``TMPDIR`` of the Harbor process (a directory on disk that
            the caller owns; created if missing).  Harbor's working directory
            is the empty subdirectory ``harbor-cwd`` of it.
        stop_event: When set, the job is stopped (one SIGINT, see the module
            docstring); ``JobOutcome.stopped`` is then true.
        log_path: Where Harbor's stdout and stderr go (default
            ``<jobs_dir>/<job_name>.harbor.log``, appended).
        timeout_s: Stop the job after this many seconds.
        allow_paid: Must be true for a job with a paid agent (and is not
            enough on its own: see ``permit``).
        harbor_bin: The ``harbor`` executable (default: :func:`resolve_harbor_bin`).
        docker: The ``docker`` executable used by the orphan sweep.
        stop_grace_s: Seconds allowed for Harbor's teardown after SIGINT.
        poll_s: How often the process and ``stop_event`` are checked.
        parent_env: Where ``HOME``/``PATH``/``LANG``/``TERM``/``DOCKER_*`` are
            taken from (default ``os.environ``).
        permit: For a job with ``direct`` agents, the budget gate's permit: it must
            reserve exactly one ledger unit per ``direct`` trial of the job
            (:attr:`JobSpec.n_paid_trials`), all still open, and its
            reservation's note must name the job.  Ignored otherwise.
        ledger: The ledger that holds ``permit``'s reservation (``direct`` agents).
        gateway: For a job with ``gateway`` agents, the :class:`GatewayAttestation` of the
            gateway they point at.  Ignored otherwise.

    Raises:
        PaidJobRefusedError: A paid job without ``allow_paid``, without a
            permit and ledger that pass
            :func:`~cascadebench.budget.require_job_reservation` for exactly
            its paid trials, or on a task that reads Harbor's environment.
        JobLockedError: The job directory is in use.
        FileNotFoundError: A task directory, the env file, the overlay or the
            Harbor executable does not exist.
        EnvFileError: The env file is malformed, defines a forbidden name, or
            does not define the ``api_key_name`` of a paid agent or a name of
            ``env_allow``.
    """
    if spec.paid and not allow_paid:
        raise PaidJobRefusedError(
            f"job {spec.job_name} has a paid agent; run it through the experiment runner,"
            " which passes the budget gate first"
        )
    for task in spec.task_paths:
        if not (task / "task.toml").is_file():
            raise FileNotFoundError(f"not a task directory (no task.toml): {task}")
    for extra in (spec.extra_compose, spec.env_file):
        if extra is not None and not extra.is_file():
            raise FileNotFoundError(f"file not found: {extra}")
    if spec.paid:
        _check_paid_job(spec, permit, ledger, gateway)
    harbor_config(spec)  # the last look at the document: every route rule, before anything starts

    paths = job_paths(spec.jobs_dir, spec.job_name)
    tmp = Path(tmp_dir).absolute()
    cwd = tmp / "harbor-cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    if any(cwd.iterdir()):
        raise FileExistsError(f"Harbor's working directory must be empty: {cwd}")
    bin_path = str(harbor_bin) if harbor_bin is not None else resolve_harbor_bin()
    extra_env = dict(spec.local_env)
    if spec.gateway_agents:
        assert gateway is not None  # _check_paid_job refused the job otherwise
        token = read_gateway_token(gateway.token_file)
        extra_env.update(dict.fromkeys(spec.gateway_key_names, token))
    env = build_child_env(
        tmp_dir=tmp,
        env_file=spec.env_file if spec.reserved_agents else None,
        parent_env=parent_env,
        extra_path=Path(bin_path).parent,
        env_allow=spec.env_file_names if spec.reserved_agents else (),
        extra_env=extra_env,
    )
    log = Path(log_path) if log_path is not None else paths["log"]
    log.parent.mkdir(parents=True, exist_ok=True)

    lock_fd = _try_lock(paths["lock"])
    if lock_fd is None:
        raise JobLockedError(
            f"job {spec.job_dir} is locked by another runner or a Harbor process that is"
            " still tearing down"
        )
    try:
        existed = paths["job_dir"].exists()
        _write_json_atomic(paths["config"], harbor_config(spec))
        argv = harbor_command(spec, config_path=paths["config"], harbor_bin=bin_path)
        setpriv = shutil.which("setpriv", path=env["PATH"])
        preexec = None
        if setpriv is not None:
            argv = [setpriv, "--pdeathsig", "INT", "--", *argv]
        else:
            preexec = _pdeathsig_preexec()
        started = _now()
        stopped = timed_out = killed = False
        if stop_event is not None and stop_event.is_set():
            # Asked to stop before anything was started: launch nothing.
            return JobOutcome(
                spec=spec,
                job_dir=paths["job_dir"],
                command=tuple(argv),
                exit_code=None,
                stopped=True,
                timed_out=False,
                killed=False,
                started_at=started,
                finished_at=_now(),
                log_path=log,
                config_path=paths["config"],
                trials=tuple(load_trials(paths["job_dir"])),
                sweep=SweepReport(),
                existed_before=existed,
            )
        with log.open("ab") as log_handle:
            log_handle.write(
                f"\n=== {started.isoformat()} run_job {spec.job_name}: {' '.join(argv)}\n".encode()
            )
            log_handle.flush()
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                cwd=cwd,
                env=env,
                start_new_session=True,
                pass_fds=(lock_fd,),
                preexec_fn=preexec,
            )
        _write_json_atomic(
            paths["pid"],
            {"pid": proc.pid, "pgid": proc.pid, "started_at": started.isoformat(), "argv": argv},
        )
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        interrupted = False
        try:
            while proc.poll() is None:
                if stop_event is not None and stop_event.is_set():
                    stopped = True
                elif deadline is not None and time.monotonic() >= deadline:
                    stopped = timed_out = True
                if stopped:
                    interrupted = True
                    killed = _stop(proc, stop_grace_s)
                    break
                if stop_event is not None:
                    stop_event.wait(poll_s)
                else:
                    time.sleep(poll_s)
        except BaseException:
            # Interrupted while supervising: stop Harbor properly before propagating.  If it
            # already got its one SIGINT (we were interrupted during its teardown), only wait
            # and escalate.
            if proc.poll() is None:
                _stop(proc, stop_grace_s, interrupt=not interrupted)
            sweep_job_orphans(
                paths["job_dir"], task_paths=spec.task_paths, tmp_dir=tmp, docker=docker
            )
            raise
        exit_code = proc.poll()
        sweep = sweep_job_orphans(
            paths["job_dir"], task_paths=spec.task_paths, tmp_dir=tmp, docker=docker
        )
        trials = tuple(load_trials(paths["job_dir"]))
        finished = _now()
    finally:
        os.close(lock_fd)
    with contextlib.suppress(OSError):
        paths["pid"].unlink()
    return JobOutcome(
        spec=spec,
        job_dir=paths["job_dir"],
        command=tuple(argv),
        exit_code=exit_code,
        stopped=stopped,
        timed_out=timed_out,
        killed=killed,
        started_at=started,
        finished_at=finished,
        log_path=log,
        config_path=paths["config"],
        trials=trials,
        sweep=sweep,
        existed_before=existed,
    )
