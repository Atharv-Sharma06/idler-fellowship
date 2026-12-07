"""Helpers for ``cb run|resume|status|stop|analyze``: runner liveness, summaries, analysis."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from cascadebench.cli._common import CliError

if TYPE_CHECKING:
    from cascadebench.runner import RunStatus

__all__ = [
    "ANALYSIS_FORMAT",
    "SEED_NAMESPACE",
    "RunnerProcess",
    "analysis_seed",
    "find_runner",
    "flock_holders",
    "format_status",
    "read_results",
    "render_analysis",
]

ANALYSIS_FORMAT: Final = "cascadebench.cli.analyze/1"
#: ``derive_seed(int(spec_hash, 16), *SEED_NAMESPACE)`` is the default analysis seed.
SEED_NAMESPACE: Final = ("cascadebench.cli.analyze", "v1")


# --------------------------------------------------------------------------- runner liveness


def flock_holders(path: Path, locks_file: Path = Path("/proc/locks")) -> list[int] | None:
    """PIDs holding an ``flock`` on ``path`` according to ``/proc/locks``.

    Returns ``None`` if ``/proc/locks`` cannot be read (then nothing is known).
    Reading it takes no lock and changes nothing.
    """
    try:
        info = path.stat()
    except FileNotFoundError:
        return []
    try:
        text = locks_file.read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    major, minor = os.major(info.st_dev), os.minor(info.st_dev)
    pids = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 6 or parts[1] == "->" or parts[1] != "FLOCK":
            continue
        try:
            dev_major, dev_minor, inode = parts[5].split(":")
            if (
                int(inode) == info.st_ino
                and int(dev_major, 16) == major
                and int(dev_minor, 16) == minor
            ):
                pids.append(int(parts[4]))
        except ValueError:
            continue
    return pids


@dataclass(frozen=True)
class RunnerProcess:
    """Whether a runner works on a run directory, and which process it is."""

    running: bool
    pid: int | None
    how: str


def _last_start_pid(run_dir: Path) -> int | None:
    from cascadebench.eventlog import read_events

    pid = None
    for events in sorted(run_dir.glob("events*.jsonl")):
        with contextlib.suppress(Exception):
            for event in read_events(events):
                if event.get("event") == "run.start":
                    fields = event.get("fields") or {}
                    pid = fields.get("pid", event.get("pid"))
    return pid if isinstance(pid, int) else None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def find_runner(run_dir: Path) -> RunnerProcess:
    """Find the process holding ``<run_dir>/runner.lock`` without taking the lock."""
    lock = run_dir / "runner.lock"
    if not lock.exists():
        return RunnerProcess(False, None, "no runner.lock (never run)")
    from cascadebench.runner import lock_owner

    with contextlib.suppress(Exception):
        owner = lock_owner(run_dir)
        if owner is not None and isinstance(owner.get("pid"), int) and _alive(owner["pid"]):
            return RunnerProcess(True, owner["pid"], "pid recorded in runner.lock")
    holders = flock_holders(lock)
    if holders is None:
        # No /proc/locks: fall back to the pid of the last run.start event, if it still lives.
        pid = _last_start_pid(run_dir)
        if pid is not None and _alive(pid):
            return RunnerProcess(True, pid, "last run.start pid is alive (no /proc/locks)")
        return RunnerProcess(False, None, "no live runner found (no /proc/locks)")
    live = [pid for pid in holders if _alive(pid)]
    if live:
        return RunnerProcess(True, live[0], "holds runner.lock")
    return RunnerProcess(False, None, "runner.lock is free")


# --------------------------------------------------------------------------- status


def _fmt_mean(value: Any) -> str:
    if value is None:
        return "-"
    return f"{value:.3f}"


def format_status(status: RunStatus, runner: RunnerProcess) -> str:
    """A readable multi-line summary of :class:`cascadebench.runner.RunStatus`."""
    states = ", ".join(f"{k} {v}" for k, v in sorted(status.states.items())) or "none"
    statuses = ", ".join(f"{k} {v}" for k, v in sorted(status.statuses.items())) or "none"
    lines = [
        f"experiment {status.experiment}  (spec {status.spec_hash[:12]})",
        f"run directory {status.run_dir}",
        f"runner: {'RUNNING, pid ' + str(runner.pid) if runner.running else 'not running'}"
        f" ({runner.how})",
        f"units: {status.n_units} total; journal states: {states}",
        f"accepted trial statuses: {statuses}",
        f"batches: {len(status.closed_batches)} closed, {len(status.open_batches)} open"
        + (f" ({', '.join(status.open_batches)})" if status.open_batches else ""),
    ]
    from cascadebench.cli.cleanup import lock_is_held

    for job in status.open_batches:
        if lock_is_held(Path(status.run_dir) / "jobs" / f"{job}.lock"):
            lines.append(f"  {job}: its Harbor job lock is held (Harbor running or tearing down)")
        elif not runner.running:
            lines.append(f"  {job}: no process holds it; `cb resume` recovers it")
    lines.append("by condition:")
    for condition, row in status.by_condition.items():
        lines.append(
            f"  {condition}: done {row['done']}, valid {row['valid']},"
            f" mean reward over valid {_fmt_mean(row['mean_reward_over_valid'])}"
            f" (n={row['n_valid_rewards']}), graded errors {row['graded_error']},"
            f" final failures {row['final_failures']}, suspect rate limit"
            f" {row['suspect_rate_limit']}"
        )
    lines.append(
        "damaged trials: " + (", ".join(status.damaged_trials) if status.damaged_trials else "none")
    )
    if status.last_event:
        lines.append(
            f"last event: {status.last_event.get('event')} at {status.last_event.get('ts')}"
        )
    for note in status.notes:
        lines.append(f"note: {note}")
    lines.append(f"complete: {'yes' if status.complete else 'no'}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- analysis


def read_results(run_dir: Path) -> tuple[list[dict[str, Any]], str]:
    """The records of ``<run_dir>/results.jsonl`` and the file's SHA-256."""
    path = run_dir / "results.jsonl"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise CliError(f"{path} does not exist; has the run started?") from None
    records = []
    for number, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise CliError(f"{path}:{number}: not JSON: {exc}") from exc
    return records, hashlib.sha256(raw).hexdigest()


def analysis_seed(spec_hash: str) -> int:
    """The default seed of ``cb analyze``: derived from the run's spec hash."""
    from cascadebench.seeds import derive_seed

    return derive_seed(int(spec_hash, 16), *SEED_NAMESPACE)


def parse_pairs(pairs: Sequence[str]) -> list[tuple[str, str]]:
    """``A:B`` strings as ``(A, B)`` tuples."""
    out = []
    for text in pairs:
        first, sep, second = text.partition(":")
        if not sep or not first or not second or ":" in second:
            raise CliError(f"--pair expects FIRST:SECOND, got {text!r}", code=2)
        out.append((first, second))
    return out


def _num(value: Any, digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _p(value: Any) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "n/a"
    return f"{value:.4g}"


def render_analysis(document: Mapping[str, Any]) -> str:
    """A readable summary of the JSON document ``cb analyze`` writes."""
    report = document["report"]
    rng = document["rng"]
    lines = [
        f"experiment {document['experiment']}: {document['n_records']} result records"
        f" ({'complete' if document['complete'] else 'INCOMPLETE'} run)",
        f"seed {rng['seed']} ({rng['derivation']})",
        f"invalid-trial policy: {report['invalid_policy'] or 'none needed'};"
        f" unpaired tasks: {report['unpaired_policy']}; confidence {report['confidence']}",
        "",
        "condition        tasks  attempts  mean    interval (method)                records"
        " valid flagged missing absent",
    ]
    for cond in report["conditions"]:
        counts = cond["counts"]
        interval = f"[{_num(cond['lo'])}, {_num(cond['hi'])}] ({cond['interval_method']})"
        lines.append(
            f"{cond['condition']!s:16} {cond['n_tasks']:5}  {cond['n_attempts']:8}  "
            f"{_num(cond['mean']):6}  {interval:32} {counts['n_records']:7} "
            f"{counts['n_valid']:5} {counts['n_flagged_invalid']:7} "
            f"{counts['n_missing_reward']:7} {counts['n_absent']:6}"
        )
    if report["comparisons"]:
        lines.append("")
        for pair in report["comparisons"]:
            lines.append(
                f"{pair['first']} - {pair['second']}: diff {_num(pair['diff'])}"
                f" [{_num(pair['lo'])}, {_num(pair['hi'])}] over {pair['n_tasks']} paired task(s);"
                f" paired t p={_p(pair['p'])}, p_adjusted ({report['adjustment']})"
                f"={_p(pair['p_adjusted'])}; sign-flip p={_p(pair['sign_flip_p'])}"
                f" ({'exact' if pair['sign_flip_exact'] else 'Monte Carlo'})"
            )
    if report["notes"]:
        lines.append("")
        lines.append("notes:")
        lines.extend(f"  - {note}" for note in report["notes"])
    return "\n".join(lines)


def utc_now_text() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
