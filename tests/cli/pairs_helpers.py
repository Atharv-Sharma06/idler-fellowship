"""A synthetic ``results.jsonl`` generator for the pair-level tests (no Docker, no model).

The rows carry exactly the fields the analysis reads.  A *pair* ``k`` has a correction task
(``fertilizer-{2k}``) and a control task (``fertilizer-{2k+1}``) that share the metadata value
``matched_pair = "fertilizer-{k}"``.  ``pair_rows`` writes the attempts of one condition on a
set of pairs; an outcome is ``1``/``1.0`` (success), ``0`` (a graded failure) or ``None`` (an
attempt that ended as an unresolved infrastructure failure: no reward, ``valid`` false).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

#: The artifacts of the first family and the ones a correction affects (docs/METRICS.md section 2).
ARTIFACTS = (
    "data.csv",
    "analysis.py",
    "statistics.json",
    "figure.svg",
    "report.md",
    "summary.md",
    "metadata.json",
    "protocol.md",
    "dependency_graph.json",
)
AFFECTED = ("data.csv", "statistics.json", "figure.svg", "report.md", "summary.md", "metadata.json")

KINDS = {
    "oracle": None,
    "nop": None,
    "scripted": None,
    "local-qwen": "local",
    "local-b": "local",
    "opus-gw": "api",
}
ROUTES = {
    "oracle": "free",
    "nop": "free",
    "scripted": "free",
    "local-qwen": "local",
    "local-b": "local",
    "opus-gw": "gateway",
}
AGENTS = {
    "oracle": "oracle",
    "nop": "nop",
    "scripted": "scripted-rerun",
    "local-qwen": "terminus-2",
    "local-b": "terminus-2",
    "opus-gw": "terminus-2",
}


def condition_info(*names: str) -> dict[str, dict[str, Any]]:
    """The ``conditions`` argument of ``build_pair_report`` for the named conditions."""
    return {n: {"route": ROUTES[n], "model_kind": KINDS[n], "agent": AGENTS[n]} for n in names}


def correction_task(pair: int) -> str:
    return f"fertilizer-{2 * pair}-aaaa"


def control_task(pair: int) -> str:
    return f"fertilizer-{2 * pair + 1}-aaaa"


def component(
    *,
    correct: bool = True,
    affected: bool = False,
    stale: bool = False,
    unnecessary: bool = False,
    unchanged: int = 1,
    extra: int = 0,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "correct": correct,
        "affected": affected,
        "stale": stale,
        "unnecessary": unnecessary,
        "unchanged_facts": unchanged,
        "preserved_facts": unchanged - (1 if unnecessary else 0),
        "stale_facts": 1 if stale else 0,
        "extra_facts": extra,
        "error": error,
    }


def components(arm: str, **overrides: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """All nine components correct (the oracle's), with per-artifact overrides applied.

    In the correction arm the artifacts of :data:`AFFECTED` are affected.
    """
    base = {
        name: component(affected=(arm == "correction" and name in AFFECTED)) for name in ARTIFACTS
    }
    for name, changes in overrides.items():
        base[name] = {**base[name], **changes}
    return base


def row(
    condition: str,
    task: str,
    attempt: int,
    reward: float | None,
    *,
    pair: int | None,
    arm: str | None,
    outcome: str | None = None,
    science: bool = True,
    comps: Mapping[str, Any] | None = None,
    metrics: Mapping[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """One ``results.jsonl`` row.  ``reward=None`` is an unresolved infrastructure failure."""
    valid = reward is not None
    meta: dict[str, Any] = {"category": "invalid-measurements", "dependency_depth": 3}
    if arm is not None:
        meta["correction_required"] = arm == "correction"
    if pair is not None:
        meta["matched_pair"] = f"fertilizer-{pair}"
    base: dict[str, Any] = {
        "experiment": "pairs-test",
        "task_id": task,
        "condition": condition,
        "attempt": attempt,
        "reward": reward,
        "valid": valid,
        "status": "VALID" if valid else "unresolved-infra",
        "final_failure": not valid,
        "outcome_class": "agent" if valid else "infra",
        "outcome_key": outcome or ("agent.verified" if valid else "infra.provider_outage"),
        "route": ROUTES.get(condition, "free"),
        "model_kind": KINDS.get(condition),
        "infra_failures": 0 if valid else 3,
        "trial_attempts": 1 if valid else 3,
        "task_metadata": meta,
        "role": arm,
        "agent_execution_s": 20.0,
        "duration_s": 60.0,
    }
    if valid and science:
        arm_name = arm or "control"
        success = reward is not None and reward >= 1.0
        base["science_file"] = "ok"
        base["science_problem"] = None
        base["science_metrics"] = dict(
            metrics
            if metrics is not None
            else {
                "correction_propagation_completeness": (
                    (1.0 if success else 0.0) if arm_name == "correction" else None
                ),
                "stale_artifact_rate": (
                    (0.0 if success else 1.0) if arm_name == "correction" else None
                ),
                "downstream_artifact_correctness": 1.0 if success else 0.0,
                "unnecessary_modification_rate": 0.0,
                "preservation_of_unaffected_information": 1.0,
                "preservation_of_unaffected_information_by_artifact": 1.0,
                "scientific_conclusion_correctness": 1.0 if success else 0.5,
                "end_to_end_workflow_consistency": True,
                "raw_data_integrity": True,
                "unnecessary_modified_artifacts": 0,
            }
        )
        base["science_components"] = (
            dict(comps) if comps is not None else components(arm_name) if success else None
        )
    elif valid:
        base["science_file"] = "not-applicable"
    else:
        base["science_file"] = "not-read"
    base.update(extra)
    return base


def pair_rows(
    condition: str,
    outcomes: Mapping[int, tuple[Sequence[float | None] | None, Sequence[float | None] | None]],
    **options: Any,
) -> list[dict[str, Any]]:
    """The attempts of one condition: ``outcomes[k] = (correction attempts, control attempts)``.

    An arm given as ``None`` is absent (a pair with one arm only).
    """
    rows: list[dict[str, Any]] = []
    for pair, (correction, control) in sorted(outcomes.items()):
        for arm, task, attempts in (
            ("correction", correction_task(pair), correction),
            ("control", control_task(pair), control),
        ):
            for attempt, reward in enumerate(attempts or ()):
                rows.append(row(condition, task, attempt, reward, pair=pair, arm=arm, **options))
    return rows


def all_pass(pairs: int, attempts: int = 3) -> dict[int, tuple[list[float], list[float]]]:
    return {k: ([1.0] * attempts, [1.0] * attempts) for k in range(pairs)}


def plan_units(
    rows: Sequence[Mapping[str, Any]], *, extra: Sequence[Mapping[str, Any]] = ()
) -> list[dict[str, Any]]:
    """A ``plan.json`` ``units`` list that has one unit per row, plus ``extra`` absent units."""
    units = [
        {
            "unit_id": f"u-{r['condition']}-{r['task_id']}-{r['attempt']}",
            "task_id": r["task_id"],
            "condition": r["condition"],
            "attempt": r["attempt"],
            "state": "done",
            "in_results": True,
            "final_failure": bool(r.get("final_failure")),
        }
        for r in rows
    ]
    units += [
        {
            "unit_id": e["unit_id"],
            "task_id": e["task_id"],
            "condition": e["condition"],
            "attempt": e["attempt"],
            "state": "pending",
            "in_results": False,
            "final_failure": False,
        }
        for e in extra
    ]
    return units
