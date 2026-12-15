"""The command line: verify, status, recover, estimate (serve is covered by test_recovery)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from gwsupport import EXPERIMENT, MODELS, PRICING_PATH, Harness, TickingClock, make_ledger
from mock_upstream import FAKE_KEY, usage

from cascadebench.budget import Ledger, load_price_table
from cascadebench.gateway import BudgetController
from cascadebench.gateway.cli import main

D = Decimal


def write_config(tmp_path: Path, config: Any, **extra: str) -> Path:
    lines = {
        "experiment": f'"{config.experiment}"',
        "ledger": f'"{config.ledger}"',
        "ceiling_usd": '"17"',
        "per_request_cap_usd": '"3"',
        "models": json.dumps(list(MODELS)),
        "api_key_file": f'"{config.api_key_file}"',
        "upstream_base_url": f'"{config.upstream_base_url}"',
        "state_dir": f'"{config.state_dir}"',
    }
    lines.update(extra)
    path = tmp_path / "gateway.toml"
    path.write_text("[gateway]\n" + "\n".join(f"{k} = {v}" for k, v in lines.items()) + "\n")
    return path


@pytest.fixture
def cfg(make_config: Callable[..., Any], tmp_path: Path) -> tuple[Any, Path]:
    config = make_config()
    make_ledger(config.ledger)
    return config, write_config(tmp_path, config)


def test_verify_says_ready_for_a_sound_setup(
    cfg: tuple[Any, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, path = cfg
    assert main(["verify", "--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "READY" in out and "[FAIL]" not in out
    assert "authorization of 'pilot': 17 USD" in out
    assert FAKE_KEY not in out


def test_verify_json(cfg: tuple[Any, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, path = cfg
    assert main(["verify", "--config", str(path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ready"] is True and report["checks"]


@pytest.mark.parametrize(
    "breakage",
    ["no-authorization", "corrupt-ledger", "missing-key", "loose-key", "stale", "ceiling-reached"],
)
def test_verify_refuses_every_unsafe_setup(
    cfg: tuple[Any, Path],
    capsys: pytest.CaptureFixture[str],
    breakage: str,
    tmp_path: Path,
) -> None:
    config, path = cfg
    extra: dict[str, str] = {}
    if breakage == "no-authorization":
        make_ledger(config.ledger.with_name("fresh.jsonl"), limit=None)
        path = write_config(tmp_path, config, ledger=f'"{config.ledger.with_name("fresh.jsonl")}"')
    elif breakage == "corrupt-ledger":
        config.ledger.write_bytes(config.ledger.read_bytes() + b"junk\n")
    elif breakage == "missing-key":
        config.api_key_file.unlink()
    elif breakage == "loose-key":
        config.api_key_file.chmod(0o644)
    elif breakage == "stale":
        # a copy of the real table dated long ago: stale whatever today and as_of are
        old = tmp_path / "old-pricing.toml"
        text = PRICING_PATH.read_text(encoding="utf-8")
        old.write_text(re.sub(r"(?m)^as_of = .*$", "as_of = 2020-01-01", text), encoding="utf-8")
        path = write_config(tmp_path, config, pricing_path=f'"{old}"', max_price_age_days="0")
    elif breakage == "ceiling-reached":
        Ledger(config.ledger).record_spend(
            experiment=EXPERIMENT,
            unit="u",
            amount=D("17"),
            model="claude-opus-5-5",
            source="price_table",
            source_ref="r",
        )
    del extra
    assert main(["verify", "--config", str(path)]) == 1
    out = capsys.readouterr().out
    assert "NOT READY" in out and "[FAIL]" in out
    assert FAKE_KEY not in out


def test_status_shows_the_budget_and_the_request_log(
    start_gateway: Callable[..., Harness], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = start_gateway()
    h.mock.default_reply.usage = usage(100, 50)  # type: ignore[misc]
    assert h.post().status_code == 200
    assert h.post(token="wrong").status_code == 401
    path = write_config(tmp_path, h.config)
    assert main(["status", "--config", str(path), "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["running"] is True and status["gateway"]["session"]
    assert status["spent_usd"] == "0.0014" and status["reserved_usd"] == "0"
    assert status["ceiling_usd"] == "17"
    assert status["log"]["outcomes"] == {"ok": 1, "refused": 1}
    assert status["log"]["refusals"] == {"bad_token": 1}
    assert main(["status", "--config", str(path)]) == 0
    assert "RUNNING" in capsys.readouterr().out


def test_status_warns_about_reservations_of_a_dead_session(
    cfg: tuple[Any, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    config, path = cfg
    ledger = Ledger(config.ledger, clock=TickingClock())
    controller = BudgetController(
        config=config,
        ledger=ledger,
        prices=load_price_table(Path(__file__).resolve().parents[2] / "configs" / "pricing.toml"),
        session="dead",
    )
    controller.reserve(
        request_id=controller.new_request_id(),
        model="claude-opus-5-5",
        amount=D("0.3"),
        input_bound=1,
        max_tokens=1,
        basis="t",
    )
    assert main(["status", "--config", str(path)]) == 0
    assert "WARNING: 1 reservation(s)" in capsys.readouterr().out
    assert main(["recover", "--config", str(path)]) == 0
    assert "booked 1 open reservation(s) as spent: 0.3 USD" in capsys.readouterr().out
    assert ledger.state().total.spent == D("0.3") and ledger.state().total.reserved == 0
    assert main(["recover", "--config", str(path)]) == 0
    assert "booked 0 open reservation(s)" in capsys.readouterr().out


def test_recover_refuses_while_a_gateway_is_running(
    start_gateway: Callable[..., Harness], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = start_gateway()
    assert main(["recover", "--config", str(write_config(tmp_path, h.config))]) == 2
    assert "another gateway" in capsys.readouterr().err


PLAN = """
[plan]
name = "cli-plan"
ceiling_usd = "17"
concurrency = 2

[[conditions]]
id = "opus"
model = "claude-opus-5-5"
trials = TRIALS
max_tokens = 2000

[conditions.typical]
requests = 20
prefix_tokens = 6000
tool_result_tokens = 700
output_tokens = 400
uncached_input_tokens = 150

[conditions.pessimistic]
requests = 40
prefix_tokens = 6000
tool_result_tokens = 1500
output_tokens = 900
uncached_input_tokens = 300
"""


def test_estimate_exit_codes_follow_the_verdict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ok = tmp_path / "ok.toml"
    ok.write_text(PLAN.replace("TRIALS", "3"))
    assert main(["estimate", "--plan", str(ok)]) == 0
    assert "VERDICT: OK" in capsys.readouterr().out
    big = tmp_path / "big.toml"
    big.write_text(PLAN.replace("TRIALS", "500"))
    assert main(["estimate", "--plan", str(big), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["verdict"] == "NOT_FEASIBLE"


def test_estimate_reads_the_amount_already_spent_from_a_ledger(
    cfg: tuple[Any, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, _ = cfg
    Ledger(config.ledger).record_spend(
        experiment=EXPERIMENT,
        unit="u",
        amount=D("16.9"),
        model="claude-opus-5-5",
        source="price_table",
        source_ref="r",
    )
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN.replace("TRIALS", "3"))
    assert main(["estimate", "--plan", str(plan), "--ledger", str(config.ledger), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["remaining_usd"] == "0.1" and report["verdict"] == "NOT_FEASIBLE"


def test_a_broken_configuration_is_a_clean_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text("[gateway]\nexperiment = 'x'\n")
    assert main(["status", "--config", str(bad)]) == 1
    assert "missing the required key" in capsys.readouterr().err


# ---------------------------------------------- an option that names something is never empty

EMPTY_OPTIONS = [
    (["status", "--experiment", ""], "--experiment"),
    (["status", "--experiment", "   "], "--experiment"),
    (["status", "--ledger", ""], "--ledger"),
    (["verify", "--experiment", ""], "--experiment"),
    (["serve", "--token-file", ""], "--token-file"),
    (["recover", "--ledger", ""], "--ledger"),
    (["status", "--config", ""], "--config"),
]
EMPTY_ESTIMATE_OPTIONS = [
    "--pricing",
    "--ledger",
    "--results-dir",
    "--gateway-log",
    "--session-cap",
]


@pytest.mark.parametrize(("extra", "flag"), EMPTY_OPTIONS)
def test_an_empty_option_is_a_usage_error_not_silently_ignored(
    cfg: tuple[Any, Path], capsys: pytest.CaptureFixture[str], extra: list[str], flag: str
) -> None:
    """``--experiment "$UNSET"`` used to fall back on the configuration's experiment, unnoticed."""
    _, path = cfg
    args = [extra[0], "--config", str(path), *extra[1:]]
    if flag == "--config":
        args = [extra[0], *extra[1:]]
    assert main(args) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        f"gateway: {flag} is empty; give it a value or leave it out"
    ]


@pytest.mark.parametrize("flag", EMPTY_ESTIMATE_OPTIONS)
def test_an_empty_estimate_option_is_a_usage_error_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    plan = tmp_path / "plan.toml"
    plan.write_text(PLAN.replace("TRIALS", "3"))
    assert main(["estimate", "--plan", str(plan), flag, ""]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        f"gateway: {flag} is empty; give it a value or leave it out"
    ]
    assert main(["estimate", "--plan", ""]) == 2
    assert capsys.readouterr().err.splitlines() == [
        "gateway: --plan is empty; give it a value or leave it out"
    ]


def test_an_option_that_was_given_is_applied_even_when_it_is_falsy_looking(
    cfg: tuple[Any, Path],
) -> None:
    """The pass-through applies what was given (``is not None``), so it cannot ignore a value."""
    import argparse

    from cascadebench.gateway.cli import _config
    from cascadebench.gateway.errors import ConfigError

    _, path = cfg
    namespace = argparse.Namespace(
        config=str(path), ledger=None, experiment=None, port=0, token_file=None
    )
    assert _config(namespace).port == 0  # a port of 0 (any) is a value, not "not given"
    namespace.experiment = "other"
    assert _config(namespace).experiment == "other"
    namespace.experiment = ""  # main() never lets this through; if it ever did, it is an error
    with pytest.raises(ConfigError):
        _config(namespace)


def test_cb_gateway_passes_the_usage_error_through(
    cfg: tuple[Any, Path],
) -> None:
    from typer.testing import CliRunner

    from cascadebench.cli import app

    _, path = cfg
    result = CliRunner().invoke(
        app,
        ["gateway", "status", "--config", str(path), "--experiment", ""],
        catch_exceptions=False,
    )
    assert result.exit_code == 2
    assert result.output.splitlines() == [
        "gateway: --experiment is empty; give it a value or leave it out"
    ]
