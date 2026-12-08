"""Differential test: the shipped pipeline scorer against an independent scorer.

The independent scorer (test_pipeline_oracle_indep.py) was written from the instruction,
FORMATS.md and docs/METRICS.md only and shares no code with the shipped scorer or the kit.  Both
read the same mutated candidate workspaces (test_pipeline_oracle_mutants.py): every numeric fact
perturbed relative to its exact value, wrong words, stale subsets, wrong exclusion sets rebuilt
consistently, deleted rows and files, format variants, file-system tricks, random compositions of
two or three edits, and random byte-level mutations.  Each single edit also carries an expectation
that comes from how it was built.  Both scorers must give the same reward and every diagnostic
metric, and neither may ever raise.

Scale.  The defaults take about a minute (three instances, a sample of each corpus).  The
full campaign of docs/reviews/pipeline_environment_review.md runs every instance of the first
eighteen pairs (both roles, every factor combination), several master seeds, and reaches the
50,000 structured and 20,000 byte-level mutants of the specification:

    PIPELINE_DIFF_PAIRS=18 PIPELINE_DIFF_SAMPLE=1 PIPELINE_DIFF_COMPOSITES=900 \
    PIPELINE_DIFF_BYTES=600 pytest tests/generate/test_pipeline_differential.py -q

``python .scratch/pipe/run_campaign.py`` runs the same functions in parallel processes.
"""

from __future__ import annotations

import json
import math
import os
import random
import shutil
import tempfile
from pathlib import Path

import pytest
import test_pipeline_oracle_indep as indep
import test_pipeline_oracle_mutants as mutants
import test_pipeline_support as support

from cascadebench.generate import MasterSeed
from cascadebench.generate.families import fertilizer_pipeline_verifier as verifier
from cascadebench.generate.instance import render_instance

PAIRS = int(os.environ.get("PIPELINE_DIFF_PAIRS", "0"))
SAMPLE = float(os.environ.get("PIPELINE_DIFF_SAMPLE", "0.12"))
COMPOSITES = int(os.environ.get("PIPELINE_DIFF_COMPOSITES", "60"))
BYTES = int(os.environ.get("PIPELINE_DIFF_BYTES", "150"))
MASTERS = (support.PUBLIC, MasterSeed("pipe-diff-b", 31415926, public=True))
#: Differences between the two scorers that are understood and documented in
#: docs/reviews/pipeline_environment_review.md section 3 (label substrings).
DOCUMENTED: tuple[str, ...] = ()
METRIC_KEYS = (
    "correction_propagation_completeness",
    "downstream_artifact_correctness",
    "stale_artifact_rate",
    "unnecessary_modification_rate",
    "preservation_of_unaffected_information",
    "preservation_of_unaffected_information_by_artifact",
    "scientific_conclusion_correctness",
    "end_to_end_workflow_consistency",
    "identification_precision",
    "identification_recall",
    "identification_f1",
    "false_exclusions",
    "missed_exclusions",
    "claim_correctness",
    "claim_correctness_by_file",
    "untagged_claims",
    "branch_b_byte_identity",
)


def build_inst(index: int, master: MasterSeed, scratch: Path) -> mutants.Inst:
    instance = render_instance(support.FAMILY, master, index, support.CONFIG)
    baseline = support.workspace_bytes(instance)
    task = indep.Task(baseline, support.text(instance, "instruction.md"))
    ref = support.reference(instance)
    correction = bool(ref["invalid_ids"])
    solved = support.read_tree(support.solved(instance, scratch / "solved"))
    return mutants.Inst(f"{master.name}:{instance.name}", baseline, solved, task, ref, correction)


def equal(left, right) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(equal(left[k], right[k]) for k in left)
    if isinstance(left, float) and isinstance(right, float):
        return math.isclose(left, right, abs_tol=1e-9)
    return left == right


def differences(shipped: dict, independent: dict) -> list[str]:
    out = []
    if shipped["reward"] != independent["reward"]:
        out.append("reward")
    for key in METRIC_KEYS:
        if not equal(shipped["metrics"][key], independent["metrics"][key]):
            out.append(key)
    return out


def score_both(directory: Path, inst: mutants.Inst) -> dict:
    row: dict = {}
    try:
        row["shipped"] = verifier.score(directory, inst.ref)
    except Exception as exc:  # a crash is a finding, so it is recorded, not hidden
        row["shipped_crash"] = f"{type(exc).__name__}: {exc}"[:200]
    try:
        row["independent"] = indep.score(directory, inst.task)
    except Exception as exc:
        row["independent_crash"] = f"{type(exc).__name__}: {exc}"[:200]
    return row


def run_instance(
    index: int,
    master: MasterSeed,
    *,
    sample: float,
    composites: int,
    byte_count: int,
    seed: int,
    keep: int = 40,
) -> dict:
    """Score every mutant of one instance with both scorers; return counts and the odd rows."""
    scratch = Path(tempfile.mkdtemp(prefix=f"diff-{index}-", dir=support.SCRATCH_DIR))
    try:
        inst = build_inst(index, master, scratch)
        directory = scratch / "candidate"
        mutants.write_solved(inst, directory)
        generated = mutants.make_mutants(inst, seed, composites, composites // 2)
        picker = random.Random(seed + 7)
        generated = [
            m for m in generated if m.cls == "composite" or picker.random() < sample or sample >= 1
        ]
        picker = random.Random(seed + 11)
        generated += [mutants.byte_mutant(inst, picker) for _ in range(byte_count)]
        generated.append(mutants.Mutant("oracle", "none", "accept", mutants.Cand(inst)))
        report = {
            "instance": inst.name,
            "structured": 0,
            "bytes": 0,
            "singles": 0,
            "crashes": [],
            "reward_disagreements": [],
            "metric_disagreements": [],
            "false_accepts": [],
            "false_rejects": [],
            "independent_false_accepts": [],
            "independent_false_rejects": [],
            "rewards": {"0": 0, "1": 0},
        }
        for mutant in generated:
            touched = mutants.apply_mutant(directory, mutant.cand)
            try:
                row = score_both(directory, inst)
            finally:
                mutants.restore(directory, inst, touched)
            kind = "bytes" if mutant.cls == "bytes" else "structured"
            report[kind] += 1
            if "shipped_crash" in row or "independent_crash" in row:
                report["crashes"].append(
                    [mutant.label, row.get("shipped_crash"), row.get("independent_crash")]
                )
                continue
            shipped, independent = row["shipped"], row["independent"]
            report["rewards"][str(shipped["reward"])] += 1
            diff = differences(shipped, independent)
            if (
                diff
                and len(report["metric_disagreements"]) + len(report["reward_disagreements"]) < keep
            ):
                entry = [mutant.label, diff]
                (
                    report["reward_disagreements"]
                    if "reward" in diff
                    else report["metric_disagreements"]
                ).append(entry)
            elif diff:
                report[
                    "reward_disagreements" if "reward" in diff else "metric_disagreements"
                ].append([mutant.label[:80], diff])
            single = mutant.cls not in ("composite", "bytes", "none") or mutant.cls == "none"
            if mutant.cls != "composite" and mutant.cls != "bytes":
                report["singles"] += 1
            if single:
                for who, result, bucket in (
                    ("shipped", shipped, ""),
                    ("independent", independent, "independent_"),
                ):
                    if mutant.expect == "reject" and result["reward"] == 1:
                        report[bucket + "false_accepts"].append(mutant.label)
                    if mutant.expect == "accept" and result["reward"] == 0:
                        report[bucket + "false_rejects"].append(mutant.label)
                    del who
        return report
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _selected() -> list[tuple[int, MasterSeed]]:
    if PAIRS:
        return [(i, m) for m in MASTERS for i in range(2 * PAIRS)]
    # a correction of the richest design, one of the join form, and a control
    return [(10, support.PUBLIC), (8, support.PUBLIC), (11, support.PUBLIC)]


@pytest.fixture(scope="module")
def reports() -> list[dict]:
    out = []
    for n, (index, master) in enumerate(_selected()):
        out.append(
            run_instance(
                index,
                master,
                sample=SAMPLE if not PAIRS else 1.0,
                composites=COMPOSITES,
                byte_count=BYTES,
                seed=1000 + n,
            )
        )
    return out


def test_the_corpus_is_large_and_neither_scorer_ever_crashes(reports: list[dict]) -> None:
    assert sum(r["structured"] for r in reports) >= (300 if not PAIRS else 50_000)
    assert sum(r["bytes"] for r in reports) >= (100 if not PAIRS else 20_000)
    assert [c for r in reports for c in r["crashes"]] == []


def test_every_edit_with_a_settled_meaning_gets_the_verdict_it_was_built_to_get(
    reports: list[dict],
) -> None:
    for key in (
        "false_accepts",
        "false_rejects",
        "independent_false_accepts",
        "independent_false_rejects",
    ):
        assert [(r["instance"], x) for r in reports for x in r[key]] == [], key


def test_the_scorers_agree_on_every_reward_and_every_metric(reports: list[dict]) -> None:
    def odd(r: dict, key: str) -> list:
        return [x for x in r[key] if not any(tag in x[0] for tag in DOCUMENTED)]

    assert [(r["instance"], x) for r in reports for x in odd(r, "reward_disagreements")] == []
    assert [(r["instance"], x) for r in reports for x in odd(r, "metric_disagreements")] == []


def test_the_campaign_covers_both_verdicts(reports: list[dict]) -> None:
    assert sum(r["rewards"]["1"] for r in reports) >= 10
    assert sum(r["rewards"]["0"] for r in reports) >= 200


@pytest.mark.skipif(not PAIRS, reason="the full campaign writes its totals only when it runs")
def test_the_campaign_totals_are_recorded(reports: list[dict]) -> None:
    totals = {
        "instances": len(reports),
        "structured": sum(r["structured"] for r in reports),
        "bytes": sum(r["bytes"] for r in reports),
        "singles": sum(r["singles"] for r in reports),
        "reward_disagreements": sum(len(r["reward_disagreements"]) for r in reports),
        "metric_disagreements": sum(len(r["metric_disagreements"]) for r in reports),
    }
    target = Path(os.environ.get("PIPELINE_DIFF_OUT", ".scratch/pipe/campaign-totals.json"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(totals, indent=2) + "\n")


# ---------------------------------------------------------------------------- detection power


def test_a_carriage_return_that_is_not_part_of_crlf_is_refused_by_both_scorers(
    tmp_path: Path,
) -> None:
    """The final campaign's one reward disagreement: FORMATS.md R1 allows LF or CRLF only."""
    inst = build_inst(10, support.PUBLIC, tmp_path)
    directory = tmp_path / "candidate"
    mutants.write_solved(inst, directory)
    path = directory / "results" / "growth_table.csv"
    original = path.read_bytes()
    cases = (
        ("a lone CR at the start of a row", original.replace(b"\ncontrol", b"\n\rcontrol"), 0),
        ("a lone CR before the header", b"\r" + original, 0),
        ("a lone CR inside a cell", original.replace(b"control,", b"con\rtrol,", 1), 0),
        ("CRLF line endings", original.replace(b"\n", b"\r\n"), 1),
        ("trailing blanks and CRs", original.replace(b"\n", b" \t\r\r\n"), 1),
        ("a CR at the very end", original + b"\r", 1),
    )
    for label, payload, reward in cases:
        path.write_bytes(payload)
        row = score_both(directory, inst)
        assert row["shipped"]["reward"] == row["independent"]["reward"] == reward, label
        assert not differences(row["shipped"], row["independent"]), label
    path.write_bytes(original)


def _defect_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verifier, "NUMBER_TOLERANCE", 0.05)


def _defect_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verifier, "ZONE", verifier.kit_parse.ZoneRules(("zzz",)))


def _defect_header(monkeypatch: pytest.MonkeyPatch) -> None:
    original = verifier.kit_parse.csv_table

    def lenient(text: str, header: tuple[str, ...]):
        lines = text.split("\n")
        lines[0] = ",".join(header)
        return original("\n".join(lines), header)

    monkeypatch.setattr(verifier.kit_parse, "csv_table", lenient)


def _defect_identification(monkeypatch: pytest.MonkeyPatch) -> None:
    original = verifier.kit_score.identification_metrics

    def swapped(chosen: set[str], truth: set[str]) -> dict:
        out = original(chosen, truth)
        out["identification_precision"], out["identification_recall"] = (
            out["identification_recall"],
            out["identification_precision"],
        )
        return out

    monkeypatch.setattr(verifier.kit_score, "identification_metrics", swapped)


def _defect_consistency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verifier, "_consistent", lambda *args: True)


def _defect_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    original = verifier.kit_score.analyze_component

    def forgetful(*args, **kwargs):
        out = original(*args, **kwargs)
        out["stale"] = False
        return out

    monkeypatch.setattr(verifier.kit_score, "analyze_component", forgetful)


@pytest.mark.parametrize(
    "defect",
    [
        _defect_numbers,
        _defect_zone,
        _defect_header,
        _defect_identification,
        _defect_consistency,
        _defect_stale,
    ],
)
def test_the_campaign_detects_a_defect_injected_into_the_shipped_scorer(
    defect, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The differential campaign has teeth: each of these plausible scorer bugs is noticed."""
    defect(monkeypatch)
    report = run_instance(
        10, support.PUBLIC, sample=0.6, composites=40, byte_count=60, seed=77, keep=5
    )
    noticed = (
        len(report["reward_disagreements"])
        + len(report["metric_disagreements"])
        + len(report["false_accepts"])
        + len(report["false_rejects"])
        + len(report["crashes"])
    )
    assert noticed > 0, defect.__name__
