"""Verification: regenerate and compare, across interpreters, and through validation gates.

* :func:`verify_manifest` regenerates every instance of a manifest into a
  scratch directory and compares names, seeds, splits, parameters, both
  digests and the negative controls with what the manifest records.  It also
  checks the manifest's own digest, the master seed fingerprints, the
  held-out commitment (when the salt is available) and, optionally, the
  instances on disk.
* :func:`check_cross_interpreter` runs a family's standard-library core and
  the framework's byte pipeline under other Python interpreters (default
  ``python3.11`` and ``python3.14``) and under several ``PYTHONHASHSEED``
  values, and compares every digest with the project interpreter's.
* :func:`run_static_gates` hands a generated task to
  :mod:`cascadebench.validation` (static gates only, no Docker) if that
  package can be imported, and says so when it cannot.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from cascadebench.generate import _crosscheck, _pure
from cascadebench.generate.family import (
    FamilyError,
    TaskFamily,
    family_code_hash,
    framework_code_hash,
    get_family,
    seed_group_of,
)
from cascadebench.generate.instance import (
    GenerationConfig,
    MasterSeed,
    identity_from_seed,
    render_identity,
    render_instance,
)
from cascadebench.generate.manifest import Manifest, manifest_digest
from cascadebench.generate.splits import SecretStore, held_out_commitment, seed_fingerprint
from cascadebench.generate.writer import OutputRoot, check_mtimes, materialise
from cascadebench.hashing import hash_tree

__all__ = [
    "CrossCheckReport",
    "InstanceVerification",
    "StaticGateHook",
    "VerificationReport",
    "check_cross_interpreter",
    "harbor_packager_digest",
    "run_static_gates",
    "verify_manifest",
]

_SOURCE_ROOT: Final = Path(__file__).resolve().parents[2]  # .../src


def harbor_packager_digest(task_dir: str | os.PathLike[str]) -> str | None:
    """Harbor's own ``Packager.compute_content_hash`` of a directory, or None if unavailable."""
    try:
        from harbor.publisher.packager import Packager
    except Exception:
        return None
    digest, _files = Packager.compute_content_hash(Path(task_dir))
    return f"sha256:{digest}"


# --------------------------------------------------------------------------- verify_manifest


@dataclass
class InstanceVerification:
    """The verification of one manifest record."""

    name: str
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class VerificationReport:
    """The result of :func:`verify_manifest`.

    Attributes:
        problems: Manifest-level problems (digest, seeds, commitment).
        warnings: Things that could not be checked or merely changed (code hashes).
        instances: One entry per verified instance.
        harbor_packager_used: Whether Harbor's own digest function was compared.
    """

    manifest_digest: str
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    instances: list[InstanceVerification] = field(default_factory=list)
    harbor_packager_used: bool = False

    @property
    def ok(self) -> bool:
        return not self.problems and all(item.ok for item in self.instances)

    def summary(self) -> str:
        bad = [item for item in self.instances if not item.ok]
        lines = [
            f"manifest {self.manifest_digest[:12]}: {len(self.instances)} instance(s) verified,"
            f" {len(bad)} with problems, {len(self.problems)} manifest problem(s),"
            f" {len(self.warnings) + sum(len(i.warnings) for i in self.instances)} warning(s);"
            f" Harbor's digest function {'compared' if self.harbor_packager_used else 'not available'}"
        ]
        lines += [f"  problem: {text}" for text in self.problems]
        for item in self.instances:
            lines += [f"  {item.name}: problem: {text}" for text in item.problems]
        lines += [f"  warning: {text}" for text in self.warnings]
        for item in self.instances:
            lines += [f"  {item.name}: warning: {text}" for text in item.warnings]
        return "\n".join(lines)

    def raise_for_problems(self) -> None:
        if not self.ok:
            raise _pure.GenerationError(self.summary())


def _master_values(
    manifest: Manifest, secrets: SecretStore | None, report: VerificationReport
) -> dict[str, int]:
    values: dict[str, int] = {}
    salt = secrets.salt(create=False) if secrets is not None and secrets.exists() else None
    for name, record in sorted(manifest.master_seeds.items()):
        if record.public:
            assert record.value is not None
            value = int(record.value)
            if seed_fingerprint(name, value, "") != record.fingerprint:
                report.problems.append(
                    f"master seed {name!r}: fingerprint does not match its value"
                )
                continue
            values[name] = value
            continue
        secret = secrets.master_seed(name) if secrets is not None and secrets.exists() else None
        if secret is None or salt is None:
            report.warnings.append(
                f"master seed {name!r} is secret and not available: instance seeds are taken from"
                " the manifest and their derivation is not checked"
            )
            continue
        if seed_fingerprint(name, secret, salt) != record.fingerprint:
            report.problems.append(f"master seed {name!r}: the secret store holds a different seed")
            continue
        values[name] = secret
    return values


def _verify_record(
    record: Any,
    family: TaskFamily,
    manifest: Manifest,
    master_values: Mapping[str, int],
    scratch: Path,
    *,
    guard: bool,
    use_harbor: bool,
    disk: OutputRoot | None,
    code_hashes: dict[str, str],
) -> tuple[InstanceVerification, bool]:
    result = InstanceVerification(record.name)
    harbor_used = False
    config: GenerationConfig = manifest.config
    seed = int(record.instance_seed)
    if record.master_seed in master_values:
        derived = _pure.instance_seed(
            master_values[record.master_seed],
            record.family,
            record.family_version,
            record.index,
            seed_group_of(family),
        )
        if derived != seed:
            result.problems.append(f"instance seed {seed} is not derived from the master seed")
            return result, harbor_used
        result.checked.append("seed derivation")
    identity = identity_from_seed(family, record.master_seed, record.index, seed, config)
    if identity.name != record.name:
        result.problems.append(f"name would be {identity.name}")
    if identity.split != record.split:
        result.problems.append(f"split would be {identity.split}, manifest says {record.split}")
    try:
        rendered = render_identity(family, identity, config, guard=guard)
    except Exception as exc:  # report, do not abort the whole verification
        result.problems.append(f"regeneration failed: {type(exc).__name__}: {exc}")
        return result, harbor_used
    if dict(rendered.params_json) != record.params:
        result.problems.append(f"parameters would be {dict(rendered.params_json)}")
    target = scratch / record.name
    materialise(target, rendered.files)
    on_scratch = hash_tree(target).digest
    if on_scratch != record.tree_digest:
        result.problems.append(
            f"tree digest {on_scratch[:12]} differs from the manifest's {record.tree_digest[:12]}"
        )
    result.checked.append("tree digest (regenerated in scratch)")
    if rendered.harbor_digest != record.harbor_digest:
        result.problems.append(f"Harbor digest would be {rendered.harbor_digest}")
    if use_harbor:
        packaged = harbor_packager_digest(target)
        if packaged is not None:
            harbor_used = True
            result.checked.append("Harbor digest (Harbor's Packager)")
            if packaged != record.harbor_digest:
                result.problems.append(f"Harbor's Packager computes {packaged}")
    controls = {name: _pure._sha256(spec.content) for name, spec in rendered.controls.items()}
    if controls != record.controls or rendered.controls_digest != record.controls_digest:
        result.problems.append("negative controls differ from the manifest")
    result.checked.append("negative controls")
    if record.framework_version != _pure.FRAMEWORK_VERSION:
        result.warnings.append(
            f"generated by framework {record.framework_version}, verified with"
            f" {_pure.FRAMEWORK_VERSION}"
        )
    key = f"{family.name} {family.version}"
    if key not in code_hashes:
        code_hashes[key] = family_code_hash(family)
    if code_hashes[key] != record.generator_code_hash:
        message = "family source files changed since generation"
        if result.problems:
            result.problems.append(message + " (and the output changed: bump the family version)")
        else:
            result.warnings.append(message + " (outputs unchanged)")
    if disk is not None:
        task_dir = disk.task_dir(record.name)
        if not task_dir.is_dir():
            result.problems.append(f"{task_dir} is missing")
        else:
            if hash_tree(task_dir).digest != record.tree_digest:
                result.problems.append(f"{task_dir} on disk differs from the manifest")
            stale = check_mtimes(task_dir)
            if stale:
                result.warnings.append(
                    f"{len(stale)} file(s) without content-derived mtimes (run normalise_mtimes)"
                )
            result.checked.append("task on disk")
        controls_dir = disk.controls_dir(record.name)
        if record.controls_digest is not None and (
            not controls_dir.is_dir() or hash_tree(controls_dir).digest != record.controls_digest
        ):
            result.problems.append(f"{controls_dir} is missing or differs from the manifest")
    return result, harbor_used


def verify_manifest(
    manifest: Manifest,
    *,
    secrets: SecretStore | None = None,
    scratch_dir: str | os.PathLike[str] | None = None,
    out_root: str | os.PathLike[str] | None = None,
    families: Mapping[str, TaskFamily] | None = None,
    guard: bool = True,
    use_harbor: bool = True,
) -> VerificationReport:
    """Regenerate every instance of ``manifest`` and compare it with the record.

    Args:
        manifest: A manifest, normally from :func:`load_manifest` (which has
            already checked its digest; it is checked again here).
        secrets: Store with secret master seeds and the commitment salt.
            Without it, secret-seed derivations and the held-out commitment
            are reported as unchecked (warnings), not as failures.
        scratch_dir: Parent of the scratch directory (default: the system
            temporary directory; it is removed afterwards).
        out_root: Also compare the instances on disk in this output root.
        families: Family objects by name, overriding :func:`get_family`.
        guard: Regenerate under the purity guard.
        use_harbor: Also compute Harbor's own digest of each regenerated task
            when Harbor can be imported.
    """
    report = VerificationReport(manifest_digest=manifest.digest)
    if manifest_digest(manifest.body()) != manifest.digest:
        report.problems.append("the manifest's digest does not match its content (tampered)")
    if manifest.framework_code_hash != framework_code_hash():
        report.warnings.append("framework source files changed since generation")
    master_values = _master_values(manifest, secrets, report)
    by_name = dict(families or {})
    resolved: dict[tuple[str, str], TaskFamily | None] = {}
    disk = OutputRoot(Path(out_root)) if out_root is not None else None
    code_hashes: dict[str, str] = {}
    parent = Path(scratch_dir) if scratch_dir is not None else None
    if parent is not None:
        parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="gen-verify-", dir=parent))
    try:
        for record in manifest.instances:
            key = (record.family, record.family_version)
            if key not in resolved:
                try:
                    family = (
                        by_name[record.family]
                        if record.family in by_name
                        else get_family(record.family)
                    )
                except FamilyError as exc:
                    family = None
                    report.problems.append(f"family {record.family!r} is not available: {exc}")
                if family is not None and family.version != record.family_version:
                    report.problems.append(
                        f"family {record.family!r} is at version {family.version}; the manifest"
                        f" needs {record.family_version} (check out the code that generated it)"
                    )
                    family = None
                resolved[key] = family
            family = resolved[key]
            if family is None:
                report.instances.append(
                    InstanceVerification(record.name, problems=["family not available"])
                )
                continue
            item, used_harbor = _verify_record(
                record,
                family,
                manifest,
                master_values,
                scratch,
                guard=guard,
                use_harbor=use_harbor,
                disk=disk,
                code_hashes=code_hashes,
            )
            report.harbor_packager_used |= used_harbor
            report.instances.append(item)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    _verify_commitment(manifest, secrets, report)
    return report


def _verify_commitment(
    manifest: Manifest, secrets: SecretStore | None, report: VerificationReport
) -> None:
    if manifest.held_out.count == 0:
        return
    salt = secrets.salt(create=False) if secrets is not None and secrets.exists() else None
    if manifest.view == "public":
        report.warnings.append(
            "held-out commitment not checkable from a public manifest; use"
            " verify_held_out_reveal once the held-out tasks and the salt are published"
        )
        return
    if salt is None:
        report.warnings.append("held-out commitment not checked: no salt available")
        return
    digests = [r.tree_digest for r in manifest.instances if r.split == "held-out"]
    if held_out_commitment(digests, salt) != manifest.held_out.commitment:
        report.problems.append("the held-out commitment does not match the held-out instances")


# --------------------------------------------------------------------------- cross-interpreter


@dataclass
class CrossCheckReport:
    """The result of :func:`check_cross_interpreter`.

    Attributes:
        expected: Per-index results of the project interpreter's full pipeline.
        runs: One entry per (interpreter, hash seed): ``{"interpreter", "hash_seed",
            "python", "status": "match" | "mismatch" | "error" | "missing", "detail"}``.
        skipped: Why nothing was run, if nothing was.
    """

    expected: list[dict[str, Any]] = field(default_factory=list)
    runs: list[dict[str, Any]] = field(default_factory=list)
    skipped: str | None = None

    @property
    def ok(self) -> bool:
        """No mismatch and no error (missing interpreters are not failures)."""
        return all(run["status"] in ("match", "missing") for run in self.runs)

    @property
    def compared(self) -> list[str]:
        return sorted({run["python"] for run in self.runs if run["status"] == "match"})


def _expected_results(
    family: TaskFamily,
    master_seed: MasterSeed,
    indices: Sequence[int],
    config: GenerationConfig,
    guard: bool,
) -> list[dict[str, Any]]:
    out = []
    for index in indices:
        rendered = render_instance(family, master_seed, index, config, guard=guard)
        out.append(
            {
                "index": index,
                "instance_seed": str(rendered.identity.instance_seed),
                "name": rendered.identity.name,
                "split": rendered.identity.split,
                "params": dict(rendered.params_json),
                "tree_digest": rendered.tree_digest,
                "harbor_digest": rendered.harbor_digest,
                "controls_digest": rendered.controls_digest,
                "files": {p: _pure._sha256(s.content) for p, s in rendered.files.items()},
            }
        )
    return out


def _compare(expected: list[dict[str, Any]], actual: list[dict[str, Any]]) -> str | None:
    if len(expected) != len(actual):
        return f"{len(actual)} results instead of {len(expected)}"
    for want, got in zip(expected, actual, strict=True):
        for key in want:
            if want[key] != got.get(key):
                return f"index {want['index']}: {key} differs ({got.get(key)!r} vs {want[key]!r})"
    return None


def check_cross_interpreter(
    family: TaskFamily,
    master_seed: MasterSeed,
    indices: Iterable[int],
    config: GenerationConfig | None = None,
    *,
    interpreters: Sequence[str] = ("python3.11", "python3.14"),
    hash_seeds: Sequence[str] = ("0", "4242"),
    guard: bool = True,
    timeout_sec: float = 300.0,
    work_dir: str | os.PathLike[str] | None = None,
) -> CrossCheckReport:
    """Run the family's pure core under other interpreters and compare every digest.

    The family must have a standard-library-only ``pure_module`` (see
    :class:`~cascadebench.generate.family.PureCoreFamily`); otherwise the
    report says so in ``skipped``.  The same request is also run in this
    process through :mod:`._crosscheck`, which proves that the pure module
    produces exactly what the pydantic pipeline produces.

    Interpreters that are not installed are reported as ``missing``.  Each
    child runs with ``PYTHONPATH`` set to the project's ``src`` only, in an
    empty working directory, with ``LC_ALL=C``.
    """
    config = config if config is not None else GenerationConfig()
    wanted = sorted(set(indices))
    report = CrossCheckReport()
    if not getattr(family, "pure_module", None):
        report.skipped = f"{family.name} has no standard-library pure_module"
        return report
    report.expected = _expected_results(family, master_seed, wanted, config, guard)
    request = {
        "module": family.pure_module,
        "family": family.name,
        "family_version": family.version,
        "slug": family.slug,
        "build_context_files": bool(family.build_context_files),
        "seed_group": seed_group_of(family),
        "org": config.org,
        "canary": config.canary.text if config.canary is not None else None,
        "held_out_fraction": config.held_out_fraction,
        "master_seed": str(master_seed.value),
        "indices": wanted,
    }
    in_process = _crosscheck.run(json.loads(json.dumps(request)))
    mismatch = _compare(report.expected, in_process["results"])
    report.runs.append(
        {
            "interpreter": sys.executable,
            "hash_seed": os.environ.get("PYTHONHASHSEED", "random"),
            "python": in_process["python"],
            "status": "mismatch" if mismatch else "match",
            "detail": mismatch or "pure core equals the pydantic pipeline (in process)",
        }
    )
    payload = json.dumps(request)
    parent = Path(work_dir) if work_dir is not None else None
    if parent is not None:
        parent.mkdir(parents=True, exist_ok=True)
    empty = Path(tempfile.mkdtemp(prefix="gen-crosscheck-", dir=parent))
    try:
        for interpreter in interpreters:
            executable = shutil.which(interpreter)
            if executable is None:
                report.runs.append(
                    {"interpreter": interpreter, "hash_seed": None, "python": interpreter,
                     "status": "missing", "detail": "not installed"}
                )  # fmt: skip
                continue
            for hash_seed in hash_seeds:
                env = {
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "PYTHONPATH": str(_SOURCE_ROOT),
                    "PYTHONHASHSEED": hash_seed,
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONNOUSERSITE": "1",
                    "LC_ALL": "C",
                    "TMPDIR": str(empty),
                }
                completed = subprocess.run(
                    [executable, "-m", "cascadebench.generate._crosscheck"],
                    input=payload,
                    capture_output=True,
                    text=True,
                    env=env,
                    cwd=empty,
                    timeout=timeout_sec,
                    check=False,
                )
                run: dict[str, Any] = {"interpreter": executable, "hash_seed": hash_seed}
                if completed.returncode != 0:
                    run.update(python=interpreter, status="error", detail=completed.stderr[-2000:])
                else:
                    output = json.loads(completed.stdout)
                    mismatch = _compare(report.expected, output["results"])
                    run.update(
                        python=output["python"],
                        status="mismatch" if mismatch else "match",
                        detail=mismatch or "identical",
                    )
                report.runs.append(run)
    finally:
        shutil.rmtree(empty, ignore_errors=True)
    return report


# --------------------------------------------------------------------------- validation hook


@dataclass
class StaticGateHook:
    """The result of :func:`run_static_gates`.

    Attributes:
        available: Whether ``cascadebench.validation`` could be imported and run.
        reason: Why not, or a one-line summary.
        verdict: The validation report's verdict, if it ran.
        failed: IDs of failed gates.
        gates: ``(gate id, status, message)`` for every gate that was evaluated.
        report: The validation package's report object.
    """

    available: bool
    reason: str
    verdict: dict[str, Any] | None = None
    failed: list[str] = field(default_factory=list)
    gates: list[tuple[str, str, str]] = field(default_factory=list)
    report: Any = None


def run_static_gates(
    task_dir: str | os.PathLike[str],
    *,
    controls_dir: str | os.PathLike[str] | None = None,
    work_dir: str | os.PathLike[str],
    log: Callable[[str], None] = lambda _message: None,
) -> StaticGateHook:
    """Run ``cascadebench.validation``'s static (no-Docker) task gates on a generated task.

    The validation package is developed separately; this hook calls it only
    if it can be imported and reports ``available=False`` with the reason
    otherwise.  ``controls_dir`` is the root that holds ``<instance>/*.sh``
    (``<out_root>/controls``), the layout the validation package expects.
    """
    try:
        from cascadebench.validation import Validator
    except Exception as exc:
        return StaticGateHook(False, f"cascadebench.validation is not importable: {exc!r}")
    try:
        validator = Validator(
            work_dir=Path(work_dir),
            controls_dir=Path(controls_dir) if controls_dir is not None else None,
            docker=False,
            log=log,
        )
        report = validator.validate_task(Path(task_dir))
        gates = [
            (o.gate.id, str(getattr(o.result.status, "value", o.result.status)),
             str(getattr(o.result, "message", "")))
            for o in report.outcomes
        ]  # fmt: skip
        failed = list(report.failed_ids())
        verdict = report.verdict()
    except Exception as exc:
        return StaticGateHook(
            False, f"cascadebench.validation was imported but failed: {type(exc).__name__}: {exc}"
        )
    return StaticGateHook(
        True,
        f"{len(gates)} gate(s) evaluated, {len(failed)} failed",
        verdict=verdict,
        failed=failed,
        gates=gates,
        report=report,
    )
