"""Generate instances of a family into an output root and record them in its manifest."""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from cascadebench.generate import _pure
from cascadebench.generate.family import (
    TaskFamily,
    family_code_hash,
    framework_code_hash,
    validate_family,
)
from cascadebench.generate.instance import (
    GenerationConfig,
    MasterSeed,
    RenderedInstance,
    render_instance,
)
from cascadebench.generate.manifest import (
    HeldOutRecord,
    InstanceRecord,
    Manifest,
    ManifestError,
    MasterSeedRecord,
    load_manifest,
    save_manifest,
)
from cascadebench.generate.splits import SecretStore, held_out_commitment, seed_fingerprint
from cascadebench.generate.writer import OutputRoot, WriteOutcome, _manifest_used, _write_locked

__all__ = ["GenerationResult", "generate", "instance_record", "master_seed_record"]


@dataclass(frozen=True)
class GenerationResult:
    """What :func:`generate` did.

    Attributes:
        manifest: The root's manifest after the run (full view).
        outcomes: One :class:`WriteOutcome` per requested index, in index order.
        root: The output root.
    """

    manifest: Manifest
    outcomes: tuple[WriteOutcome, ...]
    root: OutputRoot

    @property
    def task_dirs(self) -> list[Path]:
        return [outcome.task_dir for outcome in self.outcomes]


def master_seed_record(seed: MasterSeed, secrets: SecretStore | None) -> MasterSeedRecord:
    """The manifest's reference to ``seed``: value and unsalted fingerprint if public."""
    if seed.public:
        return MasterSeedRecord(
            public=True,
            value=str(seed.value),
            fingerprint=seed_fingerprint(seed.name, seed.value, ""),
        )
    if secrets is None:
        raise _pure.GenerationError(
            f"master seed {seed.name!r} is secret; pass a SecretStore so that it can be kept"
            " (or make it public, which makes a held-out split pointless)"
        )
    salt = secrets.salt(create=True)
    assert salt is not None
    return MasterSeedRecord(
        public=False, value=None, fingerprint=seed_fingerprint(seed.name, seed.value, salt)
    )


def instance_record(
    rendered: RenderedInstance, *, code_hash: str, used: bool = False
) -> InstanceRecord:
    """The manifest record of a rendered instance."""
    identity = rendered.identity
    return InstanceRecord(
        name=identity.name,
        family=identity.family,
        family_version=identity.family_version,
        master_seed=identity.master_seed,
        index=identity.index,
        params=dict(rendered.params_json),
        instance_seed=str(identity.instance_seed),
        split=identity.split,  # type: ignore[arg-type]
        tree_digest=rendered.tree_digest,
        harbor_digest=rendered.harbor_digest,
        controls={name: _pure._sha256(spec.content) for name, spec in rendered.controls.items()},
        controls_digest=rendered.controls_digest,
        generator_code_hash=code_hash,
        framework_version=_pure.FRAMEWORK_VERSION,
        used=used,
    )


def _same_identity(a: InstanceRecord, b: InstanceRecord) -> bool:
    keys = ("family", "family_version", "master_seed", "index", "instance_seed")
    return all(getattr(a, key) == getattr(b, key) for key in keys)


def _same_output(a: InstanceRecord, b: InstanceRecord) -> bool:
    keys = ("params", "split", "tree_digest", "harbor_digest", "controls", "controls_digest")
    return _same_identity(a, b) and all(getattr(a, key) == getattr(b, key) for key in keys)


def generate(
    family: TaskFamily,
    master_seed: MasterSeed,
    indices: Iterable[int],
    out_root: str | os.PathLike[str],
    config: GenerationConfig | None = None,
    *,
    secrets: SecretStore | None = None,
    regenerate: bool = False,
    guard: bool = True,
) -> GenerationResult:
    """Render, write and record instances ``indices`` of ``family``.

    Every instance is rendered in memory first (under the purity guard), so a
    family error writes nothing.  Then, holding the root's lock, each instance
    is written atomically (see :mod:`cascadebench.generate.writer` for the
    immutability rules) and the manifest is updated and saved atomically.

    Args:
        family: The family.
        master_seed: The master seed.  A secret seed is stored in ``secrets``.
        indices: Instance indices (duplicates are ignored).
        out_root: The output root, e.g. ``settings.paths.generated_tasks / "<set>"``.
        config: Organisation, canary and held-out fraction; must equal the
            config already recorded in the root's manifest, if any.
        secrets: Where secret master seeds and the commitment salt live; needed
            for a secret master seed or a held-out fraction above 0.
        regenerate: Replace instances whose content differs (never used ones).
        guard: Render under the purity guard.

    Raises:
        GenerationError and subclasses: for any rule violation; see the writer
            for conflicts and used instances.
    """
    config = config if config is not None else GenerationConfig()
    validate_family(family)
    wanted = sorted(set(indices))
    for index in wanted:
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise _pure.GenerationError(f"indices must be non-negative ints, got {index!r}")
    if config.held_out_fraction > 0 and master_seed.public:
        raise _pure.GenerationError(
            f"master seed {master_seed.name!r} is public, so its held-out split (fraction"
            f" {config.held_out_fraction}) would not be held out: the manifest records the value and"
            " the family code is public, so anyone can regenerate every instance with its answer."
            " Use a secret master seed (MasterSeed.new(name)) with a SecretStore, or a held-out"
            " fraction of 0"
        )
    if config.held_out_fraction > 0 and secrets is None:
        raise _pure.GenerationError("a held-out split needs a SecretStore for its commitment salt")
    seed_record = master_seed_record(master_seed, secrets)
    if not master_seed.public:
        assert secrets is not None
        secrets.put_master_seed(master_seed.name, master_seed.value)
    rendered = [render_instance(family, master_seed, i, config, guard=guard) for i in wanted]
    code_hash = family_code_hash(family)
    root = OutputRoot(Path(out_root))
    with root.locked():
        existing = load_manifest(root.manifest_path) if root.manifest_path.exists() else None
        records: dict[str, InstanceRecord] = {}
        seeds: dict[str, MasterSeedRecord] = {}
        if existing is not None:
            if existing.view != "full":
                raise ManifestError(f"{root.manifest_path} is a public view; cannot extend it")
            if existing.config != config:
                raise ManifestError(
                    f"{root.manifest_path} was generated with a different config"
                    f" ({existing.config!r}); use another output root"
                )
            records = {record.name: record for record in existing.instances}
            seeds = dict(existing.master_seeds)
        if master_seed.name in seeds and seeds[master_seed.name] != seed_record:
            raise ManifestError(
                f"master seed name {master_seed.name!r} already refers to a different seed here"
            )
        seeds[master_seed.name] = seed_record
        new_records = [instance_record(r, code_hash=code_hash) for r in rendered]
        for record in new_records:
            old = records.get(record.name)
            if old is not None and not _same_identity(old, record):
                raise ManifestError(
                    f"instance name {record.name} already belongs to a different instance"
                    f" ({old.family} {old.family_version} {old.master_seed} #{old.index})"
                )
        manifest_used = _manifest_used(root)
        outcomes = tuple(
            _write_locked(root, r, regenerate=regenerate, manifest_used=manifest_used)
            for r in rendered
        )
        for record in new_records:
            old = records.get(record.name)
            used = (old is not None and old.used) or root.used_marker(record.name).exists()
            if old is not None and _same_output(old, record) and old.used == used:
                # Unchanged instance: keep the record of the code that first generated it.
                continue
            records[record.name] = record.model_copy(update={"used": used})
        if (
            existing is not None
            and records == {r.name: r for r in existing.instances}
            and seeds == existing.master_seeds
        ):
            return GenerationResult(manifest=existing, outcomes=outcomes, root=root)
        held = sorted(r.tree_digest for r in records.values() if r.split == "held-out")
        commitment = None
        if held:
            assert secrets is not None
            salt = secrets.salt(create=True)
            assert salt is not None
            commitment = held_out_commitment(held, salt)
        manifest = Manifest.create(
            view="full",
            framework_version=_pure.FRAMEWORK_VERSION,
            framework_code_hash=framework_code_hash(),
            config=config,
            master_seeds=seeds,
            instances=list(records.values()),
            held_out=HeldOutRecord(count=len(held), commitment=commitment),
        )
        save_manifest(manifest, root.manifest_path)
    return GenerationResult(manifest=manifest, outcomes=outcomes, root=root)
