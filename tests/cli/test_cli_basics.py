"""Help texts, argument handling and exit codes of ``cb`` (no Docker, nothing paid)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from cli_helpers import REPO, SMOKE_FREE

from cascadebench.cli._common import find_placeholders

COMMANDS = [
    ["doctor"],
    ["validate"],
    ["run"],
    ["resume"],
    ["status"],
    ["stop"],
    ["analyze"],
    ["cleanup"],
    ["budget"],
    ["budget", "status"],
    ["budget", "verify"],
    ["budget", "estimate"],
    ["budget", "grant"],
    ["budget", "authorize"],
    ["generate"],
    ["profile"],
    ["gateway"],
]


@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_every_command_has_help(cli, command: list[str]) -> None:
    result = cli(*command, "--help")
    assert result.exit_code == 0, result.output
    assert "Usage" in result.output or "usage" in result.output


@pytest.mark.parametrize(
    ("command", "marker"),
    [
        (["diagnose"], "python -m cascadebench.hardware"),
        (["generate", "verify"], "python -m cascadebench.generate verify"),
        (["generate", "generate"], "--family"),
        (["profile", "sweep"], "python -m cascadebench.profiling sweep"),
        (["profile", "recommend"], "--results-dir"),
        (["profile", "rate-limit"], "--rpm"),
        (["gateway", "serve"], "python -m cascadebench.gateway serve"),
        (["gateway", "verify"], "python -m cascadebench.gateway verify"),
        (["gateway", "status"], "--config"),
        (["gateway", "recover"], "python -m cascadebench.gateway recover"),
        (["gateway", "estimate"], "--plan"),
    ],
)
def test_pass_through_commands_show_the_wrapped_help(cli, command: list[str], marker: str) -> None:
    result = cli(*command, "--help")
    assert result.exit_code == 0
    assert marker in result.output


def test_top_level_help_lists_every_command(cli) -> None:
    result = cli("--help")
    assert result.exit_code == 0
    for name in ("doctor", "diagnose", "validate", "generate", "run", "resume", "status", "stop",
                 "analyze", "budget", "profile", "gateway", "cleanup"):  # fmt: skip
        assert name in result.output


def test_no_arguments_shows_help_and_usage_errors_exit_2(cli) -> None:
    assert cli().exit_code in (0, 2)
    assert cli("no-such-command").exit_code == 2
    assert cli("run").exit_code == 2  # missing SPEC
    assert cli("run", str(SMOKE_FREE), "--concurrency", "0").exit_code == 2
    assert cli("analyze").exit_code == 2
    assert cli("budget", "grant", "--amount", "1").exit_code == 2  # missing required options


def test_pass_through_exit_codes_are_kept(cli) -> None:
    assert cli("generate", "families").exit_code == 0
    assert "example-only" in cli("generate", "families").output
    assert cli("profile", "rate-limit", "--rpm", "x").exit_code == 2  # argparse usage error
    result = cli(
        "profile", "rate-limit", "--rpm", "4000", "--itpm", "500000", "--otpm", "100000",
        "--requests-per-min", "4", "--input-tokens-per-min", "8200",
        "--output-tokens-per-min", "2400",
    )  # fmt: skip
    assert result.exit_code == 0, result.output


def test_gateway_pass_through_keeps_the_gateways_own_exit_codes(cli, tmp_path: Path) -> None:
    # argparse usage errors (the configuration is required) exit 2 before anything is read
    for command in ("serve", "verify", "status", "recover"):
        assert cli("gateway", command).exit_code == 2
    assert cli("gateway", "estimate").exit_code == 2  # --plan is required
    assert cli("gateway", "no-such-command").exit_code == 2
    # a configuration that does not exist is refused with the gateway's own message, not a traceback
    result = cli("gateway", "status", "--config", str(tmp_path / "missing.toml"))
    assert result.exit_code == 1
    assert "cannot read the gateway configuration" in result.output  # handled, not a traceback


def test_missing_paths_are_errors_not_tracebacks(cli, tmp_path: Path) -> None:
    for command in (["status"], ["resume"], ["stop"], ["analyze"]):
        result = cli(*command, str(tmp_path / "missing"))
        assert result.exit_code == 1
        assert "no such file" in result.output
    result = cli("status", str(tmp_path))
    assert result.exit_code == 1
    assert "not a run directory" in result.output


def test_relative_paths_fall_back_to_the_repository_root(cli, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    result = cli("budget", "estimate", "configs/experiments/smoke-free.toml")
    assert result.exit_code == 0, result.output
    assert "costs nothing" in result.output


def test_placeholder_detection() -> None:
    data = {"name": "<<FILL: x>>", "a": [{"b": "ok", "c": "<<fill broken"}], "n": 3}
    assert find_placeholders(data) == ["name: <<FILL: x>>", "a[0].c: <<fill broken"]
    assert find_placeholders({"name": "fine", "tasks": ["a<b>c"]}) == []


def test_module_entry_point_runs() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "cascadebench.cli", "--help"],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "Usage: cb" in done.stdout
