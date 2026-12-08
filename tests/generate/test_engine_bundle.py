"""The verifier bundle of a task: ``python3 -I tests/score.py`` equals the in-process scorer.

Harbor uploads ``tests/`` of a task into a separate verifier container and runs
``tests/test.sh``, which runs the scorer with ``python3 -I`` (no project on the import path).  Here
the bundle is installed in an empty directory and run the same way; its JSON must equal the
in-process result, a missing reference must end the run without a reward (a scorer fault is never a
score), and hostile content in the workspace must not.
"""

from __future__ import annotations

import json
import subprocess
import sys

import engine_support as support
import pytest

CASES = [
    (pair, role)
    for pair in (
        support.t1(0),
        support.t1(5),
        support.t1(17),
        support.t2(0),
        support.t2(5),
        support.t2(11),
        support.t2(17),
    )
    for role in (0, 1, 2)
]  # fmt: skip


@pytest.mark.parametrize(("pair", "role"), CASES)
def test_the_shipped_scorer_equals_the_in_process_scorer(pair: int, role: int) -> None:
    instance = support.render(3 * pair + role)
    with support.scratch() as root:
        tests = support.install_private_tests(instance, root / "tests")
        baseline = support.materialise(instance, root / "base")
        done = support.run_script(instance.files["solution/solve.sh"].content, baseline, root)
        assert done.returncode == 0, done.stderr
        for workspace in (support.materialise(instance, root / "nop"), baseline):
            shipped = support.score_cli(workspace, tests)
            in_process = json.loads(json.dumps(support.score(workspace, instance), sort_keys=True))
            assert shipped == in_process


def test_a_missing_or_wrong_reference_is_a_scorer_fault_and_leaves_no_reward() -> None:
    instance = support.render(0)
    with support.scratch() as root:
        tests = support.install_private_tests(instance, root / "tests", reference_json=False)
        workspace = support.materialise(instance, root)
        done = subprocess.run(
            [sys.executable, "-I", str(tests / "score.py"), str(workspace)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode != 0 and "reward" not in done.stdout
        # a reference whose truth does not belong to its files is a fault too, not a score
        ref = json.loads(instance.files["tests/reference.json"].content)
        ref["paths"] = ref["paths"][:-1]
        (tests / "reference.json").write_text(json.dumps(ref))
        done = subprocess.run(
            [sys.executable, "-I", str(tests / "score.py"), str(workspace)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode != 0 and "reward" not in done.stdout


def test_the_bundle_runs_with_nothing_but_its_own_directory_on_the_path() -> None:
    instance = support.render(support.RICH)
    with support.scratch() as root:
        tests = support.install_private_tests(instance, root / "tests")
        for name in ("json.py", "csv.py", "re.py", "tomllib.py", "sitecustomize.py"):
            (support.materialise(instance, root) / name).write_text("raise SystemExit('planted')\n")
        done = subprocess.run(
            [sys.executable, "-I", str(tests / "score.py"), str(root / "workspace")],
            cwd=root / "workspace",
            env={"PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, done.stderr[-600:]
        assert json.loads(done.stdout)["reward"] == 0  # a correction left undone (and extra files)
    names = sorted(p.removeprefix("tests/") for p in instance.files if p.startswith("tests/"))
    assert names == [
        "correction_verify.py", "engine_layers.py", "engine_model.py", "pipeline_kit_ext.py",
        "pipeline_kit_io.py", "pipeline_kit_parse.py", "pipeline_kit_score.py", "reference.json",
        "scenario_spec.py", "scenario_verify.py", "score.py", "scratch.json", "test.sh",
        "tolerances.json",
    ]  # fmt: skip
