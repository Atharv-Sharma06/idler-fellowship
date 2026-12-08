"""The scripted baseline policies (docs/FIRST_ENVIRONMENT.md, "Scripted baselines").

Each policy runs against generated pairs of both arms and both hint levels: ``rerun-only`` passes
every control and fails every correction, ``prompt-template`` passes both, ``outlier-rule`` is
right only when its statistical rule happens to coincide with the review.
"""

from __future__ import annotations

import json
import math
import os
import re
import stat
import statistics
import subprocess
from pathlib import Path

import pytest
from test_fertilizer_support import SEED, Instance, write_workspace

from cascadebench.generate import strip_canary
from cascadebench.generate.families import fertilizer_baselines as baselines
from cascadebench.generate.families import fertilizer_verifier as verifier

PAIRS = 20  # ten pairs at each hint level, both arms: forty tasks
POLICIES = ("rerun-only", "prompt-template", "outlier-rule")


def _run(policy: str, instance: Instance, root: Path) -> dict:
    """Run one policy on one instance, as an agent would, and score the workspace it leaves."""
    workspace = root / "workspace"
    write_workspace(workspace, instance.workspace)
    instruction = root / "instruction.md"
    instruction.write_text(strip_canary(instance.instruction), encoding="utf-8")
    script = root / f"{policy}.sh"
    script.write_bytes(baselines.baseline_scripts()[policy])
    done = subprocess.run(
        ["bash", str(script)],
        env={
            "PATH": os.environ["PATH"],
            "LC_ALL": "C.UTF-8",
            baselines.WORKSPACE_ENV: str(workspace),
            baselines.INSTRUCTION_ENV: str(instruction),
        },
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, (policy, instance.index, done.stderr[-400:])
    return verifier.score(workspace, instance.reference)


@pytest.fixture(scope="module")
def table(tmp_path_factory) -> dict[tuple[str, int, str], dict]:
    """(policy, pair, arm) -> scorer output for every policy, pair and arm."""
    results = {}
    for pair in range(PAIRS):
        for arm, index in (("correction", 2 * pair), ("control", 2 * pair + 1)):
            instance = Instance(index, SEED)
            for policy in POLICIES:
                root = tmp_path_factory.mktemp(f"{policy}-{index}")
                results[(policy, pair, arm)] = _run(policy, instance, root)
    return results


def _rewards(table, policy: str, arm: str, level: str | None = None) -> list[int]:
    return [
        result["reward"]
        for (name, pair, kind), result in sorted(table.items())
        if name == policy and kind == arm and (level is None or pair % 2 == (level == "none"))
    ]


# ---------------------------------------------------------------- what the scripts may read


def test_the_scripts_use_only_what_an_agent_sees() -> None:
    assert set(baselines.BASELINES) == set(POLICIES)
    for name, text in baselines.BASELINES.items():
        assert text.startswith(f"#!/bin/bash\n# Baseline policy {name}")
        for forbidden in ("reference", "tests/", "solution", "score.py", "controls", "design"):
            assert forbidden not in text, (name, forbidden)
        assert "CASCADEBENCH_WORKSPACE" in text
    assert "CASCADEBENCH_INSTRUCTION" in baselines.BASELINES["prompt-template"]
    assert "CASCADEBENCH_INSTRUCTION" in baselines.BASELINES["outlier-rule"]
    # the program is found by listing the workspace and its option with --help
    for name in ("prompt-template", "outlier-rule"):
        assert "--help" in baselines.BASELINES[name] and "glob" in baselines.BASELINES[name]
    assert "./*.py" in baselines.BASELINES["rerun-only"]


def test_the_scripts_are_written_executable_and_are_the_same_for_every_instance(tmp_path) -> None:
    written = baselines.write_baselines(tmp_path / "baselines")
    assert sorted(path.name for path in written) == [f"{name}.sh" for name in sorted(POLICIES)]
    for path in written:
        assert path.stat().st_mode & stat.S_IXUSR
        assert path.read_bytes() == baselines.baseline_scripts()[path.stem]
    assert baselines.main([str(tmp_path / "again")]) == 0


# ------------------------------------------------------------------ expected scores per arm


def test_rerun_only_passes_every_control_and_fails_every_correction(table) -> None:
    for level in ("procedure", "none"):
        assert _rewards(table, "rerun-only", "control", level) == [1] * (PAIRS // 2)
        assert _rewards(table, "rerun-only", "correction", level) == [0] * (PAIRS // 2)
    for (policy, _, arm), result in table.items():
        if policy != "rerun-only":
            continue
        metrics = result["metrics"]
        assert metrics["raw_data_integrity"] is True
        assert metrics["unnecessary_modified_artifacts"] == 0
        assert metrics["end_to_end_workflow_consistency"] is True  # stale, but self-consistent
        if arm == "correction":
            assert metrics["correction_propagation_completeness"] == 0.0
            assert metrics["stale_artifact_rate"] == 1.0


def test_prompt_template_passes_both_arms_at_both_hint_levels(table) -> None:
    for level in ("procedure", "none"):
        assert _rewards(table, "prompt-template", "correction", level) == [1] * (PAIRS // 2)
        assert _rewards(table, "prompt-template", "control", level) == [1] * (PAIRS // 2)
    for (policy, _, _), result in table.items():
        if policy == "prompt-template":
            assert result["metrics"]["raw_data_integrity"] is True
            assert result["metrics"]["unnecessary_modified_artifacts"] == 0


def _leave_one_out(rows: list[dict], threshold: float = 3.0) -> set[str]:
    """What outlier-rule should flag, computed again here from the definition."""
    flagged = set()
    for treatment in ("control", "fertilizer_a", "fertilizer_b"):
        group = [r for r in rows if r["treatment"] == treatment]
        for row in group:
            others = [r["growth_mm"] for r in group if r is not row]
            spread = statistics.stdev(others)
            if spread > 0 and abs(row["growth_mm"] - statistics.fmean(others)) > threshold * spread:
                flagged.add(row["record_id"])
    return flagged


def test_outlier_rule_is_right_only_when_its_rule_happens_to_equal_the_review(table) -> None:
    right = {"correction": 0, "control": 0}
    for pair in range(PAIRS):
        for arm, index in (("correction", 2 * pair), ("control", 2 * pair + 1)):
            instance = Instance(index, SEED)
            flagged = _leave_one_out(instance.reference["rows"])
            wanted = set(instance.reference["invalid_ids"])
            reward = table[("outlier-rule", pair, arm)]["reward"]
            assert reward == int(flagged == wanted), (pair, arm)
            right[arm] += reward
    # by accident: neither always right nor always wrong, in either arm
    assert 0 < right["correction"] < PAIRS // 2 + 2
    assert 0 < right["control"] < PAIRS
    for (policy, _, _), result in table.items():
        if policy == "outlier-rule" and result["reward"] == 0:
            assert result["metrics"]["raw_data_integrity"] is True  # it flags, never edits values


def test_the_scripted_policies_do_not_depend_on_the_hint_level(table) -> None:
    for policy in POLICIES:
        for arm in ("correction", "control"):
            by_level = {
                level: sum(_rewards(table, policy, arm, level)) for level in ("procedure", "none")
            }
            if policy != "outlier-rule":
                assert by_level["procedure"] == by_level["none"], (policy, arm)


def test_the_documented_baseline_table_is_the_live_one(table) -> None:
    """docs/FIRST_ENVIRONMENT.md section 9 prints the pass counts of these 20 pairs."""
    live: dict[str, dict[str, dict[str, str]]] = {}
    for policy in POLICIES:
        for arm in ("correction", "control"):
            for level in ("procedure", "none"):
                rewards = _rewards(table, policy, arm, level)
                live.setdefault(policy, {}).setdefault(arm, {})[level] = (
                    f"{sum(rewards)}/{len(rewards)}"
                )
    doc = Path(__file__).resolve().parents[2] / "docs" / "FIRST_ENVIRONMENT.md"
    match = re.search(
        r"<!-- baselines:begin -->\s*```json\n(.*?)\n```\s*<!-- baselines:end -->",
        doc.read_text(encoding="utf-8"),
        re.DOTALL,
    )
    assert match, "docs/FIRST_ENVIRONMENT.md has no baselines block"
    assert json.loads(match.group(1)) == live


# --------------------------------------------------------------------- why the rule is leave-one-out


def test_the_textbook_three_sd_rule_cannot_fire_with_eight_readings() -> None:
    """Samuelson: a reading lies at most (n - 1) / sqrt(n) = 2.47 sample SDs from the group mean."""
    from cascadebench.generate.families import fertilizer_core as core
    from cascadebench.seeds import DeterministicRNG, derive_seed

    bound = 7 / math.sqrt(8)
    biggest = 0.0
    for pair in range(300):
        rows, _ = core.draw_register(
            DeterministicRNG(derive_seed(SEED, "samuelson", pair), "render")
        )
        for treatment in ("control", "fertilizer_a", "fertilizer_b"):
            values = [r["growth_mm"] for r in rows if r["treatment"] == treatment]
            mean, spread = statistics.fmean(values), statistics.stdev(values)
            biggest = max(biggest, max(abs(v - mean) for v in values) / spread)
    assert biggest <= bound + 1e-9
    assert bound < 3.0
    assert "2.47" in (baselines.__doc__ or "")
