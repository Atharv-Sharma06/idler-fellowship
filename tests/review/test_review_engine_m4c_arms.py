"""Counterfactual admission, arm linkage, and a public-seed replay."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re

import pytest
from rev_engine_m4b_detection import candidates, observed_csv, read_tables
from rev_engine_m4b_scorer import review

from cascadebench.generate import GenerationConfig, MasterSeed, _pure, render_instance
from cascadebench.generate.cells.c1d1 import CELL
from cascadebench.generate.engine import factors, model
from cascadebench.generate.families.cells import CascadeC1D1Family
from cascadebench.seeds import DeterministicRNG

SEED = MasterSeed("m4c-fresh", 6718110503, public=True)
FAMILY = CascadeC1D1Family()
REGISTER = "data/readings.csv"
MAP = "data/tray_map.csv"
QA = re.compile(r"\*\*Quality review (QA-[0-9]+)\*\*")
LITERAL = re.compile(r"(?<![0-9A-Za-z_.])[+-]?[0-9]+(?:\.[0-9]+)?(?![0-9A-Za-z_])")
LINKED_GROWTH_OUTPUTS = (
    "results/included_readings.csv",
    "results/growth_table.csv",
    "results/growth_stats.json",
    "metadata.json",
    "docs/growth_report.md",
    "docs/summary.md",
    "docs/abstract.md",
)
CARRIERS = {
    "export": "exports/collaborator_growth.csv",
    "methods": "docs/methods_note.md",
    "readme": "README.md",
}


def rendered(index):
    return render_instance(FAMILY, SEED, index, GenerationConfig())


def records(text, key):
    return {r[key]: r for r in csv.DictReader(io.StringIO(text))}


def public(instance, path):
    return instance.files[f"environment/workspace/{path}"].content.decode()


def selected(instance, prompt):
    register = records(public(instance, REGISTER), "record_id")
    sensors = {
        (row["tray"], s): row["sensor_id"]
        for row in csv.DictReader(io.StringIO(public(instance, MAP)))
        for s in range(int(row["from_session"]), int(row["to_session"]) + 1)
    }
    if "sensor_id" in next(iter(register.values())):
        # The rule form reads the register's sensor column. The join form reads the map.
        from_column = {
            (row["tray"], int(row["session"])): row["sensor_id"] for row in register.values()
        }
        assert all(sensors[key] == sensor for key, sensor in from_column.items())
        sensors = from_column
    return review(prompt, register, sensors)[1]


@pytest.mark.parametrize("offset", [0, 3], ids=["T1", "T2"])
@pytest.mark.xfail(strict=True, reason="M4c-06: matching the clean arm discloses the exact fault")
def test_cross_arm_csvs_do_not_bypass_the_target_gate(offset):
    hits = 0
    for ordinal in range(6):
        index = 9 * ordinal + offset
        correction, control, clean = (rendered(index + arm) for arm in range(3))
        prompts = [t.files["instruction.md"].content.decode() for t in (correction, control, clean)]
        assert len({QA.search(prompt)[1] for prompt in prompts}) == 1
        assert public(correction, REGISTER) == public(control, REGISTER)
        observed = records(public(control, REGISTER), "record_id")
        unplanted = records(public(clean, REGISTER), "record_id")
        assert observed.keys() == unplanted.keys()
        # The prediction is made before using the correction prompt as its label.
        guess = {
            rid for rid in observed if observed[rid]["growth_mm"] != unplanted[rid]["growth_mm"]
        }
        targets = selected(correction, prompts[0])
        assert targets and not selected(control, prompts[1]) and not selected(clean, prompts[2])
        hits += guess == targets
    assert hits <= 3, f"{hits}/6 exact targets from matched CSVs"


@pytest.mark.parametrize("index", [0, 3, 9, 12, 18, 21])
def test_public_seed_replay_links_visible_ids_to_the_correction(index):
    # Characterizes the disclosed public-seed limit. The pair number is visible even in the control.
    control = rendered(index + 1)
    prompt = control.files["instruction.md"].content.decode()
    pair = int(QA.search(prompt)[1].removeprefix("QA-"))
    replay = rendered(3 * pair)
    assert (
        hashlib.sha256(public(control, REGISTER).encode()).digest()
        == hashlib.sha256(public(replay, REGISTER).encode()).digest()
    )
    replayed_targets = selected(control, replay.files["instruction.md"].content.decode())
    actual = json.loads(replay.files["tests/reference.json"].content)["plan"]["targets"]
    assert replayed_targets == set(actual) and replayed_targets


@pytest.mark.parametrize("ordinal", range(18))
def test_each_visible_t2_window_meets_independent_literal_admission(ordinal):
    pair = 3 * ordinal + 1
    f = factors.factors_for_pair(pair, CELL.tiers, CELL.category)
    seed = _pure.instance_seed(SEED.value, CELL.name, CELL.version, 3 * pair, 3)
    built = CELL.build(DeterministicRNG(seed, "render"), f, pair)
    visible = {"tables": read_tables(observed_csv(built.obs, f))}
    menu, triples = candidates(visible, f)
    assert len(menu) == 3 and triples == 1
    context = {"pair": pair, "review_id": f"QA-{pair:03d}", "arm": "correction"}
    before = CELL.scenario.render(built.obs, f, context)
    hidden = [CARRIERS[name] for name in f.tier.carriers.split("+")]
    for item in menu:
        # Construct the after-state without calling alternatives, apply, or discoverable.
        after_world = model.clone_world(built.obs)
        for row in after_world["tables"]["readings"]:
            row["valid"] = row["record_id"] not in item["ids"]
        after = CELL.scenario.render(after_world, f, context)
        old = set()
        for path in LINKED_GROWTH_OUTPUTS:
            if path in before:
                old.update(set(LITERAL.findall(before[path])) - set(LITERAL.findall(after[path])))
        for path in hidden:
            assert len(old & set(LITERAL.findall(before[path]))) >= 2, (pair, item, path)
