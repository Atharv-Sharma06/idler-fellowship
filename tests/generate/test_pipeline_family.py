"""The fertilizer-pipeline family (version 1.0.0): factors, matched pairs, seeding, design variety.

Scoring of the oracle, the no-op agent and every negative control is in this module too (the
instances are the same ones); the scorer's own behaviour is in test_pipeline_verifier.py.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest
import test_pipeline_support as support
from gen_helpers import SCRATCH
from test_pipeline_support import FAMILY, PUBLIC, core, pair, reference, render, text, verifier

from cascadebench.generate import (
    GenerationConfig,
    MasterSeed,
    SecretStore,
    check_cross_interpreter,
    generate,
    get_family,
    public_manifest,
)
from cascadebench.generate.instance import identify
from cascadebench.seeds import DeterministicRNG

RECORD = re.compile(r"\bR[0-9]{3}\b")
SENSOR = re.compile(r"\bS[0-9]\b")


# --------------------------------------------------------------------------- the factors


def test_the_factor_table_is_a_fixed_balanced_function_of_the_pair_number() -> None:
    table = [core.factors_for_pair(k) for k in range(18)]
    assert len({tuple(f.values()) for f in table}) == 18  # every combination once per 18 pairs
    assert {f["dependency_depth"] for f in table} == {3, 4, 5}
    assert {f["correction_form"] for f in table} == {"ids", "range", "join"}
    assert {f["branches"] for f in table} == {1, 2}
    for start in (0, 6, 12):  # every run of six pairs from a multiple of six is balanced
        window = table[start : start + 6]
        assert Counter(f["dependency_depth"] for f in window) == {3: 2, 4: 2, 5: 2}
        assert Counter(f["correction_form"] for f in window) == {"ids": 2, "range": 2, "join": 2}
        assert Counter(f["branches"] for f in window) == {1: 3, 2: 3}
    for k in range(60):
        assert core.factors_for_pair(k) == core.factors_for_pair(k + 18)
    # the documented first rows (docs/PIPELINE_ENVIRONMENT.md prints the whole table)
    assert [tuple(table[k].values()) for k in range(3)] == [
        (3, "ids", 1),
        (4, "ids", 2),
        (5, "range", 1),
    ]


def test_params_carry_the_role_the_pair_and_the_factors_only() -> None:
    for index in range(40):
        instance = render(index)
        factors = core.factors_for_pair(index // 2)
        assert dict(instance.params_json) == {
            "pair": index // 2,
            "correction_required": index % 2 == 0,
            **factors,
        }


def _toml(instance) -> dict:
    return tomllib.loads(text(instance, "task.toml"))


def test_task_toml_records_the_factors_and_the_derived_artifact_count() -> None:
    for k in range(18):
        for instance in pair(k):
            metadata = _toml(instance)["metadata"]
            factors = core.factors_for_pair(k)
            for name, value in factors.items():
                assert metadata[name] == value
            workspace = support.workspace_bytes(instance)
            assert metadata["artifact_count"] == len(workspace)
            assert sorted(workspace) == core.workspace_paths(
                factors["dependency_depth"], factors["branches"]
            )
            assert 14 <= metadata["artifact_count"] <= 21
            ref = reference(instance)
            correction = instance.identity.index % 2 == 0
            assert metadata["correction_required"] is correction
            assert metadata["invalid_records"] == (len(ref["invalid_ids"]) if correction else 0)
            assert 3 <= metadata["pair_invalid_records"] <= 8
            assert metadata["pair_conclusion_changes"] == ref["design"]["flips"] or isinstance(
                metadata["pair_conclusion_changes"], bool
            )
            assert metadata["conclusion_changes"] in (False, metadata["pair_conclusion_changes"])
            if not correction:
                assert metadata["conclusion_changes"] is False
                assert metadata["invalid_records"] == 0


def test_the_dependency_graph_has_the_documented_depth_and_marks_every_edge() -> None:
    for k in range(18):
        factors = core.factors_for_pair(k)
        instance = render(2 * k)
        graph = json.loads(text(instance, "environment/workspace/dependency_graph.json"))
        assert core.graph_depth(graph) == factors["dependency_depth"]
        workspace = set(support.workspace_bytes(instance))
        assert set(graph["nodes"]) <= workspace
        assert {e["kind"] for e in graph["edges"]} == {"generated", "manual"}
        for edge in graph["edges"]:
            assert edge["from"] in graph["nodes"] and edge["to"] in graph["nodes"]
            if edge["kind"] == "manual":  # hand-maintained documents (or the protocol's rules)
                assert edge["to"].startswith("docs/") or edge["from"] == "protocol.md"
            else:
                assert not edge["to"].startswith("docs/")
        # branch B appears exactly when the factor says so, and shares nothing with the register
        has_b = "data/survival.csv" in graph["nodes"]
        assert has_b == (factors["branches"] == 2)
        if has_b:
            below_survival = {e["to"] for e in graph["edges"] if e["from"] in {"data/survival.csv"}}
            assert "results/survival_stats.json" in below_survival
            assert not any(
                e["from"] == "data/readings.csv" and "survival" in e["to"] for e in graph["edges"]
            )


# --------------------------------------------------------------------------- the matched pair


def test_a_pair_shares_one_seed_one_split_and_one_workspace() -> None:
    config = GenerationConfig(held_out_fraction=0.5)
    splits = set()
    for k in range(12):
        correction = support.render_instance_with(k, 0, config)
        control = support.render_instance_with(k, 1, config)
        assert correction.identity.instance_seed == control.identity.instance_seed
        assert correction.identity.split == control.identity.split
        assert correction.name != control.name
        splits.add(correction.identity.split)
        for path in correction.files:
            if path.startswith("environment/"):
                assert correction.files[path].content == control.files[path].content, path
    assert splits == {"public", "held-out"}


def test_a_pair_differs_only_in_the_review_outcome() -> None:
    for k in range(18):
        correction, control = pair(k)
        different = {
            path
            for path in correction.files
            if correction.files[path].content != control.files[path].content
        }
        assert different == {
            "instruction.md",
            "solution/solve.sh",
            "task.toml",
            "tests/reference.json",
        }
        ref_a, ref_b = reference(correction), reference(control)
        assert ref_b["invalid_ids"] == [] and ref_a["invalid_ids"]
        assert {key: v for key, v in ref_a.items() if key != "invalid_ids"} == {
            key: v for key, v in ref_b.items() if key != "invalid_ids"
        }
        a, b = text(correction, "task.toml").splitlines(), text(control, "task.toml").splitlines()
        changed = {x.split(" = ")[0] for x, y in zip(a, b, strict=True) if x != y}
        outcome = {"name", "index", "correction_required", "invalid_records"}
        assert outcome <= changed <= outcome | {"conclusion_changes"}


def _review(instance) -> str:
    body = text(instance, "instruction.md")
    return body.split("**Quality review", 1)[1].split("The audit covers", 1)[0]


def test_the_control_names_nothing_the_register_contains_and_the_correction_names_the_rule() -> (
    None
):
    for k in range(18):
        correction, control = pair(k)
        ref = reference(correction)
        form = ref["factors"]["correction_form"]
        rows = {r["record_id"] for r in ref["rows"]}
        sensors = {s for _, s, _, _ in ref["tray_map"]}
        first, last = ref["design"]["first_session"], ref["design"]["last_session"]
        shown = {"ids": 0, "range": 0, "join": 0}
        for instance in (correction, control):
            review = _review(instance)
            ids = set(RECORD.findall(review))
            named = set(SENSOR.findall(review))
            if instance is correction:
                if form == "ids":
                    assert ids == set(ref["invalid_ids"])
                else:
                    assert not ids
                    assert named == {ref["design"]["sensor"]}
                    assert f"sessions {first} to {last} inclusive" in review
            else:
                assert not (ids & rows)
                assert not (named & sensors)
                if form == "ids":
                    assert len(ids) == len(ref["invalid_ids"]) and ids
                else:
                    assert len(named) == 1
                    assert f"sessions {first} to {last} inclusive" in review
            shown[form] += 1
        # everything the agent reads except the review paragraph is shared word for word
        head = lambda t: t.split("**Quality review")[0]  # noqa: E731
        tail = lambda t: t.split("The audit covers")[1]  # noqa: E731
        a, b = text(correction, "instruction.md"), text(control, "instruction.md")
        assert head(a) == head(b) and tail(a) == tail(b)


def test_the_control_sensor_is_one_the_experiment_never_used() -> None:
    for k in range(18):
        correction, control = pair(k)
        ref = reference(correction)
        used = {s for _, s, _, _ in ref["tray_map"]} | {s for _, s, _, _ in ref["sensor_log"]}
        for instance in (correction, control):
            if ref["factors"]["correction_form"] == "ids":
                continue
            sensor = SENSOR.findall(_review(instance))[0]
            assert (sensor in used) == (instance is correction)


# --------------------------------------------------------------------------- seeding


def _signature(instance) -> tuple:
    ref = reference(instance)
    return (
        tuple((r["record_id"], r["growth_mm"]) for r in ref["rows"]),
        ref["design"]["sensor"],
        ref["design"]["first_session"],
        ref["design"]["last_session"],
        tuple(ref["invalid_ids"]),
    )


def test_the_same_master_seed_gives_identical_bytes() -> None:
    for index in range(36):
        first = render(index)
        again = support.render_fresh(index)
        assert first.tree_digest == again.tree_digest
        assert first.harbor_digest == again.harbor_digest
        assert first.controls_digest == again.controls_digest


def test_a_different_master_seed_changes_data_sensor_and_sessions() -> None:
    same = {"data": 0, "sensor": 0, "window": 0, "ids": 0}
    pairs = 40
    for k in range(pairs):
        a = _signature(pair(k, PUBLIC)[0])
        b = _signature(pair(k, support.OTHER)[0])
        same["data"] += a[0] == b[0]
        same["sensor"] += a[1] == b[1]
        same["window"] += a[2:4] == b[2:4]
        same["ids"] += a[4] == b[4]
    assert same["data"] == 0, "no dataset may be reproducible from the pair number alone"
    assert same["ids"] <= 1
    assert same["window"] < pairs / 2
    assert 0 < same["sensor"] < pairs


def test_nothing_in_the_family_is_seeded_by_a_constant() -> None:
    """Every draw comes from the render stream of the pair seed."""
    source = Path(core.__file__).read_text()
    assert "dataset_seed" not in source and "DATASET_SEED" not in source
    assert len({_signature(pair(k)[0])[0] for k in range(30)}) == 30
    assert len({_signature(pair(k)[0]) for k in range(60)}) == 60


# --------------------------------------------------------------------------- design variety


def _experiment(seed: int, branches: int = 2) -> dict:
    return core.draw_experiment(DeterministicRNG(seed, "render"), branches)


def test_the_designs_vary_in_every_dimension() -> None:
    designs = [_experiment(1000 + i) for i in range(300)]
    layouts = [d["layout"] for d in designs]
    assert {lay["faulty"] for lay in layouts} == {"fertilizer_a", "fertilizer_b"}
    assert {len(lay["affected"]) for lay in layouts} == {3, 4, 5, 6, 7, 8}
    assert {lay["sessions"] for lay in layouts} == {8, 9}
    assert {len(lay["sensors"]) for lay in layouts} == {4, 5}
    assert {lay["star"] for lay in layouts} >= {"S1", "S2", "S3", "S4"}
    assert {lay["last"] - lay["first"] + 1 for lay in layouts} == {2, 3, 4}
    assert {d["design"]["sign"] for d in designs} == {1, -1}
    tenths = {d["design"]["fault_sd_tenths"] for d in designs}  # the fault, in tenths of an SD
    assert min(tenths) <= 30 and max(tenths) == 50 and len(tenths) >= 15
    assert {d["design"]["noise"] for d in designs} == set(core.NOISE_WIDTHS)
    flips = sum(d["design"]["flips"] for d in designs)
    assert 0.3 < flips / len(designs) < 0.7
    assert {d["conclusion_changes"] for d in designs} == {True, False}
    assert {d["leader_before"] == d["leader_after"] for d in designs} == {True, False}
    assert {(lay["decoy"] == lay["star"]) for lay in layouts} == {False}
    # tray remaps differ: some trays keep one sensor, some change it
    assert {len(spans) for lay in layouts for spans in lay["spans"].values()} == {1, 2}
    assert max(d["attempts"] for d in designs) < core.ATTEMPTS
    assert {d["design_try"] for d in designs} >= {0}


def _states(exp: dict) -> tuple[dict, dict]:
    rows, invalid = exp["rows"], set(exp["layout"]["affected"])
    return core._rows_stats(rows, set()), core._rows_stats(rows, invalid)


def test_every_design_meets_the_stated_constraints_without_special_casing() -> None:
    for i in range(300):
        exp = _experiment(2000 + i)
        layout, rows = exp["layout"], exp["rows"]
        before, after = _states(exp)
        affected = set(layout["affected"])
        faulty = layout["faulty"]
        assert 3 <= len(affected) <= 8
        by_id = {r["id"]: r for r in rows}
        assert {by_id[rid]["treatment"] for rid in affected} == {faulty}  # never a whole treatment
        assert len(affected) < sum(1 for r in rows if r["treatment"] == faulty) - 3
        for state in (before, after):
            assert all(n >= 2 for n, _, _ in state.values())
            means = {t: m for t, (_, m, _) in state.items()}
            assert abs(means["fertilizer_a"] - means["control"]) >= Fraction(3, 2)
            assert abs(means["fertilizer_b"] - means["control"]) >= Fraction(3, 2)
            assert abs(means["fertilizer_a"] - means["fertilizer_b"]) >= Fraction(3, 2)
            assert all(float(m) + sd <= 98 and float(m) - sd >= 2 for _, m, sd in state.values())
        assert all(4 <= r["growth_mm"] <= 90 for r in rows)
        sign = lambda x: (x > 0) - (x < 0)  # noqa: E731
        flipped = sign(before[faulty][1] - before["control"][1]) != sign(
            after[faulty][1] - after["control"][1]
        )
        assert flipped == exp["design"]["flips"]
        other = "fertilizer_b" if faulty == "fertilizer_a" else "fertilizer_a"
        assert sign(before[other][1] - before["control"][1]) == sign(
            after[other][1] - after["control"][1]
        )
        # the interpretation of the rule is unique: every plausible misreading selects another set
        for name, ids in layout["alternatives"].items():
            assert set(ids) != affected, name
        # the faulty sensor read the affected rows with the offset that the log records
        offsets = {r["id"]: r["growth_mm"] for r in rows if r["id"] in affected}
        assert len(offsets) == len(affected)


def test_the_rule_selects_the_stated_rows_through_the_join_and_through_the_column() -> None:
    for k in range(18):
        correction, _ = pair(k)
        ref = reference(correction)
        spans = {}
        for tray, sensor, first, last in ref["tray_map"]:
            spans.setdefault(tray, []).append((sensor, first, last))
        design = ref["design"]
        selected = sorted(
            r["record_id"]
            for r in ref["rows"]
            if design["first_session"] <= r["session"] <= design["last_session"]
            and any(
                sensor == design["sensor"] and a <= r["session"] <= b
                for sensor, a, b in spans[r["tray"]]
            )
        )
        assert selected == ref["invalid_ids"]
        # the tray map covers every session of every tray exactly once
        for tray, parts in spans.items():
            covered = sorted(s for _, a, b in parts for s in range(a, b + 1))
            assert covered == list(range(1, max(covered) + 1)), tray


def test_answer_bearing_design_is_kept_out_of_everything_a_manifest_publishes() -> None:
    """Metadata and params may state counts and factors; never ids, sensors or sessions."""
    for k in range(18):
        for instance in pair(k):
            toml = text(instance, "task.toml")
            blob = toml + json.dumps(dict(instance.params_json))
            design = reference(instance)["design"]
            assert not RECORD.search(blob) and not SENSOR.search(blob)
            assert design["faulty_treatment"] not in blob
            assert set(_toml(instance)["metadata"]) == {
                "artifact_count",
                "branches",
                "category",
                "conclusion_changes",
                "correction_form",
                "correction_required",
                "dependency_depth",
                "difficulty",
                "generator",
                "invalid_records",
                "matched_pair",
                "pair_conclusion_changes",
                "pair_invalid_records",
            }
            assert set(instance.params_json) == {
                "pair",
                "correction_required",
                "dependency_depth",
                "correction_form",
                "branches",
            }


def test_the_public_manifest_hides_held_out_pairs_and_all_answers(work: Path) -> None:
    store = SecretStore(work / "secrets.key")
    secret = MasterSeed("pipe-secret", 123456789123456789, public=False)
    result = generate(
        FAMILY,
        secret,
        range(24),
        work / "root",
        GenerationConfig(held_out_fraction=0.5),
        secrets=store,
    )
    full = result.manifest
    published = public_manifest(full)
    held_names = {r.name for r in full.instances if r.split == "held-out"}
    public_names = {r.name for r in full.instances if r.split == "public"}
    assert held_names and public_names
    assert {r.name for r in published.instances} == public_names
    for record in full.instances:  # whole pairs are held out or public, never split
        partner = next(
            r for r in full.instances if r.index // 2 == record.index // 2 and r is not record
        )
        assert record.split == partner.split
    blob = published.model_dump_json()
    assert "123456789123456789" not in blob
    assert not any(name in blob for name in held_names)
    assert not RECORD.search(blob) and not SENSOR.search(blob)
    for instance in published.instances:
        assert set(instance.params) == {
            "pair",
            "correction_required",
            "dependency_depth",
            "correction_form",
            "branches",
        }
    for name in held_names:  # the held-out instances exist on disk, and only there
        ref = json.loads((work / "root" / "tasks" / name / "tests" / "reference.json").read_text())
        assert ref["rows"]


# --------------------------------------------------------------------------- the scripts


def test_rerunning_the_scripts_on_an_untouched_workspace_changes_nothing(tmp_path: Path) -> None:
    """The natural first move in a control, and a harmless one: byte-reproducible scripts."""
    for k in (0, 1, 2, 3, 4, 5):
        control = pair(k)[1]
        workspace = support.materialise(control, tmp_path / f"k{k}")
        before = support.read_tree(workspace)
        review_id = reference(control)["review_id"]
        scripts = [["analysis_growth.py"], ["analysis_growth.py", "--review-id", review_id]]
        if reference(control)["factors"]["branches"] == 2:
            scripts.append(["analysis_survival.py"])
        for arguments in scripts:
            done = subprocess.run(
                [sys.executable, "-I", str(workspace / arguments[0]), *arguments[1:]],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert done.returncode == 0, done.stderr
            assert support.read_tree(workspace) == before, arguments
        assert support.score(workspace, control)["reward"] == 1


def test_the_survival_branch_is_independent_of_the_register(tmp_path: Path) -> None:
    correction = pair(1)[0]  # two branches
    assert reference(correction)["factors"]["branches"] == 2
    one = support.solved(correction, tmp_path / "a")
    two = support.materialise(correction, tmp_path / "b")
    done = subprocess.run(
        [sys.executable, "-I", str(two / "analysis_survival.py")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0
    for name in verifier.BRANCH_B:
        assert (one / name).read_bytes() == (two / name).read_bytes()


# --------------------------------------------------------------------------- oracle and controls


def _control_names(instance) -> set[str]:
    return {path.removesuffix(".sh") for path in instance.controls}


def test_oracle_and_nop_score_as_designed_on_every_factor_combination(tmp_path: Path) -> None:
    for k in range(18):
        for instance in pair(k):
            ref = reference(instance)
            correction = bool(ref["invalid_ids"])
            nop = support.materialise(instance, tmp_path / f"{instance.name}-nop")
            assert support.score(nop, instance)["reward"] == (0 if correction else 1), instance.name
            oracle = support.solved(instance, tmp_path / f"{instance.name}-oracle")
            result = support.score(oracle, instance)
            assert result["reward"] == 1, {
                p: c["error"] for p, c in result["components"].items() if not c["correct"]
            }
            assert len(instance.controls) >= 2


def test_every_negative_control_scores_below_one_on_a_sample_of_pairs(tmp_path: Path) -> None:
    seen: set[str] = set()
    for k in range(6):  # every depth, correction form and branch setting
        for instance in pair(k):
            seen |= _control_names(instance)
            for path, spec in instance.controls.items():
                workspace = support.materialise(instance, tmp_path / f"{instance.name}-{path}")
                done = support.run_script(spec.content, workspace, tmp_path)
                assert done.returncode == 0, (instance.name, path, done.stderr[-400:])
                result = support.score(workspace, instance)
                assert result["reward"] == 0, (instance.name, path)
    assert {
        "edited-analysis",
        "missing-protocol",
        "untagged-digit-in-prose",
        "edited-sensor-log",
        "edited-shared-config",
        "edited-branch-b-report",
        "edited-branch-b-data",
        "flag-only-no-rebuild",
        "rebuild-no-docs",
        "stale-report",
        "stale-summary",
        "stale-abstract",
        "report-only",
        "subset-exclusion",
        "superset-exclusion",
        "window-first-excluded",
        "window-last-excluded",
        "window-first-included",
        "window-last-included",
        "decoy-sensor-excluded",
        "wrong-join-last-map-row",
        "wrong-join-first-map-row",
        "wrong-join-any-map-row",
        "offset-correction",
        "rows-deleted-not-flagged",
        "wrong-direction-word",
        "claim-line-deleted",
        "claim-grammar-drift",
        "config-exclusion-by-session",
        "unrequested-exclusion",
        "unrequested-decoy-exclusion",
    } <= seen


@pytest.mark.slow
def test_every_negative_control_scores_below_one_on_all_eighteen_pairs(tmp_path: Path) -> None:
    for k in range(6, 18):
        for instance in pair(k):
            for path, spec in instance.controls.items():
                workspace = support.materialise(instance, tmp_path / f"{instance.name}-{path}")
                done = support.run_script(spec.content, workspace, tmp_path)
                assert done.returncode == 0, (instance.name, path, done.stderr[-400:])
                assert support.score(workspace, instance)["reward"] == 0, (instance.name, path)


# --------------------------------------------------------------------------- reproducibility


def test_the_same_seed_gives_identical_bytes_on_python_3_11_3_13_and_3_14() -> None:
    """The check behind `cb generate crosscheck`: every file's SHA-256, two hash seeds each."""
    report = check_cross_interpreter(
        FAMILY,
        PUBLIC,
        range(24),
        support.CONFIG,
        interpreters=(sys.executable, "python3.11", "python3.14"),
        work_dir=SCRATCH / "tmp",
    )
    assert report.skipped is None
    assert report.ok, report.runs
    assert {run["status"] for run in report.runs} == {"match"}
    assert {run["python"].rsplit(".", 1)[0] for run in report.runs} == {"3.11", "3.13", "3.14"}
    expected = {item["index"]: item["instance_seed"] for item in report.expected}
    assert expected[0] == expected[1] != expected[2]


def test_the_family_is_registered_under_its_name_and_slug() -> None:
    assert get_family("fertilizer-pipeline").version == "1.0.0"
    assert get_family("pipeline").seed_group == 2
    identity = identify(FAMILY, PUBLIC, 3, support.CONFIG)
    assert identity.name.startswith("pipeline-3-")


def test_negative_control_names_are_unique_in_their_first_24_characters() -> None:
    """validation/session.py names a control's snapshot ``ctl-<first 24 characters>``."""
    for k in range(18):
        for instance in pair(k):
            names = [path.removesuffix(".sh") for path in instance.controls]
            assert len({name[:24] for name in names}) == len(names), (instance.name, names)
            assert all(len(name) <= 40 for name in names)
