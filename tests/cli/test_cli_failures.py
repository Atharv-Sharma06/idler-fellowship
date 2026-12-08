"""The failure taxonomy (``cascadebench.cli.failures``): every class, and the priority order."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from typing import Any

import pytest
from pairs_helpers import AFFECTED, components, row

from cascadebench.cli.failures import (
    CLASSES,
    FAILURE_FORMAT,
    artifact_kind,
    classes_for,
    classify_failure,
    failure_taxonomy,
)


def failed(
    arm: str,
    *,
    outcome: str = "agent.verified",
    comps: dict[str, Any] | None = None,
    metrics: dict[str, Any] | None = None,
    science: str = "ok",
    attempt: int = 0,
    condition: str = "c",
    pair: int = 0,
    **extra: Any,
) -> dict[str, Any]:
    """A failed valid trial of ``arm`` with the given components (the oracle's if ``None``)."""
    out = row(
        condition,
        f"task-{arm}-{pair}",
        attempt,
        0.0,
        pair=pair,
        arm=arm,
        outcome=outcome,
        comps=comps if comps is not None else components(arm),
        metrics=metrics,
    )
    out["science_file"] = science
    if science != "ok":
        out["science_components"] = None
    out.update(extra)
    return out


def all_affected(**change: Any) -> dict[str, dict[str, Any]]:
    """Every affected artifact of a correction changed the same way."""
    return {name: dict(change) for name in AFFECTED}


NOP = components("correction", **all_affected(correct=False, stale=True))
FLAG_ONLY = components(
    "correction",
    **{n: {"correct": False, "stale": True} for n in AFFECTED if n != "data.csv"},
)
STALE_SUMMARY = components("correction", **{"summary.md": {"correct": False, "stale": True}})
WRONG = components("correction", **all_affected(correct=False, stale=False))
EDITED = components("correction", **{"analysis.py": {"correct": False, "unnecessary": True}})


def wrong(*names: str, **change: Any) -> dict[str, dict[str, Any]]:
    """A control whose listed artifacts are wrong."""
    return components(
        "control", **{n: {"correct": False, "unnecessary": True, **change} for n in names}
    )


#: One failing row for every class of the taxonomy, with the class it must get.
CASES: dict[str, Callable[[], dict[str, Any]]] = {
    "agent_timeout": lambda: failed("correction", outcome="agent.timeout", comps=NOP),
    "agent_limit_or_fault": lambda: failed(
        "control", outcome="agent.refusal", comps=wrong("data.csv")
    ),
    "unreadable_artifacts": lambda: failed(
        "correction",
        outcome="agent.artifact_collection",
        science="not-run",
        status="ARTIFACT_COLLECTION_FAILED",
    ),
    "no_scientific_record": lambda: failed("control", science="missing"),
    "raw_data_damaged": lambda: failed(
        "correction", comps=NOP, metrics={"raw_data_integrity": False}
    ),
    "malformed_artifact": lambda: failed(
        "control", comps=wrong("report.md", error="not a regular file")
    ),
    "no_change": lambda: failed("correction", comps=NOP),
    "derived_stale": lambda: failed("correction", comps=FLAG_ONLY),
    "partial_propagation": lambda: failed("correction", comps=STALE_SUMMARY),
    "wrong_correction": lambda: failed("correction", comps=WRONG),
    "unaffected_altered": lambda: failed("correction", comps=EDITED),
    "register_flags_changed": lambda: failed("control", comps=wrong("data.csv")),
    "static_artifact_changed": lambda: failed("control", comps=wrong("analysis.py")),
    "derived_artifact_changed": lambda: failed("control", comps=wrong("statistics.json")),
    "extra_content": lambda: failed("control", comps=wrong("report.md", extra_facts=1)),
    "bookkeeping_only": lambda: failed("control", comps=wrong("metadata.json")),
    "other": lambda: failed("control"),  # every component correct, yet reward 0
}


def test_the_cases_cover_every_class_of_the_taxonomy_exactly() -> None:
    assert set(CASES) == {c.id for c in CLASSES}
    assert len({c.id for c in CLASSES}) == len(CLASSES)
    assert {c.arm for c in CLASSES} == {"both", "correction", "control"}


@pytest.mark.parametrize("expected", list(CASES))
def test_each_class_is_assigned_to_its_case(expected: str) -> None:
    verdict = classify_failure(CASES[expected]())
    assert verdict.id == expected
    assert verdict.id in classes_for(verdict.arm)


def test_the_priority_order_is_the_order_of_the_class_list() -> None:
    ids = [c.id for c in CLASSES]
    assert ids[:6] == [
        "agent_timeout",
        "agent_limit_or_fault",
        "unreadable_artifacts",
        "no_scientific_record",
        "raw_data_damaged",
        "malformed_artifact",
    ]
    assert ids[-1] == "other"
    assert classes_for("correction") == (
        *ids[:6],
        "no_change",
        "derived_stale",
        "partial_propagation",
        "wrong_correction",
        "unaffected_altered",
        "other",
    )
    assert classes_for("control") == (
        *ids[:6],
        "register_flags_changed",
        "static_artifact_changed",
        "derived_artifact_changed",
        "extra_content",
        "bookkeeping_only",
        "other",
    )


def test_a_correction_trial_that_matches_every_rule_gets_the_first_and_lists_the_rest() -> None:
    comps = components(
        "correction",
        **{n: {"correct": False, "stale": True} for n in AFFECTED},
        **{"analysis.py": {"correct": False, "unnecessary": True}},
    )
    comps["report.md"] = {**comps["report.md"], "error": "rejected"}
    row_ = failed(
        "correction",
        outcome="agent.timeout",
        comps=comps,
        metrics={"raw_data_integrity": False},
    )
    verdict = classify_failure(row_)
    assert verdict.id == "agent_timeout"
    assert verdict.also == (
        "raw_data_damaged",
        "malformed_artifact",
        "no_change",
        "unaffected_altered",
    )
    # remove the highest rule one at a time: the class moves down the list in priority order
    row_["outcome_key"] = "agent.verified"
    assert classify_failure(row_).id == "raw_data_damaged"
    row_["science_metrics"] = {"raw_data_integrity": True}
    verdict = classify_failure(row_)
    assert verdict.id == "malformed_artifact" and verdict.also == (
        "no_change",
        "unaffected_altered",
    )
    row_["science_components"]["report.md"]["error"] = None
    verdict = classify_failure(row_)
    assert verdict.id == "no_change" and verdict.also == ("unaffected_altered",)
    row_["science_components"]["analysis.py"] = components("correction")["analysis.py"]
    verdict = classify_failure(row_)
    assert verdict.id == "no_change" and verdict.also == ()


def test_a_control_trial_that_matches_every_rule_gets_the_first_and_lists_the_rest() -> None:
    comps = wrong("data.csv", "analysis.py", "statistics.json", "report.md", "metadata.json")
    verdict = classify_failure(failed("control", comps=comps))
    assert verdict.id == "register_flags_changed"
    assert verdict.also == ("static_artifact_changed", "derived_artifact_changed", "extra_content")
    comps["data.csv"] = components("control")["data.csv"]
    assert classify_failure(failed("control", comps=comps)).id == "static_artifact_changed"
    comps["analysis.py"] = components("control")["analysis.py"]
    assert classify_failure(failed("control", comps=comps)).id == "derived_artifact_changed"
    comps["statistics.json"] = components("control")["statistics.json"]
    verdict = classify_failure(failed("control", comps=comps))
    assert verdict.id == "extra_content" and verdict.also == ()  # metadata.json is not alone
    comps["report.md"] = components("control")["report.md"]
    assert classify_failure(failed("control", comps=comps)).id == "bookkeeping_only"


def test_the_agent_run_classes_outrank_everything_and_each_other_in_order() -> None:
    both = failed(
        "control",
        outcome="agent.timeout",
        science="missing",
        trial_cap_exceeded=True,
        artifact_collection_failed=True,
    )
    assert classify_failure(both).id == "agent_timeout"
    both["outcome_key"] = "agent.exit_code"
    assert classify_failure(both).id == "agent_limit_or_fault"
    both["outcome_key"] = "agent.trial_cap"
    assert classify_failure(both).id == "agent_limit_or_fault"
    both["trial_cap_exceeded"] = False
    both["outcome_key"] = "agent.verified"
    assert classify_failure(both).id == "unreadable_artifacts"  # by the runner's flag alone
    both["artifact_collection_failed"] = False
    assert classify_failure(both).id == "no_scientific_record"


@pytest.mark.parametrize(
    "outcome",
    ["agent.context_overflow", "agent.refusal", "agent.exit_code", "agent.trial_cap"],
)
def test_every_agent_limit_row_is_one_class(outcome: str) -> None:
    assert classify_failure(failed("control", outcome=outcome)).id == "agent_limit_or_fault"


def test_a_late_exception_does_not_explain_a_failure_the_content_does() -> None:
    verdict = classify_failure(failed("correction", outcome="agent.late_exception", comps=NOP))
    assert verdict.id == "no_change"


def test_correction_propagation_classes_by_the_affected_artifacts() -> None:
    assert classify_failure(failed("correction", comps=NOP)).id == "no_change"
    assert classify_failure(failed("correction", comps=FLAG_ONLY)).id == "derived_stale"
    assert classify_failure(failed("correction", comps=STALE_SUMMARY)).id == "partial_propagation"
    assert classify_failure(failed("correction", comps=WRONG)).id == "wrong_correction"
    # some stale and some changed to a third value, none correct: still a wrong correction
    mixed = components(
        "correction",
        **{
            **{
                n: {"correct": False, "stale": True}
                for n in ("data.csv", "summary.md", "report.md", "metadata.json")
            },
            **{n: {"correct": False, "stale": False} for n in ("statistics.json", "figure.svg")},
        },
    )
    assert classify_failure(failed("correction", comps=mixed)).id == "wrong_correction"
    # the data is right, one derived file is stale and another is wrong: a partial propagation
    partial = components(
        "correction",
        **{
            "statistics.json": {"correct": False, "stale": True},
            "report.md": {"correct": False, "stale": False},
        },
    )
    assert classify_failure(failed("correction", comps=partial)).id == "partial_propagation"
    # an unaffected artifact is altered as well: the propagation class wins, the other is listed
    both = components(
        "correction",
        **{"summary.md": {"correct": False, "stale": True}},
        **{"protocol.md": {"correct": False, "unnecessary": True}},
    )
    verdict = classify_failure(failed("correction", comps=both))
    assert verdict.id == "partial_propagation" and verdict.also == ("unaffected_altered",)


def test_the_arm_is_read_from_the_components_when_the_row_has_no_role() -> None:
    r = failed("correction", comps=NOP)
    r["task_metadata"].pop("correction_required")
    r["role"] = None
    verdict = classify_failure(r)
    assert (verdict.arm, verdict.id) == ("correction", "no_change")
    r = failed("control", comps=wrong("metadata.json"))
    r["task_metadata"].pop("correction_required")
    r["role"] = None
    verdict = classify_failure(r)
    assert (verdict.arm, verdict.id) == ("control", "bookkeeping_only")
    bare = {"condition": "c", "task_id": "t", "attempt": 0, "valid": True, "reward": 0.0}
    verdict = classify_failure(bare)
    assert (verdict.arm, verdict.id) == ("unknown", "no_scientific_record")


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("data.csv", "register"),
        ("data/readings.csv", "register"),
        ("metadata.json", "bookkeeping"),
        ("analysis.py", "static"),
        ("analysis_growth.py", "static"),
        ("protocol.md", "static"),
        ("dependency_graph.json", "static"),
        ("config/analysis.toml", "static"),
        ("data/tray_map.csv", "static"),
        ("report.md", "text"),
        ("docs/summary.md", "text"),
        ("statistics.json", "derived"),
        ("figure.svg", "derived"),
        ("results/growth_table.csv", "derived"),
    ],
)
def test_artifact_kinds(name: str, kind: str) -> None:
    assert artifact_kind(name) == kind


# --------------------------------------------------------------------------- the report block


def trials() -> list[dict[str, Any]]:
    rows = []
    for attempt in range(25):  # 25 successes of one condition and arm
        rows.append(row("m", "task-correction-0", attempt, 1.0, pair=0, arm="correction"))
    rows += [failed("correction", condition="m", attempt=a, pair=1, comps=NOP) for a in range(3)]
    rows += [failed("correction", condition="m", attempt=5, pair=2, comps=WRONG)]
    rows += [
        failed("control", condition="m", attempt=a, pair=3, comps=wrong("metadata.json"))
        for a in range(2)
    ]
    rows += [row("m", "task-x", 0, None, pair=0, arm="control")]  # unresolved: never classified
    rows += [failed("control", condition="n", attempt=0, pair=4, outcome="agent.timeout")]
    return rows


def test_counts_and_ids_per_condition_arm_and_class() -> None:
    document = failure_taxonomy(trials(), seed=3)
    assert document["format"] == FAILURE_FORMAT
    assert [c["id"] for c in document["priority"]] == [c.id for c in CLASSES]
    m = document["by_condition"]["m"]
    correction = m["correction"]
    assert (correction["valid_trials"], correction["successes"], correction["failed"]) == (
        29,
        25,
        4,
    )
    assert correction["counts"]["no_change"] == 3 and correction["counts"]["wrong_correction"] == 1
    assert set(correction["counts"]) == set(classes_for("correction"))  # zeros are listed too
    assert correction["counts"]["agent_timeout"] == 0
    assert correction["trials"]["no_change"] == [f"m/task-correction-1/a{a}" for a in range(3)]
    assert "agent_timeout" not in correction["trials"]  # only classes that occur
    assert m["control"]["counts"]["bookkeeping_only"] == 2
    assert document["by_condition"]["n"]["control"]["counts"]["agent_timeout"] == 1
    # an unresolved infrastructure failure is not a failed trial: it is not classified
    assert all(
        "task-x" not in i for arm in m.values() for ids in arm["trials"].values() for i in ids
    )
    assert sum(arm["failed"] for arm in m.values()) == 6


def test_the_other_rules_that_held_are_listed_beside_the_trial() -> None:
    both = components(
        "correction",
        **{"summary.md": {"correct": False, "stale": True}},
        **{"protocol.md": {"correct": False, "unnecessary": True}},
    )
    document = failure_taxonomy([failed("correction", comps=both)])
    arm = document["by_condition"]["c"]["correction"]
    assert arm["also"] == {"c/task-correction-0/a0": ["unaffected_altered"]}


def test_the_integrity_sample_is_a_deterministic_tenth_of_the_successes() -> None:
    one = failure_taxonomy(trials(), seed=3)["by_condition"]["m"]["correction"]["integrity_sample"]
    two = failure_taxonomy(trials(), seed=3)["by_condition"]["m"]["correction"]["integrity_sample"]
    assert one == two and len(one) == math.ceil(0.10 * 25) == 3
    assert set(one) <= {f"m/task-correction-0/a{a}" for a in range(25)}
    other = failure_taxonomy(trials(), seed=4)["by_condition"]["m"]["correction"][
        "integrity_sample"
    ]
    assert len(other) == 3
    # one success still gets one reader; no success gets none
    single = failure_taxonomy([row("m", "t", 0, 1.0, pair=0, arm="correction")])
    assert len(single["by_condition"]["m"]["correction"]["integrity_sample"]) == 1
    nothing = failure_taxonomy([failed("control")])["by_condition"]["c"]["control"]
    assert nothing["integrity_sample"] == []


def test_the_taxonomy_is_json_safe_and_lists_ids_only() -> None:
    document = failure_taxonomy(trials())
    json.dumps(document, allow_nan=False)
    text = json.dumps(document["by_condition"])
    assert "reward" not in text and "science_components" not in text
    assert "stale_facts" not in text and "unchanged_facts" not in text
    for arms in document["by_condition"].values():
        for block in arms.values():
            for ids in [*block["trials"].values(), block["integrity_sample"]]:
                assert all(isinstance(i, str) and i.count("/") == 2 for i in ids)
