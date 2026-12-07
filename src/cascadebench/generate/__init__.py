"""Design-agnostic generation of reproducible, immutable Harbor tasks.

A *task family* (see :mod:`cascadebench.generate.family`) renders one task
from ``(params, rng)``.  This package turns ``(family, family version, master
seed, index)`` into a byte-for-byte reproducible task directory, writes it
atomically and immutably, records it in a canonical manifest, assigns it to a
public or held-out split, and verifies all of that later.  The research
benchmark's families do not exist yet; the only family shipped is a toy,
``example-toy [EXAMPLE ONLY - NOT A BENCHMARK TASK]``.

Typical use::

    from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family
    from cascadebench.generate import load_manifest, verify_manifest

    family = get_family("example-only")
    result = generate(family, MasterSeed("demo", 20261205, public=True), range(3),
                      out_root, GenerationConfig())
    report = verify_manifest(load_manifest(out_root / "manifest.json"), out_root=out_root)

Read docs/GENERATION.md before writing a family.

The public names below are loaded lazily, so that the standard-library-only
modules (``_pure``, ``_crosscheck``, ``families``) can be imported by
interpreters that do not have pydantic installed.
"""

from __future__ import annotations

import importlib
from typing import Any, Final

_EXPORTS: Final[dict[str, str]] = {
    # _pure: bytes, identity, digests
    "CANARY_GUID": "_pure",
    "DEFAULT_CANARY_TEXT": "_pure",
    "FRAMEWORK_VERSION": "_pure",
    "HOUSE_BASE_IMAGE": "_pure",
    "FileSpec": "_pure",
    "GenerationError": "_pure",
    "LayoutError": "_pure",
    "content_mtime_ns": "_pure",
    "harbor_digest": "_pure",
    "instance_name": "_pure",
    "instance_seed": "_pure",
    "is_held_out": "_pure",
    "strip_canary": "_pure",
    "tree_digest": "_pure",
    # guards
    "PurityViolation": "guards",
    "purity_guard": "guards",
    # taskconfig
    "AgentConfig": "taskconfig",
    "EnvironmentConfig": "taskconfig",
    "GeneratorInfo": "taskconfig",
    "SolutionConfig": "taskconfig",
    "TaskInfo": "taskconfig",
    "TaskSpec": "taskconfig",
    "TaskToml": "taskconfig",
    "VerifierConfig": "taskconfig",
    "build_task_toml": "taskconfig",
    "parse_task_toml": "taskconfig",
    # family
    "FamilyBase": "family",
    "FamilyError": "family",
    "PureCoreFamily": "family",
    "TaskFamily": "family",
    "TaskFiles": "family",
    "family_code_hash": "family",
    "framework_code_hash": "family",
    "get_family": "family",
    "known_families": "family",
    "register_family": "family",
    "validate_family": "family",
    # instance
    "CanaryPolicy": "instance",
    "GenerationConfig": "instance",
    "InstanceIdentity": "instance",
    "MasterSeed": "instance",
    "RenderedInstance": "instance",
    "identify": "instance",
    "identity_from_seed": "instance",
    "render_identity": "instance",
    "render_instance": "instance",
    # writer
    "InstanceConflictError": "writer",
    "InstanceUsedError": "writer",
    "OutputRoot": "writer",
    "WriteOutcome": "writer",
    "is_used": "writer",
    "mark_used": "writer",
    "materialise": "writer",
    "normalise_mtimes": "writer",
    "write_instance": "writer",
    # splits
    "SecretStore": "splits",
    "git_ignored": "splits",
    "held_out_commitment": "splits",
    "seed_fingerprint": "splits",
    "verify_held_out_commitment": "splits",
    "verify_held_out_reveal": "splits",
    # manifest
    "InstanceRecord": "manifest",
    "Manifest": "manifest",
    "ManifestError": "manifest",
    "load_manifest": "manifest",
    "public_manifest": "manifest",
    "save_manifest": "manifest",
    # generator
    "generate": "generator",
    # verify
    "CrossCheckReport": "verify",
    "StaticGateHook": "verify",
    "VerificationReport": "verify",
    "check_cross_interpreter": "verify",
    "run_static_gates": "verify",
    "verify_manifest": "verify",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{module_name}"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
