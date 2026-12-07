"""``cb run`` / ``cb resume`` without Docker: dry runs, the template, and the paid-run rails.

Every paid path here must refuse before the runner is called; the ``no_launch``
fixture turns any call of ``runner.run`` / ``runner.resume`` into a failure.
"""

from __future__ import annotations

import json
import re
import tomllib
from decimal import Decimal
from pathlib import Path

import pytest
from cli_helpers import SMOKE, SMOKE_FREE, TEMPLATE

from cascadebench.budget import Ledger
from cascadebench.cli._common import find_placeholders
from cascadebench.runner import SpecError, load_spec


def test_dry_run_of_the_free_example_writes_nothing(cli, tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    result = cli(
        "run", str(SMOKE_FREE), "--dry-run", "--concurrency", "2", "--run-dir", str(run_dir)
    )
    assert result.exit_code == 0, result.output
    assert "16 total" in result.output
    assert "-n 2" in result.output
    assert "smoke-free-b0001" in result.output and "smoke-free-b0002" in result.output
    assert "nothing was launched" in result.output
    assert not run_dir.exists()


def test_concurrency_defaults_to_the_settings(cli, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CASCADEBENCH__CONCURRENCY__TRIALS", "3")
    result = cli("run", str(SMOKE_FREE), "--dry-run", "--run-dir", str(tmp_path / "r"))
    assert result.exit_code == 0, result.output
    assert "concurrency 3" in result.output and "-n 3" in result.output


def test_name_override_changes_job_names_and_is_validated(cli, tmp_path: Path) -> None:
    result = cli(
        "run", str(SMOKE_FREE), "--dry-run", "--name", "cli-x", "--run-dir", str(tmp_path / "r")
    )
    assert result.exit_code == 0, result.output
    assert "cli-x-b0001" in result.output
    bad = cli(
        "run", str(SMOKE_FREE), "--dry-run", "--name", "a__b", "--run-dir", str(tmp_path / "r")
    )
    assert bad.exit_code == 2


def test_the_template_is_refused_by_run_estimate_and_dry_run(cli, no_launch) -> None:
    for args in (["run", str(TEMPLATE)], ["run", str(TEMPLATE), "--dry-run"],
                 ["budget", "estimate", str(TEMPLATE)]):  # fmt: skip
        result = cli(*args)
        assert result.exit_code == 3, result.output
        assert "TEMPLATE" in result.output and "<<FILL" in result.output
    assert no_launch == []


def test_the_runner_itself_rejects_the_template() -> None:
    # Independent of the CLI's placeholder check: the spec model refuses the file too.
    with pytest.raises(SpecError):
        load_spec(TEMPLATE)


def test_template_only_needs_its_placeholders_filled(tmp_path: Path) -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    substitutions = [
        (r'"<<FILL: experiment name[^"]*>>"', '"pilot-x"'),
        (r'"<<FILL: K,[^"]*>>"', "2"),
        (r'"<<FILL: (expected|per-trial cost cap)[^"]*>>"', '"1.00"'),
        (r'"<<FILL: task directory[^"]*>>"', json.dumps(str(SMOKE))),
        (r'"<<FILL: (pinned|the same pinned)[^"]*>>"', '"2.1.100"'),
        (r'"<<FILL: explicit effort[^"]*>>"', '"high"'),
        (r'"<<FILL: turn limit[^"]*>>"', '"50"'),
        (r'"<<FILL[^"]*>>"', '"filled in"'),
    ]
    for pattern, replacement in substitutions:
        text = re.sub(pattern, replacement, text)
    assert find_placeholders(tomllib.loads(text)) == []
    copy = tmp_path / "pilot-x.toml"
    copy.write_text(text, encoding="utf-8")
    spec = load_spec(copy)
    assert spec.paid and spec.attempts == 2
    assert {c.model for c in spec.conditions} == {
        "anthropic/claude-opus-5-5",
        "anthropic/claude-sonnet-5-5",
    }


def test_paid_spec_without_ledger_is_refused_before_anything(
    cli, paid_spec: Path, tmp_path: Path, no_launch
) -> None:
    run_dir = tmp_path / "run"
    result = cli("run", str(paid_spec), "--run-dir", str(run_dir))
    assert result.exit_code == 3, result.output
    assert "--ledger" in result.output
    assert not run_dir.exists()
    assert no_launch == []


def test_paid_spec_with_an_unauthorized_ledger_is_refused(
    cli, paid_spec: Path, tmp_path: Path, no_launch
) -> None:
    ledger_path = tmp_path / "ledger.jsonl"
    run_dir = tmp_path / "run"
    # An empty (non-existent) ledger: refused, and no ledger file is created.
    result = cli("run", str(paid_spec), "--run-dir", str(run_dir), "--ledger", str(ledger_path),
                 "--yes-i-am-the-user", input="cli-test-paid\n")  # fmt: skip
    assert result.exit_code == 3, result.output
    assert "WOULD REFUSE" in result.output
    assert not ledger_path.exists()
    # A temporary ledger with credit but no authorization for the experiment: still refused.
    Ledger(ledger_path).grant(amount=Decimal("10"), source="test", ref="test-credit")
    before = ledger_path.read_bytes()
    result = cli("run", str(paid_spec), "--run-dir", str(run_dir), "--ledger", str(ledger_path),
                 "--yes-i-am-the-user", input="cli-test-paid\n")  # fmt: skip
    assert result.exit_code == 3, result.output
    assert "WOULD REFUSE" in result.output
    assert ledger_path.read_bytes() == before
    assert not run_dir.exists()
    assert no_launch == []


def test_paid_resume_without_ledger_is_refused(
    cli, paid_spec: Path, tmp_path: Path, no_launch
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    spec = load_spec(paid_spec)
    (run_dir / "spec.json").write_text(json.dumps(spec.model_dump(mode="json")), encoding="utf-8")
    result = cli("resume", str(run_dir))
    assert result.exit_code == 3, result.output
    assert no_launch == []


def test_paid_dry_run_shows_the_assumption_and_the_gate(
    cli, paid_spec: Path, tmp_path: Path
) -> None:
    result = cli("run", str(paid_spec), "--dry-run", "--run-dir", str(tmp_path / "run"))
    assert result.exit_code == 0, result.output
    assert "PAID" in result.output
    assert "ASSUMPTION" in result.output
    assert "WOULD REFUSE: no ledger given" in result.output
    assert not (tmp_path / "run").exists()


def test_run_refuses_when_docker_is_unreachable(
    cli, monkeypatch, tmp_path: Path, no_launch
) -> None:
    import cascadebench.cli.commands as app_module

    monkeypatch.setattr(app_module, "_docker_reachable", lambda: "no daemon (test)")
    result = cli("run", str(SMOKE_FREE), "--run-dir", str(tmp_path / "run"))
    assert result.exit_code == 1
    assert "Docker is not reachable" in result.output
    assert no_launch == []
