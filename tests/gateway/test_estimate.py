"""The pilot cost estimator: prices a plan, and says whether the gateway can run it under the ceiling."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from gwsupport import PRICING_PATH

from cascadebench.budget import AgentLoopAssumption, load_price_table
from cascadebench.gateway import ConfigError, PlanSpec, evaluate_plan, load_plan
from cascadebench.gateway.estimate import (
    ConditionSpec,
    attach_measurements,
    measured_costs_from_results,
    reservations_from_gateway_log,
)

D = Decimal
PRICES = load_price_table(PRICING_PATH)

TYPICAL = AgentLoopAssumption(
    requests=20,
    prefix_tokens=6000,
    tool_result_tokens=700,
    output_tokens=400,
    uncached_input_tokens=150,
    cache_write_ttl="5m",
)
PESSIMISTIC = AgentLoopAssumption(
    requests=40,
    prefix_tokens=6000,
    tool_result_tokens=1500,
    output_tokens=900,
    uncached_input_tokens=300,
    cache_write_ttl="5m",
)


def condition(**overrides: object) -> ConditionSpec:
    values: dict[str, object] = {
        "id": "opus",
        "model": "claude-opus-5-5",
        "trials": 10,
        "max_tokens": 2000,
        "typical": TYPICAL,
        "pessimistic": PESSIMISTIC,
    }
    values.update(overrides)
    return ConditionSpec(**values)  # type: ignore[arg-type]


def plan(*conditions: ConditionSpec, **overrides: object) -> PlanSpec:
    values: dict[str, object] = {
        "name": "t",
        "ceiling_usd": D("17"),
        "conditions": conditions or (condition(),),
        "concurrency": 2,
    }
    values.update(overrides)
    return PlanSpec(**values)  # type: ignore[arg-type]


def test_expected_and_upper_costs_come_from_the_stated_loop_shapes() -> None:
    report = evaluate_plan(plan(), PRICES)
    per_trial_typical = PRICES.requests_cost("claude-opus-5-5", TYPICAL.request_usages())
    per_trial_upper = PRICES.requests_cost("claude-opus-5-5", PESSIMISTIC.request_usages())
    (line,) = report.lines
    assert line.expected_per_trial == per_trial_typical
    assert line.upper_per_trial == per_trial_upper
    assert line.expected_total == per_trial_typical * 10
    # Re-runs: 10 percent of the trials are expected to be run again, up to 30 percent at most.
    assert report.expected_total == per_trial_typical * 10 * D("1.10")
    assert report.upper_total == per_trial_upper * 10 * D("1.30")
    assert "ASSUMPTION" in report.label
    assert any("stated assumptions" in note for note in report.notes)


def test_the_worst_case_reservation_is_the_gateway_formula_on_the_largest_prompt() -> None:
    report = evaluate_plan(plan(), PRICES)
    largest = max(usage.prompt_tokens for usage in PESSIMISTIC.request_usages())
    bound = int((D(largest) * D("1.10")).to_integral_value(rounding="ROUND_CEILING")) + 512
    expected = (D(bound) * 8 + D(2000) * 20) / 1_000_000 * D("1.10")
    assert report.worst_case_reservation == expected
    assert report.lines[0].input_bound_tokens == bound


def test_a_plan_that_fits_comfortably_is_ok() -> None:
    report = evaluate_plan(plan(condition(trials=3)), PRICES)
    assert report.verdict == "OK" and report.can_respect_ceiling and report.flags == ()


def test_a_plan_beyond_the_ceiling_is_not_feasible() -> None:
    report = evaluate_plan(plan(condition(trials=400)), PRICES)
    assert report.verdict == "NOT_FEASIBLE" and not report.can_respect_ceiling
    assert any(flag.startswith("EXPECTED_COST_ABOVE_CEILING") for flag in report.flags)


def test_a_plan_whose_pessimistic_cost_passes_the_ceiling_is_at_risk() -> None:
    probe = evaluate_plan(plan(), PRICES)
    ceiling = (probe.expected_total + probe.upper_total) / 2 + probe.in_flight_reservation * 4
    report = evaluate_plan(plan(ceiling_usd=ceiling), PRICES)
    assert report.verdict == "AT_RISK" and not report.can_respect_ceiling
    assert any(flag.startswith("UPPER_COST_ABOVE_CEILING") for flag in report.flags)


def test_requests_in_flight_that_reserve_more_than_the_ceiling_leaves_are_flagged() -> None:
    worst = evaluate_plan(plan(), PRICES).worst_case_reservation
    # The whole plan is cheap, but 40 requests in flight would reserve far more than is left.
    report = evaluate_plan(plan(condition(trials=1), concurrency=40, ceiling_usd=worst * 5), PRICES)
    assert any(flag.startswith("CONCURRENCY_TOO_HIGH") for flag in report.flags)
    assert not report.can_respect_ceiling
    assert report.max_safe_concurrency == 5
    assert report.in_flight_reservation == worst * 40


def test_one_request_that_cannot_be_reserved_makes_the_plan_infeasible() -> None:
    report = evaluate_plan(plan(condition(max_tokens=16_000), ceiling_usd=D("0.1")), PRICES)
    assert report.verdict == "NOT_FEASIBLE"
    assert any(flag.startswith("RESERVATION_ABOVE_REMAINING") for flag in report.flags)


def test_the_per_request_cap_is_checked() -> None:
    report = evaluate_plan(plan(per_request_cap_usd=D("0.01")), PRICES)
    assert any(flag.startswith("REQUEST_OVER_CAP") for flag in report.flags)


def test_the_tail_of_a_plan_is_flagged_when_reservations_would_starve_it() -> None:
    probe = evaluate_plan(plan(), PRICES)
    worst = probe.worst_case_reservation
    # Room for the expected spend and 7 reservations: 8 requests in flight fit the ceiling as a
    # whole, but once the expected spend is made only 7 of them do, so the last trials stall.
    ceiling = probe.expected_total + worst * 7
    report = evaluate_plan(plan(ceiling_usd=ceiling, concurrency=8), PRICES)
    assert report.in_flight_reservation <= report.remaining
    assert any(flag.startswith("TAIL_STARVATION") for flag in report.flags)
    assert not report.can_respect_ceiling


def test_spending_that_is_already_committed_reduces_the_room() -> None:
    free = evaluate_plan(plan(condition(trials=3)), PRICES)
    used = evaluate_plan(plan(condition(trials=3), spent_usd=D("16.5")), PRICES)
    assert used.remaining == D("0.5") and free.remaining == D("17")
    assert used.verdict != "OK"


def test_haiku_long_prompts_raise_the_reservation() -> None:
    small = ConditionSpec(
        "h", "claude-haiku-5-5", 5, 1000, TYPICAL, PESSIMISTIC, max_prompt_tokens=50_000
    )
    large = ConditionSpec(
        "h", "claude-haiku-5-5", 5, 1000, TYPICAL, PESSIMISTIC, max_prompt_tokens=150_000
    )
    below = evaluate_plan(plan(small), PRICES).worst_case_reservation
    above = evaluate_plan(plan(large), PRICES).worst_case_reservation
    assert above > below * 3  # the long-prompt tier pays 5x for every token of the request


def test_measured_costs_replace_the_assumptions(tmp_path: Path) -> None:
    results = tmp_path / "run"
    results.mkdir()
    rows = [
        {"condition": "opus", "cost_usd": "0.40", "status": "VALID"},
        {"condition": "opus", "cost_usd": "0.55", "status": "VALID"},
        {"condition": "opus", "cost_usd": "0.45", "status": "VALID"},
        {"condition": "opus", "cost_usd": None, "status": "INFRA_ERROR"},  # no cost: not zero
        {"condition": "other", "cost_usd": "9.9", "status": "VALID"},
    ]
    (results / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    log = tmp_path / "requests.jsonl"
    log.write_text(
        "\n".join(
            json.dumps({"model": "claude-opus-5-5", "reserved_usd": amount})
            for amount in ("0.03", "0.21", "0.07")
        )
        + "\nnot json\n",
        encoding="utf-8",
    )
    costs = measured_costs_from_results(results)
    assert costs["opus"] == (D("0.40"), D("0.55"), D("0.45"))
    reservations = reservations_from_gateway_log(log)
    assert reservations == {"claude-opus-5-5": D("0.21")}

    measured = attach_measurements(plan(), costs=costs, reservations=reservations)
    report = evaluate_plan(measured, PRICES)
    (line,) = report.lines
    assert line.basis.value == "pilot"
    assert line.expected_per_trial == D("0.466667")  # the mean, rounded up to a microdollar
    assert line.upper_per_trial == D("0.55")  # the largest of 3: the 0.9 quantile of 3 trials
    assert any("only 3 observation" in note for note in report.notes)
    assert "ASSUMPTION" not in report.label


def test_a_measured_reservation_above_the_formula_wins() -> None:
    measured = attach_measurements(plan(), reservations={"claude-opus-5-5": D("5")})
    report = evaluate_plan(measured, PRICES)
    assert report.worst_case_reservation == D("5")
    assert "above the formula" in report.lines[0].reservation_source


def test_a_condition_without_a_basis_or_a_prompt_size_is_refused() -> None:
    with pytest.raises(ConfigError, match="loop shapes, or measured costs"):
        ConditionSpec("x", "claude-opus-5-5", 1, 100)
    only_measured = ConditionSpec("x", "claude-opus-5-5", 1, 100, measured_costs=(D("0.1"),))
    with pytest.raises(ConfigError, match="max_prompt_tokens"):
        evaluate_plan(plan(only_measured), PRICES)


def test_a_model_without_a_price_is_an_error_not_a_zero() -> None:
    from cascadebench.budget import UnknownModelError

    with pytest.raises(UnknownModelError):
        evaluate_plan(plan(condition(model="claude-imaginary-9")), PRICES)


PLAN_TOML = """
[plan]
name = "pilot-1"
ceiling_usd = "17"
concurrency = 3
retry_fraction = "0.1"
max_retry_fraction = 0.3

[[conditions]]
id = "opus-medium"
model = "claude-opus-5-5"
effort = "medium"
trials = 8
max_tokens = 4096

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
cache_write_ttl = "1h"
"""


def test_a_plan_file_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "plan.toml"
    path.write_text(PLAN_TOML, encoding="utf-8")
    loaded = load_plan(path)
    assert loaded.name == "pilot-1" and loaded.concurrency == 3
    assert loaded.max_retry_fraction == D("0.3")
    assert loaded.conditions[0].pessimistic.cache_write_ttl == "1h"  # type: ignore[union-attr]
    report = evaluate_plan(loaded, PRICES)
    rendered = report.render()
    assert "VERDICT" in rendered and "opus-medium" in rendered
    assert json.loads(json.dumps(report.to_dict()))["conditions"][0]["id"] == "opus-medium"
    with pytest.raises(ConfigError):
        load_plan(tmp_path / "missing.toml")
