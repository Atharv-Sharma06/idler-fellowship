"""Scratch paths a task declares in ``tests/scratch.json``: workspace files the scorer never reads.

The host gates that judge a scorer by perturbing the workspace (T04b, T04c, T04d, T04e, T11b) treat
every regular file of ``environment/workspace`` as an artifact: modifying, corrupting or reverting
it must lower the reward.  A task whose shipped scripts keep a cache (``cascade-c1d1`` at tier T2:
``cache/growth.json``, FORMATS.md R12 of that family: "the check never reads ``cache/``") has files
that are not artifacts, and those gates would fail a correct task.  The task therefore declares its
scratch files in a hidden, hashed file of ``tests/`` (generated from the same spec objects that tell
its scorer what to ignore), and the gates **verify the declaration, never trust it**:

1. **Schema.**  A JSON object with exactly the keys ``directories``, ``format`` and ``paths``;
   ``format`` is :data:`FORMAT`; both lists are sorted, without duplicates, of relative POSIX paths;
   the file holds the canonical bytes (sorted keys, two-space indent, one final newline).
2. **Place.**  Every declared directory is one of :data:`SCRATCH_DIRECTORIES` (``cache`` only, for
   now: widening it is a change of the gates, not of a task) and a real directory of the baseline
   workspace; every declared path lies below a declared directory, is a regular file of the
   baseline workspace, is no program (a ``.py`` or ``.sh`` file, or an executable one) and is named
   neither in the instruction nor among the artifacts ``task.toml`` declares.
3. **Behaviour.**  Every declared path modified (one line's meaning edited), emptied, replaced by
   random bytes, truncated, replaced by a directory and removed; a file added below every declared
   directory; and every declared directory removed when all of its files are declared: each such
   candidate, built from the solved workspace and from the baseline, must get exactly the scorer's
   answer for the unperturbed workspace (the reward *and* the metrics).  A declared path whose
   perturbation changes anything matters to the scorer, and the gate fails.

A task without the file declares nothing (the frozen families ``fertilizer-measurements`` and
``fertilizer-pipeline``): every file is an artifact, exactly as before.  A file below a declared
directory that is not itself declared is still an artifact.  A task that declares an empty list
(``cascade-c1d1`` at T1) is treated like one without the file, and the evidence says so.
"""

from __future__ import annotations

import json
import random
import shutil
import stat
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final

from cascadebench.validation import _harbor
from cascadebench.validation.artifacts import Score, relative_files, scan_workspace, score_directory
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.edits import plan_all_edits
from cascadebench.validation.model import GateResult

__all__ = [
    "FILE",
    "FORMAT",
    "SCRATCH_DIRECTORIES",
    "Declaration",
    "Scratch",
    "declaration_text",
    "load",
    "placement_problems",
    "resolve",
    "verify_behaviour",
]

#: Where a task declares its scratch paths (hidden from the agent with the rest of ``tests/``).
FILE: Final = "tests/scratch.json"
#: The version of the declaration's schema; any other value is refused.
FORMAT: Final = "cascadebench.task-scratch/1"
#: The only directories a task may declare scratch.  A declaration elsewhere fails the gates: a
#: scorer blind spot cannot be hidden by declaring an artifact, an input or a script scratch.
SCRATCH_DIRECTORIES: Final = frozenset({"cache"})
_KEYS: Final = ("directories", "format", "paths")
_PROGRAM_SUFFIXES: Final = (".py", ".sh")
#: The name of the file the behavioural check adds below each declared directory.
_PROBE_NAME: Final = "cascadebench-scratch-probe.json"


@dataclass(frozen=True)
class Declaration:
    """A parsed ``tests/scratch.json``: declared directories and files (relative POSIX paths)."""

    directories: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()


def declaration_text(directories: Iterable[str], paths: Iterable[str]) -> str:
    """The canonical bytes of a declaration (sorted keys and lists, two-space indent, newline)."""
    data = {"directories": sorted(directories), "format": FORMAT, "paths": sorted(paths)}
    return json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n"


def _path_problem(value: Any, what: str) -> str | None:
    """Why ``value`` is not a plain relative POSIX path of the workspace, or None."""
    if not isinstance(value, str) or not value:
        return f"{what} {value!r} is not a non-empty string"
    pure = PurePosixPath(value)
    if (
        pure.is_absolute()
        or value != pure.as_posix()
        or any(part in ("", ".", "..") for part in value.split("/"))
        or "\\" in value
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        return f"{what} {value!r} is not a plain relative path (no '.', '..', '/' at the ends)"
    return None


def load(root: Path) -> tuple[Declaration | None, str | None]:
    """``(declaration, problem)`` of the task at ``root``; ``(None, None)`` when there is no file.

    Strict: anything but the schema of the module docstring (point 1) is a problem, never a
    partial declaration.
    """
    path = root / FILE
    if not path.exists() and not path.is_symlink():
        return None, None
    if path.is_symlink() or not path.is_file():
        return None, f"{FILE} is not a regular file"
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        return None, f"{FILE} is not JSON: {exc}"
    if not isinstance(data, dict) or sorted(data) != list(_KEYS):
        keys = sorted(data) if isinstance(data, dict) else type(data).__name__
        return None, f"{FILE} must be an object with exactly the keys {list(_KEYS)}, not {keys}"
    if data["format"] != FORMAT:
        return None, f"{FILE} has format {data['format']!r}; this validator reads {FORMAT!r}"
    lists: dict[str, list[str]] = {}
    for key in ("directories", "paths"):
        value = data[key]
        if not isinstance(value, list):
            return None, f"{FILE}: {key} must be a list"
        for item in value:
            problem = _path_problem(item, f"{key} entry")
            if problem:
                return None, f"{FILE}: {problem}"
        if value != sorted(set(value)):
            return None, f"{FILE}: {key} must be sorted and without duplicates"
        lists[key] = value
    if raw.decode("utf-8") != declaration_text(lists["directories"], lists["paths"]):
        return None, f"{FILE} is not in canonical form (sorted keys, two-space indent, newline)"
    return Declaration(tuple(lists["directories"]), tuple(lists["paths"])), None


def _under(path: str, directory: str) -> bool:
    return path.startswith(f"{directory}/")


def placement_problems(declaration: Declaration, ctx: TaskContext, baseline: Path) -> list[str]:
    """Why the declared places are not acceptable (point 2 of the module docstring), or ``[]``."""
    problems: list[str] = []
    scan = scan_workspace(baseline)
    files, directories = set(scan.files), set(scan.directories)
    for directory in declaration.directories:
        if directory not in SCRATCH_DIRECTORIES:
            problems.append(
                f"directory {directory!r} is not one that a task may declare scratch "
                f"(only {sorted(SCRATCH_DIRECTORIES)})"
            )
        elif directory not in directories:
            problems.append(f"directory {directory!r} is not a directory of the baseline workspace")
    instruction = "\n".join(
        _harbor.strip_canary(ctx.files.read_text(name) or "")
        for name in ctx.files.instruction_files()
    )
    sources = [source.rstrip("/") for source in ctx.files.artifact_sources()]
    for path in declaration.paths:
        if not any(_under(path, directory) for directory in declaration.directories):
            problems.append(f"path {path!r} is not below a declared scratch directory")
        if path not in files:
            problems.append(f"path {path!r} is not a regular file of the baseline workspace")
            continue
        mode = (baseline / path).stat().st_mode
        if path.endswith(_PROGRAM_SUFFIXES) or mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
            problems.append(f"path {path!r} is a program, not scratch data")
        if path in instruction:
            problems.append(f"path {path!r} is named in the instruction, so it is an artifact")
        if any(source == path or source.endswith(f"/{path}") for source in sources):
            problems.append(f"path {path!r} is declared as an artifact in task.toml")
    for directory in declaration.directories:
        if any(source == directory or source.endswith(f"/{directory}") for source in sources):
            problems.append(f"directory {directory!r} is declared as an artifact in task.toml")
    return problems


# =============================================================================== behaviour


def _perturbations(name: str, original: bytes) -> list[tuple[str, Callable[[Path], None]]]:
    """``(kind, apply)`` for one declared file; ``apply`` gets the file's path in a candidate."""
    rng = random.Random(f"cascadebench-scratch/{name}")
    stripped = original.rstrip()

    def write(content: bytes) -> Callable[[Path], None]:
        return lambda target: target.write_bytes(content)

    def directory(target: Path) -> None:
        target.unlink()
        target.mkdir()

    try:
        text = original.decode("utf-8")
        edits = plan_all_edits(text, limit=1)
    except UnicodeDecodeError:
        edits = []
    if edits:
        lines = text.split("\n")
        lines[edits[0].index] = edits[0].after
        edited = "\n".join(lines).encode("utf-8")
    else:
        edited = original + b"\nedited by the scratch check\n"
    return [
        ("edited", write(edited)),
        ("emptied", write(b"")),
        ("garbage-bytes", write(rng.randbytes(97))),
        ("truncated", write(stripped[: len(stripped) // 2])),
        ("replaced-by-directory", directory),
        ("removed", lambda target: target.unlink()),
    ]


def _cases(
    declaration: Declaration, pristine: Path
) -> Iterator[tuple[str, Callable[[Path], None]]]:
    """``(case, apply)`` for every perturbation; ``apply`` gets the root of a candidate copy."""
    for name in declaration.paths:
        for kind, change in _perturbations(name, (pristine / name).read_bytes()):
            yield f"{name}:{kind}", (lambda root, c=change, n=name: c(root / n))
    every = set(relative_files(pristine))
    for directory in declaration.directories:

        def add(root: Path, d: str = directory) -> None:
            (root / d / _PROBE_NAME).write_bytes(b'{"added": "by the scratch check"}\n')

        yield f"{directory}/:file-added", add
        below = [name for name in every if _under(name, directory)]
        if below and all(name in declaration.paths for name in below):
            yield (
                f"{directory}/:directory-removed",
                lambda root, d=directory: shutil.rmtree(root / d),
            )


def _answer(score: Score) -> str:
    """The scorer's whole answer, comparable across candidates (reward, metrics, error)."""
    return json.dumps(
        {"reward": score.reward, "metrics": score.metrics, "error": score.error},
        sort_keys=True,
        allow_nan=True,
        default=str,
    )


def verify_behaviour(
    declaration: Declaration,
    scorer: Path,
    workspaces: dict[str, Path],
    *,
    work: Path,
    reward_key: str,
    timeout_s: float,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Score every perturbation of the declared paths in each workspace (point 3).

    ``workspaces`` maps a label (``solved``, ``baseline``) to a workspace; each candidate is a fresh
    copy of it with one perturbation.  Returns the case rows and the problems: a case whose answer
    (reward and metrics) differs from the unperturbed workspace's.
    """
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for label, workspace in workspaces.items():
        reference = score_directory(
            scorer, workspace, work=work, reward_key=reward_key, timeout_s=timeout_s
        )
        expected = _answer(reference)
        for index, (case, change) in enumerate(_cases(declaration, workspace)):
            candidate = work / f"scratch-{label}-{index}"
            shutil.copytree(workspace, candidate, symlinks=True)
            change(candidate)
            score = score_directory(
                scorer, candidate, work=work, reward_key=reward_key, timeout_s=timeout_s
            )
            shutil.rmtree(candidate, ignore_errors=True)
            same = _answer(score) == expected
            rows.append({"case": f"{label}:{case}", "reward": score.reward, "unchanged": same})
            if not same:
                what = (
                    f"reward {reference.reward} -> {score.reward}"
                    if score.reward != reference.reward or score.error != reference.error
                    else "the metrics changed"
                )
                problems.append(
                    f"{label}:{case}: {what}" + (f" ({score.error})" if score.error else "")
                )
    return rows, problems


# =============================================================================== the gates' view


@dataclass(frozen=True)
class Scratch:
    """What a gate may leave out of its artifacts: the verified declared paths (maybe none)."""

    paths: frozenset[str] = frozenset()
    directories: tuple[str, ...] = ()
    evidence: dict[str, Any] | None = None

    def artifacts(self, names: Iterable[str]) -> list[str]:
        """``names`` without the declared scratch paths (order kept)."""
        return [name for name in names if name not in self.paths]

    def covers_entry(self, entry: str) -> bool:
        """Whether an added entry (``a/b`` or ``a/b/``) lies below a declared directory."""
        return any(_under(entry.rstrip("/"), directory) for directory in self.directories)


def resolve(
    ctx: TaskContext,
    scorer: Path,
    baseline: Path,
    solved: Path,
    work: Path,
) -> tuple[Scratch, GateResult | None]:
    """The task's verified scratch paths, or the failed gate result that the declaration earns.

    No file: nothing is scratch and the evidence is None (the gates behave exactly as before).
    A declaration that breaks a rule of the module docstring fails the gate that asked; one that
    passes all three is returned with its evidence (the paths and every behavioural case).
    """
    declaration, problem = load(ctx.root)
    if problem:
        return Scratch(), GateResult.failed(
            f"the scratch declaration is not valid: {problem}"
        ).uncached()
    if declaration is None:
        return Scratch(), None
    if not declaration.paths and not declaration.directories:
        return Scratch(evidence={"declared": [], "directories": [], "cases": 0}), None
    problems = placement_problems(declaration, ctx, baseline)
    if problems:
        return Scratch(), GateResult.failed(
            "the scratch declaration names paths that cannot be scratch",
            scratch_problems=problems,
            declared=list(declaration.paths),
            declared_directories=list(declaration.directories),
        ).uncached()
    settings = ctx.settings
    rows, problems = verify_behaviour(
        declaration,
        scorer,
        {"solved": solved, "baseline": baseline},
        work=work,
        reward_key=settings.reward_key,
        timeout_s=settings.scorer_timeout_sec,
    )
    evidence = {
        "declared": list(declaration.paths),
        "directories": list(declaration.directories),
        "cases": len(rows),
    }
    if problems:
        return Scratch(), GateResult.failed(
            f"declared scratch path matters to the scorer: {len(problems)} of {len(rows)} "
            "perturbations of the declared scratch paths changed the scorer's answer",
            scratch_problems=problems,
            scratch_cases=rows,
            **evidence,
        ).uncached()
    return Scratch(frozenset(declaration.paths), declaration.directories, evidence), None
