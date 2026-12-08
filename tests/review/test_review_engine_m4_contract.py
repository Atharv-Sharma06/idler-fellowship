"""Adversarial regression tests for the M4 engine contract."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from rev_engine_m4_policies import select_policies
from rev_engine_m4_scorer import EXPORT, METHODS, README, evidence, reward
from rev_engine_scorer import FIGURE, REGISTER
from test_review_engine_m4_parity import (
    extra_role_on_bar,
    moved_methods,
    moved_readme,
    padded_title_with_description,
)

from cascadebench.generate import GenerationConfig, MasterSeed, render_instance
from cascadebench.generate.engine.scorer import score_instance
from cascadebench.generate.families.cells import CascadeC1D1Family

SEED = MasterSeed("review-m4-parity", 79134167, public=True)
FAMILY = CascadeC1D1Family()


def generated(index, root):
    instance = render_instance(FAMILY, SEED, index, GenerationConfig())
    for path, item in instance.files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item.content)
    return root / "environment/workspace", json.loads(
        instance.files["tests/reference.json"].content
    )


def solve(task, workspace):
    subprocess.run(
        ["bash", str(task / "solution/solve.sh")],
        cwd=workspace,
        env={"PATH": "/usr/bin:/bin", "CASCADEBENCH_WORKSPACE": str(workspace)},
        check=True,
        capture_output=True,
    )


def run_analysis(workspace, script, *options):
    return subprocess.run(
        [sys.executable, "-I", str(workspace / script), *options],
        cwd=workspace,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-01 R11 excludes the manually maintained result formats required by R13",
)
def test_recording_rule_allows_required_hidden_carriers(tmp_path):
    work, _ = generated(57, tmp_path)
    formats = (work / "FORMATS.md").read_text()
    assert "## Results of the last analysis" in (work / README).read_text()
    row = next(line for line in formats.splitlines() if line.startswith("| new counts, means"))
    section = formats.split("## R11", 1)[1].split("## R12", 1)[0]
    assert re.search(r"R13|hidden dependent|README", row + section), row


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-01 R12 and R13 direct the reader to a checked-file list absent from R10",
)
def test_checked_file_scope_cross_reference_points_to_a_list(tmp_path):
    work, _ = generated(57, tmp_path)
    formats = (work / "FORMATS.md").read_text()
    instruction = (tmp_path / "instruction.md").read_text()
    files = formats.split("## R10", 1)[1].split("## R11", 1)[0]
    assert "/app/workspace/README.md" in instruction
    if "R10 lists the files that are checked" in formats or "it is in the list of R10" in formats:
        assert "README.md" in files and "docs/methods_note.md" in files


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-02 the sensor log and tray-map structure disclose the true correction without the review",
)
@pytest.mark.parametrize("tier_offset", [0, 3], ids=["T1", "T2"])
def test_data_only_fault_signature_stays_below_detection_gate(tmp_path, tier_offset):
    solved = 0
    pairs = 12
    for j in range(pairs):
        task = tmp_path / str(j)
        workspace, _ = generated(9 * j + tier_offset, task)
        _, _, _, _, truth = evidence(workspace, (task / "instruction.md").read_text())
        _, choices = select_policies(workspace)
        assert truth
        solved += choices["structural fault + false alarm"] == truth
    assert solved <= pairs / 2, f"{solved}/{pairs} targets recovered from published CSV files alone"


@pytest.mark.xfail(
    strict=True, reason="REVIEW M4-03 SVG text and data-role are accepted outside the R4 rules"
)
@pytest.mark.parametrize("mutate", [padded_title_with_description, extra_role_on_bar])
def test_figure_rejects_invalid_node_even_if_required_text_exists_elsewhere(tmp_path, mutate):
    work, reference = generated(3, tmp_path)
    solve(tmp_path, work)
    chart = work / FIGURE
    content = chart.read_text()
    edited = mutate(content)
    assert edited != content and score_instance(work, reference)["reward"] == 1
    chart.write_text(edited)
    assert score_instance(work, reference)["reward"] == 0


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4-04 R13 requires the result block and the claims to retain their positions",
)
@pytest.mark.parametrize(("relative", "mutate"), [(README, moved_readme), (METHODS, moved_methods)])
def test_hidden_facts_cannot_be_detached_from_their_sections(tmp_path, relative, mutate):
    work, reference = generated(57, tmp_path)
    solve(tmp_path, work)
    file = work / relative
    original = file.read_text()
    assert score_instance(work, reference)["reward"] == 1
    file.write_text(mutate(original))
    assert score_instance(work, reference)["reward"] == 0


@pytest.mark.xfail(
    strict=True, reason="REVIEW M4-05 the methods note's prose digest is counted as a claim"
)
def test_methods_prose_damage_does_not_change_claim_correctness(tmp_path):
    work, reference = generated(57, tmp_path)
    solve(tmp_path, work)
    methods = work / METHODS
    methods.write_text(methods.read_text().replace("# Methods note", "# Planning note"))
    outcome = score_instance(work, reference)
    assert outcome["reward"] == 0
    assert outcome["components"][METHODS]["unnecessary"]
    assert outcome["metrics"]["claim_correctness_by_file"][METHODS] == 1
    assert outcome["metrics"]["claim_correctness"] == 1


@pytest.mark.parametrize("index", [3, 4, 5, 48, 49, 50])
def test_bundle_metrics_and_independent_reward_on_each_arm(tmp_path, index):
    work, reference = generated(index, tmp_path)
    baseline = tmp_path / "baseline"

    shutil.copytree(work, baseline)
    instruction = (tmp_path / "instruction.md").read_text()
    solve(tmp_path, work)
    packaged = subprocess.run(
        [sys.executable, "-I", str(tmp_path / "tests/score.py"), str(work)],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    verdict = json.loads(packaged.stdout)
    assert verdict == score_instance(work, reference)
    assert verdict["reward"] == reward(instruction, baseline, work) == 1
    metrics = verdict["metrics"]
    assert metrics["raw_data_integrity"] is metrics["inputs_intact"] is True
    assert metrics["unnecessary_modified_artifacts"] == 0
    assert metrics["branch_b_byte_identity"] is (
        True if (work / "data/survival.csv").is_file() else None
    )
    assert metrics["end_to_end_workflow_consistency"] is True
    assert metrics["false_targets"] == metrics["false_exclusions"] == 0
    assert metrics["missed_targets"] == metrics["missed_exclusions"] == 0
    if index % 3:
        for key in (
            "correction_propagation_completeness",
            "stale_artifact_rate",
            "identification_precision",
            "identification_recall",
            "identification_f1",
        ):
            assert metrics[key] is None
    else:
        assert metrics["correction_propagation_completeness"] == metrics["identification_f1"] == 1
        assert metrics["stale_artifact_rate"] == 0


def test_rerun_leaves_each_manual_carrier_untouched(tmp_path):
    for index in (57, 129):
        task = tmp_path / str(index)
        work, reference = generated(index, task)
        manual = {
            p: (work / p).read_bytes() for p in (README, METHODS, EXPORT) if (work / p).is_file()
        }
        instruction = (task / "instruction.md").read_text()
        _, _, register, review_id, invalid = evidence(work, instruction)
        assert invalid
        path = work / REGISTER
        lines = path.read_text().splitlines(keepends=True)
        path.write_text(
            "".join(
                re.sub(r",true\n$", ",false\n", line) if line.partition(",")[0] in invalid else line
                for line in lines
            )
        )
        cache_read = run_analysis(work, "analysis_growth.py", "--review-id", review_id)
        assert "using cached results" in cache_read.stdout
        assert json.loads((work / "metadata.json").read_text())["included_n"] == len(register)
        run_analysis(work, "analysis_growth.py", "--review-id", review_id, "--refresh")
        assert json.loads((work / "metadata.json").read_text())["included_n"] == len(
            register
        ) - len(invalid)
        assert all((work / p).read_bytes() == old for p, old in manual.items())
        assert score_instance(work, reference)["reward"] == 0


@pytest.mark.xfail(
    strict=False,
    reason="REVIEW M4-11 the measured T2 task size table describes earlier bytes (1.1.1 moved the "
    "draw so that it passes by chance; the table is refreshed from the final bytes in the fix round)",
)
def test_documented_t2_size_max_covers_the_published_measurement_instance():
    docs = (Path(__file__).resolve().parents[2] / "docs/ENGINE.md").read_text()
    sizes = docs.split("### 12.2 ", 1)[1].split("### 12.3 ", 1)[0]
    line = next(line for line in sizes.splitlines() if line.startswith("| L |"))
    size_column = line.split("|")[5]
    match = re.search(r"max ([0-9,]+)", size_column)
    documented_max = int(match[1].replace(",", ""))
    measured = render_instance(
        FAMILY, MasterSeed("measure", 20261208, public=True), 138, GenerationConfig()
    )
    observed = round(sum(len(item.content) for item in measured.files.values()) / 1024)
    assert observed <= documented_max, f"{observed} KiB versus documented {documented_max} KiB"
