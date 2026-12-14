"""T04c version 5: a line of a changed artifact is preserved only where the alignment keeps it.

The Docker validation of ``cascade-c1d1`` 1.4.0 failed T04c on task ``c1d1-0`` for one case,
``results/growth_stats.json`` line 22: the line ``"n": 24,`` belonged to one group in the baseline
and, in the solution, also to another group whose values the correction changed.  Version 4 judged
a line preserved when its text occurred anywhere in the baseline (``set(baseline.split("\\n"))``), so
it edited the changed group's ``n`` and asked a correct, key-based scorer to call that an unnecessary
modification; the scorer called it what it is, a wrong update, and the gate failed (a false alarm).
Version 5 aligns the solution with the baseline line by line (``edits.preserved_lines``).

The workflow below has one artifact with two equal lines, one of which the solution changes, and a
scorer that judges every value by its key, as the engine's does.

T04c is one gate for every family.  The last tests run it on a real ``fertilizer-pipeline`` task
whose plan version 5 changes too (the verification of the amendment of 1.4.0, N1): version 4 raised
the same false alarm there, on the same kind of line, and version 5 passes it.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from artifact_fixtures import add_contract, mini_solve, set_metadata

from cascadebench.generate import MasterSeed, generate, get_family
from cascadebench.validation import Status, gates_semantic
from cascadebench.validation.artifacts import run_script
from cascadebench.validation.edits import plan_all_edits, preserved_lines

BASELINE = {
    "stats.json": (
        '{\n  "a": {\n    "n": 24,\n    "mean": 10.5\n  },\n'
        '  "b": {\n    "n": 25,\n    "mean": 20.5\n  }\n}\n'
    ),
    "protocol.md": "# Protocol\nEvery plant is measured twice.\n",
}
#: the correction removes one reading of group b: its n becomes 24, the n of group a
SOLVED = {
    "stats.json": (
        '{\n  "a": {\n    "n": 24,\n    "mean": 10.5\n  },\n'
        '  "b": {\n    "n": 24,\n    "mean": 21.25\n  }\n}\n'
    ),
    "protocol.md": BASELINE["protocol.md"],
}
A_N, B_N = 2, 6  # the 0-based lines of the two ``"n": 24,`` of the solution

SCORER = """import json
import sys
from pathlib import Path

BASELINE = json.loads(@@BASELINE@@)
SOLVED = json.loads(@@SOLVED@@)
FLAGS = set(@@FLAGS@@)


def flat(value, path=()):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            out.update(flat(item, (*path, key)))
        return out
    return {path: value}


def facts(files):
    out = {}
    for name, text in files.items():
        try:
            value = json.loads(text) if name.endswith(".json") else {"text": text}
        except (TypeError, ValueError):
            value = {}
        out.update({(name, *key): item for key, item in flat(value).items()})
    return out


directory = Path(sys.argv[1])
read = {}
for name in SOLVED:
    try:
        read[name] = (directory / name).read_text()
    except OSError:
        read[name] = None
candidate, base, solved = facts(read), facts(BASELINE), facts(SOLVED)
if "ignore-a-n" in FLAGS:
    candidate[("stats.json", "a", "n")] = solved[("stats.json", "a", "n")]
same = [k for k in solved if base.get(k) == solved[k]]
changed = [k for k in solved if k not in same]
kept = [k for k in same if candidate.get(k) == solved[k]]
right = [k for k in changed if candidate.get(k) == solved[k]]
metrics = {
    "unnecessary_modification_rate": 0.0 if len(kept) == len(same) else 1.0,
    "preservation_of_unaffected_information": len(kept) / len(same),
    "correction_propagation_completeness": len(right) / len(changed),
    "downstream_artifact_correctness": float(len(right) == len(changed)),
    "stale_artifact_rate": float(all(candidate.get(k) == base[k] for k in changed)),
}
correct = all(candidate.get(k) == v for k, v in solved.items())
print(json.dumps({"reward": int(correct), "metrics": metrics}))
"""


def _task(make_task, *flags: str):
    task = make_task(None)
    scorer = (
        SCORER.replace("@@BASELINE@@", repr(json.dumps(BASELINE)))
        .replace("@@SOLVED@@", repr(json.dumps(SOLVED)))
        .replace("@@FLAGS@@", repr(list(flags)))
    )
    add_contract(task, workspace=BASELINE, solve=mini_solve(SOLVED, BASELINE), scorer=scorer)
    set_metadata(task, correction_required=True)
    return task


def _t04c(make_validator, task):
    return (
        make_validator(task, scorer_timeout_sec=10.0)
        .validate_task(task, ["T04c"])
        .outcome("T04c")
        .result
    )


def _lines(result, name: str) -> set[int]:
    """The 1-based lines of ``name`` that the gate edited."""
    return {row["line"] for row in result.evidence["cases"] if row["case"].startswith(name + ":")}


def test_the_alignment_keeps_a_line_only_at_its_own_place() -> None:
    baseline, solved = BASELINE["stats.json"], SOLVED["stats.json"]
    lines = solved.split("\n")
    assert lines[A_N] == lines[B_N] == '    "n": 24,'
    assert lines[B_N] in baseline.split("\n")  # its text is in the baseline (group a) ...
    kept = preserved_lines(baseline, solved)
    assert A_N in kept and B_N not in kept  # ... but not at its place: group b's n changed
    assert 7 not in kept  # the changed mean
    assert {0, 1, 3, 4, 5, 8, 9, 10} <= kept  # braces, keys, group a, the unchanged rest
    # version 4's membership test planned an edit of group b's n
    old = {e.index for e in plan_all_edits(solved, keep=set(baseline.split("\n")))}
    new = {e.index for e in plan_all_edits(solved, preserved=kept)}
    assert B_N in old and B_N not in new and A_N in new
    assert new == old - {B_N}  # nothing else of the plan moved
    # identical texts: every line is preserved; a text with a line inserted: the rest still is
    assert preserved_lines(baseline, baseline) == set(range(len(baseline.split("\n"))))
    inserted = solved.replace('    "mean": 10.5\n', '    "mean": 10.5,\n    "sd": 1.0\n')
    assert A_N in preserved_lines(baseline, inserted)


def test_t04c_passes_a_key_based_scorer_on_two_equal_lines(make_task, make_validator) -> None:
    result = _t04c(make_validator, _task(make_task))
    assert result.status is Status.PASS, result.evidence.get("problems")
    edited = _lines(result, "stats.json")
    assert A_N + 1 in edited  # the preserved n of group a is edited and detected
    assert B_N + 1 not in edited  # the changed n of group b is no unnecessary modification
    assert all(row["reward"] == 0 and row["moved_metrics"] for row in result.evidence["cases"])


def test_version_4_raised_a_false_alarm_on_the_same_task(
    make_task, make_validator, monkeypatch: pytest.MonkeyPatch
) -> None:
    def membership(baseline: str, solved: str) -> set[int]:  # what version 4 judged preserved
        keep = set(baseline.split("\n"))
        return {i for i, line in enumerate(solved.split("\n")) if line in keep}

    monkeypatch.setattr(gates_semantic, "preserved_lines", membership)
    result = _t04c(make_validator, _task(make_task))
    assert result.status is Status.FAIL
    [problem] = result.evidence["problems"]  # only the changed n of group b, as on c1d1-0
    assert problem.startswith(f"stats.json:line{B_N + 1}#"), problem
    assert problem.endswith(
        "reward withheld but no documented "
        "unnecessary_modification_rate/preservation_of_unaffected_information metric moved"
    )


def test_a_real_edit_of_a_preserved_line_still_counts(make_task, make_validator) -> None:
    result = _t04c(make_validator, _task(make_task, "ignore-a-n"))
    assert result.status is Status.FAIL
    assert any(
        p.startswith(f"stats.json:line{A_N + 1}#") and "earned reward 1" in p
        for p in result.evidence["problems"]
    ), result.evidence["problems"]


def test_the_gate_version_moved_with_the_semantic_change() -> None:
    from cascadebench.validation.model import REGISTRY

    gate = next(g for g in REGISTRY if g.id == "T04c")
    assert gate.version == 5
    assert "keeps it in place" in gate.how


# --------------------------------------------------------------------------- a family sharing the gate

#: the public master seed of the regression pool in which the verification of the amendment found
#: the false alarm on ``fertilizer-pipeline`` (its tasks 16 and 38 failed version 4)
PIPELINE_SEED = MasterSeed("vgr-1213", 20261314, public=True)
STATS = "results/growth_stats.json"
N_LINE = 27  # 0-based: line 28 of the solved statistics, the ``n`` of ``fertilizer_b``


def _membership(baseline: str, solved: str) -> set[int]:
    """What version 4 judged preserved: any line whose text occurs somewhere in the baseline."""
    keep = set(baseline.split("\n"))
    return {i for i, line in enumerate(solved.split("\n")) if line in keep}


@pytest.fixture(scope="module")
def pipeline_task(scratch: Path) -> Path:
    """Correction task 16 of ``fertilizer-pipeline`` in that pool (generated in a tenth of a second)."""
    root = scratch / f"t04c-pipeline-{uuid.uuid4().hex[:6]}"
    result = generate(get_family("fertilizer-pipeline"), PIPELINE_SEED, range(16, 17), root)
    [outcome] = result.outcomes
    assert "correction_required = true" in (outcome.task_dir / "task.toml").read_text()
    return outcome.task_dir


def test_a_pipeline_statistic_that_the_solution_changes_is_not_kept(
    pipeline_task: Path, workspace: Path
) -> None:
    """The correction removes eight readings of ``fertilizer_b``: its ``n`` goes from 32 to 24, the
    ``n`` of another group of the baseline.  Version 4 would edit it as a kept line; version 5
    does not, and nothing else of the artifact's plan moves."""
    solved_dir = workspace / "solved"
    (solved_dir).mkdir()
    baseline_dir = pipeline_task / "environment" / "workspace"
    for path in baseline_dir.rglob("*"):
        if path.is_file():
            target = solved_dir / path.relative_to(baseline_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    done = run_script(
        pipeline_task / "solution" / "solve.sh", solved_dir, work=workspace, timeout_s=120
    )
    assert done.returncode == 0, done.stderr_tail()
    baseline = (baseline_dir / STATS).read_text()
    solved = (solved_dir / STATS).read_text()
    lines, old_lines = solved.split("\n"), baseline.split("\n")
    assert lines[N_LINE] == '      "n": 24,' and old_lines[N_LINE] == '      "n": 32,'
    assert lines[N_LINE - 2] == old_lines[N_LINE - 2] == '    "fertilizer_b": {'
    assert lines[N_LINE] in old_lines  # its text is another group's n in the baseline
    kept = preserved_lines(baseline, solved)
    assert N_LINE in _membership(baseline, solved) and N_LINE not in kept
    old = {e.index for e in plan_all_edits(solved, preserved=_membership(baseline, solved))}
    new = {e.index for e in plan_all_edits(solved, preserved=kept)}
    assert N_LINE in old and N_LINE not in new and new <= old


def test_version_4_raised_the_false_alarm_on_a_pipeline_task_and_version_5_passes_it(
    pipeline_task: Path, make_validator, monkeypatch: pytest.MonkeyPatch
) -> None:
    def t04c():
        validator = make_validator(pipeline_task, scorer_timeout_sec=60.0)
        return validator.validate_task(pipeline_task, ["T04c"]).outcome("T04c").result

    result = t04c()
    assert result.status is Status.PASS, result.evidence.get("problems")
    assert N_LINE + 1 not in _lines(result, STATS)
    monkeypatch.setattr(gates_semantic, "preserved_lines", _membership)
    old = t04c()
    assert old.status is Status.FAIL
    [problem] = old.evidence["problems"]  # the n of fertilizer_b only, as on c1d1-0
    assert problem.startswith(f"{STATS}:line{N_LINE + 1}#"), problem
    assert "no documented unnecessary_modification_rate" in problem
    assert len(old.evidence["cases"]) == len(result.evidence["cases"]) + 1
