"""Find and remove the Docker Compose projects a Harbor job left behind.

After SIGKILL, or a second SIGINT, Harbor leaves each in-flight trial's
containers running ``sleep infinity`` for ever, with their networks and built
images (docs/harbor/jobs.md 3.8, P8).  ``harbor job resume`` does not clean
them, and ``harbor cache clean`` is unsafe on a shared machine.  This module
removes exactly the projects that belong to one job and nothing else.

Which projects belong to a job
------------------------------
Harbor names the Compose project of a trial's agent environment
``<trial name>__env`` and that of a separate verifier
``<trial name>__verifier__<key>`` (possibly shortened with a hash suffix, but
always starting with ``<trial name>__verifier``), lower-cased and with
characters outside ``[a-z0-9_-]`` replaced (``environments/docker/docker.py:97-110``,
``trial/trial.py:1185-1194``).  Trial names end in seven random characters and
every trial directory exists from the moment the trial is constructed, before
any container is created.  A project is the job's when

1. its name is derived, as above, from a trial directory of the job, **and**
2. for containers, which carry Compose's labels: every container's
   ``com.docker.compose.project.working_dir`` lies inside one of the job's
   task directories, or its ``com.docker.compose.project.config_files`` names a
   file under the job's ``TMPDIR`` (when either is known).

A name match whose labels point elsewhere is reported as a collision and left
alone.  Networks and images carry the project label but not the working
directory, so for a project with no containers the name match decides.

Removal is ``docker compose -p NAME down --rmi local --volumes
--remove-orphans`` (it needs no Compose files), followed by ``docker network
rm`` / ``docker rmi`` for anything still labelled with the project.  Only run a
sweep while no Harbor process works on the job (the job lock guarantees it).
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

__all__ = [
    "ComposeProject",
    "DockerError",
    "SweepReport",
    "belongs_to_job",
    "compose_project_name",
    "find_orphan_projects",
    "job_trial_names",
    "list_compose_projects",
    "remove_projects",
    "sweep_job_orphans",
    "verifier_project_prefix",
]

_PROJECT_LABEL: Final = "com.docker.compose.project"
_WORKDIR_LABEL: Final = "com.docker.compose.project.working_dir"
_FILES_LABEL: Final = "com.docker.compose.project.config_files"

#: ``run(argv, timeout) -> (returncode, stdout, stderr)``; injectable for tests.
DockerRunner = Callable[[Sequence[str], float], tuple[int, str, str]]


class DockerError(RuntimeError):
    """A Docker command failed or Docker is unavailable."""


def _default_runner(argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
    try:
        completed = subprocess.run(
            list(argv),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise DockerError(f"docker is not installed or not on PATH: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise DockerError(f"{' '.join(argv[:3])} timed out after {timeout} s") from exc
    return completed.returncode, completed.stdout, completed.stderr


def compose_project_name(name: str) -> str:
    """Harbor's ``_sanitize_docker_compose_project_name`` (docker.py:97-110)."""
    lowered = name.lower()
    if not re.match(r"^[a-z0-9]", lowered):
        lowered = "0" + lowered
    return re.sub(r"[^a-z0-9_-]", "-", lowered)


def _env_project(trial_name: str) -> str:
    return compose_project_name(f"{trial_name}__env")


def verifier_project_prefix(trial_name: str) -> str:
    """The prefix shared by every separate-verifier project of ``trial_name``."""
    raw = f"{trial_name}__verifier"
    safe = "".join(char if char.isalnum() or char in "-._" else "_" for char in raw)
    return compose_project_name(safe)


@dataclass(frozen=True)
class ComposeProject:
    """Docker resources that carry one Compose project label."""

    name: str
    containers: tuple[str, ...] = ()
    networks: tuple[str, ...] = ()
    images: tuple[str, ...] = ()
    working_dirs: tuple[str, ...] = ()
    config_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class SweepReport:
    """What a sweep found and did."""

    removed: tuple[str, ...] = ()
    collisions: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    leftovers: tuple[str, ...] = field(default=())


def _lines(text: str) -> list[list[str]]:
    return [line.split("\t") for line in text.splitlines() if line.strip()]


def list_compose_projects(
    *, docker: str = "docker", runner: DockerRunner | None = None, timeout: float = 60.0
) -> dict[str, ComposeProject]:
    """Return every Compose project that has a container, network or image on this engine.

    Raises:
        DockerError: Docker is missing or a listing command failed.
    """
    run = runner or _default_runner
    containers: dict[str, list[str]] = {}
    workdirs: dict[str, set[str]] = {}
    files: dict[str, set[str]] = {}
    networks: dict[str, list[str]] = {}
    images: dict[str, list[str]] = {}

    fmt = "\t".join(
        [
            "{{.ID}}",
            f'{{{{.Label "{_PROJECT_LABEL}"}}}}',
            f'{{{{.Label "{_WORKDIR_LABEL}"}}}}',
            f'{{{{.Label "{_FILES_LABEL}"}}}}',
        ]
    )
    code, out, err = run(
        [docker, "ps", "-a", "--no-trunc", "--filter", f"label={_PROJECT_LABEL}", "--format", fmt],
        timeout,
    )
    if code != 0:
        raise DockerError(f"docker ps failed ({code}): {err.strip()}")
    for parts in _lines(out):
        parts += [""] * (4 - len(parts))
        cid, project, workdir, config_files = parts[:4]
        if not project:
            continue
        containers.setdefault(project, []).append(cid)
        if workdir:
            workdirs.setdefault(project, set()).add(workdir)
        for item in config_files.split(","):
            if item:
                files.setdefault(project, set()).add(item)

    code, out, err = run(
        [
            docker,
            "network",
            "ls",
            "--no-trunc",
            "--filter",
            f"label={_PROJECT_LABEL}",
            "--format",
            f'{{{{.ID}}}}\t{{{{.Label "{_PROJECT_LABEL}"}}}}',
        ],
        timeout,
    )
    if code != 0:
        raise DockerError(f"docker network ls failed ({code}): {err.strip()}")
    for parts in _lines(out):
        if len(parts) >= 2 and parts[1]:
            networks.setdefault(parts[1], []).append(parts[0])

    code, out, err = run(
        [docker, "image", "ls", "-q", "--no-trunc", "--filter", f"label={_PROJECT_LABEL}"],
        timeout,
    )
    if code != 0:
        raise DockerError(f"docker image ls failed ({code}): {err.strip()}")
    image_ids = sorted({line.strip() for line in out.splitlines() if line.strip()})
    if image_ids:
        inspect = [
            docker,
            "image",
            "inspect",
            "--format",
            f'{{{{.Id}}}}\t{{{{index .Config.Labels "{_PROJECT_LABEL}"}}}}',
        ]
        code, out, err = run([*inspect, *image_ids], timeout)
        if code != 0:
            # Other jobs on the engine tear down concurrently: an image can vanish between
            # listing and inspecting it.  Inspect one by one and skip the ones that are gone.
            found = []
            for image in image_ids:
                code, single, err = run([*inspect, image], timeout)
                if code == 0:
                    found.append(single)
                elif "no such image" not in err.lower():
                    raise DockerError(f"docker image inspect failed ({code}): {err.strip()}")
            out = "\n".join(found)
        for parts in _lines(out):
            if len(parts) >= 2 and parts[1] and parts[1] != "<no value>":
                images.setdefault(parts[1], []).append(parts[0])

    names = set(containers) | set(networks) | set(images)
    return {
        name: ComposeProject(
            name=name,
            containers=tuple(containers.get(name, ())),
            networks=tuple(networks.get(name, ())),
            images=tuple(images.get(name, ())),
            working_dirs=tuple(sorted(workdirs.get(name, ()))),
            config_files=tuple(sorted(files.get(name, ()))),
        )
        for name in sorted(names)
    }


def job_trial_names(job_dir: str | Path) -> list[str]:
    """Names of the subdirectories of a job directory (its trial directories)."""
    try:
        return sorted(child.name for child in Path(job_dir).iterdir() if child.is_dir())
    except (FileNotFoundError, NotADirectoryError):
        return []


def _inside(path: str, roots: Iterable[Path]) -> bool:
    candidate = os.path.normpath(path)
    for root in roots:
        base = os.path.normpath(str(root))
        if candidate == base or candidate.startswith(base.rstrip(os.sep) + os.sep):
            return True
    return False


def belongs_to_job(
    project: ComposeProject,
    trial_names: Iterable[str],
    *,
    task_paths: Iterable[str | Path] | None = None,
    tmp_dir: str | Path | None = None,
) -> bool | None:
    """Decide whether ``project`` belongs to a job; see the module docstring.

    Returns ``True`` (it is the job's), ``False`` (unrelated) or ``None`` (the
    name matches a trial of the job but the labels point elsewhere: a
    collision that must be left alone).
    """
    matched = False
    for trial in trial_names:
        if project.name == _env_project(trial) or project.name.startswith(
            verifier_project_prefix(trial)
        ):
            matched = True
            break
    if not matched:
        return False
    if not project.containers:
        return True
    roots = [Path(path) for path in task_paths] if task_paths is not None else []
    tmp = Path(tmp_dir) if tmp_dir is not None else None
    if not roots and tmp is None:
        return True
    by_workdir = (
        bool(roots)
        and bool(project.working_dirs)
        and all(_inside(workdir, roots) for workdir in project.working_dirs)
    )
    by_tmpdir = tmp is not None and any(_inside(item, [tmp]) for item in project.config_files)
    return True if (by_workdir or by_tmpdir) else None


def find_orphan_projects(
    job_dir: str | Path,
    *,
    task_paths: Iterable[str | Path] | None = None,
    tmp_dir: str | Path | None = None,
    docker: str = "docker",
    runner: DockerRunner | None = None,
) -> tuple[list[ComposeProject], list[ComposeProject]]:
    """List the job's leftover projects, and the name collisions that are not its.

    Returns ``(orphans, collisions)``.

    Raises:
        DockerError: Docker is unavailable.
    """
    trials = job_trial_names(job_dir)
    if not trials:
        return [], []
    orphans: list[ComposeProject] = []
    collisions: list[ComposeProject] = []
    for project in list_compose_projects(docker=docker, runner=runner).values():
        verdict = belongs_to_job(project, trials, task_paths=task_paths, tmp_dir=tmp_dir)
        if verdict is True:
            orphans.append(project)
        elif verdict is None:
            collisions.append(project)
    return orphans, collisions


def remove_projects(
    projects: Iterable[ComposeProject],
    *,
    docker: str = "docker",
    runner: DockerRunner | None = None,
    timeout: float = 180.0,
) -> tuple[list[str], list[str]]:
    """Remove each project's containers, networks, volumes and locally built images.

    Returns ``(removed project names, error messages)``.  Never raises for a
    single failed project.
    """
    run = runner or _default_runner
    removed: list[str] = []
    errors: list[str] = []
    for project in projects:
        try:
            code, _out, err = run(
                [
                    docker,
                    "compose",
                    "-p",
                    project.name,
                    "down",
                    "--rmi",
                    "local",
                    "--volumes",
                    "--remove-orphans",
                ],
                timeout,
            )
            if code != 0:
                errors.append(f"{project.name}: compose down exited {code}: {err.strip()[:500]}")
            for network in project.networks:
                run([docker, "network", "rm", network], 60.0)
            for image in project.images:
                run([docker, "rmi", image], 60.0)
            removed.append(project.name)
        except DockerError as exc:
            errors.append(f"{project.name}: {exc}")
    return removed, errors


def sweep_job_orphans(
    job_dir: str | Path,
    *,
    task_paths: Iterable[str | Path] | None = None,
    tmp_dir: str | Path | None = None,
    docker: str = "docker",
    runner: DockerRunner | None = None,
) -> SweepReport:
    """Find and remove the job's orphaned Compose projects; never raises.

    The listing is repeated afterwards; anything of the job's still present
    is reported in ``leftovers``.
    """
    try:
        orphans, collisions = find_orphan_projects(
            job_dir, task_paths=task_paths, tmp_dir=tmp_dir, docker=docker, runner=runner
        )
    except DockerError as exc:
        return SweepReport(errors=(str(exc),))
    if not orphans:
        return SweepReport(collisions=tuple(project.name for project in collisions))
    removed, errors = remove_projects(orphans, docker=docker, runner=runner)
    try:
        still, _ = find_orphan_projects(
            job_dir, task_paths=task_paths, tmp_dir=tmp_dir, docker=docker, runner=runner
        )
    except DockerError as exc:
        errors.append(f"re-listing after removal failed: {exc}")
        still = []
    return SweepReport(
        removed=tuple(removed),
        collisions=tuple(project.name for project in collisions),
        errors=tuple(errors),
        leftovers=tuple(project.name for project in still),
    )
