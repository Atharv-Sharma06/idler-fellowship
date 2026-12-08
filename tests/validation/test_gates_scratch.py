"""Declared scratch paths (``tests/scratch.json``, ``validation/scratch.py``) on real generated tasks.

At tier T2 the workspace of ``cascade-c1d1`` has ``cache/growth.json``, which the scorer never reads
(FORMATS.md R12).  Before the declaration, T04c (7 edited lines of the cache) and T11b (32
corruptions of the cache) failed every T2 task although the scorer was right.  The task now declares
the file scratch and the gates that perturb the workspace (T04b, T04c, T04d, T04e, T11b) leave it
out, but only after checking the declaration:

(i)   a verified scratch path is no artifact: the real T2 tasks pass T04c and T11b;
(ii)  the declaration is verified, not trusted: a scorer that reads the declared file in any way
      (rejects a changed or an added file, moves a metric, rewards a missing cache in the baseline)
      fails the gate with "declared scratch path matters to the scorer";
(iii) a declaration cannot hide an artifact: one outside ``cache/``, of a program, of a file the
      instruction or ``task.toml`` names, of a file that does not exist, or a malformed one fails;
(iv)  an undeclared file is an artifact exactly as before: with ``cache/growth.json`` taken out of
      the declaration T04c and T11b fail on it again.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from cascadebench.generate import MasterSeed, generate, get_family
from cascadebench.validation import Status, ValidationSettings, Validator
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.corruptions import generate_cases
from cascadebench.validation.gates_semantic import _control_states
from cascadebench.validation.scratch import (
    FILE,
    FORMAT,
    Declaration,
    Scratch,
    declaration_text,
    load,
    resolve,
)
from cascadebench.validation.taskfiles import TaskFiles

CACHE = "cache/growth.json"
MATTERS = "declared scratch path matters to the scorer"
CANNOT = "the scratch declaration names paths that cannot be scratch"
INVALID = "the scratch declaration is not valid"


@pytest.fixture(scope="module")
def pool(scratch: Path) -> dict[str, Path]:
    """A T1 trio (pair 0) and a T2 trio (pair 1: depth 3, rows class S, one branch)."""
    root = scratch / "scratch-pool"
    result = generate(
        get_family("cascade-c1d1"),
        MasterSeed("gates-scratch", 20261214, public=True),
        range(6),
        root,
    )
    names = ("t1-correction", "t1-control", "t1-clean", "correction", "control", "clean")
    tasks = dict(zip(names, (o.task_dir for o in result.outcomes), strict=True))
    for name, task in tasks.items():
        arm = name.removeprefix("t1-")
        assert f'arm = "{arm}"' in (task / "task.toml").read_text(), name
    return tasks


def _validator(task: Path, work: Path) -> Validator:
    return Validator(
        ValidationSettings(scorer_timeout_sec=30.0),
        root=task.parent.parent.parent,
        work_dir=work,
        controls_dir=task.parent.parent / "controls",
    )


def _gate(task: Path, gate_id: str, work: Path):
    return _validator(task, work).validate_task(task, [gate_id]).outcome(gate_id).result


def _copy(pool: dict[str, Path], workspace: Path, which: str = "correction") -> Path:
    """A copy of a pool task (with its controls) under ``workspace``."""
    source = pool[which]
    target = workspace / "tasks" / source.name
    shutil.copytree(source, target)
    controls = source.parent.parent / "controls" / source.name
    if controls.is_dir():
        shutil.copytree(controls, workspace / "controls" / source.name)
    return target


def _declare(task: Path, directories: list[str], paths: list[str]) -> None:
    (task / FILE).write_text(declaration_text(directories, paths))


def _ctx(task: Path) -> TaskContext:
    return TaskContext(
        files=TaskFiles(task),
        settings=ValidationSettings(scorer_timeout_sec=30.0),
        controls_dir=None,
        tamper_dir=task,
    )


# --------------------------------------------------------------------------- (i) the real tasks


#: The gates each arm is checked with (T04b and T04e do not apply to a control).
PLAN = {
    "correction": ("T04b", "T04c", "T04d", "T04e", "T11b"),
    "control": ("T04c", "T11b"),
}


@pytest.mark.parametrize("which", list(PLAN))
def test_the_t2_tasks_pass_the_host_gates_and_none_perturbs_the_cache(
    pool, workspace, which: str
) -> None:
    """One test per arm, so that the two arms run in parallel workers (each takes minutes)."""
    task = pool[which]
    report = _validator(task, workspace / "work").validate_task(task, list(PLAN[which]))
    found = {gate_id: report.outcome(gate_id).result for gate_id in PLAN[which]}
    for gate_id, result in found.items():
        assert result.status is Status.PASS, (gate_id, result.message, result.evidence)
        declared = result.evidence["scratch"]
        assert declared["declared"] == [CACHE]
        assert declared["directories"] == ["cache"]
        assert declared["cases"] >= 16  # six of the file and two of the directory, twice
    fuzz = found["T11b"].evidence
    assert CACHE not in fuzz["artifacts"]
    assert "cache/" not in fuzz["directories"]
    edits = found["T04c"].evidence["cases"]
    assert edits and not any(case["case"].startswith("cache/") for case in edits)
    if which == "correction":
        assert CACHE not in found["T04b"].evidence["changed_artifacts"]


def test_a_t1_task_declares_nothing_and_loses_no_artifact(pool, workspace: Path) -> None:
    task = pool["t1-correction"]
    assert load(task) == (Declaration((), ()), None)
    found, refused = resolve(_ctx(task), task / "tests/score.py", task, task, workspace)
    assert refused is None
    assert found.paths == frozenset()
    assert found.evidence == {"declared": [], "directories": [], "cases": 0}


def test_a_task_without_the_file_is_treated_exactly_as_before(pool, workspace: Path) -> None:
    task = _copy(pool, workspace)
    (task / FILE).unlink()
    found, refused = resolve(_ctx(task), task / "tests/score.py", task, task, workspace)
    assert (found, refused) == (Scratch(), None)


# --------------------------------------------------------------------------- (ii) verified


#: A scorer that runs the task's own scorer and then looks at ``cache/`` (a defect each).
_WRAPPER = """
import hashlib, json, pathlib, subprocess, sys
here = pathlib.Path(__file__).resolve().parent
done = subprocess.run([sys.executable, "-I", "-B", str(here / "score_inner.py"), sys.argv[1]],
                      capture_output=True, text=True, check=True)
data = json.loads(done.stdout)
cache = pathlib.Path(sys.argv[1]) / "cache"
growth = cache / "growth.json"
MODE = {mode!r}
if MODE == "rejects-a-changed-cache":
    if not growth.is_file() or hashlib.sha256(growth.read_bytes()).hexdigest() != {digest!r}:
        data["reward"] = 0
elif MODE == "rejects-an-added-cache-file":
    if cache.is_dir() and sorted(p.name for p in cache.iterdir()) != ["growth.json"]:
        data["reward"] = 0
elif MODE == "a-metric-reads-the-cache":
    data["metrics"]["cache_bytes"] = growth.stat().st_size if growth.is_file() else -1
elif MODE == "a-missing-cache-earns-full-reward":
    if not growth.exists():
        data["reward"] = 1
print(json.dumps(data))
"""


def _wrap_scorer(task: Path, mode: str) -> None:
    tests = task / "tests"
    (tests / "score.py").rename(tests / "score_inner.py")
    digest = hashlib.sha256((task / "environment/workspace" / CACHE).read_bytes()).hexdigest()
    (tests / "score.py").write_text(_WRAPPER.format(mode=mode, digest=digest))


@pytest.mark.parametrize(
    "mode",
    [
        "rejects-a-changed-cache",
        "rejects-an-added-cache-file",
        "a-metric-reads-the-cache",
        "a-missing-cache-earns-full-reward",  # only the baseline shows it
    ],
)
def test_a_scorer_that_reads_a_declared_path_fails_the_gate(pool, workspace, mode: str) -> None:
    task = _copy(pool, workspace)
    _wrap_scorer(task, mode)
    for gate_id in ("T04c", "T11b"):
        result = _gate(task, gate_id, workspace / f"work-{gate_id}")
        assert result.status is Status.FAIL, (gate_id, result.message)
        assert result.message.startswith(MATTERS), (gate_id, result.message)
        problems = result.evidence["scratch_problems"]
        if mode == "a-missing-cache-earns-full-reward":
            assert all(p.startswith("baseline:") for p in problems), problems


def test_an_unchanged_wrapper_passes_the_verification(pool, workspace) -> None:
    """The wrapper itself is harmless: the failures above come from what it reads."""
    task = _copy(pool, workspace)
    _wrap_scorer(task, "none")
    found, refused = resolve(
        _ctx(task),
        task / "tests/score.py",
        task / "environment/workspace",
        task / "environment/workspace",
        workspace,
    )
    assert refused is None, refused.evidence
    assert found.paths == frozenset({CACHE})


# --------------------------------------------------------------------------- (iii) placement


#: Copies of the T2 correction (the T1 correction for the last but three) whose declaration breaks
#: one rule each, and how the gate's summary begins.
RULES: dict[str, str] = {
    "config-declared": CANNOT,
    "config-under-cache-directory": CANNOT,
    "a-program": CANNOT,
    "named-in-the-instruction": CANNOT,
    "named-in-task-toml": CANNOT,
    "not-in-the-workspace": CANNOT,
    "a-directory-the-t1-task-lacks": CANNOT,
    "not-canonical": INVALID,
    "a-parent-path": INVALID,
    "another-format": INVALID,
}


def _break(task: Path, rule: str) -> None:
    workspace = task / "environment" / "workspace"
    if rule == "config-declared":
        _declare(task, ["cache", "config"], [CACHE, "config/analysis.toml"])
    elif rule == "config-under-cache-directory":
        _declare(task, ["cache"], [CACHE, "config/analysis.toml"])
    elif rule == "a-program":
        (workspace / "cache" / "rebuild.py").write_text("print('rebuild')\n")
        _declare(task, ["cache"], [CACHE, "cache/rebuild.py"])
    elif rule == "named-in-the-instruction":
        with (task / "instruction.md").open("a") as handle:
            handle.write(f"\n- /app/workspace/{CACHE}\n")
    elif rule == "named-in-task-toml":
        toml = task / "task.toml"
        text = toml.read_text()
        old = 'artifacts = ["/app/workspace"]'
        assert old in text
        toml.write_text(
            text.replace(old, f'artifacts = ["/app/workspace", "/app/workspace/{CACHE}"]')
        )
    elif rule == "not-in-the-workspace":
        _declare(task, ["cache"], [CACHE, "cache/survival.json"])
    elif rule == "a-directory-the-t1-task-lacks":
        assert not (workspace / "cache").exists()
        _declare(task, ["cache"], [])
    elif rule == "not-canonical":
        (task / FILE).write_text(
            json.dumps({"directories": ["cache"], "format": FORMAT, "paths": [CACHE]}) + "\n"
        )
    elif rule == "a-parent-path":
        _declare(task, ["cache"], ["cache/../config/analysis.toml"])
    elif rule == "another-format":
        (task / FILE).write_text(declaration_text(["cache"], [CACHE]).replace(FORMAT, "x/2"))
    else:  # pragma: no cover
        raise AssertionError(rule)


@pytest.mark.parametrize("rule", list(RULES))
def test_a_declaration_that_could_hide_an_artifact_fails_the_gate(pool, workspace, rule) -> None:
    task = _copy(pool, workspace, "t1-correction" if "t1" in rule else "correction")
    _break(task, rule)
    result = _gate(task, "T04c", workspace / "work")
    assert result.status is Status.FAIL, (rule, result.message)
    assert result.message.startswith(RULES[rule]), (rule, result.message)


def test_declaring_the_configuration_fails_t11b_too(pool, workspace) -> None:
    task = _copy(pool, workspace)
    _break(task, "config-declared")
    result = _gate(task, "T11b", workspace / "work")
    assert result.status is Status.FAIL
    problems = " ".join(result.evidence["scratch_problems"])
    assert "'config' is not one that a task may declare scratch" in problems
    assert "config/analysis.toml" in problems


# --------------------------------------------------------------------------- (iv) undeclared


def test_an_undeclared_cache_file_is_an_artifact_again(pool, workspace) -> None:
    """With the path taken out of the declaration, T04c and T11b fail on it as in 1.1.0."""
    task = _copy(pool, workspace, "control")
    _declare(task, ["cache"], [])
    edits = _gate(task, "T04c", workspace / "work-T04c")
    assert edits.status is Status.FAIL
    assert edits.evidence["problems"]
    assert all(p.startswith(f"{CACHE}:") for p in edits.evidence["problems"])
    fuzz = _gate(task, "T11b", workspace / "work-T11b")
    assert fuzz.status is Status.FAIL
    assert CACHE in fuzz.evidence["artifacts"]
    assert all(p.startswith(CACHE) or p.startswith("cache/") for p in fuzz.evidence["problems"])


# --------------------------------------------------------------------------- units


def test_load_is_strict(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    assert load(tmp_path) == (None, None)
    cases = {
        "[]\n": "exactly the keys",
        '{"directories": [], "format": "' + FORMAT + '", "paths": [], "x": 1}\n': "exactly",
        declaration_text([], ["cache/b.json", "cache/a.json"]).replace(
            '"cache/a.json",\n    "cache/b.json"', '"cache/b.json",\n    "cache/a.json"'
        ): "sorted",
        declaration_text(["cache"], ["/abs/path"]): "plain relative path",
        declaration_text(["cache/"], []): "plain relative path",
        declaration_text(["cache"], [""]): "non-empty string",
        "not json": "not JSON",
    }
    for text, message in cases.items():
        (tmp_path / FILE).write_text(text)
        declaration, problem = load(tmp_path)
        assert declaration is None and problem and message in problem, (text, problem)


def test_the_fuzzer_leaves_an_excluded_path_alone(pool, workspace) -> None:
    pristine = pool["correction"] / "environment" / "workspace"
    sentinel = workspace / "SENTINEL"
    names = {
        item.artifact
        for item in generate_cases(pristine, workspace, sentinel, frozenset({CACHE}))
        if hasattr(item, "artifact")
    }
    assert CACHE not in names and "cache/" not in names
    assert "config/analysis.toml" in names


def test_a_control_that_writes_below_a_scratch_directory_adds_no_entry(pool, workspace) -> None:
    pristine = pool["correction"] / "environment" / "workspace"
    baseline, solved, candidate = (workspace / n for n in ("baseline", "solved", "candidate"))
    for directory in (baseline, solved, candidate):
        shutil.copytree(pristine, directory)
    (candidate / "cache" / "extra.json").write_text("{}\n")
    (candidate / CACHE).write_text("{}\n")
    plain = _control_states(baseline, solved, candidate)
    assert plain["added"] == ["cache/extra.json"] and plain["unnecessary"] == [CACHE]
    declared = _control_states(
        baseline, solved, candidate, Scratch(frozenset({CACHE}), ("cache",), {})
    )
    assert declared["added"] == [] and declared["unnecessary"] == []
