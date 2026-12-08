"""Review (rev3) of the ``seed_group`` hook, held-out soundness and determinism of the family.

All tests pass: they state properties that were attacked and held, so that a later change to the
framework that breaks one of them is noticed.  The attacks that found something are in the other
``test_review_env_*`` files.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from test_review_env_support import REPO_ROOT, Instance

from cascadebench.generate import (
    GenerationConfig,
    MasterSeed,
    SecretStore,
    generate,
    get_family,
    load_manifest,
    verify_manifest,
)
from cascadebench.generate._pure import instance_seed
from cascadebench.generate.instance import identify
from cascadebench.generate.manifest import public_manifest

SCRATCH = REPO_ROOT / ".scratch" / "rev3" / "pytest"


@pytest.fixture
def work() -> Path:
    path = SCRATCH / f"framework-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def family():
    return get_family("fertilizer-measurements")


@pytest.mark.parametrize("fraction", [0.1, 0.5, 0.9])
def test_a_pair_is_never_split_between_public_and_held_out(fraction) -> None:
    config = GenerationConfig(held_out_fraction=fraction)
    for master in (MasterSeed("a", 1), MasterSeed("b", 2**100 + 7), MasterSeed("c", 20261209)):
        for pair in range(150):
            first = identify(family(), master, 2 * pair, config)
            second = identify(family(), master, 2 * pair + 1, config)
            assert first.split == second.split
            assert first.instance_seed == second.instance_seed
            assert first.name.rsplit("-", 1)[1] == second.name.rsplit("-", 1)[1]
            assert first.name != second.name  # the names differ by their index


def test_neighbouring_pairs_get_unrelated_seeds_and_the_default_group_is_unchanged() -> None:
    seeds = {instance_seed(5, "fertilizer-measurements", "1.1.0", index, 2) for index in range(400)}
    assert len(seeds) == 200  # exactly one seed per pair
    assert instance_seed(5, "fertilizer-measurements", "1.1.0", 3, 2) == instance_seed(
        5, "fertilizer-measurements", "1.1.0", 2, 2
    )
    assert instance_seed(5, "x", "1.0.0", 3) != instance_seed(5, "x", "1.0.0", 2)


def test_a_lone_member_or_a_gap_still_shares_the_dataset_of_its_pair() -> None:
    """Odd counts and gaps: index 1 alone, indices 3 and 5 without their partners."""
    for control, correction in ((1, 0), (3, 2), (5, 4)):
        assert Instance(control).workspace == Instance(correction).workspace
        assert Instance(control).reference["rows"] == Instance(correction).reference["rows"]
        assert Instance(control).reference["invalid_ids"] == []
        assert Instance(correction).reference["invalid_ids"]


def test_generating_odd_counts_and_gaps_writes_a_valid_manifest(work) -> None:
    root = work / "gaps"
    generate(family(), MasterSeed("gaps", 20261209, public=True), [1, 2, 3, 6], root)
    manifest = load_manifest(root / "manifest.json")
    assert [record.index for record in manifest.instances] == [1, 2, 3, 6]
    report = verify_manifest(manifest, out_root=root)
    assert report.ok, report.summary()
    # a second run over a superset changes no existing instance and moves none between splits
    generate(family(), MasterSeed("gaps", 20261209, public=True), range(8), root)
    again = {record.index: record for record in load_manifest(root / "manifest.json").instances}
    for record in manifest.instances:
        assert again[record.index].tree_digest == record.tree_digest
        assert again[record.index].split == record.split


def test_different_master_seeds_give_different_datasets_and_designs() -> None:
    first = [json.dumps(Instance(2 * k, 20261209).reference["rows"]) for k in range(60)]
    second = [json.dumps(Instance(2 * k, 555).reference["rows"]) for k in range(60)]
    assert len(set(first)) == 60 and len(set(second)) == 60 and not set(first) & set(second)
    designs = {
        (d["faulty_treatment"], tuple(d["blocks"]), d["magnitude"], d["sign"])
        for d in (Instance(2 * k, 20261209).reference["design"] for k in range(60))
    }
    assert len(designs) > 40


def test_the_public_manifest_of_a_pool_with_held_out_pairs_reveals_no_member(work) -> None:
    root = work / "pool"
    secret = MasterSeed.new("heldout-rev3")
    store = SecretStore(work / "pool-secrets.key")
    generate(
        family(), secret, range(40), root, GenerationConfig(held_out_fraction=0.5), secrets=store
    )
    manifest = load_manifest(root / "manifest.json")
    held = [record for record in manifest.instances if record.split == "held-out"]
    assert held and len(held) % 2 == 0  # whole pairs
    public = public_manifest(manifest)
    text = public.model_dump_json()
    for record in held:
        assert record.name not in text
        assert record.tree_digest not in text
        assert record.harbor_digest not in text
        assert record.instance_seed not in text
    assert str(secret.value) not in text
    assert public.held_out.count == len(held)
    assert {record.index for record in public.instances} == {
        record.index for record in manifest.instances if record.split == "public"
    }
    assert not any(record.params.get("pair") is None for record in public.instances)
    # with the store the full manifest verifies, including the seed derivation; without it the
    # derivation is a warning, never a silent pass
    assert verify_manifest(manifest, secrets=store, out_root=root).ok
    report = verify_manifest(manifest, out_root=root)
    assert report.warnings


@pytest.mark.parametrize(
    "variant",
    [
        {"TZ": "Pacific/Kiritimati"},
        {"LC_ALL": "C", "LANG": "C"},
        {"PYTHONHASHSEED": "987654321"},
        {"UMASK": "077"},
    ],
    ids=["timezone", "locale", "hashseed", "umask"],
)
def test_generation_is_the_same_under_another_timezone_locale_hash_seed_or_umask(
    variant, work
) -> None:
    out = work / "again"
    reference = work / "reference"
    generate(family(), MasterSeed("det", 20261209, public=True), range(4), reference)
    env = {**os.environ, **{k: v for k, v in variant.items() if k != "UMASK"}}
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    script = (
        "import os, sys\n"
        f"os.umask(0o{variant.get('UMASK', '022')})\n"
        "from cascadebench.generate import MasterSeed, generate, get_family\n"
        f"generate(get_family('fertilizer-measurements'), MasterSeed('det', 20261209, public=True), range(4), {str(out)!r})\n"
    )
    subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        check=True,
        capture_output=True,
        timeout=300,
        cwd=work,
    )
    first = load_manifest(reference / "manifest.json")
    second = load_manifest(out / "manifest.json")
    assert first.digest == second.digest
    for name in sorted(p.name for p in (reference / "tasks").iterdir()):
        assert (
            subprocess.run(
                ["diff", "-r", str(reference / "tasks" / name), str(out / "tasks" / name)],
                capture_output=True,
            ).returncode
            == 0
        )
