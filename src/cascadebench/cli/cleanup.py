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
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import shutil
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
    "build_trial_index",
    "classify_projects",
    "find_temp_dirs",
    "lock_is_held",
    "process_cmdlines",
    "remove_leftovers",
    "scan_leftovers",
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


# --------------------------------------------------------------------------- trial index


@dataclass(frozen=True)
class TrialIndex:
    """Trial directories found under the repository, keyed by their Compose project names."""

    env: Mapping[str, Path]
    verifier: Mapping[str, Path]
    by_lower_name: Mapping[str, Path]
    tmp_dirs: tuple[Path, ...] = ()

    def trial_of(self, project_name: str) -> Path | None:
        """The trial directory a Compose project name derives from, if any."""
        found = self.env.get(project_name)
        if found is not None:
            return found
        marker = project_name.find("__verifier")
        if marker >= 0:
            return self.verifier.get(project_name[: marker + len("__verifier")])
        return None


def _is_trial_dir(path: Path) -> bool:
    return "__" in path.name and (path / "config.json").is_file()


def build_trial_index(roots: Iterable[Path]) -> TrialIndex:
    """Walk ``roots`` for Harbor trial directories (``<task>__<id>`` holding ``config.json``).

    Trial directories are not descended into.  Directories named ``tmp`` (and
    their direct subdirectories) are collected as places Harbor's temporary
    files may live.
    """
    env: dict[str, Path] = {}
    verifier: dict[str, Path] = {}
    lower: dict[str, Path] = {}
    tmp_dirs: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for here, subdirs, _files in os.walk(root):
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
                if child.is_symlink():
                    continue
                if _is_trial_dir(child):
                    env[compose_project_name(f"{name}__env")] = child
                    verifier[verifier_project_prefix(name)] = child
                    lower[name.lower()] = child
                    continue
                if name == "tmp":
                    tmp_dirs.append(child)
                    with contextlib.suppress(OSError):
                        tmp_dirs.extend(
                            p for p in child.iterdir() if p.is_dir() and not p.is_symlink()
                        )
                keep.append(name)
            subdirs[:] = keep
    return TrialIndex(env=env, verifier=verifier, by_lower_name=lower, tmp_dirs=tuple(tmp_dirs))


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
    if not proc.is_dir():
        return out
    for entry in proc.iterdir():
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


def _harbor_tmp_files(directory: Path) -> list[Path] | None:
    """The files of ``directory`` if it looks like one of Harbor's Compose temp dirs, else None."""
    if not _TMP_NAME.match(directory.name) or directory.is_symlink():
        return None
    try:
        entries = list(directory.iterdir())
    except OSError:
        return None
    if not entries:
        return None
    files = []
    for entry in entries:
        if entry.is_symlink() or not entry.is_file() or not _HARBOR_TMP_FILES.match(entry.name):
            return None
        files.append(entry)
    return files


def _temp_roots(index: TrialIndex, environ: Mapping[str, str]) -> list[Path]:
    roots = [Path(tempfile.gettempdir()), Path("/tmp")]
    if environ.get("TMPDIR"):
        roots.append(Path(environ["TMPDIR"]))
    roots.extend(index.tmp_dirs)
    unique: list[Path] = []
    for root in roots:
        resolved = Path(os.path.normpath(str(root)))
        if resolved not in unique and resolved.is_dir():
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
) -> list[TempDirFinding]:
    """Harbor Compose temp dirs in the temp roots; see the module docstring."""
    env = os.environ if environ is None else environ
    current = time.time() if now is None else now
    referenced_paths = [os.path.normpath(item) for item in referenced if item]
    repo_text = str(repo_root)
    findings: list[TempDirFinding] = []
    for root in _temp_roots(index, env):
        try:
            children = sorted(p for p in root.iterdir() if p.is_dir())
        except OSError:
            continue
        for directory in children:
            files = _harbor_tmp_files(directory)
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
                    with contextlib.suppress(OSError):
                        ours = (
                            repo_text in item.read_text(encoding="utf-8", errors="replace")[:65536]
                        )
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
    """Everything :func:`scan_leftovers` found."""

    projects: tuple[ProjectFinding, ...]
    temp_dirs: tuple[TempDirFinding, ...]
    docker_error: str | None = None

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
    """List Compose projects and Harbor temp dirs and classify them.  Changes nothing."""
    index = build_trial_index(search_roots)
    lines = process_cmdlines() if cmdlines is None else cmdlines
    try:
        projects = list(list_compose_projects(docker=docker, runner=runner).values())
    except DockerError as exc:
        # Without Docker nothing can be said about projects, and every temp dir might be in use.
        return LeftoverScan(projects=(), temp_dirs=(), docker_error=str(exc))
    referenced = [item for project in projects for item in project.config_files]
    return LeftoverScan(
        projects=tuple(
            classify_projects(
                projects, index, repo_root=repo_root, cmdlines=lines, min_age_s=min_age_s
            )
        ),
        temp_dirs=tuple(
            find_temp_dirs(
                index,
                repo_root=repo_root,
                referenced=referenced,
                min_age_s=min_age_s,
                environ=environ,
            )
        ),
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
