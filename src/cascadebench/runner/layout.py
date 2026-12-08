"""The run directory: where everything about one experiment lives, and its manifest.

Layout::

    <run_dir>/
      spec.json              the experiment spec, frozen at creation (canonical JSON)
      manifest.json          provenance, written once (see build_manifest)
      journal.jsonl          cascadebench.checkpoint.RunJournal of the units (+ .lock)
      events.jsonl           cascadebench.eventlog.EventLog (+ .lock)
      results.jsonl          one line per finished unit (rewritten after every batch)
      plan.json              the design: planned tasks x conditions x attempts, every unit's
                             state, unbalanced blocks (rewritten with results.jsonl)
      runner.lock            held by the runner invocation working on this directory; holds
                             its owner (pid, process start time, session) while held
      stop.request           written by request_stop(); the runner stops gracefully
      tasks/<digest>/<name>/ immutable task snapshots
      overlays/<sha256>.yaml immutable copy of the Compose overlay, if any
      batches/<job>.json     one manifest per batch (Harbor job), written before launch
      jobs/<job>/            Harbor job directories (never written to by the runner)
      jobs/<job>.lock, .harbor-config.json, .harbor.log   kept next to, not inside, each job
      tmp/<job>/             TMPDIR of the Harbor process of a batch; removed afterwards

Nothing is ever written inside a Harbor job directory (Harbor's resume deletes
foreign subdirectories, jobs.md 5.2), and job directories are never modified
after Harbor exits.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import platform
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from cascadebench.config import Settings, fingerprint_payload, settings_fingerprint
from cascadebench.eventlog import to_jsonable
from cascadebench.harbor import harbor_version, task_network_isolated
from cascadebench.runner.snapshot import TaskSnapshot
from cascadebench.runner.spec import ExperimentSpec, spec_hash

__all__ = [
    "MANIFEST_FORMAT",
    "RunLockedError",
    "RunPaths",
    "build_manifest",
    "git_state",
    "hardware_summary",
    "lock_owner",
    "process_start_ticks",
    "read_json",
    "run_lock",
    "utc_now",
    "write_json_atomic",
]

MANIFEST_FORMAT: Final = 1


class RunLockedError(RuntimeError):
    """Another runner invocation is working on this run directory."""


def utc_now() -> datetime:
    """The current time, UTC."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class RunPaths:
    """Paths inside one run directory."""

    root: Path
    events_filename: str = "events.jsonl"

    @property
    def spec(self) -> Path:
        return self.root / "spec.json"

    @property
    def manifest(self) -> Path:
        return self.root / "manifest.json"

    @property
    def journal(self) -> Path:
        return self.root / "journal.jsonl"

    @property
    def events(self) -> Path:
        return self.root / self.events_filename

    @property
    def results(self) -> Path:
        return self.root / "results.jsonl"

    @property
    def lock(self) -> Path:
        return self.root / "runner.lock"

    @property
    def tasks(self) -> Path:
        return self.root / "tasks"

    @property
    def overlays(self) -> Path:
        return self.root / "overlays"

    @property
    def batches(self) -> Path:
        return self.root / "batches"

    @property
    def jobs(self) -> Path:
        return self.root / "jobs"

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    @property
    def plan(self) -> Path:
        return self.root / "plan.json"

    @property
    def stop_request(self) -> Path:
        return self.root / "stop.request"

    def batch_manifest(self, job_name: str) -> Path:
        return self.batches / f"{job_name}.json"


def write_json_atomic(path: Path, data: Any) -> None:
    """Write ``data`` as JSON to ``path`` atomically (temporary file, fsync, rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    payload = json.dumps(to_jsonable(data), indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    with tmp.open("w", encoding="ascii") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)


def read_json(path: Path) -> Any:
    """Read a JSON file written by :func:`write_json_atomic`."""
    return json.loads(path.read_text(encoding="utf-8"))


def process_start_ticks(pid: int) -> int | None:
    """The start time of process ``pid`` (``/proc/<pid>/stat`` field 22), or ``None``.

    Together with the pid it identifies a process even after the pid is reused.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _read_owner(path: Path) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if not text.strip():
        return None
    try:
        owner = json.loads(text)
    except ValueError:
        return None
    return owner if isinstance(owner, dict) else None


def lock_owner(run_dir: str | os.PathLike[str]) -> dict[str, Any] | None:
    """Who holds the run directory's lock right now, or ``None`` if nobody does.

    Read from the lock file (``pid``, ``pid_start_ticks``, ``session``,
    ``purpose``, ``acquired_at``), which the holder writes when it takes the
    lock and empties when it releases it.  A record left by a process that was
    killed is recognised as stale (that pid is gone, or now belongs to a process
    with another start time) and gives ``None``.  The lock itself is never
    touched, so calling this cannot make a starting runner fail.
    """
    owner = _read_owner(Path(run_dir) / "runner.lock")
    if owner is None:
        return None
    try:
        pid = int(owner["pid"])
    except (KeyError, TypeError, ValueError):
        return None
    ticks = process_start_ticks(pid)
    if ticks is None or (owner.get("pid_start_ticks") not in (None, ticks)):
        return None
    return owner


@contextlib.contextmanager
def run_lock(path: Path, owner: dict[str, Any] | None = None) -> Iterator[None]:
    """Hold the run directory's lock (``flock``, non-blocking) for the ``with`` body.

    ``owner`` (for example ``{"session": ..., "purpose": "run"}``) is written into
    the lock file together with this process's pid and start time while the lock
    is held (:func:`lock_owner` reads it); the file is emptied on release.

    Raises:
        RunLockedError: Another invocation holds it (the message names its pid and
            session when known).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder = _read_owner(path) or {}
            who = (
                f" (pid {holder.get('pid')}, session {holder.get('session')})"
                if holder.get("pid")
                else ""
            )
            raise RunLockedError(
                f"another runner{who} is working on {path.parent} (lock {path} is held)"
            ) from None
        try:
            record = {
                **(owner or {}),
                "pid": os.getpid(),
                "pid_start_ticks": process_start_ticks(os.getpid()),
                "acquired_at": utc_now().isoformat(),
            }
            os.ftruncate(fd, 0)
            os.pwrite(fd, (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"), 0)
            yield
        finally:
            with contextlib.suppress(OSError):
                os.ftruncate(fd, 0)
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _command(argv: Sequence[str], cwd: Path) -> str | None:
    try:
        done = subprocess.run(
            list(argv),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def git_state(root: Path) -> dict[str, Any]:
    """Commit and dirtiness of the repository at ``root``, or why they are unknown."""
    commit = _command(["git", "rev-parse", "HEAD"], root)
    porcelain = _command(["git", "status", "--porcelain"], root)
    state: dict[str, Any] = {
        "commit": commit,
        "dirty": None if porcelain is None else bool(porcelain),
        "changed_paths": None if porcelain is None else len(porcelain.splitlines()),
    }
    if commit is None:
        state["note"] = "no commit available (git missing, not a repository, or no commits yet)"
    return state


def hardware_summary() -> dict[str, Any]:
    """A cheap description of the machine (reads ``/proc`` and ``/etc/os-release`` only)."""
    summary: dict[str, Any] = {
        "machine": platform.machine(),
        "kernel": platform.release(),
        "logical_cpus": os.cpu_count(),
    }
    try:
        from cascadebench.hardware import parse_cpuinfo, parse_meminfo, parse_os_release

        cpu = parse_cpuinfo(Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace"))
        mem = parse_meminfo(Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace"))
        osr = parse_os_release(
            Path("/etc/os-release").read_text(encoding="utf-8", errors="replace")
        )
        summary.update(
            cpu_model=cpu.model,
            mem_total_bytes=mem.get("MemTotal"),
            os=osr.get("PRETTY_NAME"),
        )
    except Exception as exc:
        summary["note"] = f"partial: {exc}"
    return summary


def build_manifest(
    *,
    spec: ExperimentSpec,
    settings: Settings,
    snapshots: Sequence[TaskSnapshot],
    overlay: Path | None,
    overlay_sha256: str | None,
    local_models: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The run manifest: spec hash, settings fingerprint, Harbor version, task digests, git, hardware.

    ``routes`` records, for every condition, its route, model, model kind (``local`` or ``api``,
    so the two are never pooled by accident) and endpoint; ``local_models`` the reproducibility
    record of each local model captured when the run started (alias, Ollama version, digest,
    quantization, parameter size, configured and loaded context, GPU, driver, VRAM in use).
    """
    return {
        "format": MANIFEST_FORMAT,
        "experiment": spec.name,
        "created_at": utc_now(),
        "spec_hash": spec_hash(spec),
        "settings_fingerprint": settings_fingerprint(settings),
        "settings": fingerprint_payload(settings),
        "harbor_version": harbor_version(),
        "python": sys.version.split()[0],
        "paid": spec.paid,
        "tasks": [
            {
                "dir_name": snap.dir_name,
                "task_name": snap.task_name,
                "digest": snap.digest,
                "harbor_digest": snap.harbor_digest,
                "source": str(snap.source),
                "snapshot": str(snap.path),
                "network_isolated": task_network_isolated(snap.path, overlay or spec.extra_compose),
            }
            for snap in snapshots
        ],
        "conditions": [condition.model_dump(mode="json") for condition in spec.conditions],
        "routes": {
            condition.id: {
                "route": condition.effective_route,
                "model": condition.model,
                "model_kind": condition.model_kind,
                "base_url": condition.base_url,
            }
            for condition in spec.conditions
        },
        "route_policy": spec.routes.model_dump(mode="json"),
        "local_models": {key: dict(value) for key, value in (local_models or {}).items()},
        "extra_compose": None
        if overlay is None
        else {"snapshot": str(overlay), "sha256": overlay_sha256},
        "git": git_state(settings.root),
        "hardware": hardware_summary(),
    }


def snapshots_from_manifest(manifest: dict[str, Any]) -> list[TaskSnapshot]:
    """Rebuild the task snapshots recorded in a manifest."""
    return [
        TaskSnapshot(
            source=Path(item["source"]),
            dir_name=item["dir_name"],
            task_name=item["task_name"],
            digest=item["digest"],
            path=Path(item["snapshot"]),
            harbor_digest=item.get("harbor_digest"),
        )
        for item in manifest["tasks"]
    ]
