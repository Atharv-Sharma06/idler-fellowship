"""The experiment layer: checkpointed, resumable, concurrency-configurable runs over Harbor.

Entry points (no CLI framework here; ``cb`` will wrap these):

* :func:`load_spec` / :class:`ExperimentSpec`: the experiment (TOML or Python).
* :func:`plan`: what would be launched next, with Harbor commands and cost; writes nothing.
* :func:`run`: run or continue an experiment (``dry_run=True`` prints the plan only).
* :func:`resume`: continue a run directory with its frozen spec.
* :func:`status`: a read-only summary of a run directory (including unbalanced
  blocks and the evidence of unattributed trials).
* :func:`resolve_blocked`: apply a human's explicit decisions to the
  unattributed trials of a blocked batch (only a human makes them).
* :func:`request_stop`: ask the runner working on a run directory to stop
  gracefully (a stop file it polls); :func:`lock_owner`: its pid and session.

Design and semantics: ``docs/RUNNER.md``.  The layer below is
:mod:`cascadebench.harbor`.
"""

from __future__ import annotations

from cascadebench.runner.engine import (
    STOP_POLL_S,
    BatchReport,
    CostLine,
    ExperimentPlan,
    HarborJobAbortedError,
    NoProgressError,
    PaidBatchRefusedError,
    PlannedBatch,
    ResolveReport,
    RunnerError,
    RunReport,
    RunStatus,
    SpecMismatchError,
    StopRequest,
    TrialDecision,
    plan,
    request_stop,
    resolve_blocked,
    resume,
    run,
    status,
    unbalanced_blocks,
)
from cascadebench.runner.layout import RunLockedError, RunPaths, lock_owner
from cascadebench.runner.planning import BatchPlan, Unit, make_units, plan_batches
from cascadebench.runner.reconcile import attribute_trials, decide, unit_summary
from cascadebench.runner.snapshot import (
    BASE_MTIME_NS,
    SNAPSHOT_IGNORE,
    SnapshotError,
    TaskSetError,
    TaskSnapshot,
    content_mtime_ns,
    normalise_mtimes,
    snapshot_task,
    snapshot_tasks,
    validate_task_set,
    verify_mtimes,
)
from cascadebench.runner.spec import (
    ConditionSpec,
    CostAssumption,
    ExperimentSpec,
    RetryPolicy,
    RunLimits,
    SpecError,
    load_spec,
    spec_from_mapping,
    spec_hash,
)

__all__ = [
    "BASE_MTIME_NS",
    "SNAPSHOT_IGNORE",
    "STOP_POLL_S",
    "BatchPlan",
    "BatchReport",
    "ConditionSpec",
    "CostAssumption",
    "CostLine",
    "ExperimentPlan",
    "ExperimentSpec",
    "HarborJobAbortedError",
    "NoProgressError",
    "PaidBatchRefusedError",
    "PlannedBatch",
    "ResolveReport",
    "RetryPolicy",
    "RunLimits",
    "RunLockedError",
    "RunPaths",
    "RunReport",
    "RunStatus",
    "RunnerError",
    "SnapshotError",
    "SpecError",
    "SpecMismatchError",
    "StopRequest",
    "TaskSetError",
    "TaskSnapshot",
    "TrialDecision",
    "Unit",
    "attribute_trials",
    "content_mtime_ns",
    "decide",
    "load_spec",
    "lock_owner",
    "make_units",
    "normalise_mtimes",
    "plan",
    "plan_batches",
    "request_stop",
    "resolve_blocked",
    "resume",
    "run",
    "snapshot_task",
    "snapshot_tasks",
    "spec_from_mapping",
    "spec_hash",
    "status",
    "unbalanced_blocks",
    "unit_summary",
    "validate_task_set",
    "verify_mtimes",
]
