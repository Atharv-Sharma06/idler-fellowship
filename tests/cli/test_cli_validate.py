"""``cb validate``: exit codes from the verdict, static-only runs (no Docker)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from cli_helpers import REPO, SMOKE

from cascadebench.cli.commands import validation_exit_code


@pytest.mark.parametrize(
    ("verdict", "code"),
    [
        ({"verdict": "accepted", "failed": [], "skipped": [], "not_evaluated": []}, 0),
        ({"verdict": "pass-auto0", "failed": [], "skipped": [], "not_evaluated": []}, 0),
        ({"verdict": "fail", "failed": ["T01a"], "skipped": ["T02a"], "not_evaluated": []}, 1),
        ({"verdict": "incomplete", "failed": [], "skipped": ["T02a"], "not_evaluated": []}, 2),
        ({"verdict": "incomplete", "failed": [], "skipped": [], "not_evaluated": ["T01b"]}, 2),
        # Defensive: a list of skipped or unevaluated gates wins over a passing label.
        ({"verdict": "pass-auto0", "failed": [], "skipped": ["T06b"], "not_evaluated": []}, 2),
        ({"verdict": "pass-auto0", "failed": [], "skipped": [], "not_evaluated": ["T02a"]}, 2),
        ({"verdict": "something-new"}, 2),
    ],
)
def test_exit_code_follows_the_verdict(verdict: dict, code: int) -> None:
    assert validation_exit_code(verdict) == code


def _options(tmp_path: Path) -> list[str]:
    return [
        "--no-docker",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--work-dir",
        str(tmp_path / "work"),
    ]


def test_static_only_validation_is_incomplete(cli, tmp_path: Path) -> None:
    result = cli("validate", str(SMOKE), *_options(tmp_path), "--report-dir", str(tmp_path / "rep"))
    assert result.exit_code == 2, result.output
    assert "verdict: incomplete" in result.output
    assert (tmp_path / "rep" / "hello-smoke.json").is_file()
    assert (tmp_path / "rep" / "hello-smoke.md").is_file()


def test_a_failing_gate_exits_1(cli, tmp_path: Path) -> None:
    broken = tmp_path / "tasks" / "broken-smoke"
    shutil.copytree(SMOKE, broken, symlinks=True)
    (broken / "instruction.md").write_text("")
    result = cli(
        "validate", str(broken), *_options(tmp_path), "--controls-dir", str(REPO / "controls")
    )
    assert result.exit_code == 1, result.output
    assert "verdict: fail" in result.output
    assert "T01f" in result.output


def test_usage_errors_exit_64_because_2_means_incomplete(cli, tmp_path: Path) -> None:
    opts = _options(tmp_path)
    assert cli("validate", str(SMOKE), *opts, "--set", "repeats=0").exit_code == 64
    assert cli("validate", str(SMOKE), *opts, "--set", "nonsense=1").exit_code == 64
    assert cli("validate", str(SMOKE), *opts, "--set", "novalue").exit_code == 64
    assert cli("validate", str(SMOKE), *opts, "--gate", "T99z").exit_code == 64
    assert cli("validate", str(SMOKE), *opts, "--gate", "B04").exit_code == 64  # not a task gate
    assert cli("validate", *opts).exit_code == 64  # no TASK_DIR
    assert cli("validate", str(SMOKE), "--no-such-option").exit_code == 64
    assert cli("validate", "--help").exit_code == 0


def test_require_accepted_turns_pass_auto0_into_incomplete() -> None:
    verdict = {"verdict": "pass-auto0", "failed": [], "skipped": [], "not_evaluated": []}
    assert validation_exit_code(verdict) == 0
    assert validation_exit_code(verdict, require_accepted=True) == 2
    accepted = {**verdict, "verdict": "accepted"}
    assert validation_exit_code(accepted, require_accepted=True) == 0


def test_cb_validate_agrees_with_the_package_policy() -> None:
    from cascadebench.validation.report import exit_status

    for name in ("accepted", "pass-auto0", "incomplete", "fail"):
        verdict = {"verdict": name, "failed": ["x"] if name == "fail" else [], "skipped": []}
        verdict["skipped"] = ["y"] if name == "incomplete" else []
        for strict in (False, True):
            assert validation_exit_code(verdict, require_accepted=strict) == exit_status(
                [name], require_accepted=strict
            )
