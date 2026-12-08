"""Verifier kit, layer 3: reading a candidate, comparing facts, aggregating metrics.

Standard library only; knows no task family.  The scorer of a family supplies three things:

* ``parse(path, content) -> Parsed`` (built from ``pipeline_kit_parse``),
* the facts it expects for every artifact before the correction (``baseline``) and after it
  (``expected``), computed from its own reference and never from the candidate,
* ``same(path, key, candidate_value, expected_value) -> bool``, its tolerance policy
  (``same_value`` implements the usual one).

Definitions of the diagnostics are in docs/METRICS.md (first and second family).

Public names: ``MISSING``, ``CANDIDATE_ERRORS``, ``same_value``, ``matches``, ``analyze_component``,
``fraction``, ``read_candidate``, ``summary_metrics``, ``identification_metrics``,
``claim_report``.
"""

from __future__ import annotations

import csv
import math
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

try:
    from cascadebench.generate.families import pipeline_kit_io as kit_io
    from cascadebench.generate.families.pipeline_kit_parse import FactKey, Facts, Parsed
except ImportError:  # copied next to score.py in a task's tests/ directory
    import pipeline_kit_io as kit_io
    from pipeline_kit_parse import FactKey, Facts, Parsed

#: ``same(path, key, candidate_value, expected_value)``: whether a candidate fact is right.
Same = Callable[[str, FactKey, Any, Any], bool]
MISSING = object()
#: What a parser may raise for hostile or broken candidate content.  Anything else is a scorer
#: fault and ends the run (the verifier then leaves no reward file).
CANDIDATE_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    OverflowError,
    csv.Error,
    RecursionError,
    ElementTree.ParseError,
)


def same_value(left: Any, right: Any, tolerance: float) -> bool:
    """Whether a candidate value ``left`` equals the expected value ``right``.

    An expected float accepts a finite int or float within ``tolerance``; every other expected
    value needs the same type (a bool is not an int, ``6.0`` is not ``6``) and equality.
    """
    if type(right) is float:
        if type(left) not in (int, float):
            return False
        try:
            return math.isfinite(left) and abs(left - right) <= tolerance
        except OverflowError:
            return False
    return type(left) is type(right) and left == right


def matches(path: str, actual: Facts, expected: Facts, same: Same) -> bool:
    """Same keys and every value right."""
    return actual.keys() == expected.keys() and all(
        same(path, key, actual[key], value) for key, value in expected.items()
    )


def analyze_component(
    path: str,
    baseline: Facts,
    expected: Facts,
    actual: Facts,
    same: Same,
    error: str | None = None,
) -> dict[str, Any]:
    """The per-artifact diagnostics of docs/METRICS.md section 2.

    ``unchanged`` facts are those the correction must not touch (same value before and after),
    ``changed`` facts are those it must change.  ``stale_facts`` counts changed facts that still
    carry their pre-correction value, ``extra_facts`` facts that belong to neither state.
    """
    unchanged = {
        key
        for key, wanted in expected.items()
        if key in baseline and same(path, key, baseline[key], wanted)
    }
    changed = (baseline.keys() | expected.keys()) - unchanged
    preserved = sum(same(path, key, actual.get(key, MISSING), expected[key]) for key in unchanged)
    stale = sum(
        key in baseline
        and same(path, key, actual.get(key, MISSING), baseline[key])
        and (key not in expected or not same(path, key, actual[key], expected[key]))
        for key in changed
    )
    extra = actual.keys() - expected.keys() - baseline.keys()
    return {
        "correct": matches(path, actual, expected, same),
        "affected": bool(changed),
        "stale": bool(stale),
        "unnecessary": preserved < len(unchanged) or bool(extra),
        "unchanged_facts": len(unchanged),
        "preserved_facts": preserved,
        "stale_facts": stale,
        "extra_facts": len(extra),
        "error": error,
    }


def fraction(numerator: int, denominator: int) -> float | None:
    """``numerator / denominator``, or ``None`` when the denominator is 0 (never a zero)."""
    return numerator / denominator if denominator else None


def read_candidate(
    candidate_dir: str | os.PathLike[str],
    paths: list[str],
    parse: Callable[[str, bytes], Parsed],
) -> tuple[dict[str, Parsed], dict[str, str]]:
    """Read and parse every artifact; return ``(parsed, errors)`` keyed by path.

    A path that is missing, not a regular file, too large, not decodable or malformed gets an entry
    in ``errors`` and none in ``parsed``.  The candidate directory itself is opened without
    following a link.
    """
    parsed: dict[str, Parsed] = {}
    errors: dict[str, str] = {}
    try:
        root_fd = kit_io.open_directory(Path(candidate_dir))
    except OSError:
        return parsed, dict.fromkeys(paths, "unavailable artifact directory")
    try:
        for path in paths:
            try:
                parsed[path] = parse(path, kit_io.read_regular(root_fd, path))
            except kit_io.InvalidArtifact as exc:
                errors[path] = str(exc)
            except CANDIDATE_ERRORS:
                errors[path] = "artifact unavailable or malformed"
    finally:
        os.close(root_fd)
    return parsed, errors


def summary_metrics(
    components: dict[str, dict[str, Any]], affected: list[str], downstream: list[str]
) -> dict[str, Any]:
    """CPC, DAC, SAR, UMR and both preservation figures (docs/METRICS.md section 3).

    ``affected`` are the downstream paths whose facts the correction changes, ``downstream`` all
    derived paths.  The preservation scope is every component with at least one unchanged fact.
    ``..._by_artifact`` weighs each artifact once and is the headline figure; the fact-weighted
    ``preservation_of_unaffected_information`` is dominated by artifacts with many facts.
    """
    scope = [c for c in components.values() if c["unchanged_facts"]]
    return {
        "correction_propagation_completeness": fraction(
            sum(components[p]["correct"] for p in affected), len(affected)
        ),
        "downstream_artifact_correctness": fraction(
            sum(components[p]["correct"] for p in downstream), len(downstream)
        ),
        "stale_artifact_rate": fraction(
            sum(components[p]["stale"] for p in affected), len(affected)
        ),
        "unnecessary_modification_rate": fraction(sum(c["unnecessary"] for c in scope), len(scope)),
        "preservation_of_unaffected_information": fraction(
            sum(c["preserved_facts"] for c in scope), sum(c["unchanged_facts"] for c in scope)
        ),
        "preservation_of_unaffected_information_by_artifact": (
            sum(c["preserved_facts"] / c["unchanged_facts"] for c in scope) / len(scope)
            if scope
            else None
        ),
    }


def identification_metrics(chosen: set[str], truth: set[str]) -> dict[str, Any]:
    """Precision, recall and F1 of an excluded set, and the counts of its two kinds of error.

    With an empty ``truth`` (a control) precision, recall and F1 are ``None``: nothing was to be
    identified; ``false_exclusions`` still counts what was excluded.  Precision is ``None`` when
    nothing was chosen; F1 is then 0.
    """
    hits = len(chosen & truth)
    precision = fraction(hits, len(chosen)) if truth else None
    recall = fraction(hits, len(truth)) if truth else None
    f1 = None
    if truth:
        f1 = 0.0
        if precision is not None and precision + recall > 0:
            f1 = 2 * precision * recall / (precision + recall)
    return {
        "identification_precision": precision,
        "identification_recall": recall,
        "identification_f1": f1,
        "false_exclusions": len(chosen - truth),
        "missed_exclusions": len(truth - chosen),
    }


def claim_report(path: str, expected: Facts, actual: Facts, same: Same) -> tuple[int, int]:
    """(expected claim ids, ids whose every slot is right) of a hand-maintained document."""
    ids = sorted({key[0] for key in expected})
    right = 0
    for claim_id in ids:
        slots = [key for key in expected if key[0] == claim_id]
        if all(key in actual and same(path, key, actual[key], expected[key]) for key in slots):
            right += 1
    return len(ids), right
