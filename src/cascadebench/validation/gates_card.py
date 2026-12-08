"""Gates B06 and B07: the benchmark card's split, contamination and versioning declarations.

A *card* gate compares a declaration (``configs/benchmark/cascadebench.toml``, ``card.py``) with the
evidence it is about: the generation manifests next to the tasks of the set under test, the tasks'
own files, the repository, its tests and its changelog.  A gate that only read the declaration would
pass whatever it said, so every claim here is checked against a second source, and the sources are
the framework's own checks (``verify_manifest``, ``canary_policy``, ``git_ignored``) wherever one
exists.  Gates B08 and B09 are in ``gates_environment.py``; the helpers are shared.

What these gates are: **consistency checks of a declaration with files**.  They do not show that a
held-out design is scientifically adequate, that a canary protects anything, or that a changelog
entry is truthful; ``docs/VALIDATION.md`` section 8 says so next to each gate.

A set that holds no generated task (no ``[metadata.generator]`` in any task) is ``not_run``: there is
nothing to compare the card with, and a missing comparison is never a pass.
"""

from __future__ import annotations

import fnmatch
import json
import re
import subprocess
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from cascadebench.generate.manifest import Manifest, ManifestError, load_manifest
from cascadebench.generate.splits import (
    SecretStore,
    git_ignored,
    held_out_commitment,
    seed_fingerprint,
)
from cascadebench.validation import _harbor
from cascadebench.validation.card import (
    DEFAULT_CARD_PATH,
    BenchmarkCard,
    CardError,
    card_digest,
    missing_paths,
    read_card,
)
from cascadebench.validation.contexts import BenchmarkContext, TaskContext
from cascadebench.validation.gates_static import canary_policy, no_answer_in_environment
from cascadebench.validation.model import GateResult, Level, Status, gate
from cascadebench.validation.sources import sources
from cascadebench.validation.taskfiles import TaskFiles, get_path
from cascadebench.validation.versioning import (
    changelog_problems,
    family_pins,
    framework_pins,
    parse_changelog,
)

__all__ = [
    "CardEvidence",
    "Findings",
    "TaskRecord",
    "card_key",
    "generated_tasks",
    "load_card_evidence",
    "manifest_of",
]

BENCH = Level.BENCHMARK
#: Shortest seed (in characters) a leak scan looks for: an instance seed has 19 or 20 digits.
_MIN_SEED_CHARS: Final = 12
#: Most problems quoted in the one-line message of a failed gate (all are in the evidence).
_QUOTED: Final = 3


# =========================================================================== shared helpers


@dataclass
class Findings:
    """The checks of one gate: each recorded with its outcome, failures and warnings separated."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def check(
        self, name: str, ok: bool, problem: str, *, warn: bool = False, fact: str = ""
    ) -> bool:
        """Record one check.

        ``problem`` is what is wrong and is shown only when ``ok`` is false (a problem, or a
        warning when ``warn``); ``fact`` is what was found when it holds (optional).
        """
        row: dict[str, Any] = {"check": name, "ok": ok}
        if not ok:
            row["detail"] = problem
            (self.warnings if warn else self.problems).append(f"{name}: {problem}")
        elif fact:
            row["detail"] = fact
        self.rows.append(row)
        return ok

    def result(self, passed: str, **evidence: Any) -> GateResult:
        """``fail`` on a problem, ``warn`` on a warning, else ``pass`` with the message ``passed``."""
        data = {
            **evidence,
            "checks": self.rows,
            "problems": self.problems,
            "warnings": self.warnings,
        }
        if self.problems:
            return GateResult.failed(_summary(self.problems), **data)
        if self.warnings:
            return GateResult.warned(_summary(self.warnings), **data)
        return GateResult.passed(passed, **data)


def _summary(items: Sequence[str]) -> str:
    head = "; ".join(items[:_QUOTED])
    more = f" (and {len(items) - _QUOTED} more)" if len(items) > _QUOTED else ""
    return f"{len(items)} finding(s): {head}{more}"


@dataclass(frozen=True)
class CardEvidence:
    """The card a gate read, and what a report records about it."""

    card: BenchmarkCard
    root: Path
    shown: str
    sha256: str

    def evidence(self) -> dict[str, Any]:
        return {"card": self.shown, "card_sha256": self.sha256}


def card_key(ctx: BenchmarkContext) -> dict[str, Any]:
    """Cache-key material of the card gates: which card, and the SHA-256 of its bytes."""
    path = _card_path(ctx)
    if path is None or not path.is_file():
        return {"card": None}
    return {"card": ctx.shown(path), "sha256": card_digest(path)}


def _card_path(ctx: BenchmarkContext) -> Path | None:
    if ctx.card is not None:
        return Path(ctx.card)
    return None if ctx.root is None else Path(ctx.root) / DEFAULT_CARD_PATH


def load_card_evidence(
    ctx: BenchmarkContext, sections: Sequence[str]
) -> tuple[CardEvidence | None, GateResult | None]:
    """The card (and the paths of ``sections`` checked to exist), or the result to return.

    No repository root is ``not_run`` (nothing can be located).  A missing, unreadable or invalid
    card, or a path it names that does not exist, is ``fail``: a benchmark that declares nothing,
    or declares what is not there, has not met the gate.
    """
    path = _card_path(ctx)
    if ctx.root is None or path is None:
        return None, GateResult.skipped(
            "no repository root is known, so the benchmark card and the files it names "
            "cannot be located"
        )
    root = Path(ctx.root)
    shown = ctx.shown(path)
    if not path.is_file():
        return None, GateResult.failed(
            f"there is no benchmark card at {shown}: the benchmark declares nothing to check",
            card=shown,
        )
    try:
        card = read_card(path)
    except CardError as exc:
        return None, GateResult.failed(
            f"the benchmark card {shown} is invalid: {_summary(exc.problems)}",
            card=shown,
            problems=exc.problems,
        )
    evidence = CardEvidence(card, root, shown, card_digest(path))
    missing = missing_paths(card, root, sections)
    if missing:
        return None, GateResult.failed(
            f"{len(missing)} path(s) the card names are not in the repository: "
            + "; ".join(missing[:_QUOTED]),
            **evidence.evidence(),
            problems=missing,
        )
    return evidence, None


@dataclass(frozen=True)
class TaskRecord:
    """One task of the set with the manifest that describes it."""

    files: TaskFiles
    generator: Mapping[str, Any] | None
    manifest_path: Path | None
    manifest: Manifest | None
    manifest_error: str | None

    @property
    def name(self) -> str:
        return self.files.dir_name

    @property
    def family(self) -> str | None:
        value = (self.generator or {}).get("family")
        return value if isinstance(value, str) else None

    @property
    def record(self) -> Any | None:
        return None if self.manifest is None else self.manifest.record(self.name)


def manifest_of(files: TaskFiles) -> Path:
    """Where the generation framework puts a task's manifest: ``<root>/manifest.json``."""
    return files.root.parent.parent / "manifest.json"


def generated_tasks(ctx: BenchmarkContext) -> tuple[list[TaskRecord], list[TaskRecord]]:
    """``(generated, foreign)``: the tasks of the set with and without a ``[metadata.generator]``.

    Each is paired with its manifest (loaded once per path; a manifest that is missing or fails its
    digest is recorded as an error, never skipped).
    """
    cache: dict[Path, tuple[Manifest | None, str | None]] = {}
    generated: list[TaskRecord] = []
    foreign: list[TaskRecord] = []
    for files in ctx.tasks:
        meta = get_path(files.raw, "metadata", "generator")
        path = manifest_of(files)
        if path not in cache:
            try:
                cache[path] = (load_manifest(path), None) if path.is_file() else (None, "missing")
            except ManifestError as exc:
                cache[path] = (None, str(exc)[:300])
        manifest, error = cache[path]
        record = TaskRecord(
            files, meta if isinstance(meta, Mapping) else None, path, manifest, error
        )
        (generated if isinstance(meta, Mapping) else foreign).append(record)
    return generated, foreign


def _no_generated_task(ctx: BenchmarkContext, foreign: Sequence[TaskRecord]) -> GateResult:
    return GateResult.skipped(
        "no evidence: no task of the set records a generator ([metadata.generator]), so the card "
        "cannot be compared with any manifest",
        tasks=[record.name for record in foreign],
    )


def _manifest_groups(records: Sequence[TaskRecord]) -> dict[Path, list[TaskRecord]]:
    groups: dict[Path, list[TaskRecord]] = defaultdict(list)
    for record in records:
        if record.manifest_path is not None:
            groups[record.manifest_path].append(record)
    return dict(sorted(groups.items()))


def _tracked_files(root: Path) -> list[str] | None:
    """Files git tracks (committed or staged) below ``root``; None when git cannot say."""
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return [item for item in done.stdout.decode("utf-8", "replace").split("\0") if item]


def _tracked_match(path: str, pattern: str) -> bool:
    """Whether a tracked path is covered by a card pattern.

    A pattern ending in ``/`` is a directory below the repository root; one with a ``/`` inside is
    a glob on the whole path; any other is a glob on the file name wherever the file is.
    """
    if pattern.endswith("/"):
        return path.startswith(pattern)
    if "/" in pattern:
        return fnmatch.fnmatchcase(path, pattern)
    return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern)


def _tracked_containing(root: Path, needles: Sequence[str], scratch: Path) -> list[str] | None:
    """Tracked text files that contain any of ``needles`` (paths only); None if git could not."""
    scratch.mkdir(parents=True, exist_ok=True)
    patterns = scratch / "needles.txt"
    patterns.write_text("\n".join(needles) + "\n", encoding="utf-8")
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "grep", "-l", "-I", "-F", "-f", str(patterns)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        patterns.unlink(missing_ok=True)
    if done.returncode == 1:
        return []
    if done.returncode != 0:
        return None
    return sorted(line for line in done.stdout.splitlines() if line)


def _agent_visible(files: TaskFiles) -> Iterator[tuple[str, str]]:
    """``(name, text)`` of what the agent can read: the stripped instruction and environment/."""
    for name in files.instruction_files():
        yield name, _harbor.strip_canary(files.read_text(name) or "")
    for name in files.files_under("environment"):
        yield name, (files.read_bytes(name) or b"").decode("utf-8", "replace")


class _Store:
    """The owner's secret store, read only: its salt and secret master seeds are never shown."""

    def __init__(self, path: Path) -> None:
        self.error: str | None = None
        self._store: SecretStore | None = None
        try:
            store = SecretStore(path, require_ignored=False)
            if not store.exists():
                self.error = "no secret store at the path given"
            else:
                store.salt(create=False)  # a store that cannot be read fails here
                self._store = store
        except Exception as exc:  # a name without .key, invalid JSON, another format
            self.error = f"the secret store cannot be read ({type(exc).__name__})"

    @property
    def salt(self) -> str | None:
        return None if self._store is None else self._store.salt(create=False)

    def seed(self, label: str) -> int | None:
        if self._store is None:
            return None
        try:
            return self._store.master_seed(label)
        except Exception:
            return None


def _task_context(ctx: BenchmarkContext, files: TaskFiles) -> TaskContext:
    return TaskContext(
        files=files,
        settings=ctx.settings,
        controls_dir=None,
        tamper_dir=ctx.work_dir,
        work_dir=ctx.work_dir,
    )


# =========================================================================== B06


_B06_WHAT = (
    "The benchmark card's split and contamination declarations agree with the evidence. If the "
    "card declares a held-out split, every manifest of the set records the declared held-out "
    "fraction, held-out instances with a commitment, and no public master seed behind a held-out "
    "split; if it declares public seeds only, every manifest holds public instances only. In both "
    "cases: the canary text and GUID of the card are the framework's and the validation settings', "
    "every task of the set passes the canary policy (T15a) and holds none of its own tests or "
    "solution in its build inputs (T07a), no task's agent-visible file holds an "
    "instance seed, a full manifest with held-out instances sits where git ignores it, no tracked "
    "file holds a held-out instance's seed or digest (nor, when the owner gives the secret store, "
    "the secret master seed), none of the card's never-committed paths is tracked, the "
    "contamination documents the card names exist and state the plan, and the card holds no "
    "secret-looking value."
)
_B06_HOW = (
    "Read the card; load every manifest next to the tasks (digest checked by load_manifest) and "
    "compare its config, master seeds, splits and held-out record with the declaration; run the "
    "T15a and T07a checks on every task (reused, not copied); search each task's agent-visible "
    "files and, "
    "with git grep, the tracked files for the instance seeds of held-out instances (the findings "
    "name paths, never values); git ls-files against the card's never-committed patterns; "
    "git check-ignore (the framework's git_ignored) for a full manifest with held-out instances "
    "and for held-out task directories. With the owner's secret store (--secrets) the gate also "
    "recomputes the held-out commitment and searches for the secret master seed itself; without "
    "it the commitment is a warning and no secret seed value can be searched for. A "
    "manifest-less task of a set that has manifests fails; a set with no generated task is "
    "not_run. Consistency of a declaration with files only: the gate does not judge whether the "
    "held-out design is adequate."
)


def _split_problems(
    card: BenchmarkCard,
    manifest: Manifest,
    shown: str,
    findings: Findings,
    store: _Store | None = None,
) -> dict[str, Any]:
    """Compare one manifest with the split policy; returns the facts for the evidence."""
    policy = card.split
    held = [r for r in manifest.instances if r.split == "held-out"]
    seeds = manifest.master_seeds
    fraction = manifest.config.held_out_fraction
    row = {
        "manifest": shown,
        "view": manifest.view,
        "instances": len(manifest.instances),
        "held_out_listed": len(held),
        "held_out_count": manifest.held_out.count,
        "held_out_fraction": fraction,
        "commitment": manifest.held_out.commitment is not None,
        "master_seeds": {
            name: ("public" if rec.public else "secret") for name, rec in seeds.items()
        },
    }
    if policy.policy == "public-seeds-only":
        findings.check(
            "split-public-only",
            fraction == 0.0 and manifest.held_out.count == 0 and not held,
            f"{shown}: the card declares public seeds only, the manifest has held-out fraction "
            f"{fraction}, {manifest.held_out.count} held-out instance(s) and "
            f"{len(held)} listed",
        )
        findings.check(
            "split-no-secret-seed",
            all(rec.public for rec in seeds.values()),
            f"{shown}: the card declares public seeds only, the manifest uses a secret master "
            "seed (held-out machinery is in use)",
        )
        return row
    findings.check(
        "split-fraction",
        fraction == policy.held_out_fraction,
        f"{shown}: the card declares held-out fraction {policy.held_out_fraction}, the manifest "
        f"records {fraction}",
    )
    findings.check(
        "split-has-held-out",
        manifest.held_out.count > 0 and manifest.held_out.commitment is not None,
        f"{shown}: a held-out split is declared but the manifest has "
        f"{manifest.held_out.count} held-out instance(s) and no commitment to them",
    )
    behind_public = sorted(
        {r.master_seed for r in held if r.master_seed in seeds and seeds[r.master_seed].public}
    )
    findings.check(
        "split-seed-is-secret",
        not behind_public,
        f"{shown}: held-out instances come from public master seed(s) {behind_public}: anyone "
        "can regenerate them",
    )
    if manifest.held_out.count:
        salt = store.salt if store is not None and store.error is None else None
        recomputable = (
            manifest.view == "full" and salt is not None
        )  # a public view lists no digests
        row["commitment_recomputed"] = recomputable
        if recomputable and salt is not None:
            findings.check(
                "split-commitment-verifies",
                held_out_commitment([r.tree_digest for r in held], salt)
                == manifest.held_out.commitment,
                f"{shown}: the held-out commitment is not the commitment to the manifest's "
                "held-out instances under the secret store's salt",
            )
        else:
            findings.check(
                "split-commitment-not-recomputed",
                False,
                f"{shown}: the held-out commitment was not recomputed (give the secret store with "
                "--secrets: a gate without the salt cannot, and a public manifest lists no "
                "held-out digests; `verify_held_out_reveal` checks it after the reveal)",
                warn=True,
            )
    return row


def _store_values(manifest: Manifest, shown: str, store: _Store, findings: Findings) -> set[str]:
    """The secret master seeds of ``manifest`` held by the store, as text to search for.

    The store must be the one that made the manifest (its seed fingerprints must match); the
    values are returned for a search and are never put into a message or the evidence.
    """
    values: set[str] = set()
    salt = store.salt
    for label, record in sorted(manifest.master_seeds.items()):
        if record.public:
            continue
        value = store.seed(label)
        if value is None:
            findings.check(
                "store-holds-the-seed",
                False,
                f"{shown}: the secret store does not hold master seed {label!r}, so it cannot "
                "be searched for",
                warn=True,
            )
            continue
        findings.check(
            "store-matches-the-manifest",
            salt is not None and seed_fingerprint(label, value, salt) == record.fingerprint,
            f"{shown}: the store's master seed {label!r} is not the one this manifest was made "
            "with (wrong store, or another salt)",
        )
        text = str(value)
        if len(text) >= _MIN_SEED_CHARS:
            values.add(text)
        else:
            findings.check(
                "seed-is-searchable",
                False,
                f"master seed {label!r} is shorter than {_MIN_SEED_CHARS} characters: a search "
                "for it would match unrelated text, so none is made",
                warn=True,
            )
    return values


def _private_location(
    manifest: Manifest, manifest_path: Path, records: Sequence[TaskRecord], findings: Findings
) -> None:
    """A full manifest with held-out instances, and held-out task directories, must be ignored."""
    held_here = [r for r in records if r.record is not None and r.record.split == "held-out"]
    if manifest.view == "full" and manifest.held_out.count:
        findings.check(
            "private-manifest",
            git_ignored(manifest_path) is not False,
            f"{manifest_path.name} lists held-out instances (their seeds) but git would track it",
        )
    for record in held_here:
        findings.check(
            "private-held-out-task",
            git_ignored(record.files.root) is not False,
            f"held-out task {record.name} is in a location git would track",
        )


def _seed_leaks(
    records: Sequence[TaskRecord], held_seeds: Mapping[Path, set[str]]
) -> list[dict[str, Any]]:
    """Agent-visible files that hold the task's own instance seed or a held-out seed."""
    leaks: list[dict[str, Any]] = []
    for record in records:
        own = (record.generator or {}).get("instance_seed")
        needles = {s for s in held_seeds.get(record.manifest_path or Path(), set())}
        if isinstance(own, str) and len(own) >= _MIN_SEED_CHARS:
            needles.add(own)
        for name, text in _agent_visible(record.files):
            if any(needle in text for needle in needles):
                leaks.append({"task": record.name, "file": name})
    return leaks


def _canary_text_matches(card: BenchmarkCard, ctx: BenchmarkContext, findings: Findings) -> None:
    from cascadebench.generate._pure import CANARY_GUID, DEFAULT_CANARY_TEXT

    declared = card.contamination
    findings.check(
        "canary-is-the-frameworks",
        declared.canary_guid == CANARY_GUID and declared.canary_text == DEFAULT_CANARY_TEXT,
        "the card's canary text or GUID is not the generation framework's default "
        "(cascadebench.generate._pure)",
    )
    findings.check(
        "canary-is-the-validation-setting",
        declared.canary_guid == ctx.settings.canary_guid,
        "the card's canary GUID is not the one the validation settings require (T15a)",
    )


def _documents_state_the_plan(root: Path, card: BenchmarkCard, findings: Findings) -> None:
    text = "\n".join(
        (root / path).read_text(encoding="utf-8", errors="replace").lower()
        for path in card.contamination.documents
    )
    findings.check(
        "documents-state-the-canary",
        card.contamination.canary_guid.lower() in text,
        "none of the contamination documents contains the canary GUID",
    )
    findings.check(
        "documents-state-the-split",
        bool(re.search(r"held[- ]out", text)),
        "none of the contamination documents mentions the held-out split",
    )
    decision = (root / card.split.decision_document).read_text(encoding="utf-8", errors="replace")
    findings.check(
        "decision-is-recorded",
        card.split.decision_id in decision,
        f"{card.split.decision_id} is not in {card.split.decision_document}",
    )


@gate(
    "B06",
    "held-out split and contamination plan",
    level=BENCH,
    rigor="B6",
    sources=sources("B6"),
    version=2,
    what=_B06_WHAT,
    how=_B06_HOW,
    settings_keys=("canary_guid", "canary_required"),
    extra_key=card_key,
)
def held_out_and_contamination(ctx: BenchmarkContext) -> GateResult:
    loaded, early = load_card_evidence(ctx, ("split", "contamination"))
    if early is not None or loaded is None:
        return early or GateResult.skipped("no card")
    card, root = loaded.card, loaded.root
    generated, foreign = generated_tasks(ctx)
    findings = Findings()
    store = _Store(Path(ctx.secrets)) if ctx.secrets is not None else None
    if store is not None and store.error is not None:
        findings.check("secret-store-usable", False, store.error)
    _canary_text_matches(card, ctx, findings)
    _documents_state_the_plan(root, card, findings)
    tracked = _tracked_files(root)
    if tracked is None:
        findings.check(
            "never-committed",
            False,
            "git cannot list the tracked files here, so the card's never-committed paths and "
            "the tracked files were not checked",
            warn=True,
        )
    else:
        for pattern in card.contamination.never_committed:
            hits = [path for path in tracked if _tracked_match(path, pattern)]
            findings.check(
                "never-committed",
                not hits,
                f"{len(hits)} tracked file(s) match {pattern!r}, which the card says is never "
                f"committed: {', '.join(hits[:_QUOTED])}",
            )
    for record in foreign if generated else []:
        findings.check(
            "task-has-a-manifest",
            False,
            f"{record.name} records no generator: its split and seed provenance cannot be shown",
        )
    manifests: list[dict[str, Any]] = []
    held_seeds: dict[Path, set[str]] = {}
    held_digests: set[str] = set()
    for path, records in _manifest_groups(generated).items():
        manifest = records[0].manifest
        shown = ctx.shown(path)
        if manifest is None:
            findings.check(
                "manifest-loads",
                False,
                f"{shown}: {records[0].manifest_error}; every task of the set needs the "
                "manifest its generator wrote",
            )
            continue
        usable = store if store is not None and store.error is None else None
        manifests.append(_split_problems(card, manifest, shown, findings, usable))
        findings.check(
            "manifest-canary",
            manifest.config.canary is not None
            and manifest.config.canary.text == card.contamination.canary_text,
            f"{shown}: the manifest's canary is not the one the card declares",
        )
        _private_location(manifest, path, records, findings)
        held = [r for r in manifest.instances if r.split == "held-out"]
        secret = _store_values(manifest, shown, usable, findings) if usable is not None else set()
        held_seeds[path] = {r.instance_seed for r in held} | secret
        held_digests |= {r.tree_digest for r in held}
        for record in records:
            findings.check(
                "task-in-manifest",
                record.record is not None,
                f"{record.name} is not listed in {shown}",
            )
    tasks = []
    for record in generated:
        context = _task_context(ctx, record.files)
        verdict = canary_policy(context)
        findings.check(
            "task-canary",
            verdict.status is not Status.FAIL,
            f"{record.name}: {verdict.message}",
        )
        answers = no_answer_in_environment(context)
        findings.check(
            "task-no-answer-in-build-inputs",
            answers.status is not Status.FAIL,
            f"{record.name}: {answers.message}",
        )
        tasks.append(
            {
                "task": record.name,
                "family": record.family,
                "split": None if record.record is None else record.record.split,
                "canary": verdict.status.value,
                "answers_in_build_inputs": answers.status.value,
            }
        )
    leaks = _seed_leaks(generated, held_seeds)
    findings.check(
        "no-seed-in-agent-visible-files",
        not leaks,
        f"{len(leaks)} agent-visible file(s) hold an instance seed: "
        + ", ".join(f"{leak['task']}/{leak['file']}" for leak in leaks[:_QUOTED]),
    )
    needles = sorted({seed for seeds in held_seeds.values() for seed in seeds} | held_digests)
    scan = "nothing to search for: no held-out instance in the set's manifests"
    if needles and tracked is not None:
        hits = _tracked_containing(root, needles, ctx.work_dir / "b06")
        if hits is None:
            findings.check(
                "no-held-out-seed-in-tracked-files",
                False,
                "git grep did not run, so the tracked files were not searched for held-out seeds",
                warn=True,
            )
            scan = "git grep did not run"
        else:
            findings.check(
                "no-held-out-seed-in-tracked-files",
                not hits,
                f"{len(hits)} tracked file(s) hold a seed or digest of a held-out instance, or a "
                "secret master seed: " + ", ".join(hits[:_QUOTED]),
            )
            scan = f"{len(needles)} held-out seed(s), digest(s) and secret master seed(s) searched"
    if not generated and not findings.problems:
        return _no_generated_task(ctx, foreign)
    return findings.result(
        f"the {card.split.policy} declaration agrees with {len(manifests)} manifest(s) and "
        f"{len(generated)} task(s): canary present, no instance seed in an agent-visible or "
        "tracked file",
        **loaded.evidence(),
        policy=card.split.policy,
        manifests=manifests,
        tasks=tasks,
        seed_leaks=leaks,
        held_out_search=scan,
        secret_store="given" if store is not None else "not given",
        tracked_files=None if tracked is None else len(tracked),
    )


# =========================================================================== B07


_B07_WHAT = (
    "Versions are recorded, agree and are under change control. Every task of the set records its "
    "generator family and family version in task.toml (and [task].version equals it); the "
    "manifests of the set verify (the framework's verify_manifest: digests, regeneration, "
    "commitment); every family the set uses is declared by the card, and its code version, the "
    "version in its manifest records and tasks, the version pinned by its golden-pin test "
    "(found in tests/generate by its content) and its changelog entry all equal the declared "
    "version (a draft family only warns); the same for the generation framework; the changelog "
    "has an entry for the benchmark version; and no instance that a results file says was run "
    "lacks its used-marker."
)
_B07_HOW = (
    "Read the card, tasks, manifests (verify_manifest, one regeneration per manifest), the family "
    "registry (code versions), tests/generate (module-level VERSION constants and the assertions "
    "on them), docs/CHANGELOG.md ('## <unit> <version>' headings) and the results.jsonl files "
    "matched by the card's results_glob (task_name against the manifests' used-markers). Evidence "
    "lists each family with every version found. The framework's version is not in task.toml (only "
    "in the manifest), so it is compared there. A set with no generated task is not_run. A "
    "changed verifier triggering a regrade is not checked here."
)


def _entry_exists(entries: Sequence[Any], unit: str, version: str) -> bool:
    return any(e.unit == unit and e.version == version and e.body.strip() for e in entries)


def _code_family(name: str) -> tuple[str | None, str | None, str | None]:
    """``(version, class name, error)`` of a family in the registry."""
    from cascadebench.generate import get_family

    try:
        family = get_family(name)
    except Exception as exc:
        return None, None, f"{type(exc).__name__}: {exc}"
    return family.version, type(family).__name__, None


def _family_findings(
    ctx: CardEvidence,
    entries: Sequence[Any],
    generated: Sequence[TaskRecord],
    findings: Findings,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    in_set = {r.family for r in generated}
    for decl in ctx.card.families:
        strict = decl.status != "draft"
        if not strict and decl.name not in in_set:
            # A draft family is not part of any claim: it is judged only when a task of it is
            # in the set under test, and the row says it was not.
            rows.append({"family": decl.name, "status": decl.status, "declared": decl.version,
                         "in_set": False, "evaluated": False})  # fmt: skip
            continue
        code, class_name, error = _code_family(decl.name)
        row: dict[str, Any] = {
            "family": decl.name,
            "status": decl.status,
            "declared": decl.version,
            "code": code,
            "in_set": decl.name in in_set,
            "evaluated": True,
        }
        rows.append(row)
        for named in (decl.golden_pin, decl.design_document):
            findings.check(
                "family-paths-exist",
                (ctx.root / named).exists(),
                f"{decl.name}: the card names {named}, which is not in the repository",
                warn=not strict,
            )
        if code is None:
            findings.check(
                "family-registered",
                False,
                f"{decl.name} is not in the family registry: {error}",
                warn=not strict,
            )
            continue
        findings.check(
            "family-code-version",
            code == decl.version,
            f"{decl.name}: the card declares {decl.version}, the code is {code}",
            warn=not strict,
        )
        pins = family_pins(ctx.root, class_name or "", decl.name)
        row["pins"] = [{"file": p.file, "version": p.version, "asserted": p.asserted} for p in pins]
        findings.check(
            "family-has-a-golden-pin",
            bool(pins),
            f"{decl.name}: no test in tests/generate pins this family's version "
            "(a golden test with a VERSION constant)",
            warn=not strict,
        )
        findings.check(
            "family-card-names-its-pin",
            not pins or decl.golden_pin in {p.file for p in pins},
            f"{decl.name}: the card names {decl.golden_pin}, which does not pin it "
            f"(found: {', '.join(p.file for p in pins)})",
            warn=not strict,
        )
        findings.check(
            "family-pin-version",
            all(p.version == code and p.asserted for p in pins),
            f"{decl.name}: a golden pin records "
            f"{', '.join(sorted({p.version for p in pins}))} or never asserts it; the code is {code}",
            warn=not strict,
        )
        findings.check(
            "family-changelog",
            _entry_exists(entries, decl.name, code),
            f"{decl.name} {code}: no entry in {ctx.card.versioning.changelog}",
            warn=not strict,
        )
        seen = {
            (r.generator or {}).get("family_version") for r in generated if r.family == decl.name
        }
        row["versions_in_tasks"] = sorted(str(v) for v in seen)
        findings.check(
            "family-tasks-version",
            seen <= {decl.version},
            f"{decl.name}: tasks of the set are version(s) {sorted(map(str, seen))}, the card "
            f"declares {decl.version}",
            warn=not strict,
        )
    return rows


def _task_findings(
    ctx: CardEvidence, generated: Sequence[TaskRecord], code_framework: str, findings: Findings
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for task in generated:
        meta = task.generator or {}
        family = meta.get("family")
        version = meta.get("family_version")
        declared = ctx.card.family(family) if isinstance(family, str) else None
        task_version = get_path(task.files.raw, "task", "version")
        row = {"task": task.name, "family": family, "family_version": version,
               "task_version": task_version}  # fmt: skip
        rows.append(row)
        findings.check(
            "task-family-declared",
            declared is not None,
            f"{task.name}: family {family!r} is not declared by the card",
        )
        findings.check(
            "task-records-version",
            isinstance(version, str) and task_version == version,
            f"{task.name}: [metadata.generator] family_version {version!r} and [task].version "
            f"{task_version!r} must be the same semantic version",
        )
        record = task.record
        if record is None:
            continue  # reported by the manifest check
        findings.check(
            "task-matches-its-manifest-record",
            record.family == family
            and record.family_version == version
            and record.index == meta.get("index")
            and record.instance_seed == meta.get("instance_seed"),
            f"{task.name}: task.toml and the manifest record disagree on family, version, index "
            "or instance seed",
        )
        findings.check(
            "task-framework-version",
            record.framework_version == code_framework,
            f"{task.name}: generated by framework {record.framework_version}, the code is "
            f"{code_framework}",
        )
    return rows


def _results_unmarked(
    ctx: BenchmarkContext, card: BenchmarkCard, groups: Mapping[Path, Sequence[TaskRecord]]
) -> tuple[list[str], dict[str, int]]:
    """Instances that a results file says were run, in the set's manifests, without a marker."""
    assert ctx.root is not None
    root = Path(ctx.root)
    run: dict[str, set[str]] = defaultdict(set)
    files = sorted(root.glob(card.versioning.results_glob))
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            name = row.get("task_name") if isinstance(row, dict) else None
            if isinstance(name, str):
                run[name.rsplit("/", 1)[-1]].add(ctx.shown(path))
    unmarked: list[str] = []
    for manifest_path, records in groups.items():
        manifest = records[0].manifest
        if manifest is None:
            continue
        for item in manifest.instances:
            if item.name not in run:
                continue
            marker = manifest_path.parent / "used" / f"{item.name}.json"
            if not (item.used or marker.exists()):
                unmarked.append(f"{item.name} (run in {sorted(run[item.name])[0]})")
    return unmarked, {"results_files": len(files), "instances_run": len(run)}


def _verify_manifests(
    ctx: BenchmarkContext, groups: Mapping[Path, Sequence[TaskRecord]], findings: Findings
) -> list[dict[str, Any]]:
    from cascadebench.generate.verify import verify_manifest

    rows: list[dict[str, Any]] = []
    for path, records in groups.items():
        manifest = records[0].manifest
        shown = ctx.shown(path)
        if manifest is None:
            findings.check(
                "manifest-verifies",
                False,
                f"{shown}: {records[0].manifest_error}",
            )
            continue
        report = verify_manifest(manifest, out_root=path.parent)

        def relative(text: str, pool: Path = path.parent) -> str:
            # verify_manifest names paths in full; a report must not carry this checkout's path
            text = text.replace(str(pool), ctx.shown(pool))
            return text.replace(f"{ctx.root}/", "") if ctx.root is not None else text

        problems = [relative(p) for p in report.problems] + [
            f"{item.name}: {relative(text)}" for item in report.instances for text in item.problems
        ]
        warnings = [relative(w) for w in report.warnings] + [
            f"{item.name}: {relative(text)}" for item in report.instances for text in item.warnings
        ]
        rows.append(
            {
                "manifest": shown,
                "digest": manifest.digest[:16],
                "instances": len(manifest.instances),
                "problems": len(problems),
                "warnings": len(warnings),
            }
        )
        findings.check(
            "manifest-verifies",
            not problems,
            f"{shown}: verify_manifest found {len(problems)} problem(s): "
            + "; ".join(problems[:_QUOTED]),
        )
        findings.check(
            "manifest-verifies-cleanly",
            not warnings,
            f"{shown}: verify_manifest warns: " + "; ".join(warnings[:_QUOTED]),
            warn=True,
        )
    return rows


@gate(
    "B07",
    "versioning and change control",
    level=BENCH,
    rigor="B7",
    sources=sources("B7"),
    version=2,
    what=_B07_WHAT,
    how=_B07_HOW,
    extra_key=card_key,
)
def versioning_and_change_control(ctx: BenchmarkContext) -> GateResult:
    loaded, early = load_card_evidence(ctx, ("families", "versioning"))
    if early is not None or loaded is None:
        return early or GateResult.skipped("no card")
    card, root = loaded.card, loaded.root
    generated, foreign = generated_tasks(ctx)
    from cascadebench.generate._pure import FRAMEWORK_VERSION

    findings = Findings()
    entries = parse_changelog(
        (root / card.versioning.changelog).read_text(encoding="utf-8", errors="replace")
    )
    for text in changelog_problems(entries):
        findings.check("changelog-structure", False, text)
    findings.check(
        "benchmark-changelog",
        _entry_exists(entries, "benchmark", card.benchmark.version),
        f"no entry '## benchmark {card.benchmark.version}' in {card.versioning.changelog}",
    )
    findings.check(
        "framework-code-version",
        card.versioning.framework_version == FRAMEWORK_VERSION,
        f"the card declares framework {card.versioning.framework_version}, the code is "
        f"{FRAMEWORK_VERSION}",
    )
    pins = framework_pins(root)
    findings.check(
        "framework-golden-pin",
        bool(pins)
        and all(p.version == FRAMEWORK_VERSION for p in pins)
        and card.versioning.framework_golden_pin in {p.file for p in pins},
        f"the framework's golden pin ({card.versioning.framework_golden_pin}) is not found, "
        f"does not record {FRAMEWORK_VERSION}, or is not named by the card "
        f"(found {[(p.file, p.version) for p in pins]})",
    )
    findings.check(
        "framework-changelog",
        _entry_exists(entries, "framework", FRAMEWORK_VERSION),
        f"no entry '## framework {FRAMEWORK_VERSION}' in {card.versioning.changelog}",
    )
    families = _family_findings(loaded, entries, generated, findings)
    for record in foreign if generated else []:
        findings.check(
            "task-records-its-generator",
            False,
            f"{record.name} has no [metadata.generator]: its family and version are unknown",
        )
    tasks = _task_findings(loaded, generated, FRAMEWORK_VERSION, findings)
    groups = _manifest_groups(generated)
    for _path, records in groups.items():
        for record in records:
            findings.check(
                "task-in-manifest",
                record.manifest is None or record.record is not None,
                f"{record.name} is not listed in its manifest",
            )
    manifests = _verify_manifests(ctx, groups, findings)
    unmarked, counts = _results_unmarked(ctx, card, groups)
    findings.check(
        "used-markers",
        not unmarked,
        f"{len(unmarked)} instance(s) were run but are not marked used "
        f"(`cb generate mark-used`): {', '.join(unmarked[:_QUOTED])}",
    )
    if not generated and not findings.problems:
        return _no_generated_task(ctx, foreign)
    judged = [str(row["family"]) for row in families if row.get("evaluated")]
    return findings.result(
        f"{len(judged)} family(ies) ({', '.join(judged)}) and the framework agree across code, "
        f"manifests, tasks, golden pins and the changelog for {len(generated)} task(s) in "
        f"{len(manifests)} manifest(s)",
        **loaded.evidence(),
        benchmark={"version": card.benchmark.version},
        framework={
            "declared": card.versioning.framework_version,
            "code": FRAMEWORK_VERSION,
            "pins": [{"file": p.file, "version": p.version} for p in pins],
        },
        families=families,
        tasks=tasks,
        manifests=manifests,
        changelog_entries=len(entries),
        results=counts,
        unmarked_instances=unmarked,
    )
