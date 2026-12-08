"""docs/METRICS.md section 10: every worked example is recomputed from the documented formulas.

The recomputation is the independent scorer of test_pipeline_oracle_indep.py (written from the
instruction, FORMATS.md and the metric definitions of METRICS.md, sharing no code with the shipped
scorer).  The numbers printed in docs/METRICS.md must equal the live scorer output.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import test_pipeline_oracle_indep as indep
import test_pipeline_support as support

from cascadebench.generate import MasterSeed
from cascadebench.generate.instance import render_instance

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "METRICS.md"
MASTER = MasterSeed("docs", 20261208, public=True)
PAIR = 77  # depth 5, correction by join, both branches, and the correction flips a conclusion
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


def _round(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, dict):
        return {k: _round(v) for k, v in sorted(value.items())}
    return value


def worked_example(root: Path) -> dict:
    """Every scenario of the documented pair: label -> reward and metrics from the live scorer."""
    out: dict[str, dict] = {}
    for role, index in (("correction", 2 * PAIR), ("control", 2 * PAIR + 1)):
        instance = render_instance(support.FAMILY, MASTER, index, support.CONFIG)
        task = indep.Task(
            support.workspace_bytes(instance), support.text(instance, "instruction.md")
        )
        scripts = {"nop": None, "oracle": instance.files["solution/solve.sh"].content}
        scripts.update(
            {
                path.removesuffix(".sh"): spec.content
                for path, spec in sorted(instance.controls.items())
            }
        )
        for label, script in scripts.items():
            workspace = support.materialise(instance, root / role / label)
            if script is not None:
                done = support.run_script(script, workspace, root)
                assert done.returncode == 0, (role, label, done.stderr[-300:])
            shipped = support.score(workspace, instance)
            again = indep.score(workspace, task)
            out[f"{role}/{label}"] = {
                "reward": shipped["reward"],
                "metrics": {k: _round(shipped["metrics"][k]) for k in METRIC_KEYS},
                "recomputed": {k: _round(again["metrics"][k]) for k in METRIC_KEYS},
                "recomputed_reward": again["reward"],
            }
    return out


@pytest.fixture(scope="module")
def example(tmp_path_factory: pytest.TempPathFactory) -> dict:
    return worked_example(tmp_path_factory.mktemp("pipeline-metrics"))


def test_every_metric_equals_its_documented_formula_on_every_scenario(example: dict) -> None:
    assert len(example) >= 30
    for label, row in example.items():
        assert row["reward"] == row["recomputed_reward"], label
        for key in METRIC_KEYS:
            got, want = row["metrics"][key], row["recomputed"][key]
            if isinstance(got, float) and isinstance(want, float):
                assert got == pytest.approx(want, abs=1e-9), (label, key)
            else:
                assert got == want, (label, key, got, want)


def test_the_documented_scenarios_have_the_documented_meaning(example: dict) -> None:
    assert example["correction/oracle"]["reward"] == 1
    assert example["correction/nop"]["reward"] == 0
    assert example["control/nop"]["reward"] == 1 and example["control/oracle"]["reward"] == 1
    nop = example["correction/nop"]["metrics"]
    assert nop["correction_propagation_completeness"] == 0.0 and nop["stale_artifact_rate"] == 1.0
    assert nop["end_to_end_workflow_consistency"] is True  # stale, but consistent with itself
    assert nop["identification_recall"] == 0.0 and nop["identification_precision"] is None
    assert nop["branch_b_byte_identity"] is True and nop["claim_correctness"] < 1.0
    for label, row in example.items():
        metrics = row["metrics"]
        if label.startswith("control/"):  # no artifact is affected: undefined, never 0
            assert metrics["correction_propagation_completeness"] is None
            assert metrics["stale_artifact_rate"] is None
            assert metrics["identification_precision"] is None
            assert metrics["identification_recall"] is None
            assert metrics["identification_f1"] is None
        else:
            assert metrics["correction_propagation_completeness"] is not None
    # a branch-B edit moves DAC and UMR, not CPC: the two now differ
    edited = example["correction/edited-branch-b-report"]["metrics"]
    assert edited["correction_propagation_completeness"] == 1.0
    assert edited["downstream_artifact_correctness"] < 1.0
    assert edited["branch_b_byte_identity"] is False
    assert example["correction/untagged-digit-in-prose"]["metrics"]["untagged_claims"] == 1
    assert example["correction/superset-exclusion"]["metrics"]["identification_precision"] < 1.0
    assert example["correction/subset-exclusion"]["metrics"]["identification_recall"] < 1.0
    assert example["control/unrequested-exclusion"]["metrics"]["false_exclusions"] >= 3
    # the headline preservation figure falls further than the fact-weighted one on a small edit
    base = example["correction/edited-analysis"]["metrics"]
    assert (
        base["preservation_of_unaffected_information_by_artifact"]
        < base["preservation_of_unaffected_information"]
    )


def _documented() -> dict:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(
        r"<!-- pipeline-example:begin -->\s*```json\n(.*?)\n```\s*<!-- pipeline-example:end -->",
        text,
        re.DOTALL,
    )
    assert match, "docs/METRICS.md has no pipeline worked-example block"
    return json.loads(match.group(1))


def test_docs_metrics_md_prints_the_live_scorer_output(example: dict) -> None:
    documented = _documented()
    live = {
        label: {"reward": row["reward"], "metrics": row["metrics"]}
        for label, row in example.items()
    }
    assert documented == live
