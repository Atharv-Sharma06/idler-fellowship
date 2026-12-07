"""The generation manifest: a canonical JSON record of every generated instance.

One manifest describes one output root.  Per instance it records the family,
family version, master seed reference, index, parameters, instance seed,
split, the ``hash_tree`` digest, Harbor's content digest, the digests of the
negative controls, the generator code hash, the framework version, and
whether the instance has been used.  The manifest's own ``digest`` is
``SHA-256(canonical_json(everything else))``; :func:`load_manifest` refuses a
manifest whose digest does not match (tamper detection).

There are two views:

``full``
    Everything, including held-out instances.  Anyone holding it can
    regenerate the held-out tasks (it lists their seeds), so it must stay
    private while the held-out split is private: :func:`save_manifest` refuses
    to write it to a path git would not ignore when it holds held-out
    instances.
``public``
    :func:`public_manifest`: public-split instances only, the held-out count
    and commitment, and no secret seed values.  This is the one to commit or
    publish.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from cascadebench.generate._pure import GenerationError
from cascadebench.generate.instance import GenerationConfig
from cascadebench.generate.splits import _atomic_write, _require_private_location
from cascadebench.hashing import canonical_json, sha256_json

__all__ = [
    "MANIFEST_FORMAT",
    "HeldOutRecord",
    "InstanceRecord",
    "Manifest",
    "ManifestError",
    "MasterSeedRecord",
    "load_manifest",
    "manifest_bytes",
    "manifest_digest",
    "parse_manifest",
    "public_manifest",
    "save_manifest",
]

MANIFEST_FORMAT: Final = "cascadebench.generate.manifest/1"
_HEX64 = r"^[0-9a-f]{64}$"
_DIGITS = r"^(0|[1-9][0-9]*)$"


class ManifestError(GenerationError):
    """A manifest is malformed, inconsistent, or its digest does not match (tampered)."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class InstanceRecord(_Strict):
    """One generated instance."""

    name: str
    family: str
    family_version: str
    master_seed: str = Field(description="Name of the master seed (see Manifest.master_seeds).")
    index: int = Field(ge=0)
    params: dict[str, Any]
    instance_seed: str = Field(pattern=_DIGITS, description="Decimal, to survive JSON readers.")
    split: Literal["public", "held-out"]
    tree_digest: str = Field(pattern=_HEX64)
    harbor_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    controls: dict[str, str] = Field(default_factory=dict, description="File name -> SHA-256.")
    controls_digest: str | None = Field(default=None, pattern=_HEX64)
    generator_code_hash: str = Field(pattern=_HEX64)
    framework_version: str
    used: bool = False


class MasterSeedRecord(_Strict):
    """A master seed reference: the value only when the seed is public."""

    public: bool
    value: str | None = Field(default=None, pattern=_DIGITS)
    fingerprint: str = Field(pattern=_HEX64)

    @model_validator(mode="after")
    def _value_iff_public(self) -> Self:
        if self.public != (self.value is not None):
            raise ValueError("a master seed record has a value exactly when it is public")
        return self


class HeldOutRecord(_Strict):
    """The held-out split, as far as it may be disclosed."""

    count: int = Field(ge=0)
    commitment: str | None = Field(default=None, pattern=_HEX64)


class Manifest(_Strict):
    """A generation manifest; build it with :meth:`create` so that ``digest`` is right."""

    format: Literal["cascadebench.generate.manifest/1"] = MANIFEST_FORMAT
    view: Literal["full", "public"]
    framework_version: str
    framework_code_hash: str = Field(pattern=_HEX64)
    config: GenerationConfig
    master_seeds: dict[str, MasterSeedRecord]
    instances: tuple[InstanceRecord, ...]
    held_out: HeldOutRecord
    digest: str = Field(pattern=_HEX64)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        names = [record.name for record in self.instances]
        if names != sorted(names) or len(set(names)) != len(names):
            raise ValueError("instances must be sorted by name and have unique names")
        for record in self.instances:
            if record.master_seed not in self.master_seeds:
                raise ValueError(f"{record.name}: unknown master seed {record.master_seed!r}")
        held = sum(record.split == "held-out" for record in self.instances)
        if self.view == "public":
            if held:
                raise ValueError("a public manifest lists no held-out instances")
        elif held != self.held_out.count:
            raise ValueError(f"held_out.count is {self.held_out.count}, but {held} listed")
        if (self.held_out.count > 0) != (self.held_out.commitment is not None):
            raise ValueError("a held-out commitment is present exactly when held-out instances are")
        return self

    def body(self) -> dict[str, Any]:
        """Everything except ``digest``, as JSON data: what the digest covers."""
        return self.model_dump(mode="json", exclude={"digest"})

    def record(self, name: str) -> InstanceRecord | None:
        """The record of instance ``name``, or None."""
        for record in self.instances:
            if record.name == name:
                return record
        return None

    def with_changes(self, **changes: Any) -> Manifest:
        """A copy with some fields replaced and the digest recomputed."""
        fields = {name: getattr(self, name) for name in type(self).model_fields if name != "digest"}
        fields.update(changes)
        return type(self).create(**fields)

    @classmethod
    def create(cls, **fields: Any) -> Manifest:
        """Build a manifest from its fields (without ``digest``) and compute the digest."""
        fields["instances"] = tuple(sorted(fields["instances"], key=lambda r: r.name))
        draft = cls(**fields, digest="0" * 64)
        return draft.model_copy(update={"digest": manifest_digest(draft.body())})


def manifest_digest(body: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a manifest body (without ``digest``)."""
    return sha256_json(dict(body))


def manifest_bytes(manifest: Manifest) -> bytes:
    """The canonical file form: canonical JSON plus one newline."""
    return canonical_json(manifest.model_dump(mode="json")) + b"\n"


def parse_manifest(data: Mapping[str, Any]) -> Manifest:
    """Validate manifest data and check its digest.

    Raises:
        ManifestError: if the data is malformed, inconsistent, or its digest
            does not match its content.
    """
    if not isinstance(data, Mapping):
        raise ManifestError("a manifest must be a JSON object")
    if data.get("format") != MANIFEST_FORMAT:
        raise ManifestError(f"not a {MANIFEST_FORMAT} manifest (format {data.get('format')!r})")
    try:
        manifest = Manifest.model_validate_json(json.dumps(dict(data)))
    except ValidationError as exc:
        raise ManifestError(f"invalid manifest: {exc}") from exc
    if manifest.model_dump(mode="json") != dict(data):
        raise ManifestError("manifest data does not round-trip through the schema")
    body = {key: value for key, value in data.items() if key != "digest"}
    expected = manifest_digest(body)
    if data.get("digest") != expected:
        raise ManifestError(
            f"manifest digest {data.get('digest')!r} does not match its content ({expected});"
            " the manifest was altered"
        )
    return manifest


def load_manifest(path: str | os.PathLike[str]) -> Manifest:
    """Read and verify a manifest file (see :func:`parse_manifest`)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path} is not valid JSON: {exc}") from exc
    return parse_manifest(data)


def save_manifest(
    manifest: Manifest, path: str | os.PathLike[str], *, require_ignored: bool = True
) -> Path:
    """Write ``manifest`` atomically in canonical form.

    A full manifest that lists held-out instances is written only where git
    ignores it (unless ``require_ignored`` is False), because it is enough to
    regenerate the held-out tasks.
    """
    target = Path(path)
    if manifest_digest(manifest.body()) != manifest.digest:
        raise ManifestError("refusing to save a manifest whose digest does not match")
    if require_ignored and manifest.view == "full" and manifest.held_out.count:
        _require_private_location(target, "a full manifest with held-out instances")
    _atomic_write(target, manifest_bytes(manifest), 0o644)
    return target


def public_manifest(manifest: Manifest) -> Manifest:
    """The publishable view: public instances, held-out count and commitment, no secrets."""
    seeds = {
        name: record
        for name, record in manifest.master_seeds.items()
        if any(r.master_seed == name for r in manifest.instances if r.split == "public")
        or record.public
    }
    return Manifest.create(
        view="public",
        framework_version=manifest.framework_version,
        framework_code_hash=manifest.framework_code_hash,
        config=manifest.config,
        master_seeds=seeds,
        instances=[r for r in manifest.instances if r.split == "public"],
        held_out=manifest.held_out,
    )
