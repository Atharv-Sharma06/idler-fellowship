"""``estimate`` and the per-session (per-trial) cost cap: a plan whose trials would hit it is flagged."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from gwsupport import PRICING_PATH
from test_estimate import PESSIMISTIC, TYPICAL, condition, plan

from cascadebench.budget import load_price_table
from cascadebench.gateway import ConfigError, PlanSpec, evaluate_plan, load_plan
from cascadebench.gateway.cli import main

D = Decimal
PRICES = load_price_table(PRICING_PATH)


def flags_of(report) -> dict[str, str]:  # type: ignore[no-untyped-def]
    return {flag.split(":", 1)[0]: flag for flag in report.flags}


def per_trial() -> tuple[Decimal, Decimal, Decimal]:
    typical = PRICES.requests_cost("claude-opus-5-5", TYPICAL.request_usages())
    upper = PRICES.requests_cost("claude-opus-5-5", PESSIMISTIC.request_usages())
    reservation = evaluate_plan(plan(), PRICES).worst_case_reservation
    return typical, upper, reservation


def test_a_plan_without_a_cap_has_no_cap_flags() -> None:
    report = evaluate_plan(plan(), PRICES)
    assert report.per_session_cap is None
    assert not [f for f in report.flags if f.startswith("TRIAL_CAP")]
    assert report.to_dict()["per_session_cap_usd"] is None


def test_a_generous_cap_raises_nothing() -> None:
    _, upper, reservation = per_trial()
    report = evaluate_plan(plan(per_session_cap_usd=upper + reservation + D("1")), PRICES)
    assert not [f for f in report.flags if f.startswith("TRIAL_CAP")]
    assert report.to_dict()["per_session_cap_usd"] == str(upper + reservation + D("1"))
    assert "per-session (per-trial) cost cap" in report.render()


def test_a_cap_below_the_expected_cost_of_a_trial_is_not_feasible() -> None:
    typical, _, _ = per_trial()
    cap = typical - D("0.0001")
    report = evaluate_plan(plan(per_session_cap_usd=cap), PRICES)
    flags = flags_of(report)
    assert "TRIAL_CAP_BELOW_EXPECTED" in flags and "'opus'" in flags["TRIAL_CAP_BELOW_EXPECTED"]
    assert report.verdict == "NOT_FEASIBLE" and not report.can_respect_ceiling


def test_a_cap_that_holds_the_trial_and_one_reservation_but_not_both_is_at_risk() -> None:
    typical, _, reservation = per_trial()
    cap = max(typical, reservation)  # holds either, but not a typical trial plus a reservation
    assert typical + reservation > cap
    report = evaluate_plan(plan(per_session_cap_usd=cap), PRICES)
    flags = flags_of(report)
    assert "TRIAL_CAP_BELOW_EXPECTED" not in flags and "TRIAL_CAP_BELOW_RESERVATION" not in flags
    assert "TRIAL_CAP_TOO_TIGHT" in flags
    assert report.verdict == "AT_RISK"


def test_a_cap_below_one_reservation_is_not_feasible_even_if_trials_are_cheap() -> None:
    typical, _, reservation = per_trial()
    assert reservation > typical
    report = evaluate_plan(plan(per_session_cap_usd=reservation - D("0.0001")), PRICES)
    assert "TRIAL_CAP_BELOW_RESERVATION" in flags_of(report)
    assert report.verdict == "NOT_FEASIBLE"


def test_a_cap_between_the_expected_and_the_pessimistic_cost_is_only_at_risk() -> None:
    typical, upper, reservation = per_trial()
    cap = typical + reservation + D("0.01")
    assert cap < upper
    report = evaluate_plan(plan(per_session_cap_usd=cap), PRICES)
    flags = flags_of(report)
    assert set(flags) >= {"TRIAL_CAP_BELOW_UPPER"} and "TRIAL_CAP_BELOW_EXPECTED" not in flags
    assert "TRIAL_CAP_TOO_TIGHT" not in flags
    assert report.verdict == "AT_RISK"


def test_every_condition_is_judged_by_its_own_cost() -> None:
    cheap = condition(id="cheap", model="claude-haiku-5-5")
    dear = condition(id="dear", model="claude-fable-5-2")
    report = evaluate_plan(plan(cheap, dear, per_session_cap_usd=D("1")), PRICES)
    text = " ".join(report.flags)
    assert "'dear'" in text and "'cheap'" not in text


def test_a_cap_above_the_ceiling_is_noted_as_without_effect() -> None:
    report = evaluate_plan(plan(per_session_cap_usd=D("100")), PRICES)
    assert any("no effect" in note for note in report.notes)


def test_the_cap_is_read_from_the_plan_file_and_overridden_by_the_command_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (
        Path(__file__).resolve().parents[2] / "src/cascadebench/gateway/examples/plan.example.toml"
    ).read_text()
    assert 'per_session_cap_usd = "4"' in text
    path = tmp_path / "plan.toml"
    path.write_text(text)
    assert load_plan(path).per_session_cap_usd == D("4")
    assert main(["estimate", "--plan", str(path), "--json"]) in (0, 1)
    assert json.loads(capsys.readouterr().out)["per_session_cap_usd"] == "4"
    main(["estimate", "--plan", str(path), "--json", "--session-cap", "0.5"])
    document = json.loads(capsys.readouterr().out)
    assert document["per_session_cap_usd"] == "0.5" and document["verdict"] == "NOT_FEASIBLE"
    assert any(flag.startswith("TRIAL_CAP_BELOW_EXPECTED") for flag in document["flags"])
    assert main(["estimate", "--plan", str(path), "--session-cap", "abc"]) == 1
    assert "--session-cap" in capsys.readouterr().err


@pytest.mark.parametrize("value", [D("0"), D("-1")])
def test_a_non_positive_cap_is_refused(value: Decimal) -> None:
    with pytest.raises(ConfigError):
        PlanSpec(
            name="x", ceiling_usd=D("17"), conditions=(condition(),), per_session_cap_usd=value
        )
