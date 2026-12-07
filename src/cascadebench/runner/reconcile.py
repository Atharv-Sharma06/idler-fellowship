"""Turn what a batch left on disk into journal transitions (and ledger entries).

Used both right after a batch and, on resume, for every batch a previous
invocation did not close.  It is idempotent: a unit that already has its
outcome for this batch in the journal is skipped, and a ledger reservation
that is no longer outstanding is not settled again.

For every unit of the batch the trial attributed to it decides:

==========================  ===================================================
trial status                journal transition
==========================  ===================================================
``VALID``, ``GRADED_ERROR``  ``complete`` (the accepted record)
``INFRA_ERROR``, ``DAMAGED``  ``fail(retryable)`` while the retry policy allows,
                            else ``complete`` with ``final_failure = true``
``CANCELLED``, ``KILLED``    free unit: ``fail(retryable)`` (interruption) up to
                            ``max_interruptions``, else final; paid unit: a
                            paid failure (its agent may have run), re-run only
                            within ``max_paid_reruns``, else final
no trial at all             ``fail(retryable)`` as ``NOT_STARTED`` (never counted)
==========================  ===================================================

Every paid failure of a paid unit (``INTERRUPTED`` and ``RETRY`` records) counts
against ``retry.max_paid_reruns``.

If the batch has a trial that cannot be attributed, a unit without an
attributed trial is left exactly as it is (claimed, reservation open): the
unattributed trial may be its own, so it is neither re-run nor released.  Only
a human's :class:`Resolution` (``cascadebench.runner.resolve_blocked``) lifts
that: each such trial is attributed to a named unit or discarded with its cost
booked.

Ledger: the accepted (chosen) trial of a paid unit settles the unit's
reservation; every other trial attributed to the same unit (a duplicate) and
every discarded trial is booked as a spend of its own under a separate ledger
unit (``<key>~duplicate~<trial>``, ``<job>~discarded~<trial>``), with its
recorded cost or, without one, the reserved worst case; it never counts as a
unit's result.  Booking is idempotent (one spend per ``source_ref``).


Journal error strings start with ``RETRY:``, ``INTERRUPTED:`` or
``NOT_STARTED:`` and end with ``[<job name>]``; the policy counts earlier
failures of a unit by reading these back from the journal file, so the counts
survive any number of crashes.

A unit therefore gets exactly one accepted record: ``complete`` happens once
per unit (the journal refuses a second, different completion), and later
trials of a completed unit are never planned.
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from cascadebench.budget import CostSource, Ledger, LedgerView, Reservation, Spend
from cascadebench.checkpoint import RunJournal, UnitState, read_journal
from cascadebench.eventlog import EventLog
from cascadebench.harbor import TrialRecord, TrialStatus, is_free_agent
from cascadebench.runner.planning import Unit
from cascadebench.runner.spec import ExperimentSpec, RetryPolicy

__all__ = [
    "PROGRESS_STATUSES",
    "ReconcileResult",
    "Resolution",
    "attribute_trials",
    "decide",
    "failure_counts",
    "reconcile_batch",
    "unit_summary",
]

#: Trial statuses that mean "the trial ran to its end and produced a result" (for the
#: no-progress rule): anything but CANCELLED, KILLED and "never started".
PROGRESS_STATUSES: Final = frozenset({"VALID", "GRADED_ERROR", "INFRA_ERROR", "DAMAGED"})

RETRY: Final = "RETRY"
INTERRUPTED: Final = "INTERRUPTED"
NOT_STARTED: Final = "NOT_STARTED"

# When several trials claim one unit (it should never happen), the best is kept.
_PREFERENCE: Final = {
    TrialStatus.VALID: 0,
    TrialStatus.GRADED_ERROR: 0,
    TrialStatus.INFRA_ERROR: 1,
    TrialStatus.DAMAGED: 2,
    TrialStatus.CANCELLED: 3,
    TrialStatus.KILLED: 4,
}


@dataclass
class ReconcileResult:
    """What reconciling one batch did."""

    job_name: str
    completed: dict[str, str] = field(default_factory=dict)  # unit id -> status
    failed: dict[str, str] = field(default_factory=dict)  # unit id -> kind
    unattributed: list[str] = field(default_factory=list)  # trial names
    duplicates: list[str] = field(default_factory=list)  # trial names not chosen
    damaged: list[str] = field(default_factory=list)  # trial dirs with DAMAGED result.json
    statuses: Counter[str] = field(default_factory=Counter)
    settled: list[str] = field(default_factory=list)  # ledger unit keys
    released: list[str] = field(default_factory=list)
    discarded: list[str] = field(default_factory=list)  # trial names discarded by a human
    # ledger unit -> amount, for duplicate and discarded trials (booked now or earlier)
    extra_spends: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Resolution:
    """A human's decisions for the unattributed trials of one blocked batch.

    ``attribute`` maps a trial name to the unit id it is to be treated as the
    trial of; ``discard`` maps a trial name to the reason it is not any unit's
    trial (its cost is booked all the same).  Built by
    ``cascadebench.runner.resolve_blocked`` from explicit decisions only.
    """

    attribute: Mapping[str, str] = field(default_factory=dict)
    discard: Mapping[str, str] = field(default_factory=dict)
    decided_by: str = ""


def failure_counts(journal_path: Path) -> dict[str, Counter[str]]:
    """Earlier failures per unit, by kind (``RETRY``, ``INTERRUPTED``, ``NOT_STARTED``)."""
    counts: dict[str, Counter[str]] = {}
    if not journal_path.exists():
        return counts
    for record in read_journal(journal_path):
        if record.get("type") == "fail":
            kind = str(record.get("error", "")).split(":", 1)[0]
            counts.setdefault(record["unit_id"], Counter())[kind] += 1
    return counts


def _norm(path: str | None) -> str | None:
    return None if path is None else os.path.normpath(path)


def attribute_trials(
    manifest: Mapping[str, Any], trials: Sequence[TrialRecord]
) -> tuple[dict[str, list[TrialRecord]], list[TrialRecord]]:
    """Map the trials of a batch to its units by task and agent entry.

    The task is identified by the recorded task path (the snapshot), else by
    Harbor's digest; the condition by agent name and model, and, when several
    conditions share those, by their kwargs: the condition whose kwargs equal
    the recorded ones exactly, else the only condition every one of whose
    kwargs is recorded with the same value.  (Exact equality comes first: when
    one condition's kwargs are a subset of another's, say "default effort" and
    "effort = high", the second condition's trial also passes the subset test
    of the first.)
    """
    by_path = {_norm(task["path"]): task["digest"] for task in manifest["tasks"]}
    by_harbor = {
        task["harbor_digest"]: task["digest"]
        for task in manifest["tasks"]
        if task.get("harbor_digest")
    }
    agents: dict[str, Mapping[str, Any]] = manifest["agents"]
    units = {(unit["task"], unit["condition"]): unit["unit_id"] for unit in manifest["units"]}
    assigned: dict[str, list[TrialRecord]] = {}
    unattributed: list[TrialRecord] = []
    for trial in trials:
        digest = by_path.get(_norm(trial.task_path)) or by_harbor.get(trial.task_digest or "")
        recorded = {key: str(value) for key, value in trial.agent_kwargs.items()}
        candidates = [
            condition
            for condition, agent in agents.items()
            if agent["name"] == trial.agent and agent.get("model") == trial.model
        ]
        if len(candidates) > 1:
            exact = [
                condition
                for condition in candidates
                if {str(k): str(v) for k, v in agents[condition]["kwargs"].items()} == recorded
            ]
            candidates = (
                exact
                if len(exact) == 1
                else [
                    condition
                    for condition in candidates
                    if all(
                        recorded.get(key) == value
                        for key, value in agents[condition]["kwargs"].items()
                    )
                ]
            )
        unit_id = units.get((digest, candidates[0])) if digest and len(candidates) == 1 else None
        if unit_id is None:
            unattributed.append(trial)
        else:
            assigned.setdefault(unit_id, []).append(trial)
    return assigned, unattributed


def _choose(trials: list[TrialRecord]) -> tuple[TrialRecord, list[TrialRecord]]:
    ranked = sorted(
        trials,
        key=lambda t: (
            _PREFERENCE[t.status],
            -(t.finished_at.timestamp() if t.finished_at else 0),
            t.trial_name,
        ),
    )
    return ranked[0], ranked[1:]


def decide(
    status: TrialStatus | None,
    exception_type: str | None,
    policy: RetryPolicy,
    previous: Counter[str],
    *,
    paid: bool = False,
) -> tuple[str, str | None]:
    """Apply the retry policy.

    Returns ``("complete", None)`` for an accepted outcome,
    ``("final", None)`` for a final failure, or ``("fail", kind)`` with kind
    ``RETRY``, ``INTERRUPTED`` or ``NOT_STARTED``.

    For a ``paid`` unit every earlier ``RETRY`` and ``INTERRUPTED`` record is a
    paid failure (a trial that may have spent money without a result), and the
    unit is re-run only while there have been fewer than
    ``policy.max_paid_reruns`` of them; ``CANCELLED`` and ``KILLED`` count too
    (a batch timeout or a stop may have hit its agent phase).  Free units keep
    ``max_interruptions`` for interruptions.
    """
    if status is None:
        return "fail", NOT_STARTED
    if status.accepted:
        return "complete", None
    paid_rerun_left = previous[RETRY] + previous[INTERRUPTED] < policy.max_paid_reruns
    if status in (TrialStatus.INFRA_ERROR, TrialStatus.DAMAGED):
        counted = status.value in policy.statuses and (
            status is not TrialStatus.INFRA_ERROR
            or policy.exception_types is None
            or exception_type in policy.exception_types
        )
        if counted and previous[RETRY] + 1 < policy.max_attempts and (not paid or paid_rerun_left):
            return "fail", RETRY
        return "final", None
    if paid:
        # CANCELLED, KILLED of a paid unit: a consumed attempt, re-run within the paid limit.
        return ("fail", INTERRUPTED) if paid_rerun_left else ("final", None)
    # CANCELLED, KILLED of a free unit: an interruption, not the unit's fault.
    if previous[INTERRUPTED] < policy.max_interruptions:
        return "fail", INTERRUPTED
    return "final", None


def unit_summary(
    unit: Unit,
    trial: TrialRecord | None,
    *,
    job_name: str,
    status: TrialStatus | None,
    final_failure: bool,
) -> dict[str, Any]:
    """The tidy record of a unit's accepted (or final) trial; one line of ``results.jsonl``."""
    record: dict[str, Any] = {
        "experiment": unit.experiment,
        "unit_id": unit.unit_id,
        "task_id": unit.task.dir_name,
        "task_name": unit.task.task_name,
        "task_digest": unit.task.digest,
        "harbor_task_digest": (trial.task_digest if trial else None) or unit.task.harbor_digest,
        "condition": unit.condition,
        "attempt": unit.attempt,
        "status": status.value if status is not None else "NOT_STARTED",
        "valid": bool(trial and trial.reward_valid),
        "final_failure": final_failure,
        "job": job_name,
        "trial": trial.trial_name if trial else None,
    }
    fields = (
        "reward",
        "exception_type",
        "suspect_rate_limit",
        "n_input_tokens",
        "n_cache_tokens",
        "n_output_tokens",
        "cost_source",
        "agent_version",
        "duration_s",
        "agent_execution_s",
    )
    for name in fields:
        record[name] = getattr(trial, name) if trial else None
    record["rewards"] = dict(trial.rewards) if trial else {}
    record["cost_usd"] = None if trial is None or trial.cost_usd is None else str(trial.cost_usd)
    record["started_at"] = trial.started_at if trial else None
    record["finished_at"] = trial.finished_at if trial else None
    return record


def _cost_source(trial: TrialRecord) -> tuple[CostSource, str]:
    if trial.cost_source == CostSource.CLAUDE_CODE_ESTIMATE.value:
        return CostSource.CLAUDE_CODE_ESTIMATE, ""
    if trial.cost_source == CostSource.LITELLM_ESTIMATE.value:
        return CostSource.LITELLM_ESTIMATE, ""
    return (
        CostSource.OTHER,
        f"Harbor agent_result.cost_usd; metadata.cost_source={trial.cost_source!r}",
    )


def reservation_owner(run_root: Path, job_name: str) -> str:
    """The note a batch's reservation carries: which run directory and batch made it."""
    return f"cascadebench runner: run {os.path.normpath(str(run_root))} batch {job_name}"


def _open_reservation_note(ledger: Ledger, experiment: str, key: str) -> tuple[Decimal, str | None]:
    """``(outstanding, note of the latest reservation of key)`` from one verified read."""
    view = ledger.read()
    outstanding = view.state.outstanding(experiment, key)
    for entry in reversed(view.entries):
        body = entry.body
        if isinstance(body, Reservation) and body.experiment == experiment and key in body.units:
            return outstanding, body.note
    return outstanding, None


def _settle(
    ledger: Ledger,
    experiment: str,
    key: str,
    trial: TrialRecord | None,
    model: str,
    job_name: str,
    result: ReconcileResult,
    owner: str | None = None,
) -> None:
    outstanding, note = _open_reservation_note(ledger, experiment, key)
    if outstanding <= 0:
        return  # already settled or released (idempotent)
    if owner is not None and note != owner:
        # The open reservation under this key was made by another batch (another run
        # directory of the same experiment): ours was settled or released already, or never
        # made.  Never settle or release someone else's money.
        return
    if trial is None:
        ledger.release(experiment=experiment, units=[key], reason="trial never started")
        result.released.append(key)
        return
    ref = f"{job_name}/{trial.trial_name}"
    if trial.cost_usd is not None:
        source, note = _cost_source(trial)
        ledger.settle(
            experiment=experiment,
            unit=key,
            amount=trial.cost_usd,
            model=model,
            source=source,
            source_ref=ref,
            note=note,
        )
    else:
        ledger.settle(
            experiment=experiment,
            unit=key,
            amount=outstanding,
            model=model,
            source=CostSource.ASSUMED_WORST_CASE,
            source_ref=ref,
            note=f"no cost recorded for a {trial.status.value} trial; reservation booked as spent",
        )
    result.settled.append(key)


def extra_ledger_key(kind: str, base: str, trial_name: str) -> str:
    """The ledger unit under which a duplicate or discarded trial's cost is booked."""
    key = f"{base}~{kind}~{trial_name}"
    if len(key) <= 200:
        return key
    return f"{kind}~{hashlib.sha256(key.encode()).hexdigest()[:40]}"


def _spend_recorded(view: LedgerView, experiment: str, unit: str, model: str, ref: str) -> bool:
    for entry in view.entries:
        body = entry.body
        if (
            isinstance(body, Spend)
            and body.experiment == experiment
            and body.unit == unit
            and body.model == model
            and body.source_ref == ref
        ):
            return True
    return False


def worst_case(paid: Mapping[str, Any], key: str | None = None) -> Decimal:
    """The reserved amount of ``key`` in a batch's paid section, else its largest one."""
    estimates = {k: Decimal(str(v)) for k, v in (paid.get("estimates") or {}).items()}
    if key is not None and key in estimates:
        return estimates[key]
    if not estimates:
        raise RuntimeError(
            "the batch's paid section records no estimates; cannot book a worst case"
        )
    return max(estimates.values())


def _book_extra(
    ledger: Ledger,
    experiment: str,
    key: str,
    trial: TrialRecord,
    model: str,
    job_name: str,
    fallback: Decimal,
    note: str,
    result: ReconcileResult,
) -> bool:
    """Book ``trial``'s cost under ``key`` once; return whether it was booked now."""
    ref = f"{job_name}/{trial.trial_name}"
    if trial.cost_usd is not None:
        amount = trial.cost_usd
        source, source_note = _cost_source(trial)
    else:
        amount = fallback
        source = CostSource.ASSUMED_WORST_CASE
        source_note = (
            f"no cost recorded for a {trial.status.value} trial; reserved worst case booked"
        )
    result.extra_spends[key] = str(amount)
    if _spend_recorded(ledger.read(), experiment, key, model, ref):
        return False
    ledger.record_spend(
        experiment=experiment,
        unit=key,
        amount=amount,
        model=model,
        source=source,
        source_ref=ref,
        note="; ".join(part for part in (note, source_note) if part),
    )
    return True


def reconcile_batch(
    *,
    manifest: Mapping[str, Any],
    trials: Sequence[TrialRecord],
    units: Mapping[str, Unit],
    spec: ExperimentSpec,
    journal: RunJournal,
    events: EventLog,
    ledger: Ledger | None,
    resolution: Resolution | None = None,
) -> ReconcileResult:
    """Record the outcome of every unit of one batch; see the module docstring.

    ``resolution`` (from ``resolve_blocked`` only) carries a human's decisions
    for trials that cannot be attributed automatically.
    """
    job_name = manifest["job_name"]
    result = ReconcileResult(job_name=job_name)
    assigned, unattributed = attribute_trials(manifest, trials)
    discarded: list[TrialRecord] = []
    if resolution is not None:
        remaining = []
        for trial in unattributed:
            if trial.trial_name in resolution.attribute:
                unit_id = resolution.attribute[trial.trial_name]
                assigned.setdefault(unit_id, []).append(trial)
                events.emit(
                    "reconcile.attributed_by_decision",
                    job=job_name,
                    trial=trial.trial_name,
                    unit=units[unit_id].label,
                    unit_id=unit_id,
                    decided_by=resolution.decided_by,
                )
            elif trial.trial_name in resolution.discard:
                discarded.append(trial)
                result.discarded.append(trial.trial_name)
                events.emit(
                    "reconcile.discarded",
                    job=job_name,
                    trial=trial.trial_name,
                    reason=resolution.discard[trial.trial_name],
                    decided_by=resolution.decided_by,
                )
            else:
                remaining.append(trial)
        unattributed = remaining
    for trial in unattributed:
        result.unattributed.append(trial.trial_name)
        events.emit(
            "reconcile.unattributed",
            job=job_name,
            trial=trial.trial_name,
            task_path=trial.task_path,
            agent=trial.agent,
            model=trial.model,
        )
    for trial in trials:
        if trial.status is TrialStatus.DAMAGED:
            result.damaged.append(str(trial.trial_dir))
            events.emit(
                "reconcile.damaged", job=job_name, trial=trial.trial_name, problem=trial.problem
            )
    previous = failure_counts(journal.path)
    paid = manifest.get("paid") or {}
    ledger_units: Mapping[str, str] = paid.get("units", {})
    marker = f"[{job_name}]"

    for entry in manifest["units"]:
        unit_id = entry["unit_id"]
        unit = units[unit_id]
        chosen: TrialRecord | None = None
        rest: list[TrialRecord] = []
        if unit_id in assigned:
            chosen, rest = _choose(assigned[unit_id])
            for other in rest:
                result.duplicates.append(other.trial_name)
                events.emit(
                    "reconcile.duplicate",
                    job=job_name,
                    unit=unit.label,
                    trial=other.trial_name,
                    kept=chosen.trial_name,
                )
        if chosen is None and result.unattributed:
            # One of the unattributed trials may be this unit's: it may have run and spent
            # money.  Record nothing (the claim stays, the reservation stays open), so that it
            # is neither re-run nor released "as never started" on a guess.  The engine keeps
            # the batch open and stops; a human decides.
            continue
        record = journal.get(unit_id)
        if record.state is UnitState.DONE or (
            record.state is UnitState.FAILED and record.error and record.error.endswith(marker)
        ):
            pass  # this unit's outcome for this batch is already recorded
        elif record.state is UnitState.PENDING and chosen is None:
            pass  # never claimed for this batch (the runner stopped before claiming)
        else:
            if not (record.state is UnitState.RUNNING and record.session == journal.session_id):
                journal.claim(unit_id)  # interrupted claim of an earlier invocation
            status = chosen.status if chosen else None
            result.statuses[status.value if status else NOT_STARTED] += 1
            action, kind = decide(
                status,
                chosen.exception_type if chosen else None,
                spec.retry,
                previous.get(unit_id, Counter()),
                paid=spec.condition(unit.condition).paid,
            )
            if action in ("complete", "final"):
                summary = unit_summary(
                    unit, chosen, job_name=job_name, status=status, final_failure=action == "final"
                )
                journal.complete(unit_id, summary)
                result.completed[unit_id] = summary["status"]
                events.emit(
                    "unit.done",
                    unit=unit.label,
                    unit_id=unit_id,
                    job=job_name,
                    trial=summary["trial"],
                    status=summary["status"],
                    reward=summary["reward"],
                    final_failure=action == "final",
                )
            else:
                detail = (
                    f"{status.value} {chosen.exception_type or ''}".strip()
                    if (status and chosen)
                    else "no trial directory"
                )
                where = f"{chosen.trial_name} " if chosen else ""
                journal.fail(unit_id, f"{kind}: {detail} {where}{marker}", retryable=True)
                result.failed[unit_id] = str(kind)
                events.emit(
                    "unit.retry",
                    unit=unit.label,
                    unit_id=unit_id,
                    job=job_name,
                    kind=kind,
                    detail=detail,
                )
        key = ledger_units.get(unit_id)
        if key is not None:
            if ledger is None:
                raise RuntimeError(
                    f"batch {job_name} has paid units; pass the budget ledger to settle them"
                )
            condition = spec.condition(unit.condition)
            model = condition.model or condition.agent
            _settle(
                ledger,
                paid["experiment"],
                key,
                chosen,
                model,
                job_name,
                result,
                paid.get("owner"),
            )
            # Every other trial of this unit also ran and may have spent money: book it under
            # a ledger unit of its own (never the unit's result, never its reservation).
            for other in rest:
                extra = extra_ledger_key("duplicate", key, other.trial_name)
                if _book_extra(
                    ledger,
                    paid["experiment"],
                    extra,
                    other,
                    model,
                    job_name,
                    worst_case(paid, key),
                    f"duplicate trial of {key} ({unit.label}); not the unit's accepted result"
                    f" (kept {chosen.trial_name if chosen else None})",
                    result,
                ):
                    events.emit(
                        "budget.duplicate_booked",
                        job=job_name,
                        ledger_unit=extra,
                        trial=other.trial_name,
                        amount=result.extra_spends[extra],
                    )
    if discarded and paid:
        if ledger is None:
            raise RuntimeError(
                f"batch {job_name} has paid units; pass the budget ledger to book discarded trials"
            )
        for trial in discarded:
            if trial.cost_usd is None and trial.agent is not None and is_free_agent(trial.agent):
                continue  # a free agent's trial without a cost spent nothing
            extra = extra_ledger_key("discarded", job_name, trial.trial_name)
            reason = resolution.discard[trial.trial_name] if resolution else ""
            if _book_extra(
                ledger,
                paid["experiment"],
                extra,
                trial,
                trial.model or trial.agent or "unknown-agent",
                job_name,
                worst_case(paid),
                f"trial discarded by {resolution.decided_by if resolution else '?'}: {reason};"
                " not any unit's result",
                result,
            ):
                events.emit(
                    "budget.discard_booked",
                    job=job_name,
                    ledger_unit=extra,
                    trial=trial.trial_name,
                    amount=result.extra_spends[extra],
                )
    for key in result.settled:
        events.emit("budget.settled", job=job_name, ledger_unit=key)
    for key in result.released:
        events.emit("budget.released", job=job_name, ledger_unit=key)
    return result


def ledger_unit_key(unit: Unit, claim_attempt: int) -> str:
    """The ledger's unit id for one claim of ``unit`` (one reservation per attempt)."""
    key = f"{unit.label}#{claim_attempt}"
    return key if len(key) <= 200 else f"{unit.unit_id[:24]}#{claim_attempt}"


def total(amounts: Mapping[str, Decimal]) -> Decimal:
    """Exact sum of ``amounts``."""
    return sum(amounts.values(), Decimal(0))
