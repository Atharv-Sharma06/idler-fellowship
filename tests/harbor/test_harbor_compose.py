"""Orphaned Compose projects: naming, ownership rules, listing and removal (fake docker)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest
from harbor.environments.docker.docker import _sanitize_docker_compose_project_name
from harbor.trial.trial import Trial

from cascadebench.harbor import (
    ComposeProject,
    belongs_to_job,
    compose_project_name,
    find_orphan_projects,
    list_compose_projects,
    sweep_job_orphans,
    verifier_project_prefix,
)

TRIALS = ["hello-smoke__LL9cjrP", "Odd.Name_x__AbCdEfG", "a" * 32 + "__ZzYyXx1"]


@pytest.mark.parametrize("trial", TRIALS)
def test_names_match_harbor(trial: str) -> None:
    assert compose_project_name(f"{trial}__env") == _sanitize_docker_compose_project_name(
        f"{trial}__env"
    )
    for key in ("main", "a-very-long-verifier-key-name-that-forces-truncation"):
        fake_self = SimpleNamespace(config=SimpleNamespace(trial_name=trial))
        session = Trial._separate_verifier_session_id(fake_self, key)  # type: ignore[arg-type]
        project = _sanitize_docker_compose_project_name(session)
        assert project.startswith(verifier_project_prefix(trial)), (project, key)


def _project(name: str, **fields: object) -> ComposeProject:
    return ComposeProject(name=name, **fields)  # type: ignore[arg-type]


def test_ownership_rules(tmp_path: Path) -> None:
    task = tmp_path / "tasks" / "hello-smoke"
    tmp_dir = tmp_path / "tmp" / "job"
    trials = ["hello-smoke__LL9cjrP"]
    ours = _project(
        "hello-smoke__ll9cjrp__env",
        containers=("c1",),
        working_dirs=(str(task / "environment"),),
        config_files=(str(tmp_dir / "tmpabc" / "docker-compose-environment.json"),),
    )
    assert belongs_to_job(ours, trials, task_paths=[task], tmp_dir=tmp_dir) is True
    verifier = _project(
        "hello-smoke__ll9cjrp__verifier__main",
        containers=("c2",),
        working_dirs=(str(task / "environment"),),
    )
    assert belongs_to_job(verifier, trials, task_paths=[task]) is True
    # Same name, labels elsewhere: a collision, left alone.
    foreign = _project(
        "hello-smoke__ll9cjrp__env",
        containers=("c3",),
        working_dirs=("/somewhere/else/environment",),
        config_files=("/tmp/tmpzz/x.json",),
    )
    assert belongs_to_job(foreign, trials, task_paths=[task], tmp_dir=tmp_dir) is None
    # Unrelated name.
    assert belongs_to_job(_project("other__abcdefg__env", containers=("c4",)), trials) is False
    # A prefix of another task's name must not match.
    assert belongs_to_job(_project("hello-smoke__ll9cjrpx__env"), trials) is False
    # Leftover network or image only: the name decides.
    assert (
        belongs_to_job(
            _project("hello-smoke__ll9cjrp__env", networks=("n1",)), trials, task_paths=[task]
        )
        is True
    )


class FakeDocker:
    """Answers the listing commands from a table and records every call."""

    def __init__(
        self, containers: str = "", networks: str = "", image_ids: str = "", images: str = ""
    ) -> None:
        self.calls: list[list[str]] = []
        self.outputs = {"ps": containers, "network": networks, "ls": image_ids, "inspect": images}
        self.removed: set[str] = set()

    def __call__(self, argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
        args = list(argv)
        self.calls.append(args)
        if args[1] == "compose":
            self.removed.add(args[3])
            return 0, "", ""
        if args[1] == "ps":
            lines = [
                line
                for line in self.outputs["ps"].splitlines()
                if line.split("\t")[1] not in self.removed
            ]
            return 0, "\n".join(lines), ""
        if args[1] == "network" and args[2] == "ls":
            lines = [
                line
                for line in self.outputs["network"].splitlines()
                if line.split("\t")[1] not in self.removed
            ]
            return 0, "\n".join(lines), ""
        if args[1] == "image" and args[2] == "ls":
            return 0, self.outputs["ls"], ""
        if args[1] == "image" and args[2] == "inspect":
            return 0, self.outputs["inspect"], ""
        return 0, "", ""


def _job(tmp_path: Path) -> tuple[Path, Path]:
    job = tmp_path / "jobs" / "rt-job"
    (job / "hello-smoke__LL9cjrP").mkdir(parents=True)
    task = tmp_path / "tasks" / "hello-smoke"
    return job, task


def test_listing_parses_containers_networks_and_images(tmp_path: Path) -> None:
    docker = FakeDocker(
        containers="cid1\tproj-a__env\t/w/a\t/t/1.json,/t/2.json\ncid2\tproj-b__env\t/w/b\t\n",
        networks="nid1\tproj-a__env\nnid9\tproj-c__env\n",
        image_ids="sha256:img1\n",
        images="sha256:img1\tproj-a__env\n",
    )
    projects = list_compose_projects(runner=docker)
    assert set(projects) == {"proj-a__env", "proj-b__env", "proj-c__env"}
    a = projects["proj-a__env"]
    assert a.containers == ("cid1",) and a.networks == ("nid1",) and a.images == ("sha256:img1",)
    assert a.working_dirs == ("/w/a",) and a.config_files == ("/t/1.json", "/t/2.json")
    assert projects["proj-c__env"].containers == ()


def test_listing_survives_an_image_vanishing_mid_listing() -> None:
    """Seen live: another job's teardown removed an image between `image ls` and `inspect`."""

    class Racy(FakeDocker):
        def __call__(self, argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
            args = list(argv)
            if args[1:3] == ["image", "inspect"]:
                self.calls.append(args)
                ids = args[5:]
                if "sha256:gone" in ids:
                    if len(ids) > 1:
                        return 1, "", "Error response from daemon: No such image: sha256:gone"
                    return 1, "", "Error: No such image: sha256:gone"
                return 0, "\n".join(f"{i}\tproj-a__env" for i in ids), ""
            return super().__call__(argv, timeout)

    docker = Racy(image_ids="sha256:gone\nsha256:kept\n")
    projects = list_compose_projects(runner=docker)
    assert projects["proj-a__env"].images == ("sha256:kept",)


def test_sweep_removes_only_the_jobs_projects(tmp_path: Path) -> None:
    job, task = _job(tmp_path)
    docker = FakeDocker(
        containers=(
            f"c1\thello-smoke__ll9cjrp__env\t{task}/environment\t\n"
            f"c2\thello-smoke__ll9cjrp__verifier__main\t{task}/environment\t\n"
            "c3\tsomeone-else__abcdefg__env\t/other/environment\t\n"
        ),
        networks="n1\thello-smoke__ll9cjrp__env\nn3\tsomeone-else__abcdefg__env\n",
    )
    report = sweep_job_orphans(job, task_paths=[task], runner=docker)
    assert sorted(report.removed) == [
        "hello-smoke__ll9cjrp__env",
        "hello-smoke__ll9cjrp__verifier__main",
    ]
    assert report.leftovers == () and report.errors == ()
    downs = [call for call in docker.calls if call[1] == "compose"]
    assert all(
        call[2:4] == ["-p", call[3]] and "down" in call and "--rmi" in call for call in downs
    )
    assert "someone-else__abcdefg__env" not in docker.removed


def test_sweep_leaves_collisions_alone(tmp_path: Path) -> None:
    job, task = _job(tmp_path)
    docker = FakeDocker(containers="c1\thello-smoke__ll9cjrp__env\t/not/our/task/environment\t\n")
    report = sweep_job_orphans(job, task_paths=[task], runner=docker)
    assert report.removed == ()
    assert report.collisions == ("hello-smoke__ll9cjrp__env",)
    assert not any(call[1] == "compose" for call in docker.calls)


def test_sweep_never_raises_when_docker_fails(tmp_path: Path) -> None:
    job, task = _job(tmp_path)

    def broken(argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
        return 1, "", "Cannot connect to the Docker daemon"

    report = sweep_job_orphans(job, task_paths=[task], runner=broken)
    assert report.errors and "docker ps failed" in report.errors[0]


def test_empty_job_directory_needs_no_docker(tmp_path: Path) -> None:
    def must_not_run(argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
        raise AssertionError("docker must not be called")

    assert find_orphan_projects(tmp_path / "absent", runner=must_not_run) == ([], [])
