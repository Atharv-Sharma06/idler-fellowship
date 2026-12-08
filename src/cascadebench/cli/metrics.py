"""``cb analyze``: the scientific diagnostic metrics, cost and time, aggregated per condition.

Follows ``docs/METRICS.md`` section 8 (aggregation) and section 7 (undefined values):

* The **task** is the unit of analysis.  Within a task the attempts are averaged first, and the
  estimate is the mean over tasks with a task-clustered interval
  (:func:`cascadebench.stats.condition_mean` for the [0, 1]-valued metrics,
  :func:`cascadebench.stats.mean_ci` for cost and time).
* **A metric that is ``null`` (undefined by construction) is not zero.**  CPC and SAR are
  undefined on a control (nothing is affected).  An undefined value is left out of that metric's
  mean, and the denominator says how many tasks and trials had the metric defined; a task with no
  defined attempt is left out of that metric's mean and counted.  Nothing is zero-filled.
* The strict success rate (the ``reward``) is printed on its own, apart from the partial-credit
  metrics.  Partial correction is never a success.
* Results are broken down by **role** (correction or control, ``task.toml [metadata]
  correction_required``) and, for correction tasks, by each recorded **difficulty factor**
  (``dependency_depth``, ``correction_form``, ``branches``, ``conclusion_changes``,
  ``invalid_records``, ``hint_level``, ``tier``, ``domain``) when the tasks carry them, which is
  what lets performance be studied against them.  SCC is informative only on the stratum where a
  conclusion flips (``conclusion_changes``).
* **API cost per task** is the sum of the recorded ``cost_usd`` of a task's accepted trials,
  averaged over tasks; conditions on a route that costs nothing (``free``, ``local``) have cost 0
  by definition, a paid trial without a recorded cost is *unknown* (left out and counted, not
  zero).  Spend on retried attempts that are not the accepted result is on the ledger, not here.
  **Execution time** is the agent phase (``agent_execution_s``) and the whole trial
  (``duration_s``), per task then over tasks; a local condition has its own times, a timeout is a
  graded failure with its time recorded.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from cascadebench.stats import condition_mean, mean_ci

__all__ = [
    "METRIC_ABBREVIATIONS",
    "METRIC_ORDER",
    "aggregate_science",
    "render_science",
]

#: The metrics of docs/METRICS.md section 3, in the order they are printed, with their short names.
METRIC_ABBREVIATIONS: Final[dict[str, str]] = {
    "correction_propagation_completeness": "CPC",
    "downstream_artifact_correctness": "DAC",
    "stale_artifact_rate": "SAR",
    "unnecessary_modification_rate": "UMR",
    "preservation_of_unaffected_information": "PUI",
    "preservation_of_unaffected_information_by_artifact": "PUI_art",
    "scientific_conclusion_correctness": "SCC",
    "end_to_end_workflow_consistency": "E2E",
}
METRIC_ORDER: Final = tuple(METRIC_ABBREVIATIONS)
_FACTORS: Final = (
    "dependency_depth",
    "correction_form",
    "branches",
    "conclusion_changes",
    "invalid_records",
    "hint_level",
    "tier",
    "domain",
)
_FREE_ROUTES: Final = frozenset({"free", "local"})


def _num(value: Any, digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _clean(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    return None


def _accepted(row: Mapping[str, Any]) -> bool:
    """A usable trial: it has a valid reward (an accepted result, never an unresolved failure)."""
    return bool(row.get("valid")) and isinstance(row.get("reward"), (int, float))


def _per_task(rows: Sequence[Mapping[str, Any]], value_of: Any) -> dict[str, list[float]]:
    tasks: dict[str, list[float]] = {}
    for row in rows:
        value = value_of(row)
        if value is not None:
            tasks.setdefault(str(row.get("task_id")), []).append(value)
    return tasks


def _bounded(per_task: Mapping[str, list[float]], confidence: float) -> dict[str, Any]:
    """Task-clustered mean and interval of a [0, 1] quantity (``None`` fields when undefined)."""
    if not per_task:
        return {"mean": None, "lo": None, "hi": None, "wilson_lo": None, "wilson_hi": None}
    try:
        estimate = condition_mean(list(per_task.values()), confidence=confidence)
    except ValueError as exc:
        return {
            "mean": None,
            "lo": None,
            "hi": None,
            "wilson_lo": None,
            "wilson_hi": None,
            "error": str(exc),
        }
    # The same primary interval as cascadebench.stats.evaluation_report: Wilson-effective for
    # 0/1 data (it stays inside [0, 1]), Student t for fractional values.
    binary = bool(estimate.binary)
    lo, hi = (estimate.wilson_lo, estimate.wilson_hi) if binary else (estimate.lo, estimate.hi)
    return {
        "mean": _clean(float(estimate.mean)),
        "lo": _clean(float(lo)),
        "hi": _clean(float(hi)),
        "interval_method": "wilson-effective" if binary else "t",
        "t_lo": _clean(float(estimate.lo)),
        "t_hi": _clean(float(estimate.hi)),
        "wilson_lo": _clean(float(estimate.wilson_lo)),
        "wilson_hi": _clean(float(estimate.wilson_hi)),
        "degenerate": bool(estimate.degenerate),
    }


def _metric_block(rows: Sequence[Mapping[str, Any]], key: str, confidence: float) -> dict[str, Any]:
    """One diagnostic metric over the usable trials of one group of rows, with its denominators."""
    usable = [
        r
        for r in rows
        if r.get("science_file") == "ok" and isinstance(r.get("science_metrics"), dict)
    ]
    tasks_total = {str(r.get("task_id")) for r in usable}
    absent = [r for r in usable if key not in r["science_metrics"]]
    defined_rows = [r for r in usable if _as_float(r["science_metrics"].get(key)) is not None]
    per_task = _per_task(defined_rows, lambda r: _as_float(r["science_metrics"].get(key)))
    block: dict[str, Any] = {
        "n_trials": len(usable),
        "n_trials_defined": len(defined_rows),
        "n_trials_undefined": len(usable) - len(defined_rows),
        "n_trials_absent": len(absent),
        "n_tasks": len(tasks_total),
        "n_tasks_defined": len(per_task),
        "n_tasks_undefined": len(tasks_total) - len(per_task),
    }
    block.update(_bounded(per_task, confidence))
    return block


def _strict_block(rows: Sequence[Mapping[str, Any]], confidence: float) -> dict[str, Any]:
    accepted = [r for r in rows if _accepted(r)]
    per_task = _per_task(accepted, lambda r: float(r["reward"]))
    block: dict[str, Any] = {
        "n_trials": len(accepted),
        "n_tasks": len(per_task),
        "n_rows": len(rows),
        "n_not_accepted": len(rows) - len(accepted),
        "n_solved": sum(1 for r in accepted if float(r["reward"]) >= 1.0),
    }
    block.update(_bounded(per_task, confidence))
    return block


def _group(
    rows: Sequence[Mapping[str, Any]], keys: Sequence[str], confidence: float
) -> dict[str, Any]:
    return {
        "strict_success": _strict_block(rows, confidence),
        "metrics": {key: _metric_block(rows, key, confidence) for key in keys},
        "n_rows": len(rows),
    }


def _cost_block(rows: Sequence[Mapping[str, Any]], route: str, confidence: float) -> dict[str, Any]:
    by_task: dict[str, list[Decimal | None]] = {}
    for row in rows:
        if not _accepted(row):
            continue
        cost: Decimal | None
        if route in _FREE_ROUTES:
            cost = Decimal(0)
        else:
            try:
                cost = Decimal(str(row["cost_usd"])) if row.get("cost_usd") is not None else None
            except InvalidOperation:
                cost = None
        by_task.setdefault(str(row.get("task_id")), []).append(cost)
    sums: list[float] = []
    total = Decimal(0)
    undefined = 0
    for costs in by_task.values():
        if any(c is None for c in costs):
            undefined += 1
            continue
        task_sum = sum((c for c in costs if c is not None), Decimal(0))
        sums.append(float(task_sum))
        total += task_sum
    block: dict[str, Any] = {
        "route": route,
        "zero_cost_by_route": route in _FREE_ROUTES,
        "n_tasks": len(by_task),
        "n_tasks_defined": len(sums),
        "n_tasks_unknown_cost": undefined,
        "total_usd": str(total),
    }
    if sums:
        estimate = mean_ci(sums, confidence=confidence)
        block.update(
            mean_per_task_usd=_clean(float(estimate.mean)),
            lo=_clean(float(estimate.lo)),
            hi=_clean(float(estimate.hi)),
        )
    else:
        block.update(mean_per_task_usd=None, lo=None, hi=None)
    return block


def _time_block(rows: Sequence[Mapping[str, Any]], field: str, confidence: float) -> dict[str, Any]:
    accepted = [r for r in rows if _accepted(r)]
    per_task = _per_task(accepted, lambda r: _as_float(r.get(field)))
    values = [v for vs in per_task.values() for v in vs]
    block: dict[str, Any] = {
        "n_trials_defined": len(values),
        "n_trials_undefined": len(accepted) - len(values),
        "n_tasks_defined": len(per_task),
    }
    if per_task:
        estimate = mean_ci([sum(v) / len(v) for v in per_task.values()], confidence=confidence)
        block.update(
            mean_s=_clean(float(estimate.mean)),
            lo=_clean(float(estimate.lo)),
            hi=_clean(float(estimate.hi)),
            median_s=statistics.median(values),
            max_s=max(values),
        )
    else:
        block.update(mean_s=None, lo=None, hi=None, median_s=None, max_s=None)
    return block


def _role(row: Mapping[str, Any]) -> str:
    """``correction``, ``control``, ``clean`` (the third arm, docs/DECISIONS.md R-2) or ``unknown``.

    A clean-arm task records ``correction_required = false`` but is not a control: reading it as
    one would mix it into the control diagnostics.
    """
    meta = row.get("task_metadata") or {}
    if meta.get("arm") == "clean":
        return "clean"
    required = meta.get("correction_required")
    if isinstance(required, bool):
        return "correction" if required else "control"
    return "unknown"


def aggregate_science(
    records: Sequence[Mapping[str, Any]],
    conditions: Mapping[str, Mapping[str, Any]],
    *,
    confidence: float = 0.95,
) -> dict[str, Any]:
    """Aggregate the diagnostic metrics, cost and time of every condition.

    ``conditions`` maps a condition id to ``{"route": ..., "model_kind": ...}``.  The result has,
    per condition: ``overall``, ``roles`` (correction and control, and the clean arm on its own
    when the run has one: it is never read as a control), ``factors`` (correction tasks
    by each recorded difficulty factor), ``cost`` and ``time``; and ``problems``, the rows whose
    ``science_metrics.json`` was missing or unusable (never silently dropped).
    """
    keys = list(METRIC_ORDER)
    seen = {
        k
        for r in records
        if isinstance(r.get("science_metrics"), dict)
        for k in r["science_metrics"]
    }
    keys += sorted(seen - set(keys))
    keys = [k for k in keys if k in seen or k in METRIC_ORDER]
    problems = [
        {
            "condition": r.get("condition"),
            "task": r.get("task_id"),
            "attempt": r.get("attempt"),
            "science_file": r.get("science_file"),
            "problem": r.get("science_problem"),
        }
        for r in records
        if r.get("science_problem") or r.get("science_file") in ("missing", "unparsable", "invalid")
    ]
    usable_rows = [
        r
        for r in records
        if r.get("science_file") == "ok" and isinstance(r.get("science_metrics"), dict)
    ]
    disagreements = []
    for key in METRIC_ORDER:
        missing = sum(1 for r in usable_rows if key not in r["science_metrics"])
        if missing:
            disagreements.append(
                {
                    "metric": key,
                    "absent_in_files": missing,
                    "files": len(usable_rows),
                    "reading": (
                        "documented in docs/METRICS.md but written by none of these verifiers"
                        " (a scorer older than the document?)"
                        if missing == len(usable_rows)
                        else "written by some of these verifiers and not by others"
                        " (mixed scorer versions)"
                    ),
                }
            )
    by_condition: dict[str, Any] = {}
    for condition, info in conditions.items():
        rows = [r for r in records if r.get("condition") == condition]
        if not rows:
            continue
        entry: dict[str, Any] = {
            "route": info.get("route"),
            "model_kind": info.get("model_kind"),
            "overall": _group(rows, keys, confidence),
            "roles": {},
            "factors": {},
            "cost": _cost_block(rows, str(info.get("route")), confidence),
            "time": {
                "agent_execution_s": _time_block(rows, "agent_execution_s", confidence),
                "duration_s": _time_block(rows, "duration_s", confidence),
                "environment_setup_s": _time_block(rows, "environment_setup_s", confidence),
                "verifier_s": _time_block(rows, "verifier_s", confidence),
            },
        }
        for role in ("correction", "control", "clean"):
            members = [r for r in rows if _role(r) == role]
            if members:
                entry["roles"][role] = _group(members, keys, confidence)
        basis = [r for r in rows if _role(r) == "correction"] or rows
        for factor in _FACTORS:
            values = sorted(
                {
                    str((r.get("task_metadata") or {}).get(factor))
                    for r in basis
                    if (r.get("task_metadata") or {}).get(factor) is not None
                }
            )
            if len(values) >= 1:
                entry["factors"][factor] = {
                    value: _group(
                        [
                            r
                            for r in basis
                            if str((r.get("task_metadata") or {}).get(factor)) == value
                        ],
                        keys,
                        confidence,
                    )
                    for value in values
                }
        by_condition[condition] = entry
    return {
        "metrics": keys,
        "confidence": confidence,
        "by_condition": by_condition,
        "problems": problems,
        "document_vs_scorer": disagreements,
        "notes": [
            "A metric that is undefined (null) is excluded from its mean and counted, never"
            " zero-filled (docs/METRICS.md section 7): CPC and SAR are undefined on a control.",
            "Every interval is task-clustered; with a single task there is none (n/a). Means"
            " near 0 or 1 with few tasks are approximate (docs/STATISTICS.md).",
            "SCC is informative only where the correction flips a conclusion"
            " (conclusion_changes); read it by that stratum.",
            "Cost: accepted trials only; spend on retried attempts is on the ledger."
            " A cost of 0 on a local or free route is by definition, not a measurement of a paid model.",
        ],
    }


# --------------------------------------------------------------------------- rendering


def _est(block: Mapping[str, Any]) -> str:
    return f"{_num(block.get('mean'))} [{_num(block.get('lo'))}, {_num(block.get('hi'))}]"


def _render_group(name: str, group: Mapping[str, Any], keys: Sequence[str]) -> list[str]:
    strict = group["strict_success"]
    lines = [
        f"  {name}: strict success {_est(strict)} ({strict['n_solved']} of {strict['n_trials']}"
        f" accepted trials solved, {strict['n_tasks']} tasks; {strict['n_not_accepted']} not accepted)"
    ]
    for key in keys:
        block = group["metrics"].get(key)
        if block is None or block["n_trials"] == 0:
            continue
        abbreviation = METRIC_ABBREVIATIONS.get(key, key)
        lines.append(
            f"    {abbreviation:8} {_est(block):28} tasks {block['n_tasks_defined']}/{block['n_tasks']}"
            f"  trials {block['n_trials_defined']}/{block['n_trials']}"
            + (
                f"  ({block['n_trials_undefined']} undefined, excluded"
                + (
                    f"; {block['n_trials_absent']} of them absent from the file"
                    if block.get("n_trials_absent")
                    else ""
                )
                + ")"
                if block["n_trials_undefined"]
                else ""
            )
        )
    return lines


def render_science(document: Mapping[str, Any]) -> str:
    """The aggregated diagnostics, cost and time as text."""
    keys = document["metrics"]
    lines = [
        "scientific diagnostics (docs/METRICS.md; task-clustered means, undefined values excluded"
        " and counted, never zero-filled):"
    ]
    for condition, entry in document["by_condition"].items():
        kind = f", {entry['model_kind']} model" if entry.get("model_kind") else ""
        lines.append(f"condition {condition} [{entry['route']}{kind}]")
        lines.extend(_render_group("all tasks", entry["overall"], keys))
        for role, group in entry["roles"].items():
            lines.extend(_render_group(f"role {role}", group, keys))
        for factor, values in entry["factors"].items():
            for value, group in values.items():
                lines.extend(_render_group(f"{factor} = {value} (correction tasks)", group, keys))
        cost, time_ = entry["cost"], entry["time"]
        agent, total = time_["agent_execution_s"], time_["duration_s"]
        lines.append(
            f"  API cost per task: {_num(cost['mean_per_task_usd'], 4)} USD"
            f" [{_num(cost['lo'], 4)}, {_num(cost['hi'], 4)}] over {cost['n_tasks_defined']} task(s)"
            f" (total {cost['total_usd']} USD"
            + (", zero by route" if cost["zero_cost_by_route"] else "")
            + (
                f"; {cost['n_tasks_unknown_cost']} task(s) with an unknown cost left out"
                if cost["n_tasks_unknown_cost"]
                else ""
            )
            + ")"
        )
        lines.append(
            f"  execution time: agent phase mean {_num(agent['mean_s'], 1)} s"
            f" [{_num(agent['lo'], 1)}, {_num(agent['hi'], 1)}], median {_num(agent['median_s'], 1)} s;"
            f" whole trial mean {_num(total['mean_s'], 1)} s, median {_num(total['median_s'], 1)} s"
            f" ({agent['n_trials_defined']} trials)"
        )
    if document.get("document_vs_scorer"):
        lines.append("")
        lines.append("DOCUMENT AND SCORER DISAGREE (reported, nothing chosen silently):")
        for item in document["document_vs_scorer"]:
            lines.append(
                f"  {item['metric']}: absent from {item['absent_in_files']} of {item['files']}"
                f" science_metrics.json files; {item['reading']}"
            )
    if document["problems"]:
        lines.append("")
        lines.append(
            f"{len(document['problems'])} trial(s) with a missing or unusable science_metrics.json"
            " (recorded on their rows, left out of the diagnostics):"
        )
        for item in document["problems"][:12]:
            lines.append(
                f"  {item['condition']} {item['task']} a{item['attempt']}: {item['problem']}"
            )
    lines.extend(f"note: {note}" for note in document["notes"])
    return "\n".join(lines)
