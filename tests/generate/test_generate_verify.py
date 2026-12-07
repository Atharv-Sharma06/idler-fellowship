"""verify_manifest, the cross-interpreter check and the validation hook."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
from gen_helpers import SCRATCH, ChangedMiniFamily, MiniFamily, MiniFamilyV2

from cascadebench.generate import (
    GenerationConfig,
    MasterSeed,
    SecretStore,
    check_cross_interpreter,
    generate,
    load_manifest,
    run_static_gates,
    verify_manifest,
)
from cascadebench.generate.families.example_toy import ExampleToyFamily
from cascadebench.generate.writer import OutputRoot

SEED = MasterSeed("verify", 31337, public=True)


def _verify(manifest, **kwargs):
    kwargs.setdefault("scratch_dir", SCRATCH / "tmp")
    return verify_manifest(manifest, **kwargs)


def test_a_fresh_manifest_verifies_completely(work: Path, family: ExampleToyFamily) -> None:
    manifest = generate(family, SEED, range(3), work).manifest
    report = _verify(load_manifest(work / "manifest.json"), out_root=work)
    assert report.ok, report.summary()
    assert report.harbor_packager_used
    assert len(report.instances) == 3
    for item in report.instances:
        assert {"seed derivation", "tree digest (regenerated in scratch)",
                "Harbor digest (Harbor's Packager)", "negative controls",
                "task on disk"} <= set(item.checked)  # fmt: skip
    assert report.manifest_digest == manifest.digest


def test_on_disk_tampering_is_reported(work: Path) -> None:
    manifest = generate(MiniFamily(), SEED, range(2), work).manifest
    task = OutputRoot(work).task_dir(manifest.instances[0].name)
    (task / "tests" / "test.sh").write_bytes(b"#!/bin/bash\necho 1 > /logs/verifier/reward.txt\n")
    shutil.rmtree(OutputRoot(work).controls_dir(manifest.instances[1].name))
    report = _verify(manifest, out_root=work, families={"test-mini": MiniFamily()})
    assert not report.ok
    problems = {item.name: item.problems for item in report.instances}
    assert any("differs from the manifest" in p for p in problems[manifest.instances[0].name])
    assert any("controls" in p for p in problems[manifest.instances[1].name])


def test_a_tampered_manifest_object_is_reported(work: Path) -> None:
    manifest = generate(MiniFamily(), SEED, range(1), work).manifest
    forged = manifest.model_copy(
        update={"instances": (manifest.instances[0].model_copy(update={"tree_digest": "a" * 64}),)}
    )
    report = _verify(forged, families={"test-mini": MiniFamily()})
    assert any("tampered" in p for p in report.problems)
    assert not report.instances[0].ok


def test_a_forgotten_version_bump_is_caught(work: Path) -> None:
    manifest = generate(MiniFamily(), SEED, range(2), work).manifest
    report = _verify(manifest, families={"test-mini": ChangedMiniFamily()})
    assert not report.ok
    assert all("tree digest" in " ".join(item.problems) for item in report.instances)


def test_an_unavailable_family_version_is_reported(work: Path) -> None:
    manifest = generate(MiniFamily(), SEED, range(1), work).manifest
    report = _verify(manifest, families={"test-mini": MiniFamilyV2()})
    assert not report.ok
    assert any("version 2.0.0" in p for p in report.problems)


def test_secret_seeds_verify_with_the_store_and_degrade_without(work: Path) -> None:
    store = SecretStore(work / "secrets.key")
    seed = MasterSeed("hidden", 2**90 + 17, public=False)
    config = GenerationConfig(held_out_fraction=0.4)
    manifest = generate(MiniFamily(), seed, range(10), work, config, secrets=store).manifest
    families = {"test-mini": MiniFamily()}
    with_store = _verify(manifest, secrets=store, families=families)
    assert with_store.ok and not with_store.warnings, with_store.summary()
    assert all("seed derivation" in item.checked for item in with_store.instances)
    without = _verify(manifest, families=families)
    assert without.ok
    assert any("secret and not available" in w for w in without.warnings)
    assert any("commitment not checked" in w for w in without.warnings)
    assert all("seed derivation" not in item.checked for item in without.instances)
    wrong = SecretStore(work / "other.key")
    wrong.salt()
    wrong.put_master_seed("hidden", 5)
    report = _verify(manifest, secrets=wrong, families=families)
    assert not report.ok
    assert any("different seed" in p for p in report.problems)


def test_family_code_edits_without_output_changes_are_only_warnings(work: Path) -> None:
    manifest = generate(MiniFamily(), SEED, range(1), work).manifest
    edited = manifest.with_changes(
        instances=[manifest.instances[0].model_copy(update={"generator_code_hash": "b" * 64})]
    )
    report = _verify(edited, families={"test-mini": MiniFamily()})
    assert report.ok
    assert any("source files changed" in w for w in report.instances[0].warnings)


@pytest.mark.slow
def test_cross_interpreter_determinism(family: ExampleToyFamily, seed: MasterSeed) -> None:
    # A fresh process of the project interpreter too: "generate twice in separate
    # processes" (rigor gate T17), under two hash seeds each.
    report = check_cross_interpreter(
        family,
        seed,
        range(6),
        GenerationConfig(held_out_fraction=0.5),
        interpreters=("python3.11", "python3.14", sys.executable),
        work_dir=SCRATCH / "tmp",
    )
    assert report.skipped is None
    assert report.ok, report.runs
    in_process = report.runs[0]
    assert in_process["status"] == "match"
    present = [run for run in report.runs[1:] if run["status"] != "missing"]
    assert {run["status"] for run in present} == {"match"}
    versions = {run["python"] for run in present}
    assert any(v.startswith("3.13") for v in versions)
    if not any(v.startswith(("3.11", "3.14")) for v in versions):
        pytest.skip("neither python3.11 nor python3.14 is installed")
    assert len({run["hash_seed"] for run in present}) >= 2


def test_cross_interpreter_check_needs_a_pure_core() -> None:
    report = check_cross_interpreter(MiniFamily(), SEED, [0])
    assert report.skipped and "pure_module" in report.skipped


def test_static_validation_hook(work: Path, family: ExampleToyFamily, seed: MasterSeed) -> None:
    result = generate(family, seed, [0], work)
    hook = run_static_gates(
        result.outcomes[0].task_dir, controls_dir=work / "controls", work_dir=work / "validation"
    )
    if not hook.available:
        pytest.skip(f"cascadebench.validation not usable: {hook.reason}")
    assert hook.gates
    statuses = {gate_id: status for gate_id, status, _ in hook.gates}
    # The gates this framework is responsible for (separate verifier, timeouts, limits,
    # pinned image, canary, .gitignore, build context) must pass where they exist.
    for gate_id in ("T01b", "T01c", "T06a", "T08a", "T09a", "T09b", "T15a", "T15c", "T16a"):
        if gate_id in statuses:
            assert statuses[gate_id] == "pass", (gate_id, hook.gates)
