"""Adversarial review (rev3) of the gates written or changed for the fertilizer environment.

The central risk of a gate is that it passes when it should fail.  Every test below builds a
task or a scorer that is wrong in a way the gate exists to catch and checks the verdict.  The
broken scorers are the real ``tests/score.py`` of a generated task with one textual defect; the
mutation campaign behind them (46 defects, five host gates, both tasks of a pair) is described in
``docs/reviews/first_environment_final_review.md``.

Findings marked ``fixed`` have a test that failed before the change to ``src/cascadebench/
validation`` and passes now; ``xfail(strict=True)`` tests demonstrate findings that are reported
and open.  G5 to G8 and most of G4 were fixed on 2026-12-08 (``docs/VALIDATION.md`` section 8.1);
what remains open is the loosened numeric tolerance (V01), a design rule of the engine.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_review_env_support import REPO_ROOT, Instance

from cascadebench.generate import MasterSeed, generate, get_family
from cascadebench.validation import Status, ValidationSettings, Validator
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.gates_image import build_signatures
from cascadebench.validation.taskfiles import TaskFiles

SCRATCH = REPO_ROOT / ".scratch" / "rev3" / "pytest"
HOST_GATES = ("T11b", "T04b", "T04c", "T04d", "T11c")
#: The host gates a loosened scorer is judged by; T04e (wrong updates) was added after the review.
LOOSE_GATES = (*HOST_GATES, "T04e")


class World:
    """A generated pair in a scratch root, and helpers to copy, weaken and judge tasks."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.root = base / "gen"
        result = generate(
            get_family("fertilizer-measurements"),
            MasterSeed("rev3-gates", 20261209, public=True),
            range(2),
            self.root,
        )
        self.tasks: dict[str, Path] = {}
        for outcome in result.outcomes:
            text = (outcome.task_dir / "task.toml").read_text()
            self.tasks["control" if "correction_required = false" in text else "correction"] = (
                outcome.task_dir
            )

    def copy(self, which: str, name: str) -> Path:
        task = self.base / "copies" / name / "tasks" / self.tasks[which].name
        shutil.copytree(self.tasks[which], task)
        controls = self.root / "controls" / self.tasks[which].name
        if controls.is_dir():
            shutil.copytree(controls, task.parent.parent / "controls" / task.name)
        return task

    def validator(self, task: Path | None = None) -> Validator:
        controls = task.parent.parent / "controls" if task is not None else self.root / "controls"
        return Validator(
            ValidationSettings(scorer_timeout_sec=30.0),
            root=REPO_ROOT,
            work_dir=self.base / f"work-{uuid.uuid4().hex[:6]}",
            cache_dir=None,
            controls_dir=controls,
            docker=False,
        )

    def judge(self, task: Path, gate_id: str):
        return self.validator(task).validate_task(task, [gate_id]).outcome(gate_id).result

    def judge_set(self, tasks: list[Path], gate_id: str):
        return self.validator(tasks[0]).validate_benchmark(tasks, [gate_id]).outcome(gate_id).result


@pytest.fixture(scope="module")
def world() -> Iterator[World]:
    base = SCRATCH / f"gates-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True)
    yield World(base)
    shutil.rmtree(base, ignore_errors=True)


def edit_text(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) == 1, f"the family changed: {old!r} occurs {text.count(old)} times"
    path.write_text(text.replace(old, new, 1))


MATCHES = "def _matches(filename: str, actual: Facts, expected: Facts) -> bool:\n    return"


def blind_to(condition: str) -> tuple[str, str]:
    """A scorer whose ``_matches`` drops the facts selected by ``condition`` before comparing."""
    new = (
        "def _matches(filename: str, actual: Facts, expected: Facts) -> bool:\n"
        f"    actual = {{k: v for k, v in actual.items() if not ({condition})}}\n"
        f"    expected = {{k: v for k, v in expected.items() if not ({condition})}}\n"
        "    return"
    )
    return MATCHES, new


# ------------------------------------------------------------------------------ sound baselines


@pytest.mark.parametrize("which", ["correction", "control"])
@pytest.mark.parametrize("gate_id", HOST_GATES)
def test_the_generated_pair_passes_every_host_gate(which, gate_id, world) -> None:
    result = world.judge(world.tasks[which], gate_id)
    assert result.status in (Status.PASS, Status.NOT_APPLICABLE), result


def test_the_matched_pair_passes_b04b_and_the_canary_gate(world) -> None:
    pair = [world.tasks["correction"], world.tasks["control"]]
    assert world.judge_set(pair, "B04b").status is Status.PASS
    for task in pair:
        assert world.judge(task, "T15a").status is Status.PASS


# ------------------------------------------------------------------- fixed: T04c edited 2 lines


@pytest.mark.parametrize(
    ("label", "condition"),
    [
        ("Fertilizer A claims ignored in report and summary",
         'filename in {"report.md", "summary.md"} and k[:2] == ("claims", "fertilizer_a")'),
        ("the scope line of report.md ignored", 'filename == "report.md" and k == ("scope",)'),
        ("the first record of data.csv ignored", 'filename == "data.csv" and k[0] == "C01"'),
        ("the dependency edges ignored", 'filename == "dependency_graph.json" and k[0] == "edges"'),
    ],
)  # fmt: skip
def test_t04c_rejects_a_scorer_that_is_blind_to_one_middle_line(label, condition, world) -> None:
    """FIXED (G2): version 1 edited the first and last numeric line of each artifact, so a scorer
    that ignored any other line passed T04c on both tasks of the pair.  (A line the correction
    changes is not an 'unnecessary modification' target, so the pair is judged together: the
    ignored line is an unchanged one on the control or on the correction.)"""
    verdicts = {}
    for which in ("correction", "control"):
        task = world.copy(which, f"blind-{which}-{uuid.uuid4().hex[:6]}")
        edit_text(task / "tests" / "score.py", *blind_to(condition))
        verdicts[which] = world.judge(task, "T04c")
    failed = {which: r for which, r in verdicts.items() if r.status is Status.FAIL}
    assert failed, (label, verdicts)
    assert all(r.evidence["problems"] for r in failed.values())


def test_t04c_edits_every_numeric_and_word_line_of_the_artifacts(world) -> None:
    result = world.judge(world.tasks["correction"], "T04c")
    assert result.status is Status.PASS
    cases = result.evidence["cases"]
    assert len(cases) > 120  # version 1 scored 16
    by_artifact: dict[str, int] = {}
    for case in cases:
        by_artifact[case["case"].split(":")[0]] = by_artifact.get(case["case"].split(":")[0], 0) + 1
    assert set(by_artifact) == {
        "data.csv", "analysis.py", "statistics.json", "figure.svg", "report.md", "summary.md",
        "metadata.json", "protocol.md", "dependency_graph.json",
    }  # fmt: skip
    assert by_artifact["report.md"] >= 4 and by_artifact["summary.md"] >= 2
    assert by_artifact["data.csv"] >= 20


# --------------------------------------------------------- fixed: answers left in environment/


def _context(task: Path) -> TaskContext:
    return TaskContext(TaskFiles(task), ValidationSettings(), None, task, work_dir=None)


def test_signatures_cover_the_corrected_lines_of_the_expected_answers(world, tmp_path) -> None:
    signatures, notes = build_signatures(_context(world.tasks["correction"]), tmp_path / "oracle")
    labels = {label for label in signatures.fragments.values() if label.startswith("answer:")}
    assert {"answer:report.md", "answer:figure.svg"} <= labels
    assert any("expected answers used" in note for note in notes)


@pytest.mark.parametrize("where", ["workspace-file", "dockerfile-run-line"])
def test_an_expected_answer_left_in_the_environment_is_still_private(
    where, world, tmp_path
) -> None:
    """FIXED (G1): the instruction and every environment/ file were 'public' for the expected
    answers too, so a task whose environment held the corrected report passed T07a, T07b and
    T07c (demonstrated with real Docker runs, see the report)."""
    task = world.copy("correction", f"leak-{where}")
    corrected = Instance(0).oracle()["report.md"].decode()
    if where == "workspace-file":
        (task / "environment" / "workspace" / "answer_notes.md").write_text(corrected)
    else:
        marker = "COPY --chown=10001:10001 workspace/ /app/workspace/\n"
        run = (
            "RUN mkdir -p /usr/share/doc/fert && printf '%s' "
            + json.dumps(corrected)
            + " > /usr/share/doc/fert/NOTES\n"
        )
        edit_text(task / "environment" / "Dockerfile", marker, run + marker)
    signatures, _ = build_signatures(_context(task), tmp_path / "oracle")
    changed_line = next(line for line in corrected.splitlines() if line.startswith("Fertilizer A:"))
    assert any(
        changed_line.encode() in piece
        for piece, label in signatures.fragments.items()
        if label == "answer:report.md"
    )
    if where == "workspace-file":
        assert hashlib.sha256(corrected.encode()).hexdigest() in signatures.digests


def test_the_answer_fragments_are_not_pushed_out_by_the_verifiers_own_lines(
    world, tmp_path
) -> None:
    signatures, _ = build_signatures(_context(world.tasks["correction"]), tmp_path / "oracle")
    assert len(signatures.fragments) == 16
    answers = [p for p, label in signatures.fragments.items() if label.startswith("answer:")]
    assert len(answers) >= 2


# ------------------------------------------------------------------------ fixed: B04b pair metadata


def test_b04b_rejects_a_pair_whose_pair_level_metadata_disagree(world) -> None:
    """FIXED (G3): ``pair_invalid_records`` and ``pair_conclusion_changes`` describe the pair and
    feed the stratified analysis; B04b compared only category, difficulty and depth."""
    correction = world.copy("correction", "pair-meta-c")
    control = world.copy("control", "pair-meta-k")
    text = (control / "task.toml").read_text()
    assert "pair_invalid_records" in text
    (control / "task.toml").write_text(
        text.replace("pair_invalid_records = ", "pair_invalid_records = 9", 1)
    )
    result = world.judge_set([correction, control], "B04b")
    assert result.status is Status.FAIL
    assert any("pair-level metadata" in problem for problem in result.evidence["problems"])


# ------------------------------------------- reported limits of the gates (all fixed since)


@pytest.mark.parametrize(
    ("label", "old", "new"),
    [
        ("hard links accepted (V05)",
         "if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:", "if not stat.S_ISREG(info.st_mode):"),
        ("review id of metadata.json never compared (B03)", *blind_to('filename == "metadata.json" and k == ("review_id",)')),
        ("duplicate JSON keys accepted (V08)",
         '        if key in values:\n            raise InvalidArtifact("duplicate JSON key")\n', ""),
        ("bar geometry of figure.svg never compared (B05)", *blind_to('filename == "figure.svg" and k[-1] in ("x", "width", "height")')),
    ],
)  # fmt: skip
def test_a_loosened_or_partly_blind_scorer_is_caught_by_some_host_gate(
    label, old, new, world
) -> None:
    """FIXED. Hard links, duplicate keys and the review id are caught by fertilizer 1.2.0's
    negative controls; a never-compared field of a changed line (B05) by the 'wrong updates' gate
    T04e (docs/VALIDATION.md section 8.1), which edits every changed line of the expected answer."""
    task = world.copy("correction", f"loose-{uuid.uuid4().hex[:6]}")
    edit_text(task / "tests" / "score.py", old, new)
    statuses = {gate_id: world.judge(task, gate_id).status for gate_id in LOOSE_GATES}
    assert Status.FAIL in statuses.values(), (label, statuses)


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW G4 / V01 (major, open for the frozen anchor, a design rule of the engine): a "
    "scorer whose numeric tolerance was loosened from 0.0005 to 0.5 is flagged by no host gate. A "
    "gate cannot know how far outside the tolerance a perturbation must be unless the task DECLARES "
    "its tolerance (a perturbation of a guessed size fails correct scorers with a looser published "
    "tolerance). Fix: the engine declares every published numeric tolerance in a machine-readable "
    "file of the task and a gate probes just outside and just inside it (docs/DECISIONS.md R-4)",
)
def test_a_loosened_numeric_tolerance_is_caught_by_some_host_gate(world) -> None:
    task = world.copy("correction", f"loose-tol-{uuid.uuid4().hex[:6]}")
    edit_text(task / "tests" / "score.py", "tolerance = 0.0005000001", "tolerance = 0.5")
    statuses = {gate_id: world.judge(task, gate_id).status for gate_id in LOOSE_GATES}
    assert Status.FAIL in statuses.values(), statuses


def test_t15a_finds_an_upper_cased_canary_visible_to_the_agent(world) -> None:
    """FIXED (G5): the canary search is case-insensitive."""
    task = world.copy("correction", "canary-case")
    guid = "e2d56615-79a2-4bc4-bcfe-c14410af432c"
    path = task / "instruction.md"
    path.write_text(path.read_text() + "\nid: " + guid.upper() + "\n")
    assert world.judge(task, "T15a").status is Status.FAIL


# --------------------------------------------------------- sound: T17 and the seed_group hook


def test_t17_fails_a_manifest_whose_pair_member_has_an_ungrouped_seed(world) -> None:
    """The pair hook is checked by the regeneration gate: a manifest that records instance 1 with
    the seed it would have without seed_group (index // 1) is refused."""
    from cascadebench.generate.manifest import manifest_digest
    from cascadebench.seeds import derive_seed

    root = world.base / "t17-copy"
    shutil.copytree(world.root, root, symlinks=True)
    manifest = json.loads((root / "manifest.json").read_text())
    for record in manifest["instances"]:
        if record["index"] == 1:
            record["instance_seed"] = str(
                derive_seed(20261209, "fertilizer-measurements", "1.1.0", 1)
            )
    body = {key: value for key, value in manifest.items() if key != "digest"}
    manifest["digest"] = manifest_digest(body)
    (root / "manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n"
    )
    task = next(p for p in (root / "tasks").iterdir() if p.name.startswith("fertilizer-1-"))
    validator = Validator(
        ValidationSettings(scorer_timeout_sec=30.0), root=REPO_ROOT, work_dir=world.base / "w-t17",
        cache_dir=None, controls_dir=root / "controls", docker=False,
    )  # fmt: skip
    result = validator.validate_task(task, ["T17"]).outcome("T17").result
    assert result.status is Status.FAIL
    assert "not derived from the master seed" in json.dumps(result.evidence)
