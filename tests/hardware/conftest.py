"""Shared fixtures for the hardware diagnostics tests.

No test here touches real hardware. Collectors get a ``FakeRunner`` that answers
from files under ``fixtures/``: ``captured`` files are real command output from
the development workstation, ``synthetic`` files are hand-written variants for
situations that machine cannot produce (see ``fixtures/README.md``).
"""

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from cascadebench import hardware as hw

FIXTURES = Path(__file__).parent / "fixtures"

REPO = "/home/user/projects/CascadeBench"
"""Repository path the healthy fake machine knows how to ``df``."""

WSL_ENV = {"WSL_DISTRO_NAME": "Ubuntu", "WSL_INTEROP": "/run/WSL/1_interop"}

Response = hw.CommandResult | Callable[[tuple[str, ...], float], hw.CommandResult]


def ok(stdout: str = "", stderr: str = "") -> hw.CommandResult:
    """A command that ran and exited 0."""
    return hw.CommandResult(argv=(), returncode=0, stdout=stdout, stderr=stderr)


def failed(returncode: int, stdout: str = "", stderr: str = "") -> hw.CommandResult:
    """A command that ran and exited non-zero."""
    return hw.CommandResult(argv=(), returncode=returncode, stdout=stdout, stderr=stderr)


def missing(argv: tuple[str, ...], timeout: float = 0.0) -> hw.CommandResult:
    """A program that is not installed (what ``run_command`` returns for it)."""
    return hw.CommandResult(argv=argv, error=f"{argv[0]}: command not found", missing=True)


def timed_out(argv: tuple[str, ...], timeout: float) -> hw.CommandResult:
    """A program that did not finish in time (what ``run_command`` returns for it)."""
    return hw.CommandResult(argv=argv, error=f"{argv[0]} timed out after {timeout:g} s")


class FakeRunner:
    """A command runner that answers from a table and records every call.

    A command that is not in the table behaves like a program that is not installed.
    """

    def __init__(self, responses: Mapping[Sequence[str], Response] | None = None) -> None:
        self.responses: dict[tuple[str, ...], Response] = {
            tuple(command): response for command, response in (responses or {}).items()
        }
        self.calls: list[tuple[tuple[str, ...], float]] = []

    def __call__(self, argv: Sequence[str], timeout: float) -> hw.CommandResult:
        key = tuple(argv)
        self.calls.append((key, timeout))
        response = self.responses.get(key)
        if response is None:
            return missing(key)
        if callable(response):
            return response(key, timeout)
        return dataclasses.replace(response, argv=key)

    def set(self, command: Sequence[str], response: Response) -> "FakeRunner":
        """Replace the answer to one command."""
        self.responses[tuple(command)] = response
        return self

    def remove(self, *commands: Sequence[str]) -> "FakeRunner":
        """Make commands behave as if the program were not installed."""
        for command in commands:
            self.responses.pop(tuple(command), None)
        return self

    def remove_program(self, program: str) -> "FakeRunner":
        """Uninstall a program: every command starting with it disappears."""
        for command in [key for key in self.responses if key[0] == program]:
            del self.responses[command]
        return self

    @property
    def commands(self) -> list[tuple[str, ...]]:
        """The commands that were run, in order."""
        return [command for command, _ in self.calls]


def _read(directory: str, name: str) -> str:
    """Fixture text decoded the way the real runner decodes subprocess output."""
    return hw.decode_output((FIXTURES / directory / name).read_bytes())


def _healthy_responses() -> dict[tuple[str, ...], Response]:
    """Answers of the development workstation, straight from the captured files."""

    def captured(name: str) -> hw.CommandResult:
        return ok(_read("captured", name))

    return {
        hw.UNAME_RELEASE: captured("uname_r.txt"),
        hw.UNAME_MACHINE: captured("uname_m.txt"),
        hw.CAT_OS_RELEASE: captured("os_release.txt"),
        hw.CAT_CPUINFO: captured("proc_cpuinfo.txt"),
        hw.CAT_MEMINFO: captured("proc_meminfo.txt"),
        hw.WSLPATH_ROOT: captured("wslpath_root.txt"),
        hw.WINDOWS_HOST_COMMAND: captured("windows_host.json"),
        hw.WSL_VERSION: captured("wsl_version.utf16le.bin"),
        hw.WSLINFO_VERSION: captured("wslinfo_wsl_version.txt"),
        hw.WSLCONFIG_COMMAND: captured("wslconfig_absent.json"),
        hw.VIRTUAL_DISKS_COMMAND: captured("virtual_disks.json"),
        hw.NVIDIA_SMI_QUERY: captured("nvidia_smi_query.csv"),
        hw.NVIDIA_SMI_VERSION: captured("nvidia_smi_version.txt"),
        hw.DOCKER_INFO: captured("docker_info.json"),
        hw.DOCKER_VERSION: captured("docker_version.json"),
        hw.DOCKER_COMPOSE_VERSION: captured("docker_compose_version.txt"),
        hw.DOCKER_BUILDX_VERSION: captured("docker_buildx_version.txt"),
        hw.df_command(REPO): captured("df_repository.txt"),
        hw.DOCKER_DESKTOP_DF: captured("df_docker_desktop.txt"),
        hw.UV_VERSION: captured("uv_version.txt"),
        hw.HARBOR_VERSION: captured("harbor_version.txt"),
        hw.GIT_VERSION: captured("git_version.txt"),
    }


def amend[M: BaseModel](model: M, **changes: Any) -> M:
    """Copy of a report model with some fields changed, validated again.

    ``unavailable`` reasons can be passed as a dict; reasons for fields that now
    have a value are dropped by the model itself.
    """
    data = model.model_dump()
    data.update(changes)
    return type(model).model_validate(data)


@pytest.fixture(scope="session")
def captured() -> Callable[[str], str]:
    """Read a captured fixture as text."""
    return lambda name: _read("captured", name)


@pytest.fixture(scope="session")
def captured_bytes() -> Callable[[str], bytes]:
    """Read a captured fixture as raw bytes."""
    return lambda name: (FIXTURES / "captured" / name).read_bytes()


@pytest.fixture(scope="session")
def synthetic() -> Callable[[str], str]:
    """Read a synthetic fixture as text."""
    return lambda name: _read("synthetic", name)


@pytest.fixture
def kit() -> SimpleNamespace:
    """Helpers for building fake machines: runner class, result builders, constants."""
    return SimpleNamespace(
        FakeRunner=FakeRunner,
        ok=ok,
        failed=failed,
        missing=missing,
        timed_out=timed_out,
        amend=amend,
        healthy=lambda: FakeRunner(_healthy_responses()),
        repo=REPO,
        wsl_env=dict(WSL_ENV),
    )


@pytest.fixture
def healthy_report(kit: SimpleNamespace) -> hw.HardwareReport:
    """The report of the development workstation, rebuilt from captured output."""
    return hw.collect_report(runner=kit.healthy(), repo_root=kit.repo, environ=kit.wsl_env)
