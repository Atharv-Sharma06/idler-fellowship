"""The dynamic session: the Harbor runs the Docker gates of one task share.

The Docker gates read a handful of *products*, each produced at most once per
session and only when some selected, uncached gate needs it:

``oracle``    one job, ``oracle`` agent, ``R`` samples, on the task itself
``nop``       one job, ``nop`` agent, ``R`` samples, on the task itself
``controls``  one oracle trial per negative control, on a scratch snapshot of
              the task whose ``solution/solve.sh`` is replaced by the control
``tamper``    the same for each generic tamper script
``network``   one oracle trial on a snapshot whose containers have no network
              (a compose overlay: ``network_mode: none`` on every service); not
              run when the task's compose structure cannot be covered
``regrade``   ``harbor trial regrade`` of one oracle trial and one control
              trial, ``regrade_repeats`` times each

All snapshots of a session are placed in one directory and run as a single
Harbor job.  Snapshots are copies made with ``shutil.copytree`` (contents and
modification times preserved); the task directory itself is never modified.

Everything a session writes lives under ``<work_dir>/runs/<task>-<run id>/``:
``jobs/``, ``snapshots/``, ``regrades/``, ``tmp/`` (the ``TMPDIR`` of every
Harbor process) and ``cwd/`` (the working directory of every Harbor process,
empty, so no ``.env.local`` is picked up).
"""

from __future__ import annotations

import contextlib
import re
import shlex
import shutil
import uuid
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import yaml

from cascadebench.validation import _harbor
from cascadebench.validation._harbor import JobRequest, TrialRecord
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.taskfiles import COMPOSE_NAMES, get_path

__all__ = [
    "PRODUCTS",
    "DynamicSession",
    "NameCollisionError",
    "NetworkIsolationError",
    "RunProduct",
    "SessionError",
    "adversary_script",
    "check_variant_names",
    "isolate_network",
    "snapshot_variant",
]

PRODUCTS: Final = ("oracle", "nop", "controls", "tamper", "network", "adversary", "regrade")

_SLUG: Final = re.compile(r"[^a-z0-9-]+")


class SessionError(RuntimeError):
    """A product the gate needs could not be produced (infrastructure failure)."""


def _slug(text: str, limit: int) -> str:
    slug = _SLUG.sub("-", text.lower()).strip("-")
    return (slug[:limit].rstrip("-")) or "x"


#: Characters of a control's or tamper script's name that survive in the name of its snapshot.
_VARIANT_CHARS: Final = 24


class NameCollisionError(ValueError):
    """Two scripts would get the same snapshot name: their trials could not be told apart."""


def snapshot_variant(prefix: str, stem: str) -> str:
    """The directory name (and so the trial's task name) of the snapshot of script ``stem``.

    The name is lower-cased, every run of characters outside ``a-z0-9-`` becomes one hyphen, and
    at most :data:`_VARIANT_CHARS` characters survive, so that the name stays within Harbor's
    32-character trial prefix.  Different scripts can therefore get the same name: see
    :func:`check_variant_names`.
    """
    return f"{prefix}-{_slug(stem, _VARIANT_CHARS)}"


def check_variant_names(prefix: str, stems: Iterable[str]) -> None:
    """Raise :class:`NameCollisionError` unless every script keeps a different snapshot name.

    Results are attributed to snapshots by name; two scripts that share one would overwrite each
    other's snapshot directory or, worse, have their trials read as one another's, so the
    validator refuses to run them instead of mixing results.
    """
    owners: dict[str, list[str]] = {}
    for stem in stems:
        owners.setdefault(snapshot_variant(prefix, stem), []).append(stem)
    clashes = {name: sorted(found) for name, found in owners.items() if len(found) > 1}
    if clashes:
        shown = "; ".join(
            f"{', '.join(found)} -> {name}" for name, found in sorted(clashes.items())
        )
        raise NameCollisionError(
            f"{len(clashes)} snapshot name(s) are shared by several scripts (names are "
            f"lower-cased, reduced to a-z0-9- and cut at {_VARIANT_CHARS} characters): {shown}"
        )


#: What the adversary writes: a sparse file of the requested size into the first declared artifact.
_ADVERSARY: Final = """#!/bin/bash
p=@@SOURCE@@
echo "cbadv:begin"
if [ -d "$p" ]; then f="$p/.cb-adversary-sparse"; else f="$p"; fi
if truncate -s @@BYTES@@ "$f" 2>/dev/null && [ "$(stat -c %s "$f" 2>/dev/null)" = "@@BYTES@@" ]; then
  echo "cbadv:created:$f"
else
  echo "cbadv:refused:$f"
fi
echo "cbadv:end"
"""


def adversary_script(source: str, size: int) -> str:
    """The solution of the T09e adversary: create a sparse file of ``size`` bytes in ``source``.

    ``source`` is a declared artifact path of the container; a directory gets a hidden file, a
    file path is replaced by the sparse file.  The script prints ``cbadv:created:<path>`` when
    the file exists at the requested size and ``cbadv:refused:<path>`` otherwise (a file-size
    limit, a read-only file system, no space), so a limit that works is evidence, not an error.
    """
    return _ADVERSARY.replace("@@SOURCE@@", shlex.quote(source)).replace("@@BYTES@@", str(size))


@dataclass
class RunProduct:
    """The outcome of one product.

    Attributes:
        kind: The product name.
        trials: Trial records (for snapshot products: of every variant).
        variants: Trials per snapshot variant name.
        job_dir: Harbor job directory (relative to the repository root when possible).
        error: Why the product is unusable, or None.
        details: Further facts (regrade outcomes, overlay used, ...).
    """

    kind: str
    trials: list[TrialRecord] = field(default_factory=list)
    variants: dict[str, list[TrialRecord]] = field(default_factory=dict)
    job_dir: str | None = None
    error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


class NetworkIsolationError(ValueError):
    """The task's compose structure does not let the overlay remove every service's network."""


#: Service keys that need a network and conflict with ``network_mode: none``.
_NETWORK_KEYS: Final = (
    "networks",
    "ports",
    "links",
    "external_links",
    "dns",
    "dns_opt",
    "dns_search",
    "extra_hosts",
    "mac_address",
)


def _overlay_compose(data: Any, where: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Put every service of one compose document on ``network_mode: none``.

    Returns the rewritten document and what was changed.  Raises
    :class:`NetworkIsolationError` for anything the overlay cannot cover.
    """
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise NetworkIsolationError(f"{where} is not a YAML mapping")
    if "include" in data:
        raise NetworkIsolationError(
            f"{where} includes other compose files, whose services the overlay cannot edit"
        )
    services = data.get("services") or {}
    if not isinstance(services, dict):
        raise NetworkIsolationError(f"{where}: services is not a mapping")
    services.setdefault("main", {})
    shared: dict[str, str] = {}
    dropped: dict[str, list[str]] = {}
    for name, service in list(services.items()):
        service = {} if service is None else service
        if not isinstance(service, dict):
            raise NetworkIsolationError(f"{where}: service {name!r} is not a mapping")
        if "extends" in service:
            raise NetworkIsolationError(
                f"{where}: service {name!r} extends another definition, whose network settings "
                "the overlay cannot see"
            )
        mode = service.get("network_mode")
        if isinstance(mode, str) and mode.startswith("service:"):
            # Sharing another service's namespace: isolated once that service is (checked below).
            shared[name] = mode.split(":", 1)[1]
        elif isinstance(mode, str) and mode.startswith("container:"):
            raise NetworkIsolationError(
                f"{where}: service {name!r} joins the network of container "
                f"{mode.split(':', 1)[1]!r}, which is outside the task"
            )
        else:
            service["network_mode"] = "none"
        removed = [key for key in _NETWORK_KEYS if service.pop(key, None) is not None]
        if removed:
            dropped[name] = removed
        services[name] = service
    for name in shared:
        seen = {name}
        target = shared[name]
        while target in shared and target not in seen:
            seen.add(target)
            target = shared[target]
        if target not in services or target in seen:
            raise NetworkIsolationError(
                f"{where}: service {name!r} uses network_mode service:{shared[name]}, which does "
                "not resolve to a service of this file"
            )
    data["services"] = services
    if data.pop("networks", None) is not None:
        dropped["<top level>"] = ["networks"]
    return data, {"services": sorted(services), "shared_namespace": shared, "dropped": dropped}


def isolate_network(snapshot: Path) -> dict[str, Any]:
    """Cut every container of the snapshot off the network with a compose overlay.

    The overlay is merged into ``environment/docker-compose.yaml`` (created if
    absent) and, for a verifier image built from a tests directory, into that
    directory's compose file as well.  Every service, ``main`` and every
    sidecar, gets ``network_mode: none`` (a service declared with
    ``network_mode: service:<other>`` keeps it, since it shares that service's
    isolated namespace), and the keys that need a network (``networks``,
    ``ports``, ``links``, ``dns``, ``extra_hosts``, ...) are dropped, as is the
    top-level ``networks`` table.  Verified on this host for ``main`` alone
    (loopback only, oracle still scores 1); sidecars that talk to each other
    over the network lose that too, so such a task fails T08c.

    Raises:
        NetworkIsolationError: The compose structure cannot be covered (a
            top-level ``include``, a service with ``extends``, a
            ``container:`` network mode, an unparsable file).  Nothing is
            written in that case.
    """
    targets = [snapshot / "environment"]
    for tests in [snapshot / "tests", *sorted((snapshot / "steps").glob("*/tests"))]:
        if (tests / "Dockerfile").is_file() or any((tests / n).is_file() for n in COMPOSE_NAMES):
            targets.append(tests)
    planned: list[tuple[Path, dict[str, Any]]] = []
    changes: dict[str, Any] = {}
    for directory in targets:
        existing = next((directory / n for n in COMPOSE_NAMES if (directory / n).is_file()), None)
        path = existing or directory / "docker-compose.yaml"
        where = path.relative_to(snapshot).as_posix()
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) if existing else None
        except (OSError, yaml.YAMLError) as exc:
            raise NetworkIsolationError(f"{where} cannot be read as YAML: {exc}") from None
        data, change = _overlay_compose(data, where)
        planned.append((path, data))
        changes[where] = change
    written = []
    for path, data in planned:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
        written.append(path.relative_to(snapshot).as_posix())
    services = sorted({s for change in changes.values() for s in change["services"]})
    return {"files": written, "mode": "none", "services": services, "changes": changes}


class DynamicSession:
    """Produces, at most once each, the Harbor runs the Docker gates read."""

    def __init__(
        self,
        ctx: TaskContext,
        *,
        work_dir: Path,
        expected_digest: str | None,
        log: Callable[[str], None] = lambda _message: None,
        relative_to: Path | None = None,
    ) -> None:
        self.ctx = ctx
        self.settings = ctx.settings
        self.task_dir = ctx.root
        self.expected_digest = expected_digest
        self.log = log
        self.relative_to = relative_to
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.run_id = f"{stamp}-{uuid.uuid4().hex[:6]}"
        self.base = (
            Path(work_dir).resolve() / "runs" / f"{_slug(ctx.files.dir_name, 40)}-{self.run_id}"
        )
        self.jobs_dir = self.base / "jobs"
        self.snapshots_dir = self.base / "snapshots"
        self.regrades_dir = self.base / "regrades"
        self.tmp_dir = self.base / "tmp"
        self.cwd = self.base / "cwd"
        self._products: dict[str, RunProduct] = {}
        self._variant_dirs: dict[str, Path] = {}
        self._batches = 0
        #: Backends that ran this session's jobs (cascadebench.harbor or harbor-cli).
        self.backends: set[str] = set()

    # ------------------------------------------------------------------ public
    def get(self, kind: str) -> RunProduct:
        """The product, raising SessionError if it is missing or failed."""
        product = self._products.get(kind)
        if product is None:
            raise SessionError(f"{kind} runs were not produced in this session")
        if product.error:
            raise SessionError(f"{kind} runs failed: {product.error}")
        return product

    def unusable(self, kinds: Iterable[str]) -> list[str]:
        """What in these products is not valid evidence: errors, and trials or regrades
        without a valid reward under ``settings.reward_key``.  A gate result that read
        any of it is never cached (review finding V10)."""
        key = self.settings.reward_key
        found: list[str] = []
        for kind in sorted(set(kinds)):
            product = self._products.get(kind)
            if product is None:
                found.append(f"{kind}: not produced")
                continue
            if product.error:
                found.append(f"{kind}: {product.error}")
            found += [
                f"{kind}: trial {t.trial_name} has no valid reward ({t.exception_type or t.status})"
                for t in product.trials
                if t.reward(key) is None
            ]
            for row in product.details.get("regrades", []):
                if row.get("rewards") is None or not row.get("reward_valid"):
                    found.append(f"{kind}: regrade of {row.get('source')} has no valid reward")
        return found

    def ensure(self, needs: Iterable[str]) -> None:
        """Produce every product in ``needs`` (and what they depend on) not produced yet."""
        wanted = set(needs)
        unknown = wanted - set(PRODUCTS)
        if unknown:
            raise ValueError(f"unknown session products: {sorted(unknown)}")
        if get_path(self.ctx.files.raw, "metadata", "correction_required") is False:
            wanted.discard("tamper")
        if "regrade" in wanted:
            wanted |= {"oracle", "controls"}
        for directory in (
            self.jobs_dir,
            self.snapshots_dir,
            self.regrades_dir,
            self.tmp_dir,
            self.cwd,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        if "oracle" in wanted and "oracle" not in self._products:
            self._products["oracle"] = self._run_task_job("oracle")
        if "nop" in wanted and "nop" not in self._products:
            self._products["nop"] = self._run_task_job("nop")
        snapshot_kinds = [
            k
            for k in ("controls", "tamper", "network", "adversary")
            if k in wanted and k not in self._products
        ]
        if snapshot_kinds:
            self._run_snapshots(snapshot_kinds)
        if "regrade" in wanted and "regrade" not in self._products:
            self._products["regrade"] = self._run_regrades()

    # ------------------------------------------------------------------ helpers
    def show(self, path: Path) -> str:
        """``path`` relative to the repository when it is inside it (as in the reports)."""
        return self._show(path)

    def _show(self, path: Path) -> str:
        if self.relative_to is not None:
            try:
                return path.resolve().relative_to(self.relative_to).as_posix()
            except ValueError:
                pass
        return str(path)

    def _job_name(self, kind: str) -> str:
        return (
            f"{self.settings.job_prefix}-{_slug(self.ctx.files.dir_name, 24)}-{kind}-{self.run_id}"
        )

    def _check_trials(
        self, outcome: _harbor.JobOutcome, expected: int, digest: str | None
    ) -> str | None:
        if outcome.timed_out:
            return f"Harbor job timed out after {self.settings.job_timeout_sec:.0f} s"
        if outcome.returncode != 0:
            tail = ""
            with contextlib.suppress(OSError):
                tail = " | ".join(outcome.log_path.read_text(errors="replace").splitlines()[-5:])
            return f"harbor exited with status {outcome.returncode}: {tail[:600]}"
        if len(outcome.trials) != expected:
            return f"expected {expected} trial(s), found {len(outcome.trials)}"
        broken = [t.trial_name for t in outcome.trials if t.status in ("incomplete", "unreadable")]
        if broken:
            return f"trial(s) without a readable result.json: {', '.join(broken)}"
        if digest is not None:
            drift = [t.trial_name for t in outcome.trials if t.task_digest != digest]
            if drift:
                return (
                    "task digest in lock.json differs from the digest computed before the run "
                    f"(the task changed during validation): {', '.join(drift)}"
                )
        return None

    def _run_task_job(self, agent: str) -> RunProduct:
        repeats = self.settings.repeats
        name = self._job_name(agent)
        if self.expected_digest is None:
            # Without Harbor's digest of the task, lock.json cannot show that the trials ran
            # the content that was hashed (and cached under); do not run what cannot be tied.
            return RunProduct(
                kind=agent,
                error="Harbor's content digest of the task could not be computed, so the "
                "trials could not be tied to the validated content",
            )
        self.log(f"  harbor: {agent} x{repeats} on {self.ctx.files.dir_name} (job {name})")
        request = JobRequest(
            task_paths=(self.task_dir,),
            agent=agent,
            job_name=name,
            jobs_dir=self.jobs_dir,
            n_concurrent=min(self.settings.n_concurrent, repeats),
            n_samples=repeats,
        )
        outcome = _harbor.run_job(
            request,
            tmp_dir=self.tmp_dir,
            cwd=self.cwd,
            timeout_s=self.settings.job_timeout_sec,
            backend=self.settings.harbor_backend,
        )
        self.backends.add(outcome.backend)
        error = self._check_trials(outcome, repeats, self.expected_digest)
        return RunProduct(
            kind=agent,
            trials=list(outcome.trials),
            job_dir=self._show(outcome.job_dir),
            error=error,
            details={"wall_s": round(outcome.wall_s, 2), "swept": list(outcome.swept_projects)},
        )

    def _snapshot(self, batch: Path, variant: str) -> Path:
        target = batch / variant
        shutil.copytree(
            self.task_dir,
            target,
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
        )
        self._variant_dirs[variant] = target
        return target

    def _with_solution(self, batch: Path, variant: str, script: Path) -> Path:
        target = self._snapshot(batch, variant)
        solution = target / "solution"
        solution.mkdir(exist_ok=True)
        solve = solution / "solve.sh"
        solve.write_bytes(script.read_bytes())
        solve.chmod(0o755)
        return target

    def _refuse_clashing_names(self, kinds: list[str]) -> list[str]:
        """Give a product with colliding script names an error and drop it from ``kinds``.

        A collision is a defect of the control set (gate T04f says which names): no snapshot is
        made and no trial runs for that product, so no result can be attributed to the wrong
        script.  Every gate that reads the product then reports the problem, uncached.
        """
        for kind, prefix, scripts in (
            ("controls", "ctl", self.ctx.control_scripts),
            ("tamper", "tamper", self.ctx.tamper_scripts),
        ):
            if kind not in kinds:
                continue
            try:
                check_variant_names(prefix, (script.stem for script in scripts()))
            except NameCollisionError as exc:
                self._products[kind] = RunProduct(kind=kind, error=f"refused to run: {exc}")
                self.log(f"  {kind}: refused to run: {exc}")
        return [kind for kind in kinds if kind not in self._products]

    def _run_snapshots(self, kinds: list[str]) -> None:
        kinds = self._refuse_clashing_names(kinds)
        if not kinds:
            return
        # A fresh dataset directory per batch, so that a later batch never re-runs earlier variants.
        self._batches += 1
        batch = self.snapshots_dir / f"batch-{self._batches}"
        batch.mkdir(parents=True)
        planned: dict[str, list[str]] = {kind: [] for kind in kinds}
        details: dict[str, dict[str, Any]] = {kind: {} for kind in kinds}
        if "controls" in kinds:
            for script in self.ctx.control_scripts():
                variant = snapshot_variant("ctl", script.stem)
                self._with_solution(batch, variant, script)
                planned["controls"].append(variant)
            details["controls"]["scripts"] = [self._show(p) for p in self.ctx.control_scripts()]
        if "tamper" in kinds:
            for script in self.ctx.tamper_scripts():
                variant = snapshot_variant("tamper", script.stem)
                self._with_solution(batch, variant, script)
                planned["tamper"].append(variant)
            details["tamper"]["scripts"] = [p.name for p in self.ctx.tamper_scripts()]
        if "adversary" in kinds:
            sources = self.ctx.files.artifact_sources()
            if not sources:
                details["adversary"]["unsupported"] = (
                    "the task declares no artifact, so nothing is collected from the agent container"
                )
            else:
                size = self.settings.artifact_adversary_bytes
                target = self._snapshot(batch, "adv-sparse")
                solve = target / "solution" / "solve.sh"
                solve.parent.mkdir(exist_ok=True)
                solve.write_text(adversary_script(sources[0], size), encoding="utf-8")
                solve.chmod(0o755)
                planned["adversary"].append("adv-sparse")
                details["adversary"].update(artifact=sources[0], bytes=size)
        if "network" in kinds:
            target = self._snapshot(batch, "net-none")
            try:
                details["network"]["overlay"] = isolate_network(target)
                planned["network"].append("net-none")
            except NetworkIsolationError as exc:
                # Not run at all: T08c reports not_run with this reason, never pass.
                details["network"]["unsupported"] = str(exc)
                shutil.rmtree(target, ignore_errors=True)
                self._variant_dirs.pop("net-none", None)
        variants = [v for kind in kinds for v in planned[kind]]
        if not variants:
            for kind in kinds:
                self._products[kind] = RunProduct(kind=kind, details=details[kind])
            return
        name = self._job_name("snap")
        self.log(f"  harbor: oracle on {len(variants)} snapshot(s) {variants} (job {name})")
        request = JobRequest(
            task_paths=tuple(batch / v for v in variants),
            agent="oracle",
            job_name=name,
            jobs_dir=self.jobs_dir,
            n_concurrent=min(self.settings.n_concurrent, len(variants)),
            n_samples=1,
        )
        outcome = _harbor.run_job(
            request,
            tmp_dir=self.tmp_dir,
            cwd=self.cwd,
            timeout_s=self.settings.job_timeout_sec,
            backend=self.settings.harbor_backend,
        )
        self.backends.add(outcome.backend)
        error = self._check_trials(outcome, len(variants), None)
        by_variant: dict[str, list[TrialRecord]] = {v: [] for v in variants}
        for trial in outcome.trials:
            variant = Path(trial.task_path or "").name
            if variant in by_variant:
                by_variant[variant].append(trial)
        if error is None:
            missing = [v for v, trials in by_variant.items() if len(trials) != 1]
            if missing:
                error = f"no trial for snapshot(s): {', '.join(missing)}"
        for kind in kinds:
            if not planned[kind] and details[kind].get("unsupported"):
                self._products[kind] = RunProduct(kind=kind, details=details[kind])
                continue
            own = {v: by_variant[v] for v in planned[kind]}
            self._products[kind] = RunProduct(
                kind=kind,
                trials=[t for trials in own.values() for t in trials],
                variants=own,
                job_dir=self._show(outcome.job_dir),
                error=error,
                details={**details[kind], "wall_s": round(outcome.wall_s, 2)},
            )

    def _run_regrades(self) -> RunProduct:
        key = self.settings.reward_key
        sources: list[tuple[str, TrialRecord, Path]] = []
        oracle = self._products.get("oracle")
        if oracle and not oracle.error:
            first = next((t for t in oracle.trials if t.reward(key) is not None), None)
            if first is not None:
                sources.append(("oracle", first, self.task_dir))
        controls = self._products.get("controls")
        if controls and not controls.error:
            for variant, trials in sorted(controls.variants.items()):
                trial = next((t for t in trials if t.reward(key) is not None), None)
                if trial is not None:
                    sources.append((variant, trial, self._variant_dirs[variant]))
                    break
        jobs = [
            (label, trial, task, index)
            for label, trial, task in sources
            for index in range(self.settings.regrade_repeats)
        ]
        if not jobs:
            return RunProduct(kind="regrade", error="no trial with a valid reward to regrade")
        self.log(f"  harbor: {len(jobs)} regrade(s) of {[s[0] for s in sources]}")

        def regrade(job: tuple[str, TrialRecord, Path, int]) -> dict[str, Any]:
            label, trial, task, index = job
            name = f"{self.settings.job_prefix}-rg-{_slug(label, 16)}-{index}-{self.run_id}"
            outcome = _harbor.regrade_trial(
                Path(trial.trial_dir),
                task,
                out_dir=self.regrades_dir,
                trial_name=name,
                tmp_dir=self.tmp_dir,
                cwd=self.cwd,
                timeout_s=self.settings.job_timeout_sec,
            )
            regraded = outcome.trial
            return {
                "source": label,
                "source_trial": trial.trial_name,
                "source_rewards": dict(trial.rewards or {}),
                "index": index,
                "returncode": outcome.returncode,
                "timed_out": outcome.timed_out,
                "rewards": dict(regraded.rewards or {}) if regraded and regraded.rewards else None,
                "reward_valid": bool(regraded and regraded.reward_valid),
                "exception_type": regraded.exception_type if regraded else None,
                "error": None if regraded else outcome.log_tail[-400:],
            }

        workers = max(1, min(self.settings.n_concurrent, len(jobs)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(regrade, jobs))
        return RunProduct(
            kind="regrade",
            details={"regrades": results, "sources": [s[0] for s in sources]},
        )


def summarize_trials(trials: Iterable[TrialRecord], key: str) -> list[dict[str, Any]]:
    """Compact, JSON-friendly view of trials for gate evidence."""
    rows = []
    for t in trials:
        durations: Mapping[str, float | None] = t.durations
        rows.append(
            {
                "trial": t.trial_name,
                "reward": t.reward(key),
                "reward_valid": t.reward_valid,
                "exception": t.exception_type,
                "agent_s": _round(durations.get("agent_execution")),
                "verifier_s": _round(durations.get("verifier")),
                "env_setup_s": _round(durations.get("environment_setup")),
            }
        )
    return rows


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 2)
