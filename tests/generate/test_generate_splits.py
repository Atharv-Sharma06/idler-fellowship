"""Splits, held-out commitments and the secret store."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from gen_helpers import REPO_ROOT, MiniFamily
from hypothesis import given, settings
from hypothesis import strategies as st

from cascadebench.generate import (
    GenerationConfig,
    GenerationError,
    MasterSeed,
    SecretStore,
    generate,
    git_ignored,
    held_out_commitment,
    is_held_out,
    save_manifest,
    seed_fingerprint,
    verify_held_out_commitment,
    verify_held_out_reveal,
)
from cascadebench.generate.writer import OutputRoot

PROFILE = settings.get_profile("cascadebench-generate")


@settings(PROFILE, max_examples=200)
@given(
    st.integers(min_value=0, max_value=2**64 - 1),
    st.floats(min_value=0.0, max_value=0.999),
    st.floats(min_value=0.0, max_value=0.999),
)
def test_split_is_deterministic_and_monotone_in_the_fraction(
    seed: int, low: float, high: float
) -> None:
    low, high = min(low, high), max(low, high)
    assert is_held_out(seed, low) == is_held_out(seed, low)
    if is_held_out(seed, low):
        assert is_held_out(seed, high)
    assert not is_held_out(seed, 0.0)


def test_split_fraction_is_roughly_honoured() -> None:
    held = sum(is_held_out(seed * 7919 + 1, 0.2) for seed in range(5000))
    assert 900 < held < 1100  # binomial(5000, 0.2): mean 1000, sd 28


def test_growing_the_pool_never_moves_an_instance_between_splits(work: Path) -> None:
    store = SecretStore(work / "secrets.key")
    seed = MasterSeed("pool", 99, public=False)
    config = GenerationConfig(held_out_fraction=0.3)
    small = generate(MiniFamily(), seed, range(10), work, config, secrets=store).manifest
    large = generate(MiniFamily(), seed, range(30), work, config, secrets=store).manifest
    small_splits = {r.name: r.split for r in small.instances}
    large_splits = {r.name: r.split for r in large.instances}
    assert small_splits.items() <= large_splits.items()
    assert large.held_out.count >= small.held_out.count
    if large.held_out.count > small.held_out.count:
        assert large.held_out.commitment != small.held_out.commitment


def test_commitment_verifies_only_with_the_right_salt_and_set(work: Path) -> None:
    store = SecretStore(work / "secrets.key")
    seed = MasterSeed("pool", 5, public=False)
    config = GenerationConfig(held_out_fraction=0.5)
    manifest = generate(MiniFamily(), seed, range(16), work, config, secrets=store).manifest
    held = [r for r in manifest.instances if r.split == "held-out"]
    digests = [r.tree_digest for r in held]
    salt = store.salt(create=False)
    assert salt is not None and held
    commitment = manifest.held_out.commitment
    assert commitment == held_out_commitment(digests, salt)
    assert verify_held_out_commitment(commitment, list(reversed(digests)), salt)
    assert not verify_held_out_commitment(commitment, digests, "0" * 64)
    assert not verify_held_out_commitment(commitment, digests[1:], salt)
    public_digest = next(r.tree_digest for r in manifest.instances if r.split == "public")
    assert not verify_held_out_commitment(commitment, [*digests, public_digest], salt)
    root = OutputRoot(work)
    assert verify_held_out_reveal(commitment, [root.task_dir(r.name) for r in held], salt)
    (root.task_dir(held[0].name) / "instruction.md").write_bytes(b"altered\n")
    assert not verify_held_out_reveal(commitment, [root.task_dir(r.name) for r in held], salt)


def test_held_out_split_needs_a_secret_store(work: Path) -> None:
    with pytest.raises(GenerationError, match="SecretStore"):
        generate(MiniFamily(), MasterSeed("p", 1, public=True), [0], work,
                 GenerationConfig(held_out_fraction=0.5))  # fmt: skip
    with pytest.raises(GenerationError, match="secret"):
        generate(MiniFamily(), MasterSeed("p", 1, public=False), [0], work)


def test_secret_store_is_private(work: Path) -> None:
    with pytest.raises(GenerationError, match=r"\.key"):
        SecretStore(work / "secrets.json")
    store = SecretStore(work / "secrets.key")
    salt = store.salt()
    assert salt == store.salt() and len(salt or "") == 64
    store.put_master_seed("a", 2**100 + 3)
    assert store.master_seed("a") == 2**100 + 3
    store.put_master_seed("a", 2**100 + 3)  # idempotent
    with pytest.raises(GenerationError):
        store.put_master_seed("a", 4)
    assert stat.S_IMODE((work / "secrets.key").stat().st_mode) == 0o600


def test_git_ignore_check_and_refusal() -> None:
    assert git_ignored(REPO_ROOT / ".scratch" / "gen" / "anything.json") is True
    assert git_ignored(REPO_ROOT / "generated" / "set" / "manifest.json") is True
    assert git_ignored(REPO_ROOT / "src" / "cascadebench" / "x.key") is True
    if git_ignored(REPO_ROOT / "src" / "cascadebench" / "x.json") is not False:
        pytest.skip("git cannot tell here")
    assert git_ignored(REPO_ROOT / "src" / "cascadebench" / "x.json") is False


def test_full_manifest_with_held_out_instances_is_not_written_where_git_would_track_it(
    work: Path,
) -> None:
    store = SecretStore(work / "secrets.key")
    manifest = generate(
        MiniFamily(), MasterSeed("pool", 5, public=False), range(8), work,
        GenerationConfig(held_out_fraction=0.5), secrets=store,
    ).manifest  # fmt: skip
    assert manifest.held_out.count
    target = REPO_ROOT / "tests" / "generate" / "must-not-be-written.json"
    if git_ignored(target) is not False:
        pytest.skip("git cannot tell here")
    with pytest.raises(GenerationError, match="git does not ignore"):
        save_manifest(manifest, target)
    assert not target.exists()


def test_a_public_master_seed_cannot_have_a_held_out_split(work: Path) -> None:
    """Engine review E10: a public master seed is recorded in the manifest and the family code is
    public, so anyone can regenerate every instance of its 'held-out' split with the answers.
    ``generate`` refuses the combination and writes nothing; a public seed without a split, and a
    secret seed with one, stay allowed."""
    store = SecretStore(work / "secrets.key")
    out = work / "public-held-out"
    with pytest.raises(GenerationError, match=r"is public, so its held-out split"):
        generate(
            MiniFamily(), MasterSeed("pub", 7, public=True), range(6), out,
            GenerationConfig(held_out_fraction=0.5), secrets=store,
        )  # fmt: skip
    assert not out.exists() or not any(out.iterdir())
    generate(MiniFamily(), MasterSeed("pub", 7, public=True), range(2), work / "public-ok")
    generate(
        MiniFamily(), MasterSeed("sec", 8, public=False), range(6), work / "secret-ok",
        GenerationConfig(held_out_fraction=0.5), secrets=store,
    )  # fmt: skip


def test_secret_seed_fingerprints_are_salted() -> None:
    assert seed_fingerprint("s", 1, "") != seed_fingerprint("s", 1, "a" * 64)
    assert seed_fingerprint("s", 1, "") != seed_fingerprint("t", 1, "")
