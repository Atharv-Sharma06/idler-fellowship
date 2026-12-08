"""The experiment layer: checkpointed, resumable, concurrency-configurable runs over Harbor.

Entry points (no CLI framework here; ``cb`` will wrap these):

* :func:`load_spec` / :class:`ExperimentSpec`: the experiment (TOML or Python).
* :func:`plan`: what would be launched next, with Harbor commands and cost; writes nothing.
* :func:`estimate_inputs` / :func:`estimate_gateway`: the one input (trials still to run, the
  concurrency of the invocation) and the one call of the gateway's own estimate that the dry run,
  ``cb budget estimate`` and the preflight of a real run all use.
* :func:`run`: run or continue an experiment (``dry_run=True`` prints the plan only).
* :func:`resume`: continue a run directory with its frozen spec.
* :func:`status`: a read-only summary of a run directory (including unbalanced
  blocks and the evidence of unattributed trials).
* :func:`resolve_blocked`: apply a human's explicit decisions to the
  unattributed trials of a blocked batch (only a human makes them).
* :func:`request_stop`: ask the runner working on a run directory to stop
  gracefully (a stop file it polls); :func:`lock_owner`: its pid and session.

A paid or preregistered run marks its generated instances used before it launches anything
(:mod:`cascadebench.runner.marking`), and every real run stops, resumably, when free disk space
falls below ``limits.min_free_disk_gib`` (:mod:`cascadebench.runner.diskwatch`).

Every condition has a route (``free``, ``direct``, ``local``, ``gateway``); a local condition
runs only if its model server answers, a gateway condition only through the spend-bounding
gateway.  The errored-trial policy (infrastructure failures retried under a bounded, explicit
policy; agent failures counted; budget stops stop the run) is ``docs/ERROR_POLICY.md``.

Design and semantics: ``docs/RUNNER.md``.  The layer below is
:mod:`cascadebench.harbor`.
"""

from __future__ import annotations

from cascadebench.runner.diskwatch import DISK_STOP_PREFIX, DiskShortage, DiskSpace
from cascadebench.runner.engine import (
    STOP_POLL_S,
    BatchReport,
    CostLine,
    EstimateInputs,
    ExperimentPlan,
    GatewaySetupError,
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
    estimate_gateway,
    estimate_inputs,
    plan,
    request_stop,
    resolve_blocked,
    resolve_concurrency,
    resume,
    run,
    status,
    unbalanced_blocks,
)
from cascadebench.runner.gateway_client import (
    GatewayClient,
    GatewayReport,
    GatewayUnavailable,
    PackageGatewayClient,
    SessionSummary,
    summarize_session,
)
from cascadebench.runner.layout import RunLockedError, RunPaths, lock_owner
from cascadebench.runner.localmodel import capture_local_record, compare_records
from cascadebench.runner.marking import InstanceMarkError, MarkReport, mark_run_instances
from cascadebench.runner.planning import BatchPlan, Unit, make_units, plan_batches
from cascadebench.runner.preflight import RouteChecks, RoutePreflightError
from cascadebench.runner.reconcile import (
    UNRESOLVED_INFRA,
    attribute_trials,
    decide,
    retry_not_before,
    unit_summary,
)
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
    ModelInfoSpec,
    RetryPolicy,
    RoutePolicy,
    RunLimits,
    SamplingSpec,
    SpecError,
    load_spec,
    spec_from_mapping,
    spec_hash,
)

__all__ = [
    "BASE_MTIME_NS",
    "DISK_STOP_PREFIX",
    "SNAPSHOT_IGNORE",
    "STOP_POLL_S",
    "UNRESOLVED_INFRA",
    "BatchPlan",
    "BatchReport",
    "ConditionSpec",
    "CostAssumption",
    "CostLine",
    "DiskShortage",
    "DiskSpace",
    "EstimateInputs",
    "ExperimentPlan",
    "ExperimentSpec",
    "GatewayClient",
    "GatewayReport",
    "GatewaySetupError",
    "GatewayUnavailable",
    "HarborJobAbortedError",
    "InstanceMarkError",
    "MarkReport",
    "ModelInfoSpec",
    "NoProgressError",
    "PackageGatewayClient",
    "PaidBatchRefusedError",
    "PlannedBatch",
    "ResolveReport",
    "RetryPolicy",
    "RouteChecks",
    "RoutePolicy",
    "RoutePreflightError",
    "RunLimits",
    "RunLockedError",
    "RunPaths",
    "RunReport",
    "RunStatus",
    "RunnerError",
    "SamplingSpec",
    "SessionSummary",
    "SnapshotError",
    "SpecError",
    "SpecMismatchError",
    "StopRequest",
    "TaskSetError",
    "TaskSnapshot",
    "TrialDecision",
    "Unit",
    "attribute_trials",
    "capture_local_record",
    "compare_records",
    "content_mtime_ns",
    "decide",
    "estimate_gateway",
    "estimate_inputs",
    "load_spec",
    "lock_owner",
    "make_units",
    "mark_run_instances",
    "normalise_mtimes",
    "plan",
    "plan_batches",
    "request_stop",
    "resolve_blocked",
    "resolve_concurrency",
    "resume",
    "retry_not_before",
    "run",
    "snapshot_task",
    "snapshot_tasks",
    "spec_from_mapping",
    "spec_hash",
    "status",
    "summarize_session",
    "unbalanced_blocks",
    "unit_summary",
    "validate_task_set",
    "verify_mtimes",
]
