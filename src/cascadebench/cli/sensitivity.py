"""``cb analyze``: model kinds, infrastructure failures and the sensitivity report.

Three things the analysis of a run must never leave implicit:

**Model kinds.**  A local model (a 4-bit quantization on this workstation) and an API model are
different experimental conditions, not a cheaper and a dearer copy of one (spec section 9: keep
local-model and API-model results separate).  So conditions are grouped by ``model_kind``
(``local``, ``api``; the model-free ``oracle`` and ``nop`` baselines belong to every group), each
group is analysed and its p-values adjusted on its own, and a pair that would compare a local
condition with an API condition is refused unless the person asks for it by name
(``--allow-mixed-model-kinds``), in which case the result is labelled as mixed.

**Infrastructure failures.**  A unit that ran out of retries is a row with the status
``unresolved-infra``; it is never dropped.  Per condition the report states how many there are,
the *unresolved rate* (those units over the planned units) and the *attempt rate* (attempts that
ended in an infrastructure failure, retried or not, over the trial attempts launched; spec
section 4, "infrastructure failure rate").

**Sensitivity.**  The primary analysis leaves the unusable trials out (``exclude``; its sample
size shrinks by exactly their number, which the report says); the sensitivity analysis counts
them as failures (``count_as_zero``).  Both are computed on the same data with the same seed,
side by side, with the effect on every estimate and every paired difference.  The truth about the
unresolved trials lies somewhere between the two.

The statistics are ``cascadebench.stats.evaluation_report``; nothing is re-implemented here.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

__all__ = [
    "PRIMARY_POLICY",
    "SENSITIVITY_POLICY",
    "UNRESOLVED",
    "ModelKindError",
    "group_by_model_kind",
    "infrastructure_summary",
    "render_groups",
    "render_infrastructure",
    "render_sensitivity",
    "sensitivity_report",
]

UNRESOLVED: Final = "unresolved-infra"
PRIMARY_POLICY: Final = "exclude"
SENSITIVITY_POLICY: Final = "count_as_zero"


class ModelKindError(ValueError):
    """A pair compares a local condition with an API condition."""


def _num(value: Any, digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _kind_of(condition: str, kinds: Mapping[str, str | None]) -> str | None:
    return kinds.get(condition)


def group_by_model_kind(
    kinds: Mapping[str, str | None],
    pairs: Sequence[tuple[str, str]],
    *,
    allow_mixed: bool,
) -> list[dict[str, Any]]:
    """Split the conditions and pairs into analysis groups, one per model kind.

    Returns a list of ``{"model_kind", "conditions", "pairs"}``.  A run whose conditions all
    have one kind (or none) is a single group.  The model-free baselines (kind ``None``) belong
    to every group.  A pair of two different kinds raises :class:`ModelKindError` unless
    ``allow_mixed``, in which case it forms a ``"mixed"`` group of its own.
    """
    present = sorted({kind for kind in kinds.values() if kind is not None})
    free = [c for c, kind in kinds.items() if kind is None]
    mixed = [
        (a, b) for a, b in pairs if {_kind_of(a, kinds), _kind_of(b, kinds)} >= {"local", "api"}
    ]
    if mixed and not allow_mixed:
        shown = ", ".join(f"{a}:{b}" for a, b in mixed)
        raise ModelKindError(
            f"the pair(s) {shown} compare a local condition with an API condition. A local model"
            " (a 4-bit quantization served from this workstation, with the runtime's own prompt"
            " renderer and a shorter context) and an API model are different experimental"
            " conditions, and their results are kept apart (spec section 9). Analyse each kind"
            " with its own pairs, or pass --allow-mixed-model-kinds to compare them anyway (the"
            " result is then labelled mixed and must not be read as a like-for-like comparison)"
        )
    if len(present) <= 1:
        return [
            {
                "model_kind": present[0] if present else None,
                "conditions": list(kinds),
                "pairs": list(pairs),
            }
        ]
    groups: list[dict[str, Any]] = []
    for kind in present:
        members = [c for c, k in kinds.items() if k == kind] + free
        inside = [(a, b) for a, b in pairs if (a, b) not in mixed and {a, b} <= set(members)]
        groups.append({"model_kind": kind, "conditions": members, "pairs": inside})
    if mixed:
        members = list(kinds)
        groups.append({"model_kind": "mixed", "conditions": members, "pairs": mixed})
    return groups


# --------------------------------------------------------------------------- infrastructure


def infrastructure_summary(
    records: Sequence[Mapping[str, Any]],
    planned: Mapping[str, int] | None = None,
) -> dict[str, dict[str, Any]]:
    """Per condition: unresolved units, the two infrastructure failure rates, and the reasons.

    ``planned`` maps a condition to its number of planned units (``plan.json``); without it the
    rows are the denominator.
    """
    out: dict[str, dict[str, Any]] = {}
    by_condition: dict[str, list[Mapping[str, Any]]] = {}
    for row in records:
        by_condition.setdefault(str(row.get("condition")), []).append(row)
    for condition, rows in by_condition.items():
        unresolved = [row for row in rows if row.get("status") == UNRESOLVED]
        infra_attempts = 0
        trial_attempts = 0
        known_attempts = True
        for row in rows:
            failures = row.get("infra_failures")
            attempts = row.get("trial_attempts")
            if not isinstance(failures, int):
                failures = 1 if row.get("status") == UNRESOLVED else 0
            infra_attempts += failures
            if isinstance(attempts, int):
                trial_attempts += attempts
            else:
                known_attempts = False
        denominator = (planned or {}).get(condition) or len(rows)
        reasons = Counter(str(row.get("outcome_key") or "unknown") for row in unresolved)
        out[condition] = {
            "units_planned": denominator,
            "units_with_result": len(rows),
            "unresolved_infra": len(unresolved),
            "unresolved_rate": len(unresolved) / denominator if denominator else None,
            "infra_attempts": infra_attempts,
            "trial_attempts": trial_attempts if known_attempts else None,
            "attempt_failure_rate": (
                infra_attempts / trial_attempts if known_attempts and trial_attempts else None
            ),
            "reasons": dict(reasons),
            "suspect_outage_timeouts": sum(1 for row in rows if row.get("suspect_outage")),
            "trial_cap_exceeded": sum(1 for row in rows if row.get("trial_cap_exceeded")),
            "artifact_collection_failed": sum(
                1 for row in rows if row.get("artifact_collection_failed")
            ),
        }
    return out


# --------------------------------------------------------------------------- sensitivity


def _condition_index(report: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {str(c["condition"]): c for c in report["conditions"]}


def _pair_index(report: Mapping[str, Any]) -> dict[tuple[str, str], Mapping[str, Any]]:
    return {(str(c["first"]), str(c["second"])): c for c in report["comparisons"]}


def _delta(a: Any, b: Any) -> float | None:
    both_numbers = isinstance(a, (int, float)) and isinstance(b, (int, float))
    if both_numbers and math.isfinite(a) and math.isfinite(b):
        return float(b) - float(a)
    return None


def sensitivity_report(
    run_report: Callable[[str], Mapping[str, Any]],
    infra: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Primary (``exclude``) and sensitivity (``count_as_zero``) analyses side by side.

    ``run_report(policy)`` returns ``EvaluationReport.to_dict()`` for one policy (same data, same
    seed).  ``infra`` is :func:`infrastructure_summary`.  The result holds, per condition and per
    pair, both numbers and their difference, and states the sample-size effect of the exclusion.
    """
    primary = run_report(PRIMARY_POLICY)
    sensitivity = run_report(SENSITIVITY_POLICY)
    pri_c, sen_c = _condition_index(primary), _condition_index(sensitivity)
    conditions: dict[str, Any] = {}
    for name, p in pri_c.items():
        s = sen_c.get(name, {})
        p_counts, s_counts = p["counts"], s.get("counts", {})
        conditions[name] = {
            "primary": {
                "mean": p["mean"],
                "lo": p["lo"],
                "hi": p["hi"],
                "n_tasks": p["n_tasks"],
                "n_trials_analysed": p_counts["n_attempts_analysed"],
                "n_excluded": p_counts["n_excluded"],
            },
            "sensitivity": {
                "mean": s.get("mean"),
                "lo": s.get("lo"),
                "hi": s.get("hi"),
                "n_tasks": s.get("n_tasks"),
                "n_trials_analysed": s_counts.get("n_attempts_analysed"),
                "n_counted_as_zero": s_counts.get("n_counted_as_zero"),
            },
            "delta_mean": _delta(p["mean"], s.get("mean")),
            "unresolved_infra": infra.get(name, {}).get("unresolved_infra", 0),
        }
    pairs: list[dict[str, Any]] = []
    sen_pairs = _pair_index(sensitivity)
    for key, p in _pair_index(primary).items():
        s = sen_pairs.get(key, {})
        pairs.append(
            {
                "pair": list(key),
                "primary": {
                    "diff": p["diff"],
                    "lo": p["lo"],
                    "hi": p["hi"],
                    "p_adjusted": p["p_adjusted"],
                    "n_tasks": p["n_tasks"],
                },
                "sensitivity": {
                    "diff": s.get("diff"),
                    "lo": s.get("lo"),
                    "hi": s.get("hi"),
                    "p_adjusted": s.get("p_adjusted"),
                    "n_tasks": s.get("n_tasks"),
                },
                "delta_diff": _delta(p["diff"], s.get("diff")),
            }
        )
    notes = []
    total_unresolved = sum(int(v.get("unresolved_infra", 0)) for v in infra.values())
    if total_unresolved:
        notes.append(
            f"{total_unresolved} unit(s) ended as unresolved infrastructure failures. The primary"
            " analysis leaves them out (the sample size of each condition shrinks by its own"
            " count, shown above); the sensitivity analysis counts them as failures. The"
            " unresolved trials say nothing about the agent, so the true effect lies between the"
            " two; if the two lead to different conclusions, the conclusion is not robust to the"
            " infrastructure failures."
        )
    else:
        notes.append(
            "No unit ended as an unresolved infrastructure failure: both analyses use the same"
            " trials (any difference below comes from trials that are unusable for another reason)."
        )
    return {
        "primary_policy": PRIMARY_POLICY,
        "sensitivity_policy": SENSITIVITY_POLICY,
        "conditions": conditions,
        "pairs": pairs,
        "infrastructure": {name: dict(value) for name, value in infra.items()},
        "notes": notes,
    }


# --------------------------------------------------------------------------- rendering


def render_infrastructure(infra: Mapping[str, Mapping[str, Any]]) -> str:
    """The per-condition infrastructure failure table."""
    lines = [
        "infrastructure failures (docs/ERROR_POLICY.md):",
        "condition        units  unresolved  rate     attempts failed  rate     reasons",
    ]
    for name, row in infra.items():
        reasons = ", ".join(f"{k} {v}" for k, v in sorted(row["reasons"].items())) or "-"
        lines.append(
            f"{name!s:16} {row['units_planned']:5}  {row['unresolved_infra']:10}  "
            f"{_num(row['unresolved_rate']):7}  {_num(row['trial_attempts']):8} "
            f"{row['infra_attempts']:6}  {_num(row['attempt_failure_rate']):7}  {reasons}"
        )
        if row.get("suspect_outage_timeouts"):
            lines.append(
                f"                 {row['suspect_outage_timeouts']} graded timeout(s) whose logs"
                " show connection trouble (suspect_outage): counted as agent failures"
            )
        if row.get("trial_cap_exceeded"):
            lines.append(
                f"                 {row['trial_cap_exceeded']} trial(s) hit the per-trial cost cap:"
                " scored 0 (agent-caused), flagged"
            )
        if row.get("artifact_collection_failed"):
            lines.append(
                f"                 {row['artifact_collection_failed']} trial(s) left artifacts the"
                " host cannot read (mode 000, a path too long): scored 0 (agent-caused), flagged,"
                " counted as failed trials in both analyses"
            )
    return "\n".join(lines)


def render_sensitivity(document: Mapping[str, Any]) -> str:
    """Primary and sensitivity analysis side by side."""
    lines = [
        f"sensitivity: primary = {document['primary_policy']} (unusable trials left out),"
        f" sensitivity = {document['sensitivity_policy']} (counted as failures)",
        "condition        primary: mean [interval] (trials, excluded)      "
        "sensitivity: mean [interval] (trials)       delta",
    ]
    for name, row in document["conditions"].items():
        p, s = row["primary"], row["sensitivity"]
        left = f"{_num(p['mean'])} [{_num(p['lo'])}, {_num(p['hi'])}] ({p['n_trials_analysed']}, {p['n_excluded']})"
        right = f"{_num(s['mean'])} [{_num(s['lo'])}, {_num(s['hi'])}] ({s['n_trials_analysed']})"
        lines.append(f"{name!s:16} {left:50} {right:44} {_num(row['delta_mean'])}")
    for row in document["pairs"]:
        a, b = row["pair"]
        p, s = row["primary"], row["sensitivity"]
        lines.append(
            f"{a} - {b}: primary diff {_num(p['diff'])} [{_num(p['lo'])}, {_num(p['hi'])}]"
            f" p_adj {_num(p['p_adjusted'], 4)} (tasks {p['n_tasks']});"
            f" sensitivity diff {_num(s['diff'])} [{_num(s['lo'])}, {_num(s['hi'])}]"
            f" p_adj {_num(s['p_adjusted'], 4)} (tasks {s['n_tasks']}); delta {_num(row['delta_diff'])}"
        )
    lines.extend(f"note: {note}" for note in document["notes"])
    return "\n".join(lines)


def render_groups(groups: Sequence[Mapping[str, Any]]) -> str:
    """One line per analysis group (model kind): what is analysed together."""
    if len(groups) <= 1 and (not groups or groups[0]["model_kind"] is None):
        return ""
    lines = ["analysis groups (results of different model kinds are kept apart):"]
    for group in groups:
        pairs = ", ".join(f"{a}:{b}" for a, b in group["pairs"]) or "no pairs"
        lines.append(
            f"  model kind {group['model_kind']}: conditions {', '.join(group['conditions'])};"
            f" pairs {pairs}"
        )
    return "\n".join(lines)
