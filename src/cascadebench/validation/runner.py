"""The runner: evaluates selected gates on a task, a task set, or trial records.

Order of work for a task:

1. hash the task (``hash_tree``; Harbor's digest is recorded too);
2. evaluate the static gates, from the cache where possible;
3. for the Docker gates: serve cached results; skip (``not_run``) those not
   requested, those blocked by a failed prerequisite and those of a task
   Harbor would not run; then start one :class:`DynamicSession` that produces
   only the Harbor runs the remaining gates need, and evaluate them.

A gate that raises fails closed with an uncached result.

What is cached (review findings V10, V11): a result is stored only if it is
``cacheable``, is not ``not_run``, and (for a Docker gate) none of the session
products it read holds an error or a trial without a valid reward.  The cache
key covers the gate's id, version and implementation (:func:`implementation_digest`:
the source of the module that defines its check and of every
``cascadebench.validation`` module that module imports, directly or not), the
task digests, the gate's settings, its extra key material and the Harbor
version.
"""

from __future__ import annotations

import ast
import importlib.util
import inspect
import marshal
import sys
import time
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from cascadebench.hashing import canonical_json, hash_tree, sha256_bytes
from cascadebench.validation import _harbor
from cascadebench.validation.cache import ResultCache, cache_key
from cascadebench.validation.card import DEFAULT_CARD_PATH, card_digest
from cascadebench.validation.contexts import BenchmarkContext, ResultContext, TaskContext
from cascadebench.validation.model import REGISTRY, Gate, GateResult, Level, Status
from cascadebench.validation.report import GateOutcome, Report
from cascadebench.validation.session import DynamicSession
from cascadebench.validation.settings import ValidationSettings, settings_subset
from cascadebench.validation.taskfiles import TaskFiles, get_path

__all__ = ["TAMPER_DIR", "Validator", "implementation_digest", "project_fingerprint"]

#: The generic tamper scripts shipped with the framework (gate T06b).
TAMPER_DIR = Path(__file__).resolve().parent / "tamper"

#: Modules whose source counts as part of a gate's implementation (with the check's own module).
_IMPLEMENTATION_PACKAGE: Final = "cascadebench.validation"

# module name -> (file signature, source digest, imported package modules)
_MODULE_CACHE: dict[str, tuple[tuple[int, int], str, tuple[str, ...]]] = {}


def _module_file(name: str) -> Path | None:
    module = sys.modules.get(name)
    path = getattr(module, "__file__", None)
    if path is None:
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            return None
        path = getattr(spec, "origin", None) if spec is not None else None
    return Path(path) if path and str(path).endswith(".py") else None


def _is_module(name: str) -> bool:
    if name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _package_imports(tree: ast.AST) -> set[str]:
    """``cascadebench.validation`` modules a module imports (anywhere in its body)."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if not node.module.startswith(_IMPLEMENTATION_PACKAGE):
                continue
            # ``from pkg import submodule`` depends on the submodule, not on pkg/__init__.py
            # (which imports every gate module); ``from mod import name`` depends on mod.
            subs = [f"{node.module}.{alias.name}" for alias in node.names]
            names = [sub for sub in subs if _is_module(sub)]
            if len(names) < len(subs):
                names.append(node.module)
        else:
            continue
        for name in names:
            inside = name == _IMPLEMENTATION_PACKAGE or name.startswith(
                _IMPLEMENTATION_PACKAGE + "."
            )
            if inside and _is_module(name):
                found.add(name)
    return found


def _module_digest(name: str) -> tuple[str, tuple[str, ...]] | None:
    path = _module_file(name)
    if path is None:
        return None
    try:
        stat = path.stat()
        signature = (stat.st_mtime_ns, stat.st_size)
        cached = _MODULE_CACHE.get(name)
        if cached is not None and cached[0] == signature:
            return cached[1], cached[2]
        source = path.read_bytes()
    except OSError:
        return None
    try:
        imports = tuple(sorted(_package_imports(ast.parse(source))))
    except SyntaxError:
        imports = ()
    digest = sha256_bytes(source)
    _MODULE_CACHE[name] = (signature, digest, imports)
    return digest, imports


def implementation_digest(gate: Gate) -> str:
    """Digest of a gate's implementation, part of its cache key (review finding V11).

    Covers the qualified name of the gate's check, the source of the module that
    defines it, and the source of every ``cascadebench.validation`` module that
    module imports, followed transitively (so the session, the Harbor adapter,
    the task-file parser and the gate model count too).  A check whose module
    source cannot be read contributes its compiled code instead.  Editing a
    check, or anything it calls inside this package, therefore misses the
    cache even without a version bump.  Code outside the package (Harbor, the
    project launcher, ``cascadebench.hashing``) is not covered; the Harbor
    version is a separate key field.
    """
    check = gate.check if gate.check is not None else Gate.evaluate
    root = getattr(inspect.getmodule(check), "__name__", None)
    parts: dict[str, str] = {"check": getattr(check, "__qualname__", repr(check))}
    pending = [root] if root else []
    pending.append(Gate.__module__)
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        found = _module_digest(name)
        if found is None:
            code = getattr(check, "__code__", None) if name == root else None
            parts[name] = sha256_bytes(marshal.dumps(code)) if code is not None else "unreadable"
            continue
        digest, imports = found
        parts[name] = digest
        pending += [m for m in imports if m not in seen]
    return sha256_bytes(canonical_json(parts))


def project_fingerprint(root: Path | None) -> str | None:
    """``cascadebench.config.settings_fingerprint`` of the project settings, if loadable."""
    try:
        from cascadebench.config import load_settings, settings_fingerprint

        return settings_fingerprint(load_settings(root=root))
    except Exception:
        return None


def _selection(gate_ids: Iterable[str] | None) -> str:
    return "all" if gate_ids is None else ", ".join(sorted(gate_ids))


def _with_prerequisites(gates: list[Gate]) -> list[Gate]:
    wanted = {g.id for g in gates}
    pending = [p for g in gates for p in g.prerequisites]
    while pending:
        gate_id = pending.pop()
        if gate_id not in wanted:
            wanted.add(gate_id)
            pending += list(REGISTRY.get(gate_id).prerequisites)
    return [g for g in REGISTRY if g.id in wanted]


class Validator:
    """Evaluates gates and writes reports.

    Args:
        settings: Validation settings (defaults if None).
        root: Repository root, used to show paths relative to it and to find
            the project settings; None to use absolute paths.
        work_dir: Where Harbor runs write (jobs, snapshots, TMPDIR).
        cache_dir: Where gate results are cached; None disables the cache.
        controls_dir: Root of the negative controls (``<dir>/<task dir name>/*.sh``).
        tamper_dir: Directory of the generic tamper scripts.
        docker: Whether Docker gates may run (they report ``not_run`` otherwise).
        log: Progress messages.
        card: The benchmark card the card gates (B06 to B09) compare with the repository; the
            default is ``configs/benchmark/cascadebench.toml`` below ``root`` (a missing card
            fails those gates; without a ``root`` they are ``not_run``).
        environment_probe: Probe of the live environment for B08 (default: this machine, probed
            once per process).
        secrets: The generation framework's secret store, if the owner gives it to B06 (see
            ``BenchmarkContext.secrets``); a report records only that one was given.
    """

    def __init__(
        self,
        settings: ValidationSettings | None = None,
        *,
        root: Path | None = None,
        work_dir: Path,
        cache_dir: Path | None = None,
        controls_dir: Path | None = None,
        tamper_dir: Path = TAMPER_DIR,
        docker: bool = False,
        log: Callable[[str], None] = lambda _message: None,
        card: Path | None = None,
        environment_probe: Callable[[], Mapping[str, str | None]] | None = None,
        secrets: Path | None = None,
    ) -> None:
        self.settings = settings or ValidationSettings()
        self.root = Path(root).resolve() if root is not None else None
        self.work_dir = Path(work_dir).resolve()
        self.cache = ResultCache(Path(cache_dir)) if cache_dir is not None else None
        self.controls_dir = Path(controls_dir).resolve() if controls_dir is not None else None
        self.tamper_dir = Path(tamper_dir)
        self.docker = docker
        self.log = log
        if card is not None:
            self.card: Path | None = Path(card).resolve()
        else:
            self.card = self.root / DEFAULT_CARD_PATH if self.root is not None else None
        self.environment_probe = environment_probe
        self.secrets = Path(secrets).resolve() if secrets is not None else None

    # ------------------------------------------------------------------ helpers
    def _show(self, path: Path) -> str:
        path = Path(path).resolve()
        if self.root is not None:
            try:
                return path.relative_to(self.root).as_posix()
            except ValueError:
                pass
        return str(path)

    def _card_subject(self) -> dict[str, Any]:
        """Which benchmark card a set report was judged against (path and SHA-256 of its bytes)."""
        given = {"secret_store": "given" if self.secrets is not None else "not given"}
        if self.card is None or not self.card.is_file():
            return {"benchmark_card": None, **given}
        return {
            "benchmark_card": self._show(self.card),
            "benchmark_card_sha256": card_digest(self.card),
            **given,
        }

    def _meta(self, docker: bool) -> dict[str, Any]:
        return {
            "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "harbor_version": _harbor.HARBOR_VERSION,
            "harbor_backend": _harbor.backend_name(self.settings.harbor_backend)
            + " (jobs); harbor CLI (regrade, dry run)",
            "docker_gates": "requested" if docker else "not requested",
            "project_settings_fingerprint": project_fingerprint(self.root),
        }

    def _key(self, gate: Gate, subject_digest: str, ctx: Any) -> str:
        extra = gate.extra_key(ctx) if gate.extra_key is not None else None
        return cache_key(
            {
                "gate": gate.id,
                "version": gate.version,
                "implementation": implementation_digest(gate),
                "subject": subject_digest,
                "settings": settings_subset(self.settings, gate.settings_keys),
                "extra": extra,
                "harbor": _harbor.HARBOR_VERSION,
            }
        )

    def _cached(self, gate: Gate, key: str | None) -> GateOutcome | None:
        if self.cache is None or key is None:
            return None
        record = self.cache.get(key)
        if record is None:
            return None
        try:
            result = GateResult.from_dict(record["result"])
        except (KeyError, ValueError, TypeError):
            return None
        if result.status is Status.NOT_RUN:
            return None  # never served, whatever an older version stored
        return GateOutcome(gate, result, cached=True, duration_s=0.0, cache_key=key)

    def _run(self, gate: Gate, ctx: Any, key: str | None) -> GateOutcome:
        started = time.monotonic()
        try:
            result = gate.evaluate(ctx)
        except Exception as exc:
            result = GateResult(
                Status.FAIL,
                f"gate raised {type(exc).__name__}: {exc}",
                {"traceback": traceback.format_exc()[-3000:]},
                cacheable=False,
            )
        duration = time.monotonic() - started
        session = getattr(ctx, "session", None)
        if gate.needs_docker and session is not None and result.cacheable:
            # Safety net for V10: whatever the gate decided, a result that read a product
            # with an error or a trial without a valid reward is recomputed next time.
            unusable = session.unusable(gate.needs)
            if unusable:
                result = replace(result, cacheable=False)
        storable = result.cacheable and result.status is not Status.NOT_RUN
        if self.cache is not None and key is not None and storable:
            self.cache.put(
                key,
                {
                    "gate": gate.id,
                    "version": gate.version,
                    "result": result.to_dict(),
                    "stored_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
            )
        return GateOutcome(gate, result, cached=False, duration_s=duration, cache_key=key)

    def _evaluate(self, gate: Gate, ctx: Any, subject_digest: str) -> GateOutcome:
        key = self._key(gate, subject_digest, ctx)
        cached = self._cached(gate, key)
        if cached is not None:
            return cached
        return self._run(gate, ctx, key)

    # ------------------------------------------------------------------ tasks
    def validate_task(self, task_dir: Path, gate_ids: Iterable[str] | None = None) -> Report:
        """Evaluate the selected task gates (all if None) on one task directory."""
        gate_ids = None if gate_ids is None else list(gate_ids)
        files = TaskFiles(Path(task_dir))
        tree = hash_tree(files.root)
        harbor_digest = _harbor.harbor_digest(files.root)
        subject = {
            "title": files.dir_name,
            "path": self._show(files.root),
            "dir_name": files.dir_name,
            "task_name": files.task_name,
            "task_version": get_path(files.raw, "task", "version"),
            "tree_digest": tree.digest,
            "harbor_digest": harbor_digest,
            "gate_selection": _selection(gate_ids),
        }
        # Cache subject: hash_tree records a symlink's target text only, while Harbor (and
        # the gates) read the content behind it; Harbor's digest follows symlinks, so both
        # digests together cover every byte a gate or a trial can see.
        key_subject = sha256_bytes(canonical_json({"tree": tree.digest, "harbor": harbor_digest}))
        gates = _with_prerequisites(REGISTRY.select(Level.TASK, gate_ids))
        ctx = TaskContext(
            files=files,
            settings=self.settings,
            controls_dir=self.controls_dir,
            tamper_dir=self.tamper_dir,
            work_dir=self.work_dir,
        )
        self.log(f"validating task {subject['path']} ({len(gates)} gate(s))")
        outcomes: dict[str, GateOutcome] = {}
        for gate in gates:
            if not gate.needs_docker:
                outcomes[gate.id] = self._evaluate(gate, ctx, key_subject)
        pending: list[tuple[Gate, str]] = []
        runnable = None
        for gate in gates:
            if not gate.needs_docker:
                continue
            key = self._key(gate, key_subject, ctx)
            cached = self._cached(gate, key)
            if cached is not None:
                outcomes[gate.id] = cached
                continue
            blocked = [p for p in gate.prerequisites if outcomes[p].result.status is Status.FAIL]
            if not self.docker:
                result = GateResult.skipped("Docker gates not requested (run with --docker)")
            elif blocked:
                result = GateResult.skipped(
                    f"blocked: prerequisite gate(s) failed: {', '.join(blocked)}"
                )
            else:
                if runnable is None:
                    runnable = _harbor.is_valid_task_dir(files.root)
                if runnable:
                    pending.append((gate, key))
                    continue
                result = GateResult.skipped(
                    "Harbor does not consider this a runnable task directory"
                )
            outcomes[gate.id] = GateOutcome(gate, result, cache_key=key)
        if pending:
            session = DynamicSession(
                ctx,
                work_dir=self.work_dir,
                expected_digest=harbor_digest,
                log=self.log,
                relative_to=self.root,
            )
            ctx.session = session
            needs = set().union(*(g.needs for g, _key in pending))
            self.log(f"  dynamic products needed: {sorted(needs)}")
            try:
                session.ensure(needs)
            except Exception as exc:  # recorded per gate below, as uncached failures
                self.log(f"  dynamic session error: {type(exc).__name__}: {exc}")
            for gate, key in pending:
                outcomes[gate.id] = self._run(gate, ctx, key)
            subject["work_dir"] = self._show(session.base)
        ordered = [outcomes[g.id] for g in gates]
        return Report("task", subject, ordered, self.settings, self._meta(self.docker))

    # ------------------------------------------------------------------ benchmarks
    def validate_benchmark(
        self,
        task_dirs: Sequence[Path],
        gate_ids: Iterable[str] | None = None,
        task_reports: Sequence[Report] | None = None,
    ) -> Report:
        """Evaluate the selected benchmark gates on a set of task directories.

        ``task_reports`` (from :meth:`validate_task`) feed the aggregating
        gates; without them those gates report ``not_run``.
        """
        gate_ids = None if gate_ids is None else list(gate_ids)
        tasks = [TaskFiles(Path(p)) for p in task_dirs]
        digests = sorted(hash_tree(t.root).digest for t in tasks)
        set_digest = sha256_bytes(canonical_json(digests))
        reports = list(task_reports or [])
        ctx = BenchmarkContext(
            tasks=tasks,
            settings=self.settings,
            work_dir=self.work_dir,
            task_reports=reports,
            root=self.root,
            card=self.card,
            environment_probe=self.environment_probe,
            secrets=self.secrets,
        )
        subject = {
            "title": f"{len(tasks)} task(s)",
            "tasks": ", ".join(self._show(t.root) for t in tasks),
            "set_digest": set_digest,
            "task_reports": len(reports),
            "gate_selection": _selection(gate_ids),
            **self._card_subject(),
        }
        gates = REGISTRY.select(Level.BENCHMARK, gate_ids)
        self.log(f"validating a set of {len(tasks)} task(s) ({len(gates)} gate(s))")
        # Benchmark gates are cheap and depend on more than the task digests (sibling
        # directories, the task reports), so they are always evaluated, never cached.
        outcomes = [self._run(gate, ctx, None) for gate in gates]
        # The set gates read the task reports, which hold the Docker results: the report says
        # whether Docker gates were requested of this validator, not that none ran in here.
        return Report("benchmark", subject, outcomes, self.settings, self._meta(self.docker))

    # ------------------------------------------------------------------ results
    def validate_results(
        self,
        job_dirs: Sequence[Path] = (),
        *,
        trials: Sequence[_harbor.TrialRecord] | None = None,
        planned: int | None = None,
        gate_ids: Iterable[str] | None = None,
    ) -> Report:
        """Evaluate the selected result gates on trial records (from job directories or given)."""
        gate_ids = None if gate_ids is None else list(gate_ids)
        records = list(trials or [])
        for job_dir in job_dirs:
            records += _harbor.load_trials(Path(job_dir), backend=self.settings.harbor_backend)
        ctx = ResultContext(
            trials=records,
            settings=self.settings,
            planned=planned,
            sources=[self._show(Path(j)) for j in job_dirs],
        )
        digest = sha256_bytes(
            canonical_json({"trials": [r.to_dict() for r in records], "planned": planned})
        )
        subject = {
            "title": f"{len(records)} trial record(s)",
            "jobs": ", ".join(ctx.sources) or "(records given directly)",
            "planned": planned,
            "records_digest": digest,
            "gate_selection": _selection(gate_ids),
        }
        gates = REGISTRY.select(Level.RESULT, gate_ids)
        outcomes = [self._evaluate(g, ctx, digest) for g in gates]
        return Report("result", subject, outcomes, self.settings, self._meta(False))
