"""``cb run`` and ``cb budget estimate`` on a gateway spec: the gateway's verdicts, visible and binding.

The gateway configuration and plan are real files read by the real gateway package; the ledger is a
temporary one without any authorization; nothing is launched, nothing is paid.  ``cascadebench.runner.run``
is never reached with a paid batch (the ``no_harbor`` fixture is a tripwire on Harbor itself).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from cli_helpers import SMOKE

from cascadebench.budget import Ledger


@pytest.fixture
def no_harbor(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Fail the test (and record the call) if the runner ever starts Harbor."""
    import cascadebench.runner.engine as engine

    calls: list[Any] = []

    def tripwire(*args: Any, **kwargs: Any) -> Any:
        calls.append((args, kwargs))
        raise AssertionError("Harbor must not be started on a path that refuses first")

    monkeypatch.setattr(engine, "run_job", tripwire)
    return calls


PLAN = """[plan]
name = "cli-gw"
ceiling_usd = "17"
concurrency = 2
[[conditions]]
id = "opus-gw"
model = "claude-opus-5-5"
trials = 4
max_tokens = 4096
[conditions.typical]
requests = 10
prefix_tokens = 4000
tool_result_tokens = 400
output_tokens = 400
uncached_input_tokens = 100
[conditions.pessimistic]
requests = 25
prefix_tokens = 4000
tool_result_tokens = 800
output_tokens = 800
uncached_input_tokens = 200
"""


def write_files(tmp_path: Path, *, cap: str | None, extra_routes: str = "") -> Path:
    """A gateway configuration, its plan and an experiment spec that references both."""
    key = tmp_path / "provider.key"
    key.write_text("placeholder\n")
    key.chmod(0o600)
    lines = [
        "[gateway]",
        'experiment = "cli-gw"',
        f'ledger = "{tmp_path / "gw-ledger.jsonl"}"',
        'ceiling_usd = "17"',
        'per_request_cap_usd = "2.00"',
        'models = ["claude-opus-5-5"]',
        f'api_key_file = "{key}"',
        f'state_dir = "{tmp_path / "state"}"',
        "max_output_tokens = 8192",
        "allow_stale_prices = true",
    ]
    if cap is not None:
        lines.append(f'per_session_cap_usd = "{cap}"')
    (tmp_path / "gateway.toml").write_text("\n".join(lines) + "\n")
    (tmp_path / "plan.toml").write_text(PLAN)
    spec = tmp_path / "gw.toml"
    spec.write_text(
        f"""
name = "cli-gw"
tasks = ["{SMOKE}"]
attempts = 2
[routes]
gateway_config = "gateway.toml"
gateway_plan = "plan.toml"
{extra_routes}
[[conditions]]
id = "opus-gw"
agent = "terminus-2"
route = "gateway"
model = "anthropic/claude-opus-5-5"
base_url = "http://127.0.0.1:18435"
api_key_name = "CB_GATEWAY_TOKEN"
kwargs = {{ enable_summarize = "false", max_turns = "20" }}
[conditions.sampling]
temperature = "provider-default"
max_tokens = 4096
seed = "unseeded"
[conditions.cost]
expected_usd = "0.40"
upper_usd = "1.25"
assumption = "stated for the test"
"""
    )
    return spec


def test_the_dry_run_shows_the_gateways_verdict_and_nothing_is_written(
    cli: Any, tmp_path: Path
) -> None:
    spec = write_files(tmp_path, cap="4")
    run_dir = tmp_path / "run"
    result = cli("run", str(spec), "--dry-run", "--run-dir", str(run_dir))
    assert result.exit_code == 0, result.output
    assert "VERDICT: OK" in result.output and "per-trial cap 4 USD" in result.output
    assert "WOULD REFUSE: no ledger given" in result.output  # the budget gate, as before
    assert not run_dir.exists()


@pytest.mark.parametrize(
    ("cap", "verdict", "flags"),
    [
        ("0.7", "AT_RISK", ["TRIAL_CAP_BELOW_UPPER"]),
        ("0.6", "AT_RISK", ["TRIAL_CAP_BELOW_UPPER", "TRIAL_CAP_TOO_TIGHT"]),
        ("0.05", "NOT_FEASIBLE", ["TRIAL_CAP_BELOW_RESERVATION", "TRIAL_CAP_BELOW_EXPECTED"]),
    ],
)
def test_the_dry_run_names_every_flag_and_says_a_real_run_would_be_refused(
    cli: Any, tmp_path: Path, cap: str, verdict: str, flags: list[str]
) -> None:
    result = cli("run", str(write_files(tmp_path, cap=cap)), "--dry-run")
    assert result.exit_code == 0, result.output
    assert f"VERDICT: {verdict}" in result.output
    for flag in flags:
        assert f"FLAG {flag}" in result.output
    assert "WOULD REFUSE: the gateway's estimate says" in result.output


def granted_ledger(tmp_path: Path) -> Path:
    path = tmp_path / "ledger.jsonl"
    Ledger(path).grant(amount=Decimal("17"), source="test grant", ref="tmp")  # no authorization
    return path


def test_a_real_run_is_refused_for_the_estimate_before_anything_is_asked_or_written(
    cli: Any, tmp_path: Path, no_harbor: list[Any]
) -> None:
    spec = write_files(tmp_path, cap="0.6")
    run_dir = tmp_path / "run"
    ledger = str(granted_ledger(tmp_path))
    result = cli("run", str(spec), "--ledger", ledger, "--run-dir", str(run_dir))
    assert result.exit_code == 3, result.output
    assert "gateway setup: " in result.output and "AT_RISK" in result.output
    assert "accepted_estimate_flags" in result.output
    assert "typed" not in result.output.lower()  # refused before the owner is asked to confirm
    assert not (run_dir / "journal.jsonl").exists() and no_harbor == []


def test_the_owners_written_acceptance_of_the_flags_lets_the_run_reach_the_budget_gate(
    cli: Any, tmp_path: Path, no_harbor: list[Any]
) -> None:
    spec = write_files(
        tmp_path,
        cap="0.6",
        extra_routes='accepted_estimate_flags = ["TRIAL_CAP_BELOW_UPPER", "TRIAL_CAP_TOO_TIGHT"]',
    )
    dry = cli("run", str(spec), "--dry-run")
    assert dry.exit_code == 0 and "accepted in the spec" in dry.output
    assert "WOULD REFUSE: the gateway's estimate" not in dry.output
    ledger = str(granted_ledger(tmp_path))
    result = cli("run", str(spec), "--ledger", ledger, "--run-dir", str(tmp_path / "run"))
    # past the estimate, the budget gate is what refuses: no authorization is on record
    assert result.exit_code == 3 and "authorization" in result.output
    assert "gateway setup" not in result.output
    assert no_harbor == []


def test_a_gateway_configuration_without_a_trial_cap_makes_the_spec_invalid(
    cli: Any, tmp_path: Path, no_harbor: list[Any]
) -> None:
    spec = write_files(tmp_path, cap=None)
    for args in (
        ["run", str(spec)],
        ["run", str(spec), "--dry-run"],
        ["budget", "estimate", str(spec)],
    ):
        result = cli(*args)
        assert result.exit_code == 1, (args, result.output)
        assert "per_session_cap_usd" in result.output
    assert no_harbor == []


def test_budget_estimate_prints_the_gateways_verdict_and_fails_when_a_run_would_be_refused(
    cli: Any, tmp_path: Path
) -> None:
    ok = cli("budget", "estimate", str(write_files(tmp_path, cap="4")))
    assert ok.exit_code == 0, ok.output
    assert "VERDICT: OK" in ok.output and "per-trial cap 4 USD" in ok.output
    assert "WOULD REFUSE" not in ok.output
    other = tmp_path / "tight"
    other.mkdir()
    risky = cli("budget", "estimate", str(write_files(other, cap="0.6")))
    assert risky.exit_code == 1, risky.output
    assert (
        "FLAG TRIAL_CAP_TOO_TIGHT" in risky.output and "FLAG TRIAL_CAP_BELOW_UPPER" in risky.output
    )
    assert "WOULD REFUSE: the gateway" in risky.output and "would refuse a real run" in risky.output
