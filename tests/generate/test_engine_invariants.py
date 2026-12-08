"""Invariants I-2 and I-4 to I-8 of docs/ENGINE_DESIGN.md A.6 for the cell ``cascade-c1d1``.

I-1 is ``test_engine_fairness``, I-3 (unique truth) is ``test_engine_scoring`` and
``test_engine_parity``.  Here: bi-consistency of the baseline (I-2), suspicious-never-absurd with a
data-only detectability gate (I-4), extra files and ``cache/`` are free (I-5), the scorer's partition
equals graph reachability (I-6), determinism and the matched seed group (I-7), and no answer in
``task.toml`` or a public manifest (I-8).
"""

from __future__ import annotations

import json

import engine_support as support
import pytest

from cascadebench.generate import GenerationConfig, _pure, generate
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.engine import audit, factors, layers, model
from cascadebench.generate.engine import scorer as scorer_module
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.seeds import DeterministicRNG

PAIRS = range(18)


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
            assert len(literals) == 3 and all(literals)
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
        assert support.workspace_bytes(correction) == support.workspace_bytes(control)
        register = support.workspace_bytes(correction)["data/readings.csv"].decode()
        for rid in support.reference(correction)["plan"]["targets"]:
            assert f"{rid}," in register  # the target records themselves are of course there
            assert f"{rid}" not in support.text(correction, "environment/workspace/metadata.json")


# ----------------------------------------------------------------------------- I-4 calibration


def test_the_fault_is_suspicious_and_never_absurd_over_300_plans() -> None:
    low = high = None
    for k in range(300):
        pair = k
        seed = _pure.instance_seed(20261208, CELL.name, CELL.version, 3 * pair, 3)
        f = factors.factors_for_pair(pair, ("T1",), 1)
        built = CELL.build(DeterministicRNG(seed, "render"), f, pair)
        plan, obs = built.plan, built.obs
        zs = audit.z_values(obs, plan)
        assert all(2.0 <= z <= 6.5 for z in zs), (pair, zs)
        low = min(zs) if low is None else min(low, min(zs))
        high = max(zs) if high is None else max(high, max(zs))
        rows = obs["tables"]["readings"]
        assert all(4 <= r["growth_mm"] <= 90 for r in rows)
        for treatment in spec.TREATMENTS:
            kept = [
                r
                for r in rows
                if r["treatment"] == treatment and r["record_id"] not in set(plan["targets"])
            ]
            assert len(kept) >= 12
        assert 25 <= plan["tenths"] <= 50 and plan["sign"] in (1, -1)
        # the log is not an oracle: a window session is logged ok, an outside one is logged high
        log = {(r["session"], r["sensor_id"]): r for r in obs["tables"]["sensor_log"]}
        miss = tuple(plan["miss"])
        assert log[miss]["offset_mm"] == 0 and log[miss]["calibration_state"] == "ok"
        alarm = plan["false_alarm"]
        assert abs(log[(alarm[0], alarm[1])]["offset_mm"]) >= 3
        assert plan["log_reader_ids"] != plan["targets"]
    assert low is not None and low >= 2.0 and high is not None and high <= 6.5


@pytest.mark.parametrize("chunk", range(6))
def test_no_data_only_detector_solves_half_of_the_correction_arms(chunk: int) -> None:
    """3,000 seeds in all (the documented script run is 30,000)."""
    result = audit.simulate(CELL, 20261208, range(1000 + 500 * chunk, 1500 + 500 * chunk))
    for name in audit.DETECTORS:
        assert result["solved"].get(name, 0) / result["pairs"] <= 0.5, (name, result["solved"])
    assert result["z"][0] >= 2.0 and result["z"][1] <= 6.5
    assert 0.3 <= result["flips"] / result["pairs"] <= 0.7  # conclusions flip in about half


# ----------------------------------------------------------------------------- I-5 free extras


def test_extra_files_and_the_cache_directory_are_never_scored() -> None:
    for pair in (0, 6, 17):
        instance = support.render(3 * pair)
        with support.scratch() as root:
            workspace = support.solved(instance, root)
            support.write_tree(
                workspace,
                {
                    "cache/results.json": b'{"stale": true}\n',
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
    assert by_value == reached | {spec.REGISTER, spec.CONFIG}
    published = {
        (e["from"], e["to"], e["kind"])
        for e in json.loads(support.text(instance, "environment/workspace/dependency_graph.json"))[
            "edges"
        ]
    }
    assert published == set(edges)  # at T1 the published graph is the true graph
    assert layers.reachable(published, [spec.REGISTER]) == reached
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
    for index in (0, 1, 2, 7, 8, 53):
        first = support.render(index)
        second = support.render_stream  # noqa: F841 (the stream is a pure function of the seed)
        again = __import__(
            "cascadebench.generate.instance", fromlist=["render_instance"]
        ).render_instance(support.FAMILY, support.PUBLIC, index, support.CONFIG)
        assert first.tree_digest == again.tree_digest
        assert (
            first.harbor_digest == again.harbor_digest
            and first.controls_digest == again.controls_digest
        )
    seeds = [support.render(i).identity.instance_seed for i in range(9)]
    assert seeds[0] == seeds[1] == seeds[2] != seeds[3] == seeds[4] == seeds[5] != seeds[6]
    assert support.FAMILY.seed_group == 3 and support.FAMILY.name == "cascade-c1d1"
    assert support.render(0).tree_digest != support.render(0, support.OTHER).tree_digest
    # one master seed, two arms of a pair: same workspace, so the same sensor, window and readings
    assert support.render(0).tree_digest != support.render(1).tree_digest  # the instruction differs


def test_a_pair_is_never_split_between_public_and_held_out() -> None:
    from cascadebench.generate.instance import render_instance

    config = GenerationConfig(held_out_fraction=0.5)
    splits = []
    for pair in range(30):
        trio = [
            render_instance(support.FAMILY, support.PUBLIC, 3 * pair + r, config) for r in range(3)
        ]
        assert len({i.identity.split for i in trio}) == 1, pair
        splits.append(trio[0].identity.split)
    assert {"public", "held-out"} <= set(splits)


# ----------------------------------------------------------------------------- I-8 no answers


def test_task_toml_and_a_public_manifest_carry_only_vocabularies_and_counts(work) -> None:
    family = support.FAMILY
    result = generate(family, support.PUBLIC, range(0, 12), work / "root", GenerationConfig())
    vocabulary = factors.metadata_vocabulary()
    allowed = {
        "category", "domain", "arm", "tier", "correction_required", "matched_pair",
        "dependency_depth", "correction_form", "branches", "artifact_count", "difficulty",
        "hint_level", "invalid_records", "correction_targets", "conclusion_changes",
        "pair_invalid_records", "pair_conclusion_changes", "register_rows", "rows_class",
        "cache_key", "hidden_dependents", "partner_category", "code_fault", "long_stage",
    }  # fmt: skip
    manifest_text = (work / "root" / "manifest.json").read_text()
    for record in result.manifest.instances:
        import tomllib

        toml = tomllib.loads((work / "root" / "tasks" / record.name / "task.toml").read_text())
        meta = toml["metadata"]
        assert set(meta) - {"generator"} == allowed
        for key in ("category", "domain", "arm", "tier", "correction_form", "branches"):
            assert meta[key] in vocabulary[key], key
        assert all(isinstance(v, (str, int, bool)) for k, v in meta.items() if k != "generator")
        instance = support.render(record.index)
        plan = support.reference(instance)["plan"]
        secrets = [*plan["ids"], *plan["control_ids"], plan["sensor"], plan["review_id"]]
        toml_text = (work / "root" / "tasks" / record.name / "task.toml").read_text()
        for secret in secrets:
            if secret:
                assert secret not in toml_text, (record.name, secret)
                assert secret not in manifest_text, (record.name, secret)
    assert "reference.json" not in manifest_text
