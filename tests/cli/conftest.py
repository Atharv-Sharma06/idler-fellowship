"""Fixtures for the ``cb`` command-line tests.

Budget tests use ledgers under ``tmp_path`` only; nothing here ever touches a
real ledger, and no test can launch a paid agent (``cascadebench.runner.run``
is replaced by a tripwire wherever a paid path is exercised).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from cli_helpers import SMOKE
from typer.testing import CliRunner

from cascadebench.cli import app


@pytest.fixture
def cli() -> Callable[..., Any]:
    """Invoke ``cb`` in-process: ``cli("run", "x.toml", input="...")``."""
    runner = CliRunner()

    def invoke(*args: str, input: str | None = None) -> Any:
        return runner.invoke(app, list(args), input=input, catch_exceptions=False)

    return invoke


@pytest.fixture
def paid_spec(tmp_path: Path) -> Path:
    """A filled-in copy of the pilot template on the smoke task (must never be launched)."""
    text = f"""
name = "cli-test-paid"
tasks = ["{SMOKE}"]
attempts = 2
secrets_env_file = "{tmp_path / ".env.experiment"}"

[[conditions]]
id = "opus"
agent = "claude-code"
model = "anthropic/claude-opus-5-5"
agent_version = "2.1.100"
effort = "high"
api_key_name = "CASCADEBENCH_ANTHROPIC_API_KEY"
kwargs = {{ max_turns = "5" }}
[conditions.cost]
expected_usd = "0.80"
upper_usd = "2.50"
assumption = "test assumption, not measured"
"""
    path = tmp_path / "paid.toml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def no_launch(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Make any call of the runner's run/resume fail the test (and record it)."""
    import cascadebench.runner as runner

    calls: list[Any] = []

    def tripwire(*args: Any, **kwargs: Any) -> Any:
        calls.append((args, kwargs))
        raise AssertionError("the runner was called on a path that must refuse first")

    monkeypatch.setattr(runner, "run", tripwire)
    monkeypatch.setattr(runner, "resume", tripwire)
    return calls
