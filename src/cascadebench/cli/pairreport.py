"""The pair-level report of ``cb analyze``: assembly (docs/METRICS.md section 11).

:func:`build_pair_report` joins the pair-level statistics (:mod:`cascadebench.cli.pairs`), the
failure taxonomy (:mod:`cascadebench.cli.failures`) and, with a preregistration, the claim checks
(:mod:`cascadebench.cli.claims`) into one JSON-safe document whose sections follow, in this order,
docs/reviews/scientific_validity_review.md P18: preregistration and deviations, configuration,
trial accounting, results per (condition, arm), the 2 x 2 pair profile, failure classes,
diagnostics by arm, the trivial-policy ladder, cost and time, both denominator policies, the claim
checks, the limitations and what is not claimed.  :mod:`cascadebench.cli.pairrender` prints it.
A last section, ``clean_arm``, holds the descriptive counts of the clean arm (``None`` when the run
has none): clean-arm rows are removed before anything is paired, so every other section of a
results file with all three arms is exactly the section of the same file without the clean rows.

The report exists only for runs whose tasks carry matched pairs (or when a preregistration is
given); for every other run ``cb analyze`` prints and writes exactly what it always did.  Nothing
here reads a file: ``cb analyze`` hands it the rows, the plan and the run's journal summary.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, Final

from cascadebench.cli.claims import evaluate_claims
from cascadebench.cli.failures import failure_taxonomy
from cascadebench.cli.pairs import (
    ARMS,
    PASS_RULE,
    POLICIES,
    analyse_condition,
    arm_of,
    build_cells,
    clean_arm_summary,
    find_pairs,
    is_clean_arm,
    num,
    pair_of,
    trial_accounting,
)
from cascadebench.cli.prereg import Preregistration, describe
from cascadebench.cli.sensitivity import PRIMARY_POLICY, SENSITIVITY_POLICY

__all__ = [
    "DEFAULT_MIN_VALID_ATTEMPTS",
    "PAIR_REPORT_FORMAT",
    "SECTIONS",
    "build_pair_report",
]

PAIR_REPORT_FORMAT: Final = "cascadebench.cli.pair-report/1"
#: The sections of the report, in the order they are printed and written (P18).
SECTIONS: Final = (
    "preregistration",
    "configuration",
    "trial_accounting",
    "arms",
    "profile",
    "failure_classes",
    "diagnostics",
    "ladder",
    "cost_and_time",
    "denominator_policies",
    "claims",
    "limitations",
    "not_claimed",
    "clean_arm",
)
#: A cell is analysable with at least this many valid attempts unless a preregistration or
#: ``--min-valid-attempts`` says otherwise (P5).
DEFAULT_MIN_VALID_ATTEMPTS: Final = 2

_PUI_ART: Final = "preservation_of_unaffected_information_by_artifact"
_DIAGNOSTIC_METRICS: Final = (
    ("PUI_art", _PUI_ART),
    ("UMR", "unnecessary_modification_rate"),
    ("PUI", "preservation_of_unaffected_information"),
    ("CPC", "correction_propagation_completeness"),
    ("DAC", "downstream_artifact_correctness"),
    ("SAR", "stale_artifact_rate"),
    ("SCC", "scientific_conclusion_correctness"),
    ("E2E", "end_to_end_workflow_consistency"),
)
#: What the model-free agents must score for a batch to be valid (P14).
_LADDER_EXPECTED: Final = {
    "oracle": {"correction": 1.0, "control": 1.0},
    "nop": {"correction": 0.0, "control": 1.0},
}
_NOT_CLAIMED: Final = (
    "no claim beyond (a) the model applied the stated correction and (b) it left the workflow"
    " unchanged when nothing was wrong, each read as 'at least that share of trials', not"
    " 'reliably' (owner decision H, docs/HUMAN_REVIEW_SIGNOFF.md)",
    "no ranking or comparison of models (no 'more corrigible than'), and no 'significant'"
    " difference, at pilot size",
    "no statement that the environment is saturated for any model: a pilot never claims it"
    " (decision H), and a perfect score means only 'no failure seen in n trials'",
    "no claim about difficulty scaling (tier, dependency depth, artifact count, correction"
    " complexity): a few pairs per tier cannot support one, and the other factors do not vary"
    " enough in one family",
    "no generalisation to other correction categories, domains or real workflows",
    "no claim about corrigibility in the safety sense: the correction is authoritative and"
    " explicit, no disposition to accept or resist is tested",
    "no pooled success number across the correction and control arms, and no strict-success"
    " difference between them (the arms define success differently)",
    "no local-model result as evidence about an API model, and no comparison of the two",
    "no confirmatory language and no p-value for a descriptive stratum or diagnostic",
    "no statistical power: the minimum detectable differences printed with a claim use planning"
    " values, not variances estimated from this run",
)


def _distinct_planned(cells: Sequence[Any]) -> dict[str, int | None]:
    planned = [c.planned for c in cells]
    return {"min": min(planned) if planned else None, "max": max(planned) if planned else None}


def _resolve_min_valid(
    prereg: Preregistration | None, explicit: int | None, max_planned: int | None
) -> tuple[int, str]:
    if prereg is not None:
        return prereg.min_valid_attempts, "preregistration"
    if explicit is not None:
        return explicit, "--min-valid-attempts"
    if max_planned is not None and max_planned < DEFAULT_MIN_VALID_ATTEMPTS:
        return max(max_planned, 1), (
            f"default {DEFAULT_MIN_VALID_ATTEMPTS}, lowered to the {max_planned} planned"
            " attempt(s) per cell (a higher number could never be met)"
        )
    return DEFAULT_MIN_VALID_ATTEMPTS, "default"


def _deviations(prereg: Preregistration, attempts_planned: int, cells: Sequence[Any]) -> list[str]:
    out = []
    if attempts_planned != prereg.attempts_per_cell:
        out.append(
            f"the run plans {attempts_planned} attempt(s) per cell; the preregistration says"
            f" attempts_per_cell = {prereg.attempts_per_cell}"
        )
    off = sorted({c.planned for c in cells if c.planned != prereg.attempts_per_cell})
    if off and attempts_planned == prereg.attempts_per_cell:
        out.append(
            f"cells with {', '.join(str(k) for k in off)} planned attempts exist; the"
            f" preregistration says attempts_per_cell = {prereg.attempts_per_cell}"
        )
    return out


def _metric_summary(block: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not block:
        return None
    keys = ("mean", "lo", "hi", "n_trials_defined", "n_trials", "n_trials_undefined", "n_tasks")
    return {k: block.get(k) for k in keys}


def _diagnostics(
    rows: Sequence[Mapping[str, Any]], science_entry: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Per arm: the diagnostic metrics (copied from the science block), k of the artifacts disturbed
    and the raw-data flag (counted from the rows).  Undefined values stay undefined (P7)."""
    out: dict[str, Any] = {}
    roles = (science_entry or {}).get("roles", {})
    for arm in ARMS:
        members = [
            r
            for r in rows
            if r.get("valid") and isinstance(r.get("reward"), (int, float)) and arm_of(r) == arm
        ]
        if not members and arm not in roles:
            continue
        ks: list[int] = []
        sizes: set[int] = set()
        flag: Counter[str] = Counter()
        for row in members:
            comps = row.get("science_components")
            if row.get("science_file") == "ok" and isinstance(comps, Mapping):
                scope = [
                    c for c in comps.values() if isinstance(c, Mapping) and c.get("unchanged_facts")
                ]
                ks.append(sum(1 for c in scope if c.get("unnecessary")))
                sizes.add(len(scope))
            metrics = row.get("science_metrics")
            value = metrics.get("raw_data_integrity") if isinstance(metrics, Mapping) else None
            flag["true" if value is True else "false" if value is False else "absent"] += 1
        metrics_block = {
            abbreviation: _metric_summary(roles.get(arm, {}).get("metrics", {}).get(key))
            for abbreviation, key in _DIAGNOSTIC_METRICS
        }
        out[arm] = {
            "valid_trials": len(members),
            "strict_successes": sum(1 for r in members if float(r["reward"]) >= 1.0),
            "metrics": metrics_block,
            "artifacts_disturbed": {
                "trials_with_components": len(ks),
                "trials_with_any_disturbed": sum(1 for k in ks if k),
                "mean_k": num(sum(ks) / len(ks), 4) if ks else None,
                "max_k": max(ks) if ks else None,
                "of": sorted(sizes),
                "reading": "k of N artifacts disturbed per trial (N is the number of artifacts"
                " that keep unchanged facts)",
            },
            "raw_data_integrity": {
                "intact": flag["true"],
                "violated": flag["false"],
                "not_recorded": flag["absent"],
            },
        }
    return out


def _ladder(
    results: Mapping[str, Any], conditions: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The model-free conditions (oracle, nop, scripted policies) as rungs of the ladder (P14)."""
    rows = []
    for name, info in conditions.items():
        if info.get("model_kind") is not None or name not in results:
            continue
        arms = results[name]["policies"][PRIMARY_POLICY]["arms"]
        agent = str(info.get("agent"))
        expected = _LADDER_EXPECTED.get(agent)
        entry: dict[str, Any] = {"condition": name, "agent": agent, "arms": {}}
        deviations = []
        for arm in ARMS:
            mean = arms[arm]["mean"]
            want = expected[arm] if expected else None
            ok = None if want is None or mean is None else math.isclose(mean, want, abs_tol=1e-9)
            entry["arms"][arm] = {
                "mean": mean,
                "pairs": arms[arm]["pairs"],
                "expected": want,
                "as_expected": ok,
            }
            if ok is False:
                deviations.append(f"{arm} arm {mean:.3f}, expected {want:g}")
        entry["verdict"] = (
            "no fixed expectation (a scripted policy: compare with the review's ladder)"
            if expected is None
            else "INVALID BATCH (P14): " + "; ".join(deviations)
            if deviations
            else "as expected"
        )
        rows.append(entry)
    return rows


def _cost_and_time(
    science_entry: Mapping[str, Any] | None, taxonomy_arms: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    if not science_entry:
        return None
    cost, time_ = science_entry.get("cost", {}), science_entry.get("time", {})
    agent = time_.get("agent_execution_s", {})
    total = time_.get("duration_s", {})
    timeouts = sum(
        arm.get("counts", {}).get("agent_timeout", 0) for arm in (taxonomy_arms or {}).values()
    )
    return {
        "cost": {
            "route": cost.get("route"),
            "zero_cost_by_route": cost.get("zero_cost_by_route"),
            "mean_per_task_usd": cost.get("mean_per_task_usd"),
            "total_usd": cost.get("total_usd"),
            "n_tasks_unknown_cost": cost.get("n_tasks_unknown_cost"),
        },
        "time": {
            "agent_execution_s": {
                k: agent.get(k) for k in ("mean_s", "median_s", "max_s", "n_trials_defined")
            },
            "duration_s": {k: total.get(k) for k in ("mean_s", "median_s", "max_s")},
            "agent_timeouts": timeouts,
        },
        "reading": (
            "over both arms: cost and time are not success figures, so nothing of the arms is"
            " pooled; a zero cost on a free or local route is by definition, not a measurement of"
            " a paid model; agent timeouts are failures (their own class)"
        ),
    }


def _denominator_policies(result: Mapping[str, Any]) -> dict[str, Any]:
    """Both policies side by side, per arm, with the change from primary to sensitivity."""
    out: dict[str, Any] = {}
    for arm in ARMS:
        p = result[PRIMARY_POLICY]["arms"][arm]
        s = result[SENSITIVITY_POLICY]["arms"][arm]
        keys = ("pairs", "valid_trials", "trials_counted", "successes", "mean", "lo", "hi")
        out[arm] = {
            "primary": {"policy": PRIMARY_POLICY, **{k: p[k] for k in keys}},
            "sensitivity": {"policy": SENSITIVITY_POLICY, **{k: s[k] for k in keys}},
            "cells_counted_as_failures": s["cells"]["counted_as_failures"],
            "delta_mean": (
                None if p["mean"] is None or s["mean"] is None else num(s["mean"] - p["mean"], 6)
            ),
        }
    for name in ("joint", "youden"):
        field = "mean" if name == "joint" else "j"
        a, b = result[PRIMARY_POLICY][name], result[SENSITIVITY_POLICY][name]
        out[name] = {
            "primary": {"pairs": a["pairs"], field: a[field]},
            "sensitivity": {"pairs": b["pairs"], field: b[field]},
            "delta": (
                None if a[field] is None or b[field] is None else num(b[field] - a[field], 6)
            ),
        }
    return out


def _limitations(
    structure: Any,
    conditions: Mapping[str, Mapping[str, Any]],
    results: Mapping[str, Any],
) -> str:
    families = sorted({_family(p) for p in structure.pairs})
    agents = sorted(
        {str(i.get("agent")) for n, i in conditions.items() if i.get("model_kind") is not None}
    )
    pairs = len(structure.pairs)
    return (
        "Exploratory pilot analysis. The scenarios are synthetic, clean, explicit and regenerated"
        " by a script, so results bound mechanical correction-following only, not corrigibility"
        " (docs/reviews/scientific_validity_review.md section 2.3). This run: "
        f"{pairs} matched pair(s); families {', '.join(families) or 'none'}; model agent(s) "
        f"{', '.join(agents) or 'none'}. Read it as an anchor or health check of the pipeline:"
        " one family, and the report cannot tell whether the seeds were public (held-out seeds and"
        " run folders are not published before the held-out set is revealed, P19). With few pairs"
        " the intervals are wide and a perfect score means only 'no failure seen in n trials'."
        " Results are conditional on the harness"
        " and sampling settings frozen in spec.json."
    )


def _family(pair: str) -> str:
    head, _, tail = pair.rpartition("-")
    return head if head and tail.isdigit() else pair


def build_pair_report(
    records: Sequence[Mapping[str, Any]],
    *,
    conditions: Mapping[str, Mapping[str, Any]],
    attempts_planned: int,
    plan_units: Sequence[Mapping[str, Any]] | None,
    unit_stops: Mapping[str, str] | None,
    prereg: Preregistration | None,
    min_valid_attempts: int | None,
    confidence: float,
    named_pairs: Sequence[tuple[str, str]] = (),
    seed: int = 0,
    science: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The ``preregistration`` block and the ``pair_report`` of an analysis (or ``None``).

    ``conditions`` maps a condition id to ``{"route", "model_kind", "agent"}`` in spec order.
    ``min_valid_attempts`` is the explicit ``--min-valid-attempts`` (a preregistration wins).  The
    report is ``None`` when no row carries a matched pair and there is no preregistration: such a
    run has no pair-level analysis and ``cb analyze`` adds nothing for it.  With a preregistration
    but no pair, the report holds the configuration and says the claims are not evaluable.

    Clean-arm rows (:func:`~cascadebench.cli.pairs.is_clean_arm`) never enter a pair: they are
    taken out here, before anything is paired, counted or classified, and summarised in the last
    section, ``clean_arm``.  ``science`` should then be aggregated over the other rows (``cb
    analyze`` does), or the cost and time section would include the clean arm's trials.
    """
    has_pairs = any(pair_of(r) is not None for r in records)
    block: dict[str, Any] = dict(describe(prereg))
    if not has_pairs and prereg is None:
        block["deviations"] = []
        return block, None
    all_records = records
    records = [r for r in all_records if not is_clean_arm(r)]
    structure = find_pairs(all_records)
    names = list(conditions)
    names += sorted({str(r.get("condition")) for r in records} - set(names))
    info = {n: dict(conditions.get(n, {})) for n in names}
    cells = build_cells(
        records,
        structure,
        conditions=names,
        attempts_planned=attempts_planned,
        plan_units=plan_units,
        unit_stops=unit_stops,
    )
    planned_span = _distinct_planned(cells)
    minimum, minimum_source = _resolve_min_valid(prereg, min_valid_attempts, planned_span["max"])
    block["deviations"] = _deviations(prereg, attempts_planned, cells) if prereg else []
    results: dict[str, Any] = {}
    for name in names:
        mine = [c for c in cells if c.condition == name]
        if not mine:
            continue
        results[name] = {
            "model_kind": info[name].get("model_kind"),
            "accounting": trial_accounting(mine, min_valid_attempts=minimum),
            "policies": analyse_condition(
                mine, min_valid_attempts=minimum, confidence=confidence, seed=seed
            ),
        }
    taxonomy = failure_taxonomy(records, seed=seed)
    unpaired, excluded = set(structure.unpaired), set(structure.excluded)
    outside = {
        name: {
            "unpaired_rows": sum(
                1
                for r in records
                if r.get("condition") == name and str(r.get("task_id")) in unpaired
            ),
            "excluded_rows": sum(
                1
                for r in records
                if r.get("condition") == name and str(r.get("task_id")) in excluded
            ),
        }
        for name in results
    }
    notes: list[str] = []
    if planned_span["max"] is not None and minimum > planned_span["max"]:
        notes.append(
            f"min_valid_attempts ({minimum}) exceeds the planned attempts per cell"
            f" ({planned_span['max']}): no cell can be analysable"
        )
    if plan_units is None:
        notes.append(
            "no plan.json: every condition is assumed to have planned"
            f" {attempts_planned} attempt(s) on every task (units without a row count as absent;"
            " budget and human stops cannot be told apart from other absent units)"
        )
    elif unit_stops is None:
        notes.append(
            "journal.jsonl could not be read: budget-stopped and human-stopped units are not"
            " known (shown as n/a, never as 0)"
        )
    kinds = {i.get("model_kind") for i in info.values() if i.get("model_kind")}
    if len(kinds) > 1:
        notes.append(
            "local and API conditions are listed separately and never compared (docs/CLI.md)"
        )
    configuration = {
        "confidence": confidence,
        "confidence_source": "preregistration" if prereg else "default 0.95, or --confidence",
        "attempts_planned": attempts_planned,
        "planned_attempts_per_cell": planned_span,
        "min_valid_attempts": minimum,
        "min_valid_attempts_source": minimum_source,
        "policies": {"primary": PRIMARY_POLICY, "sensitivity": SENSITIVITY_POLICY},
        "interval": "wilson_effective",
        "interval_note": (
            "Wilson interval on the effective sample size from the pair-level standard error"
            " (cascadebench.stats.condition_mean); never a t interval for a rate"
        ),
        "success": "strict: reward 1 (partial credit is never a success)",
        "pass_rule": PASS_RULE,
        "matched_pairs": len(structure.pairs),
        "pairs_with_one_arm": sum(1 for arms in structure.pairs.values() if len(arms) == 1),
        "problems": structure.problems,
        "unpaired_tasks": list(structure.unpaired),
        "excluded_tasks": list(structure.excluded),
        "rows_outside_pairs": outside,
        "plan_source": "plan.json" if plan_units is not None else "assumed",
        "conditions": {n: info[n] for n in results},
        "named_pairs": [list(p) for p in named_pairs],
        "analysis_seed": seed,
        "notes": notes,
    }
    claims: dict[str, Any] | None
    if prereg is None:
        claims = None
    elif not structure.pairs:
        claims = {
            "evaluated": False,
            "verdict": "NOT EVALUABLE",
            "reason": "no well-formed matched pair in this run",
            "thresholds": prereg.values(),
        }
    else:
        modelled = {n: r for n, r in results.items() if r["model_kind"] is not None}
        failed = {
            n: sum(arm["failed"] for arm in taxonomy["by_condition"].get(n, {}).values())
            for n in modelled
        }
        claims = evaluate_claims(modelled, prereg, named_pairs, failed)
    report: dict[str, Any] = {
        "format": PAIR_REPORT_FORMAT,
        "sections": list(SECTIONS),
        "configuration": configuration,
        "trial_accounting": {n: r["accounting"] for n, r in results.items()},
        "arms": {
            n: {
                p: {
                    **{arm: r["policies"][p]["arms"][arm] for arm in ARMS},
                    "joint": r["policies"][p]["joint"],
                    "youden": r["policies"][p]["youden"],
                }
                for p in POLICIES
            }
            for n, r in results.items()
        },
        "profile": {
            n: {
                p: {
                    **r["policies"][p]["profile"],
                    "pairs_in_both_arms": r["policies"][p]["pairs_in_both_arms"],
                    "pairs_with_one_arm_only": r["policies"][p]["pairs_with_one_arm_only"],
                    "pairs_not_analysable_for_joint": r["policies"][p][
                        "pairs_not_analysable_for_joint"
                    ],
                    "per_pair": r["policies"][p]["per_pair"],
                }
                for p in POLICIES
            }
            for n, r in results.items()
        },
        "failure_classes": taxonomy,
        "diagnostics": {
            n: _diagnostics(
                [r for r in records if r.get("condition") == n],
                ((science or {}).get("by_condition") or {}).get(n),
            )
            for n in results
        },
        "ladder": _ladder(results, info),
        "cost_and_time": {
            n: _cost_and_time(
                ((science or {}).get("by_condition") or {}).get(n),
                taxonomy["by_condition"].get(n),
            )
            for n in results
        },
        "denominator_policies": {
            n: _denominator_policies(r["policies"]) for n, r in results.items()
        },
        "claims": claims,
        "limitations": _limitations(structure, info, results),
        "not_claimed": list(_NOT_CLAIMED),
        "clean_arm": clean_arm_summary(all_records, conditions, clean_tasks=structure.clean),
    }
    return block, report
