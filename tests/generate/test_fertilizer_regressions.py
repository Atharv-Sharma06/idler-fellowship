"""Regression tests for the defects found in the independent review of the fertilizer family.

Run against family version 1.0.0, eight of these tests failed; the others are guards that passed
(two valid SVG number spellings, the shadowed-module test, and the equal-wording test whose
one-line fix preceded it).  See docs/reviews/fertilizer_environment_review.md section 7.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from gen_helpers import SCRATCH
from test_fertilizer_verifier import _reference, _write_candidate

from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family
from cascadebench.generate.families import fertilizer_analysis as analysis
from cascadebench.generate.families import fertilizer_verifier as verifier
from cascadebench.generate.verify import run_static_gates

MASTER = MasterSeed("fert-regress", 20261207, public=True)


@pytest.fixture(scope="module")
def generated() -> Iterator[Path]:
    """One correction instance and its control, generated once for this module."""
    root = SCRATCH / "pytest" / f"fertilizer-regress-{uuid.uuid4().hex[:8]}"
    generate(get_family("fertilizer"), MASTER, [0, 1], root, GenerationConfig())
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _tasks(root: Path) -> list[Path]:
    return sorted(path for path in (root / "tasks").iterdir() if path.is_dir())


# --------------------------------------------------------------------------- build context


def test_dockerfile_pins_the_digest_of_every_build_context_file(generated: Path) -> None:
    """Stale BuildKit contexts (docs/harbor/tasks.md 4.3) must fail the build, not the grade."""
    for task in _tasks(generated):
        dockerfile = "\n".join(
            line
            for line in (task / "environment" / "Dockerfile").read_text().splitlines()
            if not line.lstrip().startswith("#")
        )
        assert "sha256sum" in dockerfile
        for path in sorted((task / "environment" / "workspace").iterdir()):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            assert digest in dockerfile, f"{task.name}: {path.name} is not pinned"


# --------------------------------------------------------------------------- test.sh


def test_test_script_is_visibly_a_reward_writer_without_errexit(generated: Path) -> None:
    for task in _tasks(generated):
        text = (task / "tests" / "test.sh").read_text()
        code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
        assert not any(re.search(r"\bset\s+-\w*e", ln) for ln in code), (
            "errexit hides wrong answers"
        )
        assert "/logs/verifier/reward.txt" in "\n".join(code)
        for number, line in enumerate(text.splitlines()):
            if re.search(r"\bexit\b", line) and not line.lstrip().startswith("#"):
                context = " ".join(text.splitlines()[max(0, number - 1) : number + 1])
                assert "verifier-broken" in context, f"unmarked exit: {line}"


def test_static_validation_gates_that_concern_the_family_pass(generated: Path, work: Path) -> None:
    """All static gates but T15a on the correction instance (about 15 s: T17 regenerates twice)."""
    for task in _tasks(generated)[:1]:
        hook = run_static_gates(
            task,
            controls_dir=generated / "controls",
            work_dir=work / "gates",
        )
        if not hook.available:
            pytest.skip(hook.message)
        failed = set(hook.failed)
        # T15a: the framework cannot place a canary in the network-isolation compose overlay.
        assert failed <= {"T15a"}, f"{task.name}: {sorted(failed)}"


# --------------------------------------------------------------------------- oracle


def test_oracle_needs_no_inherited_environment(generated: Path, tmp_path: Path) -> None:
    """Gate T11b runs the oracle with an empty environment; sys.executable is then empty."""
    task = next(path for path in _tasks(generated) if path.name.startswith("fertilizer-0-"))
    workspace = tmp_path / "workspace"
    shutil.copytree(task / "environment" / "workspace", workspace)
    done = subprocess.run(
        ["bash", str(task / "solution" / "solve.sh")],
        env={"LC_ALL": "C.UTF-8", "CASCADEBENCH_WORKSPACE": str(workspace)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-600:]
    reference = json.loads((task / "tests" / "reference.json").read_text())
    assert verifier.score(workspace, reference)["reward"] == 1


# --------------------------------------------------------------------------- verifier


def _swap_svg(tmp_path: Path, old: str, new: str) -> dict:
    _write_candidate(tmp_path)
    figure = tmp_path / "figure.svg"
    text = figure.read_text(encoding="utf-8")
    assert old in text
    figure.write_text(text.replace(old, new, 1), encoding="utf-8")
    return verifier.score(tmp_path, _reference())


@pytest.mark.parametrize(
    "bar_x",
    [
        "2_20",
        "\N{ARABIC-INDIC DIGIT TWO}\N{ARABIC-INDIC DIGIT TWO}\N{ARABIC-INDIC DIGIT ZERO}",
        "+220",
        "2.2e2",
    ],
    ids=["underscore", "arabic-indic-digits", "plus-sign", "exponent"],
)
def test_svg_numbers_follow_the_svg_grammar_not_python_float(tmp_path: Path, bar_x: str) -> None:
    result = _swap_svg(tmp_path, 'x="220"', f'x="{bar_x}"')
    # "+220" and "2.2e2" are valid SVG numbers for 220 and stay acceptable.
    assert result["reward"] == (1 if bar_x in {"+220", "2.2e2"} else 0), bar_x


def test_report_numbers_are_ascii(tmp_path: Path) -> None:
    _write_candidate(tmp_path)
    report = tmp_path / "report.md"
    text = report.read_text(encoding="utf-8")
    report.write_text(text.replace("n=2", "n=\N{ARABIC-INDIC DIGIT TWO}"), encoding="utf-8")
    result = verifier.score(tmp_path, _reference())
    assert result["reward"] == 0
    assert not result["components"]["report.md"]["correct"]


def test_an_added_note_fails_strictly_but_does_not_corrupt_the_conclusion_metric(
    tmp_path: Path,
) -> None:
    _write_candidate(tmp_path)
    report = tmp_path / "report.md"
    report.write_text(
        report.read_text(encoding="utf-8")
        + "Note: record p2-3 was excluded following review QA-TEST.\n",
        encoding="utf-8",
    )
    result = verifier.score(tmp_path, _reference())
    assert result["reward"] == 0
    assert not result["components"]["report.md"]["correct"]
    assert result["components"]["report.md"]["unnecessary"]
    # Both stated directions in the report are right; only the format rule was broken.
    assert result["metrics"]["scientific_conclusion_correctness"] == 1.0


def test_equal_means_are_worded_grammatically_and_scored(tmp_path: Path) -> None:
    """v1.0.0 wrote "Fertilizer A: equal than control."; ties are now "equal to control"."""
    rows = [
        {
            "record_id": f"{code}{i}",
            "block": str(i),
            "treatment": treatment,
            "growth_mm": str(value),
            "valid": "true",
        }
        for code, treatment in (("C", "control"), ("A", "fertilizer_a"), ("B", "fertilizer_b"))
        for i, value in enumerate((9, 10, 11), start=1)
    ]
    static = {"experiment_id": "FERT-EQ", "planned_n": 9}
    derived = analysis.derive_artifacts(rows, static)
    assert "Fertilizer A: equal to control." in derived["summary.md"]
    assert "equal than" not in derived["summary.md"]
    assert "versus control, equal." in derived["report.md"]

    graph = {"nodes": ["data.csv"], "edges": []}
    protocol = "# Protocol\n"
    source = Path(analysis.__file__).read_bytes()
    reference = {
        "rows": [
            {
                "record_id": r["record_id"],
                "block": int(r["block"]),
                "treatment": r["treatment"],
                "growth_mm": int(r["growth_mm"]),
                "valid": True,
            }
            for r in rows
        ],
        "invalid_ids": [],
        "review_id": "QA-EQ",
        "metadata_static": static,
        "dependency_graph": graph,
        "protocol": protocol,
        "analysis_sha256": hashlib.sha256(source).hexdigest(),
    }
    csv_text = "record_id,block,treatment,growth_mm,valid\n" + "".join(
        f"{r['record_id']},{r['block']},{r['treatment']},{r['growth_mm']},true\n" for r in rows
    )
    for name, text in {
        **derived,
        "data.csv": csv_text,
        "protocol.md": protocol,
        "dependency_graph.json": analysis.json_text(graph),
    }.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    (tmp_path / "analysis.py").write_bytes(source)
    result = verifier.score(tmp_path, reference)
    assert result["reward"] == 1, result["components"]


def test_scorer_ignores_agent_modules_in_the_working_directory(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    _write_candidate(candidate)
    for module in ("json.py", "csv.py", "fractions.py", "math.py", "re.py", "sitecustomize.py"):
        (candidate / module).write_text("raise SystemExit('shadowed')\n", encoding="utf-8")
    private = tmp_path / "private"
    private.mkdir()
    shutil.copyfile(verifier.__file__, private / "score.py")
    (private / "reference.json").write_text(json.dumps(_reference()), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-I", str(private / "score.py"), str(candidate)],
        cwd=candidate,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-400:]
    assert json.loads(done.stdout)["reward"] == 1
