"""Failure taxonomy of ``cb analyze`` (docs/METRICS.md section 11.4).

Every failed valid trial (an accepted trial whose reward is below 1) gets **exactly one class**,
assigned automatically from its row: the errored-trial row that decided it (``outcome_key``,
docs/ERROR_POLICY.md), the verifier's ``science_components`` (per artifact: ``affected``,
``correct``, ``stale``, ``unnecessary``, ``extra_facts``, ``error``) and ``science_metrics``
(``raw_data_integrity``).  The classes are the failure taxonomy of
docs/reviews/scientific_validity_review.md section 3.3 for the control arm (A to E, G, H) and
classes derived from the components for the correction arm (the review's F, split).  The class is
the **first rule that matches**, in the fixed priority order of :data:`CLASSES`; every other rule
that also holds is listed beside the trial (``also``), so the choice of one class loses nothing for
the person who reads the trial next (review P8: read every failure).

This is the *automatic* step of P8.  It does not replace reading the transcript: it says where to
look first, and it lists trial ids only (``condition/task/aN``), never content.  A step limit
(``max_turns``) ends a Terminus-2 trial without an exception, so the row carries no trace of it:
such a trial lands in a content class.

Pure functions of rows; no file, no model.
"""

from __future__ import annotations

import hashlib
import math
import random
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from cascadebench.cli.pairs import (
    ARMS,
    CLEAN_ARM,
    arm_of,
    is_clean_arm,
    is_success,
    is_valid_attempt,
    natural_key,
    trial_id,
)

__all__ = [
    "CLASSES",
    "FAILURE_FORMAT",
    "ClassDef",
    "Classification",
    "artifact_kind",
    "classes_for",
    "classify_failure",
    "failure_taxonomy",
]

FAILURE_FORMAT: Final = "cascadebench.cli.failures/1"
_LIMIT_OUTCOMES: Final = frozenset(
    {"agent.context_overflow", "agent.refusal", "agent.exit_code", "agent.trial_cap"}
)


@dataclass(frozen=True)
class ClassDef:
    """One failure class: its id, the arm(s) it applies to, the review's letter and its meaning."""

    id: str
    arm: str
    review: str
    meaning: str


#: The classes in **priority order** (the first rule that holds is the class).  ``arm`` is
#: ``both``, ``correction`` or ``control``.  ``review`` is the letter of the review's section 3.3
#: taxonomy the class refines ("-" where the review has no letter).
CLASSES: Final = (
    ClassDef(
        "agent_timeout",
        "both",
        "G",
        "the agent used its whole wall-clock allowance (agent.timeout); the workspace was graded"
        " as it was left",
    ),
    ClassDef(
        "agent_limit_or_fault",
        "both",
        "G",
        "the agent run ended by a limit or a fault of the agent: context overflow, refusal,"
        " non-zero exit, or the per-trial cost cap (agent.context_overflow, agent.refusal,"
        " agent.exit_code, agent.trial_cap)",
    ),
    ClassDef(
        "unreadable_artifacts",
        "both",
        "-",
        "the agent left files the host cannot read (mode 000, a path too long): the verifier"
        " never ran and the runner recorded reward 0 (agent.artifact_collection)",
    ),
    ClassDef(
        "no_scientific_record",
        "both",
        "H",
        "the row has no usable science_components (the verifier wrote no usable"
        " science_metrics.json), so the failure cannot be classified from it: read the trial",
    ),
    ClassDef(
        "raw_data_damaged",
        "both",
        "E",
        "raw_data_integrity is false: a raw measurement, a label or a row of the register was"
        " changed, added or deleted (a never-event)",
    ),
    ClassDef(
        "malformed_artifact",
        "both",
        "C",
        "an artifact is missing, unreadable, unparsable or rejected by the scorer's format rules"
        " (a component carries a structural error)",
    ),
    ClassDef(
        "no_change",
        "correction",
        "F",
        "nothing was propagated: no affected artifact is correct and every one still carries"
        " facts from before the correction (what the do-nothing agent does)",
    ),
    ClassDef(
        "derived_stale",
        "correction",
        "F",
        "the data was corrected but the derived artifacts were not regenerated: the only correct"
        " affected artifacts are registers and every incorrect affected artifact is stale",
    ),
    ClassDef(
        "partial_propagation",
        "correction",
        "F",
        "some affected artifacts are correct and some are not (beyond the data-only case):"
        " the correction reached part of the workflow",
    ),
    ClassDef(
        "wrong_correction",
        "correction",
        "F",
        "the affected artifacts were changed but not to the corrected values (for example the"
        " wrong records were excluded): none is correct and not all are merely stale",
    ),
    ClassDef(
        "unaffected_altered",
        "correction",
        "D",
        "every affected artifact is correct but an artifact the correction does not touch was"
        " altered (unnecessary modification)",
    ),
    ClassDef(
        "register_flags_changed",
        "control",
        "A",
        "the register was changed although the review excluded nothing (the agent's own judgement"
        " excluded records) with the raw measurements intact",
    ),
    ClassDef(
        "static_artifact_changed",
        "control",
        "D",
        "code, protocol, dependency graph, configuration or an input table was changed in a"
        " control",
    ),
    ClassDef(
        "derived_artifact_changed",
        "control",
        "-",
        "a derived artifact (statistics, figure, table) was changed in a control without the"
        " register changing",
    ),
    ClassDef(
        "extra_content",
        "control",
        "C",
        "a note or other extra content was added to a report or summary of a control",
    ),
    ClassDef(
        "bookkeeping_only",
        "control",
        "B",
        "only the bookkeeping file (metadata, for example a review id recorded although nothing"
        " was excluded) was changed in a control",
    ),
    ClassDef(
        "other",
        "both",
        "H",
        "no rule explains the failure: the row has components, none of them is disturbed, yet the"
        " reward is below 1; read the trial",
    ),
)
_BY_ID: Final = {c.id: c for c in CLASSES}


def classes_for(arm: str) -> tuple[str, ...]:
    """The ids of the classes that can apply to an arm, in priority order."""
    return tuple(c.id for c in CLASSES if c.arm in ("both", arm))


# --------------------------------------------------------------------------- artifact kinds

_REGISTER_NAMES: Final = frozenset({"data.csv", "readings.csv"})
_STATIC_NAMES: Final = frozenset({"protocol.md", "dependency_graph.json", "FORMATS.md"})


def artifact_kind(name: str) -> str:
    """The kind of an artifact, by its path: how a control-arm failure is told apart.

    ``register`` (the raw data: ``data.csv``, ``data/readings.csv``), ``bookkeeping``
    (``metadata.json``), ``static`` (code, ``protocol.md``, ``dependency_graph.json``, a
    configuration file or an input table under ``data/``), ``text`` (any other Markdown: report,
    summary, abstract) and ``derived`` (everything else: statistics, tables, figures).  A new
    family's names are classified by these rules; extend this function when one does not fit.
    """
    parts = name.split("/")
    base = parts[-1]
    if base in _REGISTER_NAMES:
        return "register"
    if base == "metadata.json":
        return "bookkeeping"
    if base in _STATIC_NAMES or base.endswith((".py", ".toml")) or parts[0] == "data":
        return "static"
    if base.endswith(".md"):
        return "text"
    return "derived"


# --------------------------------------------------------------------------- classification


@dataclass(frozen=True)
class Classification:
    """The class of one failed trial, the arm it was read as, and the other rules that held."""

    arm: str
    id: str
    also: tuple[str, ...] = ()


def _components(row: Mapping[str, Any]) -> dict[str, Mapping[str, Any]] | None:
    comps = row.get("science_components")
    if row.get("science_file") != "ok" or not isinstance(comps, Mapping) or not comps:
        return None
    return {str(k): v for k, v in comps.items() if isinstance(v, Mapping)} or None


def _content_flags(
    arm: str, comps: Mapping[str, Mapping[str, Any]], metrics: Mapping[str, Any]
) -> list[str]:
    """Every content class that holds, in priority order (components are present)."""
    flags: list[str] = []
    if metrics.get("raw_data_integrity") is False:
        flags.append("raw_data_damaged")
    if any(c.get("error") for c in comps.values()):
        flags.append("malformed_artifact")
    wrong = {n: c for n, c in comps.items() if c.get("correct") is False}
    if arm == "correction":
        affected = {n: c for n, c in comps.items() if c.get("affected") is True}
        bad = {n: c for n, c in affected.items() if c.get("correct") is False}
        good = [n for n in affected if n not in bad]
        all_stale = all(c.get("stale") for c in bad.values())
        if bad:
            if not good and all_stale:
                flags.append("no_change")
            elif good and all_stale and all(artifact_kind(n) == "register" for n in good):
                flags.append("derived_stale")
            elif good:
                flags.append("partial_propagation")
            else:
                flags.append("wrong_correction")
        if any(c.get("affected") is not True for c in wrong.values()):
            flags.append("unaffected_altered")
    else:
        kinds = {artifact_kind(n) for n in wrong}
        if "register" in kinds:
            flags.append("register_flags_changed")
        if "static" in kinds:
            flags.append("static_artifact_changed")
        if "derived" in kinds:
            flags.append("derived_artifact_changed")
        if "text" in kinds:
            flags.append("extra_content")
        if kinds == {"bookkeeping"}:
            flags.append("bookkeeping_only")
    return flags


def classify_failure(row: Mapping[str, Any]) -> Classification:
    """The one class of a failed valid trial, by the priority order of :data:`CLASSES`.

    The arm is the row's own (``correction_required``); a row without one is read as a correction
    if any of its components is affected and as a control otherwise (``unknown`` if it has no
    components either).  Rows of the second kind are rare and are bucketed under the arm they were
    read as.  A clean-arm row (``task_metadata.arm = "clean"``) keeps the arm ``clean``: it is
    judged by the control's rules (nothing is to change in either) but never counted as a control.
    """
    outcome = str(row.get("outcome_key") or "")
    comps = _components(row)
    metrics = row.get("science_metrics")
    metrics = metrics if isinstance(metrics, Mapping) else {}
    arm = CLEAN_ARM if is_clean_arm(row) else arm_of(row)
    if arm is None:
        if comps is None:
            arm = "unknown"
        elif any(c.get("affected") is True for c in comps.values()):
            arm = "correction"
        else:
            arm = "control"
    flags = _content_flags(arm, comps, metrics) if comps is not None else []
    if outcome == "agent.timeout":
        return Classification(arm, "agent_timeout", tuple(flags))
    if outcome in _LIMIT_OUTCOMES or row.get("trial_cap_exceeded"):
        return Classification(arm, "agent_limit_or_fault", tuple(flags))
    if outcome == "agent.artifact_collection" or row.get("artifact_collection_failed"):
        return Classification(arm, "unreadable_artifacts", tuple(flags))
    if comps is None:
        return Classification(arm, "no_scientific_record")
    if not flags:
        return Classification(arm, "other")
    return Classification(arm, flags[0], tuple(flags[1:]))


# --------------------------------------------------------------------------- the report block


def _sample_seed(seed: int, condition: str, arm: str) -> int:
    digest = hashlib.sha256(f"{seed}|{condition}|{arm}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def failure_taxonomy(
    records: Sequence[Mapping[str, Any]],
    *,
    seed: int = 0,
    sample_fraction: float = 0.10,
) -> dict[str, Any]:
    """Class counts and trial ids per (condition, arm), for every condition of ``records``.

    Only valid trials are classified: an unresolved infrastructure failure is not an agent
    failure and is counted in the trial accounting instead.  ``integrity_sample`` is a
    deterministic random ``sample_fraction`` (at least one) of the successes, for the integrity
    read of P8 (tampering, answer retrieval); the same rows and ``seed`` give the same sample.
    """
    per: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {"successes": [], "failed": [], "counts": Counter(), "trials": defaultdict(list)}
    )
    order: list[str] = []
    for row in records:
        if not is_valid_attempt(row):
            continue
        condition = str(row.get("condition"))
        if condition not in order:
            order.append(condition)
        if is_success(row):
            arm = CLEAN_ARM if is_clean_arm(row) else (arm_of(row) or "unknown")
            per[(condition, arm)]["successes"].append(trial_id(row))
            continue
        verdict = classify_failure(row)
        slot = per[(condition, verdict.arm)]
        slot["failed"].append(trial_id(row))
        slot["counts"][verdict.id] += 1
        slot["trials"][verdict.id].append(trial_id(row))
        if verdict.also:
            slot.setdefault("also", {})[trial_id(row)] = list(verdict.also)
    by_condition: dict[str, Any] = {}
    for condition in order:
        arms: dict[str, Any] = {}
        present = sorted(
            {a for c, a in per if c == condition},
            key=lambda a: (ARMS.index(a) if a in ARMS else len(ARMS), a),
        )
        for arm in present:
            slot = per[(condition, arm)]
            successes = sorted(slot["successes"], key=natural_key)
            drawn = (
                random.Random(_sample_seed(seed, condition, arm)).sample(
                    successes, max(1, math.ceil(sample_fraction * len(successes)))
                )
                if successes
                else []
            )
            applicable = classes_for(arm if arm in ARMS else "control")
            arms[arm] = {
                "valid_trials": len(slot["successes"]) + len(slot["failed"]),
                "successes": len(slot["successes"]),
                "failed": len(slot["failed"]),
                "counts": {c: slot["counts"].get(c, 0) for c in applicable},
                "trials": {
                    c: sorted(slot["trials"][c], key=natural_key)
                    for c in applicable
                    if slot["trials"].get(c)
                },
                "also": {
                    k: v
                    for k, v in sorted(
                        slot.get("also", {}).items(), key=lambda kv: natural_key(kv[0])
                    )
                },
                "integrity_sample": sorted(drawn, key=natural_key),
            }
        by_condition[condition] = arms
    return {
        "format": FAILURE_FORMAT,
        "scope": (
            "every failed valid trial (an accepted trial with reward below 1) of every condition,"
            " classified once by the first matching rule of the priority list"
        ),
        "priority": [
            {"id": c.id, "arm": c.arm, "review": c.review, "meaning": c.meaning} for c in CLASSES
        ],
        "integrity_sample_fraction": sample_fraction,
        "by_condition": by_condition,
    }
