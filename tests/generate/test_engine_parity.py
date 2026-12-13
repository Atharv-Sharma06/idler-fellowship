"""Parity with the independent scorer and the mutant corpus of ``fertilizer-pipeline`` 1.0.0.

``test_pipeline_oracle_indep.py`` is a scorer written from the instruction, ``FORMATS.md`` and
METRICS.md section 10 alone, and ``test_pipeline_oracle_mutants.py`` is the corpus of 183,026 mutants
that was run against it.  Both read only a baseline workspace and an instruction, so they apply to
the T1 *correction* instances of the engine wherever the formats match.  Here every mutant of the
corpus is scored by the engine's scorer and by the independent one; the rewards and every
diagnostic metric must agree.  Where they differ, the difference is listed in ``DOCUMENTED`` with
its reason and counted; nothing else may differ.

Version 1.1.0 changed two things on purpose, and the 1.0.0 scorer knows neither (docs/ENGINE.md):

* the two arms that change nothing (control, clean) now require every existing file to keep its
  bytes (D-17, E01), where 1.0.0 compared them by value.  For those arms the oracle is the rule
  itself: a mutant of the corpus is accepted if and only if it leaves every baseline file as it
  was (new files and ``cache/`` are ignored);
* T2 has mechanisms (hidden dependents, a cache) that a scorer written from 1.0.0 cannot read, so
  the independent parse is run on T1 instances only.

The independent scorer also derives the invalid readings from the instruction and the baseline
alone: those must equal the engine's targets on every instance of every arm (invariant I-3).

Scale: ``ENGINE_PARITY_PAIRS=18 ENGINE_PARITY_SAMPLE=1 ENGINE_PARITY_COMPOSITES=900
ENGINE_PARITY_BYTES=600 pytest tests/generate/test_engine_parity.py`` runs the full campaign;
the defaults take under a minute.
"""

from __future__ import annotations

import json
import math
import os
import random
import tempfile
from pathlib import Path

import engine_support as support
import pytest
import test_pipeline_oracle_indep as indep
import test_pipeline_oracle_mutants as mutants

from cascadebench.generate import MasterSeed
from cascadebench.generate.engine import scorer

PAIRS = int(os.environ.get("ENGINE_PARITY_PAIRS", "0"))
SAMPLE = float(os.environ.get("ENGINE_PARITY_SAMPLE", "0.12"))
COMPOSITES = int(os.environ.get("ENGINE_PARITY_COMPOSITES", "60"))
BYTES = int(os.environ.get("ENGINE_PARITY_BYTES", "150"))
MASTERS = (support.PUBLIC, MasterSeed("eng-parity-b", 31415926, public=True))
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
#: Label substrings of mutants on which the two scorers differ in a *partial-credit metric* (never in
#: the reward) for a documented reason.  A claim line whose number is larger than any float (about
#: 308 digits) is an extra line for the kit (which the engine shares with 1.0.0: no slot is read, so
#: its direction word does not count as a right conclusion) and a line with a wrong value for the
#: independent scorer (exact decimals: the direction word still counts); both reject the document.
#: A figure that lost or swapped the label of a treatment is refused by 1.1.0 as a whole (the texts
#: of the figure are compared as written, E14: the figure has no readable facts), where the 1.0.0
#: scorer still credits the facts that the figure kept; both reject the figure.
#: docs/ENGINE.md section 8.5.
DOCUMENTED: tuple[str, ...] = ("huge-number", "label-lost", "label-swapped")
#: The errors of the engine's scorer that are rules of 1.1.0 which the 1.0.0 independent scorer does
#: not have (docs/ENGINE.md sections 8.5 and 13): a mutant that triggers one is rejected by the engine
#: (reward 0) and may be accepted by the independent scorer, or credited more in a partial-credit
#: metric.  E09: exactly one space follows ``]`` of a claim line and a carriage return needs a line
#: feed; E14: the title and the labels of the figure are compared as written; E02 and E08: a fill or
#: a stroke is a colour of the published palette and a size is greater than zero; M4-03 (1.2.0): the
#: axis title and every tick label are compared as written too, so that a space, a tab or a line
#: break around or inside such a text is a different text (the engine says "unexpected text in the
#: plotting area"; the 1.0.0 scorer collapses white space and accepts, which is how a reward
#: disagreement with that error comes about: if the independent scorer accepts, the two texts differ
#: only in white space).  An error is one of these rules when it contains one of the parts below.
RULE_CHANGES: tuple[str, ...] = (
    "exactly one space follows the claim id",
    "a carriage return must be followed by a line feed",
    "a title or a label is not written as published",
    "unexpected text in the plotting area",
    "is not a visible colour of the palette",
    "must be greater than 0",
)


def is_rule_change(error: str) -> bool:
    return any(part in error for part in RULE_CHANGES)


DOCUMENTED_METRICS = {
    "scientific_conclusion_correctness",
    "unnecessary_modification_rate",
    "preservation_of_unaffected_information",
    "preservation_of_unaffected_information_by_artifact",
}


def v100_reference(ref: dict) -> dict:
    """The part of a 1.0.0 reference that the corpus reads, built from the engine's reference."""
    plan = ref["plan"]
    log = [r for r in ref["world_obs"]["tables"]["sensor_log"] if r["calibration_state"] != "ok"]
    decoy = sorted({r["session"] for r in log if abs(r["offset_mm"]) <= 2})
    return {
        "design": {
            "alternatives": plan["alternatives"],
            "first_session": plan["first"],
            "last_session": plan["last"],
            "decoy_sessions": [decoy[0], decoy[-1]] if decoy else [0, 0],
        }
    }


def build_inst(index: int, master: MasterSeed, scratch: Path) -> tuple[mutants.Inst, dict]:
    instance = support.render(index, master)
    baseline = support.workspace_bytes(instance)
    task = indep.Task(baseline, support.text(instance, "instruction.md"))
    ref = support.reference(instance)
    solved = support.read_tree(support.solved(instance, scratch / "solved"))
    correction = bool(ref["plan"]["targets"])
    inst = mutants.Inst(
        f"{master.name}:{instance.name}", baseline, solved, task, v100_reference(ref), correction
    )
    return inst, ref


def equal(left, right) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(equal(left[k], right[k]) for k in left)
    if isinstance(left, float) and isinstance(right, float):
        return math.isclose(left, right, abs_tol=1e-9)
    return left == right


def differences(engine: dict, independent: dict) -> list[str]:
    out = []
    if engine["reward"] != independent["reward"]:
        out.append("reward")
    for key in METRIC_KEYS:
        if not equal(engine["metrics"][key], independent["metrics"][key]):
            out.append(key)
    return out


def score_both(directory: Path, inst: mutants.Inst, ref: dict) -> dict:
    row: dict = {}
    try:
        row["engine"] = scorer.score_instance(directory, ref)
    except Exception as exc:  # a crash is a finding, so it is recorded, not hidden
        row["engine_crash"] = f"{type(exc).__name__}: {exc}"[:200]
    try:
        row["independent"] = indep.score(directory, inst.task)
    except Exception as exc:
        row["independent_crash"] = f"{type(exc).__name__}: {exc}"[:200]
    return row


def unchanged(directory: Path, baseline: dict[str, bytes]) -> bool:
    """Whether every file of the baseline workspace is there with its bytes (D-17), through no link.

    A file that is a link, or sits below a directory that became a link, is refused by the check
    whatever it points to, as in 1.0.0.  A file that was *added*, a link included, and ``cache/``
    are not read.
    """
    for path, data in baseline.items():
        target = directory / path
        chain = [target, *(directory / parent for parent in Path(path).parents if parent.parts)]
        if any(entry.is_symlink() for entry in chain):
            return False
        if not target.is_file() or target.read_bytes() != data:
            return False
    return True


def run_instance(
    index: int, master: MasterSeed, *, sample: float, composites: int, byte_count: int, seed: int
) -> dict:
    """Score every mutant of one instance with both scorers; return counts and the odd rows."""
    scratch = Path(tempfile.mkdtemp(prefix=f"par-{index}-", dir=support.SCRATCH_DIR))
    try:
        inst, ref = build_inst(index, master, scratch)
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
        no_change = index % 3 != 0  # the control and the clean instance (D-17)
        baseline = support.workspace_bytes(support.render(index, master))
        report: dict = {
            "instance": inst.name,
            "arm": support.ARMS[index % 3],
            "byte_rule_violations": [],
            "structured": 0,
            "bytes": 0,
            "crashes": [],
            "reward_disagreements": [],
            "metric_disagreements": [],
            "false_accepts": [],
            "false_rejects": [],
            "rewards": {"0": 0, "1": 0},
        }
        report["inapplicable"] = 0
        for mutant in generated:
            try:
                touched = mutants.apply_mutant(directory, mutant.cand)
            except OSError:
                # a composite of the corpus that deletes a file and then links to it cannot be
                # written to disk: it is a defect of the corpus, not of a scorer, and is counted
                report["inapplicable"] += 1
                mutants.restore(
                    directory,
                    inst,
                    set(mutant.cand.changed) | {path for _, path, _ in mutant.cand.ops},
                )
                continue
            try:
                row = score_both(directory, inst, ref)
                same = unchanged(directory, baseline) if no_change else None  # before the restore
            finally:
                mutants.restore(directory, inst, touched)
            report["bytes" if mutant.cls == "bytes" else "structured"] += 1
            if "engine_crash" in row or "independent_crash" in row:
                report["crashes"].append(
                    [mutant.label, row.get("engine_crash"), row.get("independent_crash")]
                )
                continue
            engine, independent = row["engine"], row["independent"]
            report["rewards"][str(engine["reward"])] += 1
            if no_change:  # D-17: the byte rule is the oracle, not the 1.0.0 scorer
                if engine["reward"] != int(bool(same)):
                    report["byte_rule_violations"].append(mutant.label[:90])
                continue
            diff = differences(engine, independent)
            if diff:
                key = "reward_disagreements" if "reward" in diff else "metric_disagreements"
                errors = sorted(
                    {c["error"] for c in engine["components"].values() if c.get("error")}
                )
                report[key].append([mutant.label[:90], diff, errors])
            if mutant.cls not in ("composite", "bytes"):
                if mutant.expect == "reject" and engine["reward"] == 1:
                    report["false_accepts"].append(mutant.label)
                if mutant.expect == "accept" and engine["reward"] == 0:
                    report["false_rejects"].append(mutant.label)
        return report
    finally:
        import shutil

        shutil.rmtree(scratch, ignore_errors=True)


def _selected() -> list[tuple[int, MasterSeed]]:
    if PAIRS:
        return [(3 * p + r, m) for m in MASTERS for p in support.T1_PAIRS[:PAIRS] for r in range(3)]
    # a correction of the richest design (depth 5, join, two branches), a rule-form one and a control
    rich, rule = support.RICH, 3 * support.t1(2)  # T1 only: the independent scorer knows no T2
    return [
        (rich, support.PUBLIC),
        (rule, support.PUBLIC),
        (rich + 1, support.PUBLIC),
        (rich + 2, support.PUBLIC),
    ]


@pytest.fixture(scope="module")
def reports() -> list[dict]:
    return [
        run_instance(
            index,
            master,
            sample=SAMPLE if not PAIRS else 1.0,
            composites=COMPOSITES,
            byte_count=BYTES,
            seed=1000 + n,
        )
        for n, (index, master) in enumerate(_selected())
    ]


def test_the_independent_parse_recovers_the_targets_of_every_instance() -> None:
    """Invariant I-3: the targets follow from the instruction and the baseline alone."""
    for pair in support.T1_PAIRS:
        for instance in support.trio(pair):
            task = indep.Task(
                support.workspace_bytes(instance), support.text(instance, "instruction.md")
            )
            assert task.invalid == set(support.reference(instance)["plan"]["targets"]), (
                instance.name
            )
            assert task.baseline_mismatches() == [], instance.name


def test_the_corpus_is_large_and_neither_scorer_ever_crashes(reports: list[dict]) -> None:
    assert sum(r["structured"] for r in reports) >= (200 if not PAIRS else 50_000)
    assert sum(r["bytes"] for r in reports) >= (100 if not PAIRS else 20_000)
    assert [c for r in reports for c in r["crashes"]] == []


def test_the_engine_scorer_gives_every_settled_edit_the_verdict_it_was_built_to_get(
    reports: list[dict],
) -> None:
    assert [(r["instance"], x) for r in reports for x in r["false_accepts"]] == []
    assert [(r["instance"], x) for r in reports for x in r["false_rejects"]] == []


def test_in_the_arms_that_change_nothing_only_a_byte_identical_workspace_passes(
    reports: list[dict],
) -> None:
    """D-17 (E01): a control or a clean instance passes if and only if no baseline file changed."""
    arms = {r["arm"] for r in reports}
    assert {"control", "clean"} <= arms
    assert [(r["instance"], x) for r in reports for x in r["byte_rule_violations"]] == []


def explained(item: list, *, reward: bool) -> bool:
    """Whether a documented reason explains a disagreement ``[label, differing keys, engine errors]``.

    A reward disagreement is explained only by rules of 1.1.0 that the 1.0.0 scorer lacks
    (``RULE_CHANGES``, every error of the engine's components being one of them): the engine
    rejects, the independent scorer accepts.  A partial-credit difference (the rewards agree) is
    explained when at least one component of the engine was refused for such a rule, because the
    independent scorer still credits the facts of that component, or by a label of ``DOCUMENTED``.
    """
    label, keys = item[0], item[1]
    errors = item[2] if len(item) > 2 else []
    if reward:
        return bool(errors) and all(is_rule_change(e) for e in errors)
    if any(is_rule_change(e) for e in errors):
        return True
    return any(tag in label for tag in DOCUMENTED) and set(keys) <= DOCUMENTED_METRICS


def test_the_scorers_agree_on_every_reward_and_every_metric(reports: list[dict]) -> None:
    def odd(r: dict, key: str) -> list:
        """The disagreements that no documented reason explains."""
        return [x for x in r[key] if not explained(x, reward=key == "reward_disagreements")]

    assert [(r["instance"], x) for r in reports for x in odd(r, "reward_disagreements")] == []
    assert [(r["instance"], x) for r in reports for x in odd(r, "metric_disagreements")] == []


def test_the_campaign_covers_both_verdicts_and_records_its_totals(reports: list[dict]) -> None:
    assert sum(r["rewards"]["1"] for r in reports) >= 4
    assert sum(r["rewards"]["0"] for r in reports) >= 150
    totals = {
        "instances": len(reports),
        "structured": sum(r["structured"] for r in reports),
        "bytes": sum(r["bytes"] for r in reports),
        "reward_1": sum(r["rewards"]["1"] for r in reports),
        "reward_0": sum(r["rewards"]["0"] for r in reports),
        "reward_disagreements": sum(len(r["reward_disagreements"]) for r in reports),
        "metric_disagreements": sum(len(r["metric_disagreements"]) for r in reports),
        "documented": [
            x
            for r in reports
            for k in ("reward_disagreements", "metric_disagreements")
            for x in r[k]
        ][:60],
    }
    target = Path(
        os.environ.get("ENGINE_PARITY_OUT", str(support.SCRATCH_DIR.parent / "parity-totals.json"))
    )
    target.write_text(json.dumps(totals, indent=2) + "\n")
