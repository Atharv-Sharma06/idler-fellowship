"""Result gates: properties of a claimed result, computed from Harbor trial records."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from cascadebench.validation.contexts import ResultContext
from cascadebench.validation.model import CostClass, GateResult, Level, deferred_gate, gate
from cascadebench.validation.sources import HARBOR_JOBS, sources

RESULT = Level.RESULT


def _group_key(trial: Any) -> tuple[str, str]:
    return (trial.task_name or trial.task_path or "?", trial.agent or "?")


def accounting(ctx: ResultContext) -> dict[str, Any]:
    """The trial accounting table of R04: counts by status and exception, both denominators."""
    key = ctx.settings.reward_key
    trials = list(ctx.trials)
    by_status = Counter(t.status for t in trials)
    exceptions = Counter(t.exception_type for t in trials if t.exception_type)
    invalid_types = Counter(
        t.exception_type or "(no exception, no reward)" for t in trials if t.status == "invalid"
    )
    valid_rewards = [t.reward(key) for t in trials if t.reward(key) is not None]
    n_valid = len(valid_rewards)
    n_total = len(trials)
    excluded_mean = sum(valid_rewards) / n_valid if n_valid else None
    zero_mean = sum(valid_rewards) / n_total if n_total else None
    return {
        "planned": ctx.planned,
        "records": n_total,
        "missing": (ctx.planned - n_total) if ctx.planned is not None else None,
        "by_status": dict(by_status),
        "exceptions": dict(exceptions),
        "invalid_by_type": dict(invalid_types),
        "valid_rewards": n_valid,
        "mean_invalid_excluded": excluded_mean,
        "mean_invalid_as_zero": zero_mean,
        "denominator_excluded": n_valid,
        "denominator_as_zero": n_total,
    }


@gate(
    "R04a",
    "every trial accounted for; both denominators",
    level=RESULT,
    rigor="R4",
    sources=sources("R4", f"{HARBOR_JOBS} s4.3, s10, P2"),
    what="Counts of planned, recorded, ok, graded-with-exception, invalid (by exception "
    "type), incomplete and unreadable trials are reported, together with the mean reward "
    "with invalid trials excluded (Harbor's convention) and counted as 0. Fails when a "
    "planned trial is missing or a trial has no readable result.",
    how="Trial result.json and lock.json files read by the adapter; the planned count is "
    "supplied by the caller.",
    settings_keys=("reward_key",),
)
def trial_accounting(ctx: ResultContext) -> GateResult:
    table = accounting(ctx)
    if not ctx.trials:
        return GateResult.failed("no trial records", **table)
    problems = []
    if table["missing"] is not None and table["missing"] > 0:
        problems.append(f"{table['missing']} planned trial(s) missing")
    if table["missing"] is not None and table["missing"] < 0:
        problems.append(f"{-table['missing']} more trial(s) than planned")
    broken = table["by_status"].get("incomplete", 0) + table["by_status"].get("unreadable", 0)
    if broken:
        problems.append(f"{broken} trial(s) without a readable result")
    if problems:
        return GateResult.failed("; ".join(problems), **table)
    summary = (
        f"{table['records']} trial(s); mean {table['mean_invalid_excluded']} with invalid "
        f"excluded (n={table['denominator_excluded']}), {table['mean_invalid_as_zero']} with "
        f"invalid as 0 (n={table['denominator_as_zero']})"
    )
    if ctx.planned is None:
        return GateResult.warned(
            f"planned trial count not supplied, missing trials cannot be detected; {summary}",
            **table,
        )
    return GateResult.passed(summary, **table)


@gate(
    "R04b",
    "share of invalid trials under the cap",
    level=RESULT,
    rigor="R4",
    sources=sources("R4"),
    what="Trials without a valid reward (invalid, incomplete, unreadable, and planned but "
    "missing) are at most settings.invalid_trial_cap of the planned trials (INSPECT-EVALS "
    "uses 10%).",
    how="Counts from the trial records.",
    settings_keys=("invalid_trial_cap", "reward_key"),
)
def invalid_cap(ctx: ResultContext) -> GateResult:
    table = accounting(ctx)
    denominator = max(ctx.planned or 0, table["records"])
    if denominator == 0:
        return GateResult.failed("no trials")
    missing = max(table["missing"] or 0, 0)
    invalid = table["records"] - table["valid_rewards"] + missing
    share = invalid / denominator
    evidence = {"invalid": invalid, "denominator": denominator, "share": share,
                "cap": ctx.settings.invalid_trial_cap, "invalid_by_type": table["invalid_by_type"]}  # fmt: skip
    if share > ctx.settings.invalid_trial_cap:
        return GateResult.failed(
            f"{invalid} of {denominator} trial(s) ({share:.1%}) without a valid reward, "
            f"cap {ctx.settings.invalid_trial_cap:.0%}",
            **evidence,
        )
    return GateResult.passed(f"{share:.1%} of trials without a valid reward", **evidence)


@gate(
    "R02a",
    "enough repeats per task and agent",
    level=RESULT,
    rigor="R2",
    sources=sources("R2"),
    what="Every (task, agent) pair has at least settings.min_repeats_per_task trials with a "
    "valid reward (the literature uses 5 to 10 or more).",
    how="Trial records grouped by task name and agent.",
    settings_keys=("min_repeats_per_task", "reward_key"),
)
def repeats_per_task(ctx: ResultContext) -> GateResult:
    key = ctx.settings.reward_key
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for trial in ctx.trials:
        counts[_group_key(trial)] += trial.reward(key) is not None
    minimum = ctx.settings.min_repeats_per_task
    rows = [{"task": t, "agent": a, "valid_trials": n} for (t, a), n in sorted(counts.items())]
    short = [r for r in rows if r["valid_trials"] < minimum]
    if not rows:
        return GateResult.failed("no trial records")
    if short:
        return GateResult.failed(
            f"{len(short)} (task, agent) pair(s) with fewer than {minimum} valid trials",
            groups=rows,
        )
    return GateResult.passed(f"every (task, agent) pair has >= {minimum} valid trials",
                             groups=rows)  # fmt: skip


@gate(
    "R06a",
    "oracle health checks in the batch pass",
    level=RESULT,
    rigor="R6",
    sources=sources("R6"),
    what="Oracle trials included in a batch as health checks all earn the full reward; a "
    "batch in which one does not is invalid.",
    how="Trial records whose agent is 'oracle'.",
    settings_keys=("full_reward", "reward_key"),
)
def oracle_health(ctx: ResultContext) -> GateResult:
    key, full = ctx.settings.reward_key, ctx.settings.full_reward
    oracle = [t for t in ctx.trials if t.agent == "oracle"]
    if not oracle:
        return GateResult.not_applicable("no oracle trials in these records")
    bad = [
        t.trial_name for t in oracle if t.reward(key) is None or abs(t.reward(key) - full) > 1e-9
    ]
    if bad:
        return GateResult.failed(f"{len(bad)} oracle health check(s) failed: {', '.join(bad)}",
                                 failed=bad)  # fmt: skip
    return GateResult.passed(f"{len(oracle)} oracle health check(s) passed")


_DEFERRED = [
    ("R01", "full configuration disclosed", CostClass.AUTO0, "R1",
     "Benchmark and task versions and digests, harness, agent, model and date, sampling "
     "settings, limits, tools, network, resources, concurrency, dates and hardware are "
     "recorded in a validated results header.", "Schema validation of the results header.",
     "the results-header schema is not defined yet"),
    ("R02b", "intervals valid for the sample size", CostClass.AUTO0, "R2",
     "Uncertainty is reported with a method suited to the number of tasks, repeats averaged "
     "within task, families clustered.", "Analysis code with coverage simulation tests.",
     "the interval method is an open decision (benchmark_rigor.md Part 3, question 7)"),
    ("R03", "paired, powered comparisons", CostClass.AUTO0, "R3",
     "Systems are compared on the same tasks with paired differences, and differences below "
     "the minimum detectable effect are not claimed.", "Paired analysis and MDE calculator.",
     "no comparison exists yet"),
    ("R05", "trajectories screened for integrity", CostClass.PAID, "R5",
     "Passes were obtained by doing the task, not by exploiting the scorer, retrieving the "
     "answer or tampering.", "Deterministic signature scanners (zero cost, not implemented), "
     "then model-assisted and human review of flagged runs.",
     "needs paid review and human confirmation; the zero-cost scanners are not implemented"),
    ("R07", "cost and efficiency reported", CostClass.AUTO0, "R7",
     "Tokens, money, wall time and steps per task are reported with accuracy.",
     "Sums from trial agent_result fields.", "no paid runs exist yet"),
    ("R08", "claim scoped to the evidence", CostClass.HUMAN, "R8",
     "The claim type, scaffold policy, covered distribution and limitations are stated.",
     "Review against a report template.", "content needs review"),
    ("R09", "reliability metrics reported", CostClass.AUTO0, "R9",
     "pass^k, pass@k and within-task variance or ICC are reported.",
     "cascadebench.stats on trial records.", "no agent results exist yet"),
    ("R10", "records released, scores recomputable", CostClass.AUTO0, "R10",
     "Per-trial records are preserved with a hash manifest and one script recomputes every "
     "reported number.", "Manifest check and recomputation.", "no results to release yet"),
    ("R11", "contamination and selection disclosed", CostClass.AUTO0, "R11",
     "Training cut-off vs task dates, public/held-out status, network access, and a "
     "planned-runs file hashed before execution are recorded.", "Required metadata fields.",
     "the metadata schema is not defined yet"),
]  # fmt: skip

for _id, _title, _cost, _rigor, _what, _how, _reason in _DEFERRED:
    deferred_gate(
        _id, _title, level=RESULT, cost=_cost, rigor=_rigor, sources=sources(_rigor),
        what=_what, how=_how, reason=_reason,
    )  # fmt: skip
