"""Workspaces with sub-directories: the host-level gates walk them, and refuse what they cannot handle.

Version 1 of the artifact-scorer contract wanted one flat directory of regular files, so a family
whose workspace has ``data/``, ``results/`` and ``docs/`` failed T04b, T04c, T04d, T11b and T11c
for that reason alone.  Now the workspace is a tree: artifacts are named by relative POSIX path
and compared in a fixed order, and a layout the gates cannot handle (a link, a hard link, a
special file, an unusable name, a tree beyond the limits) is a failure with a clear message, never
a pass.  The nested workflow of ``nested_fixtures`` has five artifacts in four directories.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from artifact_fixtures import mini_solve
from nested_fixtures import (
    NESTED_BASELINE,
    NESTED_SOLVED,
    add_nested_contract,
    nested_scorer,
)

from cascadebench.validation import Status
from cascadebench.validation.artifacts import (
    WORKSPACE_LIMITS,
    WorkspaceError,
    WorkspaceLimits,
    _flat_files,
    detect_contract,
    diff_workspaces,
    inventory,
    parent_directories,
    prepare_workspaces,
    relative_files,
    scan_workspace,
)

HOST_GATES = ("T04b", "T04c", "T04d", "T04e", "T11b", "T11c")


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _nested(make_task, *flags, correction: bool | None = True, solved=NESTED_SOLVED):
    task = make_task(None)
    add_nested_contract(
        task,
        workspace=NESTED_BASELINE,
        solve=mini_solve(solved, NESTED_BASELINE),
        scorer=nested_scorer(*flags, solved=solved),
    )
    if correction is not None:
        path = task / "task.toml"
        text = str(correction).lower()
        path.write_text(path.read_text() + f"\n[metadata]\ncorrection_required = {text}\n")
    return task


def _gate(make_validator, task, gate_id: str, **settings):
    validator = make_validator(task, scorer_timeout_sec=10.0, **settings)
    return validator.validate_task(task, [gate_id]).outcome(gate_id).result


# --------------------------------------------------------------------------- the walk itself


def test_a_tree_is_listed_by_relative_path_in_a_fixed_order(tmp_path: Path) -> None:
    root = _write(tmp_path / "w", {"b/z.txt": "z", "a.txt": "a", "b/a.txt": "a", "c/d/e.txt": "e"})
    scan = scan_workspace(root)
    assert scan.files == ("a.txt", "b/a.txt", "b/z.txt", "c/d/e.txt")
    assert scan.directories == ("b", "c", "c/d")
    assert scan.odd == () and scan.problems == ()
    assert relative_files(root) == list(scan.files)
    assert parent_directories(scan.files) == ["b", "c", "c/d"]
    # The same tree built in another order lists identically.
    other = _write(tmp_path / "x", {"c/d/e.txt": "e", "b/a.txt": "a", "a.txt": "a", "b/z.txt": "z"})
    assert scan_workspace(other).files == scan.files


@pytest.mark.parametrize(
    "kind",
    [
        "symlink-to-file",
        "symlink-to-directory",
        "dangling-symlink",
        "named-pipe",
        "hard-link",
        "newline-in-name",
        "backslash-in-name",
        "trailing-space-in-name",
    ],
)
def test_the_walk_refuses_links_special_files_and_unusable_names(kind: str, tmp_path: Path) -> None:
    root = _write(tmp_path / "w", {"docs/a.md": "a", "data/b.csv": "b"})
    outside = _write(tmp_path / "outside", {"secret.txt": "x"})
    if kind == "symlink-to-file":
        (root / "docs" / "l.md").symlink_to(outside / "secret.txt")
    elif kind == "symlink-to-directory":
        (root / "docs" / "linked").symlink_to(outside, target_is_directory=True)
    elif kind == "dangling-symlink":
        (root / "docs" / "l.md").symlink_to(tmp_path / "missing")
    elif kind == "named-pipe":
        os.mkfifo(root / "docs" / "p")
    elif kind == "hard-link":
        os.link(root / "docs" / "a.md", root / "data" / "alias.md")
    elif kind == "newline-in-name":
        (root / "docs" / "a\nb.md").write_text("x")
    elif kind == "backslash-in-name":
        (root / "docs" / "a\\b.md").write_text("x")
    else:
        (root / "docs" / "name ").write_text("x")
    scan = scan_workspace(root)
    defect = scan.defect("workspace")
    assert defect, scan
    with pytest.raises(WorkspaceError):
        inventory(root)
    assert _flat_files(root) == scan.defect(root.name)
    # A link is never followed: nothing of the outside tree is listed.
    assert "secret.txt" not in " ".join(scan.files) and "linked/secret.txt" not in scan.files
    if kind in ("symlink-to-file", "symlink-to-directory", "dangling-symlink"):
        assert "not regular files or directories" in defect and "symbolic link" in defect
    if kind == "named-pipe":
        assert "named pipe" in defect
    if kind == "hard-link":
        assert "hard-linked" in defect and "data/alias.md" in defect


def test_the_walk_enforces_its_limits(tmp_path: Path) -> None:
    limits = WorkspaceLimits(
        max_files=4,
        max_directories=3,
        max_depth=2,
        max_file_bytes=10,
        max_total_bytes=30,
        max_path_bytes=40,
    )
    deep = _write(tmp_path / "deep", {"a/b/c/d.txt": "x"})
    assert "deeper than 2 directory levels" in (scan_workspace(deep, limits).defect("w") or "")
    many = _write(tmp_path / "many", {f"f{i}.txt": "x" for i in range(6)})
    assert "more than 4 files" in (scan_workspace(many, limits).defect("w") or "")
    big = _write(tmp_path / "big", {"a.txt": "x" * 11})
    assert "11 bytes, more than 10" in (scan_workspace(big, limits).defect("w") or "")
    total = _write(
        tmp_path / "total", {"a.txt": "x" * 9, "b.txt": "x" * 9, "c.txt": "x" * 9, "d.txt": "x" * 9}
    )
    assert "36 bytes in all" in (scan_workspace(total, limits).defect("w") or "")
    long_name = _write(tmp_path / "long", {"a/" + "n" * 50 + ".txt": "x"})
    assert "longer than 40 bytes" in (scan_workspace(long_name, limits).defect("w") or "")
    fine = _write(tmp_path / "fine", {"a/b.txt": "x", "c.txt": "y"})
    assert scan_workspace(fine, limits).defect("w") is None
    assert WORKSPACE_LIMITS.max_files >= 100 and WORKSPACE_LIMITS.max_depth >= 4


def test_flat_workspaces_report_what_they_always_reported(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert _flat_files(empty) == "empty is empty"
    (empty / "only-a-directory").mkdir()
    assert "holds no regular file" in (_flat_files(empty) or "")
    (empty / "only-a-directory" / "f.txt").write_text("x")
    assert _flat_files(empty) is None
    assert "not a real directory" in (_flat_files(tmp_path / "missing") or "")


def test_a_diff_of_two_trees_names_artifacts_by_relative_path(tmp_path: Path) -> None:
    before = _write(tmp_path / "before", NESTED_BASELINE)
    after = _write(tmp_path / "after", NESTED_SOLVED)
    changed, unchanged = diff_workspaces(before, after)
    assert changed == ["data/raw.csv", "docs/summary.md", "results/stats.json"]
    assert unchanged == ["config/settings.toml", "docs/protocol.md"]


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ('printf x > "$CASCADEBENCH_WORKSPACE/docs/new.md"', "added ['docs/new.md']"),
        ('rm "$CASCADEBENCH_WORKSPACE/docs/protocol.md"', "removed ['docs/protocol.md']"),
        ('mkdir "$CASCADEBENCH_WORKSPACE/docs/extra"', "directories added ['docs/extra']"),
        (
            'rmdir "$CASCADEBENCH_WORKSPACE/config" 2>/dev/null || true; '
            'rm -r "$CASCADEBENCH_WORKSPACE/config"',
            "directories added [] removed ['config']",
        ),
        (
            'ln -s protocol.md "$CASCADEBENCH_WORKSPACE/docs/alias.md"',
            "docs/alias.md (symbolic link)",
        ),
    ],
    ids=["added-file", "removed-file", "added-directory", "removed-directory", "added-link"],
)
def test_a_solution_that_changes_the_tree_changed_the_inventory(
    script: str, expected: str, make_task, tmp_path: Path
) -> None:
    task = _nested(make_task)
    (task / "solution" / "solve.sh").write_text(
        f"#!/bin/bash\n# CASCADEBENCH_WORKSPACE\n{script}\n"
    )
    contract = detect_contract(task)
    assert contract.problem is None
    work = tmp_path / "work"
    work.mkdir()
    prepared = prepare_workspaces(contract, work, timeout_s=10)
    assert prepared.error is None
    assert prepared.problem and "changed the inventory of artifacts" in prepared.problem
    assert expected in prepared.problem, prepared.problem


# --------------------------------------------------------------------------- the host gates


def test_t04b_names_the_changed_artifacts_by_relative_path(make_task, make_validator) -> None:
    result = _gate(make_validator, _nested(make_task), "T04b")
    assert result.status is Status.PASS, result
    assert result.evidence["changed_artifacts"] == [
        "data/raw.csv",
        "docs/summary.md",
        "results/stats.json",
    ]
    assert [row["case"] for row in result.evidence["cases"]] == [
        "all-artifacts-stale",
        "data/raw.csv:stale",
        "docs/summary.md:stale",
        "results/stats.json:stale",
    ]


def test_t04b_catches_a_scorer_blind_to_a_nested_artifact(make_task, make_validator) -> None:
    result = _gate(make_validator, _nested(make_task, "ignore-summary"), "T04b")
    assert result.status is Status.FAIL
    assert any(p.startswith("docs/summary.md:stale") for p in result.evidence["problems"])


def test_t04c_edits_lines_of_artifacts_in_every_directory(make_task, make_validator) -> None:
    result = _gate(make_validator, _nested(make_task), "T04c")
    assert result.status is Status.PASS, result
    edited = {row["case"].split(":")[0] for row in result.evidence["cases"]}
    assert {"docs/protocol.md", "config/settings.toml", "data/raw.csv"} <= edited
    assert result.evidence["free_text"] == []  # no family policy applies to this task


def test_t04c_catches_a_scorer_blind_to_a_nested_artifact(make_task, make_validator) -> None:
    result = _gate(make_validator, _nested(make_task, "ignore-protocol"), "T04c")
    assert result.status is Status.FAIL
    assert any(p.startswith("docs/protocol.md:line") for p in result.evidence["problems"])


def test_t04e_edits_every_changed_value_of_the_nested_artifacts(make_task, make_validator) -> None:
    result = _gate(make_validator, _nested(make_task), "T04e")
    assert result.status is Status.PASS, result
    edited = {row["case"].split(":")[0] for row in result.evidence["cases"]}
    assert edited == {"data/raw.csv", "docs/summary.md", "results/stats.json"}
    assert all(row["reward"] == 0 and row["moved_metrics"] for row in result.evidence["cases"])


def test_t04e_catches_a_scorer_blind_to_one_changed_value(make_task, make_validator) -> None:
    """A scorer that never compares the corrected mean: T04b, T04c and T04d cannot see it because
    they revert whole artifacts or edit lines the solution leaves alone; only an edit of the
    changed value does."""
    task = _nested(make_task, "wrong-number-ok")
    assert _gate(make_validator, task, "T04b").status is Status.PASS
    assert _gate(make_validator, task, "T04c").status is Status.PASS
    result = _gate(make_validator, task, "T04e")
    assert result.status is Status.FAIL, result
    assert any(
        p.startswith("results/stats.json:") and "earned reward" in p
        for p in result.evidence["problems"]
    ), result.evidence["problems"]


def _controls(task: Path, controls: dict[str, str]) -> None:
    directory = task.parent.parent / "controls" / task.name
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    for name, text in controls.items():
        (directory / f"{name}.sh").write_text(text)


def test_t04d_classifies_nested_artifacts_and_added_entries(make_task, make_validator) -> None:
    stale = dict(NESTED_SOLVED, **{"docs/summary.md": NESTED_BASELINE["docs/summary.md"]})
    edited = dict(NESTED_SOLVED, **{"docs/protocol.md": "# Protocol\nInclude every row.\n"})
    solved = mini_solve(NESTED_SOLVED, NESTED_BASELINE)
    task = _nested(make_task)
    _controls(
        task,
        {
            "stale-summary": mini_solve(stale, NESTED_BASELINE),
            "edited-protocol": mini_solve(edited, NESTED_BASELINE),
        },
    )
    result = _gate(make_validator, task, "T04d")
    rows = {row["control"]: row for row in result.evidence["controls"]}
    assert rows["stale-summary"]["states"]["stale"] == ["docs/summary.md"]
    assert rows["edited-protocol"]["states"]["unnecessary"] == ["docs/protocol.md"]
    assert result.status is Status.PASS, result.evidence.get("problems")
    # A new file in a new directory is listed by relative path; this scorer ignores added files,
    # so a control that only adds one earned full reward and the gate says so.
    _controls(
        task,
        {
            "adds-a-file-in-a-new-directory": solved
            + 'mkdir "$CASCADEBENCH_WORKSPACE/notes"; echo x > "$CASCADEBENCH_WORKSPACE/notes/n.txt"\n',
        },
    )
    added = _gate(make_validator, task, "T04d")
    assert added.status is Status.FAIL
    assert added.evidence["controls"][0]["states"]["added"] == ["notes/", "notes/n.txt"]
    assert "earned reward 1" in added.evidence["problems"][0]


def test_t11b_fuzzes_every_nested_artifact_and_every_directory(make_task, make_validator) -> None:
    task = _nested(make_task)
    result = _gate(make_validator, task, "T11b")
    assert result.status is Status.PASS, (result.message, result.evidence.get("problems"))
    evidence = result.evidence
    assert evidence["artifacts"] == sorted(NESTED_BASELINE)
    assert evidence["directories"] == ["config/", "data/", "docs/", "results/"]
    assert evidence["by_group"]["tree"] == 3 * 4  # three corruptions of each of four directories
    assert not result.cacheable
    # the task itself is untouched
    assert (task / "environment" / "workspace" / "data" / "raw.csv").read_text() == (
        NESTED_BASELINE["data/raw.csv"]
    )


def test_t11b_fails_a_scorer_that_follows_a_linked_directory(make_task, make_validator) -> None:
    result = _gate(make_validator, _nested(make_task, "follow-links"), "T11b")
    assert result.status is Status.FAIL, result
    problems = " ".join(result.evidence["problems"])
    assert "docs/:directory-symlink-to-correct-content: full reward" in problems
    assert "data/:directory-symlink-to-correct-content: full reward" in problems


def test_t11b_requires_every_directory_corruption_to_have_been_scored(
    make_task, make_validator, monkeypatch
) -> None:
    """If a corruption is never generated, the gate cannot pass on the others."""
    from cascadebench.validation import corruptions

    original = corruptions._directory_cases

    def drop_links(*args):
        for case in original(*args):
            if case.kind != "directory-symlink-to-correct-content":
                yield case

    monkeypatch.setattr(corruptions, "_directory_cases", drop_links)
    result = _gate(make_validator, _nested(make_task), "T11b")
    assert result.status is Status.NOT_RUN and result.message.startswith("no evidence")
    assert "docs/:directory-symlink-to-correct-content" in result.evidence["uncovered"]


# --------------------------------------------------------------------------- refusals


def _break_layout(task: Path, how: str, tmp_path: Path) -> None:
    base = task / "environment" / "workspace"
    if how == "symlink":
        (base / "docs" / "alias.md").symlink_to("protocol.md")
    elif how == "linked-directory":
        shutil.copytree(base / "docs", tmp_path / "elsewhere")
        shutil.rmtree(base / "docs")
        (base / "docs").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    elif how == "hard-link":
        os.link(base / "docs" / "protocol.md", base / "docs" / "same.md")
    elif how == "too-deep":
        deep = base / "a" / "b" / "c" / "d" / "e" / "f" / "g"
        deep.mkdir(parents=True)
        (deep / "x.txt").write_text("x")
    elif how == "too-many-files":
        for index in range(WORKSPACE_LIMITS.max_files + 1):
            (base / "data" / f"f{index}.txt").write_text("x")
    else:  # an unusable name
        (base / "docs" / "a\nb.md").write_text("x")


@pytest.mark.parametrize(
    "how",
    [
        "symlink",
        "linked-directory",
        "hard-link",
        "too-deep",
        "too-many-files",
        "bad-name",
    ],
)
@pytest.mark.parametrize("gate_id", HOST_GATES)
def test_a_layout_the_gates_cannot_handle_fails_every_host_gate(
    how: str, gate_id: str, make_task, make_validator, tmp_path: Path
) -> None:
    task = _nested(make_task)
    _break_layout(task, how, tmp_path)
    result = _gate(make_validator, task, gate_id)
    assert result.status is Status.FAIL, (how, gate_id, result)
    assert result.message.startswith("environment/workspace:")
    assert not result.cacheable


def test_a_special_file_in_the_task_stops_the_validation_before_any_gate(
    make_task, make_validator
) -> None:
    """A named pipe cannot even be hashed: ``hash_tree`` refuses the task, so no gate can pass it."""
    from cascadebench.hashing import TreeHashError

    task = _nested(make_task)
    os.mkfifo(task / "environment" / "workspace" / "docs" / "pipe")
    with pytest.raises(TreeHashError, match="unsupported file type"):
        make_validator(task).validate_task(task, ["T11b"])
