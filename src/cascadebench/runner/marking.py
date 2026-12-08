"""Mark the instances of a paid or preregistered run as used (docs/RUNNER.md 7.6, DECISIONS R-7).

The generation framework makes an instance immutable once it is marked used (``used/<instance>
.json`` in its output root; :func:`cascadebench.generate.writer.mark_used`): it can then never be
regenerated with different bytes.  An instance whose results may be reported must be marked
before any money is spent on it, or a later regeneration could silently change the task a result
belongs to, and gate B07 (versioning and change control) fails.

Rules (fail closed):

* Only a run that is **paid** (any ``direct`` or ``gateway`` condition) or declares
  ``preregistered = true`` marks anything; a free run that is not preregistered (a local-model
  rehearsal, an oracle check), a dry run, a plan and an estimate never do.
* Every task of the run is handled, not only the next batch's.  A *generated* instance (the
  ``task.toml`` of the run's **snapshot** has ``[metadata.generator]``; the source is never asked,
  it may have changed since) must sit in an output root (``<root>/tasks/<name>``) and its directory
  must still hold exactly the bytes of the snapshot.  The writer checks that, with one tree digest
  computed under the output root's lock, and publishes the marker (and the manifest's ``used``) in
  the same locked section, or refuses and writes nothing.  Marking twice is harmless (resume).  A task that is not a generated instance (a hand-written
  smoke or calibration task) has no output root and nothing to mark; it is listed as such.
* Anything else raises :class:`InstanceMarkError` and the run stops before anything is launched
  or spent: an instance that cannot be shown to be marked must not be run for a result.
"""

from __future__ import annotations

import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from cascadebench.runner.snapshot import TaskSnapshot
from cascadebench.runner.spec import ExperimentSpec

__all__ = [
    "InstanceMarkError",
    "MarkReport",
    "mark_reason",
    "mark_run_instances",
]

_TASKS_DIR: Final = "tasks"


class InstanceMarkError(RuntimeError):
    """An instance of a paid or preregistered run could not be marked used; nothing was launched."""


@dataclass(frozen=True)
class MarkReport:
    """What :func:`mark_run_instances` did.

    ``marked``: ``{"task", "out_root", "marker"}`` per generated instance (marked now or before);
    ``not_generated``: task directory names without ``[metadata.generator]``.
    """

    reason: str
    marked: tuple[dict[str, str], ...]
    not_generated: tuple[str, ...]

    def as_event(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "marked": [dict(m) for m in self.marked],
            "not_generated": list(self.not_generated),
        }


def mark_reason(spec: ExperimentSpec) -> str | None:
    """Why the run must mark its instances (``paid``, ``preregistered``), or ``None``."""
    reasons = [
        name for name, on in (("paid", spec.paid), ("preregistered", spec.preregistered)) if on
    ]
    return " and ".join(reasons) or None


def _generator(task: Path) -> Any:
    try:
        data = tomllib.loads((task / "task.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise InstanceMarkError(f"cannot read {task / 'task.toml'}: {exc}") from exc
    metadata = data.get("metadata")
    return metadata.get("generator") if isinstance(metadata, dict) else None


def mark_run_instances(spec: ExperimentSpec, snapshots: Sequence[TaskSnapshot]) -> MarkReport:
    """Mark every generated instance of the run as used; see the module docstring.

    Raises:
        InstanceMarkError: A generated instance is not in an output root, its directory is gone
            or differs from the run's snapshot, or the writer refused (the instance is marked
            with other bytes, differs from its manifest, ...).
    """
    reason = mark_reason(spec)
    if reason is None:
        raise ValueError("this run marks nothing (neither paid nor preregistered)")
    # Through the package attribute, at call time: one function, the writer's, marks.
    import cascadebench.generate as generation

    marked: list[dict[str, str]] = []
    not_generated: list[str] = []
    problems: list[str] = []
    note = f"used by experiment {spec.name} ({reason}); marked by the runner when the run started"
    for snap in snapshots:
        source = snap.source
        # Whether the task is a generated instance is read from the snapshot, the immutable
        # bytes the run executes, never from the source, which may have changed since (M4-06).
        try:
            generator = _generator(snap.path)
        except InstanceMarkError as exc:
            problems.append(f"{snap.dir_name}: {exc}")
            continue
        if generator is None:
            not_generated.append(snap.dir_name)
            continue
        if source.parent.name != _TASKS_DIR:
            problems.append(
                f"{snap.dir_name}: a generated instance outside an output root"
                f" (<root>/{_TASKS_DIR}/<instance>); its used-marker has no place"
            )
            continue
        if not source.is_dir():
            problems.append(
                f"{snap.dir_name}: its task directory {source} is gone, so the instance cannot be"
                " marked used"
            )
            continue
        out_root = source.parent.parent
        try:
            # The writer compares the source with the snapshot's digest under the root's lock
            # and publishes the marker in the same locked section, or refuses and writes nothing.
            marker = generation.mark_used(
                out_root, source.name, note=note, expected_digest=snap.digest
            )
        except (generation.GenerationError, OSError, ValueError) as exc:
            problems.append(f"{snap.dir_name}: {type(exc).__name__}: {exc}")
            continue
        marked.append({"task": snap.dir_name, "out_root": str(out_root), "marker": str(marker)})
    if problems:
        raise InstanceMarkError(
            f"the instances of this {reason} run could not all be marked used, so nothing is"
            " launched (docs/RUNNER.md 7.6): " + "; ".join(problems)
        )
    return MarkReport(reason, tuple(marked), tuple(not_generated))
