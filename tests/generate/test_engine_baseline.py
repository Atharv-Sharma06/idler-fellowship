"""The three-way baseline test and the generator-side render.

Three independent derivations of the baseline workspace must agree on every instance of every arm:
the files that the generator wrote (``render`` of the observed World), the output of the shipped
scripts run on the baseline inputs (the workflow as a person would run it), and the facts that the
verifier derives from the observed World with exact fractions (the scorer's own parsers read the
files and compare).  Any difference is a defect of one of the three.
"""

from __future__ import annotations

import re
import subprocess
import sys

import engine_support as support
import pytest

from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.engine import model, scorer

PAIRS = support.BOTH_PAIRS  # the 18 pairs of the T1 cycle and the 18 of the T2 cycle


def _run_scripts(workspace, review_id: str, *extra: str) -> list[str]:
    """Run the shipped scripts as a person would; the lines they print."""
    printed = []
    for script, args in (
        ("analysis_growth.py", ["--review-id", review_id]),
        ("analysis_survival.py", []),
    ):
        if (workspace / script).exists():
            done = subprocess.run(
                [sys.executable, "-I", str(workspace / script), *args, *extra],
                cwd=workspace,
                capture_output=True,
                text=True,
                check=False,
            )
            assert done.returncode == 0, done.stderr
            printed += done.stdout.splitlines()
    return printed


@pytest.mark.parametrize("pair", PAIRS)
def test_generator_scripts_and_verifier_agree_on_the_baseline(pair: int) -> None:
    for instance, arm in zip(support.trio(pair), support.ARMS, strict=True):
        ref = support.reference(instance)
        baseline = support.workspace_bytes(instance)
        cached = ref["factors"]["cache_key"] != "-"
        review_id = re.search(
            r"\*\*Quality review (QA-[0-9]+)\*\*", support.text(instance, "instruction.md")
        )[1]  # type: ignore[index]
        with support.scratch() as root:
            workspace = support.materialise(instance, root)
            # (1) the shipped scripts regenerate the baseline byte for byte (the control's no-op);
            # with the cache of T2 they do so twice: from the cache (and say so) and recomputed
            printed = _run_scripts(workspace, review_id)
            assert support.read_tree(workspace) == baseline, (instance.name, arm)
            assert (printed.count("using cached results") > 0) == cached, (instance.name, printed)
            if cached:
                assert _run_scripts(workspace, review_id, "--refresh") == []
                assert support.read_tree(workspace) == baseline, (instance.name, arm, "refresh")
            # (2) the verifier's exact facts of the observed World equal the parsed baseline files
            as_control = {
                **ref,
                "world_truth": ref["world_obs"],
                "plan": {**ref["plan"], "targets": []},
            }
            result = scorer.score_instance(workspace, as_control)
            assert result["reward"] == 1, (instance.name, result["components"])
            assert all(c["correct"] for c in result["components"].values())
        # (3) the generator's render of the observed World writes the same files
        f = model.Factors.from_params(ref["factors"])
        rendered = CELL.scenario.render(ref["world_obs"], f, {"pair": ref["pair"]})
        for path, text in rendered.items():
            assert baseline[path] == text.encode(), (instance.name, path)
        assert set(baseline) - set(rendered) == {"FORMATS.md", "dependency_graph.json"}


def test_the_baseline_is_exact_against_its_own_world_but_not_against_the_truth() -> None:
    """The correction's baseline fails against the truth World and passes against its own."""
    for pair in (
        support.t1(0),
        support.t1(5),
        support.t1(9),
        support.t2(0),
        support.t2(5),
        support.t2(9),
    ):
        correction, control, _ = support.trio(pair)
        for instance, expected in ((correction, 0), (control, 1)):
            with support.scratch() as root:
                workspace = support.materialise(instance, root)
                assert support.score(workspace, instance)["reward"] == expected
        ref = support.reference(correction)
        assert ref["world_truth"] != ref["world_obs"]
        assert support.reference(control)["world_truth"] == support.reference(control)["world_obs"]
        assert support.reference(control)["world_obs"] == ref["world_obs"]  # the matched pair
