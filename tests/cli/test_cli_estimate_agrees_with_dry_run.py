"""``cb run --dry-run`` and ``cb budget estimate`` make one estimate from one input.

They used to differ: the dry run priced the gateway's plan for the trials still to run (taken from
the spec and its journal), the estimate for the plan file's own ``trials``; and both used the plan
file's ``concurrency`` whatever ``--concurrency`` said.  Now both take the trials still to run and
the concurrency that will actually be used from :func:`cascadebench.runner.estimate_inputs`, and
the first line of the gateway's estimate says which numbers were used.

The gateway configuration and plan are real files read by the real gateway package; the ledger is
a temporary one; nothing is launched, nothing is paid.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from cli_helpers import SMOKE

from cascadebench.budget import Ledger, record_authorization

#: One task and ``attempts = 2``: the spec has 2 trials of the condition.  The plan file says 200
#: trials at concurrency 40: a draft that the dry run and the estimate must not take at its word.
PLAN_TRIALS = 200
PLAN_CONCURRENCY = 40

PLAN = f"""[plan]
name = "cli-est"
ceiling_usd = "17"
concurrency = {PLAN_CONCURRENCY}
[[conditions]]
id = "opus-gw"
model = "claude-opus-5-5"
trials = {PLAN_TRIALS}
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


def write_files(tmp_path: Path, *, spec_extra: str = "", cap: str = "4") -> Path:
    """A gateway configuration, its plan and an experiment spec that references both."""
    key = tmp_path / "provider.key"
    key.write_text("placeholder\n")
    key.chmod(0o600)
    (tmp_path / "gateway.toml").write_text(
        "\n".join(
            [
                "[gateway]",
                'experiment = "cli-est"',
                f'ledger = "{tmp_path / "gw-ledger.jsonl"}"',
                'ceiling_usd = "17"',
                'per_request_cap_usd = "2.00"',
                'models = ["claude-opus-5-5"]',
                f'api_key_file = "{key}"',
                f'state_dir = "{tmp_path / "state"}"',
                "max_output_tokens = 8192",
                "allow_stale_prices = true",
                f'per_session_cap_usd = "{cap}"',
            ]
        )
        + "\n"
    )
    (tmp_path / "plan.toml").write_text(PLAN)
    spec = tmp_path / "gw.toml"
    spec.write_text(
        f"""
name = "cli-est"
tasks = ["{SMOKE}"]
attempts = 2
{spec_extra}
[routes]
gateway_config = "gateway.toml"
gateway_plan = "plan.toml"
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


def estimate_block(output: str) -> list[str]:
    """The gateway's estimate as printed: from the line that says what it was made for to its verdict
    and flags (indentation removed: the dry run nests it under ``gateway:``)."""
    lines = [line.strip() for line in output.splitlines()]
    start = next(i for i, line in enumerate(lines) if line.startswith("made for the trials still"))
    end = max(i for i, line in enumerate(lines) if line.startswith(("VERDICT", "FLAG")))
    return lines[start : end + 1]


def both(cli: Any, spec: Path, *extra: str) -> tuple[Any, Any]:
    dry = cli("run", str(spec), "--dry-run", *extra)
    estimate = cli("budget", "estimate", str(spec), *extra)
    return dry, estimate


@pytest.mark.parametrize("concurrency", [1, 3, 40])
def test_both_commands_make_the_same_estimate_for_the_concurrency_that_will_be_used(
    cli: Any, tmp_path: Path, concurrency: int
) -> None:
    spec = write_files(tmp_path)
    dry, estimate = both(cli, spec, "--concurrency", str(concurrency))
    assert dry.exit_code in (0, 1) and estimate.exit_code in (0, 1)
    block = estimate_block(dry.output)
    assert block == estimate_block(
        estimate.output
    )  # the same lines, the same verdict, the same flags
    text = "\n".join(block)
    # the number used is the one asked for, and it is said where it comes from
    assert f"at concurrency {concurrency} (--concurrency)" in block[0]
    assert f"in flight at concurrency {concurrency} " in text
    # the trials are the spec's (1 task x 2 attempts), not the plan file's 200
    assert "(opus-gw 2)" in block[0]
    replaced = f"the plan file's own trials opus-gw {PLAN_TRIALS}"
    replaced += (
        " is not used"
        if concurrency == PLAN_CONCURRENCY  # the plan file's number happens to be the one used
        else f" and concurrency {PLAN_CONCURRENCY} are not used"
    )
    assert replaced in block[0]
    row = next(line for line in block if line.startswith("opus-gw"))
    assert row.split()[2] == "2"


def test_the_verdict_follows_the_concurrency_of_the_run(cli: Any, tmp_path: Path) -> None:
    """One request in flight fits the ceiling; forty reserve more than the ceiling holds."""
    spec = write_files(tmp_path)
    for command in (("run", str(spec), "--dry-run"), ("budget", "estimate", str(spec))):
        low = cli(*command, "--concurrency", "1")
        high = cli(*command, "--concurrency", "40")
        assert "VERDICT: OK" in low.output and "CONCURRENCY_TOO_HIGH" not in low.output
        assert "FLAG CONCURRENCY_TOO_HIGH" in high.output and "VERDICT: AT_RISK" in high.output
        assert "VERDICT: OK" not in high.output


def test_without_the_option_both_use_the_spec_and_then_the_settings(
    cli: Any, tmp_path: Path
) -> None:
    from cascadebench.config import load_settings

    default = load_settings().concurrency.trials
    dry, estimate = both(cli, write_files(tmp_path))
    first = estimate_block(dry.output)[0]
    assert first == estimate_block(estimate.output)[0]
    assert f"at concurrency {default} (settings concurrency.trials)" in first
    other = tmp_path / "with-spec-concurrency"
    other.mkdir()
    spec = write_files(other, spec_extra="concurrency = 5")
    dry, estimate = both(cli, spec)
    for output in (dry.output, estimate.output):
        assert "at concurrency 5 (the spec's concurrency)" in estimate_block(output)[0]
    # --concurrency wins over the spec
    dry, estimate = both(cli, spec, "--concurrency", "2")
    for output in (dry.output, estimate.output):
        assert "at concurrency 2 (--concurrency)" in estimate_block(output)[0]


def test_both_commands_take_the_trials_still_to_run_from_the_run_directory(
    cli: Any, tmp_path: Path
) -> None:
    """A unit already done is not priced again, by either command."""
    from cascadebench.checkpoint import RunJournal
    from cascadebench.config import load_settings
    from cascadebench.runner import estimate_inputs, load_spec, make_units, spec_hash
    from cascadebench.runner.engine import _plan_hash, _planned_snapshots
    from cascadebench.runner.layout import RunPaths

    spec_path = write_files(tmp_path)
    spec = load_spec(spec_path)
    run_dir = tmp_path / "run"
    fresh = estimate_inputs(spec, settings=load_settings(), run_dir=run_dir)
    assert fresh.trials == {"opus-gw": 2} and (fresh.n_units, fresh.n_done) == (2, 0)
    # a run directory whose journal holds one finished unit of the two
    paths = RunPaths(run_dir.absolute())
    snapshots = _planned_snapshots(spec, paths)
    units = make_units(spec.name, snapshots, [c.id for c in spec.conditions], spec.attempts)
    assert spec_hash(spec)
    run_dir.mkdir()
    journal = RunJournal(paths.journal, "test-session")
    journal.register([unit.work_unit for unit in units], _plan_hash(spec, units))
    journal.claim(units[0].unit_id)
    journal.complete(units[0].unit_id, {"status": "VALID"})
    dry, estimate = both(cli, spec_path, "--run-dir", str(run_dir), "--concurrency", "2")
    block = estimate_block(dry.output)
    assert block == estimate_block(estimate.output)
    assert "(opus-gw 1)" in block[0]  # one of the two trials is done: one is left
    assert "2 unit(s), 1 done" in estimate.output.replace("run directory", "").replace(
        str(run_dir), ""
    )
    # nothing left: the estimate says so for both
    journal.claim(units[1].unit_id)
    journal.complete(units[1].unit_id, {"status": "VALID"})
    dry, estimate = both(cli, spec_path, "--run-dir", str(run_dir), "--concurrency", "2")
    assert "(opus-gw 0)" in estimate_block(dry.output)[0]
    assert estimate_block(dry.output) == estimate_block(estimate.output)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.grant(amount=Decimal("17"), source="test grant", ref="tmp")
    args = ("--run-dir", str(run_dir), "--concurrency", "2", "--ledger", str(ledger.path))
    assert "nothing paid is runnable" in cli("run", str(spec_path), "--dry-run", *args).output
    assert "nothing paid is left to run" in cli("budget", "estimate", str(spec_path), *args).output


def test_the_gate_line_is_the_same_for_both(cli: Any, tmp_path: Path) -> None:
    spec = write_files(tmp_path)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.grant(amount=Decimal("17"), source="test grant", ref="tmp")
    record_authorization(
        ledger,
        experiment="cli-est",
        limit=Decimal("17"),
        approved_by="pytest",
        instruction="fixture",
    )
    dry, estimate = both(cli, spec, "--ledger", str(ledger.path), "--concurrency", "1")
    assert estimate_block(dry.output) == estimate_block(estimate.output)
    # 2 trials x the upper estimate of 1.25 USD: the same amount in both gate lines
    assert "budget gate: would pass" in dry.output
    assert "budget gate for 2.5 USD: would pass" in estimate.output


def test_the_real_run_preflight_uses_the_same_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal of a real run is made from the numbers the dry run showed."""
    from cascadebench.config import load_settings
    from cascadebench.runner import GatewaySetupError, engine, load_spec
    from cascadebench.runner.layout import RunPaths

    spec = load_spec(write_files(tmp_path))
    paths = RunPaths((tmp_path / "run").absolute())
    seen: dict[str, Any] = {}
    real = engine.gateway_setup

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(engine, "gateway_setup", spy)
    with pytest.raises(GatewaySetupError, match="CONCURRENCY_TOO_HIGH"):
        engine._preflight_gateway(
            spec, paths, None, concurrency=40, concurrency_source="--concurrency"
        )
    assert seen["trials"] == {"opus-gw": 2} and seen["concurrency"] == 40
    assert seen["concurrency_source"] == "--concurrency"
    notes = engine._preflight_gateway(spec, paths, None, concurrency=1, concurrency_source="x")
    assert all("CONCURRENCY_TOO_HIGH" not in note for note in notes)  # warnings only, no refusal
    assert load_settings()  # the settings are only read, never changed


# ------------------------------------------------------------------ the confirmation text (item 5)


def direct_spec(tmp_path: Path) -> Path:
    path = tmp_path / "direct.toml"
    path.write_text(
        f"""
name = "cli-direct"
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
    )
    return path


def authorized_ledger(tmp_path: Path, name: str) -> Path:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.grant(amount=Decimal("17"), source="test grant", ref="tmp")
    record_authorization(
        ledger, experiment=name, limit=Decimal("17"), approved_by="pytest", instruction="fixture"
    )
    return ledger.path


@pytest.fixture
def no_docker_no_harbor(monkeypatch: pytest.MonkeyPatch) -> None:
    """The paid rails stop at the typed confirmation: nothing may reach Docker or Harbor."""
    import cascadebench.cli.commands as commands
    import cascadebench.runner.engine as engine

    def tripwire(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("nothing may be launched in this test")

    monkeypatch.setattr(commands, "_docker_reachable", lambda: "docker is not used in this test")
    monkeypatch.setattr(engine, "run_job", tripwire)


def test_the_gateway_route_does_not_claim_a_reservation(
    cli: Any, tmp_path: Path, no_docker_no_harbor: None
) -> None:
    spec = write_files(tmp_path)
    ledger = authorized_ledger(tmp_path, "cli-est")
    plan_args = ("--concurrency", "1", "--ledger", str(ledger), "--run-dir", str(tmp_path / "run"))
    wrong = cli("run", str(spec), *plan_args, "--yes-i-am-the-user", input="not-the-name\n")
    assert wrong.exit_code == 3 and "did not match" in wrong.output  # still refused, still typed
    text = wrong.output
    assert "reserved upper estimate" not in text
    assert (
        "This launches PAID trials of 'cli-est' through the gateway; upper estimate 2.50 USD,"
        " checked against the authorization only: the runner reserves nothing, the gateway"
        " reserves every request itself against its ceiling." in text
    )
    assert "total upper (checked against the authorization, not reserved): 2.50 USD" in text
    assert "(to be reserved)" not in text
    assert "reserves nothing" in text  # the header of the cost lines says it too
    # the confirmation is the same: the experiment name, typed, exactly as before
    assert "type the experiment name exactly (cli-est)" in text
    ok = cli("run", str(spec), *plan_args, "--yes-i-am-the-user", input="cli-est\n")
    assert ok.exit_code == 1 and "Docker is not reachable" in ok.output  # past the confirmation


def test_the_direct_route_keeps_its_wording_because_it_does_reserve(
    cli: Any, tmp_path: Path, no_docker_no_harbor: None
) -> None:
    spec = direct_spec(tmp_path)
    ledger = authorized_ledger(tmp_path, "cli-direct")
    result = cli(
        "run", str(spec), "--ledger", str(ledger), "--run-dir", str(tmp_path / "run"),
        "--yes-i-am-the-user", input="not-the-name\n",
    )  # fmt: skip
    assert result.exit_code == 3 and "did not match" in result.output
    assert (
        "This launches PAID trials of 'cli-direct'; reserved upper estimate 5.0 USD."
        in result.output
    )
    assert "total upper (to be reserved): 5.0 USD" in result.output
    assert "cost estimate (per trial, upper reserved by the gate):" in result.output
    assert "through the gateway" not in result.output


def test_a_spec_with_both_routes_says_which_part_is_reserved(tmp_path: Path) -> None:
    from decimal import Decimal as D

    from cascadebench.runner import CostLine, ExperimentPlan

    def plan(*lines: CostLine) -> ExperimentPlan:
        return ExperimentPlan(
            experiment="mixed", run_dir=tmp_path, spec_hash="0" * 64, concurrency=2, tasks=(),
            n_units=0, n_done=0, n_runnable=0, batches=(), paid=True, cost=lines,
            missing_estimates=(), gate="would pass",
        )  # fmt: skip

    direct = CostLine("a", 2, D("0.8"), D("2.5"), "x", "direct")
    gateway = CostLine("b", 2, D("0.4"), D("1.25"), "x", "gateway")
    assert plan(direct).paid_notice() == (
        "This launches PAID trials of 'mixed'; reserved upper estimate 5.0 USD."
    )
    mixed = plan(direct, gateway)
    assert mixed.reserved_upper_total == D("5.0") and mixed.gateway_upper_total == D("2.50")
    notice = mixed.paid_notice()
    assert "reserved upper estimate 5.0 USD for the direct conditions" in notice
    assert "upper estimate of 2.50 USD for the gateway conditions" in notice
    assert "the runner reserves nothing" in notice
    text = mixed.render()
    assert "total upper to be reserved (direct conditions): 5.0 USD" in text
    assert (
        "total upper checked against the authorization only (gateway conditions): 2.50 USD" in text
    )
