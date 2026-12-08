"""Manifest: canonical round trip, tamper detection, views, merging, used flags."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from gen_helpers import MiniFamily, MiniFamilyV2

from cascadebench.generate import (
    CanaryPolicy,
    GenerationConfig,
    Manifest,
    ManifestError,
    MasterSeed,
    SecretStore,
    generate,
    load_manifest,
    mark_used,
    public_manifest,
    save_manifest,
)
from cascadebench.generate.manifest import manifest_bytes, manifest_digest, parse_manifest
from cascadebench.hashing import canonical_json

SEED = MasterSeed("manifest", 777, public=True)


def _generate(root: Path, indices: range = range(3), **kwargs) -> Manifest:
    return generate(MiniFamily(), SEED, indices, root, **kwargs).manifest


def test_manifest_file_is_canonical_and_round_trips(work: Path) -> None:
    manifest = _generate(work)
    path = work / "manifest.json"
    data = path.read_bytes()
    assert data == manifest_bytes(manifest)
    assert data == canonical_json(json.loads(data)) + b"\n"
    loaded = load_manifest(path)
    assert loaded == manifest
    assert manifest_digest(loaded.body()) == loaded.digest
    copy = work / "copy.json"
    save_manifest(loaded, copy)
    assert copy.read_bytes() == data


def test_manifest_records_what_the_spec_asks_for(work: Path) -> None:
    manifest = _generate(work)
    record = manifest.instances[0]
    assert record.family == "test-mini" and record.family_version == "1.0.0"
    assert record.master_seed == "manifest" and manifest.master_seeds["manifest"].value == "777"
    assert record.params.keys() == {"value"}
    assert int(record.instance_seed) > 0
    assert len(record.tree_digest) == 64 and record.harbor_digest.startswith("sha256:")
    assert record.controls.keys() == {"wrong.sh"} and record.controls_digest
    assert len(record.generator_code_hash) == 64 and record.framework_version == "1.1.0"
    assert manifest.framework_code_hash and manifest.view == "full"
    assert [r.index for r in manifest.instances] != [] and not record.used


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d["instances"][0]["params"].update({"value": -1}),
        lambda d: d["instances"][0].update({"tree_digest": "0" * 64}),
        lambda d: d["instances"].pop(),
        lambda d: d.update({"digest": "f" * 64}),
        lambda d: d["config"].update({"org": "someone-else"}),
        lambda d: d["instances"][0].update({"used": True}),
    ],
)
def test_tampering_is_detected(work: Path, edit) -> None:
    _generate(work)
    path = work / "manifest.json"
    data = json.loads(path.read_text())
    edit(data)
    path.write_text(json.dumps(data, indent=2))
    with pytest.raises(ManifestError):
        load_manifest(path)


def test_unknown_fields_and_wrong_format_are_rejected(work: Path) -> None:
    _generate(work)
    data = json.loads((work / "manifest.json").read_text())
    extra = dict(data, extra="x")
    with pytest.raises(ManifestError):
        parse_manifest(extra)
    with pytest.raises(ManifestError):
        parse_manifest(dict(data, format="something/2"))


def test_pretty_printed_manifest_still_verifies(work: Path) -> None:
    manifest = _generate(work)
    path = work / "manifest.json"
    path.write_text(json.dumps(json.loads(path.read_text()), indent=4, sort_keys=False))
    assert load_manifest(path) == manifest


def test_generation_is_idempotent_and_extends(work: Path) -> None:
    first = _generate(work)
    stamp = (work / "manifest.json").stat().st_mtime_ns
    again = _generate(work)
    assert again.digest == first.digest
    assert (work / "manifest.json").stat().st_mtime_ns == stamp  # not rewritten
    more = _generate(work, range(5))
    assert len(more.instances) == 5
    assert {r.name: r for r in first.instances}.items() <= {
        r.name: r for r in more.instances
    }.items()


def test_two_family_versions_share_a_root(work: Path) -> None:
    _generate(work)
    both = generate(MiniFamilyV2(), SEED, range(2), work).manifest
    assert {r.family_version for r in both.instances} == {"1.0.0", "2.0.0"}
    assert len({r.name for r in both.instances}) == 5


def test_config_must_match_the_root(work: Path) -> None:
    _generate(work)
    with pytest.raises(ManifestError, match="different config"):
        _generate(work, config=GenerationConfig(canary=None))
    with pytest.raises(ManifestError, match="different config"):
        _generate(work, config=GenerationConfig(canary=CanaryPolicy(text="other canary text")))


def test_a_seed_name_cannot_be_reused_for_another_value(work: Path) -> None:
    _generate(work)
    with pytest.raises(ManifestError, match="different seed"):
        generate(MiniFamily(), MasterSeed("manifest", 778, public=True), [0], work)


def test_mark_used_sets_the_flag_in_the_manifest(work: Path) -> None:
    manifest = _generate(work)
    name = manifest.instances[1].name
    mark_used(work, name, note="first pilot")
    updated = load_manifest(work / "manifest.json")
    assert updated.record(name).used
    assert sum(r.used for r in updated.instances) == 1
    marker = json.loads((work / "used" / f"{name}.json").read_text())
    assert marker["tree_digest"] == updated.record(name).tree_digest
    assert marker["note"] == "first pilot"
    # Regenerating keeps the flag.
    assert _generate(work).record(name).used


def test_public_view_hides_held_out_instances_and_secret_seeds(work: Path) -> None:
    store = SecretStore(work / "secrets.key")
    secret = MasterSeed("private-pool", 123456789, public=False)
    config = GenerationConfig(held_out_fraction=0.5)
    full = generate(MiniFamily(), secret, range(24), work, config, secrets=store).manifest
    held = [r for r in full.instances if r.split == "held-out"]
    assert held and len(held) < 24
    assert full.held_out.count == len(held) and full.held_out.commitment
    assert full.master_seeds["private-pool"].value is None
    text = (work / "manifest.json").read_text()
    assert "123456789" not in text
    public = public_manifest(full)
    assert public.view == "public"
    assert [r.split for r in public.instances] == ["public"] * (24 - len(held))
    assert public.held_out == full.held_out
    out = work / "manifest.public.json"
    save_manifest(public, out)
    assert load_manifest(out) == public
    assert not any(r.name in out.read_text() for r in held)
