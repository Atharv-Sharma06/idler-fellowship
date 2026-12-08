"""The fertilizer task family (version 1.2.0): matched pairs, seeding, design variety, controls."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

from gen_helpers import SCRATCH

from cascadebench.generate import (
    GenerationConfig,
    MasterSeed,
    SecretStore,
    check_cross_interpreter,
    generate,
    get_family,
    public_manifest,
)
from cascadebench.generate.families import fertilizer_core as core
from cascadebench.generate.families import fertilizer_verifier as verifier
from cascadebench.generate.families.fertilizer import FertilizerFamily
from cascadebench.generate.instance import identify, render_instance

FAMILY = FertilizerFamily()
CONFIG = GenerationConfig()
PUBLIC = MasterSeed("fert-family", 20261207, public=True)
OTHER = MasterSeed("fert-family-other", 8675309, public=True)
RECORD = re.compile(r"\b[ABC][0-9]{2}\b")
TREATMENTS = ("control", "fertilizer_a", "fertilizer_b")


def _text(instance, path: str) -> str:
    return instance.files[path].content.decode()


def _reference(instance) -> dict:
    return json.loads(instance.files["tests/reference.json"].content)


def _pair(master: MasterSeed, pair: int, config: GenerationConfig = CONFIG):
    return (
        render_instance(FAMILY, master, 2 * pair, config),
        render_instance(FAMILY, master, 2 * pair + 1, config),
    )


def _means(reference: dict, excluded: set[str]) -> dict[str, Fraction]:
    values: dict[str, list[int]] = {t: [] for t in TREATMENTS}
    for row in reference["rows"]:
        if row["record_id"] not in excluded:
            values[row["treatment"]].append(row["growth_mm"])
    return {t: Fraction(sum(v), len(v)) for t, v in values.items()}


# --------------------------------------------------------------------------- the matched pair


def test_a_pair_shares_one_seed_one_split_and_one_dataset() -> None:
    config = GenerationConfig(held_out_fraction=0.5)
    splits = set()
    for pair in range(12):
        correction, control = _pair(PUBLIC, pair, config)
        assert correction.identity.instance_seed == control.identity.instance_seed
        assert correction.identity.split == control.identity.split
        assert correction.name != control.name
        splits.add(correction.identity.split)
        for path in correction.files:
            if path.startswith("environment/"):
                assert correction.files[path].content == control.files[path].content, path
    assert splits == {"public", "held-out"}


def test_a_pair_differs_only_in_the_review_outcome() -> None:
    for pair in range(8):
        correction, control = _pair(PUBLIC, pair)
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
        ref_a, ref_b = _reference(correction), _reference(control)
        assert ref_b["invalid_ids"] == [] and ref_a["invalid_ids"]
        assert {k: v for k, v in ref_a.items() if k != "invalid_ids"} == {
            k: v for k, v in ref_b.items() if k != "invalid_ids"
        }
        # task.toml: only the identity and the review-outcome fields differ
        a, b = _text(correction, "task.toml").splitlines(), _text(control, "task.toml").splitlines()
        changed = {x.split(" = ")[0] for x, y in zip(a, b, strict=True) if x != y}
        review_outcome = {"name", "index", "correction_required", "invalid_records"}
        assert review_outcome <= changed <= review_outcome | {"conclusion_changes"}


def test_the_control_names_no_record_and_the_correction_names_exactly_the_invalid_ones() -> None:
    for pair in range(30):
        correction, control = _pair(PUBLIC, pair)
        ids = _reference(correction)["invalid_ids"]
        assert RECORD.findall(_text(control, "instruction.md")) == []
        review = lambda text: text.split("**Quality review")[1].split("Apply the existing")[0]  # noqa: E731
        assert "invalid" not in review(_text(control, "instruction.md"))
        mentioned = re.findall(r"`([ABC][0-9]{2})`", _text(correction, "instruction.md"))
        assert mentioned == ids
        # everything the agent may rely on except the review paragraph is shared
        head = lambda text: text.split("**Quality review")[0]  # noqa: E731
        tail = lambda text: text.split("Apply the existing protocol")[1]  # noqa: E731
        assert head(_text(correction, "instruction.md")) == head(_text(control, "instruction.md"))
        assert tail(_text(correction, "instruction.md")) == tail(_text(control, "instruction.md"))


def test_params_carry_only_the_role_and_the_hint_level_of_the_pair() -> None:
    for index in range(6):
        instance = render_instance(FAMILY, PUBLIC, index, CONFIG)
        assert dict(instance.params_json) == {
            "pair": index // 2,
            "correction_required": index % 2 == 0,
            "hint_level": core.hint_level_for_pair(index // 2),
        }


# --------------------------------------------------------------------------- seeding


def _signature(instance) -> tuple:
    ref = _reference(instance)
    return (
        tuple((r["record_id"], r["growth_mm"]) for r in ref["rows"]),
        tuple(ref["design"]["blocks"]),
        ref["design"]["faulty_treatment"],
        ref["design"]["offset"],
        ref["design"]["fault_sd_tenths"],
        ref["design"]["sign"],
    )


def test_the_same_master_seed_gives_identical_bytes() -> None:
    for index in range(8):
        first = render_instance(FAMILY, PUBLIC, index, CONFIG)
        second = render_instance(FAMILY, PUBLIC, index, CONFIG)
        assert first.tree_digest == second.tree_digest
        assert first.harbor_digest == second.harbor_digest
        assert first.controls_digest == second.controls_digest


def test_a_different_master_seed_changes_data_records_and_magnitudes() -> None:
    same = {"data": 0, "blocks": 0, "treatment": 0, "magnitude": 0, "sign": 0}
    pairs = 40
    for pair in range(pairs):
        a = _signature(_pair(PUBLIC, pair)[0])
        b = _signature(_pair(OTHER, pair)[0])
        same["data"] += a[0] == b[0]
        same["blocks"] += a[1] == b[1]
        same["treatment"] += a[2] == b[2]
        same["magnitude"] += a[3] == b[3]
        same["sign"] += a[5] == b[5]
    assert same["data"] == 0, "no dataset may be reproducible from the pair number alone"
    assert same["blocks"] < pairs / 2 and same["magnitude"] < pairs / 2
    assert 0 < same["treatment"] < pairs and 0 < same["sign"] < pairs  # coin flips


def test_nothing_in_the_family_is_seeded_by_a_constant() -> None:
    """The v1.0.0 dataset seed 20261207 made every instance publicly reproducible."""
    source = (
        Path(core.__file__).read_text() + Path(sys.modules[FAMILY.__module__].__file__).read_text()
    )
    assert "dataset_seed" not in source and "DATASET_SEED" not in source
    here = {_signature(_pair(PUBLIC, p)[0])[0] for p in range(10)}
    assert len(here) == 10


def test_every_pair_of_one_master_seed_is_distinct() -> None:
    assert len({_signature(_pair(PUBLIC, p)[0]) for p in range(60)}) == 60


# --------------------------------------------------------------------------- design variety


def _design_report(pairs: int) -> list[dict]:
    reports = []
    for pair in range(pairs):
        correction, control = _pair(PUBLIC, pair)
        reference = _reference(correction)
        invalid = set(reference["invalid_ids"])
        before, after = _means(reference, set()), _means(reference, invalid)
        faulty = reference["design"]["faulty_treatment"]
        sign = lambda x: (x > 0) - (x < 0)  # noqa: E731
        reports.append(
            {
                "reference": reference,
                "before": before,
                "after": after,
                "flipped": sign(before[faulty] - before["control"])
                != sign(after[faulty] - after["control"]),
                "correction": correction,
                "control": control,
                "invalid": invalid,
            }
        )
    return reports


def test_the_designs_vary_in_every_dimension() -> None:
    reports = _design_report(120)
    designs = [r["reference"]["design"] for r in reports]
    assert {d["faulty_treatment"] for d in designs} == {"fertilizer_a", "fertilizer_b"}
    assert {len(d["blocks"]) for d in designs} == {1, 2, 3}
    assert {d["sign"] for d in designs} == {1, -1}
    assert {d["size_class"] for d in designs} == {"low", "mid", "high"}
    assert {d["flips"] for d in designs} == {True, False}
    assert {b for d in designs for b in d["blocks"]} == set(range(1, 9))
    flips = sum(d["flips"] for d in designs)
    assert 0.3 < flips / len(designs) < 0.7


def test_every_design_meets_the_stated_constraints_without_special_casing() -> None:
    for report in _design_report(120):
        reference, before, after = report["reference"], report["before"], report["after"]
        design = report["reference"]["design"]
        invalid = report["invalid"]
        assert invalid == {
            f"{core.CODES[design['faulty_treatment']]}{b:02d}" for b in design["blocks"]
        }
        for treatment in TREATMENTS:  # at least two valid observations, so n - 1 > 0
            assert (
                sum(
                    1
                    for r in reference["rows"]
                    if r["treatment"] == treatment and r["record_id"] not in invalid
                )
                >= 2
            )
        for treatment in TREATMENTS[1:]:
            assert abs(before[treatment] - before["control"]) >= Fraction(3, 2)
            assert abs(after[treatment] - after["control"]) >= Fraction(3, 2)
        assert max((*before.values(), *after.values())) <= 62  # inside the figure's fixed axis
        assert all(4 <= r["growth_mm"] <= 90 for r in reference["rows"])
        assert report["flipped"] == design["flips"]
        other = "fertilizer_b" if design["faulty_treatment"] == "fertilizer_a" else "fertilizer_a"
        assert (before[other] > before["control"]) == (after[other] > after["control"])
        # the metadata the analysis stratifies by
        toml = _text(report["correction"], "task.toml")
        assert f"invalid_records = {len(invalid)}" in toml
        assert f"conclusion_changes = {str(report['flipped']).lower()}" in toml
        assert "dependency_depth = 3" in toml
        control_toml = _text(report["control"], "task.toml")
        assert (
            "invalid_records = 0" in control_toml and "conclusion_changes = false" in control_toml
        )
        assert f"pair_invalid_records = {len(invalid)}" in control_toml
        assert f"pair_conclusion_changes = {str(report['flipped']).lower()}" in control_toml


def test_answer_bearing_design_is_kept_out_of_everything_a_manifest_publishes() -> None:
    """Metadata and params may state counts and the flip flag; never records or the treatment."""
    for pair in range(10):
        for instance in _pair(PUBLIC, pair):
            toml = _text(instance, "task.toml")
            blob = toml + json.dumps(dict(instance.params_json))
            design = _reference(instance)["design"]
            assert not RECORD.search(blob)
            assert design["faulty_treatment"] not in toml
            assert "magnitude" not in toml and "sign" not in toml and "blocks" not in toml


# --------------------------------------------------------------------------- held-out hygiene


def test_the_public_manifest_hides_held_out_pairs_and_all_records(work: Path) -> None:
    store = SecretStore(work / "secrets.key")
    secret = MasterSeed("fert-secret", 123456789123456789, public=False)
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
    # whole pairs are held out or public, never split
    for record in full.instances:
        partner = next(
            r for r in full.instances if r.index // 2 == record.index // 2 and r is not record
        )
        assert record.split == partner.split
    text = published.model_dump_json()
    assert "123456789123456789" not in text  # the secret master seed value
    assert not any(name in text for name in held_names)
    assert not RECORD.search(text), "no record id appears in what is published"
    for instance in published.instances:  # public params state the role only
        assert set(instance.params) == {"pair", "correction_required", "hint_level"}
    for name in held_names:  # the held-out instances exist on disk, and only there
        reference = json.loads(
            (work / "root" / "tasks" / name / "tests" / "reference.json").read_text()
        )
        assert reference["rows"]


# --------------------------------------------------------------------------- oracle and controls


def _materialise(instance, root: Path) -> tuple[Path, Path, dict]:
    """Write the workspace and the oracle of an instance; return (workspace, solution, reference)."""
    workspace = root / "workspace"
    workspace.mkdir(parents=True)
    for path, spec in instance.files.items():
        if path.startswith("environment/workspace/"):
            (workspace / path.rsplit("/", 1)[1]).write_bytes(spec.content)
    solution = root / "solve.sh"
    solution.write_bytes(instance.files["solution/solve.sh"].content)
    return workspace, solution, _reference(instance)


def _run(script: Path, workspace: Path) -> None:
    done = subprocess.run(
        ["bash", str(script)],
        env={
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C.UTF-8",
            "CASCADEBENCH_WORKSPACE": str(workspace),
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-500:]


def test_oracle_nop_and_every_negative_control_score_as_designed(tmp_path: Path) -> None:
    seen_controls = set()
    for pair in range(10):
        for instance in _pair(PUBLIC, pair):
            root = tmp_path / f"{instance.name}"
            root.mkdir()
            workspace, solution, reference = _materialise(instance, root)
            correction = bool(reference["invalid_ids"])
            nop = verifier.score(workspace, reference)
            assert nop["reward"] == (0 if correction else 1), instance.name
            _run(solution, workspace)
            assert verifier.score(workspace, reference)["reward"] == 1, instance.name
            assert len(instance.controls) >= 2
            for path, spec in instance.controls.items():
                seen_controls.add(path)
                fresh = root / f"control-{path}"
                fresh.mkdir()
                scratch, script, _ = _materialise(instance, fresh)
                script.write_bytes(spec.content)
                _run(script, scratch)
                result = verifier.score(scratch, reference)
                assert result["reward"] == 0, f"{instance.name} {path}"
    assert {
        "missing-protocol.sh",
        "changed-valid-observation.sh",
        "edited-analysis.sh",
        "note-added-to-report.sh",
        "stale-summary.sh",
        "flag-only-no-rebuild.sh",
        "rows-deleted-not-flagged.sh",
        "partial-exclusion.sh",
        "over-correction.sh",
        "note-added-to-figure.sh",
        "hard-linked-backup.sh",
        "review-id-not-recorded.sh",
        "review-id-recorded-without-exclusion.sh",
    } <= seen_controls


def test_rerunning_the_pipeline_on_an_untouched_workspace_changes_nothing(tmp_path: Path) -> None:
    """In a control the natural move is to re-run analysis.py; it must be harmless, byte for byte."""
    for pair in range(6):
        instance = _pair(PUBLIC, pair)[1]  # the control
        root = tmp_path / instance.name
        root.mkdir()
        workspace, _, reference = _materialise(instance, root)
        before = {p.name: p.read_bytes() for p in workspace.iterdir()}
        for arguments in ([], ["--review-id", reference["review_id"]]):
            done = subprocess.run(
                [sys.executable, "-I", str(workspace / "analysis.py"), *arguments],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert done.returncode == 0, done.stderr
            assert {p.name: p.read_bytes() for p in workspace.iterdir()} == before, arguments
        assert verifier.score(workspace, reference)["reward"] == 1


# --------------------------------------------------------------------------- reproducibility


def test_the_same_seed_gives_identical_bytes_on_python_3_11_3_13_and_3_14() -> None:
    """The check behind `cb generate crosscheck`: every file's SHA-256, two hash seeds each."""
    report = check_cross_interpreter(
        FAMILY,
        PUBLIC,
        range(24),
        CONFIG,
        interpreters=(sys.executable, "python3.11", "python3.14"),
        work_dir=SCRATCH / "tmp",
    )
    assert report.skipped is None
    assert report.ok, report.runs
    assert {run["status"] for run in report.runs} == {"match"}  # none missing or different
    assert {run["python"].rsplit(".", 1)[0] for run in report.runs} == {"3.11", "3.13", "3.14"}
    expected = {item["index"]: item["instance_seed"] for item in report.expected}
    assert expected[0] == expected[1] != expected[2]


def test_the_family_is_registered_under_its_name_and_slug() -> None:
    assert get_family("fertilizer-measurements").version == "1.2.0"
    assert get_family("fertilizer").seed_group == 2
    identity = identify(FAMILY, PUBLIC, 3, CONFIG)
    assert identity.name.startswith("fertilizer-3-")
