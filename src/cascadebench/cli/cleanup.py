"""Find, and on request remove, Harbor leftovers that belong to this project.

Two kinds of leftovers:

* **Orphaned Compose projects.**  Harbor names a trial's projects
  ``<trial>__env`` and ``<trial>__verifier...`` (see
  :mod:`cascadebench.harbor.compose`).  A project is this project's when its
  name derives from a trial directory found under the repository (the jobs
  directory of the settings and ``.scratch/``), or when its containers'
  Compose labels point into the repository.  It is an *orphan* only when
  nothing can still be using it:

  - its job's lock (``<jobs>/<job>.lock``, held by a runner or a Harbor
    process) is free, checked without creating the lock file;
  - no running process mentions the job, its directory or the trial
    directory on its command line (Harbor, ``harbor trial regrade``, a
    validation or profiling session);
  - its trial was created at least ``min_age_s`` ago.

  Projects whose labels point outside the repository, and network- or
  image-only projects that match no trial directory here, are *foreign* and
  never touched.

* **Stale Harbor temporary directories.**  Harbor writes each trial's Compose
  overrides into ``tempfile.TemporaryDirectory()`` directories
  (``tmpXXXXXXXX/docker-compose-*.json``) under ``TMPDIR`` and removes them at
  teardown; a killed Harbor leaves them behind.  A candidate must hold
  nothing but such files, belong to this project (located under the
  repository, a mounts file naming a repository path, or a resources file
  named after one of its trials), be referenced by no existing container's
  Compose labels, and be older than ``min_age_s``.

Removal uses :func:`cascadebench.harbor.remove_projects` (``docker compose -p
NAME down --rmi local --volumes --remove-orphans`` plus labelled networks and
images) and ``shutil.rmtree`` for the directories.  Nothing else is removed;
``harbor cache clean`` and ``docker ... prune`` are never used.

**Paths that cannot be looked at.**  Every directory walk here tolerates an ``OSError`` per path
(a directory nested so deeply that its path passes the operating system's limit, one the user may
not search, one on a failing disk): the path is skipped, counted in an :class:`Uninspected` and
reported by ``cb doctor`` and ``cb cleanup`` as "N paths could not be inspected".  A scan that
skipped paths never reports "clean": leftovers below a skipped path, if any, were not looked for.
A path that merely vanished between the listing and the look (a Harbor temp dir removed by its
owner) is not counted.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import shutil
import stat
import tempfile
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from cascadebench.harbor.compose import (
    ComposeProject,
    DockerError,
    DockerRunner,
    compose_project_name,
    list_compose_projects,
    remove_projects,
    verifier_project_prefix,
)

__all__ = [
    "DEFAULT_MIN_AGE_S",
    "LeftoverScan",
    "ProjectFinding",
    "TempDirFinding",
    "TrialIndex",
    "Uninspected",
    "build_trial_index",
    "classify_projects",
    "find_temp_dirs",
    "lock_is_held",
    "process_cmdlines",
    "remove_leftovers",
    "scan_leftovers",
    "uninspected_text",
]

#: A leftover younger than this is never removed (a trial may just be starting).
DEFAULT_MIN_AGE_S: Final = 300.0

_PRUNE: Final = frozenset({".git", "__pycache__", "node_modules", ".venv", ".cache"})
_TMP_NAME: Final = re.compile(r"^tmp[a-z0-9_]{8}$")
_HARBOR_TMP_FILES: Final = re.compile(
    r"^(docker-compose-environment\.json|docker-compose-mounts\.json"
    r"|docker-compose-egress-control-services\.json|.+-docker-compose-resources\.json)$"
)
_RESOURCES_SUFFIX: Final = "-docker-compose-resources.json"


# --------------------------------------------------------------------------- unreadable paths

#: Errors that only say "the path is gone" (it vanished between a listing and the next look, as the
#: temp directories of other processes do all the time).  Not a path that could not be inspected.
_GONE: Final = (FileNotFoundError, NotADirectoryError)
#: How many skipped paths are kept as examples for the report.
_EXAMPLES: Final = 3
#: Beyond this many distinct paths only the count grows (a tree of millions of unreadable
#: directories must not exhaust memory to be described).
_MAX_TRACKED: Final = 100_000


class Uninspected:
    """The paths a scan skipped because looking at them raised an ``OSError``.

    Counted once per path however many walks met it; ``count`` is what the commands print.
    """

    def __init__(self) -> None:
        self._seen: dict[str, str] = {}
        self._extra = 0

    def note(self, path: str | os.PathLike[str] | None, error: BaseException) -> None:
        """Record that ``path`` could not be looked at (``error`` says why)."""
        if isinstance(error, _GONE):
            return
        key = os.fspath(path) if path is not None else "?"
        if key in self._seen:
            return
        if len(self._seen) >= _MAX_TRACKED:
            self._extra += 1
            return
        why = getattr(error, "strerror", None) or type(error).__name__
        self._seen[key] = str(why)

    @property
    def count(self) -> int:
        """Number of distinct paths skipped."""
        return len(self._seen) + self._extra

    @property
    def examples(self) -> tuple[str, ...]:
        """A few skipped paths with the reason, shortened (a path past the OS limit is long)."""
        out = []
        for key, why in list(self._seen.items())[:_EXAMPLES]:
            shown = key if len(key) <= 90 else f"...{key[-87:]}"
            out.append(f"{shown}: {why}")
        return tuple(out)

    def __bool__(self) -> bool:
        return self.count > 0


def uninspected_text(count: int, examples: Sequence[str] = ()) -> str:
    """``N paths could not be inspected`` (with a few of them and why), for ``cb doctor`` and
    ``cb cleanup``.  A scan that skipped paths is never reported as clean."""
    noun = "path" if count == 1 else "paths"
    text = f"{count} {noun} could not be inspected"
    if examples:
        text += " (" + "; ".join(examples) + ")"
    return text


# --------------------------------------------------------------------------- trial index


@dataclass(frozen=True)
class TrialIndex:
    """Trial directories found under the repository, keyed by their Compose project names.

    ``uninspected`` holds the paths of the walk that could not be looked at (see the module).
    """

    env: Mapping[str, Path]
    verifier: Mapping[str, Path]
    by_lower_name: Mapping[str, Path]
    tmp_dirs: tuple[Path, ...] = ()
    uninspected: Uninspected = field(default_factory=Uninspected)

    def trial_of(self, project_name: str) -> Path | None:
        """The trial directory a Compose project name derives from, if any."""
        found = self.env.get(project_name)
        if found is not None:
            return found
        marker = project_name.find("__verifier")
        if marker >= 0:
            return self.verifier.get(project_name[: marker + len("__verifier")])
        return None


def _is_trial_dir(path: Path, skipped: Uninspected | None = None) -> bool:
    """Whether ``path`` is a Harbor trial directory (``<task>__<id>`` holding ``config.json``).

    An error other than "no such file" is counted in ``skipped`` (``Path.is_file`` answers
    ``False`` for every ``OSError``, which would make a path that could not be looked at look
    like a path that is not a trial).
    """
    if "__" not in path.name:
        return False
    try:
        return stat.S_ISREG((path / "config.json").stat().st_mode)
    except OSError as exc:
        if skipped is not None:
            skipped.note(path, exc)
        return False


def _is_directory(path: Path, skipped: Uninspected) -> bool:
    """Whether ``path`` is a directory; an error other than "gone" is counted, not hidden.

    (``Path.is_dir`` answers ``False`` for every ``OSError``, which would make a path that could
    not be looked at look like a path that is not there.)
    """
    try:
        return stat.S_ISDIR(path.stat().st_mode)
    except OSError as exc:
        skipped.note(path, exc)
        return False


def _subdirectories(directory: Path, skipped: Uninspected) -> list[Path]:
    """The real (not symlinked) subdirectories of ``directory``; unreadable ones are counted."""
    try:
        entries = list(directory.iterdir())
    except OSError as exc:
        skipped.note(directory, exc)
        return []
    found = []
    for entry in entries:
        try:
            mode = entry.lstat().st_mode
        except OSError as exc:
            skipped.note(entry, exc)
            continue
        if stat.S_ISDIR(mode):  # lstat: a symlink to a directory is not one
            found.append(entry)
    return found


def build_trial_index(roots: Iterable[Path], *, skipped: Uninspected | None = None) -> TrialIndex:
    """Walk ``roots`` for Harbor trial directories (``<task>__<id>`` holding ``config.json``).

    Trial directories are not descended into.  Directories named ``tmp`` (and
    their direct subdirectories) are collected as places Harbor's temporary
    files may live.

    A path that cannot be looked at (``OSError``: too long, not searchable, a failing disk) is
    skipped and counted in ``skipped`` (also found as ``TrialIndex.uninspected``); the walk goes on.
    """
    skipped = Uninspected() if skipped is None else skipped
    env: dict[str, Path] = {}
    verifier: dict[str, Path] = {}
    lower: dict[str, Path] = {}
    tmp_dirs: list[Path] = []
    seen: set[Path] = set()

    def walk_failed(error: OSError) -> None:
        skipped.note(error.filename, error)

    for root in roots:
        if not _is_directory(root, skipped):
            continue
        for here, subdirs, _files in os.walk(root, onerror=walk_failed):
            current = Path(here)
            if current in seen:
                subdirs[:] = []
                continue
            seen.add(current)
            keep = []
            for name in subdirs:
                if name in _PRUNE:
                    continue
                child = current / name
                try:
                    if child.is_symlink():
                        continue
                except OSError as exc:
                    # Not descended into: a path that cannot be looked at cannot be listed either.
                    skipped.note(child, exc)
                    continue
                if _is_trial_dir(child, skipped):
                    env[compose_project_name(f"{name}__env")] = child
                    verifier[verifier_project_prefix(name)] = child
                    lower[name.lower()] = child
                    continue
                if name == "tmp":
                    tmp_dirs.append(child)
                    tmp_dirs.extend(_subdirectories(child, skipped))
                keep.append(name)
            subdirs[:] = keep
    return TrialIndex(
        env=env,
        verifier=verifier,
        by_lower_name=lower,
        tmp_dirs=tuple(tmp_dirs),
        uninspected=skipped,
    )


# --------------------------------------------------------------------------- liveness


def lock_is_held(lock: Path) -> bool:
    """Whether someone holds an ``flock`` on ``lock``; never creates the file."""
    try:
        fd = os.open(lock, os.O_RDWR)
    except FileNotFoundError:
        return False
    except OSError:
        return True  # cannot tell: treat as in use
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def process_cmdlines(exclude_pid: int | None = None) -> list[str]:
    """Command lines of every process this user can see, arguments joined by spaces."""
    out: list[str] = []
    me = os.getpid() if exclude_pid is None else exclude_pid
    proc = Path("/proc")
    try:
        entries = list(proc.iterdir())
    except OSError:  # no /proc (not Linux) or not listable: no command line is known
        return out
    for entry in entries:
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        with contextlib.suppress(OSError):
            raw = (entry / "cmdline").read_bytes()
            if raw:
                out.append(raw.replace(b"\0", b" ").decode("utf-8", errors="replace"))
    return out


def _inside(path: str | Path, root: Path) -> bool:
    candidate = os.path.normpath(str(path))
    base = os.path.normpath(str(root))
    return candidate == base or candidate.startswith(base.rstrip(os.sep) + os.sep)


# --------------------------------------------------------------------------- projects


@dataclass(frozen=True)
class ProjectFinding:
    """One Compose project and what :func:`classify_projects` decided about it.

    ``verdict``: ``orphan`` (removable), ``in-use``, ``too-young``,
    ``unmatched`` (labels point into the repository but no trial directory was
    found: removed only with ``include_unmatched``) or ``foreign`` (not this
    project's; never touched).
    """

    project: ComposeProject
    verdict: str
    reason: str
    trial_dir: Path | None = None
    job_dir: Path | None = None


def _labels_inside(project: ComposeProject, root: Path) -> bool | None:
    """True if every label path is inside ``root``, False if one is outside, None if no labels."""
    paths = [*project.working_dirs, *project.config_files]
    if not paths:
        return None
    return all(_inside(path, root) for path in paths)


def _job_live(job_dir: Path, trial_dir: Path | None, cmdlines: Sequence[str]) -> str | None:
    """Why the job looks alive, or None."""
    job_name = job_dir.name
    if lock_is_held(job_dir.parent / f"{job_name}.lock"):
        return f"job lock {job_dir.parent / (job_name + '.lock')} is held"
    needles = [str(job_dir), job_name]
    if trial_dir is not None:
        needles.append(str(trial_dir))
    for cmd in cmdlines:
        for needle in needles:
            if needle and needle in cmd:
                return f"a running process mentions {needle!r}"
    return None


def classify_projects(
    projects: Iterable[ComposeProject],
    index: TrialIndex,
    *,
    repo_root: Path,
    cmdlines: Sequence[str],
    min_age_s: float = DEFAULT_MIN_AGE_S,
    now: float | None = None,
) -> list[ProjectFinding]:
    """Decide for every project whether it is this project's orphan; see the module docstring."""
    current = time.time() if now is None else now
    findings: list[ProjectFinding] = []
    for project in projects:
        labels = _labels_inside(project, repo_root)
        trial = index.trial_of(project.name)
        if labels is False:
            findings.append(
                ProjectFinding(
                    project, "foreign", "its Compose labels point outside the repository"
                )
            )
            continue
        if trial is None:
            if labels is True:
                findings.append(
                    ProjectFinding(
                        project,
                        "unmatched",
                        "labels point into the repository but no trial directory of that name"
                        " was found (job directory deleted?)",
                    )
                )
            else:
                findings.append(
                    ProjectFinding(project, "foreign", "no trial directory of this project matches")
                )
            continue
        job_dir = trial.parent
        live = _job_live(job_dir, trial, cmdlines)
        if live is not None:
            findings.append(ProjectFinding(project, "in-use", live, trial, job_dir))
            continue
        try:
            age = current - (trial / "config.json").stat().st_mtime
        except OSError:
            age = 0.0
        if age < min_age_s:
            findings.append(
                ProjectFinding(
                    project,
                    "too-young",
                    f"trial created {age:.0f} s ago (minimum age {min_age_s:.0f} s)",
                    trial,
                    job_dir,
                )
            )
            continue
        findings.append(
            ProjectFinding(
                project, "orphan", "job not locked and no process uses it", trial, job_dir
            )
        )
    return findings


# --------------------------------------------------------------------------- temp dirs


@dataclass(frozen=True)
class TempDirFinding:
    """A Harbor temporary directory and what was decided about it (``stale``, ``in-use``,
    ``too-young`` or ``foreign``)."""

    path: Path
    verdict: str
    reason: str
    files: tuple[str, ...] = field(default=())


def _harbor_tmp_files(directory: Path, skipped: Uninspected | None = None) -> list[Path] | None:
    """The files of ``directory`` if it looks like one of Harbor's Compose temp dirs, else None.

    A directory that cannot be looked at (``OSError``) is counted in ``skipped`` and is not one.
    """
    if not _TMP_NAME.match(directory.name):
        return None
    note = skipped if skipped is not None else Uninspected()
    try:
        if directory.is_symlink():
            return None
        entries = list(directory.iterdir())
    except OSError as exc:
        note.note(directory, exc)
        return None
    if not entries:
        return None
    files = []
    for entry in entries:
        try:
            is_file = entry.is_file() and not entry.is_symlink()
        except OSError as exc:
            note.note(entry, exc)
            return None
        if not is_file or not _HARBOR_TMP_FILES.match(entry.name):
            return None
        files.append(entry)
    return files


def _temp_roots(
    index: TrialIndex, environ: Mapping[str, str], skipped: Uninspected | None = None
) -> list[Path]:
    note = skipped if skipped is not None else Uninspected()
    roots = [Path(tempfile.gettempdir()), Path("/tmp")]
    if environ.get("TMPDIR"):
        roots.append(Path(environ["TMPDIR"]))
    roots.extend(index.tmp_dirs)
    unique: list[Path] = []
    for root in roots:
        resolved = Path(os.path.normpath(str(root)))
        if resolved not in unique and _is_directory(resolved, note):
            unique.append(resolved)
    return unique


def find_temp_dirs(
    index: TrialIndex,
    *,
    repo_root: Path,
    referenced: Iterable[str],
    min_age_s: float = DEFAULT_MIN_AGE_S,
    environ: Mapping[str, str] | None = None,
    now: float | None = None,
    skipped: Uninspected | None = None,
) -> list[TempDirFinding]:
    """Harbor Compose temp dirs in the temp roots; see the module docstring.

    Paths that cannot be looked at are counted in ``skipped`` (default: the index's own record,
    so ``index.uninspected`` holds the whole scan's count).
    """
    env = os.environ if environ is None else environ
    current = time.time() if now is None else now
    note = skipped if skipped is not None else index.uninspected
    referenced_paths = [os.path.normpath(item) for item in referenced if item]
    repo_text = str(repo_root)
    findings: list[TempDirFinding] = []
    for root in _temp_roots(index, env, note):
        try:
            candidates = sorted(root.iterdir())
        except OSError as exc:
            note.note(root, exc)
            continue
        children = [p for p in candidates if _TMP_NAME.match(p.name) and _is_directory(p, note)]
        for directory in children:
            files = _harbor_tmp_files(directory, note)
            if files is None:
                continue
            names = tuple(sorted(f.name for f in files))
            ours = _inside(directory, repo_root)
            for item in files:
                if ours:
                    break
                if item.name.endswith(_RESOURCES_SUFFIX):
                    session = item.name[: -len(_RESOURCES_SUFFIX)].lower()
                    ours = session in index.by_lower_name
                else:
                    try:
                        ours = (
                            repo_text in item.read_text(encoding="utf-8", errors="replace")[:65536]
                        )
                    except OSError as exc:
                        note.note(item, exc)  # unreadable: not claimed as ours, and said so
            if not ours:
                findings.append(TempDirFinding(directory, "foreign", "not this project's", names))
                continue
            if any(_inside(ref, directory) for ref in referenced_paths):
                findings.append(
                    TempDirFinding(
                        directory, "in-use", "named by a container's Compose labels", names
                    )
                )
                continue
            try:
                newest = max([directory.stat().st_mtime, *(f.stat().st_mtime for f in files)])
            except OSError:
                newest = current
            age = current - newest
            if age < min_age_s:
                findings.append(
                    TempDirFinding(directory, "too-young", f"written {age:.0f} s ago", names)
                )
                continue
            findings.append(TempDirFinding(directory, "stale", "no container uses it", names))
    return findings


# --------------------------------------------------------------------------- scan / remove


@dataclass(frozen=True)
class LeftoverScan:
    """Everything :func:`scan_leftovers` found.

    ``uninspected`` is the number of paths the scan skipped because looking at them raised an
    ``OSError`` (see the module), ``uninspected_examples`` a few of them with the reason.  A scan
    with ``uninspected > 0`` is not a statement that nothing is left below those paths.
    """

    projects: tuple[ProjectFinding, ...]
    temp_dirs: tuple[TempDirFinding, ...]
    docker_error: str | None = None
    uninspected: int = 0
    uninspected_examples: tuple[str, ...] = ()

    def removable_projects(self, *, include_unmatched: bool = False) -> list[ProjectFinding]:
        wanted = {"orphan", "unmatched"} if include_unmatched else {"orphan"}
        return [item for item in self.projects if item.verdict in wanted]

    @property
    def stale_temp_dirs(self) -> list[TempDirFinding]:
        return [item for item in self.temp_dirs if item.verdict == "stale"]


def scan_leftovers(
    repo_root: Path,
    search_roots: Sequence[Path],
    *,
    min_age_s: float = DEFAULT_MIN_AGE_S,
    docker: str = "docker",
    runner: DockerRunner | None = None,
    cmdlines: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> LeftoverScan:
    """List Compose projects and Harbor temp dirs and classify them.  Changes nothing.

    A path that cannot be looked at is skipped and counted (``LeftoverScan.uninspected``), never a
    crash and never silently dropped.
    """
    index = build_trial_index(search_roots)
    lines = process_cmdlines() if cmdlines is None else cmdlines
    try:
        projects = list(list_compose_projects(docker=docker, runner=runner).values())
    except DockerError as exc:
        # Without Docker nothing can be said about projects, and every temp dir might be in use.
        return LeftoverScan(
            projects=(),
            temp_dirs=(),
            docker_error=str(exc),
            uninspected=index.uninspected.count,
            uninspected_examples=index.uninspected.examples,
        )
    referenced = [item for project in projects for item in project.config_files]
    classified = tuple(
        classify_projects(projects, index, repo_root=repo_root, cmdlines=lines, min_age_s=min_age_s)
    )
    temp_dirs = tuple(
        find_temp_dirs(
            index,
            repo_root=repo_root,
            referenced=referenced,
            min_age_s=min_age_s,
            environ=environ,
        )
    )
    return LeftoverScan(
        projects=classified,
        temp_dirs=temp_dirs,
        uninspected=index.uninspected.count,
        uninspected_examples=index.uninspected.examples,
    )


def remove_leftovers(
    projects: Sequence[ProjectFinding],
    temp_dirs: Sequence[TempDirFinding],
    *,
    docker: str = "docker",
    runner: DockerRunner | None = None,
) -> tuple[list[str], list[str]]:
    """Remove the given projects and directories; returns ``(removed, errors)``."""
    removed, errors = remove_projects(
        [item.project for item in projects], docker=docker, runner=runner
    )
    for item in temp_dirs:
        try:
            shutil.rmtree(item.path)
            removed.append(str(item.path))
        except OSError as exc:
            errors.append(f"{item.path}: {exc}")
    return removed, errors
