"""``cb analyze --tier``: the analysis of one tier of a run (docs/PREREGISTRATION.md sections 5, 6, 13).

The preregistered claims of pilot-1 are per (cell, tier), while one condition runs the tasks of
both tiers.  ``--tier T`` keeps the rows, the planned units and the stops of the tasks whose task
metadata ``tier`` is ``T``.  The report of that subset must equal the report of a run that only
ever held those rows, and the subset must be recorded and printed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pairs_helpers import plan_units
from test_cli_pair_report import TEMPLATE, make_run, pair_run_rows, run

PAIRS = 12  # 6 pairs per tier: the size at which the claims can be evaluated


def tiered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pairs 0 to 5 are T1, pairs 6 to 11 are T2 (the tier is the task's metadata)."""
    for r in rows:
        pair = int(str(r["task_metadata"]["matched_pair"]).rsplit("-", 1)[1])
        r["task_metadata"]["tier"] = "T1" if pair < PAIRS // 2 else "T2"
    return rows


def of_tier(rows: list[dict[str, Any]], tier: str) -> list[dict[str, Any]]:
    return [r for r in rows if r["task_metadata"]["tier"] == tier]


def analyse(
    cli, tmp_path: Path, monkeypatch, name: str, rows: list[dict[str, Any]], *args: str
) -> tuple[Any, dict[str, Any]]:
    base = tmp_path / name
    base.mkdir()
    run_dir = make_run(base, monkeypatch, rows, plan=plan_units(rows))
    return run(cli, run_dir, base, *args)


def comparable(document: dict[str, Any]) -> dict[str, Any]:
    """The figures of a report, without what names the run or the file it was read from."""
    skip = {"generated_at", "run_dir", "results_file", "results_sha256", "subset"}
    return {k: v for k, v in document.items() if k not in skip}


def test_a_tier_is_analysed_exactly_as_a_run_that_held_only_its_rows(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = tiered(pair_run_rows(PAIRS))
    for tier in ("T1", "T2"):
        sub, doc_sub = analyse(cli, tmp_path, monkeypatch, f"all-{tier}", rows, "--tier", tier)
        alone, doc_alone = analyse(cli, tmp_path, monkeypatch, f"only-{tier}", of_tier(rows, tier))
        assert sub.exit_code == 0, sub.output
        assert alone.exit_code == 0, alone.output
        assert comparable(doc_sub) == comparable(doc_alone)
        assert doc_sub["n_records"] == len(of_tier(rows, tier))
        assert doc_sub["subset"] == {
            "tier": tier,
            "tasks": sorted({r["task_id"] for r in of_tier(rows, tier)}),
            "n_tasks": PAIRS,  # two arms of 6 pairs
            "tiers_in_run": ["T1", "T2"],
        }
        assert f"subset: tier {tier} only, {PAIRS} of the run's tasks" in sub.output
        assert "subset:" not in alone.output


def test_the_claims_of_a_tier_are_the_claims_of_that_tier_alone(
    cli, tmp_path: Path, monkeypatch
) -> None:
    rows = tiered(pair_run_rows(PAIRS))
    prereg = ("--prereg", str(TEMPLATE))
    _, doc_sub = analyse(cli, tmp_path, monkeypatch, "sub", rows, "--tier", "T1", *prereg)
    _, doc_alone = analyse(cli, tmp_path, monkeypatch, "alone", of_tier(rows, "T1"), *prereg)
    assert doc_sub["pair_report"]["claims"]["evaluated"] is True
    assert doc_sub["pair_report"]["claims"] == doc_alone["pair_report"]["claims"]
    assert doc_sub["pair_report"] == doc_alone["pair_report"]


def test_the_planned_units_of_the_other_tier_do_not_count(cli, tmp_path: Path, monkeypatch) -> None:
    rows = tiered(pair_run_rows(PAIRS))
    # one more planned unit, absent from the results, in a T2 task
    t2_task = of_tier(rows, "T2")[0]["task_id"]
    extra = [{"unit_id": "u-absent", "task_id": t2_task, "condition": "local-qwen", "attempt": 3}]
    base = tmp_path / "plan"
    base.mkdir()
    run_dir = make_run(base, monkeypatch, rows, plan=plan_units(rows, extra=extra))
    _, t1 = run(cli, run_dir, base, "--tier", "T1")
    _, t2 = run(cli, run_dir, base, "--tier", "T2")
    _, alone = analyse(cli, tmp_path, monkeypatch, "alone", of_tier(rows, "T1"))
    assert t1["infrastructure"] == alone["infrastructure"]
    assert t1["pair_report"] == alone["pair_report"]
    assert t2["pair_report"] != t1["pair_report"]  # the absent unit is T2's


def test_without_tier_the_document_has_no_subset(cli, tmp_path: Path, monkeypatch) -> None:
    rows = tiered(pair_run_rows(PAIRS))
    result, document = analyse(cli, tmp_path, monkeypatch, "pooled", rows)
    assert result.exit_code == 0, result.output
    assert "subset" not in document
    assert document["n_records"] == len(rows)


def test_a_tier_that_no_task_has_is_a_usage_error(cli, tmp_path: Path, monkeypatch) -> None:
    rows = tiered(pair_run_rows(PAIRS))
    result, document = analyse(cli, tmp_path, monkeypatch, "t3", rows, "--tier", "T3")
    assert result.exit_code == 2
    assert "no task of this run has that tier (tiers in the run: T1, T2)" in result.output
    assert document == {}


def test_a_task_without_a_tier_refuses_the_subset(cli, tmp_path: Path, monkeypatch) -> None:
    rows = tiered(pair_run_rows(PAIRS))
    lost = rows[0]["task_id"]
    for r in rows:
        if r["task_id"] == lost:
            del r["task_metadata"]["tier"]
    result, document = analyse(cli, tmp_path, monkeypatch, "lost", rows, "--tier", "T1")
    assert result.exit_code == 2
    assert f"record no tier ({lost})" in result.output
    assert document == {}


def test_two_tiers_for_one_task_refuse_the_subset(cli, tmp_path: Path, monkeypatch) -> None:
    rows = tiered(pair_run_rows(PAIRS))
    first = rows[0]
    twin = next(r for r in rows[1:] if r["task_id"] == first["task_id"])
    twin["task_metadata"] = {**twin["task_metadata"], "tier": "T2"}
    result, document = analyse(cli, tmp_path, monkeypatch, "twin", rows, "--tier", "T1")
    assert result.exit_code != 0
    assert "record two tiers" in result.output
    assert document == {}
