"""Record real command output from this machine into ``captured/``.

Run from anywhere:  python tests/hardware/fixtures/capture.py

Every command is read-only. Most are exactly the commands the diagnostics run,
taken from the constants in ``cascadebench.hardware``, so the fixtures are what
the parsers really see. Raw bytes are stored untouched except for three
identifiers that are replaced by neutral values: the Windows account name in
paths, the WSL distribution GUID and the Docker daemon ID.

The tests assert on numbers in these files (memory sizes, free space, counts),
so a new capture means updating those expected values. This script is not a
test and is not collected by pytest.
"""

import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

from cascadebench import hardware as hw

FIXTURES = Path(__file__).resolve().parent
OUT = FIXTURES / "captured"
REPO = FIXTURES.parents[2]

GUID = rb"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
ZERO = b"00000000-0000-0000-0000-000000000000"


def sanitize(data: bytes) -> bytes:
    """Neutralise the account name, the WSL distribution GUID and the Docker daemon ID.

    Well-known GUIDs, such as those of power schemes, are left alone.
    """
    data = re.sub(rb"(Users\\+)[^\\\"]+", rb"\1user", data)
    data = re.sub(rb"\{" + GUID + rb"\}", b"{" + ZERO + b"}", data)
    return re.sub(rb'("ID":")' + GUID + rb'"', rb"\g<1>" + ZERO + b'"', data)


def capture(
    name: str,
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    stream: str = "stdout",
    clean: bool = True,
) -> None:
    """Run one command and store its stdout or stderr under ``captured/<name>``."""
    completed = subprocess.run(
        list(argv), capture_output=True, stdin=subprocess.DEVNULL, timeout=120, check=False, env=env
    )
    data = getattr(completed, stream)
    (OUT / name).write_bytes(sanitize(data) if clean else data)
    print(f"{name:42} exit {completed.returncode:<4} {len(data):>7} bytes")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    base = {**os.environ, "LC_ALL": "C", "HARBOR_TELEMETRY": "0"}
    down = {**base, "DOCKER_HOST": "unix:///nonexistent/docker.sock"}
    desktop = ("wsl.exe", "-d", hw.DOCKER_DESKTOP_DISTRIBUTION, "--cd", "/", "-e", "df")
    failing_probe = hw.powershell_command(
        "$ErrorActionPreference = 'Stop'\nGet-CimInstance Win32_NoSuchClass"
    )

    capture("uname_r.txt", hw.UNAME_RELEASE, env=base)
    capture("uname_m.txt", hw.UNAME_MACHINE, env=base)
    capture("os_release.txt", hw.CAT_OS_RELEASE, env=base)
    capture("proc_cpuinfo.txt", hw.CAT_CPUINFO, env=base)
    capture("proc_meminfo.txt", hw.CAT_MEMINFO, env=base)
    capture("wslpath_root.txt", hw.WSLPATH_ROOT, env=base)

    capture("windows_host.json", hw.WINDOWS_HOST_COMMAND, env=base)
    capture("wslconfig_absent.json", hw.WSLCONFIG_COMMAND, env=base)
    capture("virtual_disks.json", hw.VIRTUAL_DISKS_COMMAND, env=base)
    capture("powershell_error.clixml.txt", failing_probe, env=base, stream="stderr")
    capture("wsl_version.utf16le.bin", hw.WSL_VERSION, env=base, clean=False)
    capture("wslinfo_wsl_version.txt", hw.WSLINFO_VERSION, env=base)
    capture(
        "wsl_unknown_distribution.utf16le.bin",
        ("wsl.exe", "-d", "no-such-distribution", "--cd", "/", "-e", "df", "-PTk"),
        env=base,
        clean=False,
    )

    capture("nvidia_smi_query.csv", hw.NVIDIA_SMI_QUERY, env=base)
    capture("nvidia_smi_version.txt", hw.NVIDIA_SMI_VERSION, env=base)

    capture("docker_info.json", hw.DOCKER_INFO, env=base)
    capture("docker_version.json", hw.DOCKER_VERSION, env=base)
    capture("docker_compose_version.txt", hw.DOCKER_COMPOSE_VERSION, env=base)
    capture("docker_buildx_version.txt", hw.DOCKER_BUILDX_VERSION, env=base)
    capture("docker_info_daemon_down.json", hw.DOCKER_INFO, env=down)
    capture("docker_info_daemon_down.stderr.txt", hw.DOCKER_INFO, env=down, stream="stderr")
    capture("docker_version_daemon_down.json", hw.DOCKER_VERSION, env=down)
    capture("docker_version_daemon_down.stderr.txt", hw.DOCKER_VERSION, env=down, stream="stderr")

    capture("df_repository.txt", hw.df_command(str(REPO)), env=base)
    capture("df_docker_desktop.txt", hw.DOCKER_DESKTOP_DF, env=base)
    capture("df_device_with_spaces.txt", hw.df_command("/Docker/host"), env=base)
    capture("df_byte_blocks.txt", (*desktop, "-PT", "-B1", "/mnt/docker-desktop-disk"), env=base)
    capture(
        "df_missing_path.stderr.txt",
        hw.df_command("/nonexistent/path"),
        env=base,
        stream="stderr",
    )

    capture("uv_version.txt", hw.UV_VERSION, env=base)
    capture("harbor_version.txt", hw.HARBOR_VERSION, env=base)
    capture("git_version.txt", hw.GIT_VERSION, env=base)


if __name__ == "__main__":
    main()
