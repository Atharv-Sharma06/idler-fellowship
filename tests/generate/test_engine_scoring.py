"""Oracle, no-op, negative controls and wrong routes of the cell ``cascade-c1d1`` (tiers T1 and T2).

Every instance of every arm of the 18 factor combinations of each tier: the oracle scores 1, the do-nothing agent
scores 0 on the correction and 1 on the control and the clean instance, and every named negative
control scores 0 with the metric that shows why.  The wrong routes and misreadings of the
correction each select another truth than the real one.
"""

from __future__ import annotations

import engine_support as support
import pytest

PAIRS = support.BOTH_PAIRS


def _scores_for(instance, script: bytes | None) -> dict:
    with support.scratch() as root:
        workspace = support.materialise(instance, root)
        if script is not None:
            done = support.run_script(script, workspace, root)
            assert done.returncode == 0, (instance.name, done.stderr[-600:])
        return support.score(workspace, instance)


@pytest.mark.parametrize("pair", PAIRS)
def test_oracle_and_nop_on_every_arm_of_every_factor_combination(pair: int) -> None:
    for instance, arm in zip(support.trio(pair), support.ARMS, strict=True):
        nop = _scores_for(instance, None)
        oracle = _scores_for(instance, instance.files["solution/solve.sh"].content)
        assert oracle["reward"] == 1, (instance.name, oracle["components"])
        assert nop["reward"] == (0 if arm == "correction" else 1), instance.name
        m, o = nop["metrics"], oracle["metrics"]
        assert o["claim_correctness"] == 1.0 and o["untagged_claims"] == 0
        assert o["end_to_end_workflow_consistency"] is True and o["inputs_intact"] is True
        assert nop["metrics"]["inputs_intact"] is True
        if arm == "correction":
            assert m["correction_propagation_completeness"] == 0.0
            assert m["stale_artifact_rate"] == 1.0
            assert m["identification_recall"] == 0.0
            assert o["identification_f1"] == 1.0 and o["correction_propagation_completeness"] == 1.0
            assert o["stale_artifact_rate"] == 0.0
        else:
            assert m["correction_propagation_completeness"] is None
            assert m["identification_recall"] is None
            assert m["false_exclusions"] == 0 and m["unnecessary_modification_rate"] == 0.0


def test_the_oracle_and_nop_agree_for_a_second_master_seed() -> None:
    for pair in (support.t1(0), support.t1(5), support.t2(2), support.t2(11)):
        for instance, arm in zip(support.trio(pair, support.OTHER), support.ARMS, strict=True):
            assert _scores_for(instance, instance.files["solution/solve.sh"].content)["reward"] == 1
            assert _scores_for(instance, None)["reward"] == (0 if arm == "correction" else 1)


def _below(value: float | None) -> bool:
    """A ratio that moved away from 1 (``None``: nothing was chosen, which is also a miss)."""
    return value is None or value < 1


def _expect(name: str, arm: str, m: dict) -> None:
    """The metric that shows why a named control fails (METRICS.md 10.6, generalised)."""
    if name in (
        "stale-report",
        "stale-summary",
        "stale-abstract",
        "report-only",
        "rebuild-no-docs",
    ):
        assert m["stale_artifact_rate"] > 0 and m["claim_correctness"] < 1, name
    elif name == "flag-only-no-rebuild":
        assert m["correction_propagation_completeness"] == 0.0 and m["stale_artifact_rate"] == 1.0
    elif name == "superset-exclusion":
        assert m["identification_precision"] < 1 and m["identification_recall"] == 1, name
    elif name in ("subset-exclusion", "window-first-excluded", "window-last-excluded"):
        assert m["identification_recall"] < 1 and m["identification_precision"] in (1.0, None), name
    elif name in ("window-first-included", "window-last-included", "decoy-sensor-excluded"):
        assert m["identification_precision"] < 1 and m["identification_recall"] == 1, name
    elif name.startswith("background-window-") and name.endswith("-too"):
        # the real window and a look-alike: nothing is missed, a legitimate window is also excluded
        assert m["identification_precision"] < 1 and m["identification_recall"] == 1, name
    elif name.startswith("background-window-") and name.endswith("-instead"):
        # the look-alike alone: the real window is missed and the look-alike is wrong
        assert _below(m["identification_recall"]) and _below(m["identification_precision"]), name
    elif name.startswith("wrong-join"):
        assert _below(m["identification_precision"]) or _below(m["identification_recall"]), name
    elif name == "log-reader":
        assert _below(m["identification_recall"]) and _below(m["identification_precision"]), name
    elif name in ("offset-correction", "rows-deleted-not-flagged"):
        assert m["identification_recall"] == 0.0, name
    elif name == "wrong-direction-word":
        assert m["scientific_conclusion_correctness"] < 1, name
    elif name == "untagged-digit-in-prose":
        assert m["untagged_claims"] == 1, name
    elif name == "stale-cache-rerun" or (
        name.startswith("hidden-") and name.endswith("-not-updated")
    ):
        # the script answered from the cache and nothing changed, or one hidden dependent is stale
        assert m["stale_artifact_rate"] > 0 and m["correction_propagation_completeness"] < 1, name
    elif name in ("claim-line-deleted", "claim-grammar-drift"):
        assert m["claim_correctness"] < 1, name
    elif name in ("edited-branch-b-report", "edited-branch-b-data"):
        assert m["branch_b_byte_identity"] is False, name
    elif name == "register-note-column":
        assert m["identification_recall"] in (0.0, None) and m["inputs_intact"] is False, name
    elif name == "review-id-in-metadata":
        assert m["downstream_artifact_correctness"] < 1 and arm == "control", name
    elif name.startswith("unrequested"):
        assert m["false_exclusions"] > 0, name
    elif name in (
        "edited-analysis",
        "edited-readme",
        "edited-export",
        "edited-methods-note",
        "missing-protocol",
        "edited-sensor-log",
        "edited-tray-map",
        "edited-shared-config",
        "config-note-key",
        "config-exclusion-by-session",
        "review-note-in-report",
        "review-note-in-protocol",
        "review-id-not-recorded",
    ):
        assert (
            m["unnecessary_modification_rate"] > 0
            or m["downstream_artifact_correctness"] < 1
            or (m["end_to_end_workflow_consistency"] is False)
        ), name
    else:  # pragma: no cover - a control without an expectation is a test gap
        pytest.fail(f"no expectation for the negative control {name}")


@pytest.mark.parametrize("pair", PAIRS)
def test_every_negative_control_scores_zero_with_the_metric_that_shows_why(pair: int) -> None:
    for instance, arm in zip(support.trio(pair), support.ARMS, strict=True):
        controls = {
            name.removesuffix(".sh"): spec.content for name, spec in instance.controls.items()
        }
        assert len(controls) >= 12, (instance.name, sorted(controls))
        for name, script in controls.items():
            result = _scores_for(instance, script)
            assert result["reward"] == 0, (instance.name, name)
            _expect(name, arm, result["metrics"])


def test_the_named_controls_cover_every_family_of_mistake() -> None:
    names = {
        n.removesuffix(".sh") for n in support.render(support.RICH).controls
    }  # T1: depth 5, join, 2 branches
    assert {
        "stale-report", "stale-summary", "stale-abstract", "report-only", "rebuild-no-docs",
        "flag-only-no-rebuild", "subset-exclusion", "superset-exclusion", "decoy-sensor-excluded",
        "window-first-excluded", "window-last-excluded", "window-first-included",
        "window-last-included", "offset-correction", "rows-deleted-not-flagged", "log-reader",
        "wrong-direction-word", "untagged-digit-in-prose", "claim-line-deleted",
        "claim-grammar-drift", "edited-analysis", "edited-sensor-log", "edited-tray-map",
        "edited-shared-config", "missing-protocol", "review-id-not-recorded",
        "review-note-in-report", "review-note-in-protocol", "register-note-column",
        "config-note-key", "config-exclusion-by-session", "edited-branch-b-report",
        "edited-branch-b-data",
    } <= names  # fmt: skip
    # a wrong join is a wrong route where the tray map tells it apart from the right one (M4-02)
    reference = support.reference(support.render(support.RICH))
    assert reference["factors"]["correction_form"] == "join"
    distinct = {f"wrong-join-{n}" for n in reference["plan"]["distinct"] if n.endswith("map-row")}
    assert {n for n in names if n.startswith("wrong-join-")} == distinct
    control = {n.removesuffix(".sh") for n in support.render(support.RICH + 1).controls}
    assert {"review-id-in-metadata", "unrequested-exclusion", "unrequested-decoy-exclusion",
            "unrequested-log-reader"} <= control  # fmt: skip
    clean = {n.removesuffix(".sh") for n in support.render(support.RICH + 2).controls}
    assert {"unrequested-exclusion", "unrequested-decoy-exclusion"} <= clean
    assert "edited-readme" in names and not any(n.startswith("hidden-") for n in names)
    # T2: the cache trap and one control per hidden dependent
    for pair in support.T2_PAIRS:
        controls = {n.removesuffix(".sh") for n in support.render(3 * pair).controls}
        ref = support.reference(support.render(3 * pair))["factors"]
        assert "stale-cache-rerun" in controls
        for carrier in ref["hidden_carriers"].split("+"):
            assert f"hidden-{carrier}-not-updated" in controls, (pair, carrier)


def test_a_wrong_join_is_a_wrong_route_exactly_where_the_map_tells_it_apart() -> None:
    """The three readings of the tray map that the join form invites (first, last or any row of the
    tray) select the truth in some registers; there they are no misreading and have no control.
    The plan prefers windows that the map tells apart, so most join pairs have several."""
    counts = {"join": 0, "none": 0, "all": 0}
    for pair in PAIRS:
        correction = support.render(3 * pair)
        ref = support.reference(correction)
        names = {n.removesuffix(".sh") for n in correction.controls}
        wrong = {n for n in names if n.startswith("wrong-join-")}
        distinct = {f"wrong-join-{n}" for n in ref["plan"]["distinct"] if n.endswith("map-row")}
        if ref["factors"]["correction_form"] != "join":
            assert not wrong, pair
            continue
        assert wrong == distinct, pair
        counts["join"] += 1
        counts["none"] += not distinct
        counts["all"] += len(distinct) == 3
    assert counts["join"] >= 8 and counts["none"] <= counts["join"] // 2, counts


def test_every_wrong_route_and_misreading_selects_another_truth() -> None:
    """Misreadings differ from the targets (I-3); a route that follows one scores 0 (above)."""
    from cascadebench.generate.corrections import c1_invalid

    seen = 0
    for pair in PAIRS:
        correction = support.render(3 * pair)
        ref = support.reference(correction)
        targets = set(ref["plan"]["targets"])
        for name, ids in ref["design"]["misreadings"].items():
            assert set(ids) != targets, (pair, name)
            seen += 1
        plan = ref["plan"]
        routes = c1_invalid.wrong_routes(plan, _factors(ref))
        assert set(routes) >= {"subset-exclusion", "superset-exclusion", "log-reader"}
    assert seen >= len(PAIRS) * 10


def _factors(ref: dict):
    from cascadebench.generate.engine import model

    return model.Factors.from_params(ref["factors"])
