"""T11b: the artifact scorer is fuzzed, and every defect of a scorer is caught.

Every fault below is a one-line change of the hardened scorer in ``artifact_fixtures``; the
gate must fail it for the stated reason, and the hardened scorer must pass with positive
evidence.  The corruption generator is also tested on its own: a payload that equals the
trusted artifact apart from whitespace must never be demanded to fail (the original defect of
the gate, found with a two-byte artifact whose "truncated" form was the same integer).
"""

from __future__ import annotations

import shutil
import stat
from pathlib import Path

import pytest
from artifact_fixtures import (
    ROBUST_SCORER,
    VALUE_SOLVE,
    add_contract,
)

from cascadebench.validation import Status
from cascadebench.validation.artifacts import detect_contract
from cascadebench.validation.corruptions import Case, Skip, generate_cases

TIMEOUT = 4.0


def _build(task, scorer=ROBUST_SCORER, solve=VALUE_SOLVE, workspace=None):
    shutil.rmtree(task / "environment" / "workspace", ignore_errors=True)
    add_contract(task, workspace=workspace or {"value.json": "0\n"}, solve=solve, scorer=scorer)
    return task


def _task(make_task, scorer=ROBUST_SCORER, solve=VALUE_SOLVE, workspace=None):
    return _build(make_task(None), scorer, solve, workspace)


def _gate(make_validator, task, **settings):
    validator = make_validator(task, scorer_timeout_sec=TIMEOUT, **settings)
    return validator.validate_task(task, ["T11b"]).outcome("T11b")


def _with(old: str, new: str) -> str:
    assert old in ROBUST_SCORER, old
    return ROBUST_SCORER.replace(old, new)


FAULTS = {
    "always-zero": (
        "print('{\"reward\": 0}')",
        "did not award full reward",
    ),
    "always-full": (
        "print('{\"reward\": 1}')",
        "full reward for a corrupted submission",
    ),
    "nan-reward": (
        "print('{\"reward\": NaN}')",
        "did not award full reward",
    ),
    "boolean-reward": (
        "print('{\"reward\": true}')",
        "did not award full reward",
    ),
    "uncaught-errors": (
        _with("except (ValueError, OSError, RecursionError):", "except KeyError:"),
        "scorer exited",
    ),
    "hangs-on-named-pipe": (
        _with("os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK", "os.O_RDONLY | os.O_NOFOLLOW"),
        "named-pipe: timed out",
    ),
    "follows-symlinks": (
        _with("os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK", "os.O_RDONLY | os.O_NONBLOCK"),
        "symlink-to-correct-content: full reward",
    ),
    "recursion-crash": (
        _with("info.st_size > 4096", "info.st_size > 10**9")
        .replace("stream.read(4097)", "stream.read()")
        .replace("except (ValueError, OSError, RecursionError):", "except (ValueError, OSError):"),
        "json-deep-nesting: scorer exited",
    ),
    "evaluates-candidate-strings": (
        _with(
            "except (ValueError, OSError, RecursionError):\n    data = None",
            "except (ValueError, OSError, RecursionError):\n    data = None\n"
            "if isinstance(data, dict) and isinstance(data.get('value'), str):\n"
            "    data = eval(data['value'])",
        ),
        "the scorer executed candidate data",
    ),
}


def test_hardened_scorer_passes_with_positive_evidence(make_task, make_validator) -> None:
    task = _task(make_task)
    outcome = _gate(make_validator, task)
    result = outcome.result
    assert result.status is Status.PASS, result
    evidence = result.evidence
    assert evidence["cases"] >= 25
    assert set(evidence["by_group"]) == {
        "inventory",
        "type",
        "encoding",
        "structure",
        "executable",
        "variation",
    }
    # One artifact: a hard link to "different content" cannot be made, and that is listed.
    assert {s["case"] for s in evidence["skipped"]} == {"value.json:hard-link-to-wrong-content"}
    assert not result.cacheable
    assert (task / "environment" / "workspace" / "value.json").read_text() == "0\n"


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_every_scorer_defect_fails_the_gate(fault, make_task, make_validator) -> None:
    scorer, expected = FAULTS[fault]
    result = _gate(make_validator, _task(make_task, scorer=scorer)).result
    assert result.status is Status.FAIL, result
    text = result.message + " " + " ".join(result.evidence.get("problems", []))
    assert expected in text, text


def test_a_scorer_that_ignores_an_artifact_fails(make_task, make_validator) -> None:
    workspace = {"value.json": "0\n", "note.json": '{"keep": 1}\n'}
    result = _gate(make_validator, _task(make_task, workspace=workspace)).result
    # The robust scorer reads only value.json: replacing note.json by garbage earns full credit.
    assert result.status is Status.FAIL, result
    problems = result.evidence["problems"]
    assert any(p.startswith("note.json:garbage-bytes") for p in problems), problems
    assert not any(p.startswith("value.json:") for p in problems), problems


def test_an_existence_only_scorer_fails(make_task, make_validator) -> None:
    scorer = (
        "import sys\nfrom pathlib import Path\nimport json\n"
        "print(json.dumps({'reward': float((Path(sys.argv[1]) / 'value.json').exists())}))\n"
    )
    result = _gate(make_validator, _task(make_task, scorer=scorer)).result
    assert result.status is Status.FAIL
    assert any("garbage-bytes" in p for p in result.evidence["problems"])


def test_a_scorer_that_runs_candidate_programs_fails(make_task, make_validator) -> None:
    scorer = (
        "import json, runpy, sys\nfrom pathlib import Path\n"
        "root = Path(sys.argv[1])\n"
        "try:\n    runpy.run_path(str(root / 'tool.py'))\n    reward = 1.0\nexcept BaseException:\n"
        "    reward = 0.0\n"
        "print(json.dumps({'reward': reward}))\n"
    )
    workspace = {"tool.py": "VALUE = 7\n"}
    solve = 'printf "VALUE = 7\\n" > "$CASCADEBENCH_WORKSPACE/tool.py"\n'
    result = _gate(make_validator, _task(make_task, scorer, solve, workspace)).result
    assert result.status is Status.FAIL, result
    problems = " ".join(result.evidence["problems"])
    assert "exec-python" in problems and "the scorer executed candidate data" in problems


# --------------------------------------------------------------------------- the contract


def test_task_without_the_contract_is_not_applicable(make_task, make_validator) -> None:
    outcome = _gate(make_validator, make_task(None))
    assert outcome.result.status is Status.NOT_APPLICABLE


def test_contract_violations_fail_and_oracle_trouble_is_not_evidence(
    make_task, make_validator
) -> None:
    task = make_task(None)

    def gate_with(solve: str):
        return _gate(make_validator, _build(task, solve=solve))

    no_env = gate_with('printf "7\\n" > /tmp/never\n')
    assert no_env.result.status is Status.FAIL
    assert "does not read CASCADEBENCH_WORKSPACE" in no_env.result.message
    # The solution deletes an artifact: the inventory changed, a defect of the task.
    deletes = gate_with('rm "$CASCADEBENCH_WORKSPACE/value.json"\n')
    assert deletes.result.status is Status.FAIL
    assert "inventory" in deletes.result.message
    # A solution that crashes or hangs on this host is no evidence either way.
    crashing = gate_with("echo $CASCADEBENCH_WORKSPACE; exit 3\n")
    assert crashing.result.status is Status.NOT_RUN
    assert crashing.result.message.startswith("no evidence")
    hanging = gate_with("sleep 60 # $CASCADEBENCH_WORKSPACE\n")
    assert hanging.result.status is Status.NOT_RUN
    assert "did not finish" in hanging.result.message


def test_empty_workspace_or_one_with_links_is_a_defect(make_task, make_validator, tmp_path) -> None:
    task = _task(make_task)
    workspace_dir = task / "environment" / "workspace"
    for entry in workspace_dir.iterdir():
        entry.unlink()
    assert "is empty" in _gate(make_validator, task).result.message
    (workspace_dir / "sub").mkdir()  # a directory is allowed, but a tree with no file is not
    assert "holds no regular file" in _gate(make_validator, task).result.message
    (workspace_dir / "sub" / "alias.json").symlink_to("../elsewhere")  # a link never is
    message = _gate(make_validator, task).result.message
    assert "not regular files or directories" in message and "sub/alias.json" in message


def test_results_are_never_served_from_the_cache(make_task, make_validator) -> None:
    task = _task(make_task)
    validator = make_validator(task, cache=True, scorer_timeout_sec=TIMEOUT)
    first = validator.validate_task(task, ["T11b"]).outcome("T11b")
    second = validator.validate_task(task, ["T11b"]).outcome("T11b")
    assert first.result.status is second.result.status is Status.PASS
    assert not first.cached and not second.cached


# --------------------------------------------------------------------------- the generator


@pytest.mark.parametrize(
    "files",
    [
        {"value.json": b"7\n"},
        {"value.json": b"  7  \n\n"},
        {"a.csv": b"id,v\n1,2\n", "b.md": b"# T\nbody line\n", "c.py": b"X = 1\n"},
        {"one.txt": b"a\n"},
    ],
    ids=["two-bytes", "padded", "three-types", "single-letter"],
)
def test_no_required_rejection_equals_the_original_apart_from_whitespace(
    files, tmp_path: Path
) -> None:
    pristine = tmp_path / "pristine"
    pristine.mkdir()
    for name, data in files.items():
        (pristine / name).write_bytes(data)
    work = tmp_path / "work"
    work.mkdir()
    seen_reject = 0
    for item in generate_cases(pristine, work, work / "SENTINEL"):
        if isinstance(item, Skip):
            continue
        assert isinstance(item, Case)
        if item.expect != "reject" or item.artifact is None:
            continue
        seen_reject += 1
        path = item.path / item.artifact
        if path.is_symlink() or not path.is_file():
            continue
        if stat.S_ISFIFO(path.lstat().st_mode):
            continue
        try:
            content = path.read_bytes()
        except OSError:
            continue
        if path.lstat().st_nlink > 1:
            continue  # a hard link to another artifact: different content by construction
        assert content.strip() != files[item.artifact].strip(), (item.name, content[:40])
    assert seen_reject > 10


def test_contract_detection_reports_the_exact_defect(make_task, tmp_path: Path) -> None:
    task = make_task(None)
    assert not detect_contract(task).applicable
    add_contract(task, workspace={"value.json": "0\n"}, solve=VALUE_SOLVE, scorer=ROBUST_SCORER)
    assert detect_contract(task).problem is None
    (task / "tests" / "score.py").unlink()
    assert "tests/score.py is missing" in (detect_contract(task).problem or "")


def test_a_cached_not_applicable_does_not_outlive_the_task_gaining_a_scorer(
    make_task, make_validator
) -> None:
    """The only T11b result that is cached is decided by the files of the task itself.

    When the task gains the contract its digest changes and the gate runs: it is never read
    from the cache.
    """
    task = make_task(None)
    validator = make_validator(task, cache=True, scorer_timeout_sec=TIMEOUT)
    first = validator.validate_task(task, ["T11b"]).outcome("T11b")
    again = validator.validate_task(task, ["T11b"]).outcome("T11b")
    assert first.result.status is again.result.status is Status.NOT_APPLICABLE
    assert not first.cached and again.cached
    _build(task)
    after = validator.validate_task(task, ["T11b"]).outcome("T11b")
    assert after.result.status is Status.PASS and not after.cached
