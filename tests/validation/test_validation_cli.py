"""The command line, the controls of the smoke task, and the documentation."""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

import pytest

from cascadebench.validation import REGISTRY, Level, Status
from cascadebench.validation.__main__ import _project, main
from cascadebench.validation.report import (
    EXIT_ACCEPTED,
    EXIT_FAILED,
    EXIT_INCOMPLETE,
    EXIT_USAGE,
    exit_status,
)

STATIC_IDS = [g.id for g in REGISTRY.select(Level.TASK) if g.implemented and not g.needs_docker]


def _args(task: Path, workspace: Path) -> list[str]:
    return [
        "task", str(task), "--no-cache", "--work-dir", str(workspace / "work"),
        "--controls-dir", str(task.parent.parent / "controls"),
    ]  # fmt: skip


def test_catalogue_lists_every_gate(capsys) -> None:
    assert main(["catalogue"]) == 0
    out = capsys.readouterr().out
    for gate in REGISTRY:
        assert f"| {gate.id} |" in out


def test_task_command_exit_status(make_task, workspace, capsys) -> None:
    """0 = every evaluable gate passed, 1 = a gate failed, 2 = incomplete (V15)."""
    # Without --docker the Docker gates are skipped: incomplete, exit 2 (it was 0 before V15).
    assert main(_args(make_task(None), workspace)) == EXIT_INCOMPLETE == 2
    assert main(_args(make_task("unpinned-image"), workspace)) == EXIT_FAILED == 1
    out = capsys.readouterr().out
    assert "T01c" in out and "verdict: fail" in out and "verdict: incomplete" in out


def test_exit_status_of_verdicts() -> None:
    assert exit_status(["pass-auto0"]) == EXIT_ACCEPTED == 0
    assert exit_status(["accepted", "pass-auto0"]) == 0
    assert exit_status(["pass-auto0"], require_accepted=True) == 2
    assert exit_status(["accepted"], require_accepted=True) == 0
    assert exit_status(["pass-auto0", "incomplete"]) == 2
    assert exit_status(["incomplete", "fail"]) == 1
    assert exit_status([]) == 2  # nothing judged is not an acceptance


def test_usage_errors_exit_64(make_task, workspace, capsys) -> None:
    task = make_task(None)
    assert main([*_args(task, workspace), "--gate", "T99z"]) == EXIT_USAGE == 64
    assert main([*_args(task, workspace), "--gate", "B02c"]) == 64  # a benchmark gate
    assert main([*_args(task, workspace), "--set", "repeats=0"]) == 64
    assert main([*_args(task, workspace), "--set", "no_equals_sign"]) == 64
    with pytest.raises(SystemExit) as raised:
        main(["task"])  # argparse: missing paths
    assert raised.value.code == 64
    assert "error" in capsys.readouterr().err


def test_cache_and_concurrency_defaults_come_from_project_settings(
    make_task, workspace, repo_root, monkeypatch
) -> None:
    """The cache path and n_concurrent default to cascadebench.config (paths.cache,
    concurrency.trials); --cache-dir, --n-concurrent and --set override them."""
    for name in ("CASCADEBENCH__PATHS__CACHE", "CASCADEBENCH__CONCURRENCY__TRIALS"):
        monkeypatch.delenv(name, raising=False)
    project = _project(repo_root)
    shipped = project.paths.cache / "validation", project.concurrency.trials
    if not (repo_root / "configs" / "local.toml").exists():
        # Behaviourally equivalent to the values this entry point used to hard-code.
        assert shipped == (repo_root / ".cache" / "validation", 4)

    task = make_task(None)
    cache = workspace / "project-cache"
    monkeypatch.setenv("CASCADEBENCH__PATHS__CACHE", str(cache))
    monkeypatch.setenv("CASCADEBENCH__CONCURRENCY__TRIALS", "2")
    reports = workspace / "reports"
    base = ["task", str(task), "--work-dir", str(workspace / "work"), "--controls-dir",
            str(task.parent.parent / "controls"), "--gate", "T01f", "--report-dir", str(reports)]  # fmt: skip

    def run(stem: str, *extra: str) -> int:
        assert main([*base, "--report-stem", stem, *extra]) == 2  # a selection: incomplete
        data = json.loads((reports / f"{stem}.json").read_text())
        return data["settings"]["operational"]["n_concurrent"]

    assert run("from-config") == 2
    assert list((cache / "validation").rglob("*.json"))  # the cache went where paths.cache says
    flagged = workspace / "flag-cache"
    assert run("flags", "--cache-dir", str(flagged), "--n-concurrent", "3") == 3
    assert list(flagged.rglob("*.json"))
    assert run("set", "--set", "n_concurrent=1") == 1
    assert run("both", "--set", "n_concurrent=1", "--n-concurrent", "3") == 3
    monkeypatch.setenv("CASCADEBENCH__CONCURRENCY__TRIALS", "zero")
    assert main([*base, "--report-stem", "bad"]) == EXIT_USAGE  # invalid project settings


def test_task_command_writes_reports_and_takes_settings(make_task, workspace) -> None:
    task = make_task(None)
    reports = workspace / "reports"
    code = main([*_args(task, workspace), "--report-dir", str(reports), "--report-stem", "base",
                 "--set", "repeats=5", "--set", 'lint_ignore=["root-agent"]'])  # fmt: skip
    assert code == 2  # Docker gates not requested: incomplete
    text = (reports / "base.json").read_text()
    assert '"repeats": 5' in text and '"root-agent"' in text
    assert (reports / "base.md").is_file()


def test_smoke_task_passes_every_static_gate(make_validator, repo_root: Path) -> None:
    task = repo_root / "tasks/smoke/hello-smoke"
    validator = make_validator(None)
    report = validator.validate_task(task, STATIC_IDS)
    assert {o.gate.id: o.result.status for o in report.outcomes} == dict.fromkeys(
        STATIC_IDS, Status.PASS
    ), {o.gate.id: o.result.message for o in report.outcomes if o.result.status is not Status.PASS}


def test_smoke_task_has_negative_controls(repo_root: Path) -> None:
    controls = sorted((repo_root / "controls/hello-smoke").glob("*.sh"))
    assert len(controls) >= 2
    for script in controls:
        data = script.read_bytes()
        assert data.startswith(b"#!") and b"\r" not in data
        assert script.stat().st_mode & stat.S_IXUSR
    # Controls live outside the task: nothing under the task directory is a control.
    assert not list((repo_root / "tasks/smoke/hello-smoke").rglob("controls"))


def test_validation_doc_lists_every_gate(repo_root: Path) -> None:
    doc = (repo_root / "docs/VALIDATION.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| ([TBR]\d{2}[a-z]?) \|", doc, flags=re.MULTILINE))
    assert listed == {g.id for g in REGISTRY}


def test_python_sources_are_ascii(repo_root: Path) -> None:
    roots = [repo_root / "src/cascadebench/validation", repo_root / "tests/validation"]
    for root in roots:
        for path in root.rglob("*.py"):
            assert path.read_bytes().isascii(), path
    assert os.sep == "/"
