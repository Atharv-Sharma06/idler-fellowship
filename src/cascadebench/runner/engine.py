"""The experiment runner: :func:`plan`, :func:`run`, :func:`resume`, :func:`status`.

One invocation of :func:`run` (or :func:`resume`) is one journal *session*:

1. Take the run directory's lock; freeze or compare ``spec.json``.
2. Snapshot the tasks (first invocation) or verify the recorded snapshots.
3. Register every unit in the :class:`~cascadebench.checkpoint.RunJournal`.
4. **Recover** every batch an earlier invocation left open: wait until its
   Harbor process is gone (the job lock), sweep its orphaned Compose projects,
   read its trials, and reconcile them into the journal (and the ledger).
5. Until nothing is runnable or a stop is requested: plan the next batch from
   the runnable units, pass the budget gate if it has paid units, write its
   batch manifest, claim its units, run it with
   :func:`cascadebench.harbor.run_job`, reconcile, close it.
6. Rewrite ``results.jsonl``.

Resume strategy: an interrupted batch is never resumed in place with
``harbor job resume``.  Its job directory is left exactly as Harbor left it,
its outcome is reconciled, and every unit still without an accepted result goes
into a *fresh* batch (a new Harbor job).  See ``docs/RUNNER.md`` for why.

A batch with a trial that cannot be attributed to a unit is ``blocked``: it
stays open and stops every invocation until a human resolves it with
:func:`resolve_blocked`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import shutil
import signal
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal

from cascadebench.budget import (
    CostModel,
    HaltDecision,
    HaltingRule,
    Ledger,
    LedgerError,
    MissingEstimateError,
    Spend,
    SpendNotAuthorized,
    check_spend,
    require_authorization,
    require_reservation,
    to_money,
)
from cascadebench.checkpoint import RunJournal, UnitState, new_session_id, replay_journal
from cascadebench.config import Settings, load_settings, settings_fingerprint
from cascadebench.eventlog import EventLog, read_events
from cascadebench.harbor import (
    AgentSpec,
    EnvFileError,
    HostReference,
    JobOutcome,
    JobSpec,
    SweepReport,
    find_host_interpolation,
    harbor_command,
    harbor_config,
    job_paths,
    kill_orphaned_harbor,
    load_trials,
    parse_env_file,
    run_job,
    sweep_job_orphans,
    wait_job_unlocked,
)
from cascadebench.hashing import canonical_json, hash_tree, sha256_bytes, sha256_file
from cascadebench.runner.layout import (
    RunPaths,
    build_manifest,
    lock_owner,
    read_json,
    run_lock,
    snapshots_from_manifest,
    utc_now,
    write_json_atomic,
)
from cascadebench.runner.planning import BatchPlan, Unit, make_units, plan_batches
from cascadebench.runner.reconcile import (
    PROGRESS_STATUSES,
    ReconcileResult,
    Resolution,
    attribute_trials,
    ledger_unit_key,
    reconcile_batch,
    reservation_owner,
    total,
)
from cascadebench.runner.snapshot import (
    SNAPSHOT_IGNORE,
    SnapshotError,
    TaskSnapshot,
    snapshot_tasks,
    validate_task_set,
    verify_mtimes,
)
from cascadebench.runner.spec import ConditionSpec, ExperimentSpec, spec_hash

__all__ = [
    "STOP_POLL_S",
    "BatchReport",
    "CostLine",
    "ExperimentPlan",
    "HarborJobAbortedError",
    "NoProgressError",
    "PaidBatchRefusedError",
    "PlannedBatch",
    "ResolveReport",
    "RunReport",
    "RunStatus",
    "RunnerError",
    "SpecMismatchError",
    "StopRequest",
    "TrialDecision",
    "plan",
    "request_stop",
    "resolve_blocked",
    "resume",
    "run",
    "status",
    "unbalanced_blocks",
]

_BATCH_FORMAT: Final = 1
_PLAN_FORMAT: Final = 1
# "blocked": the batch has trials that could not be attributed to units.  It stays open, so
# every later invocation reconciles it again and stops instead of re-running its units, until
# a human resolves it (resolve_blocked).
_OPEN_STATES: Final = frozenset({"planned", "launched", "blocked"})

Launcher = Callable[..., JobOutcome]
Sweeper = Callable[..., SweepReport]


class RunnerError(RuntimeError):
    """The runner cannot continue safely; the message says what to look at."""


class SpecMismatchError(RunnerError):
    """The run directory belongs to a different experiment spec."""


class HarborJobAbortedError(RunnerError):
    """Harbor exited abnormally without having been asked to stop (see its log)."""


class NoProgressError(HarborJobAbortedError):
    """Several consecutive batches ended without any trial producing a result."""


class PaidBatchRefusedError(RunnerError):
    """A paid batch was refused before the budget gate: a task reads Harbor's environment,
    or the experiment env file is unusable (nothing was reserved or launched)."""


# --------------------------------------------------------------------------- reports


@dataclass(frozen=True)
class PlannedBatch:
    """One batch as it would be launched next."""

    job_name: str
    tasks: tuple[str, ...]
    conditions: tuple[str, ...]
    units: tuple[str, ...]
    n_concurrent: int
    paid: bool
    command: tuple[str, ...]
    harbor_config: Mapping[str, Any]


@dataclass(frozen=True)
class CostLine:
    """Estimated cost of the planned trials of one paid condition."""

    condition: str
    n_units: int
    expected_per_trial: Decimal | None
    upper_per_trial: Decimal | None
    label: str

    @property
    def expected_total(self) -> Decimal | None:
        return None if self.expected_per_trial is None else self.expected_per_trial * self.n_units

    @property
    def upper_total(self) -> Decimal | None:
        return None if self.upper_per_trial is None else self.upper_per_trial * self.n_units


@dataclass(frozen=True)
class ExperimentPlan:
    """What :func:`run` would do next.  Nothing is written to build it."""

    experiment: str
    run_dir: Path
    spec_hash: str
    concurrency: int
    tasks: tuple[TaskSnapshot, ...]
    n_units: int
    n_done: int
    n_runnable: int
    batches: tuple[PlannedBatch, ...]
    paid: bool
    cost: tuple[CostLine, ...]
    missing_estimates: tuple[str, ...]
    gate: str

    @property
    def upper_total(self) -> Decimal:
        """Sum of the reserved (upper) estimates of every paid planned unit."""
        return sum((line.upper_total or Decimal(0) for line in self.cost), Decimal(0))

    def render(self) -> str:
        """A human-readable description: tasks, batches with their Harbor commands, cost."""
        out = [
            f"experiment {self.experiment}  (spec {self.spec_hash[:12]})",
            f"run directory {self.run_dir}",
            f"units: {self.n_units} total, {self.n_done} done, {self.n_runnable} runnable;"
            f" concurrency {self.concurrency}; {'PAID' if self.paid else 'free'}",
            "tasks:",
        ]
        out += [f"  {t.dir_name}  {t.digest[:16]}  ({t.task_name})" for t in self.tasks]
        out.append(f"batches ({len(self.batches)}):")
        for batch in self.batches:
            out.append(
                f"  {batch.job_name}: {len(batch.tasks)} task(s) x {len(batch.conditions)}"
                f" condition(s) = {len(batch.units)} trial(s), -n {batch.n_concurrent}"
                f"{', PAID' if batch.paid else ''}"
            )
            out.append("    " + " ".join(batch.command))
        if self.paid:
            out.append("cost estimate (per trial, upper reserved by the gate):")
            for line in self.cost:
                if line.upper_per_trial is None:
                    out.append(f"  {line.condition}: {line.n_units} trial(s), NO ESTIMATE")
                else:
                    out.append(
                        f"  {line.condition}: {line.n_units} trial(s) x expected"
                        f" {line.expected_per_trial} / upper {line.upper_per_trial} USD ="
                        f" {line.expected_total} / {line.upper_total} USD  [{line.label}]"
                    )
            out.append(f"  total upper (to be reserved): {self.upper_total} USD")
            out.append(f"  budget gate: {self.gate}")
        return "\n".join(out)


@dataclass(frozen=True)
class BatchReport:
    """What one batch did."""

    job_name: str
    n_units: int
    exit_code: int | None
    stopped: bool
    timed_out: bool
    killed: bool
    duration_s: float | None
    statuses: Mapping[str, int]
    completed: int
    retried: int
    orphans_removed: tuple[str, ...]
    recovered: bool = False


@dataclass(frozen=True)
class RunReport:
    """What one :func:`run` / :func:`resume` invocation did."""

    experiment: str
    run_dir: Path
    session_id: str | None
    dry_run: bool
    plan: ExperimentPlan | None
    batches: tuple[BatchReport, ...]
    stopped: bool
    stop_reason: str | None
    complete: bool
    states: Mapping[str, int]
    results_path: Path | None
    events_path: Path | None
    #: Blocks (one task at one attempt) with a result for some conditions and none, or a final
    #: failure, for others; see :func:`status`.
    unbalanced_blocks: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class RunStatus:
    """A read-only summary of a run directory.

    ``unbalanced_blocks``: blocks with an accepted result for some conditions
    and, for others, a final failure or no result (yet); each entry names the
    block, the conditions with a result, those with a final failure and the
    journal state of those without one.  ``blocked_batches`` are batches with
    trials that could not be attributed; ``unattributed_trials`` lists each such
    trial with its evidence (task, agent, model, kwargs, status, cost) and the
    units of its batch that are still without a trial (``candidates``), for the
    human who decides with :func:`resolve_blocked`.
    """

    experiment: str
    run_dir: Path
    spec_hash: str
    n_units: int
    states: Mapping[str, int]
    statuses: Mapping[str, int]
    by_condition: Mapping[str, Mapping[str, Any]]
    open_batches: tuple[str, ...]
    closed_batches: tuple[str, ...]
    damaged_trials: tuple[str, ...]
    complete: bool
    last_event: Mapping[str, Any] | None = None
    notes: tuple[str, ...] = field(default=())
    unbalanced_blocks: tuple[Mapping[str, Any], ...] = ()
    blocked_batches: tuple[str, ...] = ()
    unattributed_trials: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class TrialDecision:
    """A human's decision about one unattributed trial of a blocked batch.

    ``action = "attribute"``: treat the trial as the trial of ``unit`` (a unit
    of the same batch, by label such as ``alpha/opus/a0`` or by unit id); it is
    then reconciled like any attributed trial (accepted, retried or final, and
    its cost settles that unit's reservation).

    ``action = "discard"``: the trial is no unit's trial.  Its cost is booked on
    the ledger all the same (its recorded cost, else the batch's largest
    reservation) under a ledger unit of its own; units left without a trial are
    then treated as never started (reservation released, re-run).

    ``reason`` (required) says why; it is stored in the batch manifest and the
    events.
    """

    job: str
    trial: str
    action: Literal["attribute", "discard"]
    unit: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class ResolveReport:
    """What :func:`resolve_blocked` did."""

    run_dir: Path
    decided_by: str
    batches: tuple[str, ...]
    attributed: Mapping[str, str]  # "<job>/<trial>" -> unit label
    discarded: Mapping[str, str]  # "<job>/<trial>" -> amount booked ("0" for nothing)
    settled: tuple[str, ...]  # ledger units settled
    released: tuple[str, ...]  # ledger units released (units without a trial)
    rerun: tuple[str, ...]  # labels of units that will run again


# --------------------------------------------------------------------------- helpers


def _settings(settings: Settings | None) -> Settings:
    return settings if settings is not None else load_settings()


def _run_paths(spec: ExperimentSpec, settings: Settings, run_dir: str | Path | None) -> RunPaths:
    root = Path(run_dir) if run_dir is not None else settings.paths.jobs / spec.name
    return RunPaths(root.absolute(), settings.logging.events_filename)


def _concurrency(spec: ExperimentSpec, settings: Settings, concurrency: int | None) -> int:
    value = concurrency if concurrency is not None else spec.concurrency
    value = value if value is not None else settings.concurrency.trials
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"concurrency must be a positive int, got {value!r}")
    return value


def _plan_hash(spec: ExperimentSpec, units: Sequence[Unit]) -> str:
    return sha256_bytes(
        canonical_json({"spec": spec_hash(spec), "units": sorted(unit.unit_id for unit in units)})
    )


def _cost_model(spec: ExperimentSpec, cost_model: CostModel | None) -> tuple[CostModel, list[str]]:
    estimates = {}
    missing = []
    for condition in spec.conditions:
        if not condition.paid:
            continue
        if cost_model is not None and condition.id in cost_model.groups:
            estimates[condition.id] = cost_model.estimate(condition.id)
        elif condition.cost is not None:
            estimates[condition.id] = condition.cost.group_estimate(condition.id)
        else:
            missing.append(condition.id)
    return CostModel(estimates), missing


def _batch_seqs(paths: RunPaths) -> list[int]:
    seqs = []
    if paths.batches.is_dir():
        for item in paths.batches.glob("*.json"):
            match = re.search(r"-b(\d+)$", item.stem)
            if match:
                seqs.append(int(match.group(1)))
    return sorted(seqs)


def _job_name(spec: ExperimentSpec, seq: int) -> str:
    return f"{spec.name}-b{seq:04d}"


def _agents(
    spec: ExperimentSpec, batch: BatchPlan, caps: Mapping[str, Decimal]
) -> dict[str, dict[str, Any]]:
    agents = {}
    for condition_id in batch.conditions:
        condition = spec.condition(condition_id)
        agents[condition_id] = {
            "name": condition.agent,
            "model": condition.model,
            "kwargs": condition.agent_kwargs(caps.get(condition_id)),
            "api_key_name": condition.api_key_name,
            "n_concurrent": condition.n_concurrent_agents,
        }
    return agents


def _job_spec(
    spec: ExperimentSpec,
    batch: BatchPlan,
    agents: Mapping[str, Mapping[str, Any]],
    *,
    job_name: str,
    jobs_dir: Path,
    n_concurrent: int,
    overlay: Path | None,
) -> JobSpec:
    first, *rest = [spec.condition(condition_id) for condition_id in batch.conditions]
    paid = any(spec.condition(c).paid for c in batch.conditions)

    def cap(condition: ConditionSpec) -> int | None:
        # An agent-phase cap above the batch's -n means nothing; Harbor refuses it outright.
        value = condition.n_concurrent_agents
        return None if value is None else min(value, n_concurrent)

    return JobSpec(
        task_paths=tuple(task.path for task in batch.tasks),
        agent=first.agent,
        job_name=job_name,
        jobs_dir=jobs_dir,
        n_concurrent=n_concurrent,
        n_samples=1,
        model=first.model,
        agent_kwargs=agents[first.id]["kwargs"],
        extra_compose=overlay,
        timeout_multiplier=spec.timeout_multiplier,
        env_file=spec.secrets_env_file if paid else None,
        env_allow=spec.env_allow if paid else (),
        api_key_name=first.api_key_name,
        agent_n_concurrent=cap(first),
        extra_agents=tuple(
            AgentSpec(
                name=condition.agent,
                model=condition.model,
                kwargs=agents[condition.id]["kwargs"],
                api_key_name=condition.api_key_name,
                n_concurrent=cap(condition),
            )
            for condition in rest
        ),
    )


def _overlay_path(spec: ExperimentSpec, paths: RunPaths) -> tuple[Path | None, str | None]:
    if spec.extra_compose is None:
        return None, None
    digest = sha256_file(spec.extra_compose)
    return paths.overlays / f"{digest[:20]}{spec.extra_compose.suffix or '.yaml'}", digest


def _planned_snapshots(spec: ExperimentSpec, paths: RunPaths) -> list[TaskSnapshot]:
    if paths.manifest.is_file():
        return snapshots_from_manifest(read_json(paths.manifest))
    planned = []
    for path, dir_name, task_name in validate_task_set(spec.tasks):
        digest = hash_tree(path, ignore=SNAPSHOT_IGNORE).digest
        planned.append(
            TaskSnapshot(
                source=path,
                dir_name=dir_name,
                task_name=task_name,
                digest=digest,
                path=paths.tasks / digest[:20] / dir_name,
            )
        )
    return planned


def _is_runnable(record: Any, session: str | None) -> bool:
    """Pending, failed with a retryable error, or interrupted (running under another session)."""
    if record is None or record.state is UnitState.PENDING:
        return True
    if record.state is UnitState.FAILED:
        return bool(record.retryable)
    return record.state is UnitState.RUNNING and record.session != session


def _runnable(units: Sequence[Unit], state: Any, session: str | None) -> list[Unit]:
    return [unit for unit in units if _is_runnable(state.units.get(unit.unit_id), session)]


def _done_result(record: Any) -> dict[str, Any] | None:
    if record is not None and record.state is UnitState.DONE and isinstance(record.result, dict):
        return record.result
    return None


def unbalanced_blocks(units: Sequence[Unit], state: Any) -> list[dict[str, Any]]:
    """Blocks with an accepted result for some conditions but not for all of them.

    A block is one task at one attempt index, all conditions.  It is unbalanced
    when at least one condition has an accepted result (``done``) and at least
    one other has a final failure (``final_failure``) or no result at all
    (``missing``, with its journal state: pending, running, failed).
    """
    rows: dict[tuple[int, int], list[Unit]] = {}
    for unit in units:
        rows.setdefault((unit.attempt, unit.task_index), []).append(unit)
    found = []
    for (attempt, _), members in sorted(rows.items()):
        done: list[str] = []
        final: list[str] = []
        missing: dict[str, str] = {}
        for unit in sorted(members, key=lambda u: u.condition_index):
            record = state.units.get(unit.unit_id) if state is not None else None
            result = _done_result(record)
            if result is None:
                missing[unit.condition] = record.state.value if record is not None else "pending"
            elif result.get("final_failure"):
                final.append(unit.condition)
            else:
                done.append(unit.condition)
        if done and (final or missing):
            task = members[0].task
            found.append(
                {
                    "block": f"{task.dir_name}/a{attempt}",
                    "task_id": task.dir_name,
                    "task_digest": task.digest,
                    "attempt": attempt,
                    "done": done,
                    "final_failure": final,
                    "missing": missing,
                }
            )
    return found


def _block_note(block: Mapping[str, Any]) -> str:
    parts = [f"result for {', '.join(block['done'])}"]
    if block["final_failure"]:
        parts.append(f"final failure for {', '.join(block['final_failure'])}")
    if block["missing"]:
        parts.append(
            "no result for "
            + ", ".join(f"{cond} ({state})" for cond, state in block["missing"].items())
        )
    return f"unbalanced block {block['block']}: " + "; ".join(parts)


def _write_results(
    paths: RunPaths, spec: ExperimentSpec, units: Sequence[Unit], state: Any
) -> list[dict[str, Any]]:
    """Rewrite ``results.jsonl`` and ``plan.json``; return the unbalanced blocks.

    ``plan.json`` carries the design (planned tasks, conditions, attempts and
    every planned unit with its state and whether it has a row in
    ``results.jsonl``) and the unbalanced blocks, so an analysis can count
    planned units without a result as absent instead of silently pairing over an
    incomplete block.
    """
    lines = []
    planned = []
    for unit in units:
        record = state.units.get(unit.unit_id)
        result = _done_result(record)
        if result is not None:
            lines.append(canonical_json(result).decode("utf-8"))
        planned.append(
            {
                "unit_id": unit.unit_id,
                "task_id": unit.task.dir_name,
                "task_digest": unit.task.digest,
                "condition": unit.condition,
                "attempt": unit.attempt,
                "block": f"{unit.task.dir_name}/a{unit.attempt}",
                "state": record.state.value if record is not None else "pending",
                "final_failure": bool(result and result.get("final_failure")),
                "in_results": result is not None,
            }
        )
    tmp = paths.results.with_name(f".{paths.results.name}.{os.getpid()}.tmp")
    tmp.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    tmp.replace(paths.results)
    blocks = unbalanced_blocks(units, state)
    tasks: dict[str, TaskSnapshot] = {}
    for unit in units:
        tasks.setdefault(unit.task.digest, unit.task)
    write_json_atomic(
        paths.root / "plan.json",
        {
            "format": _PLAN_FORMAT,
            "experiment": spec.name,
            "spec_hash": spec_hash(spec),
            "tasks": [
                {"task_id": t.dir_name, "task_name": t.task_name, "task_digest": t.digest}
                for t in tasks.values()
            ],
            "conditions": [condition.id for condition in spec.conditions],
            "attempts": spec.attempts,
            "n_units": len(units),
            "n_results": len(lines),
            "complete": bool(state.all_done) if units else False,
            "units": planned,
            "unbalanced_blocks": blocks,
        },
    )
    return blocks


def _state_counts(state: Any) -> dict[str, int]:
    return {key.value: value for key, value in state.counts().items()}


@contextlib.contextmanager
def _signal_handlers(stop: threading.Event, enabled: bool) -> Iterator[None]:
    if not enabled or threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {}

    def handler(signum: int, _frame: Any) -> None:
        stop.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        previous[signum] = signal.signal(signum, handler)
    try:
        yield
    finally:
        for signum, old in previous.items():
            signal.signal(signum, old)


# --------------------------------------------------------------------------- plan


def plan(
    spec: ExperimentSpec,
    *,
    settings: Settings | None = None,
    run_dir: str | Path | None = None,
    concurrency: int | None = None,
    cost_model: CostModel | None = None,
    ledger: Ledger | None = None,
) -> ExperimentPlan:
    """Describe what :func:`run` would launch next, without writing anything.

    For an existing run directory the journal is read (not locked) and only
    runnable units are planned.  For a paid spec the cost lines come from
    ``cost_model`` (keyed by condition id) or the spec's ``[cost]`` sections,
    and, when ``ledger`` is given, the gate's answer (read-only
    :func:`~cascadebench.budget.check_spend`) is included.  The commands show
    the batch layout; paid batches would additionally carry the per-trial cap
    granted by the gate (shown here as the condition's upper estimate).
    """
    cfg = _settings(settings)
    paths = _run_paths(spec, cfg, run_dir)
    n = _concurrency(spec, cfg, concurrency)
    snapshots = _planned_snapshots(spec, paths)
    units = make_units(spec.name, snapshots, [c.id for c in spec.conditions], spec.attempts)
    state = replay_journal(paths.journal) if paths.journal.is_file() else None
    runnable = _runnable(units, state, None) if state is not None else list(units)
    n_done = (
        0
        if state is None
        else sum(
            1
            for u in units
            if (r := state.units.get(u.unit_id)) is not None and r.state is UnitState.DONE
        )
    )
    model, missing = _cost_model(spec, cost_model)
    overlay, _ = _overlay_path(spec, paths)
    harbor_bin = "harbor"
    seq = (_batch_seqs(paths) or [0])[-1] + 1
    planned: list[PlannedBatch] = []
    for offset, batch in enumerate(plan_batches(runnable, batch_size=spec.batch_size)):
        job_name = _job_name(spec, seq + offset)
        caps = {c: model.upper(c) for c in batch.conditions if c in model.groups}
        agents = _agents(spec, batch, caps)
        job = _job_spec(
            spec,
            batch,
            agents,
            job_name=job_name,
            jobs_dir=paths.jobs,
            n_concurrent=n,
            overlay=overlay,
        )
        config_path = job_paths(paths.jobs, job_name)["config"]
        planned.append(
            PlannedBatch(
                job_name=job_name,
                tasks=tuple(task.dir_name for task in batch.tasks),
                conditions=batch.conditions,
                units=tuple(unit.label for unit in batch.units),
                n_concurrent=n,
                paid=job.paid,
                command=tuple(harbor_command(job, config_path=config_path, harbor_bin=harbor_bin)),
                harbor_config=harbor_config(job),
            )
        )
    cost_lines = []
    paid_counts = Counter(u.condition for u in runnable if spec.condition(u.condition).paid)
    for condition in spec.conditions:
        if not condition.paid:
            continue
        if condition.id in model.groups:
            estimate = model.estimate(condition.id)
            cost_lines.append(
                CostLine(
                    condition.id,
                    paid_counts[condition.id],
                    estimate.expected,
                    estimate.upper,
                    estimate.label,
                )
            )
        else:
            cost_lines.append(
                CostLine(condition.id, paid_counts[condition.id], None, None, "no estimate")
            )
    result = ExperimentPlan(
        experiment=spec.name,
        run_dir=paths.root,
        spec_hash=spec_hash(spec),
        concurrency=n,
        tasks=tuple(snapshots),
        n_units=len(units),
        n_done=n_done,
        n_runnable=len(runnable),
        batches=tuple(planned),
        paid=spec.paid,
        cost=tuple(cost_lines),
        missing_estimates=tuple(missing),
        gate="not applicable (free conditions only)",
    )
    if spec.paid:
        result = dataclasses.replace(result, gate=_gate_preview(spec, result, ledger, missing))
    return result


def _gate_preview(
    spec: ExperimentSpec, planned: ExperimentPlan, ledger: Ledger | None, missing: Sequence[str]
) -> str:
    if missing:
        return f"WOULD REFUSE: no cost estimate for {', '.join(missing)}"
    if planned.upper_total <= 0:
        return "nothing paid is runnable"
    if ledger is None:
        return "WOULD REFUSE: no ledger given"
    decision = check_spend(ledger, experiment=spec.name, amount=planned.upper_total)
    if decision.allowed:
        return f"would pass: headroom {decision.headroom} USD, available {decision.available} USD"
    return "WOULD REFUSE: " + "; ".join(decision.reasons)


# --------------------------------------------------------------------------- run / resume


def run(
    spec: ExperimentSpec,
    *,
    run_dir: str | Path | None = None,
    settings: Settings | None = None,
    concurrency: int | None = None,
    dry_run: bool = False,
    stop_event: threading.Event | None = None,
    ledger: Ledger | None = None,
    cost_model: CostModel | None = None,
    launcher: Launcher | None = None,
    sweeper: Sweeper | None = None,
    max_batches: int | None = None,
    install_signal_handlers: bool = False,
    orphan_wait_s: float = 600.0,
    echo: Callable[[str], None] | None = None,
) -> RunReport:
    """Run (or continue) an experiment until every unit has its outcome or a stop.

    Args:
        spec: The experiment.
        run_dir: Its run directory (default ``settings.paths.jobs / spec.name``).
            An existing run directory must hold the same spec.
        settings: Settings (default :func:`~cascadebench.config.load_settings`).
        concurrency: Harbor ``-n`` for the batches launched by this
            invocation (default ``spec.concurrency``, else
            ``settings.concurrency.trials``).  It may differ between
            invocations; it never changes inside a batch.
        dry_run: Print (via ``echo``, default ``print``) and return the plan,
            the Harbor commands and the cost estimate; launch and write nothing.
        stop_event: Set it to stop: the running batch gets one SIGINT, is
            reconciled, and no further batch starts.
        ledger: The budget ledger.  Required for any paid batch; the runner
            refuses (``SpendNotAuthorized``) without it or without an
            authorization recorded on it.
        cost_model: Per-condition estimates (keyed by condition id) that take
            precedence over the spec's ``[cost]`` sections.
        launcher: Replaces :func:`cascadebench.harbor.run_job` (tests).
        sweeper: Replaces :func:`cascadebench.harbor.sweep_job_orphans` (tests).
        max_batches: Launch at most this many batches in this invocation.
        install_signal_handlers: Turn SIGINT/SIGTERM into ``stop_event``
            (main thread only).
        orphan_wait_s: How long recovery waits for a Harbor process left by a
            dead invocation to exit before killing it.
        echo: Progress lines (default: silent, except ``print`` for a dry run).

    Raises:
        SpendNotAuthorized: A paid batch was refused by the budget gate.
        PaidBatchRefusedError: A paid batch was refused before the gate (a task
            reads Harbor's environment, or the env file is unusable).
        SpecMismatchError: ``run_dir`` belongs to another spec.
        RunLockedError: Another invocation works on ``run_dir``.
        HarborJobAbortedError: Harbor exited abnormally on its own;
            :class:`NoProgressError` after ``limits.max_no_progress_batches``
            consecutive batches without a trial result.
        RunnerError: Something requires a human (a blocked batch with
            unattributable trials, see :func:`resolve_blocked`; a Harbor process
            that will not exit).

    The budget halting rule (``limits``) and :func:`request_stop` end an
    invocation as a stop (``RunReport.stopped`` with its ``stop_reason``), not an
    exception.
    """
    cfg = _settings(settings)
    paths = _run_paths(spec, cfg, run_dir)
    n = _concurrency(spec, cfg, concurrency)
    if dry_run:
        planned = plan(
            spec,
            settings=cfg,
            run_dir=paths.root,
            concurrency=n,
            cost_model=cost_model,
            ledger=ledger,
        )
        estimates = {line.condition: line.upper_total for line in planned.cost if line.upper_total}
        if ledger is not None and estimates and not planned.missing_estimates:
            # The gate in dry-run mode: validates the estimates, reads and writes nothing.
            require_authorization(
                ledger, experiment=spec.name, estimates=estimates, basis="dry run", dry_run=True
            )
        (echo or print)(planned.render())
        return RunReport(
            experiment=spec.name,
            run_dir=paths.root,
            session_id=None,
            dry_run=True,
            plan=planned,
            batches=(),
            stopped=False,
            stop_reason=None,
            complete=planned.n_runnable == 0,
            states={},
            results_path=None,
            events_path=None,
        )
    say = echo or (lambda _line: None)
    paths.root.mkdir(parents=True, exist_ok=True)
    stop = stop_event if stop_event is not None else threading.Event()
    session = new_session_id()
    since_ns = time.time_ns()
    with (
        run_lock(paths.lock, owner={"session": session, "purpose": "run", "experiment": spec.name}),
        _signal_handlers(stop, install_signal_handlers),
        _stop_file_watch(paths, stop, since_ns) as watch,
    ):
        return _run_locked(
            spec,
            paths=paths,
            settings=cfg,
            n=n,
            stop=stop,
            ledger=ledger,
            cost_model=cost_model,
            launcher=launcher or run_job,
            sweeper=sweeper or sweep_job_orphans,
            max_batches=max_batches,
            orphan_wait_s=orphan_wait_s,
            say=say,
            session=session,
            watch=watch,
        )


@dataclass(frozen=True)
class StopRequest:
    """What :func:`request_stop` did: the file it wrote and who holds the run lock."""

    path: Path
    owner: Mapping[str, Any] | None  # None: no runner is working on the run directory now


def request_stop(run_dir: str | Path, *, reason: str = "") -> StopRequest:
    """Ask the runner working on ``run_dir`` to stop gracefully.

    Writes ``<run_dir>/stop.request``.  The runner polls for it (every
    :data:`STOP_POLL_S` seconds, during a batch and between batches) and then
    behaves exactly as if its ``stop_event`` had been set: the running batch
    gets one SIGINT, is reconciled and closed, no further batch starts, and
    ``resume()`` continues later.  The runner deletes the file when it ends.

    A request found by an invocation that took the lock *after* the request
    was written is stale and is deleted unread (it was meant for a runner that
    is gone), so a request made while no runner is running never stops a later
    one.  ``StopRequest.owner`` (from :func:`lock_owner`) says which runner
    (pid, session) was working on the directory when the request was written;
    ``None`` means none was.
    """
    root = Path(run_dir).absolute()
    if not (root / "spec.json").is_file():
        raise RunnerError(f"{root} is not a run directory (no spec.json)")
    paths = RunPaths(root)
    write_json_atomic(
        paths.stop_request,
        {"requested_at": utc_now(), "requested_by_pid": os.getpid(), "reason": reason},
    )
    return StopRequest(path=paths.stop_request, owner=lock_owner(root))


#: How often a running invocation looks for ``stop.request``.
STOP_POLL_S: Final = 0.25


class _StopWatch:
    """Polls for ``stop.request`` in a daemon thread and sets the stop event."""

    def __init__(self, paths: RunPaths, stop: threading.Event) -> None:
        self.paths = paths
        self.stop = stop
        self.requested = False
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._poll, name="runner-stop-file", daemon=True)

    def check(self) -> bool:
        """Look once; set the stop event if a request is there.  Returns whether one is."""
        if self.paths.stop_request.exists():
            self.requested = True
            self.stop.set()
        return self.requested

    def _poll(self) -> None:
        while not self._done.wait(STOP_POLL_S):
            if self.check():
                return


@contextlib.contextmanager
def _stop_file_watch(paths: RunPaths, stop: threading.Event, since_ns: int) -> Iterator[_StopWatch]:
    """Delete a stale stop request, watch for a new one while the body runs, then clean up."""
    with contextlib.suppress(FileNotFoundError):
        if paths.stop_request.stat().st_mtime_ns < since_ns:
            paths.stop_request.unlink()  # written before this invocation took the lock
    watch = _StopWatch(paths, stop)
    watch._thread.start()
    try:
        yield watch
    finally:
        watch._done.set()
        watch._thread.join(5)
        with contextlib.suppress(FileNotFoundError):
            paths.stop_request.unlink()


def resume(run_dir: str | Path, **kwargs: Any) -> RunReport:
    """Continue the experiment in ``run_dir`` with its frozen ``spec.json``; see :func:`run`."""
    root = Path(run_dir).absolute()
    spec_file = root / "spec.json"
    if not spec_file.is_file():
        raise RunnerError(f"{root} is not a run directory (no spec.json)")
    spec = ExperimentSpec.model_validate(read_json(spec_file))
    return run(spec, run_dir=root, **kwargs)


def _init_spec(paths: RunPaths, spec: ExperimentSpec) -> dict[str, Any] | None:
    """Freeze or compare ``spec.json``; return ``{"old", "new"}`` limits if they changed."""
    frozen = spec.model_dump(mode="json")
    if paths.spec.is_file():
        stored = ExperimentSpec.model_validate(read_json(paths.spec))
        if spec_hash(stored) != spec_hash(spec):
            raise SpecMismatchError(
                f"{paths.root} was created for a different spec of {stored.name!r}; use a new run"
                " directory, or resume() to continue with the frozen spec"
            )
        if stored.limits != spec.limits:
            # Operational limits are not part of the experiment's identity: a human changed
            # them (to continue after a halt, say).  Keep them for later resume() calls too.
            write_json_atomic(paths.spec, frozen)
            return {
                "old": stored.limits.model_dump(mode="json"),
                "new": spec.limits.model_dump(mode="json"),
            }
        return None
    write_json_atomic(paths.spec, frozen)
    return None


def _scan_host_references(
    snapshots: Sequence[TaskSnapshot], overlay: Path | None
) -> tuple[dict[str, tuple[HostReference, ...]], tuple[HostReference, ...]]:
    """Host-environment references per task digest, and those of the overlay."""
    per_task = {snap.digest: find_host_interpolation(snap.path) for snap in snapshots}
    overlay_refs = find_host_interpolation(None, extra_compose=overlay) if overlay else ()
    return per_task, overlay_refs


def _paid_spend_so_far(
    spec: ExperimentSpec,
    paths: RunPaths,
    ledger: Ledger,
    units: Mapping[str, Unit],
    cost_model: CostModel | None,
) -> tuple[Decimal, Decimal, int]:
    """``(actual, expected, finished)`` over this run's paid trials with a booked cost.

    ``actual`` is every spend the ledger holds under this run's ledger units
    (duplicate and discarded trials included); ``expected`` is the expected
    per-trial cost of each paid trial that has a booked spend; ``finished`` is
    their number.  Trials released as never started count in neither.
    """
    model, _ = _cost_model(spec, cost_model)
    expected_by_key: dict[str, Decimal] = {}
    extra: set[str] = set()
    experiment = spec.name
    manifests = sorted(paths.batches.glob("*.json")) if paths.batches.is_dir() else []
    for path in manifests:
        manifest = read_json(path)
        paid = manifest.get("paid") or {}
        if not paid:
            continue
        experiment = paid.get("experiment", experiment)
        recorded = paid.get("expected") or {}
        estimates = paid.get("estimates") or {}
        for unit_id, key in (paid.get("units") or {}).items():
            unit = units.get(unit_id)
            if key in recorded:
                expected = Decimal(str(recorded[key]))
            elif unit is not None and unit.condition in model.groups:
                expected = model.expected(unit.condition)
            else:
                expected = Decimal(str(estimates.get(key, "0")))
            expected_by_key[key] = expected
        extra.update(((manifest.get("outcome") or {}).get("extra_spends") or {}).keys())
    spent: dict[str, Decimal] = {}
    for entry in ledger.read().entries:
        body = entry.body
        if (
            isinstance(body, Spend)
            and body.experiment == experiment
            and (body.unit in expected_by_key or body.unit in extra)
        ):
            spent[body.unit] = spent.get(body.unit, Decimal(0)) + body.amount
    finished = [key for key in expected_by_key if key in spent]
    actual = sum(spent.values(), Decimal(0))
    expected_total = sum((expected_by_key[key] for key in finished), Decimal(0))
    return actual, expected_total, len(finished)


def _halt_decision(
    spec: ExperimentSpec,
    paths: RunPaths,
    ledger: Ledger,
    units: Mapping[str, Unit],
    cost_model: CostModel | None,
) -> HaltDecision | None:
    """The budget package's halting rule applied to this run's paid spend so far.

    ``None`` when the ledger cannot be read: the budget gate, which comes next,
    then refuses the batch (closed as ``refused``, nothing reserved or launched).
    """
    try:
        actual, expected, finished = _paid_spend_so_far(spec, paths, ledger, units, cost_model)
    except LedgerError:
        return None
    rule = HaltingRule(
        factor=to_money(spec.limits.halt_factor, what="limits.halt_factor"),
        min_completed_units=spec.limits.halt_min_completed,
    )
    return rule.evaluate(actual=actual, expected=expected, completed_units=finished)


def _made_progress(statuses: Mapping[str, int]) -> bool:
    """Whether any trial of a batch ran to its end (a result, even a failed one)."""
    return any(statuses.get(name, 0) for name in PROGRESS_STATUSES)


def _prepare_snapshots(
    spec: ExperimentSpec, settings: Settings, paths: RunPaths, events: EventLog
) -> tuple[list[TaskSnapshot], Path | None]:
    if paths.manifest.is_file():
        manifest = read_json(paths.manifest)
        snapshots = snapshots_from_manifest(manifest)
        for snap in snapshots:
            actual = hash_tree(snap.path, ignore=SNAPSHOT_IGNORE).digest
            if actual != snap.digest or verify_mtimes(snap.path):
                raise SnapshotError(f"task snapshot {snap.path} was modified after creation")
            if (
                snap.source.is_dir()
                and hash_tree(snap.source, ignore=SNAPSHOT_IGNORE).digest != snap.digest
            ):
                events.emit("snapshot.source_changed", task=snap.dir_name, source=str(snap.source))
        overlay_info = manifest.get("extra_compose")
        overlay = None
        if overlay_info:
            overlay = Path(overlay_info["snapshot"])
            if sha256_file(overlay) != overlay_info["sha256"]:
                raise SnapshotError(f"Compose overlay snapshot {overlay} was modified")
        return snapshots, overlay
    snapshots = snapshot_tasks(spec.tasks, paths.tasks)
    for snap in snapshots:
        events.emit(
            "snapshot.ready",
            task=snap.dir_name,
            digest=snap.digest,
            path=str(snap.path),
            harbor_digest=snap.harbor_digest,
        )
    overlay, digest = _overlay_path(spec, paths)
    if overlay is not None and spec.extra_compose is not None:
        overlay.parent.mkdir(parents=True, exist_ok=True)
        if not overlay.exists():
            shutil.copyfile(spec.extra_compose, overlay)
    write_json_atomic(
        paths.manifest,
        build_manifest(
            spec=spec,
            settings=settings,
            snapshots=snapshots,
            overlay=overlay,
            overlay_sha256=digest,
        ),
    )
    return snapshots, overlay


def _run_locked(
    spec: ExperimentSpec,
    *,
    paths: RunPaths,
    settings: Settings,
    n: int,
    stop: threading.Event,
    ledger: Ledger | None,
    cost_model: CostModel | None,
    launcher: Launcher,
    sweeper: Sweeper,
    max_batches: int | None,
    orphan_wait_s: float,
    say: Callable[[str], None],
    session: str,
    watch: _StopWatch,
) -> RunReport:
    limits_changed = _init_spec(paths, spec)
    events = EventLog(paths.events, run_id=spec.name, fsync=settings.logging.fsync)
    events.emit(
        "run.start",
        session=session,
        pid=os.getpid(),
        concurrency=n,
        spec_hash=spec_hash(spec),
        settings_fingerprint=settings_fingerprint(settings),
    )
    if limits_changed is not None:
        events.emit("spec.limits_changed", **limits_changed)
        say(f"run limits changed: {limits_changed['old']} -> {limits_changed['new']}")
    snapshots, overlay = _prepare_snapshots(spec, settings, paths, events)
    units = make_units(spec.name, snapshots, [c.id for c in spec.conditions], spec.attempts)
    by_id = {unit.unit_id: unit for unit in units}
    journal = RunJournal(paths.journal, session)
    added = journal.register([unit.work_unit for unit in units], _plan_hash(spec, units))
    if added:
        events.emit("journal.registered", units=added)
    host_refs, overlay_refs = _scan_host_references(snapshots, overlay)
    _warn_host_references(spec, snapshots, host_refs, overlay_refs, events, say)
    _warn_ignored_env(spec, events, say)

    reports: list[BatchReport] = []
    blocks: list[dict[str, Any]] = []
    try:
        for manifest_path in sorted(paths.batches.glob("*.json")) if paths.batches.is_dir() else []:
            manifest = read_json(manifest_path)
            if manifest.get("state") in _OPEN_STATES:
                say(f"recovering batch {manifest['job_name']} left open by an earlier invocation")
                reports.append(
                    _recover_batch(
                        manifest,
                        spec=spec,
                        paths=paths,
                        journal=journal,
                        events=events,
                        ledger=ledger,
                        units=by_id,
                        sweeper=sweeper,
                        orphan_wait_s=orphan_wait_s,
                    )
                )
        _write_results(paths, spec, units, journal.state())
        stop_reason = _run_batches(
            spec,
            paths=paths,
            journal=journal,
            events=events,
            ledger=ledger,
            cost_model=cost_model,
            units=units,
            by_id=by_id,
            n=n,
            overlay=overlay,
            host_refs=host_refs,
            overlay_refs=overlay_refs,
            launcher=launcher,
            stop=stop,
            max_batches=max_batches,
            reports=reports,
            say=say,
            watch=watch,
        )
    finally:
        # Whatever happened, the tidy outputs reflect the journal.
        with contextlib.suppress(OSError):
            blocks = _write_results(paths, spec, units, journal.state())
    if watch.requested:
        events.emit("run.stop_requested", source="stop.request", path=str(paths.stop_request))
        say(f"stop requested through {paths.stop_request}")
    state = journal.state()
    complete = state.all_done
    if blocks:
        events.emit("run.unbalanced", blocks=[b["block"] for b in blocks])
        for block in blocks:
            say(_block_note(block))
    events.emit(
        "run.end",
        session=session,
        complete=complete,
        stop_reason=stop_reason,
        states=_state_counts(state),
    )
    say(f"run {'complete' if complete else 'incomplete'}: {_state_counts(state)}")
    return RunReport(
        experiment=spec.name,
        run_dir=paths.root,
        session_id=session,
        dry_run=False,
        plan=None,
        batches=tuple(reports),
        stopped=stop_reason is not None and not complete,
        stop_reason=stop_reason,
        complete=complete,
        states=_state_counts(state),
        results_path=paths.results,
        events_path=paths.events,
        unbalanced_blocks=tuple(blocks),
    )


def _warn_host_references(
    spec: ExperimentSpec,
    snapshots: Sequence[TaskSnapshot],
    host_refs: Mapping[str, Sequence[HostReference]],
    overlay_refs: Sequence[HostReference],
    events: EventLog,
    say: Callable[[str], None],
) -> None:
    """Report tasks that read Harbor's environment (refused for paid batches later)."""
    for snap in snapshots:
        refs = host_refs.get(snap.digest, ())
        if refs:
            events.emit(
                "task.host_interpolation",
                task=snap.dir_name,
                references=[ref.describe() for ref in refs],
                paid=spec.paid,
            )
            say(
                f"warning: task {snap.dir_name} reads variables of Harbor's environment"
                f" ({', '.join(sorted({ref.name for ref in refs}))});"
                + (" paid batches on it are refused" if spec.paid else " its results depend on it")
            )
    if overlay_refs:
        events.emit(
            "task.host_interpolation",
            task=None,
            references=[ref.describe() for ref in overlay_refs],
            paid=spec.paid,
        )
        say(
            "warning: the Compose overlay reads variables of Harbor's environment"
            f" ({', '.join(sorted({ref.name for ref in overlay_refs}))})"
        )


def _warn_ignored_env(spec: ExperimentSpec, events: EventLog, say: Callable[[str], None]) -> None:
    """Name (never show) the env-file variables that the allow-list keeps from Harbor."""
    if not spec.paid or spec.secrets_env_file is None:
        return
    try:
        names = set(parse_env_file(spec.secrets_env_file))
    except EnvFileError:
        return  # reported, and the batch refused, by the paid-batch check
    allowed = {c.api_key_name for c in spec.conditions if c.paid and c.api_key_name}
    ignored = sorted(names - allowed - set(spec.env_allow))
    if ignored:
        events.emit("env.ignored", env_file=str(spec.secrets_env_file), names=ignored)
        say(
            f"warning: {len(ignored)} variable(s) of {spec.secrets_env_file} are not"
            f" allow-listed and do not reach Harbor: {', '.join(ignored)}"
        )


def _run_batches(
    spec: ExperimentSpec,
    *,
    paths: RunPaths,
    journal: RunJournal,
    events: EventLog,
    ledger: Ledger | None,
    cost_model: CostModel | None,
    units: Sequence[Unit],
    by_id: Mapping[str, Unit],
    n: int,
    overlay: Path | None,
    host_refs: Mapping[str, Sequence[HostReference]],
    overlay_refs: Sequence[HostReference],
    launcher: Launcher,
    stop: threading.Event,
    max_batches: int | None,
    reports: list[BatchReport],
    say: Callable[[str], None],
    watch: _StopWatch,
) -> str | None:
    """Launch batches until nothing is runnable or a stop; return the stop reason."""
    launched = 0
    no_progress = 0
    while True:
        if watch.check() or stop.is_set():
            return "stop requested"
        if max_batches is not None and launched >= max_batches:
            return f"max_batches={max_batches} reached"
        runnable = _runnable(units, journal.state(), journal.session_id)
        if not runnable:
            return None
        batch = plan_batches(runnable, batch_size=spec.batch_size)[0]
        if ledger is not None and any(spec.condition(c).paid for c in batch.conditions):
            decision = _halt_decision(spec, paths, ledger, by_id, cost_model)
            if decision is not None and decision.halt:
                events.emit(
                    "budget.halted",
                    reason=decision.reason,
                    actual=str(decision.actual),
                    expected=str(decision.expected),
                    threshold=str(decision.threshold),
                    finished=decision.completed_units,
                    factor=spec.limits.halt_factor,
                )
                message = (
                    f"budget halting rule: {decision.reason}. No further paid batch is started;"
                    " check the cost estimate and the ledger. To continue, raise"
                    " limits.halt_factor (or halt_min_completed) in the spec and call run() with"
                    " it (resume() keeps the values in spec.json)."
                )
                say(message)
                return message
        report, outcome = _launch_batch(
            batch,
            spec=spec,
            paths=paths,
            journal=journal,
            events=events,
            ledger=ledger,
            cost_model=cost_model,
            units=by_id,
            n=n,
            overlay=overlay,
            host_refs=host_refs,
            overlay_refs=overlay_refs,
            launcher=launcher,
            stop=stop,
            say=say,
        )
        launched += 1
        reports.append(report)
        _write_results(paths, spec, units, journal.state())
        no_progress = 0 if _made_progress(report.statuses) else no_progress + 1
        limit = spec.limits.max_no_progress_batches
        if outcome is not None and outcome.stopped:
            if not (outcome.timed_out and not stop.is_set()):
                return "stop requested"
            # A batch timeout stops that batch only; its cancelled units are planned again
            # (free units as interruptions, paid units within retry.max_paid_reruns).
            events.emit("batch.timeout", job=report.job_name, timeout_s=spec.batch_timeout_s)
        elif outcome is not None and outcome.exit_code not in (0, None):
            events.emit("run.aborted", job=report.job_name, exit_code=outcome.exit_code)
            raise HarborJobAbortedError(
                f"Harbor exited with {outcome.exit_code} for {report.job_name} without being asked"
                f" to stop; see {outcome.log_path}"
            )
        elif sum(report.statuses.values()) and report.statuses.get("NOT_STARTED") == report.n_units:
            events.emit("run.aborted", job=report.job_name, reason="no trial started")
            raise HarborJobAbortedError(
                f"Harbor ran no trial of {report.job_name} although it was not stopped; relaunching"
                " would loop. See the batch's Harbor log next to its job directory."
            )
        if no_progress >= limit:
            events.emit(
                "run.aborted",
                job=report.job_name,
                reason="no progress",
                consecutive_batches=no_progress,
            )
            raise NoProgressError(
                f"{no_progress} consecutive batch(es) ended without any trial producing a result"
                f" (last: {report.job_name}, statuses {dict(report.statuses)}"
                + (
                    f", stopped by batch_timeout_s={spec.batch_timeout_s}"
                    if report.timed_out
                    else ""
                )
                + "); relaunching would loop. Look at the batches' Harbor logs: an environment"
                " that takes longer than batch_timeout_s to build or start, or trials that are"
                " always cancelled or killed. limits.max_no_progress_batches sets the limit."
            )


def _batch_manifest(
    spec: ExperimentSpec, batch: BatchPlan, *, job_name: str, seq: int, session: str, n: int
) -> dict[str, Any]:
    return {
        "format": _BATCH_FORMAT,
        "experiment": spec.name,
        "job_name": job_name,
        "seq": seq,
        "session": session,
        "state": "planned",
        "created_at": utc_now(),
        "concurrency": n,
        "tasks": [
            {
                "digest": t.digest,
                "dir_name": t.dir_name,
                "path": str(t.path),
                "harbor_digest": t.harbor_digest,
            }
            for t in batch.tasks
        ],
        "conditions": list(batch.conditions),
        "units": [
            {
                "unit_id": u.unit_id,
                "label": u.label,
                "task": u.task.digest,
                "condition": u.condition,
                "attempt": u.attempt,
            }
            for u in batch.units
        ],
        "agents": {},
        "paid": None,
    }


def _close(paths: RunPaths, manifest: dict[str, Any], state: str, **extra: Any) -> None:
    manifest["state"] = state
    manifest["closed_at"] = utc_now()
    manifest.update(extra)
    write_json_atomic(paths.batch_manifest(manifest["job_name"]), manifest)


def _gate(
    spec: ExperimentSpec,
    batch: BatchPlan,
    manifest: dict[str, Any],
    *,
    paths: RunPaths,
    journal: RunJournal,
    events: EventLog,
    ledger: Ledger | None,
    cost_model: CostModel | None,
) -> tuple[Any, dict[str, str], dict[str, Decimal]]:
    """Pass the budget gate for the paid units of ``batch``; returns (permit, keys, caps)."""
    paid_units = [u for u in batch.units if spec.condition(u.condition).paid]
    if not paid_units:
        return None, {}, {}
    model, missing = _cost_model(spec, cost_model)
    reasons = []
    if ledger is None:
        reasons.append(
            "no budget ledger was given; a paid batch needs the ledger and an authorization"
        )
    missing_here = sorted({u.condition for u in paid_units} & set(missing))
    if missing_here:
        reasons.append(f"no cost estimate for condition(s) {', '.join(missing_here)}")
    keys = {u.unit_id: ledger_unit_key(u, journal.get(u.unit_id).attempts + 1) for u in paid_units}
    estimates: dict[str, Decimal] = {}
    if not missing_here:
        try:
            estimates = {keys[u.unit_id]: model.upper(u.condition) for u in paid_units}
        except MissingEstimateError as exc:
            reasons.append(str(exc))
    if reasons or ledger is None:
        _close(paths, manifest, "refused", refusal=reasons)
        events.emit("budget.refused", job=manifest["job_name"], reasons=reasons)
        raise SpendNotAuthorized(spec.name, total(estimates), reasons)
    # Ledger unit keys do not name the run directory, so two run directories of one
    # experiment share them; the reservation's note says which batch made it, and
    # settlement only ever touches a reservation that this batch made (reconcile._settle).
    owner = reservation_owner(paths.root, manifest["job_name"])
    manifest["paid"] = {
        "experiment": spec.name,
        "units": keys,
        "estimates": {key: str(value) for key, value in estimates.items()},
        # expected per-trial cost of each unit: the halting rule's yardstick
        "expected": {keys[u.unit_id]: str(model.expected(u.condition)) for u in paid_units},
        "owner": owner,
    }
    write_json_atomic(paths.batch_manifest(manifest["job_name"]), manifest)
    basis = "; ".join(sorted({model.estimate(u.condition).label for u in paid_units}))
    try:
        permit = require_authorization(
            ledger, experiment=spec.name, estimates=estimates, basis=basis[:9000], note=owner
        )
    except SpendNotAuthorized as exc:
        _close(paths, manifest, "refused", refusal=list(exc.reasons))
        events.emit("budget.refused", job=manifest["job_name"], reasons=list(exc.reasons))
        raise
    except Exception as exc:
        # A failed append writes nothing (budget.ledger), so nothing is reserved: refuse the
        # batch instead of leaving it open for a recovery that would settle its keys.
        _close(paths, manifest, "refused", refusal=[repr(exc)])
        events.emit("budget.refused", job=manifest["job_name"], reasons=[repr(exc)])
        raise
    manifest["paid"]["reservation"] = {
        "seq": permit.reservation_seq,
        "hash": permit.reservation_hash,
    }
    events.emit(
        "budget.reserved", job=manifest["job_name"], total=str(permit.total), units=len(keys)
    )
    caps: dict[str, Decimal] = {}
    for unit in paid_units:
        cap = permit.cap_for(keys[unit.unit_id])
        caps[unit.condition] = min(cap, caps.get(unit.condition, cap))
    return permit, keys, caps


def _paid_batch_problems(
    spec: ExperimentSpec,
    batch: BatchPlan,
    host_refs: Mapping[str, Sequence[HostReference]],
    overlay_refs: Sequence[HostReference],
) -> list[str]:
    """Why a paid batch must not reach the gate (empty: nothing found)."""
    problems = []
    refs = [ref for task in batch.tasks for ref in host_refs.get(task.digest, ())]
    refs += list(overlay_refs)
    if refs:
        problems.append(
            "a task or the Compose overlay interpolates variables of Harbor's environment, which"
            " for a paid batch holds the experiment key: "
            + "; ".join(sorted({ref.describe() for ref in refs}))
        )
    if spec.secrets_env_file is None:
        problems.append("a paid batch needs secrets_env_file")
        return problems
    try:
        defined = set(parse_env_file(spec.secrets_env_file))
    except EnvFileError as exc:
        problems.append(str(exc))
        return problems
    for condition_id in batch.conditions:
        condition = spec.condition(condition_id)
        if condition.paid and condition.api_key_name not in defined:
            problems.append(
                f"condition {condition.id!r} selects its key with api_key_name"
                f" {condition.api_key_name!r}, which {spec.secrets_env_file} does not define"
            )
    missing = sorted(set(spec.env_allow) - defined)
    if missing:
        problems.append(f"env_allow names {missing}, which {spec.secrets_env_file} does not define")
    return problems


def _launch_batch(
    batch: BatchPlan,
    *,
    spec: ExperimentSpec,
    paths: RunPaths,
    journal: RunJournal,
    events: EventLog,
    ledger: Ledger | None,
    cost_model: CostModel | None,
    units: Mapping[str, Unit],
    n: int,
    overlay: Path | None,
    host_refs: Mapping[str, Sequence[HostReference]],
    overlay_refs: Sequence[HostReference],
    launcher: Launcher,
    stop: threading.Event,
    say: Callable[[str], None],
) -> tuple[BatchReport, JobOutcome | None]:
    seq = (_batch_seqs(paths) or [0])[-1] + 1
    job_name = _job_name(spec, seq)
    manifest = _batch_manifest(
        spec, batch, job_name=job_name, seq=seq, session=journal.session_id, n=n
    )
    write_json_atomic(paths.batch_manifest(job_name), manifest)
    if any(spec.condition(c).paid for c in batch.conditions):
        reasons = _paid_batch_problems(spec, batch, host_refs, overlay_refs)
        if reasons:
            # Before the gate: nothing is reserved, claimed or launched.
            _close(paths, manifest, "refused", refusal=reasons)
            events.emit("batch.refused", job=job_name, reasons=reasons)
            raise PaidBatchRefusedError(f"paid batch {job_name} refused: " + "; ".join(reasons))
    permit, keys, caps = _gate(
        spec,
        batch,
        manifest,
        paths=paths,
        journal=journal,
        events=events,
        ledger=ledger,
        cost_model=cost_model,
    )
    agents = _agents(spec, batch, caps)
    job = _job_spec(
        spec, batch, agents, job_name=job_name, jobs_dir=paths.jobs, n_concurrent=n, overlay=overlay
    )
    manifest["agents"] = agents
    manifest["harbor_config"] = harbor_config(job)
    write_json_atomic(paths.batch_manifest(job_name), manifest)
    for unit in batch.units:
        journal.claim(unit.unit_id)
    manifest["state"] = "launched"
    manifest["launched_at"] = utc_now()
    write_json_atomic(paths.batch_manifest(job_name), manifest)
    tmp = paths.tmp / job_name
    outcome: JobOutcome | None = None
    error: BaseException | None = None
    try:
        if permit is not None:
            for key in keys.values():
                require_reservation(ledger, permit, key)  # type: ignore[arg-type]
        events.emit(
            "batch.launch",
            job=job_name,
            units=len(batch.units),
            tasks=len(batch.tasks),
            conditions=list(batch.conditions),
            concurrency=n,
            paid=permit is not None,
        )
        say(
            f"batch {job_name}: {len(batch.tasks)} task(s) x {len(batch.conditions)} condition(s), -n {n}"
        )
        # A paid job also gets the permit and the ledger: run_job checks itself that the
        # permit reserves exactly this job's paid trials (allow_paid alone launches nothing).
        budget = {"permit": permit, "ledger": ledger} if permit is not None else {}
        outcome = launcher(
            job,
            tmp_dir=tmp,
            stop_event=stop,
            timeout_s=spec.batch_timeout_s,
            allow_paid=permit is not None,
            **budget,
        )
    except BaseException as exc:  # reconcile what exists, then propagate
        error = exc
    trials = load_trials(paths.jobs / job_name)
    result = reconcile_batch(
        manifest=manifest,
        trials=trials,
        units=units,
        spec=spec,
        journal=journal,
        events=events,
        ledger=ledger,
    )
    outcome_info: dict[str, Any] = {"statuses": dict(result.statuses)}
    if outcome is not None:
        outcome_info.update(
            exit_code=outcome.exit_code,
            stopped=outcome.stopped,
            timed_out=outcome.timed_out,
            killed=outcome.killed,
            duration_s=outcome.duration_s,
            orphans_removed=list(outcome.sweep.removed),
            sweep_errors=list(outcome.sweep.errors),
            leftovers=list(outcome.sweep.leftovers),
        )
    if error is not None:
        outcome_info["error"] = repr(error)
    if result.unattributed:
        outcome_info["unattributed"] = list(result.unattributed)
    if result.extra_spends:
        outcome_info["extra_spends"] = dict(result.extra_spends)
    if result.duplicates:
        outcome_info["duplicates"] = list(result.duplicates)
    _close(paths, manifest, "blocked" if result.unattributed else "closed", outcome=outcome_info)
    shutil.rmtree(tmp, ignore_errors=True)
    events.emit(
        "batch.end",
        job=job_name,
        **outcome_info,
        completed=len(result.completed),
        retried=len(result.failed),
    )
    say(f"batch {job_name} done: {dict(result.statuses)}")
    if result.unattributed:
        raise RunnerError(
            f"batch {job_name}: trials {result.unattributed} could not be attributed to units;"
            " the batch is blocked and the run stops so that nothing is re-run or paid twice."
            " status() shows each trial with its evidence; a human decides with"
            " resolve_blocked() (docs/RUNNER.md 4.1)."
        )
    if error is not None:
        raise error
    report = BatchReport(
        job_name=job_name,
        n_units=len(batch.units),
        exit_code=outcome.exit_code if outcome else None,
        stopped=bool(outcome and outcome.stopped),
        timed_out=bool(outcome and outcome.timed_out),
        killed=bool(outcome and outcome.killed),
        duration_s=outcome.duration_s if outcome else None,
        statuses=dict(result.statuses),
        completed=len(result.completed),
        retried=len(result.failed),
        orphans_removed=tuple(outcome.sweep.removed) if outcome else (),
    )
    return report, outcome


def _recover_batch(
    manifest: dict[str, Any],
    *,
    spec: ExperimentSpec,
    paths: RunPaths,
    journal: RunJournal,
    events: EventLog,
    ledger: Ledger | None,
    units: Mapping[str, Unit],
    sweeper: Sweeper,
    orphan_wait_s: float,
) -> BatchReport:
    job_name = manifest["job_name"]
    if not wait_job_unlocked(paths.jobs, job_name, timeout_s=orphan_wait_s):
        events.emit("recover.harbor_still_running", job=job_name, waited_s=orphan_wait_s)
        kill_orphaned_harbor(paths.jobs, job_name)
        if not wait_job_unlocked(paths.jobs, job_name, timeout_s=60.0):
            raise RunnerError(f"job {job_name} is still locked by a running process; stop it first")
    job_dir = paths.jobs / job_name
    sweep = sweeper(
        job_dir,
        task_paths=[task["path"] for task in manifest["tasks"]],
        tmp_dir=paths.tmp / job_name,
    )
    if sweep.removed or sweep.errors:
        events.emit(
            "recover.sweep", job=job_name, removed=list(sweep.removed), errors=list(sweep.errors)
        )
    trials = load_trials(job_dir)
    result: ReconcileResult = reconcile_batch(
        manifest=manifest,
        trials=trials,
        units=units,
        spec=spec,
        journal=journal,
        events=events,
        ledger=ledger,
    )
    info: dict[str, Any] = {
        "statuses": dict(result.statuses),
        "recovered_by": journal.session_id,
        "orphans_removed": list(sweep.removed),
        "sweep_errors": list(sweep.errors),
    }
    if result.unattributed:
        info["unattributed"] = list(result.unattributed)
    if result.extra_spends:
        info["extra_spends"] = dict(result.extra_spends)
    if result.duplicates:
        info["duplicates"] = list(result.duplicates)
    _close(paths, manifest, "blocked" if result.unattributed else "closed", outcome=info)
    shutil.rmtree(paths.tmp / job_name, ignore_errors=True)
    events.emit(
        "batch.recovered",
        job=job_name,
        **info,
        completed=len(result.completed),
        retried=len(result.failed),
    )
    if result.unattributed:
        raise RunnerError(
            f"batch {job_name} is blocked: trials {result.unattributed} could not be attributed"
            " to units. status() shows each with its evidence; a human decides with"
            " resolve_blocked() (docs/RUNNER.md 4.1)."
        )
    return BatchReport(
        job_name=job_name,
        n_units=len(manifest["units"]),
        exit_code=None,
        stopped=False,
        timed_out=False,
        killed=False,
        duration_s=None,
        statuses=dict(result.statuses),
        completed=len(result.completed),
        retried=len(result.failed),
        orphans_removed=tuple(sweep.removed),
        recovered=True,
    )


# --------------------------------------------------------------------------- status


def status(run_dir: str | Path) -> RunStatus:
    """Summarise a run directory without locking or changing anything."""
    root = Path(run_dir).absolute()
    spec = ExperimentSpec.model_validate(read_json(root / "spec.json"))
    paths = RunPaths(root)
    events_file = next(iter(sorted(root.glob("events*.jsonl"))), paths.events)
    paths = RunPaths(root, events_file.name)
    notes: list[str] = []
    state = replay_journal(paths.journal) if paths.journal.is_file() else None
    if state is None:
        notes.append("no journal yet")
    results: list[dict[str, Any]] = []
    if state is not None:
        for record in state.units.values():
            if record.state is UnitState.DONE and isinstance(record.result, dict):
                results.append(record.result)
    statuses = Counter(item.get("status", "?") for item in results)
    by_condition: dict[str, dict[str, Any]] = {}
    for condition in spec.conditions:
        rows = [item for item in results if item.get("condition") == condition.id]
        valid = [
            item["reward"] for item in rows if item.get("valid") and item.get("reward") is not None
        ]
        by_condition[condition.id] = {
            "done": len(rows),
            "valid": sum(1 for item in rows if item.get("valid")),
            "graded_error": sum(1 for item in rows if item.get("status") == "GRADED_ERROR"),
            "final_failures": sum(1 for item in rows if item.get("final_failure")),
            "suspect_rate_limit": sum(1 for item in rows if item.get("suspect_rate_limit")),
            "mean_reward_over_valid": (sum(valid) / len(valid)) if valid else None,
            "n_valid_rewards": len(valid),
        }
    open_batches, closed_batches, damaged = [], [], []
    blocked: list[dict[str, Any]] = []
    if paths.batches.is_dir():
        for item in sorted(paths.batches.glob("*.json")):
            manifest = read_json(item)
            (open_batches if manifest.get("state") in _OPEN_STATES else closed_batches).append(
                manifest["job_name"]
            )
            if manifest.get("state") == "blocked":
                blocked.append(manifest)
    if paths.jobs.is_dir():
        for job_dir in sorted(p for p in paths.jobs.iterdir() if p.is_dir()):
            damaged.extend(
                f"{job_dir.name}/{t.trial_name}"
                for t in load_trials(job_dir)
                if t.status.value == "DAMAGED"
            )
    units: list[Unit] = []
    if paths.manifest.is_file():
        snapshots = snapshots_from_manifest(read_json(paths.manifest))
        units = make_units(spec.name, snapshots, [c.id for c in spec.conditions], spec.attempts)
    blocks = unbalanced_blocks(units, state) if state is not None else []
    notes.extend(_block_note(block) for block in blocks)
    evidence: list[dict[str, Any]] = []
    for manifest in blocked:
        found = _unattributed_evidence(paths, manifest, state)
        evidence.extend(found)
        notes.append(
            f"batch {manifest['job_name']} is BLOCKED: {len(found)} trial(s) could not be"
            f" attributed ({', '.join(e['trial'] for e in found)}); see unattributed_trials. Only"
            " a human decides, with resolve_blocked() (docs/RUNNER.md 4.1)."
        )
    last_event = None
    if paths.events.is_file():
        for event in read_events(paths.events):
            last_event = event
    n_units = len(state.units) if state is not None else 0
    states = _state_counts(state) if state is not None else {}
    return RunStatus(
        experiment=spec.name,
        run_dir=root,
        spec_hash=spec_hash(spec),
        n_units=n_units,
        states=states,
        statuses=dict(statuses),
        by_condition=by_condition,
        open_batches=tuple(open_batches),
        closed_batches=tuple(closed_batches),
        damaged_trials=tuple(damaged),
        complete=bool(state is not None and n_units and state.all_done),
        last_event=last_event,
        notes=tuple(notes),
        unbalanced_blocks=tuple(blocks),
        blocked_batches=tuple(m["job_name"] for m in blocked),
        unattributed_trials=tuple(evidence),
    )


def _unattributed_evidence(
    paths: RunPaths, manifest: Mapping[str, Any], state: Any
) -> list[dict[str, Any]]:
    """Each trial of a blocked batch that cannot be attributed, with what is known about it."""
    job_name = manifest["job_name"]
    trials = load_trials(paths.jobs / job_name)
    assigned, unattributed = attribute_trials(manifest, trials)
    candidates = []
    for entry in manifest["units"]:
        record = state.units.get(entry["unit_id"]) if state is not None else None
        if entry["unit_id"] in assigned or (record is not None and record.state is UnitState.DONE):
            continue
        candidates.append(entry["label"])
    out = []
    for trial in unattributed:
        out.append(
            {
                "job": job_name,
                "trial": trial.trial_name,
                "trial_dir": str(trial.trial_dir),
                "status": trial.status.value,
                "task_dir_name": trial.task_dir_name,
                "task_path": trial.task_path,
                "task_digest": trial.task_digest,
                "agent": trial.agent,
                "model": trial.model,
                "agent_kwargs": {str(k): str(v) for k, v in trial.agent_kwargs.items()},
                "exception_type": trial.exception_type,
                "cost_usd": None if trial.cost_usd is None else str(trial.cost_usd),
                "cost_source": trial.cost_source,
                "started_at": None if trial.started_at is None else trial.started_at.isoformat(),
                "finished_at": None if trial.finished_at is None else trial.finished_at.isoformat(),
                "problem": trial.problem,
                "candidates": list(candidates),
                "paid_batch": bool(manifest.get("paid")),
            }
        )
    return out


# --------------------------------------------------------------------------- blocked batches


def _unit_in_batch(manifest: Mapping[str, Any], name: str) -> str | None:
    for entry in manifest["units"]:
        if name in (entry["unit_id"], entry["label"]):
            return str(entry["unit_id"])
    return None


def resolve_blocked(
    run_dir: str | Path,
    decisions: Sequence[TrialDecision | Mapping[str, Any]],
    *,
    decided_by: str,
    ledger: Ledger | None = None,
    settings: Settings | None = None,
) -> ResolveReport:
    """Apply a human's explicit decisions to the unattributed trials of blocked batches.

    ONLY A HUMAN MAKES THESE DECISIONS.  A trial is unattributable because its
    recorded task or agent entry matches no unit (or several): whether it is a
    unit's trial, and whose, is a judgement about evidence (``status()`` shows
    it, ``unattributed_trials``), and a wrong answer re-runs or pays a unit
    twice, or accepts a result for the wrong condition.  No code path of the
    project calls this function on its own, and an agent must not call it
    without the person's explicit decision for every trial.

    Each decision (:class:`TrialDecision`, or a mapping with the same keys)
    names one trial (``job``, ``trial``) and either attributes it to a unit of
    the same batch or discards it; ``reason`` is required.  Refused, with
    nothing changed: a batch that is not blocked, a trial that is not an
    unattributed trial of its batch, a blocked batch named by a decision some of
    whose unattributed trials have no decision, a unit that already has a trial
    or is named twice, a paid batch without ``ledger``.  Blocked batches no
    decision mentions are left blocked.

    Afterwards each resolved batch is reconciled as usual (attributed trials
    complete, retry or end their unit and settle its reservation; discarded
    trials have their cost booked under a ledger unit of their own; units left
    without a trial are released and run again), and closed with the decisions,
    ``decided_by`` and the time recorded in its manifest and in the event
    ``batch.resolved``.

    Raises:
        RunnerError: A decision is refused (nothing was changed).
        RunLockedError: A runner is working on ``run_dir``.
    """
    who = decided_by.strip() if isinstance(decided_by, str) else ""
    if not who:
        raise RunnerError("decided_by must name the person who made these decisions")
    root = Path(run_dir).absolute()
    spec = ExperimentSpec.model_validate(read_json(root / "spec.json"))
    cfg = _settings(settings)
    existing = next(iter(sorted(root.glob("events*.jsonl"))), None)
    paths = RunPaths(root, existing.name if existing else cfg.logging.events_filename)
    parsed: list[TrialDecision] = []
    for item in decisions:
        try:
            decision = item if isinstance(item, TrialDecision) else TrialDecision(**dict(item))
        except TypeError as exc:
            raise RunnerError(f"not a trial decision: {item!r} ({exc})") from None
        if decision.action not in ("attribute", "discard"):
            raise RunnerError(f"unknown action {decision.action!r} for trial {decision.trial!r}")
        if not decision.reason.strip():
            raise RunnerError(f"the decision for trial {decision.trial!r} gives no reason")
        if decision.action == "attribute" and not decision.unit:
            raise RunnerError(f"attributing trial {decision.trial!r} needs the unit")
        parsed.append(decision)
    if not parsed:
        raise RunnerError("no decisions given")
    seen = [(d.job, d.trial) for d in parsed]
    if len(set(seen)) != len(seen):
        raise RunnerError("a trial is decided twice")
    by_job: dict[str, list[TrialDecision]] = {}
    for decision in parsed:
        by_job.setdefault(decision.job, []).append(decision)

    with run_lock(paths.lock, owner={"purpose": "resolve_blocked", "decided_by": who}):
        snapshots = snapshots_from_manifest(read_json(paths.manifest))
        units = make_units(spec.name, snapshots, [c.id for c in spec.conditions], spec.attempts)
        by_id = {unit.unit_id: unit for unit in units}
        plans: list[tuple[dict[str, Any], list[Any], Resolution]] = []
        for job_name, job_decisions in sorted(by_job.items()):
            manifest_path = paths.batch_manifest(job_name)
            if not manifest_path.is_file():
                raise RunnerError(f"no batch {job_name} in {root}")
            manifest = read_json(manifest_path)
            if manifest.get("state") != "blocked":
                raise RunnerError(
                    f"batch {job_name} is {manifest.get('state')!r}, not blocked; nothing to"
                    " resolve"
                )
            if manifest.get("paid") and ledger is None:
                raise RunnerError(f"batch {job_name} is paid: pass the budget ledger")
            trials = load_trials(paths.jobs / job_name)
            assigned, unattributed = attribute_trials(manifest, trials)
            open_names = {t.trial_name for t in unattributed}
            decided = {d.trial for d in job_decisions}
            unknown = sorted(decided - open_names)
            if unknown:
                raise RunnerError(
                    f"batch {job_name}: {unknown} are not unattributed trials of this batch"
                )
            undecided = sorted(open_names - decided)
            if undecided:
                raise RunnerError(
                    f"batch {job_name}: no decision for unattributed trial(s) {undecided};"
                    " every one must be decided explicitly"
                )
            attribute: dict[str, str] = {}
            discard: dict[str, str] = {}
            for decision in job_decisions:
                if decision.action == "discard":
                    discard[decision.trial] = decision.reason
                    continue
                unit_id = _unit_in_batch(manifest, str(decision.unit))
                if unit_id is None:
                    raise RunnerError(
                        f"batch {job_name}: {decision.unit!r} is not a unit of this batch"
                    )
                if unit_id in assigned or unit_id in attribute.values():
                    raise RunnerError(
                        f"batch {job_name}: unit {decision.unit!r} already has a trial"
                    )
                attribute[decision.trial] = unit_id
            plans.append((manifest, trials, Resolution(attribute, discard, who)))

        session = new_session_id()
        journal = RunJournal(paths.journal, session)
        events = EventLog(paths.events, run_id=spec.name, fsync=cfg.logging.fsync)
        attributed: dict[str, str] = {}
        discarded: dict[str, str] = {}
        settled: list[str] = []
        released: list[str] = []
        rerun: list[str] = []
        for manifest, trials, resolution in plans:
            job_name = manifest["job_name"]
            result = reconcile_batch(
                manifest=manifest,
                trials=trials,
                units=by_id,
                spec=spec,
                journal=journal,
                events=events,
                ledger=ledger,
                resolution=resolution,
            )
            if result.unattributed:  # cannot happen: every unattributed trial was decided
                raise RunnerError(f"batch {job_name}: {result.unattributed} are still unattributed")
            for trial, unit_id in resolution.attribute.items():
                attributed[f"{job_name}/{trial}"] = by_id[unit_id].label
            for trial in resolution.discard:
                key = next((k for k in result.extra_spends if k.endswith(f"~{trial}")), None)
                discarded[f"{job_name}/{trial}"] = (
                    result.extra_spends[key] if key is not None else "0"
                )
            settled += result.settled
            released += result.released
            rerun += [by_id[unit_id].label for unit_id in result.failed]
            outcome = dict(manifest.get("outcome") or {})
            outcome["resolution"] = {
                "decided_by": who,
                "decided_at": utc_now(),
                "decisions": [dataclasses.asdict(d) for d in by_job[job_name]],
                "statuses": dict(result.statuses),
                "extra_spends": dict(result.extra_spends),
                "settled": list(result.settled),
                "released": list(result.released),
            }
            if result.extra_spends:
                extra = dict(outcome.get("extra_spends") or {})
                extra.update(result.extra_spends)
                outcome["extra_spends"] = extra
            _close(paths, manifest, "closed", outcome=outcome)
            events.emit(
                "batch.resolved",
                job=job_name,
                decided_by=who,
                attributed={t: by_id[u].label for t, u in resolution.attribute.items()},
                discarded=sorted(resolution.discard),
                settled=list(result.settled),
                released=list(result.released),
            )
        _write_results(paths, spec, units, journal.state())
    return ResolveReport(
        run_dir=root,
        decided_by=who,
        batches=tuple(m["job_name"] for m, _, _ in plans),
        attributed=attributed,
        discarded=discarded,
        settled=tuple(settled),
        released=tuple(released),
        rerun=tuple(rerun),
    )


def condition_of(spec: ExperimentSpec, condition_id: str) -> ConditionSpec:
    """Convenience: the condition ``condition_id`` of ``spec``."""
    return spec.condition(condition_id)
