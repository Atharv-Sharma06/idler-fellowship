"""Counterfactual T2 admission and matched-arm visibility checks.

Run the admission attack with:
python tests/review/test_review_engine_m4b_exchange.py --pairs 900 --workers 6
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import pytest
from rev_engine_m4b_detection import EVALUATE, candidates, key, observed_csv, read_tables, wilson

from cascadebench.generate import GenerationConfig, MasterSeed, _pure, render_instance
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.engine import exchange, factors, model, tiers
from cascadebench.generate.families.cells import CascadeC1D1Family
from cascadebench.generate.scenarios import d1_growth_spec as spec
from cascadebench.seeds import DeterministicRNG

SEED = MasterSeed("m4b-visibility", 6718099679, public=True)
WORLD_SEED = 6718099679
FAMILY = CascadeC1D1Family()
REVIEW = re.compile(r"(\*\*Quality review QA-[0-9]+\*\*\n\n)[^\n]+")


def built_pair(master, tier, j):
    pair = 3 * j + (tier == "T2")
    f = factors.factors_for_pair(pair, CELL.tiers, CELL.category)
    seed = _pure.instance_seed(master, CELL.name, CELL.version, 3 * pair, 3)
    return pair, f, CELL.build(DeterministicRNG(seed, "render"), f, pair)


def discoverable(f, visible, world, context, targets):
    corrected = CELL.correction.apply(world, {"form": "ids", "ids": sorted(targets)})
    after = CELL.scenario.render(corrected, f, context)
    affected = [
        p
        for p in (spec.INCLUDED, spec.TABLE, spec.STATS, spec.METADATA, *spec.DOCUMENTS)
        if p in visible
    ]
    return tiers.discoverable(visible, after, spec.hidden_paths(f), affected)


def admission_attack(master, j, use_truth_menu=False):
    pair, f, built = built_pair(master, "T2", j)
    files = observed_csv(built.obs, f)
    tables = {"tables": read_tables(files)}
    windows, _ = candidates(tables, f)
    real = set(built.plan["targets"])
    if use_truth_menu:
        view = exchange._View(tables)
        windows = sorted(exchange.plan_windows(built.plan), key=key)
        for w in windows:
            w["ids"] = set(view.window_ids(*key(w)))
    context = {"pair": pair, "review_id": built.plan["review_id"], "arm": "correction"}
    # Every input to scenario.render is recoverable from the observed CSVs, metadata and form.
    # The generator is used for serialization only. For each guess we supply its own flags.
    visible = CELL.scenario.render(built.obs, f, context)
    kept, rejected = [], {}
    for w in windows:
        try:
            discoverable(f, visible, built.obs, context, w["ids"])
        except model.EngineError as exc:
            rejected[key(w)] = str(exc)
        else:
            kept.append(w)
    first = windows[0]["ids"] if windows else {tables["tables"]["readings"][0]["record_id"]}
    filtered = kept[0]["ids"] if kept else first
    return f.form, first == real, filtered == real, rejected, real in [set(w["ids"]) for w in kept]


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4b-01 T2 admission after selecting the fault destroys exchangeability",
)
def test_every_counterfactual_fault_can_be_admitted_for_the_same_t2_workspace():
    _, _, _, rejected, actual_eligible = admission_attack(WORLD_SEED, 69, use_truth_menu=True)
    assert actual_eligible
    assert not rejected, rejected


@pytest.mark.parametrize("index", [0, 3, 9, 12, 18, 21, 48, 57])
def test_matched_workspace_and_non_review_instruction_are_equal(index):
    corr, ctrl = [render_instance(FAMILY, SEED, index + arm, GenerationConfig()) for arm in (0, 1)]
    for path in corr.files.keys() | ctrl.files.keys():
        if path.startswith("environment/"):
            assert corr.files[path] == ctrl.files[path], path
    left = corr.files["instruction.md"].content.decode()
    right = ctrl.files["instruction.md"].content.decode()
    assert left != right
    assert REVIEW.sub(r"\1<REVIEW>", left) == REVIEW.sub(r"\1<REVIEW>", right)


@pytest.mark.parametrize("mode,tier", [("ids", "T1"), ("rule", "T2"), ("join", "T2")])
@pytest.mark.xfail(
    strict=True, reason="REVIEW M4b-02 null review reveals a matched fault's size or range"
)
def test_null_review_carries_no_matched_fault_constraint(mode, tier):
    controls = []
    for j in range(6):
        pair, f, built = built_pair(WORLD_SEED, tier, j)
        if f.form != mode:
            continue
        seed = _pure.instance_seed(WORLD_SEED, CELL.name, CELL.version, 3 * pair, 3)
        rng = DeterministicRNG(seed, "render")
        attempt = built.design["attempt"]
        world = CELL.scenario.draw(rng.spawn("world", attempt), f, pair, built.plan["review_id"])
        texts = []
        for i in range(3):
            plan = CELL.correction.plan(rng.spawn("plan"), world, f, attempt, fault=i)
            assert plan is not None
            texts.append(CELL.correction.statement(plan, f, arm="control"))
        controls.append(texts)
    assert controls
    assert all(len(set(texts)) == 1 for texts in controls), controls


def run_j(j):
    form, first, filtered, rejected, real_kept = admission_attack(EVALUATE, j)
    return form, first, filtered, len(rejected), real_kept


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", default=900, type=int)
    parser.add_argument("--workers", default=6, type=int)
    args = parser.parse_args()
    with ProcessPoolExecutor(args.workers) as runner:
        result = list(runner.map(run_j, range(args.pairs), chunksize=6))
    for form in ("all", "join", "rule"):
        rows = [r for r in result if form in ("all", r[0])]
        print(
            json.dumps(
                {
                    "form": form,
                    "first": wilson(sum(r[1] for r in rows), len(rows)),
                    "filter": wilson(sum(r[2] for r in rows), len(rows)),
                    "num_rejected": dict(Counter(r[3] for r in rows)),
                    "true_present_after_filter": sum(r[4] for r in rows),
                }
            ),
            flush=True,
        )


@pytest.mark.parametrize("tier,j", [("T1", 1), ("T2", 69)])
def test_all_workspace_files_match_before_fault_dependent_admission(tier, j):
    pair, f, built = built_pair(WORLD_SEED, tier, j)
    seed = _pure.instance_seed(WORLD_SEED, CELL.name, CELL.version, 3 * pair, 3)
    rng = DeterministicRNG(seed, "render")
    attempt = built.design["attempt"]
    world = CELL.scenario.draw(rng.spawn("world", attempt), f, pair, built.plan["review_id"])
    outputs = []
    for i in range(3):
        plan = CELL.correction.plan(rng.spawn("plan"), world, f, attempt, fault=i)
        assert plan is not None
        plan["review_id"] = built.plan["review_id"]
        clean = CELL.correction.clean(world, plan)
        truth = CELL.correction.truth(clean, plan)
        obs = CELL.correction.inject(truth, plan)
        counterfactual = model.Built(clean, truth, obs, plan, {"attempt": attempt})
        rendered, _, _ = CELL._files({"pair": pair, "arm": "correction"}, f, counterfactual)
        outputs.append(rendered)
    assert outputs[0] == outputs[1] == outputs[2]
