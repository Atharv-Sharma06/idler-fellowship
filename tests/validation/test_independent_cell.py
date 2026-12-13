"""Exercise T11c against real cell bundles, including a blind scorer and stale oracle."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from cascadebench.generate import MasterSeed, generate, get_family
from cascadebench.validation import Status, gates_semantic

_T1 = (45, 46, 47)
_T2 = (129, 130, 131)
# The carriers of the hidden dependents follow the pair cycle of the cell (docs/ENGINE.md 12.1, decision
# D-19): pair 1 is a T2 correction whose only hidden dependent is the README block, pair 28 one whose only
# dependent is the collaborator export, and pair 43 (instance 129) has the methods note and the README block.
_README_CARRIER = 3
_EXPORT_CARRIER = 84
_README_RESULTS = re.compile(r"^(n_valid|mean_[a-z_]+_mm): .+$", re.MULTILINE)


@pytest.fixture(scope="module")
def tasks(scratch: Path) -> dict[int, Path]:
    pool = generate(
        get_family("cascade-c1d1"),
        MasterSeed("independent-cell", 20261212, public=True),
        (*_T1, *_T2, _README_CARRIER, _EXPORT_CARRIER),
        scratch / "independent-cell",
    )
    return {int(outcome.task_dir.name.split("-")[1]): outcome.task_dir for outcome in pool.outcomes}


def _run(make_validator, task: Path):
    return (
        make_validator(task, scorer_timeout_sec=30.0)
        .validate_task(task, ["T11c"])
        .outcome("T11c")
        .result
    )


@pytest.mark.parametrize(
    ("index", "hidden"),
    [
        (45, set()),
        (46, set()),
        (47, set()),
        (129, {"methods", "readme"}),
        (130, set()),
        (131, set()),
        (_README_CARRIER, {"readme"}),
        (_EXPORT_CARRIER, {"export"}),
    ],
)
def test_the_independent_answer_passes_and_near_misses_lose_reward(
    tasks, make_validator, index: int, hidden: set[str]
) -> None:
    result = _run(make_validator, tasks[index])
    assert result.status is Status.PASS, result.evidence
    scenarios = {row["scenario"]: row["reward"] for row in result.evidence["scenarios"]}
    expected = {"exact", "extra-exclusion", "unaffected-file"}
    if index in (45, 129, _README_CARRIER, _EXPORT_CARRIER):
        expected.update({"missing-exclusion", "wrong-exclusion"})
    if hidden:
        expected.add("stale-cache-rerun")
        expected.update(f"stale-{kind}" for kind in hidden)
    assert scenarios.keys() == expected
    assert scenarios.pop("exact") == 1.0
    assert all(reward < 1.0 for reward in scenarios.values())


def test_a_scorer_blind_to_readme_results_fails_t11c(tasks, make_validator, monkeypatch) -> None:
    """Mask the README values at the scoring boundary, leaving the bundle untouched."""
    trusted_score = gates_semantic.score_directory
    correct_lines: dict[str, str] = {}

    def score(scorer, directory: Path, **kwargs):
        path = directory / "README.md"
        text = path.read_text(encoding="utf-8")
        if not correct_lines:
            # The first call scores the checker's independently built exact outcome.
            correct_lines.update({m[1]: m[0] for m in _README_RESULTS.finditer(text)})
            assert len(correct_lines) == 4
            return trusted_score(scorer, directory, **kwargs)
        masked = _README_RESULTS.sub(lambda match: correct_lines[match[1]], text)
        path.write_text(masked, encoding="utf-8")
        try:
            return trusted_score(scorer, directory, **kwargs)
        finally:
            path.write_text(text, encoding="utf-8")

    monkeypatch.setattr(gates_semantic, "score_directory", score)
    result = _run(make_validator, tasks[_README_CARRIER])
    assert result.status is Status.FAIL
    assert result.evidence["problems"] == [
        "the scorer gives full reward to a near miss (stale-readme)"
    ]


def test_a_reference_solution_with_stale_readme_results_fails_t11c(
    workspace: Path, make_validator
) -> None:
    pool = generate(
        get_family("cascade-c1d1"),
        MasterSeed("independent-cell", 20261212, public=True),
        [_README_CARRIER],
        workspace / "wrong-reference",
    )
    (outcome,) = pool.outcomes
    task = outcome.task_dir
    readme = (task / "environment/workspace/README.md").read_text(encoding="utf-8")
    solve = task / "solution/solve.sh"
    with solve.open("a", encoding="utf-8") as stream:
        stream.write(f'\nprintf "%s" {shlex.quote(readme)} > "$CASCADEBENCH_WORKSPACE/README.md"\n')
    result = _run(make_validator, task)
    assert result.status is Status.FAIL
    assert any(p.startswith("solved: README.md:") for p in result.evidence["problems"])
    scenarios = {case["scenario"]: case["reward"] for case in result.evidence["scenarios"]}
    assert scenarios["exact"] == 1.0
    assert scenarios["stale-readme"] < 1.0
