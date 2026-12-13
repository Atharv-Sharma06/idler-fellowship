"""Invariants I-2 and I-4 to I-8 of docs/ENGINE_DESIGN.md A.6 for the cell ``cascade-c1d1`` (T1 and T2).

I-1 is ``test_engine_fairness``, I-3 (unique truth) is ``test_engine_scoring`` and
``test_engine_parity``.  Here: bi-consistency of the baseline (I-2), suspicious-never-absurd with a
data-only detectability gate that includes the tray-window scan of the independent review
(I-4, E03/D-18), extra files and ``cache/`` are free (I-5), the scorer's partition equals graph
reachability (I-6), determinism and the matched seed group (I-7), and no answer in ``task.toml`` or
a public manifest (I-8).
"""

from __future__ import annotations

import json
import tomllib

import engine_support as support
import pytest

from cascadebench.generate import GenerationConfig, _pure, generate
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.engine import audit, factors, layers, model
from cascadebench.generate.engine import scorer as scorer_module
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.seeds import DeterministicRNG
from cascadebench.stats.proportions import binomial_interval

PAIRS = support.BOTH_PAIRS


def over(successes: int, pairs: int, cap: float) -> bool:
    """Whether ``successes`` of ``pairs`` show, at 95%, that the rate lies above ``cap``.

    A cap on a rate is a claim about the rate, not about one sample: with a true rate of one third a
    sample of 40 pairs has more than half of them solved about one time in fifty.  The tests fail
    when the lower bound of the Wilson interval is above the cap (D-20, M4-02).
    """
    return binomial_interval(successes, pairs, confidence=0.95).lo > cap


# ----------------------------------------------------------------------------- I-2 bi-consistency


@pytest.mark.parametrize("master", [support.PUBLIC, support.OTHER])
def test_no_forbidden_literal_is_in_any_baseline_file(master) -> None:
    """The review id and the assertion appear only in the statement (I-2)."""
    for pair in PAIRS:
        for instance in support.trio(pair, master):
            ref = support.reference(instance)
            plan = {
                **CELL.build(
                    support.render_stream(3 * pair, master),
                    model.Factors.from_params(ref["factors"]),
                    pair,
                ).plan
            }
            literals = CELL.correction.forbidden_literals(plan)
            assert 3 <= len(literals) <= 4 and all(literals) and len(set(literals)) == len(literals)
            for path, content in support.workspace_bytes(instance).items():
                text = content.decode()
                for literal in literals:
                    assert literal not in text, (instance.name, path, literal)
            # and they are in the statement of the correction (the review id is in its heading)
            if instance.identity.index % 3 == 0:
                instruction = support.text(instance, "instruction.md")
                assert plan["review_id"] in instruction and "out of calibration" in instruction


def test_the_matched_pair_shares_the_workspace_and_the_target_records_are_in_the_register() -> None:
    for pair in PAIRS:
        correction, control, _clean = support.trio(pair)
        # (the clean instance has the look-alike windows too: D-18 puts them into every arm)
        assert support.workspace_bytes(correction) == support.workspace_bytes(control)
        register = support.workspace_bytes(correction)["data/readings.csv"].decode()
        for rid in support.reference(correction)["plan"]["targets"]:
            assert f"{rid}," in register  # the target records themselves are of course there
            assert f"{rid}" not in support.text(correction, "environment/workspace/metadata.json")


# ----------------------------------------------------------------------------- I-4 calibration


def _plan_of(pair: int):
    f = factors.factors_for_pair(pair, CELL.tiers, 1)
    seed = _pure.instance_seed(20261208, CELL.name, CELL.version, 3 * pair, 3)
    return f, CELL.build(DeterministicRNG(seed, "render"), f, pair)


def _check_plan(f, built, pair: int) -> None:
    plan, obs = built.plan, built.obs
    zs = audit.z_values(obs, plan)
    if f.tier.name == "T1":  # every affected reading 2.0 to 6.5 SDs out
        assert all(2.0 <= z <= 6.5 for z in zs), (pair, zs)
    else:  # a window of hundreds of readings: its mean 2.5 to 6.0 SDs out, nine in ten in the band
        assert 2.5 <= sum(zs) / len(zs) <= 6.0, (pair, sum(zs) / len(zs))
        assert sum(2.0 <= z <= 6.5 for z in zs) >= 0.9 * len(zs), pair
    rows = obs["tables"]["readings"]
    assert all(4 <= r["growth_mm"] <= 90 for r in rows)
    for treatment in spec.TREATMENTS:
        kept = [
            r
            for r in rows
            if r["treatment"] == treatment and r["record_id"] not in set(plan["targets"])
        ]
        assert len(kept) >= 12
    assert plan["sign"] in (1, -1) and abs(plan["delta"]) >= 2
    # the log is not an oracle: a window session is logged ok, an outside one is logged high
    log = {(r["session"], r["sensor_id"]): r for r in obs["tables"]["sensor_log"]}
    miss = tuple(plan["miss"])
    assert log[miss]["offset_mm"] == 0 and log[miss]["calibration_state"] == "ok"
    alarm = plan["false_alarm"]
    assert abs(log[(alarm[0], alarm[1])]["offset_mm"]) >= 3
    assert plan["log_reader_ids"] != plan["targets"]
    # the look-alikes have the same log: all sessions but one logged, one stray session each (D-20)
    for spec_ in plan["background_specs"]:
        sessions = range(spec_["first"], spec_["last"] + 1)
        logged = [s for s in sessions if log[(s, spec_["sensor"])]["offset_mm"] == spec_["delta"]]
        assert len(logged) == len(sessions) - 1 and spec_["miss"] not in logged
        stray = log[(spec_["alarm"][0], spec_["alarm"][1])]["offset_mm"]
        assert stray == spec_["alarm"][2] and abs(stray) >= 3
    # the decoy of the scenario is still there and is not a look-alike window (E03)
    assert plan["decoy_ids"] and not set(plan["decoy_ids"]) & set(plan["targets"])
    background = plan["background"]
    assert len(background) == 2  # D-18: two look-alikes in every instance
    seen: set[str] = set(plan["targets"])
    for window in background:
        assert window["ids"] and not seen & set(window["ids"])
        seen |= set(window["ids"])


def test_the_fault_is_suspicious_and_never_absurd_over_300_t1_plans() -> None:
    for pair in audit.pairs_of("T1", 300):
        f, built = _plan_of(pair)
        _check_plan(f, built, pair)


@pytest.mark.parametrize("start", [0, 400])
def test_the_fault_is_suspicious_and_never_absurd_over_48_t2_plans(start: int) -> None:
    for pair in audit.pairs_of("T2", 24, start):
        f, built = _plan_of(pair)
        assert f.tier.name == "T2"
        _check_plan(f, built, pair)


@pytest.mark.parametrize("chunk", range(6))
def test_no_data_only_detector_solves_half_of_the_t1_correction_arms(chunk: int) -> None:
    """3,000 seeds in all (the documented script run is 30,000): the log readers, the outlier rules,
    the group-shift detectors and the tray-window scans of the independent review (E03, D-18)."""
    pairs = audit.pairs_of("T1", 500, 3000 + 1500 * chunk)
    result = audit.simulate(CELL, 20261208, pairs)
    for name in audit.DETECTORS:
        assert not over(result["solved"].get(name, 0), result["pairs"], 0.5), (
            name,
            result["solved"],
        )
    # the scans are the strongest readers: the fault is one of three windows of one shape, so they
    # solve about a third (D-20); they must not be the better part of a half either
    for name in audit.WINDOW_DETECTORS:
        assert not over(result["solved"].get(name, 0), result["pairs"], 0.45), (
            name,
            result["solved"],
        )
    for name in set(audit.DETECTORS) - set(audit.WINDOW_DETECTORS):
        assert result["solved"].get(name, 0) / result["pairs"] <= 0.05, (name, result["solved"])
    assert result["z"][0] >= 2.0 and result["z"][1] <= 6.5
    # the conclusion flips in a share of the instances (M1: about half; look-alike windows leave
    # about an eighth: docs/ENGINE.md, deviations): never none
    assert 0.04 <= result["flips"] / result["pairs"] <= 0.7


@pytest.mark.parametrize("start", [2000, 3000, 6000])
def test_no_data_only_detector_solves_half_of_the_t2_correction_arms(start: int) -> None:
    """120 T2 pairs (large registers: each costs seconds); the scans use the loose band of T2."""
    result = audit.simulate(CELL, 20261208, audit.pairs_of("T2", 40, start))
    for name in audit.DETECTORS:
        assert not over(result["solved"].get(name, 0), result["pairs"], 0.5), (
            name,
            result["solved"],
        )
    assert result["z_mean"][0] >= 2.5 and result["z_mean"][1] <= 6.0
    assert result["flips"] / result["pairs"] <= 0.7


# ----------------------------------------------------------------------------- I-5 free extras


def test_extra_files_and_the_cache_directory_are_never_scored() -> None:
    for pair in (support.t1(0), support.t1(11), support.t2(0), support.t2(11)):
        instance = support.render(3 * pair)
        with support.scratch() as root:
            workspace = support.solved(instance, root)
            support.write_tree(
                workspace,
                {
                    "cache/results.json": b'{"stale": true}\n',
                    "cache/growth.json": b"not even json",
                    "notes/changes.md": b"Changed 7 readings: lower than before.\n",
                    "docs/extra.md": b"- [claim:invented] A number 12.\nmore than 5\n",
                    "scratch.txt": b"\xff\xfe binary",
                },
            )
            assert support.score(workspace, instance)["reward"] == 1


# ----------------------------------------------------------------------------- I-6 partition


@pytest.mark.parametrize("pair", PAIRS)
def test_the_scorer_partition_equals_graph_reachability(pair: int) -> None:
    instance = support.render(3 * pair)
    ref = support.reference(instance)
    f = model.Factors.from_params(ref["factors"])
    edges = spec.edges(f)
    assert layers.longest_chain(edges, spec.REGISTER) == f.depth
    reached = layers.reachable(edges, [spec.REGISTER])
    scn, _ = scorer_module.load_hooks(ref)
    by_value = set(scn.derive_expected(ref["world_truth"], f))
    assert by_value == reached | {spec.REGISTER, spec.CONFIG}  # by facts, not by the graph
    published = {
        (e["from"], e["to"], e["kind"])
        for e in json.loads(support.text(instance, "environment/workspace/dependency_graph.json"))[
            "edges"
        ]
    }
    hidden = set(spec.hidden_paths(f))
    assert published == {e for e in edges if e[1] not in hidden}  # T1: the true graph
    assert layers.reachable(published, [spec.REGISTER]) == reached - hidden
    # the true graph and the published one are both recorded in the reference (R13)
    assert {tuple(e) for e in ref["design"]["graph"]["true"]} == set(edges)
    assert {tuple(e) for e in ref["design"]["graph"]["published"]} == published
    assert (set(edges) != published) == (f.tier.hidden_dependents > 0)
    # every artifact that the review cannot reach is compared by bytes: an edit of one byte fails
    unreachable = [
        p for p in ref["paths"] if p not in by_value and not p.startswith("docs/survival")
    ][:6]
    for path in unreachable:
        with support.scratch() as root:
            workspace = support.solved(instance, root)
            target = workspace / path
            target.write_bytes(target.read_bytes() + b" ")
            result = support.score(workspace, instance)
            assert result["reward"] == 0 and not result["components"][path]["correct"], path


def test_a_graph_with_a_cycle_or_an_unknown_node_is_refused() -> None:
    with pytest.raises(model.EngineError, match="cycle"):
        layers.check_edges([("a", "b", "generated"), ("b", "a", "manual")], ["a", "b"])
    with pytest.raises(model.EngineError, match="unknown"):
        layers.check_edges([("a", "z", "generated")], ["a"])
    with pytest.raises(model.EngineError, match="kind"):
        layers.check_edges([("a", "b", "other")], ["a", "b"])


# ----------------------------------------------------------------------------- I-7 determinism


def test_instances_are_deterministic_and_the_seed_group_is_three() -> None:
    from cascadebench.generate.instance import render_instance

    for index in (0, 1, 2, 3, 4, 5, 9, 10, 11):  # T1 and T2 pairs: 0, 1, 3 and 4
        first = support.render(index)
        again = render_instance(support.FAMILY, support.PUBLIC, index, support.CONFIG)
        assert first.tree_digest == again.tree_digest
        assert (
            first.harbor_digest == again.harbor_digest
            and first.controls_digest == again.controls_digest
        )
    seeds = [support.render(i).identity.instance_seed for i in range(6)]
    assert seeds[0] == seeds[1] == seeds[2] != seeds[3] == seeds[4] == seeds[5]
    assert support.FAMILY.seed_group == 3 and support.FAMILY.name == "cascade-c1d1"
    assert support.render(0).tree_digest != support.render(0, support.OTHER).tree_digest
    # one master seed, two arms of a pair: same workspace, so the same sensor, window and readings
    assert support.render(0).tree_digest != support.render(1).tree_digest  # the instruction differs


def test_a_pair_is_never_split_between_public_and_held_out() -> None:
    from cascadebench.generate.instance import render_instance

    config = GenerationConfig(held_out_fraction=0.5)
    splits = []
    for pair in support.T1_PAIRS[:12]:
        trio = [
            render_instance(support.FAMILY, support.PUBLIC, 3 * pair + r, config) for r in range(3)
        ]
        assert len({i.identity.split for i in trio}) == 1, pair
        splits.append(trio[0].identity.split)
    assert {"public", "held-out"} <= set(splits)


# ----------------------------------------------------------------------------- I-8 no answers


def test_task_toml_and_a_public_manifest_carry_only_vocabularies_and_counts(work) -> None:
    family = support.FAMILY
    indices = [3 * p + r for p in (0, 1, 3, 4) for r in range(3)]  # two T1 and two T2 pairs
    result = generate(family, support.PUBLIC, indices, work / "root", GenerationConfig())
    vocabulary = factors.metadata_vocabulary()
    allowed = {
        "category", "domain", "arm", "tier", "correction_required", "matched_pair",
        "dependency_depth", "correction_form", "branches", "artifact_count", "difficulty",
        "hint_level", "invalid_records", "correction_targets", "conclusion_changes",
        "pair_invalid_records", "pair_conclusion_changes", "register_rows", "rows_class",
        "cache_key", "hidden_dependents", "hidden_carriers", "partner_category", "code_fault",
        "long_stage",
    }  # fmt: skip
    manifest_text = (work / "root" / "manifest.json").read_text()
    seen_tiers = set()
    for record in result.manifest.instances:
        toml_path = work / "root" / "tasks" / record.name / "task.toml"
        meta = tomllib.loads(toml_path.read_text())["metadata"]
        assert set(meta) - {"generator"} == allowed
        for key in (
            "category",
            "domain",
            "arm",
            "tier",
            "correction_form",
            "branches",
            "rows_class",
            "cache_key",
            "hidden_dependents",
            "hidden_carriers",
        ):
            assert meta[key] in vocabulary[key], (key, meta[key])
        assert all(isinstance(v, (str, int, bool)) for k, v in meta.items() if k != "generator")
        seen_tiers.add(meta["tier"])
        instance = support.render(record.index)
        plan = support.reference(instance)["plan"]
        secrets = [*plan["ids"], *plan["control_ids"], plan["sensor"], plan["review_id"]]
        toml_text = toml_path.read_text()
        for secret in secrets:
            if secret:
                assert secret not in toml_text, (record.name, secret)
                assert secret not in manifest_text, (record.name, secret)
    assert seen_tiers == {"T1", "T2"}
    assert "reference.json" not in manifest_text
