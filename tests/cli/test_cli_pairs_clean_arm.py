"""The clean arm in the pair-level analysis (docs/DECISIONS.md R-2, docs/METRICS.md section 11).

A clean-arm task (``task_metadata.arm = "clean"``) shares its ``matched_pair`` with the correction
and the control task, and records ``correction_required = false`` (the runner's ``role`` says
``control``).  Before R-2 it was read as a second control: the whole pair became "malformed" and
dropped out.  Now it never enters a pair, every section of the report equals the report of the
same rows without it, and it gets a descriptive block of its own.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pairs_helpers import all_pass, condition_info, pair_rows, plan_units, row
from test_cli_pair_report import TEMPLATE, make_run, pair_run_rows, run

from cascadebench.cli.metrics import aggregate_science
from cascadebench.cli.pairrender import render_pair_report
from cascadebench.cli.pairreport import SECTIONS, build_pair_report
from cascadebench.cli.pairs import CLEAN_READING, arm_of, find_pairs, is_clean_arm


def clean_task(pair: int) -> str:
    return f"fertilizer-clean-{pair}-aaaa"


def clean_rows(condition: str, outcomes: dict[int, list[float | None]]) -> list[dict[str, Any]]:
    """The clean-arm attempts of one condition, shaped as the runner writes them."""
    rows = []
    for pair, attempts in sorted(outcomes.items()):
        for attempt, reward in enumerate(attempts):
            r = row(condition, clean_task(pair), attempt, reward, pair=pair, arm="control")
            r["task_metadata"]["arm"] = "clean"  # correction_required stays false, role control
            rows.append(r)
    return rows


def with_clean(rows: list[dict[str, Any]], pairs: int = 6) -> list[dict[str, Any]]:
    """``rows`` plus a clean arm for oracle (all pass), nop and local-qwen (mixed outcomes)."""
    mixed = {k: [1.0, 0.0, None] if k == 0 else [1.0, 1.0, 1.0] for k in range(pairs)}
    return (
        rows
        + clean_rows("oracle", {k: [1.0] * 3 for k in range(pairs)})
        + clean_rows("nop", {k: [1.0] * 3 for k in range(pairs)})
        + clean_rows("local-qwen", mixed)
    )


def without(report: dict[str, Any], key: str = "clean_arm") -> dict[str, Any]:
    return {k: v for k, v in report.items() if k != key}


# --------------------------------------------------------------------------- structure


def test_a_clean_arm_row_has_no_arm_in_a_pair() -> None:
    (clean,) = clean_rows("oracle", {0: [1.0]})
    assert is_clean_arm(clean) and arm_of(clean) is None
    plain = row("oracle", "t", 0, 1.0, pair=0, arm="control")
    assert not is_clean_arm(plain) and arm_of(plain) == "control"


def test_the_clean_arm_never_turns_a_pair_into_a_malformed_one() -> None:
    rows = pair_rows("oracle", all_pass(2)) + clean_rows("oracle", {0: [1.0], 1: [1.0]})
    structure = find_pairs(rows)
    assert structure.problems == []
    assert set(structure.pairs) == {"fertilizer-0", "fertilizer-1"}
    assert all(set(arms) == {"correction", "control"} for arms in structure.pairs.values())
    assert structure.clean == (clean_task(0), clean_task(1))
    assert not set(structure.clean) & (set(structure.unpaired) | set(structure.excluded))
    plain = find_pairs(pair_rows("oracle", all_pass(2)))
    assert (structure.tasks, structure.pairs) == (plain.tasks, plain.pairs)


def test_a_task_that_is_clean_in_some_rows_only_is_a_conflict() -> None:
    rows = pair_rows("oracle", all_pass(1))
    odd = row("nop", rows[0]["task_id"], 0, 1.0, pair=0, arm="correction")
    odd["task_metadata"]["arm"] = "clean"
    structure = find_pairs([*rows, odd])
    assert [p["kind"] for p in structure.problems] == ["conflicting-metadata"]
    assert rows[0]["task_id"] in structure.excluded and structure.clean == ()


# --------------------------------------------------------------------------- the report


def report_of(rows: list[dict[str, Any]], **options: Any) -> dict[str, Any]:
    names = ("oracle", "nop", "local-qwen")
    paired = [r for r in rows if not is_clean_arm(r)]
    _, report = build_pair_report(
        rows,
        conditions=condition_info(*names),
        attempts_planned=3,
        plan_units=plan_units(rows),
        unit_stops={},
        prereg=None,
        min_valid_attempts=None,
        confidence=0.95,
        seed=7,
        science=aggregate_science(paired, condition_info(*names)),
        **options,
    )
    assert report is not None
    return report


def test_every_section_with_three_arms_equals_the_section_without_the_clean_rows() -> None:
    base = pair_run_rows()
    three = report_of(with_clean(base))
    two = report_of(base)
    assert tuple(three["sections"]) == SECTIONS and SECTIONS[-1] == "clean_arm"
    assert two["clean_arm"] is None
    assert without(three) == without(two)


def test_the_clean_block_counts_per_condition_and_infers_nothing() -> None:
    block = report_of(with_clean(pair_run_rows()))["clean_arm"]
    assert block["reading"] == CLEAN_READING
    assert block["tasks"] == [clean_task(k) for k in range(6)]
    local = block["by_condition"]["local-qwen"]
    assert local == {
        "route": "local",
        "model_kind": "local",
        "instances": 6,
        "pairs": 6,
        "attempts": 18,
        "valid_attempts": 17,
        "passes": 16,
        "valid_failures": 1,
        "not_valid": 1,
    }
    assert list(block["by_condition"]) == ["oracle", "nop", "local-qwen"]
    # counts only: nothing that looks like an estimate, an interval or a test
    forbidden = {"mean", "lo", "hi", "p", "p_value", "n_eff", "interval"}
    assert not forbidden & {k for entry in block["by_condition"].values() for k in entry}


def test_the_rendered_report_adds_one_labelled_section_and_changes_nothing_else() -> None:
    base = pair_run_rows()
    three, two = report_of(with_clean(base)), report_of(base)
    block = {"status": "exploratory"}
    text3, text2 = render_pair_report(block, three), render_pair_report(block, two)
    head, sep, tail = text3.partition("\n[14] clean arm (DESCRIPTIVE ONLY")
    assert sep and head == text2
    assert "[14]" not in text2
    assert "local-qwen" in tail and CLEAN_READING in tail


# --------------------------------------------------------------------------- cb analyze


def analyse(
    cli, tmp_path: Path, monkeypatch, name: str, rows: list[dict[str, Any]], *args: str
) -> tuple[Any, dict[str, Any]]:
    """``cb analyze`` on a fresh run directory holding ``rows`` (and a plan with one unit each)."""
    base = tmp_path / name
    base.mkdir()
    run_dir = make_run(base, monkeypatch, rows, plan=plan_units(rows))
    return run(cli, run_dir, base, *args)


def test_cb_analyze_keeps_the_pair_report_of_a_three_arm_run_equal_to_the_two_arm_one(
    cli, tmp_path: Path, monkeypatch
) -> None:
    base = pair_run_rows()
    result2, doc2 = analyse(cli, tmp_path, monkeypatch, "two", base)
    result3, doc3 = analyse(cli, tmp_path, monkeypatch, "three", with_clean(base))
    assert result2.exit_code == 0 and result3.exit_code == 0, result3.output
    assert without(doc3["pair_report"]) == without(doc2["pair_report"])
    assert doc3["pair_report"]["clean_arm"]["by_condition"]["local-qwen"]["passes"] == 16
    # the scientific diagnostics keep the clean arm apart from the control role
    for name in ("oracle", "local-qwen"):
        roles3 = doc3["science"]["by_condition"][name]["roles"]
        roles2 = doc2["science"]["by_condition"][name]["roles"]
        assert roles3["control"] == roles2["control"] and "clean" in roles3
    pair_text3 = result3.output[result3.output.index("PAIR-LEVEL REPORT") :]
    pair_text2 = result2.output[result2.output.index("PAIR-LEVEL REPORT") :]
    assert "[14] clean arm (DESCRIPTIVE ONLY" in pair_text3
    assert pair_text3.split("\n[14] clean arm")[0] == pair_text2.split("\nwrote ")[0].rstrip("\n")


def test_cb_analyze_with_a_preregistration_evaluates_the_same_claims_with_the_clean_arm(
    cli, tmp_path: Path, monkeypatch
) -> None:
    base = pair_run_rows()
    prereg = ("--prereg", str(TEMPLATE))
    _, doc2 = analyse(cli, tmp_path, monkeypatch, "two", base, *prereg)
    _, doc3 = analyse(cli, tmp_path, monkeypatch, "three", with_clean(base), *prereg)
    assert doc2["pair_report"]["claims"]["evaluated"] is True
    assert doc3["pair_report"]["claims"] == doc2["pair_report"]["claims"]
    assert without(doc3["pair_report"]) == without(doc2["pair_report"])


# --------------------------------------------------------------------------- review M4-10


def test_the_standalone_taxonomy_keeps_clean_trials_out_of_the_controls() -> None:
    from cascadebench.cli.failures import classify_failure, failure_taxonomy

    clean = clean_rows("local-qwen", {0: [0.0, 1.0]})
    clean[0]["science_components"] = {"README.md": {"affected": False, "correct": False}}
    assert classify_failure(clean[0]).arm == "clean"
    taxonomy = failure_taxonomy(clean + pair_rows("local-qwen", all_pass(1)))
    arms = taxonomy["by_condition"]["local-qwen"]
    assert arms["clean"]["failed"] == 1 and arms["clean"]["successes"] == 1
    assert arms["control"]["failed"] == 0 and arms["control"]["successes"] == 3


def test_the_runner_row_role_of_a_clean_task_is_clean() -> None:
    from cascadebench.runner.science import task_role

    assert task_role({"arm": "clean", "correction_required": False}) == "clean"
    assert task_role({"arm": "control", "correction_required": False}) == "control"
    assert task_role({"correction_required": True}) == "correction"
    assert task_role({}) is None
