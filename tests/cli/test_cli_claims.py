"""The claim checks (P5, P11) and the report that carries them, on synthetic rows."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from cli_helpers import REPO
from pairs_helpers import all_pass, components, condition_info, pair_rows, row

from cascadebench.cli.claims import (
    NOT_EVALUABLE,
    NOT_ROBUST,
    NOT_SUPPORTED,
    SUPPORTED,
    combine_policies,
    discrimination_verdict,
)
from cascadebench.cli.metrics import aggregate_science
from cascadebench.cli.pairrender import render_header_line, render_pair_report
from cascadebench.cli.pairreport import SECTIONS, build_pair_report
from cascadebench.cli.prereg import Preregistration, load_prereg, parse_prereg
from cascadebench.stats import mde_from_se, se_diff_paired

TEMPLATE = REPO / "configs" / "prereg" / "pilot-v1.toml"


def prereg_with(**changes: Any) -> Preregistration:
    """The template with some numbers changed (a different preregistration)."""
    text = TEMPLATE.read_text(encoding="utf-8")
    for key, value in changes.items():
        text = re.sub(
            rf"^{key} = .*$", lambda _, k=key, v=value: f"{k} = {v}", text, flags=re.MULTILINE
        )
    return parse_prereg(text.encode("utf-8"), source="test.toml")


def report(
    rows: list[dict[str, Any]],
    *,
    prereg: Preregistration | None,
    named: tuple[tuple[str, str], ...] = (),
    attempts: int = 3,
    min_valid: int | None = None,
    plan: list[dict[str, Any]] | None = None,
    stops: dict[str, str] | None = None,
    science: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    names = sorted({r["condition"] for r in rows})
    return build_pair_report(
        rows,
        conditions=condition_info(*names),
        attempts_planned=attempts,
        plan_units=plan,
        unit_stops=stops,
        prereg=prereg,
        min_valid_attempts=min_valid,
        confidence=prereg.confidence if prereg else 0.95,
        named_pairs=named,
        seed=11,
        science=science,
    )


def claim(rep: dict[str, Any], condition: str, arm: str, which: str = "support") -> dict[str, Any]:
    return rep["claims"]["by_condition"][condition]["arms"][arm][which]


def test_combining_policies_is_equality_or_not_robust() -> None:
    assert combine_policies({"exclude": SUPPORTED, "count_as_zero": SUPPORTED}) == SUPPORTED
    assert combine_policies({"a": NOT_SUPPORTED, "b": NOT_SUPPORTED}) == NOT_SUPPORTED
    assert combine_policies({"a": SUPPORTED, "b": NOT_SUPPORTED}) == NOT_ROBUST
    assert combine_policies({"a": NOT_EVALUABLE, "b": NOT_SUPPORTED}) == NOT_ROBUST


def test_both_arms_are_supported_when_every_criterion_is_met() -> None:
    """Six pairs, three attempts, every trial right: 18 trials, 6 pairs, lower bound 0.61."""
    prereg = load_prereg(TEMPLATE)
    _, rep = report(pair_rows("local-qwen", all_pass(6)), prereg=prereg)
    assert rep is not None
    for arm, letter in (("correction", "a"), ("control", "b")):
        entry = rep["claims"]["by_condition"]["local-qwen"]["arms"][arm]
        assert entry["claim"] == letter and entry["interpretable"]["interpretable"]
        support = entry["support"]
        assert support["verdict"] == SUPPORTED
        for policy in ("exclude", "count_as_zero"):
            checks = support["by_policy"][policy]["checks"]
            assert checks["valid_trials"] == {"value": 18, "required": 18, "met": True}
            assert checks["pairs"] == {"value": 6, "required": 6, "met": True}
            assert checks["lower_bound"]["met"] and checks["lower_bound"]["value"] >= 0.60
        # at most 6 pairs can never show saturation (73 failure-free pairs are needed)
        assert entry["saturation"]["verdict"] == NOT_SUPPORTED
        assert entry["saturation"]["by_policy"]["exclude"]["failure_free_pairs"] == 6
    assert rep["claims"]["failure_mode"]["status"] == "human step"
    assert rep["claims"]["model_difference"]["status"] == "not claimable"


def test_the_arms_are_evaluated_separately() -> None:
    outcomes = {k: ([1.0] * 3, [1.0] * 3 if k else [0.0] * 3) for k in range(6)}
    _, rep = report(pair_rows("local-qwen", outcomes), prereg=load_prereg(TEMPLATE))
    assert claim(rep, "local-qwen", "correction")["verdict"] == SUPPORTED
    # one pair of six fails in the control arm: the lower bound drops below 0.60
    control = claim(rep, "local-qwen", "control")
    assert control["verdict"] == NOT_SUPPORTED
    assert control["by_policy"]["exclude"]["reason"] == "not met: lower_bound"


@pytest.mark.parametrize(
    ("pairs", "unmet"),
    [(5, ["valid_trials", "pairs", "lower_bound"]), (6, [])],
)
def test_each_threshold_is_checked_by_name(pairs: int, unmet: list[str]) -> None:
    _, rep = report(pair_rows("local-qwen", all_pass(pairs)), prereg=load_prereg(TEMPLATE))
    verdict = claim(rep, "local-qwen", "correction")["by_policy"]["exclude"]
    assert [k for k, c in verdict["checks"].items() if not c["met"]] == unmet
    assert verdict["verdict"] == (NOT_SUPPORTED if unmet else SUPPORTED)


def test_a_changed_threshold_changes_the_verdict_and_the_hash() -> None:
    rows = pair_rows("local-qwen", all_pass(5))
    strict = load_prereg(TEMPLATE)
    lenient = prereg_with(support_min_pairs=5, support_min_valid_trials=15, support_lower_bound=0.5)
    assert claim(report(rows, prereg=strict)[1], "local-qwen", "correction")["verdict"] == (
        NOT_SUPPORTED
    )
    assert claim(report(rows, prereg=lenient)[1], "local-qwen", "correction")["verdict"] == (
        SUPPORTED
    )
    assert strict.sha256 != lenient.sha256


def test_an_arm_that_is_not_interpretable_has_no_verdict_and_no_rates_in_the_text() -> None:
    # one of six cells of the correction arm is unresolved: 5/6 = 0.83 analysable < 0.90
    outcomes = all_pass(6)
    outcomes[5] = ([1.0, None, None], [1.0] * 3)
    block, rep = report(pair_rows("local-qwen", outcomes), prereg=load_prereg(TEMPLATE))
    assert rep is not None
    entry = rep["claims"]["by_condition"]["local-qwen"]["arms"]["correction"]
    interp = entry["interpretable"]
    assert not interp["interpretable"] and interp["analysable_cell_fraction"] == pytest.approx(
        5 / 6, abs=1e-5
    )
    assert interp["unresolved_infra_units"] == 2 and interp["planned_units"] == 18
    assert entry["support"]["verdict"] == NOT_EVALUABLE
    assert entry["saturation"]["verdict"] == NOT_EVALUABLE
    assert "not interpretable" in entry["support"]["by_policy"]["exclude"]["reason"]
    # the control arm is untouched and is evaluated
    assert claim(rep, "local-qwen", "control")["verdict"] == SUPPORTED
    text = render_pair_report(block, rep)
    assert "NOT INTERPRETABLE" in text and "withheld (not interpretable, P5)" in text
    # the JSON keeps the numbers, flagged
    assert rep["arms"]["local-qwen"]["exclude"]["correction"]["mean"] == 1.0


@pytest.mark.parametrize(
    ("pairs", "unresolved_cells", "interpretable"),
    [
        (10, 1, True),  # 9 of 10 analysable = 0.90, unresolved 3 of 30 units = 0.10: on the lines
        (10, 2, False),  # 0.80 analysable
        (20, 2, True),  # 18 of 20 = 0.90 and 6 of 60 units = 0.10
        (20, 3, False),
    ],
)
def test_the_interpretability_thresholds_are_inclusive(
    pairs: int, unresolved_cells: int, interpretable: bool
) -> None:
    outcomes = all_pass(pairs)
    for k in range(unresolved_cells):
        outcomes[k] = ([None, None, None], outcomes[k][1])
    _, rep = report(pair_rows("local-qwen", outcomes), prereg=load_prereg(TEMPLATE))
    interp = rep["claims"]["by_condition"]["local-qwen"]["arms"]["correction"]["interpretable"]
    assert interp["interpretable"] is interpretable


def test_unresolved_infrastructure_failures_alone_can_make_an_arm_uninterpretable() -> None:
    """Every cell stays analysable (2 of 3 valid) but a third of the units are unresolved."""
    outcomes = {k: ([1.0, 1.0, None], [1.0] * 3) for k in range(10)}
    _, rep = report(pair_rows("local-qwen", outcomes), prereg=load_prereg(TEMPLATE))
    interp = rep["claims"]["by_condition"]["local-qwen"]["arms"]["correction"]["interpretable"]
    assert interp["analysable_cell_fraction"] == 1.0
    assert interp["unresolved_infra_fraction"] == pytest.approx(10 / 30, abs=1e-5)
    assert not interp["interpretable"]
    assert claim(rep, "local-qwen", "correction")["verdict"] == NOT_EVALUABLE


def test_policies_that_disagree_give_not_robust_and_the_claim_is_not_made() -> None:
    """Ten pairs, one unresolved cell (0.90 analysable: interpretable). Excluding it leaves nine
    perfect pairs (lower bound 0.70); counting it as a failure drops the bound below 0.60."""
    outcomes = all_pass(10)
    outcomes[9] = ([1.0, None, None], [1.0] * 3)
    block, rep = report(pair_rows("local-qwen", outcomes), prereg=load_prereg(TEMPLATE))
    entry = claim(rep, "local-qwen", "correction")
    assert entry["by_policy"]["exclude"]["verdict"] == SUPPORTED
    assert entry["by_policy"]["count_as_zero"]["verdict"] == NOT_SUPPORTED
    assert entry["verdict"] == NOT_ROBUST
    assert entry["by_policy"]["exclude"]["lo"] > 0.60 > entry["by_policy"]["count_as_zero"]["lo"]
    text = render_pair_report(block, rep)
    assert (
        "NOT ROBUST (exclude: SUPPORTED; count_as_zero: NOT SUPPORTED); the claim is not made"
        in text
    )


def test_saturation_needs_enough_failure_free_pairs_and_no_failure() -> None:
    prereg = prereg_with(saturation_min_failure_free_pairs=6)
    _, rep = report(pair_rows("local-qwen", all_pass(6)), prereg=prereg)
    assert claim(rep, "local-qwen", "correction", "saturation")["verdict"] == SUPPORTED
    _, rep = report(pair_rows("local-qwen", all_pass(5)), prereg=prereg)
    sat = claim(rep, "local-qwen", "correction", "saturation")
    assert sat["verdict"] == NOT_SUPPORTED and sat["by_policy"]["exclude"]["reason"] == (
        "too few failure-free pairs"
    )
    outcomes = all_pass(8)
    outcomes[0] = ([1.0, 1.0, 0.0], [1.0] * 3)  # a single failed trial anywhere in the arm
    _, rep = report(pair_rows("local-qwen", outcomes), prereg=prereg)
    sat = claim(rep, "local-qwen", "correction", "saturation")
    assert sat["verdict"] == NOT_SUPPORTED
    assert sat["by_policy"]["exclude"]["failures_counted"] == 1
    assert sat["by_policy"]["exclude"]["failure_free_pairs"] == 7


def test_discrimination_between_two_conditions_uses_the_minimum_detectable_difference() -> None:
    rows = pair_rows("local-qwen", all_pass(6)) + pair_rows("local-b", all_pass(6))
    _, rep = report(rows, prereg=load_prereg(TEMPLATE), named=(("local-qwen", "local-b"),))
    entries = {e["arm"]: e for e in rep["claims"]["discrimination"]}
    assert set(entries) == {"correction", "control"}
    entry = entries["correction"]
    assert entry["verdict"] == SUPPORTED and entry["pair"] == ["local-qwen", "local-b"]
    primary = entry["by_policy"]["exclude"]
    assert primary["shared_pairs"] == 6 and primary["observed_difference"] == 0.0
    expected = mde_from_se(se_diff_paired(6, 3, 3, 0.02, 0.15, 0.15), alpha=0.05, power=0.8, df=5)
    assert primary["minimum_detectable_difference"] == pytest.approx(expected, abs=1e-4)
    assert primary["minimum_detectable_difference"] == pytest.approx(0.50, abs=0.005)  # review 6.2
    assert (
        primary["mde_assumptions"]["var_within"] == 0.15
        and "assumed" in primary["mde_assumptions"]["source"]
    )


def test_discrimination_fails_when_the_difference_exceeds_the_resolution() -> None:
    prereg = prereg_with(support_lower_bound=0.05, support_min_pairs=2, support_min_valid_trials=2)
    weak = {k: ([1.0, 0.0, 0.0], [1.0] * 3) for k in range(6)}  # a rate of 1/3 in every pair
    rows = pair_rows("local-qwen", all_pass(6)) + pair_rows("local-b", weak)
    _, rep = report(rows, prereg=prereg, named=(("local-qwen", "local-b"),))
    entry = next(e for e in rep["claims"]["discrimination"] if e["arm"] == "correction")
    primary = entry["by_policy"]["exclude"]
    assert primary["observed_difference"] == pytest.approx(2 / 3, abs=1e-5)
    assert primary["supports"] == [SUPPORTED, SUPPORTED]
    assert primary["verdict"] == NOT_SUPPORTED and "exceeds" in primary["reason"]
    assert abs(primary["observed_difference"]) > primary["minimum_detectable_difference"]


def test_discrimination_needs_both_conditions_to_meet_their_own_bound() -> None:
    weak = {k: ([0.0] * 3, [1.0] * 3) for k in range(6)}
    rows = pair_rows("local-qwen", all_pass(6)) + pair_rows("local-b", weak)
    _, rep = report(rows, prereg=load_prereg(TEMPLATE), named=(("local-qwen", "local-b"),))
    entry = next(e for e in rep["claims"]["discrimination"] if e["arm"] == "correction")
    assert entry["verdict"] == NOT_SUPPORTED
    assert entry["by_policy"]["exclude"]["reason"] == "a condition's own bound is not met"


def test_local_and_api_conditions_are_never_compared_by_a_claim() -> None:
    rows = pair_rows("local-qwen", all_pass(6)) + pair_rows("opus-gw", all_pass(6))
    block, rep = report(rows, prereg=load_prereg(TEMPLATE), named=(("local-qwen", "opus-gw"),))
    assert {c["verdict"] for c in rep["claims"]["discrimination"]} == {NOT_EVALUABLE}
    assert "never compared" in rep["claims"]["discrimination"][0]["reason"]
    # each kind is still evaluated on its own
    assert claim(rep, "local-qwen", "correction")["verdict"] == SUPPORTED
    assert claim(rep, "opus-gw", "correction")["verdict"] == SUPPORTED
    assert rep["claims"]["by_condition"]["local-qwen"]["model_kind"] == "local"
    assert rep["claims"]["by_condition"]["opus-gw"]["model_kind"] == "api"
    assert "never compared" in " ".join(rep["configuration"]["notes"])
    assert "(c)" in render_pair_report(block, rep)


def test_the_model_free_conditions_are_not_claimants() -> None:
    rows = pair_rows("oracle", all_pass(6)) + pair_rows("local-qwen", all_pass(6))
    _, rep = report(rows, prereg=load_prereg(TEMPLATE), named=(("oracle", "local-qwen"),))
    assert list(rep["claims"]["by_condition"]) == ["local-qwen"]
    entry = rep["claims"]["discrimination"][0]
    assert entry["verdict"] == NOT_EVALUABLE and "oracle" in entry["reason"]


def test_fewer_than_two_shared_pairs_is_not_evaluable() -> None:
    prereg = load_prereg(TEMPLATE)
    lone = [{"pair": "p1", "correction": {"rate": 1.0, "counted": 3}}]
    verdict = discrimination_verdict(lone, lone, "correction", (SUPPORTED, SUPPORTED), prereg)
    assert verdict["verdict"] == NOT_EVALUABLE and verdict["shared_pairs"] == 1
    assert "fewer than 2 pairs" in verdict["reason"]
    # a pair whose cell has no rate in one condition is not shared
    other = [{"pair": "p1", "correction": {"rate": None, "counted": None}}]
    assert (
        discrimination_verdict(lone, other, "correction", (SUPPORTED, SUPPORTED), prereg)[
            "shared_pairs"
        ]
        == 0
    )
    # a condition that is itself NOT EVALUABLE leaves nothing to compare
    pairs = [{"pair": f"p{i}", "correction": {"rate": 1.0, "counted": 3}} for i in range(6)]
    blocked = discrimination_verdict(pairs, pairs, "correction", (SUPPORTED, NOT_EVALUABLE), prereg)
    assert blocked["verdict"] == NOT_EVALUABLE and "own claim" in blocked["reason"]


def test_a_condition_that_lacks_a_pair_is_uninterpretable_and_so_is_the_comparison() -> None:
    rows = pair_rows("local-qwen", all_pass(6)) + pair_rows("local-b", all_pass(6))
    rows = [
        r
        for r in rows
        if not (r["condition"] == "local-b" and r["task_id"].startswith("fertilizer-0-"))
    ]
    prereg = prereg_with(support_min_pairs=2, support_min_valid_trials=2)
    _, rep = report(rows, prereg=prereg, named=(("local-qwen", "local-b"),))
    entry = next(e for e in rep["claims"]["discrimination"] if e["arm"] == "correction")
    # five shared pairs, but five of six planned cells is 0.83 analysable (0.90 needed)
    assert entry["by_policy"]["exclude"]["shared_pairs"] == 5
    assert claim(rep, "local-b", "correction")["verdict"] == NOT_EVALUABLE
    assert entry["verdict"] == NOT_EVALUABLE


def test_no_named_pair_means_the_discrimination_claim_is_not_evaluable_in_the_text() -> None:
    block, rep = report(pair_rows("local-qwen", all_pass(6)), prereg=load_prereg(TEMPLATE))
    assert rep["claims"]["discrimination"] == []
    text = render_pair_report(block, rep)
    assert (
        "(c) does not discriminate between two conditions: NOT EVALUABLE - name two with --pair"
        in text
    )
    assert "(d) a failure mode exists: HUMAN STEP" in text and "a human step:" in text
    assert "(e) a difference between models: NOT CLAIMABLE" in text
    assert "not claimable at pilot size" in text and "(f) saturation" in text
    # the JSON carries the two statuses exactly as the specification words them
    assert rep["claims"]["failure_mode"]["status"] == "human step"
    assert rep["claims"]["model_difference"]["status"] == "not claimable"


def test_without_a_preregistration_the_report_says_so_and_prints_no_claim_check() -> None:
    block, rep = report(pair_rows("local-qwen", all_pass(6)), prereg=None)
    assert block["status"] == "exploratory" and block["sha256"] is None
    assert rep is not None and rep["claims"] is None
    text = render_pair_report(block, rep)
    assert "NOT preregistered" in text
    assert "not evaluated: the analysis is not preregistered" in text
    for word in (SUPPORTED, "INTERPRETABLE", NOT_ROBUST):
        assert word not in text.split("[11] claim checks")[1].split("[12]")[0]
    assert render_header_line(block) == (
        "preregistration: NONE (exploratory analysis; claim checks are not evaluated)"
    )


def test_with_a_preregistration_the_header_and_the_deviations_are_printed() -> None:
    prereg = load_prereg(TEMPLATE)
    block, rep = report(
        pair_rows(
            "local-qwen",
            all_pass(6),
        ),
        prereg=prereg,
        attempts=2,
    )
    assert block["status"] == "preregistered" and block["sha256"] == prereg.sha256
    assert any("attempts_per_cell = 3" in d for d in block["deviations"])
    text = render_pair_report(block, rep)
    assert prereg.sha256 in text and "deviations from the preregistration" in text
    assert render_header_line(block) == f"preregistration: {prereg.source} sha256 {prereg.sha256}"
    # no deviation when the run matches the preregistered K
    clean, _ = report(pair_rows("local-qwen", all_pass(6)), prereg=prereg)
    assert clean["deviations"] == []


def test_a_preregistration_without_any_pair_is_not_evaluable_not_an_error() -> None:
    rows = [row("local-qwen", "t0", 0, 1.0, pair=None, arm="correction")]
    block, rep = report(rows, prereg=load_prereg(TEMPLATE))
    assert rep is not None and rep["claims"]["evaluated"] is False
    assert rep["claims"]["verdict"] == NOT_EVALUABLE
    assert "no well-formed matched pair" in render_pair_report(block, rep)


def test_a_preregistration_with_only_model_free_conditions_has_nothing_to_claim() -> None:
    block, rep = report(pair_rows("oracle", all_pass(6)), prereg=load_prereg(TEMPLATE))
    assert rep["claims"]["evaluated"] is True and rep["claims"]["by_condition"] == {}
    assert "nothing to claim" in render_pair_report(block, rep)


def test_without_matched_pairs_and_without_a_preregistration_there_is_no_report() -> None:
    rows = [row("local-qwen", "t0", 0, 1.0, pair=None, arm="correction")]
    block, rep = report(rows, prereg=None)
    assert rep is None and block["status"] == "exploratory"


def test_the_report_sections_follow_p18_in_text_and_in_json() -> None:
    block, rep = report(
        pair_rows("local-qwen", all_pass(6)) + pair_rows("oracle", all_pass(6)),
        prereg=load_prereg(TEMPLATE),
    )
    assert tuple(rep["sections"]) == SECTIONS
    keys = list(rep)
    assert keys[:2] == ["format", "sections"] and tuple(keys[2:]) == SECTIONS[1:]
    text = render_pair_report(block, rep)
    headings = re.findall(r"^\[(\d+)\] (.+)$", text, flags=re.MULTILINE)
    assert [int(n) for n, _ in headings] == list(range(1, 14))
    assert [h.split(" (")[0] for _, h in headings][:3] == [
        "preregistration",
        "configuration",
        "trial accounting",
    ]
    order = [
        "preregistration",
        "configuration",
        "trial accounting",
        "results per condition and arm",
        "2 x 2 pair profile",
        "failure classes",
        "diagnostics by arm",
        "trivial-policy ladder",
        "cost and time",
        "both denominator policies",
        "claim checks",
        "limitations",
        "what is not claimed",
    ]
    positions = [text.index(f"] {name}") for name in order]
    assert positions == sorted(positions)
    json.dumps(rep, allow_nan=False)


def test_the_ladder_checks_the_oracle_and_nop_rows() -> None:
    rows = (
        pair_rows("oracle", all_pass(4))
        + pair_rows("nop", {k: ([0.0] * 3, [1.0] * 3) for k in range(4)})
        + pair_rows("local-qwen", all_pass(4))
    )
    block, rep = report(rows, prereg=None)
    ladder = {r["condition"]: r for r in rep["ladder"]}
    assert set(ladder) == {"oracle", "nop"}
    assert ladder["oracle"]["verdict"] == ladder["nop"]["verdict"] == "as expected"
    assert ladder["nop"]["arms"]["correction"]["expected"] == 0.0
    # an oracle that fails a pair invalidates the batch (P14)
    broken = pair_rows("oracle", {**all_pass(4), 2: ([0.0] * 3, [1.0] * 3)}) + pair_rows(
        "local-qwen", all_pass(4)
    )
    block, rep = report(broken, prereg=None)
    verdict = rep["ladder"][0]["verdict"]
    assert verdict.startswith("INVALID BATCH (P14)") and "correction arm 0.750" in verdict
    assert "INVALID BATCH (P14)" in render_pair_report(block, rep)


def test_the_arms_are_never_pooled_anywhere_in_the_report() -> None:
    _, rep = report(pair_rows("local-qwen", all_pass(6)), prereg=load_prereg(TEMPLATE))
    arms = rep["arms"]["local-qwen"]["exclude"]
    assert set(arms) == {"correction", "control", "joint", "youden"}
    assert "overall" not in json.dumps(rep) and "pooled_over_arms" not in json.dumps(rep)
    assert "pooled success number across the correction and control arms" in " ".join(
        rep["not_claimed"]
    )


def test_a_control_arm_with_null_cpc_and_sar_keeps_them_undefined_never_zero() -> None:
    rows = pair_rows("local-qwen", all_pass(6))
    science = aggregate_science(rows, {"local-qwen": {"route": "local", "model_kind": "local"}})
    block, rep = report(rows, prereg=None, science=science)
    control = rep["diagnostics"]["local-qwen"]["control"]["metrics"]
    for key in ("CPC", "SAR"):
        assert control[key]["mean"] is None and control[key]["n_trials_defined"] == 0
        assert control[key]["n_trials_undefined"] == control[key]["n_trials"] == 18
    correction = rep["diagnostics"]["local-qwen"]["correction"]["metrics"]
    assert correction["CPC"]["mean"] == 1.0 and correction["CPC"]["n_trials_defined"] == 18
    text = render_pair_report(block, rep)
    assert "CPC n/a (n 0/18)" in text and "SAR n/a (n 0/18)" in text
    assert "CPC 1.000 (n 18/18)" in text


def test_the_diagnostics_count_k_of_n_artifacts_disturbed_and_the_raw_data_flag() -> None:
    """Two failed control trials: one touched only metadata.json, one damaged the raw data."""
    rows = pair_rows("local-qwen", all_pass(4))
    kept = [r for r in rows if not (r["task_id"] == "fertilizer-1-aaaa" and r["attempt"] < 2)]
    bookkeeping = components(
        "control", **{"metadata.json": {"correct": False, "unnecessary": True}}
    )
    damaged = components(
        "control",
        **{n: {"correct": False, "unnecessary": True} for n in ("data.csv", "report.md")},
    )
    kept.append(
        row("local-qwen", "fertilizer-1-aaaa", 0, 0.0, pair=0, arm="control", comps=bookkeeping)
    )
    kept.append(
        row(
            "local-qwen",
            "fertilizer-1-aaaa",
            1,
            0.0,
            pair=0,
            arm="control",
            comps=damaged,
            metrics={"raw_data_integrity": False, "unnecessary_modified_artifacts": 2},
        )
    )
    science = aggregate_science(kept, {"local-qwen": {"route": "local", "model_kind": "local"}})
    block, rep = report(kept, prereg=None, science=science)
    control = rep["diagnostics"]["local-qwen"]["control"]
    assert (control["valid_trials"], control["strict_successes"]) == (12, 10)
    assert control["artifacts_disturbed"]["trials_with_components"] == 12
    assert control["artifacts_disturbed"]["trials_with_any_disturbed"] == 2
    assert control["artifacts_disturbed"]["max_k"] == 2  # data.csv and report.md
    assert control["artifacts_disturbed"]["of"] == [9]
    assert control["raw_data_integrity"] == {"intact": 11, "violated": 1, "not_recorded": 0}
    assert "raw data intact 11, violated 1, not recorded 0" in render_pair_report(block, rep)
    counts = rep["failure_classes"]["by_condition"]["local-qwen"]["control"]["counts"]
    assert counts["bookkeeping_only"] == 1 and counts["raw_data_damaged"] == 1
