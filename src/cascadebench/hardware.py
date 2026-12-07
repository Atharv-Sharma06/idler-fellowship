"""Hardware and software diagnostics for the CascadeBench harness.

The report built here is the recorded experimental environment and the basis
for choosing concurrency limits. Every value is therefore either read from the
machine or marked ``unavailable`` together with the reason; nothing is guessed
and nothing is cached between calls.

Layout of this module:

* ``run_command`` is the only place that starts a subprocess. Every collector
  takes a ``Runner`` so tests can replace it, and every call carries a timeout.
* ``parse_*`` functions are pure: text in, data out.
* ``collect_*`` functions call the runner and the parsers and never raise.
* ``evaluate_expectations`` turns the collected areas into ``ok`` / ``warn`` /
  ``fail`` findings against an ``ExpectedSpec``.
* ``HardwareReport`` is the pydantic model of the whole report, with
  ``to_markdown`` and ``to_json``.

Everything the collectors run is read-only. The one exception is the I/O test,
which only runs when asked for (``--io-test``) and writes a temporary file in
the repository's ``.scratch`` directory. The file is unlinked the moment it is
created, so nothing stays behind even if the process is killed.

Command line: ``python -m cascadebench.hardware --help``, or the wrapper
``scripts/diagnose.sh``, which loads the project environment first. The exit
status is 1 when any finding is ``fail``, 2 for a usage or output error, and 0
otherwise. The repository reported on is ``--repo-root``, else
``$CASCADEBENCH_ROOT``, else the source checkout this module runs from; the
current directory is never assumed to be it.
"""

import argparse
import base64
import codecs
import contextlib
import csv
import html
import json
import math
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal, NamedTuple, Protocol, Self, TextIO

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

KIB = 1 << 10
MIB = 1 << 20
GIB = 1 << 30

DEFAULT_TIMEOUT_S = 20.0
"""Timeout applied to each subprocess unless the caller passes another one."""

WINDOWS_PROBE_TIMEOUT_FACTOR = 3.0
"""PowerShell probes ask WMI several questions, so they get this many timeouts."""

IO_TEST_BYTES = GIB
"""Size of the temporary file written by the optional I/O test."""

MAX_SPEC_GIB = float(1 << 30)
"""Largest size an ``ExpectedSpec`` accepts, in GiB: 2**60 bytes, so byte counts stay exact."""

MIN_PER_TRIAL_GIB = 1 / GIB
"""Smallest per-trial memory limit an ``ExpectedSpec`` accepts, in GiB: one byte."""

NOT_APPLICABLE = "not applicable"
"""Prefix of reasons for values that do not exist on this kind of system."""

Status = Literal["ok", "warn", "fail"]


# ---------------------------------------------------------------------------
# Running commands
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Outcome of one command: either its output or the reason it did not run."""

    argv: tuple[str, ...]
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    missing: bool = False

    @property
    def ok(self) -> bool:
        """True when the command ran and exited with status 0."""
        return self.error is None and self.returncode == 0

    def failure(self) -> str:
        """One-line reason why the command did not succeed."""
        if self.error is not None:
            return self.error
        name = self.argv[0] if self.argv else "command"
        detail = first_line(clixml_error_text(self.stderr)) or first_line(self.stdout)
        if detail.startswith(("{", "[")):
            detail = ""  # structured output on stdout is not an error message
        suffix = f": {detail[:300]}" if detail else ""
        return f"{name} exited with status {self.returncode}{suffix}"


class Runner(Protocol):
    """Anything that can run a command with a timeout and report the result."""

    def __call__(self, argv: Sequence[str], timeout: float) -> CommandResult: ...


_CLIXML_ERROR = re.compile(r'<S S="Error">(.*?)</S>', re.DOTALL)
_CLIXML_ESCAPE = re.compile(r"_x([0-9A-Fa-f]{4})_")


def clixml_error_text(text: str) -> str:
    """Readable error text from a PowerShell CLIXML stream; other text is returned as is.

    Run with ``-EncodedCommand``, Windows PowerShell serialises its error and
    progress streams to stderr as XML that starts with ``#< CLIXML``. Only the
    error strings are kept, so a stream holding nothing but progress records
    gives an empty string.
    """
    if not text.lstrip().startswith("#< CLIXML"):
        return text
    parts = (
        _CLIXML_ESCAPE.sub(lambda match: chr(int(match.group(1), 16)), html.unescape(part))
        for part in _CLIXML_ERROR.findall(text)
    )
    return "".join(parts).replace("\r\n", "\n").replace("\r", "\n")


def decode_output(data: bytes) -> str:
    """Decode subprocess output and normalise its line endings.

    Linux tools print UTF-8. Windows tools reached through WSL interop may print
    UTF-16 (``wsl.exe`` does, without a byte-order mark) and end lines with a
    carriage return. Undecodable bytes become U+FFFD instead of raising.
    """
    if not data:
        return ""
    if data.startswith(codecs.BOM_UTF8):
        text = data[len(codecs.BOM_UTF8) :].decode("utf-8", errors="replace")
    elif data.startswith(codecs.BOM_UTF16_LE):
        text = data[2:].decode("utf-16-le", errors="replace")
    elif data.startswith(codecs.BOM_UTF16_BE):
        text = data[2:].decode("utf-16-be", errors="replace")
    else:
        text = data.decode(_guess_utf16(data) or "utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")


def _guess_utf16(data: bytes) -> str | None:
    """Spot UTF-16 without a BOM: mostly-ASCII text has a NUL in every other byte.

    At least two such NULs, making up 30 % of the byte pairs, are required, so a
    stray NUL in UTF-8 output is not mistaken for UTF-16.
    """
    sample = data[:4096]
    pairs = len(sample) // 2
    even_nuls = sample[0::2].count(0)
    odd_nuls = sample[1::2].count(0)
    threshold = max(2.0, pairs * 0.3)
    if odd_nuls >= threshold and even_nuls * 4 <= odd_nuls:
        return "utf-16-le"
    if even_nuls >= threshold and odd_nuls * 4 <= even_nuls:
        return "utf-16-be"
    return None


def _child_environment() -> dict[str, str]:
    """Environment for child processes: untranslated output, no Harbor telemetry."""
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["HARBOR_TELEMETRY"] = "0"
    # Console scripts of the running interpreter's environment (harbor) should be
    # found even when the virtualenv is not activated. Appending never overrides
    # what the caller's PATH already resolves.
    interpreter_dir = str(Path(sys.executable).parent) if sys.executable else ""
    entries = [entry for entry in env.get("PATH", "").split(os.pathsep) if entry]
    if interpreter_dir and interpreter_dir not in entries:
        entries.append(interpreter_dir)
    env["PATH"] = os.pathsep.join(entries)
    return env


def run_command(argv: Sequence[str], timeout: float) -> CommandResult:
    """Run ``argv`` without a shell, with a timeout, capturing output. Never raises."""
    args = tuple(str(part) for part in argv)
    if not args:
        return CommandResult(argv=args, error="empty command")
    try:
        completed = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
            env=_child_environment(),
        )
    except FileNotFoundError:
        return CommandResult(argv=args, error=f"{args[0]}: command not found", missing=True)
    except subprocess.TimeoutExpired:
        return CommandResult(argv=args, error=f"{args[0]} timed out after {timeout:g} s")
    except OSError as exc:
        detail = exc.strerror or str(exc)
        return CommandResult(argv=args, error=f"{args[0]} could not be started: {detail}")
    return CommandResult(
        argv=args,
        returncode=completed.returncode,
        stdout=decode_output(completed.stdout),
        stderr=decode_output(completed.stderr),
    )


# Where programs live that are installed but can be missing from PATH. WSL keeps
# the Windows tools under /mnt/c and mounts the GPU tools itself; both drop off
# PATH when wsl.conf sets appendWindowsPath=false or a service manager supplies a
# minimal PATH. uv's installer uses ~/.local/bin, which only login shells add.
_FALLBACK_PATHS: dict[str, str] = {
    "powershell.exe": "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
    "wsl.exe": "/mnt/c/Windows/System32/wsl.exe",
    "nvidia-smi": "/usr/lib/wsl/lib/nvidia-smi",
    "uv": "~/.local/bin/uv",
}


def _fallback_path(program: str) -> str | None:
    """Usual location of ``program`` when it is not on PATH, or ``None`` if it has none."""
    fallback = _FALLBACK_PATHS.get(program)
    if fallback is None or not fallback.startswith("~"):
        return fallback
    try:
        return str(Path(fallback).expanduser())
    except RuntimeError:  # there is no home directory to expand
        return None


def _run(runner: Runner, argv: Sequence[str], timeout: float) -> CommandResult:
    """Call ``runner`` and return a result even if the runner itself raises.

    A program that is not on PATH is retried once at its usual location (see
    ``_FALLBACK_PATHS``).
    """
    result = _call(runner, argv, timeout)
    fallback = _fallback_path(argv[0]) if argv else None
    if result.missing and fallback:
        retry = _call(runner, [fallback, *argv[1:]], timeout)
        if not retry.missing:
            return retry
    return result


def _call(runner: Runner, argv: Sequence[str], timeout: float) -> CommandResult:
    try:
        return runner(argv, timeout)
    except Exception as exc:
        name = argv[0] if argv else "command"
        return CommandResult(
            argv=tuple(argv), error=f"{name} could not be run: {type(exc).__name__}: {exc}"
        )


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def first_line(text: str) -> str:
    """First non-empty line of ``text``, stripped, or an empty string."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)(?:i?b)?\s*$", re.IGNORECASE)
_SIZE_FACTORS = {"": 1, "k": KIB, "m": MIB, "g": GIB, "t": 1 << 40}


def parse_size(text: str) -> int | None:
    """Parse ``8GB``, ``512MB`` or ``4096`` into bytes; ``None`` if it is not a size.

    Multiples are binary (1 GB = 2**30 bytes), which is how WSL reads ``.wslconfig``.
    """
    match = _SIZE.match(text)
    if match is None:
        return None
    return int(float(match.group(1)) * _SIZE_FACTORS[match.group(2).lower()])


def format_bytes(value: int, digits: int = 2) -> str:
    """Render a byte count in binary units, for example ``31.07 GiB``."""
    if abs(value) >= GIB:
        return f"{value / GIB:.{digits}f} GiB"
    if abs(value) >= MIB:
        return f"{value / MIB:.{digits}f} MiB"
    if abs(value) >= KIB:
        return f"{value / KIB:.{digits}f} KiB"
    return f"{value} bytes"


def format_timeout(seconds: int) -> str:
    """Render a Windows idle timeout; zero means the timer is disabled."""
    if seconds == 0:
        return "never"
    if seconds % 60 == 0:
        return f"{seconds // 60} min"
    return f"{seconds} s"


_VERSION = re.compile(r"\d+(?:\.\d+)+(?:[.+-][0-9A-Za-z]+)*")
_PREFIXED_VERSION = re.compile(r"(?:\bv)?" + _VERSION.pattern)


def parse_tool_version(text: str, *, keep_prefix: bool = False) -> str | None:
    """Pick the version number out of a ``--version`` line such as ``git version 2.53.0``.

    With ``keep_prefix`` a leading ``v`` is kept when the tool prints one, so a
    Docker plugin's ``v0.38.1`` stays exactly as the plugin states it.
    """
    pattern = _PREFIXED_VERSION if keep_prefix else _VERSION
    match = pattern.search(first_line(text))
    return match.group(0) if match else None


def parse_json_object(text: str) -> dict[str, Any]:
    """Return the JSON object embedded in ``text``; raise ``ValueError`` if there is none."""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the output")
    document = json.loads(text[start : end + 1])
    if not isinstance(document, dict):
        raise ValueError("the JSON output is not an object")
    return document


def _text(value: Any) -> str | None:
    """A stripped, non-empty string, or ``None``."""
    if value is None or isinstance(value, (dict, list)):
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _int(value: Any) -> int | None:
    """An integer from a JSON number or digit string, or ``None``."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str) and re.fullmatch(r"\s*-?\d+\s*", value):
        return int(value)
    return None


def _as_list(value: Any) -> list[dict[str, Any]]:
    """Normalise ``null`` / one object / a list of objects to a list of objects.

    PowerShell unwraps one-element arrays, so the same query yields an object on
    one machine and an array on another.
    """
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


# ---------------------------------------------------------------------------
# Report models
# ---------------------------------------------------------------------------

_AREA_BOOKKEEPING = frozenset({"available", "reason", "unavailable"})


class Area(BaseModel):
    """Base class for one area of the report.

    Every field of a subclass is optional. A field left as ``None`` always has an
    entry in ``unavailable`` saying why, so a missing value is never silent.
    ``available`` is false only when nothing at all could be collected. Reasons
    that start with ``not applicable`` mark values that do not exist on this kind
    of system (the Windows host view on bare-metal Linux, say) rather than values
    that failed to be read.
    """

    model_config = ConfigDict(extra="forbid")

    available: bool = True
    reason: str | None = None
    unavailable: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _explain_missing(self) -> Self:
        fallback = self.reason or "not reported"
        for name in type(self).model_fields:
            if name in _AREA_BOOKKEEPING:
                continue
            value = getattr(self, name)
            if value is None or value == []:
                self.unavailable.setdefault(name, fallback)
            else:
                self.unavailable.pop(name, None)
        return self

    def gaps(self, prefix: str) -> dict[str, str]:
        """Values that should exist but could not be read, keyed by dotted name."""
        if not self.available:
            reason = self.reason or "not reported"
            return {} if reason.startswith(NOT_APPLICABLE) else {prefix: reason}
        found = {
            f"{prefix}.{name}": reason
            for name, reason in self.unavailable.items()
            if not reason.startswith(NOT_APPLICABLE)
        }
        for name in type(self).model_fields:
            value = getattr(self, name)
            if isinstance(value, Area):
                found.update(value.gaps(f"{prefix}.{name}"))
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    if isinstance(item, Area):
                        found.update(item.gaps(f"{prefix}.{name}[{index}]"))
        return found


class LinuxInfo(Area):
    """The Linux system the harness runs in (the WSL 2 guest on the expected machine)."""

    distribution: str | None = None
    distribution_id: str | None = None
    distribution_version: str | None = None
    kernel: str | None = None
    architecture: str | None = None
    is_wsl: bool | None = None
    is_wsl2: bool | None = None
    wsl_evidence: str | None = None
    wsl_distro_name: str | None = None
    cpu_model: str | None = None
    logical_cpus: int | None = None
    memory_total_bytes: int | None = None
    memory_available_bytes: int | None = None
    swap_total_bytes: int | None = None
    swap_free_bytes: int | None = None


class MemoryModule(BaseModel):
    """One installed memory module as reported by SMBIOS."""

    model_config = ConfigDict(extra="forbid")

    slot: str | None = None
    capacity_bytes: int | None = None
    memory_type: str | None = None
    speed: int | None = None
    configured_speed: int | None = None


class PhysicalDisk(BaseModel):
    """One physical disk of the Windows host."""

    model_config = ConfigDict(extra="forbid")

    model: str | None = None
    media_type: str | None = None
    bus_type: str | None = None
    size_bytes: int | None = None


class WindowsHostInfo(Area):
    """The Windows host, read through WSL interop."""

    edition: str | None = None
    version: str | None = None
    build: str | None = None
    update_revision: int | None = None
    display_version: str | None = None
    os_architecture: str | None = None
    system_manufacturer: str | None = None
    system_model: str | None = None
    cpu_name: str | None = None
    cpu_sockets: int | None = None
    cpu_cores: int | None = None
    cpu_logical_processors: int | None = None
    memory_usable_bytes: int | None = None
    memory_installed_bytes: int | None = None
    memory_modules: list[MemoryModule] = Field(default_factory=list)
    physical_disks: list[PhysicalDisk] = Field(default_factory=list)
    system_drive: str | None = None
    system_drive_filesystem: str | None = None
    system_drive_size_bytes: int | None = None
    system_drive_free_bytes: int | None = None
    pagefile_path: str | None = None
    pagefile_allocated_bytes: int | None = None
    pagefile_system_managed: bool | None = None
    sleep_ac_timeout_s: int | None = None
    hibernate_ac_timeout_s: int | None = None
    wsl_version: str | None = None
    wsl_kernel_version: str | None = None


class WslConfig(BaseModel):
    """The ``[wsl2]`` section of ``.wslconfig``. ``None`` means the key is not set."""

    model_config = ConfigDict(extra="forbid")

    memory: str | None = None
    memory_bytes: int | None = None
    processors: int | None = None
    swap: str | None = None
    swap_bytes: int | None = None
    settings: dict[str, str] = Field(default_factory=dict)


class WslLimitsInfo(Area):
    """Configured WSL 2 limits and the limits observed inside the VM."""

    wslconfig_path: str | None = None
    wslconfig_exists: bool | None = None
    wslconfig: WslConfig | None = None
    limits_source: str | None = None
    effective_memory_bytes: int | None = None
    effective_processors: int | None = None
    effective_swap_bytes: int | None = None
    host_memory_bytes: int | None = None
    host_logical_processors: int | None = None
    memory_fraction_of_host: float | None = None


class FilesystemUsage(Area):
    """Type, size and free space of one filesystem, plus its Windows backing under WSL 2.

    ``free_bytes`` is the "Available" column of ``df``: what an unprivileged
    process can still write, which on ext4 leaves out the blocks reserved for
    root. Under WSL 2 the filesystem lives in a virtual disk file that grows on a
    Windows drive, so ``host_drive_free_bytes`` is a second, independent ceiling.
    """

    path: str | None = None
    measured_in: str | None = None
    device: str | None = None
    filesystem_type: str | None = None
    size_bytes: int | None = None
    used_bytes: int | None = None
    free_bytes: int | None = None
    mount_point: str | None = None
    host_file: str | None = None
    host_file_bytes: int | None = None
    host_drive: str | None = None
    host_drive_free_bytes: int | None = None


class DisksInfo(Area):
    """Filesystems that hold the repository and Docker's data root."""

    repository: FilesystemUsage = Field(default_factory=FilesystemUsage)
    docker_data_root: FilesystemUsage = Field(default_factory=FilesystemUsage)


class GpuDevice(Area):
    """One GPU as reported by nvidia-smi. Memory is in MiB, as nvidia-smi prints it."""

    index: int | None = None
    name: str | None = None
    driver_version: str | None = None
    memory_total_mib: int | None = None
    memory_used_mib: int | None = None
    temperature_c: float | None = None
    utilization_percent: float | None = None


class GpuInfo(Area):
    """GPUs visible to nvidia-smi and the versions of the NVIDIA tools."""

    gpus: list[GpuDevice] = Field(default_factory=list)
    nvidia_smi_version: str | None = None
    nvml_version: str | None = None
    cuda_version: str | None = None


class DockerInfo(Area):
    """Docker client and daemon."""

    client_version: str | None = None
    server_reachable: bool | None = None
    server_version: str | None = None
    platform_name: str | None = None
    operating_system: str | None = None
    kernel_version: str | None = None
    architecture: str | None = None
    cpus: int | None = None
    memory_bytes: int | None = None
    storage_driver: str | None = None
    runtimes: list[str] = Field(default_factory=list)
    default_runtime: str | None = None
    cgroup_version: str | None = None
    root_dir: str | None = None
    compose_version: str | None = None
    buildx_version: str | None = None
    images: int | None = None
    containers: int | None = None
    containers_running: int | None = None
    containers_paused: int | None = None
    containers_stopped: int | None = None


class ToolsInfo(Area):
    """Versions of the tools the harness depends on."""

    python: str | None = None
    python_executable: str | None = None
    uv: str | None = None
    harbor: str | None = None
    git: str | None = None


class IoTestResult(Area):
    """Result of the optional write-then-read test. MB means 10**6 bytes."""

    directory: str | None = None
    size_bytes: int | None = None
    write_seconds: float | None = None
    read_seconds: float | None = None
    write_mb_per_s: float | None = None
    read_mb_per_s: float | None = None
    page_cache_dropped: bool | None = None


class Finding(BaseModel):
    """One conclusion about the machine, in one sentence."""

    model_config = ConfigDict(extra="forbid")

    check: str
    status: Status
    message: str


class ExpectedSpec(BaseModel):
    """What the machine is expected to be, plus the inputs of the concurrency bound.

    The defaults describe the workstation this project was planned for: an RTX
    5090 with 32 GB of VRAM, 64 GB of system RAM, x86-64, Ubuntu on WSL 2 and
    Docker Desktop on its WSL 2 backend. Memory sizes are binary (GiB), which is
    what "GB" means for RAM. ``nominal_tolerance`` allows for firmware and
    drivers not exposing all of a nominal capacity: a 32 GB card reports about
    32607 MiB, not 32768.

    ``distribution_id`` is compared with ``ID`` in ``/etc/os-release`` and
    ``docker_platform_contains`` with the platform and operating system names the
    Docker daemon reports; an empty string accepts anything. Sizes are limited to
    ``MAX_SPEC_GIB`` and the per-trial limit is at least one byte, so every size
    converts to a whole, positive number of bytes.
    """

    model_config = ConfigDict(extra="forbid")

    gpu_name_contains: str = "RTX 5090"
    min_vram_gib: float = Field(default=32.0, ge=0, le=MAX_SPEC_GIB, allow_inf_nan=False)
    min_host_ram_gib: float = Field(default=64.0, ge=0, le=MAX_SPEC_GIB, allow_inf_nan=False)
    architecture: str = "x86_64"
    distribution_id: str = "ubuntu"
    require_wsl2: bool = True
    require_docker: bool = True
    docker_platform_contains: str = "Docker Desktop"
    nominal_tolerance: float = Field(default=0.03, ge=0, lt=1, allow_inf_nan=False)
    memory_headroom_gib: float = Field(default=8.0, ge=0, le=MAX_SPEC_GIB, allow_inf_nan=False)
    per_trial_memory_gib: float = Field(
        default=4.0, ge=MIN_PER_TRIAL_GIB, le=MAX_SPEC_GIB, allow_inf_nan=False
    )


class CapacityEstimate(BaseModel):
    """Memory-derived upper bound on concurrent trials and the numbers behind it."""

    model_config = ConfigDict(extra="forbid")

    memory_bytes: int | None = None
    memory_source: str | None = None
    headroom_bytes: int
    per_trial_bytes: int
    max_concurrent_trials: int | None = None


# ---------------------------------------------------------------------------
# Collector plumbing
# ---------------------------------------------------------------------------


@dataclass
class _Draft:
    """Values and missing-value reasons gathered while a collector runs."""

    values: dict[str, Any] = field(default_factory=dict)
    missing: dict[str, str] = field(default_factory=dict)

    def put(self, name: str, value: Any, reason: str | None = None) -> None:
        """Record ``value``, or ``reason`` when the value is ``None``."""
        if value is None:
            if reason:
                self.missing[name] = reason
        else:
            self.values[name] = value
            self.missing.pop(name, None)

    def lack(self, names: Iterable[str], reason: str) -> None:
        """Record the same reason for several missing values."""
        for name in names:
            if name not in self.values:
                self.missing[name] = reason

    def build[A: Area](self, model: type[A]) -> A:
        return model(unavailable=dict(self.missing), **self.values)


def _stdout_line(runner: Runner, argv: Sequence[str], timeout: float) -> tuple[str | None, str]:
    """First output line of a command, or ``None`` and the reason."""
    result = _run(runner, argv, timeout)
    if not result.ok:
        return None, result.failure()
    line = first_line(result.stdout)
    if not line:
        return None, f"{argv[0]} printed nothing"
    return line, ""


# ---------------------------------------------------------------------------
# Linux view
# ---------------------------------------------------------------------------

UNAME_RELEASE = ("uname", "-r")
UNAME_MACHINE = ("uname", "-m")
CAT_OS_RELEASE = ("cat", "/etc/os-release")
CAT_CPUINFO = ("cat", "/proc/cpuinfo")
CAT_MEMINFO = ("cat", "/proc/meminfo")
WSLPATH_ROOT = ("wslpath", "-w", "/")


def parse_os_release(text: str) -> dict[str, str]:
    """Parse ``/etc/os-release`` (shell-style ``KEY=value`` lines)."""
    fields: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        try:
            parts = shlex.split(value)
        except ValueError:
            parts = [value.strip().strip("\"'")]
        fields[key.strip()] = parts[0] if parts else ""
    return fields


class CpuSummary(NamedTuple):
    """Model name (if the kernel reports one) and number of logical CPUs."""

    model: str | None
    logical_cpus: int


def parse_cpuinfo(text: str) -> CpuSummary:
    """Parse ``/proc/cpuinfo``: count ``processor`` entries, take the first model name."""
    logical = len(re.findall(r"^processor\s*:\s*\d+\s*$", text, flags=re.MULTILINE))
    match = re.search(r"^model name\s*:\s*(\S.*?)\s*$", text, flags=re.MULTILINE)
    return CpuSummary(model=match.group(1) if match else None, logical_cpus=logical)


def parse_meminfo(text: str) -> dict[str, int]:
    """Parse ``/proc/meminfo`` into bytes per key (``kB`` values are multiplied by 1024)."""
    values: dict[str, int] = {}
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z0-9_()]+):\s+(\d+)(?:\s+(kB))?\s*$", line)
        if match:
            scale = KIB if match.group(3) else 1
            values[match.group(1)] = int(match.group(2)) * scale
    return values


_WSL1_KERNEL = re.compile(r"\d+\.\d+\.\d+-\d+-microsoft")


def detect_wsl(
    kernel_release: str | None, environ: Mapping[str, str]
) -> tuple[bool | None, bool | None, str]:
    """Decide whether this is WSL and WSL 2. Returns ``(is_wsl, is_wsl2, evidence)``.

    WSL 2 runs a Microsoft-built Linux kernel (``...-microsoft-standard-WSL2``);
    WSL 1 emulates one and reports ``4.4.0-<build>-Microsoft``. A custom WSL 2
    kernel may carry neither marker, so the WSL environment variables count too.
    """
    release = (kernel_release or "").lower()
    if "microsoft" in release:
        if _WSL1_KERNEL.fullmatch(release):
            return True, False, f"kernel release {kernel_release} has the WSL 1 form"
        return True, True, f"kernel release {kernel_release} is a Microsoft WSL 2 kernel"
    if environ.get("WSL_INTEROP") or environ.get("WSL_DISTRO_NAME"):
        if kernel_release is None:
            return True, None, "WSL environment variables are set but the kernel release is unknown"
        return (
            True,
            True,
            f"WSL environment variables are set and kernel release {kernel_release} "
            "is not the WSL 1 emulation",
        )
    if kernel_release is None:
        return None, None, "the kernel release is unknown and no WSL environment variable is set"
    return (
        False,
        False,
        f"kernel release {kernel_release} is not a Microsoft kernel "
        "and no WSL environment variable is set",
    )


_WSL_UNC_ROOT = re.compile(r"^\\\\(?:wsl\.localhost|wsl\$)\\([^\\]+)\\?$", re.IGNORECASE)


def parse_wslpath_root(text: str) -> str | None:
    """Distribution name in the output of ``wslpath -w /``, or ``None``.

    WSL prints the Windows path of the distribution's root, which is
    ``\\\\wsl.localhost\\<name>\\`` (``\\\\wsl$\\<name>\\`` on older releases).
    """
    match = _WSL_UNC_ROOT.match(first_line(text))
    return match.group(1) if match else None


def _distro_name_from_wslpath(runner: Runner, timeout: float) -> tuple[str | None, str]:
    """The WSL distribution's name where ``WSL_DISTRO_NAME`` is not in the environment.

    Services, cron jobs and ``env -i`` do not inherit the variable, but the
    distribution still knows its own Windows path.
    """
    result = _run(runner, WSLPATH_ROOT, timeout)
    if not result.ok:
        return None, f"WSL_DISTRO_NAME is not set and {result.failure()}"
    name = parse_wslpath_root(result.stdout)
    if name is None:
        printed = first_line(result.stdout)[:120] or "nothing"
        return None, f"WSL_DISTRO_NAME is not set and wslpath -w / printed {printed}"
    return name, ""


def collect_linux(
    runner: Runner,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    environ: Mapping[str, str] | None = None,
) -> LinuxInfo:
    """Distribution, kernel, architecture, WSL status, CPU, memory and swap."""
    env = os.environ if environ is None else environ
    draft = _Draft()

    kernel, kernel_reason = _stdout_line(runner, UNAME_RELEASE, timeout)
    draft.put("kernel", kernel, kernel_reason)
    architecture, reason = _stdout_line(runner, UNAME_MACHINE, timeout)
    draft.put("architecture", architecture, reason)

    release = _run(runner, CAT_OS_RELEASE, timeout)
    if release.ok:
        fields = parse_os_release(release.stdout)
        name = fields.get("PRETTY_NAME") or " ".join(
            part for part in (fields.get("NAME"), fields.get("VERSION")) if part
        )
        draft.put("distribution", name or None, "no PRETTY_NAME or NAME in /etc/os-release")
        draft.put("distribution_id", fields.get("ID") or None, "no ID in /etc/os-release")
        draft.put(
            "distribution_version",
            fields.get("VERSION_ID") or None,
            "no VERSION_ID in /etc/os-release",
        )
    else:
        draft.lack(("distribution", "distribution_id", "distribution_version"), release.failure())

    is_wsl, is_wsl2, evidence = detect_wsl(kernel, env)
    draft.put("is_wsl", is_wsl, evidence)
    draft.put("is_wsl2", is_wsl2, evidence)
    draft.put("wsl_evidence", evidence)
    distro = env.get("WSL_DISTRO_NAME") or None
    if is_wsl is False:
        distro_reason = f"{NOT_APPLICABLE}: not running under WSL"
    elif distro is None and is_wsl:
        distro, distro_reason = _distro_name_from_wslpath(runner, timeout)
    else:
        distro_reason = "WSL_DISTRO_NAME is not set"
    draft.put("wsl_distro_name", distro, distro_reason)

    cpuinfo = _run(runner, CAT_CPUINFO, timeout)
    if cpuinfo.ok:
        summary = parse_cpuinfo(cpuinfo.stdout)
        draft.put("cpu_model", summary.model, "/proc/cpuinfo has no 'model name' field")
        draft.put(
            "logical_cpus",
            summary.logical_cpus or None,
            "/proc/cpuinfo lists no 'processor' entries",
        )
    else:
        draft.lack(("cpu_model", "logical_cpus"), cpuinfo.failure())

    meminfo = _run(runner, CAT_MEMINFO, timeout)
    memory_fields = {
        "memory_total_bytes": "MemTotal",
        "memory_available_bytes": "MemAvailable",
        "swap_total_bytes": "SwapTotal",
        "swap_free_bytes": "SwapFree",
    }
    if meminfo.ok:
        values = parse_meminfo(meminfo.stdout)
        for name, key in memory_fields.items():
            draft.put(name, values.get(key), f"/proc/meminfo has no {key} line")
    else:
        draft.lack(memory_fields, meminfo.failure())

    if not (kernel or architecture or release.ok or cpuinfo.ok or meminfo.ok):
        return LinuxInfo(
            available=False,
            reason=f"no Linux system information could be read: {kernel_reason}",
        )
    return draft.build(LinuxInfo)


# ---------------------------------------------------------------------------
# Windows host view (through WSL interop)
# ---------------------------------------------------------------------------

_PS_PREAMBLE = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
function Probe([scriptblock]$Block) {
    try { @{ ok = $true; value = (& $Block) } }
    catch { @{ ok = $false; error = "$($_.Exception.Message)" } }
}
$r = [ordered]@{}
"""

_PS_EPILOGUE = r"""
$r | ConvertTo-Json -Depth 6 -Compress
"""

# Read-only: CIM queries, one registry read, and "powercfg /query".
WINDOWS_HOST_SCRIPT = (
    _PS_PREAMBLE
    + r"""
function PowerSetting([string]$Alias) {
    $ErrorActionPreference = 'Continue'
    $text = (& powercfg.exe /query SCHEME_CURRENT SUB_SLEEP $Alias 2>&1 | Out-String)
    @{ exit_code = $LASTEXITCODE; text = $text }
}
$r.os = Probe { Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber, OSArchitecture }
$r.registry = Probe { Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' | Select-Object DisplayVersion, UBR }
$r.computer = Probe { Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer, Model, TotalPhysicalMemory, AutomaticManagedPagefile }
$r.cpu = Probe { @(Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors) }
$r.memory_modules = Probe { @(Get-CimInstance Win32_PhysicalMemory | Select-Object DeviceLocator, Capacity, SMBIOSMemoryType, Speed, ConfiguredClockSpeed) }
$r.physical_disks = Probe { @(Get-CimInstance -Namespace root/Microsoft/Windows/Storage -ClassName MSFT_PhysicalDisk | Select-Object FriendlyName, Model, MediaType, BusType, Size) }
$r.system_drive = Probe { $env:SystemDrive }
$r.logical_disks = Probe { @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | Select-Object DeviceID, FileSystem, Size, FreeSpace) }
$r.pagefiles = Probe { @(Get-CimInstance Win32_PageFileUsage | Select-Object Name, AllocatedBaseSize) }
$r.sleep_ac = Probe { PowerSetting 'STANDBYIDLE' }
$r.hibernate_ac = Probe { PowerSetting 'HIBERNATEIDLE' }
"""
    + _PS_EPILOGUE
)

# Read-only: tests for the file and reads it. Never creates or changes it.
WSLCONFIG_SCRIPT = (
    _PS_PREAMBLE
    + r"""
$r.wslconfig = Probe {
    $path = Join-Path $env:USERPROFILE '.wslconfig'
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        @{ path = $path; exists = $true; content = [System.IO.File]::ReadAllText($path) }
    } else {
        @{ path = $path; exists = $false; content = $null }
    }
}
"""
    + _PS_EPILOGUE
)

# Read-only: where the WSL virtual disk files are and how big they are now.
VIRTUAL_DISKS_SCRIPT = (
    _PS_PREAMBLE
    + r"""
$r.distributions = Probe {
    @(Get-ChildItem -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' | ForEach-Object {
        $p = Get-ItemProperty -LiteralPath $_.PSPath
        $file = $null
        $bytes = $null
        if ($p.BasePath) {
            $name = if ($p.VhdFileName) { $p.VhdFileName } else { 'ext4.vhdx' }
            $file = Join-Path ($p.BasePath -replace '^\\\\\?\\', '') $name
            if (Test-Path -LiteralPath $file -PathType Leaf) { $bytes = (Get-Item -LiteralPath $file -Force).Length }
        }
        [pscustomobject]@{ name = $p.DistributionName; vhd_path = $file; vhd_bytes = $bytes }
    })
}
$r.docker_data = Probe {
    $file = Join-Path $env:LOCALAPPDATA 'Docker\wsl\disk\docker_data.vhdx'
    $bytes = $null
    if (Test-Path -LiteralPath $file -PathType Leaf) { $bytes = (Get-Item -LiteralPath $file -Force).Length }
    @{ vhd_path = $file; vhd_bytes = $bytes }
}
$r.logical_disks = Probe { @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | Select-Object DeviceID, FileSystem, Size, FreeSpace) }
"""
    + _PS_EPILOGUE
)


def powershell_command(script: str) -> tuple[str, ...]:
    """Command line that runs ``script`` in Windows PowerShell.

    The script travels as ``-EncodedCommand`` (base64 of UTF-16LE), so no quoting
    survives or is needed across the WSL interop boundary.
    """
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return (
        "powershell.exe",
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
        encoded,
    )


WINDOWS_HOST_COMMAND = powershell_command(WINDOWS_HOST_SCRIPT)
WSLCONFIG_COMMAND = powershell_command(WSLCONFIG_SCRIPT)
VIRTUAL_DISKS_COMMAND = powershell_command(VIRTUAL_DISKS_SCRIPT)
WSL_VERSION = ("wsl.exe", "--version")
WSLINFO_VERSION = ("wslinfo", "--wsl-version")


def _powershell_json(
    runner: Runner, command: Sequence[str], timeout: float
) -> tuple[dict[str, Any] | None, str]:
    """Run a probe script; return its JSON document, or ``None`` and the reason."""
    result = _run(runner, command, timeout)
    if not result.ok:
        return None, result.failure()
    try:
        return parse_json_object(result.stdout), ""
    except ValueError as exc:
        return None, f"powershell.exe output could not be parsed: {exc}"


def _probe_value(document: Mapping[str, Any], key: str) -> tuple[Any, str]:
    """Value of one probe section, or ``None`` and the reason it failed."""
    section = document.get(key)
    if not isinstance(section, dict):
        return None, f"probe section '{key}' is missing from the PowerShell output"
    if not section.get("ok"):
        return None, _text(section.get("error")) or "the Windows query failed without a message"
    return section.get("value"), ""


# SMBIOS "Memory Device - Type" codes (DMTF DSP0134 table 78), as reported in
# Win32_PhysicalMemory.SMBIOSMemoryType. Codes not listed are shown as numbers.
_MEMORY_TYPES: dict[int, str] = {
    18: "DDR",
    19: "DDR2",
    20: "DDR2 FB-DIMM",
    24: "DDR3",
    26: "DDR4",
    27: "LPDDR",
    28: "LPDDR2",
    29: "LPDDR3",
    30: "LPDDR4",
    34: "DDR5",
    35: "LPDDR5",
}

# MSFT_PhysicalDisk.MediaType and .BusType enumerations (Windows Storage API).
_MEDIA_TYPES: dict[int, str] = {0: "Unspecified", 3: "HDD", 4: "SSD", 5: "SCM"}
_BUS_TYPES: dict[int, str] = {
    0: "Unknown",
    1: "SCSI",
    2: "ATAPI",
    3: "ATA",
    4: "IEEE 1394",
    5: "SSA",
    6: "Fibre Channel",
    7: "USB",
    8: "RAID",
    9: "iSCSI",
    10: "SAS",
    11: "SATA",
    12: "SD",
    13: "MMC",
    15: "File Backed Virtual",
    16: "Storage Spaces",
    17: "NVMe",
    19: "UFS",
}


def _enum_name(value: Any, names: Mapping[int, str], kind: str) -> str | None:
    """Name of a Windows enumeration value that arrives as a number or as text."""
    number = _int(value)
    if number is not None:
        return names.get(number, f"{kind} code {number}")
    return _text(value)


_AC_SETTING = re.compile(r"Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)")
_POWER_UNITS = {"seconds": 1, "minutes": 60, "hours": 3600}


def parse_powercfg_ac_seconds(text: str) -> int | None:
    """AC-power value of one ``powercfg /query`` setting, in seconds (0 means never).

    Returns ``None`` when the output has no AC setting line, which is what a
    failed query or a non-English Windows produces.
    """
    match = _AC_SETTING.search(text)
    if match is None:
        return None
    units = re.search(r"Possible Settings units:\s*(\w+)", text)
    factor = _POWER_UNITS.get(units.group(1).lower()) if units else 1
    if factor is None:
        return None
    return int(match.group(1), 16) * factor


def parse_wsl_version(text: str) -> dict[str, str]:
    """Parse ``wsl.exe --version`` into ``wsl``, ``kernel``, ``wslg`` and ``windows`` entries.

    Only entries that are present and look like versions are returned. The WSL
    line is recognised by label and, failing that, by being the first line.
    """
    found: dict[str, str] = {}
    lines = [line.strip() for line in text.replace("\uff1a", ":").splitlines() if line.strip()]
    for line in lines:
        label, colon, value = line.rpartition(":")
        version = _VERSION.search(value)
        if not colon or version is None:
            continue
        label = label.casefold()
        for key in ("wslg", "wsl", "kernel", "windows"):
            if key in label:
                found.setdefault(key, version.group(0))
                break
    if "wsl" not in found and lines:
        label, colon, value = lines[0].rpartition(":")
        version = _VERSION.search(value)
        if colon and version is not None and "wslg" not in label.casefold():
            found["wsl"] = version.group(0)
    return found


def _windows_host_draft(document: Mapping[str, Any]) -> _Draft:
    """Turn the decoded host probe into field values and reasons (pure)."""
    draft = _Draft()

    value, reason = _probe_value(document, "os")
    system = value if isinstance(value, dict) else {}
    why = reason or "Win32_OperatingSystem returned no data"
    draft.put("edition", _text(system.get("Caption")), why)
    draft.put("version", _text(system.get("Version")), why)
    draft.put("build", _text(system.get("BuildNumber")), why)
    draft.put("os_architecture", _text(system.get("OSArchitecture")), why)

    value, reason = _probe_value(document, "registry")
    registry = value if isinstance(value, dict) else {}
    why = reason or "the CurrentVersion registry key returned no data"
    draft.put("update_revision", _int(registry.get("UBR")), why)
    draft.put("display_version", _text(registry.get("DisplayVersion")), why)

    value, reason = _probe_value(document, "computer")
    computer = value if isinstance(value, dict) else {}
    why = reason or "Win32_ComputerSystem returned no data"
    draft.put("system_manufacturer", _text(computer.get("Manufacturer")), why)
    draft.put("system_model", _text(computer.get("Model")), why)
    draft.put("memory_usable_bytes", _int(computer.get("TotalPhysicalMemory")), why)
    managed = computer.get("AutomaticManagedPagefile")
    draft.put("pagefile_system_managed", managed if isinstance(managed, bool) else None, why)

    value, reason = _probe_value(document, "cpu")
    processors = _as_list(value)
    why = reason or "Win32_Processor returned no data"
    names = list(dict.fromkeys(filter(None, (_text(cpu.get("Name")) for cpu in processors))))
    cores = [_int(cpu.get("NumberOfCores")) for cpu in processors]
    logical = [_int(cpu.get("NumberOfLogicalProcessors")) for cpu in processors]
    draft.put("cpu_name", " + ".join(names) or None, why)
    draft.put("cpu_sockets", len(processors) or None, why)
    draft.put("cpu_cores", _sum_if_complete(cores), why)
    draft.put("cpu_logical_processors", _sum_if_complete(logical), why)

    value, reason = _probe_value(document, "memory_modules")
    modules = [
        MemoryModule(
            slot=_text(item.get("DeviceLocator")),
            capacity_bytes=_int(item.get("Capacity")),
            memory_type=_enum_name(item.get("SMBIOSMemoryType"), _MEMORY_TYPES, "SMBIOS type"),
            speed=_int(item.get("Speed")) or None,
            configured_speed=_int(item.get("ConfiguredClockSpeed")) or None,
        )
        for item in _as_list(value)
    ]
    why = reason or "Win32_PhysicalMemory returned no modules"
    draft.values["memory_modules"] = modules
    if not modules:
        draft.missing["memory_modules"] = why
    draft.put(
        "memory_installed_bytes",
        _sum_if_complete([module.capacity_bytes for module in modules]),
        why if not modules else "a memory module did not report its capacity",
    )

    value, reason = _probe_value(document, "physical_disks")
    disks = [
        PhysicalDisk(
            model=_text(item.get("Model")) or _text(item.get("FriendlyName")),
            media_type=_enum_name(item.get("MediaType"), _MEDIA_TYPES, "media type"),
            bus_type=_enum_name(item.get("BusType"), _BUS_TYPES, "bus type"),
            size_bytes=_int(item.get("Size")),
        )
        for item in _as_list(value)
    ]
    draft.values["physical_disks"] = disks
    if not disks:
        draft.missing["physical_disks"] = reason or "MSFT_PhysicalDisk returned no disks"

    letter, reason = _probe_value(document, "system_drive")
    drive = _text(letter)
    draft.put("system_drive", drive, reason or "the SystemDrive variable is empty")
    value, reason = _probe_value(document, "logical_disks")
    volumes = {(_text(item.get("DeviceID")) or "").upper(): item for item in _as_list(value)}
    volume = volumes.get(drive.upper(), {}) if drive else {}
    if drive is None:
        why = "the system drive letter is unknown"
    else:
        why = reason or f"Win32_LogicalDisk has no fixed drive {drive}"
    draft.put("system_drive_filesystem", _text(volume.get("FileSystem")), why)
    draft.put("system_drive_size_bytes", _int(volume.get("Size")), why)
    draft.put("system_drive_free_bytes", _int(volume.get("FreeSpace")), why)

    value, reason = _probe_value(document, "pagefiles")
    if reason:
        draft.lack(("pagefile_path", "pagefile_allocated_bytes"), reason)
    else:
        pagefiles = _as_list(value)
        megabytes = [_int(item.get("AllocatedBaseSize")) for item in pagefiles]
        paths = ", ".join(filter(None, (_text(item.get("Name")) for item in pagefiles)))
        if pagefiles:
            total = _sum_if_complete(megabytes)
            draft.put(
                "pagefile_allocated_bytes",
                total * MIB if total is not None else None,
                "Win32_PageFileUsage did not report an allocated size",
            )
            draft.put("pagefile_path", paths or None, "Win32_PageFileUsage reported no path")
        else:
            draft.put("pagefile_allocated_bytes", 0)
            draft.put("pagefile_path", None, f"{NOT_APPLICABLE}: no page file is in use")

    for name, key in (
        ("sleep_ac_timeout_s", "sleep_ac"),
        ("hibernate_ac_timeout_s", "hibernate_ac"),
    ):
        seconds, reason = _power_timeout(document, key)
        draft.put(name, seconds, reason)
    return draft


def _sum_if_complete(values: Sequence[int | None]) -> int | None:
    """Sum of the values, or ``None`` when the list is empty or has a gap."""
    if not values or any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def _power_timeout(document: Mapping[str, Any], key: str) -> tuple[int | None, str]:
    value, reason = _probe_value(document, key)
    if not isinstance(value, dict):
        return None, reason or "powercfg returned no data"
    text = str(value.get("text") or "")
    seconds = parse_powercfg_ac_seconds(text)
    if seconds is None:
        detail = first_line(text) or "no output"
        return None, (
            "powercfg reported no AC setting "
            f"(exit status {value.get('exit_code')}): {detail[:200]}"
        )
    return seconds, ""


def parse_windows_host(document: Mapping[str, Any]) -> WindowsHostInfo:
    """Build the Windows host view from the decoded probe document (pure).

    The WSL version comes from a separate command and is filled in by
    ``collect_windows_host``.
    """
    draft = _windows_host_draft(document)
    draft.lack(("wsl_version", "wsl_kernel_version"), "collected separately from wsl.exe")
    return draft.build(WindowsHostInfo)


def collect_windows_host(runner: Runner, *, timeout: float = DEFAULT_TIMEOUT_S) -> WindowsHostInfo:
    """Windows edition, CPU, memory, disk, page file, power timeouts and WSL version."""
    document, reason = _powershell_json(
        runner, WINDOWS_HOST_COMMAND, timeout * WINDOWS_PROBE_TIMEOUT_FACTOR
    )
    if document is None:
        draft = _Draft()
        probe_failure = f"Windows host probe failed: {reason}"
    else:
        draft = _windows_host_draft(document)
        probe_failure = ""

    wsl = _run(runner, WSL_VERSION, timeout)
    versions = parse_wsl_version(wsl.stdout) if wsl.ok else {}
    if "wsl" in versions:
        draft.put("wsl_version", versions["wsl"])
        draft.put("wsl_kernel_version", versions.get("kernel"), "wsl.exe --version lists no kernel")
    else:
        primary = wsl.failure() if not wsl.ok else "wsl.exe --version printed no WSL version"
        fallback = _run(runner, WSLINFO_VERSION, timeout)
        version = parse_tool_version(fallback.stdout) if fallback.ok else None
        secondary = fallback.failure() if not fallback.ok else "wslinfo printed no version"
        draft.put("wsl_version", version, f"{primary}; {secondary}")
        draft.put("wsl_kernel_version", None, f"only wsl.exe --version reports it: {primary}")

    if not draft.values:
        return WindowsHostInfo(available=False, reason=probe_failure or "Windows returned no data")
    if probe_failure:
        host_fields = WindowsHostInfo.model_fields.keys() - _AREA_BOOKKEEPING
        draft.lack(host_fields - {"wsl_version", "wsl_kernel_version"}, probe_failure)
    return draft.build(WindowsHostInfo)


# ---------------------------------------------------------------------------
# WSL resource limits
# ---------------------------------------------------------------------------


def parse_wslconfig(text: str) -> WslConfig:
    """Parse the ``[wsl2]`` section of a ``.wslconfig`` file. Never raises.

    Keys are matched case-insensitively and anything after `` #`` on a line is a
    comment. Sizes use binary multiples, as WSL does.
    """
    section = ""
    settings: dict[str, str] = {}
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if section != "wsl2" or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = re.split(r"\s+#", value, maxsplit=1)[0].strip().strip('"')
        settings[key.strip().lower()] = value
    memory = settings.get("memory") or None
    swap = settings.get("swap") or None
    processors = settings.get("processors", "")
    return WslConfig(
        memory=memory,
        memory_bytes=parse_size(memory) if memory else None,
        # str.isdigit() also accepts characters such as "²", which int() rejects.
        processors=int(processors) if re.fullmatch(r"[0-9]+", processors) else None,
        swap=swap,
        swap_bytes=parse_size(swap) if swap else None,
        settings=settings,
    )


def collect_wsl_limits(
    runner: Runner,
    *,
    linux: LinuxInfo,
    windows: WindowsHostInfo | None = None,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> WslLimitsInfo:
    """Read ``.wslconfig`` if it exists and report the limits seen inside the VM.

    Read only: the file is tested for and read, never created or modified.
    """
    if linux.is_wsl2 is None:
        why = linux.unavailable.get("is_wsl2") or linux.reason or "no reason recorded"
        return WslLimitsInfo(
            available=False, reason=f"could not determine whether this is WSL 2: {why}"
        )
    if not linux.is_wsl2:
        return WslLimitsInfo(available=False, reason=f"{NOT_APPLICABLE}: not running under WSL 2")

    draft = _Draft()
    for name, source in (
        ("effective_memory_bytes", "memory_total_bytes"),
        ("effective_processors", "logical_cpus"),
        ("effective_swap_bytes", "swap_total_bytes"),
    ):
        draft.put(name, getattr(linux, source), linux.unavailable.get(source) or "not reported")

    no_host = "the Windows host view was not collected"
    host_memory = windows.memory_usable_bytes if windows else None
    host_cpus = windows.cpu_logical_processors if windows else None
    draft.put(
        "host_memory_bytes",
        host_memory,
        (windows.unavailable.get("memory_usable_bytes") if windows else None) or no_host,
    )
    draft.put(
        "host_logical_processors",
        host_cpus,
        (windows.unavailable.get("cpu_logical_processors") if windows else None) or no_host,
    )
    fraction = None
    if host_memory and linux.memory_total_bytes:
        fraction = round(linux.memory_total_bytes / host_memory, 4)
    draft.put("memory_fraction_of_host", fraction, "needs both the VM memory and the host memory")

    document, reason = _powershell_json(
        runner, WSLCONFIG_COMMAND, timeout * WINDOWS_PROBE_TIMEOUT_FACTOR
    )
    value, why = _probe_value(document, "wslconfig") if document is not None else (None, reason)
    if isinstance(value, dict) and isinstance(value.get("exists"), bool):
        path = _text(value.get("path"))
        exists: bool = value["exists"]
        content = value.get("content")
        draft.put("wslconfig_path", path, "the probe returned no path")
        draft.put("wslconfig_exists", exists)
        if not exists:
            draft.put(
                "wslconfig",
                None,
                f"{NOT_APPLICABLE}: {path or '.wslconfig'} does not exist, so WSL defaults apply",
            )
            draft.put("limits_source", "WSL defaults (no .wslconfig)")
        elif isinstance(content, str):
            config = parse_wslconfig(content)
            draft.put("wslconfig", config)
            configured = [
                key
                for key, item in (
                    ("memory", config.memory),
                    ("processors", config.processors),
                    ("swap", config.swap),
                )
                if item is not None
            ]
            if configured:
                source = f".wslconfig sets {', '.join(configured)}; WSL defaults for the rest"
            else:
                source = "WSL defaults (.wslconfig sets none of memory, processors, swap)"
            draft.put("limits_source", source)
        else:
            draft.put("wslconfig", None, "the file exists but its content could not be read")
            draft.put("limits_source", None, "the file exists but its content could not be read")
    else:
        why = why or "the probe returned no data"
        draft.lack(("wslconfig_path", "wslconfig_exists", "wslconfig", "limits_source"), why)
    return draft.build(WslLimitsInfo)


# ---------------------------------------------------------------------------
# Disks
# ---------------------------------------------------------------------------

DOCKER_DESKTOP_DISTRIBUTION = "docker-desktop"
DOCKER_DESKTOP_DF = (
    "wsl.exe",
    "-d",
    DOCKER_DESKTOP_DISTRIBUTION,
    "--cd",
    "/",
    "-e",
    "df",
    "-PTk",
)


def df_command(path: str) -> tuple[str, ...]:
    """``df`` in POSIX format with a type column and 1024-byte blocks for one path."""
    return ("df", "-PTk", "--", path)


class DfRow(NamedTuple):
    """One filesystem line of ``df -PT``. Sizes are in bytes."""

    device: str
    filesystem_type: str
    size_bytes: int
    used_bytes: int
    free_bytes: int
    mount_point: str


_DF_HEADER = re.compile(r"\b(\d+)([KMG]?)-blocks\b")
_DF_ROW = re.compile(
    r"^(?P<device>.+?)\s+(?P<type>\S+)\s+(?P<size>\d+)\s+(?P<used>\d+)\s+(?P<free>\d+)"
    r"\s+(?:\d+%|-)\s+(?P<mount>.+)$"
)


def parse_df(text: str) -> list[DfRow]:
    """Parse ``df -PT`` output. The block size is read from the header line.

    Device names and mount points may contain spaces (``C:\\Program Files\\...``),
    so each row is split around its three numeric columns. Raises ``ValueError``
    when the header is missing.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    header = next((_DF_HEADER.search(line) for line in lines if _DF_HEADER.search(line)), None)
    if header is None:
        raise ValueError("df output has no '<n>-blocks' header")
    block = int(header.group(1)) * _SIZE_FACTORS[header.group(2).lower()]
    rows: list[DfRow] = []
    for line in lines:
        match = _DF_ROW.match(line.rstrip())
        if match is None:
            continue
        rows.append(
            DfRow(
                device=match.group("device"),
                filesystem_type=match.group("type"),
                size_bytes=int(match.group("size")) * block,
                used_bytes=int(match.group("used")) * block,
                free_bytes=int(match.group("free")) * block,
                mount_point=match.group("mount"),
            )
        )
    return rows


def select_docker_root_row(rows: Sequence[DfRow], docker_root_dir: str) -> DfRow | None:
    """Find the filesystem holding Docker's data root in a ``df`` table from Docker Desktop.

    Docker Desktop assembles the engine's root filesystem under a prefix inside
    its own WSL distribution, so the data root shows up as a mount whose path
    *ends* with ``/var/lib/docker`` or with one of its parent directories. The
    deepest such mount on a real block device wins.
    """
    root = PurePosixPath(docker_root_dir)
    suffixes = [str(candidate) for candidate in (root, *root.parents) if str(candidate) != "/"]
    for suffix in suffixes:
        for row in rows:
            if row.device.startswith("/dev/") and (
                row.mount_point == suffix or row.mount_point.endswith(suffix)
            ):
                return row
    return None


class VirtualDisk(NamedTuple):
    """A WSL virtual disk file on the Windows host."""

    path: str
    size_bytes: int | None


class VirtualDisks(NamedTuple):
    """Decoded ``VIRTUAL_DISKS_SCRIPT`` output."""

    distributions: dict[str, VirtualDisk]
    distributions_error: str
    docker_data: VirtualDisk | None
    docker_data_error: str
    drive_free_bytes: dict[str, int]
    drives_error: str


def parse_virtual_disks(document: Mapping[str, Any]) -> VirtualDisks:
    """Decode the virtual-disk probe document (pure)."""
    value, distributions_error = _probe_value(document, "distributions")
    distributions: dict[str, VirtualDisk] = {}
    for item in _as_list(value):
        name, path = _text(item.get("name")), _text(item.get("vhd_path"))
        if name and path:
            distributions[name] = VirtualDisk(path=path, size_bytes=_int(item.get("vhd_bytes")))

    value, docker_error = _probe_value(document, "docker_data")
    docker_data = None
    if isinstance(value, dict) and _text(value.get("vhd_path")):
        docker_data = VirtualDisk(
            path=str(_text(value.get("vhd_path"))), size_bytes=_int(value.get("vhd_bytes"))
        )

    value, drives_error = _probe_value(document, "logical_disks")
    drive_free: dict[str, int] = {}
    for item in _as_list(value):
        letter, free = _text(item.get("DeviceID")), _int(item.get("FreeSpace"))
        if letter and free is not None:
            drive_free[letter.upper()] = free
    return VirtualDisks(
        distributions=distributions,
        distributions_error=distributions_error,
        docker_data=docker_data,
        docker_data_error=docker_error,
        drive_free_bytes=drive_free,
        drives_error=drives_error,
    )


_HOST_FIELDS = ("host_file", "host_file_bytes", "host_drive", "host_drive_free_bytes")
_DF_FIELDS = (
    "device",
    "filesystem_type",
    "size_bytes",
    "used_bytes",
    "free_bytes",
    "mount_point",
)


def _put_df_row(draft: _Draft, row: DfRow) -> None:
    for name, value in zip(_DF_FIELDS, row, strict=True):
        draft.put(name, value)


def _windows_drive(path: str) -> str | None:
    match = re.match(r"^([A-Za-z]:)", path)
    return match.group(1).upper() if match else None


def _put_host_backing(
    draft: _Draft, disk: VirtualDisk | None, why_no_disk: str, disks: VirtualDisks
) -> None:
    """Record the Windows file behind a filesystem and the free space of its drive."""
    if disk is None:
        draft.lack(_HOST_FIELDS, why_no_disk)
        return
    draft.put("host_file", disk.path)
    draft.put("host_file_bytes", disk.size_bytes, f"{disk.path} was not found on the host")
    drive = _windows_drive(disk.path)
    draft.put("host_drive", drive, f"{disk.path} is not on a lettered Windows drive")
    if drive is None:
        draft.put("host_drive_free_bytes", None, "the Windows drive is unknown")
    else:
        draft.put(
            "host_drive_free_bytes",
            disks.drive_free_bytes.get(drive),
            disks.drives_error or f"Win32_LogicalDisk has no fixed drive {drive}",
        )


def collect_disks(
    runner: Runner,
    *,
    repo_root: Path | str,
    linux: LinuxInfo,
    docker: DockerInfo,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> DisksInfo:
    """Filesystem type, size and free space for the repository and Docker's data root.

    Under Docker Desktop the data root is not a path in this distribution: it is
    on a separate disk mounted in the ``docker-desktop`` distribution, where it
    is measured with a read-only ``df``. That distribution is only queried when
    the Docker daemon answered and runs this system's kernel, which is how its
    WSL 2 backend appears: the query then never starts the distribution, and a
    daemon on the Hyper-V backend or on another machine is not mistaken for it.
    """
    repository = _Draft()
    repository.put("path", str(repo_root))
    repository.put("measured_in", "this Linux system")
    local = _run(runner, df_command(str(repo_root)), timeout)
    repository_row = _single_df_row(local, repository)

    data_root = _Draft()
    via_desktop = _measure_docker_root(runner, data_root, linux, docker, timeout)

    if linux.is_wsl2:
        document, reason = _powershell_json(
            runner, VIRTUAL_DISKS_COMMAND, timeout * WINDOWS_PROBE_TIMEOUT_FACTOR
        )
        if document is None:
            why = f"Windows virtual-disk probe failed: {reason}"
            repository.lack(_HOST_FIELDS, why)
            data_root.lack(_HOST_FIELDS, why)
        else:
            disks = parse_virtual_disks(document)
            _repository_backing(repository, repository_row, linux, disks)
            _docker_backing(data_root, via_desktop, disks)
    else:
        if linux.is_wsl2 is None:
            why = "could not determine whether this is WSL 2, so the Windows backing is unknown"
        else:
            why = f"{NOT_APPLICABLE}: not running under WSL 2, so there is no Windows backing file"
        repository.lack(_HOST_FIELDS, why)
        data_root.lack(_HOST_FIELDS, why)

    return DisksInfo(
        repository=_build_filesystem(repository), docker_data_root=_build_filesystem(data_root)
    )


def _build_filesystem(draft: _Draft) -> FilesystemUsage:
    if "size_bytes" in draft.values:
        return draft.build(FilesystemUsage)
    reason = draft.missing.get("size_bytes") or "the filesystem could not be measured"
    return FilesystemUsage(
        available=False, reason=reason, unavailable=dict(draft.missing), **draft.values
    )


def _single_df_row(result: CommandResult, draft: _Draft) -> DfRow | None:
    """Record the one row ``df <path>`` printed, or why there is none."""
    if not result.ok:
        draft.lack(_DF_FIELDS, result.failure())
        return None
    try:
        rows = parse_df(result.stdout)
    except ValueError as exc:
        draft.lack(_DF_FIELDS, f"df output could not be parsed: {exc}")
        return None
    if len(rows) != 1:
        draft.lack(_DF_FIELDS, f"df printed {len(rows)} filesystem rows where one was expected")
        return None
    _put_df_row(draft, rows[0])
    return rows[0]


def _docker_desktop_elsewhere(root: str, linux: LinuxInfo, docker: DockerInfo) -> str:
    """Why Docker Desktop's data root is not in this machine's WSL 2 VM, or ``""`` if it is.

    Docker Desktop's WSL 2 backend runs in the same VM as this distribution and
    so reports the same kernel. A daemon with another kernel is the Hyper-V
    backend or another machine, and its disk is not the one the local
    ``docker-desktop`` distribution mounts.
    """
    inside = f"{root} is inside the Docker Desktop VM"
    if linux.is_wsl2 is None:
        return (
            f"{inside}, and whether this system is WSL 2 and shares that VM could not be determined"
        )
    if not linux.is_wsl2:
        return f"{inside}, which cannot be reached from a system that is not WSL 2"
    if docker.kernel_version is None or linux.kernel is None:
        why = docker.unavailable.get("kernel_version") or "not reported"
        return (
            f"{inside}, and whether that VM is this WSL 2 system could not be checked "
            f"because the daemon's kernel is unknown ({why})"
        )
    if docker.kernel_version != linux.kernel:
        return (
            f"the Docker Desktop daemon runs kernel {docker.kernel_version} but this WSL 2 "
            f"system runs {linux.kernel}, so {root} is not on a disk of this system"
        )
    return ""


def _measure_docker_root(
    runner: Runner, draft: _Draft, linux: LinuxInfo, docker: DockerInfo, timeout: float
) -> bool:
    """Fill ``draft`` for Docker's data root. Returns True if measured in Docker Desktop."""
    root = docker.root_dir
    if root is None:
        why = docker.unavailable.get("root_dir") or docker.reason or "not reported"
        draft.lack(("path", "measured_in", *_DF_FIELDS), f"Docker's data root is unknown: {why}")
        return False
    draft.put("path", root)

    if docker.operating_system == "Docker Desktop":
        distribution = f"WSL distribution {DOCKER_DESKTOP_DISTRIBUTION}"
        elsewhere = _docker_desktop_elsewhere(root, linux, docker)
        if elsewhere:
            draft.lack(("measured_in", *_DF_FIELDS), elsewhere)
            return False
        result = _run(runner, DOCKER_DESKTOP_DF, timeout)
        prefix = f"{root} is inside the Docker Desktop VM, not in this distribution, and "
        if not result.ok:
            draft.lack(
                ("measured_in", *_DF_FIELDS),
                f"{prefix}df in the {distribution} failed: {result.failure()}",
            )
            return False
        try:
            row = select_docker_root_row(parse_df(result.stdout), root)
        except ValueError as exc:
            draft.lack(
                ("measured_in", *_DF_FIELDS),
                f"{prefix}df output from the {distribution} could not be parsed: {exc}",
            )
            return False
        if row is None:
            draft.lack(
                ("measured_in", *_DF_FIELDS),
                f"{prefix}no block-device mount ending in {root} or a parent of it "
                f"was found in the {distribution}",
            )
            return False
        draft.put("measured_in", f"{distribution} (Docker Desktop VM)")
        _put_df_row(draft, row)
        return True

    if docker.kernel_version and linux.kernel and docker.kernel_version != linux.kernel:
        draft.lack(
            ("measured_in", *_DF_FIELDS),
            f"the Docker daemon runs kernel {docker.kernel_version} but this system runs "
            f"{linux.kernel}, so {root} is on another machine",
        )
        return False
    draft.put("measured_in", "this Linux system")
    _single_df_row(_run(runner, df_command(root), timeout), draft)
    return False


def _repository_backing(
    draft: _Draft, row: DfRow | None, linux: LinuxInfo, disks: VirtualDisks
) -> None:
    """Work out which Windows file or drive holds the repository filesystem."""
    if row is None:
        draft.lack(_HOST_FIELDS, "the repository filesystem could not be measured")
        return
    drive = _windows_drive(row.device)
    if row.filesystem_type in {"9p", "drvfs", "virtiofs"} and drive:
        # The repository is on a Windows drive mounted into WSL, not in a virtual disk.
        why = f"{NOT_APPLICABLE}: the repository is on Windows drive {drive}, not in a virtual disk"
        draft.lack(("host_file", "host_file_bytes"), why)
        draft.put("host_drive", drive)
        draft.put(
            "host_drive_free_bytes",
            disks.drive_free_bytes.get(drive),
            disks.drives_error or f"Win32_LogicalDisk has no fixed drive {drive}",
        )
        return
    if row.mount_point != "/":
        draft.lack(
            _HOST_FIELDS,
            f"the repository is on {row.device} mounted at {row.mount_point}, which is not "
            "the distribution's root disk, so its Windows backing is unknown",
        )
        return
    name = linux.wsl_distro_name
    if name is None:
        draft.lack(_HOST_FIELDS, "the WSL distribution name is unknown (WSL_DISTRO_NAME not set)")
        return
    disk = disks.distributions.get(name)
    why = disks.distributions_error or (
        f"no WSL distribution named {name} is registered for this Windows user"
    )
    _put_host_backing(draft, disk, why, disks)


def _docker_backing(draft: _Draft, via_desktop: bool, disks: VirtualDisks) -> None:
    """Work out which Windows file holds Docker Desktop's data disk."""
    if not via_desktop:
        draft.lack(_HOST_FIELDS, "Docker's data root was not measured inside Docker Desktop")
        return
    disk = disks.docker_data
    why = disks.docker_data_error or "the probe returned no Docker data disk"
    if disk is not None and disk.size_bytes is None:
        # Nothing at the default location. Docker Desktop releases before the
        # single data disk kept data in a distribution of their own.
        why = f"no Docker data disk at its default location {disk.path}"
        disk = disks.distributions.get("docker-desktop-data")
    _put_host_backing(draft, disk, why, disks)


# ---------------------------------------------------------------------------
# GPU
# ---------------------------------------------------------------------------

GPU_QUERY_FIELDS = (
    "index",
    "name",
    "driver_version",
    "memory.total",
    "memory.used",
    "temperature.gpu",
    "utilization.gpu",
)
NVIDIA_SMI_QUERY = (
    "nvidia-smi",
    f"--query-gpu={','.join(GPU_QUERY_FIELDS)}",
    "--format=csv,noheader,nounits",
)
NVIDIA_SMI_VERSION = ("nvidia-smi", "--version")

_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")


def _gpu_number(text: str) -> float | None:
    return float(text) if _NUMBER.match(text) else None


def _smi_reported(cell: str) -> str:
    return f"nvidia-smi reported {cell or 'an empty value'}"


def parse_nvidia_smi_query(text: str) -> list[GpuDevice]:
    """Parse the CSV printed by ``NVIDIA_SMI_QUERY`` into one ``GpuDevice`` per line.

    Values nvidia-smi could not read (``[N/A]``, ``[Not Supported]``) become
    ``None`` with the literal text as the reason. Raises ``ValueError`` when a
    line does not have exactly the queried columns.
    """
    devices: list[GpuDevice] = []
    lines = [line for line in text.splitlines() if line.strip()]
    for cells in csv.reader(lines, skipinitialspace=True):
        cells = [cell.strip() for cell in cells]
        if len(cells) != len(GPU_QUERY_FIELDS):
            raise ValueError(
                f"expected {len(GPU_QUERY_FIELDS)} columns, got {len(cells)}: {','.join(cells)[:120]}"
            )
        index, name, driver, total, used, temperature, utilization = cells
        draft = _Draft()
        numbered = re.fullmatch(r"[0-9]+", index) is not None
        draft.put("index", int(index) if numbered else None, _smi_reported(index))
        named = bool(name) and not name.startswith("[")
        draft.put("name", name if named else None, _smi_reported(name))
        versioned = _VERSION.fullmatch(driver) is not None
        draft.put("driver_version", driver if versioned else None, _smi_reported(driver))
        for field_name, cell in (("memory_total_mib", total), ("memory_used_mib", used)):
            number = _gpu_number(cell)
            draft.put(
                field_name, round(number) if number is not None else None, _smi_reported(cell)
            )
        draft.put("temperature_c", _gpu_number(temperature), _smi_reported(temperature))
        draft.put("utilization_percent", _gpu_number(utilization), _smi_reported(utilization))
        devices.append(draft.build(GpuDevice))
    return devices


def parse_nvidia_smi_version(text: str) -> dict[str, str]:
    """Parse ``nvidia-smi --version`` into ``nvidia_smi``, ``nvml``, ``driver`` and ``cuda``.

    Newer releases mark "DRIVER version" and "CUDA version" as deprecated and
    print "KMD version" and "CUDA UMD version" instead; both spellings are read.
    """
    labels: dict[str, str] = {}
    for line in text.splitlines():
        label, colon, value = line.partition(":")
        if colon:
            labels[label.strip().casefold()] = value.strip()
    found: dict[str, str] = {}
    for key, candidates in (
        ("nvidia_smi", ("nvidia-smi version",)),
        ("nvml", ("nvml version",)),
        ("driver", ("kmd version", "driver version")),
        ("cuda", ("cuda umd version", "cuda version")),
    ):
        for candidate in candidates:
            value = labels.get(candidate, "")
            if _VERSION.fullmatch(value):
                found[key] = value
                break
    return found


def collect_gpu(runner: Runner, *, timeout: float = DEFAULT_TIMEOUT_S) -> GpuInfo:
    """GPU name, driver version, VRAM total and used, temperature and utilisation."""
    query = _run(runner, NVIDIA_SMI_QUERY, timeout)
    if not query.ok:
        return GpuInfo(available=False, reason=query.failure())
    try:
        devices = parse_nvidia_smi_query(query.stdout)
    except ValueError as exc:
        return GpuInfo(available=False, reason=f"nvidia-smi output could not be parsed: {exc}")
    if not devices:
        return GpuInfo(available=False, reason="nvidia-smi listed no GPUs")

    draft = _Draft()
    draft.put("gpus", devices)
    version = _run(runner, NVIDIA_SMI_VERSION, timeout)
    names = {"nvidia_smi_version": "nvidia_smi", "nvml_version": "nvml", "cuda_version": "cuda"}
    if version.ok:
        versions = parse_nvidia_smi_version(version.stdout)
        for name, key in names.items():
            draft.put(name, versions.get(key), f"nvidia-smi --version has no usable {key} line")
    else:
        draft.lack(names, version.failure())
    return draft.build(GpuInfo)


# ---------------------------------------------------------------------------
# Docker
# ---------------------------------------------------------------------------

DOCKER_INFO = ("docker", "info", "--format", "{{json .}}")
DOCKER_VERSION = ("docker", "version", "--format", "{{json .}}")
DOCKER_COMPOSE_VERSION = ("docker", "compose", "version")
DOCKER_BUILDX_VERSION = ("docker", "buildx", "version")

_DOCKER_SERVER_FIELDS = (
    "server_version",
    "operating_system",
    "kernel_version",
    "architecture",
    "cpus",
    "memory_bytes",
    "storage_driver",
    "runtimes",
    "default_runtime",
    "cgroup_version",
    "root_dir",
    "images",
    "containers",
    "containers_running",
    "containers_paused",
    "containers_stopped",
)


def _docker_info_draft(text: str, stderr: str = "") -> _Draft:
    document = parse_json_object(text)
    draft = _Draft()

    client = document.get("ClientInfo")
    client = client if isinstance(client, dict) else {}
    draft.put("client_version", _text(client.get("Version")), "docker info has no client version")
    plugins = {
        _text(plugin.get("Name")): _text(plugin.get("Version"))
        for plugin in _as_list(client.get("Plugins"))
    }
    for name, plugin in (("compose_version", "compose"), ("buildx_version", "buildx")):
        draft.put(name, plugins.get(plugin), f"docker info lists no {plugin} plugin")

    server_version = _text(document.get("ServerVersion"))
    if server_version is None:
        errors = document.get("ServerErrors")
        detail = (
            (_text(errors[0]) if isinstance(errors, list) and errors else None)
            or first_line(stderr)
            or "the daemon did not answer"
        )
        draft.put("server_reachable", False)
        draft.lack(_DOCKER_SERVER_FIELDS, f"Docker daemon not reachable: {detail[:300]}")
        return draft

    draft.put("server_reachable", True)
    draft.put("server_version", server_version)
    not_reported = "docker info did not report it"
    for name, key in (
        ("operating_system", "OperatingSystem"),
        ("kernel_version", "KernelVersion"),
        ("architecture", "Architecture"),
        ("storage_driver", "Driver"),
        ("default_runtime", "DefaultRuntime"),
        ("cgroup_version", "CgroupVersion"),
        ("root_dir", "DockerRootDir"),
    ):
        draft.put(name, _text(document.get(key)), not_reported)
    for name, key in (
        ("cpus", "NCPU"),
        ("memory_bytes", "MemTotal"),
        ("images", "Images"),
        ("containers", "Containers"),
        ("containers_running", "ContainersRunning"),
        ("containers_paused", "ContainersPaused"),
        ("containers_stopped", "ContainersStopped"),
    ):
        draft.put(name, _int(document.get(key)), not_reported)
    runtimes = document.get("Runtimes")
    names = sorted(str(name) for name in runtimes) if isinstance(runtimes, dict) else []
    draft.values["runtimes"] = names
    if not names:
        draft.missing["runtimes"] = "docker info lists no runtimes"
    return draft


def parse_docker_info(text: str, stderr: str = "") -> DockerInfo:
    """Parse ``docker info --format '{{json .}}'``. Raises ``ValueError`` on non-JSON.

    When the daemon is unreachable the CLI still prints its own details, with
    zeros for every daemon field. Those zeros are not measurements, so the
    daemon fields are left unset with the connection error as the reason
    (taken from ``ServerErrors`` or from ``stderr``).
    """
    return _docker_info_draft(text, stderr).build(DockerInfo)


def parse_docker_version(text: str) -> dict[str, str]:
    """Parse ``docker version --format '{{json .}}'`` into client, server and platform."""
    document = parse_json_object(text)
    client = document.get("Client")
    server = document.get("Server")
    client = client if isinstance(client, dict) else {}
    server = server if isinstance(server, dict) else {}
    platform_info = server.get("Platform")
    platform_info = platform_info if isinstance(platform_info, dict) else {}
    candidates = {
        "client_version": _text(client.get("Version")),
        "server_version": _text(server.get("Version")),
        "platform_name": _text(platform_info.get("Name")),
    }
    return {key: value for key, value in candidates.items() if value}


def collect_docker(runner: Runner, *, timeout: float = DEFAULT_TIMEOUT_S) -> DockerInfo:
    """Docker versions, daemon resources, storage driver, runtimes, plugins and counts."""
    info = _run(runner, DOCKER_INFO, timeout)
    if info.error is not None:
        return DockerInfo(available=False, reason=info.failure())
    try:
        draft = _docker_info_draft(info.stdout, info.stderr)
    except ValueError as exc:
        why = info.failure() if not info.ok else f"docker info output could not be parsed: {exc}"
        return DockerInfo(available=False, reason=why)

    version = _run(runner, DOCKER_VERSION, timeout)
    try:
        versions = parse_docker_version(version.stdout)
    except ValueError:
        versions = {}
    why = version.failure() if not version.ok else "docker version did not report it"
    # The platform name is a daemon value: with the daemon down, say that.
    daemon_down = (
        draft.missing.get("server_version", "") if "server_version" not in draft.values else ""
    )
    draft.put("platform_name", versions.get("platform_name"), daemon_down or why)
    if "client_version" not in draft.values:
        draft.put("client_version", versions.get("client_version"), why)

    for name, command in (
        ("compose_version", DOCKER_COMPOSE_VERSION),
        ("buildx_version", DOCKER_BUILDX_VERSION),
    ):
        if name not in draft.values:
            line, reason = _stdout_line(runner, command, timeout)
            parsed = parse_tool_version(line, keep_prefix=True) if line else None
            draft.put(name, parsed, reason or f"no version in '{line}'")
    return draft.build(DockerInfo)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

UV_VERSION = ("uv", "--version")
HARBOR_VERSION = ("harbor", "--version")
GIT_VERSION = ("git", "--version")


def collect_tools(
    runner: Runner,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    python: str | None = None,
    python_executable: str | None = None,
) -> ToolsInfo:
    """Versions of python, uv, harbor and git.

    Python is the interpreter running this code, described by itself; the other
    tools are asked for ``--version`` through the runner.
    """
    draft = _Draft()
    draft.put("python", python or f"{platform.python_implementation()} {platform.python_version()}")
    draft.put(
        "python_executable",
        python_executable or sys.executable or None,
        "the interpreter does not know its own path",
    )
    for name, command in (("uv", UV_VERSION), ("harbor", HARBOR_VERSION), ("git", GIT_VERSION)):
        line, reason = _stdout_line(runner, command, timeout)
        version = parse_tool_version(line) if line else None
        draft.put(name, version, reason or f"no version number in '{line}'")
    return draft.build(ToolsInfo)


# ---------------------------------------------------------------------------
# Optional I/O test
# ---------------------------------------------------------------------------


def _drop_page_cache(descriptor: int) -> bool:
    """Ask the kernel to evict the file's cached pages so the read hits the disk."""
    advise = getattr(os, "posix_fadvise", None)
    if advise is None:
        return False
    try:
        advise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)
    except OSError:
        return False
    return True


def run_io_test(
    directory: Path,
    *,
    size_bytes: int = IO_TEST_BYTES,
    chunk_bytes: int = 4 * MIB,
    clock: Callable[[], float] = time.perf_counter,
) -> IoTestResult:
    """Write a temporary file with fsync, read it back, report MB/s, leave no file behind.

    The file's name is removed as soon as the file exists and the test works
    through the open descriptor, so the data cannot outlive this process even
    if the process is killed in the middle of the test. ``directory`` is created
    when it is missing, but only itself: its parent must exist, so a mistyped
    repository root is not turned into a directory tree. The write time includes
    the fsync. Before the read the kernel is asked to drop the file from the
    page cache; ``page_cache_dropped`` says whether that request was accepted.
    Never raises.
    """
    draft = _Draft()
    draft.put("directory", str(directory))
    draft.put("size_bytes", size_bytes)
    path: Path | None = None
    try:
        if size_bytes <= 0 or chunk_bytes <= 0:
            raise OSError("the file size and the chunk size must be positive")
        try:
            directory.mkdir(exist_ok=True)
        except FileNotFoundError:
            raise OSError(
                f"{directory.parent} does not exist, and the test creates no directory but its own"
            ) from None
        free = shutil.disk_usage(directory).free
        if free < 2 * size_bytes:
            raise OSError(
                f"only {format_bytes(free)} free; the test wants twice its "
                f"{format_bytes(size_bytes)} file"
            )
        chunk = os.urandom(min(chunk_bytes, size_bytes))
        buffer = bytearray(len(chunk))
        descriptor, name = tempfile.mkstemp(
            prefix="cascadebench-io-test-", suffix=".bin", dir=directory
        )
        path = Path(name)
        with os.fdopen(descriptor, "r+b", buffering=0) as handle:
            # Unlink now: from here on only the descriptor holds the data. On a
            # filesystem that refuses to unlink an open file, ``finally`` does it.
            with contextlib.suppress(OSError):
                path.unlink()
                path = None
            started = clock()
            remaining = size_bytes
            while remaining > 0:
                view = memoryview(chunk)[: min(len(chunk), remaining)]
                while view:
                    written = handle.write(view)
                    if not written:
                        raise OSError("the filesystem accepted no more data")
                    view = view[written:]
                    remaining -= written
            os.fsync(handle.fileno())
            write_seconds = clock() - started
            dropped = _drop_page_cache(handle.fileno())
            handle.seek(0)
            total = 0
            started = clock()
            while count := handle.readinto(buffer):
                total += count
            read_seconds = clock() - started
        if total != size_bytes:
            raise OSError(f"read back {total} bytes where {size_bytes} were written")
    except OSError as exc:
        detail = exc.strerror or str(exc)
        return IoTestResult(available=False, reason=f"I/O test failed: {detail}", **draft.values)
    finally:
        if path is not None:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)

    too_fast = "the elapsed time was too short to measure"
    draft.put("write_seconds", round(write_seconds, 4))
    draft.put("read_seconds", round(read_seconds, 4))
    draft.put(
        "write_mb_per_s",
        round(size_bytes / 1e6 / write_seconds, 1) if write_seconds > 0 else None,
        too_fast,
    )
    draft.put(
        "read_mb_per_s",
        round(size_bytes / 1e6 / read_seconds, 1) if read_seconds > 0 else None,
        too_fast,
    )
    draft.put("page_cache_dropped", dropped)
    return draft.build(IoTestResult)


# ---------------------------------------------------------------------------
# Expectation checks
# ---------------------------------------------------------------------------

_ARCHITECTURE_ALIASES = {"amd64": "x86_64", "x86-64": "x86_64", "x64": "x86_64", "arm64": "aarch64"}


def max_concurrent_trials(vm_memory_bytes: int, headroom_bytes: int, per_trial_bytes: int) -> int:
    """``floor((VM memory - headroom) / per-trial memory limit)``, never negative."""
    if per_trial_bytes <= 0:
        raise ValueError("the per-trial memory limit must be positive")
    return max(0, (vm_memory_bytes - headroom_bytes) // per_trial_bytes)


def estimate_capacity(
    linux: LinuxInfo, docker: DockerInfo, expected: ExpectedSpec
) -> CapacityEstimate:
    """Upper bound on concurrent trials from the memory containers can actually use.

    Containers are limited by the Docker daemon's memory; the harness itself by
    the Linux system's. Under Docker Desktop on WSL 2 these are the same VM. The
    smaller of the figures that could be read is used.
    """
    headroom = int(expected.memory_headroom_gib * GIB)
    per_trial = int(expected.per_trial_memory_gib * GIB)
    sources = {
        "Docker daemon": docker.memory_bytes,
        "Linux MemTotal": linux.memory_total_bytes,
    }
    known = {name: value for name, value in sources.items() if value is not None}
    if not known:
        return CapacityEstimate(headroom_bytes=headroom, per_trial_bytes=per_trial)
    memory = min(known.values())
    source = " and ".join(name for name, value in known.items() if value == memory)
    return CapacityEstimate(
        memory_bytes=memory,
        memory_source=source,
        headroom_bytes=headroom,
        per_trial_bytes=per_trial,
        max_concurrent_trials=max_concurrent_trials(memory, headroom, per_trial),
    )


def _gib(value: int) -> str:
    return f"{value / GIB:.2f} GiB"


def _check_architecture(linux: LinuxInfo, spec: ExpectedSpec) -> Finding:
    wanted = _ARCHITECTURE_ALIASES.get(spec.architecture.lower(), spec.architecture.lower())
    actual = linux.architecture
    if actual is None:
        why = linux.unavailable.get("architecture") or "not reported"
        return Finding(
            check="architecture",
            status="warn",
            message=f"The CPU architecture could not be read ({why}), so the expected "
            f"{wanted} is unverified.",
        )
    if _ARCHITECTURE_ALIASES.get(actual.lower(), actual.lower()) == wanted:
        return Finding(
            check="architecture", status="ok", message=f"The architecture is {actual}, as expected."
        )
    return Finding(
        check="architecture",
        status="fail",
        message=f"The architecture is {actual}, but {wanted} was expected.",
    )


def _check_wsl2(linux: LinuxInfo, spec: ExpectedSpec) -> Finding:
    evidence = linux.wsl_evidence or linux.unavailable.get("is_wsl2") or "no evidence recorded"
    if linux.is_wsl2:
        return Finding(
            check="wsl2", status="ok", message=f"This system runs under WSL 2: {evidence}."
        )
    if linux.is_wsl2 is None:
        return Finding(
            check="wsl2",
            status="warn" if spec.require_wsl2 else "ok",
            message=f"Whether this system is WSL 2 could not be determined: {evidence}.",
        )
    kind = "WSL 1" if linux.is_wsl else "not WSL"
    if spec.require_wsl2:
        return Finding(
            check="wsl2",
            status="fail",
            message=f"WSL 2 is required, but this system is {kind}: {evidence}.",
        )
    return Finding(
        check="wsl2",
        status="ok",
        message=f"This system is {kind} ({evidence}), and WSL 2 is not required.",
    )


def _check_distribution(linux: LinuxInfo, spec: ExpectedSpec) -> Finding | None:
    wanted = spec.distribution_id.strip().lower()
    if not wanted:
        return None
    actual = linux.distribution_id
    if actual is None:
        why = linux.unavailable.get("distribution_id") or linux.reason or "not reported"
        return Finding(
            check="distribution",
            status="warn",
            message=f"The Linux distribution could not be read ({why}), so the expected "
            f"'{wanted}' is unverified.",
        )
    name = linux.distribution or actual
    if actual.lower() == wanted:
        return Finding(
            check="distribution",
            status="ok",
            message=f"The Linux distribution is {name}, matching the expected '{wanted}'.",
        )
    return Finding(
        check="distribution",
        status="fail",
        message=f"The Linux distribution is {name} (ID {actual}), but '{wanted}' was expected.",
    )


def _check_gpu(gpu: GpuInfo, spec: ExpectedSpec) -> list[Finding]:
    wanted = spec.gpu_name_contains.strip()
    gpu_expected = bool(wanted) or spec.min_vram_gib > 0
    if not gpu.available or not gpu.gpus:
        why = gpu.reason or "nvidia-smi listed no GPUs"
        if not gpu_expected:
            return [
                Finding(
                    check="gpu.name",
                    status="ok",
                    message=f"No GPU could be read ({why}), and none was expected.",
                )
            ]
        described = f"a GPU matching '{wanted}'" if wanted else "a GPU"
        return [
            Finding(
                check="gpu.name",
                status="fail",
                message=f"No GPU could be read ({why}), but {described} with at least "
                f"{spec.min_vram_gib:g} GiB of VRAM was expected.",
            )
        ]

    matches = [
        device for device in gpu.gpus if device.name and wanted.lower() in device.name.lower()
    ]
    findings: list[Finding] = []
    if matches:
        device = matches[0]
        note = f", matching the expected '{wanted}'" if wanted else ""
        others = f"; {len(gpu.gpus)} GPUs are present" if len(gpu.gpus) > 1 else ""
        findings.append(
            Finding(
                check="gpu.name",
                status="ok",
                message=f"GPU {device.index} is {device.name}{note}{others}.",
            )
        )
    else:
        device = gpu.gpus[0]
        names = ", ".join(item.name or "an unnamed GPU" for item in gpu.gpus)
        findings.append(
            Finding(
                check="gpu.name",
                status="fail",
                message=f"The GPU is {names}, which does not match the expected '{wanted}'.",
            )
        )
    if spec.min_vram_gib > 0:
        findings.append(_check_vram(device, spec))
    total, used = device.memory_total_mib, device.memory_used_mib
    if total is not None and used is not None:
        findings.append(
            Finding(
                check="gpu.vram_in_use",
                status="ok",
                message=f"GPU {device.index} had {used} MiB of VRAM in use when this report "
                f"was taken, leaving {total - used} MiB for workloads.",
            )
        )
    return findings


def _check_vram(device: GpuDevice, spec: ExpectedSpec) -> Finding:
    required_mib = spec.min_vram_gib * 1024
    total = device.memory_total_mib
    label = f"GPU {device.index}"
    if total is None:
        why = device.unavailable.get("memory_total_mib") or "not reported"
        return Finding(
            check="gpu.vram",
            status="warn",
            message=f"The VRAM of {label} could not be read ({why}), so the "
            f"{spec.min_vram_gib:g} GiB minimum is unverified.",
        )
    size = f"{total} MiB of VRAM ({total / 1024:.2f} GiB)"
    if total >= required_mib:
        return Finding(
            check="gpu.vram",
            status="ok",
            message=f"{label} has {size}, meeting the {spec.min_vram_gib:g} GiB minimum.",
        )
    shortfall = (required_mib - total) / required_mib
    if shortfall <= spec.nominal_tolerance:
        return Finding(
            check="gpu.vram",
            status="ok",
            message=f"{label} reports {size}, {shortfall:.1%} under the nominal "
            f"{spec.min_vram_gib:g} GiB and within the {spec.nominal_tolerance:.0%} tolerance "
            "for memory the driver does not expose.",
        )
    return Finding(
        check="gpu.vram",
        status="fail",
        message=f"{label} has only {size}, below the expected {spec.min_vram_gib:g} GiB.",
    )


def _check_host_ram(linux: LinuxInfo, windows: WindowsHostInfo, spec: ExpectedSpec) -> Finding:
    required = spec.min_host_ram_gib * GIB
    wanted = f"{spec.min_host_ram_gib:g} GiB"
    if linux.is_wsl is False:
        # Bare-metal Linux: the Linux system is the host.
        amount = linux.memory_total_bytes
        described = f"This Linux host has {_gib(amount)} of RAM" if amount is not None else ""
        why = linux.unavailable.get("memory_total_bytes") or "not reported"
    else:
        installed, usable = windows.memory_installed_bytes, windows.memory_usable_bytes
        amount = installed if installed is not None else usable
        if installed is not None and usable is not None:
            described = (
                f"The host has {_gib(installed)} of RAM installed "
                f"({_gib(usable)} usable by Windows)"
            )
        elif installed is not None:
            described = f"The host has {_gib(installed)} of RAM installed"
        elif usable is not None:
            described = f"The host has {_gib(usable)} of RAM usable by Windows"
        else:
            described = ""
        why = windows.unavailable.get("memory_usable_bytes") or windows.reason or "not reported"
    if amount is None:
        seen = linux.memory_total_bytes
        extra = f"; the Linux side sees {_gib(seen)}" if seen is not None else ""
        return Finding(
            check="host.ram",
            status="warn",
            message=f"Host RAM could not be read ({why}), so the {wanted} minimum "
            f"is unverified{extra}.",
        )
    if amount >= required:
        return Finding(
            check="host.ram", status="ok", message=f"{described}, meeting the {wanted} minimum."
        )
    shortfall = (required - amount) / required
    if shortfall <= spec.nominal_tolerance:
        return Finding(
            check="host.ram",
            status="ok",
            message=f"{described}, {shortfall:.1%} under the nominal {wanted} and within "
            f"the {spec.nominal_tolerance:.0%} tolerance for memory reserved by firmware.",
        )
    return Finding(
        check="host.ram",
        status="fail",
        message=f"{described}, below the expected {wanted}.",
    )


def _check_docker(docker: DockerInfo, spec: ExpectedSpec) -> Finding:
    if docker.server_reachable and docker.server_version:
        flavour = docker.platform_name or docker.operating_system or "unknown platform"
        return Finding(
            check="docker",
            status="ok",
            message=f"Docker Engine {docker.server_version} is reachable ({flavour}).",
        )
    why = docker.reason or docker.unavailable.get("server_version") or "not reported"
    why = why.removeprefix("Docker daemon not reachable: ")
    if spec.require_docker:
        return Finding(
            check="docker",
            status="fail",
            message=f"Docker is required, but its daemon could not be reached: {why}.",
        )
    return Finding(
        check="docker",
        status="ok",
        message=f"The Docker daemon could not be reached ({why}), and Docker is not required.",
    )


def _check_docker_platform(
    linux: LinuxInfo, docker: DockerInfo, spec: ExpectedSpec
) -> Finding | None:
    """Is the daemon the expected product and, under WSL 2, its WSL 2 backend?

    Docker Desktop's WSL 2 backend runs in the VM this distribution runs in, so
    the daemon reports this system's kernel. Another kernel means the Hyper-V
    backend or a daemon on another machine.
    """
    wanted = spec.docker_platform_contains.strip()
    if not wanted or not docker.server_reachable:
        return None  # nothing is expected, or the daemon is down and "docker" says so
    platform_name, system = docker.platform_name, docker.operating_system
    names = [name for name in (platform_name, system) if name]
    if not names:
        why = docker.unavailable.get("operating_system") or "not reported"
        return Finding(
            check="docker.platform",
            status="warn",
            message=f"The Docker platform could not be read ({why}), so the expected "
            f"'{wanted}' is unverified.",
        )
    if platform_name and system and system.lower() not in platform_name.lower():
        described = f"{platform_name} on {system}"
    else:
        described = names[0]
    if not any(wanted.lower() in name.lower() for name in names):
        return Finding(
            check="docker.platform",
            status="fail",
            message=f"The Docker daemon is {described}, which does not match the expected "
            f"'{wanted}'.",
        )
    matching = f"The Docker daemon is {described}, matching the expected '{wanted}'"
    if not spec.require_wsl2 or linux.is_wsl2 is False:
        # Not being on WSL 2 is the "wsl2" finding's business and is not reported twice.
        return Finding(check="docker.platform", status="ok", message=f"{matching}.")
    unverified = "so whether it is a WSL 2 backend shared with this distribution is unverified"
    daemon_kernel, kernel = docker.kernel_version, linux.kernel
    if linux.is_wsl2 is None or kernel is None:
        return Finding(
            check="docker.platform",
            status="warn",
            message=f"{matching}, but whether this system is WSL 2 could not be determined, "
            f"{unverified}.",
        )
    if daemon_kernel is None:
        why = docker.unavailable.get("kernel_version") or "not reported"
        return Finding(
            check="docker.platform",
            status="warn",
            message=f"{matching}, but its kernel could not be read ({why}), {unverified}.",
        )
    if daemon_kernel != kernel:
        return Finding(
            check="docker.platform",
            status="fail",
            message=f"The Docker daemon is {described}, but it runs kernel {daemon_kernel} "
            f"while this WSL 2 system runs {kernel}, so it is not a WSL 2 backend shared with "
            "this distribution.",
        )
    return Finding(
        check="docker.platform",
        status="ok",
        message=f"{matching}, and reports this WSL 2 system's kernel ({kernel}), consistent "
        "with a WSL 2 backend shared with this distribution.",
    )


def _check_wsl_resources(limits: WslLimitsInfo, spec: ExpectedSpec) -> list[Finding]:
    if not limits.available:
        return []
    findings: list[Finding] = []
    config = limits.wslconfig
    memory, host = limits.effective_memory_bytes, limits.host_memory_bytes
    if memory is not None:
        share = f", {memory / host:.0%} of the host's {_gib(host)}" if host else ""
        half = " (half of host RAM)" if host and 0.45 <= memory / host <= 0.51 else ""
        if limits.wslconfig_exists is False:
            cause = f"because no .wslconfig exists and WSL's default limit applies{half}"
        elif limits.wslconfig_exists and config is not None and config.memory:
            cause = f"with memory={config.memory} set in .wslconfig"
        elif limits.wslconfig_exists:
            cause = f"because .wslconfig does not set memory and WSL's default limit applies{half}"
        else:
            why = limits.unavailable.get("wslconfig_exists") or "no reason recorded"
            cause = f"and .wslconfig could not be checked ({why})"
        short = memory < spec.min_host_ram_gib * GIB * (1 - spec.nominal_tolerance)
        consequence = (
            f"; Linux and Docker workloads cannot use the expected {spec.min_host_ram_gib:g} GiB"
            if short
            else ""
        )
        findings.append(
            Finding(
                check="wsl.memory",
                status="warn" if short else "ok",
                message=f"The WSL 2 VM has {_gib(memory)} of memory{share}, {cause}{consequence}.",
            )
        )

    cpus, host_cpus = limits.effective_processors, limits.host_logical_processors
    if cpus is not None and host_cpus is not None:
        if cpus >= host_cpus:
            findings.append(
                Finding(
                    check="wsl.processors",
                    status="ok",
                    message=f"The WSL 2 VM has all {host_cpus} of the host's logical processors.",
                )
            )
        else:
            configured = (
                f" (processors={config.processors} in .wslconfig)"
                if config is not None and config.processors is not None
                else ""
            )
            findings.append(
                Finding(
                    check="wsl.processors",
                    status="warn",
                    message=f"The WSL 2 VM has {cpus} of the host's {host_cpus} logical "
                    f"processors{configured}.",
                )
            )
    return findings


def _check_docker_resources(linux: LinuxInfo, docker: DockerInfo) -> list[Finding]:
    memory, cpus = docker.memory_bytes, docker.cpus
    local_memory, local_cpus = linux.memory_total_bytes, linux.logical_cpus
    if memory is None or cpus is None or local_memory is None or local_cpus is None:
        return []
    same_memory = abs(memory - local_memory) <= 0.01 * local_memory
    if same_memory and cpus == local_cpus:
        return [
            Finding(
                check="docker.resources",
                status="ok",
                message=f"Docker sees {cpus} CPUs and {_gib(memory)} of memory, the same as "
                "this Linux system.",
            )
        ]
    return [
        Finding(
            check="docker.resources",
            status="warn",
            message=f"Docker sees {cpus} CPUs and {_gib(memory)} of memory, while this Linux "
            f"system has {local_cpus} CPUs and {_gib(local_memory)}; containers are "
            "bound by Docker's figures.",
        )
    ]


def _check_concurrency(capacity: CapacityEstimate) -> Finding:
    headroom = f"{capacity.headroom_bytes / GIB:g} GiB headroom"
    per_trial = f"{capacity.per_trial_bytes / GIB:g} GiB per trial"
    if capacity.memory_bytes is None or capacity.max_concurrent_trials is None:
        return Finding(
            check="capacity.concurrency",
            status="warn",
            message="The bound on concurrent trials could not be derived because neither "
            "Docker nor Linux reported total memory.",
        )
    formula = (
        f"floor(({_gib(capacity.memory_bytes)} from {capacity.memory_source} "
        f"- {headroom}) / {per_trial})"
    )
    count = capacity.max_concurrent_trials
    if count < 1:
        return Finding(
            check="capacity.concurrency",
            status="fail",
            message=f"Memory does not allow even one trial: {formula} = 0.",
        )
    noun = "trial" if count == 1 else "trials"
    return Finding(
        check="capacity.concurrency",
        status="ok",
        message=f"Memory allows at most {count} concurrent {noun}: {formula} = {count}.",
    )


def _check_filesystem(check: str, label: str, usage: FilesystemUsage) -> Finding | None:
    if usage.free_bytes is None:
        why = usage.reason or usage.unavailable.get("free_bytes") or "not reported"
        if why.startswith(NOT_APPLICABLE):
            return None
        return Finding(
            check=check,
            status="warn",
            message=f"Free space for {label} could not be measured: {why}.",
        )
    return Finding(
        check=check,
        status="ok",
        message=f"The filesystem holding {label} ({usage.filesystem_type} on {usage.device}) "
        f"reports {format_bytes(usage.free_bytes, 1)} free.",
    )


def _check_windows_drives(disks: DisksInfo) -> list[Finding]:
    """Compare the free space WSL filesystems report with the Windows drive behind them.

    A WSL 2 filesystem lives in a virtual disk file that grows on a Windows drive
    as data is written. The filesystem's own free-space figure can therefore be
    larger than what that drive can still take, and virtual disks on the same
    drive share its free space. A file already as large as its filesystem was
    allocated in full and has no growing left to do, so it is left out.
    """
    by_drive: dict[str, list[tuple[str, int, int]]] = {}
    for label, usage in (
        ("the repository", disks.repository),
        ("Docker's data root", disks.docker_data_root),
    ):
        free, drive_free = usage.free_bytes, usage.host_drive_free_bytes
        file_size, capacity = usage.host_file_bytes, usage.size_bytes
        if file_size is not None and capacity is not None and file_size >= capacity:
            continue
        if usage.host_file and usage.host_drive and free is not None and drive_free is not None:
            by_drive.setdefault(usage.host_drive, []).append((label, free, drive_free))

    findings: list[Finding] = []
    for drive, members in by_drive.items():
        drive_free = min(member[2] for member in members)
        labels = " and ".join(member[0] for member in members)
        reported = " and ".join(format_bytes(member[1], 1) for member in members)
        if len(members) == 1:
            subject = f"The filesystem holding {labels} reports {reported} free"
            nature = "it is a virtual disk file that grows"
            total = ""
        else:
            subject = f"The filesystems holding {labels} report {reported} free"
            nature = "they are virtual disk files that grow"
            total = " in total"
        check = f"disk.windows_drive_{drive.rstrip(':').lower()}"
        host = format_bytes(drive_free, 1)
        if drive_free < sum(member[1] for member in members):
            findings.append(
                Finding(
                    check=check,
                    status="warn",
                    message=f"{subject}, but {nature} on Windows drive {drive}, which has only "
                    f"{host} free{total}.",
                )
            )
        else:
            findings.append(
                Finding(
                    check=check,
                    status="ok",
                    message=f"{subject}, and {nature} on Windows drive {drive}, which has "
                    f"{host} free{total}.",
                )
            )
    return findings


def _check_power(windows: WindowsHostInfo) -> list[Finding]:
    if not windows.available:
        return []
    timers = {
        "sleeps": windows.sleep_ac_timeout_s,
        "hibernates": windows.hibernate_ac_timeout_s,
    }
    active = {verb: seconds for verb, seconds in timers.items() if seconds}
    if active:
        parts = " and ".join(
            f"{verb} after {format_timeout(seconds)}" for verb, seconds in active.items()
        )
        return [
            Finding(
                check="host.power",
                status="warn",
                message=f"On AC power Windows {parts} of inactivity, which would suspend "
                "long unattended runs.",
            )
        ]
    if all(seconds == 0 for seconds in timers.values()):
        return [
            Finding(
                check="host.power",
                status="ok",
                message="On AC power Windows never sleeps or hibernates on idle, so long "
                "unattended runs are not suspended.",
            )
        ]
    return []


def _check_gaps(areas: Mapping[str, Area | None]) -> Finding:
    gaps: dict[str, str] = {}
    for name, area in areas.items():
        if area is not None:
            gaps.update(area.gaps(name))
    if not gaps:
        return Finding(
            check="collection",
            status="ok",
            message="No value in this report is marked unavailable.",
        )
    names = sorted(gaps)
    shown = ", ".join(names[:8]) + (f" and {len(names) - 8} more" if len(names) > 8 else "")
    if len(names) == 1:
        counted = "One value could not be read and is"
    else:
        counted = f"There are {len(names)} values that could not be read and are"
    return Finding(
        check="collection",
        status="warn",
        message=f"{counted} marked unavailable below: {shown}.",
    )


def evaluate_expectations(
    *,
    linux: LinuxInfo,
    windows: WindowsHostInfo,
    wsl_limits: WslLimitsInfo,
    disks: DisksInfo,
    gpu: GpuInfo,
    docker: DockerInfo,
    tools: ToolsInfo | None = None,
    io_test: IoTestResult | None = None,
    expected: ExpectedSpec | None = None,
) -> list[Finding]:
    """Compare what was collected with ``expected`` and add capacity-planning findings.

    Each finding is ``ok``, ``warn`` or ``fail`` with a one-sentence message. A
    requirement that is not met is ``fail``; something that could not be
    verified, or that differs from the plan without breaking it, is ``warn``.
    """
    spec = expected or ExpectedSpec()
    repository, data_root = disks.repository, disks.docker_data_root
    if not disks.available:
        # The disks collector itself failed: both filesystems share its reason.
        repository = data_root = FilesystemUsage(available=False, reason=disks.reason)
    findings: list[Finding | None] = [
        _check_architecture(linux, spec),
        _check_wsl2(linux, spec),
        _check_distribution(linux, spec),
        *_check_gpu(gpu, spec),
        _check_host_ram(linux, windows, spec),
        _check_docker(docker, spec),
        _check_docker_platform(linux, docker, spec),
        *_check_wsl_resources(wsl_limits, spec),
        *_check_docker_resources(linux, docker),
        _check_concurrency(estimate_capacity(linux, docker, spec)),
        _check_filesystem("disk.repository", "the repository", repository),
        _check_filesystem("disk.docker", "Docker's data root", data_root)
        if docker.server_reachable
        else None,
        *_check_windows_drives(disks),
        *_check_power(windows),
        _check_gaps(
            {
                "linux": linux,
                "windows": windows,
                "wsl_limits": wsl_limits,
                "disks": disks,
                "gpu": gpu,
                "docker": docker,
                "tools": tools,
                "io_test": io_test,
            }
        ),
    ]
    return [finding for finding in findings if finding is not None]


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


class HardwareReport(BaseModel):
    """Everything collected in one run, the expectations it was checked against,
    and the findings."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    generated_at: datetime
    collection_seconds: float
    repository_root: str
    expected: ExpectedSpec
    findings: list[Finding]
    capacity: CapacityEstimate
    linux: LinuxInfo
    windows: WindowsHostInfo
    wsl_limits: WslLimitsInfo
    disks: DisksInfo
    gpu: GpuInfo
    docker: DockerInfo
    tools: ToolsInfo
    io_test: IoTestResult | None = None

    @property
    def has_failures(self) -> bool:
        """True when any finding is ``fail``."""
        return any(finding.status == "fail" for finding in self.findings)

    @property
    def exit_code(self) -> int:
        """Process exit status: 1 when any finding is ``fail``, otherwise 0."""
        return 1 if self.has_failures else 0

    def to_json(self) -> str:
        """The whole report as indented JSON, ending with a newline."""
        return self.model_dump_json(indent=2) + "\n"

    def to_markdown(self) -> str:
        """A readable document: findings first, then one table per area."""
        return _render_markdown(self)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _guarded[A: Area](model: type[A], collect: Callable[[], A]) -> A:
    """Run a collector; a bug in it becomes an unavailable area, not a crash."""
    try:
        return collect()
    except Exception as exc:
        return model(available=False, reason=f"collector failed: {type(exc).__name__}: {exc}")


def collect_report(
    *,
    runner: Runner = run_command,
    repo_root: Path | str,
    expected: ExpectedSpec | None = None,
    timeout: float = DEFAULT_TIMEOUT_S,
    io_test: bool = False,
    io_test_runner: Callable[[Path], IoTestResult] = run_io_test,
    environ: Mapping[str, str] | None = None,
    now: Callable[[], datetime] = _utc_now,
    clock: Callable[[], float] = time.perf_counter,
) -> HardwareReport:
    """Run every collector, evaluate the expectations and assemble the report.

    The I/O test runs only when ``io_test`` is true; it writes a temporary file
    under ``<repo_root>/.scratch`` and removes it.
    """
    spec = expected or ExpectedSpec()
    root = Path(repo_root)
    started = clock()

    linux = _guarded(LinuxInfo, lambda: collect_linux(runner, timeout=timeout, environ=environ))
    if linux.is_wsl is False:
        windows = WindowsHostInfo(
            available=False, reason=f"{NOT_APPLICABLE}: not running under WSL"
        )
    else:
        windows = _guarded(WindowsHostInfo, lambda: collect_windows_host(runner, timeout=timeout))
    wsl_limits = _guarded(
        WslLimitsInfo,
        lambda: collect_wsl_limits(runner, linux=linux, windows=windows, timeout=timeout),
    )
    gpu = _guarded(GpuInfo, lambda: collect_gpu(runner, timeout=timeout))
    docker = _guarded(DockerInfo, lambda: collect_docker(runner, timeout=timeout))
    disks = _guarded(
        DisksInfo,
        lambda: collect_disks(runner, repo_root=root, linux=linux, docker=docker, timeout=timeout),
    )
    tools = _guarded(ToolsInfo, lambda: collect_tools(runner, timeout=timeout))
    io_result = (
        _guarded(IoTestResult, lambda: io_test_runner(root / ".scratch")) if io_test else None
    )

    findings = evaluate_expectations(
        linux=linux,
        windows=windows,
        wsl_limits=wsl_limits,
        disks=disks,
        gpu=gpu,
        docker=docker,
        tools=tools,
        io_test=io_result,
        expected=spec,
    )
    return HardwareReport(
        generated_at=now().astimezone(UTC).replace(microsecond=0),
        collection_seconds=round(clock() - started, 2),
        repository_root=str(root),
        expected=spec,
        findings=findings,
        capacity=estimate_capacity(linux, docker, spec),
        linux=linux,
        windows=windows,
        wsl_limits=wsl_limits,
        disks=disks,
        gpu=gpu,
        docker=docker,
        tools=tools,
        io_test=io_result,
    )


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


class _Code(str):
    """A table cell rendered as a code span, so backslashes and braces stay literal."""

    __slots__ = ()


def _cell_text(value: str) -> str:
    flat = " ".join(value.split())
    if isinstance(value, _Code):
        fence = "``" if "`" in flat else "`"
        pad = " " if flat.startswith("`") or flat.endswith("`") else ""
        literal = flat.replace("|", "\\|")
        return f"{fence}{pad}{literal}{pad}{fence}"
    return flat.replace("\\", "\\\\").replace("|", "\\|").replace("<", "\\<")


def _table(headers: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join(" --- " for _ in headers) + "|",
    ]
    lines.extend("| " + " | ".join(_cell_text(cell) for cell in row) + " |" for row in rows)
    lines.append("")
    return lines


def _missing(area: Area, name: str) -> str:
    reason = area.unavailable.get(name) or area.reason or "no reason recorded"
    return reason if reason.startswith(NOT_APPLICABLE) else f"unavailable: {reason}"


def _show(area: Area, name: str, render: Callable[[Any], str] = str) -> str:
    """Render one field, or say that it is unavailable and why."""
    value = getattr(area, name)
    if value is None or value == []:
        return _missing(area, name)
    return render(value)


def _area_rows(area: Area, rows: Callable[[], list[tuple[str, str]]]) -> list[tuple[str, str]]:
    """Rows of an area, or a single row with the reason when nothing was collected."""
    if area.available:
        return rows()
    reason = area.reason or "no reason recorded"
    text = reason if reason.startswith(NOT_APPLICABLE) else f"unavailable: {reason}"
    return [("All values", text)]


def _exact(value: int) -> str:
    return f"{format_bytes(value)} ({value:,} bytes)"


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _code(value: Any) -> str:
    return _Code(str(value))


def _md_findings(report: HardwareReport) -> list[str]:
    order = {"fail": 0, "warn": 1, "ok": 2}
    labels = {"fail": "FAIL", "warn": "WARN", "ok": "ok"}
    ranked = sorted(report.findings, key=lambda finding: order[finding.status])
    counts = Counter(finding.status for finding in report.findings)
    lines = ["## Findings", ""]
    lines.append(
        f"{counts['fail']} fail, {counts['warn']} warn, {counts['ok']} ok. "
        "A `fail` is an expectation that is not met and makes the command exit non-zero. "
        "A `warn` is something that differs from the plan or could not be verified."
    )
    lines.append("")
    lines.extend(
        _table(
            ("Status", "Check", "Finding"),
            ((labels[item.status], _code(item.check), item.message) for item in ranked),
        )
    )
    return lines


def _md_expected(report: HardwareReport) -> list[str]:
    spec, capacity = report.expected, report.capacity
    gpu = f"name contains '{spec.gpu_name_contains}'" if spec.gpu_name_contains else "none"
    if capacity.memory_bytes is None or capacity.max_concurrent_trials is None:
        bound = "unavailable: neither Docker nor Linux reported total memory"
    else:
        bound = (
            f"{capacity.max_concurrent_trials} = floor(({_gib(capacity.memory_bytes)} "
            f"- {capacity.headroom_bytes / GIB:g} GiB) / {capacity.per_trial_bytes / GIB:g} GiB), "
            f"memory from {capacity.memory_source}"
        )
    distribution = spec.distribution_id.strip()
    platform_text = spec.docker_platform_contains.strip()
    rows = [
        ("Expected GPU", gpu),
        ("Expected minimum VRAM", f"{spec.min_vram_gib:g} GiB"),
        ("Expected minimum host RAM", f"{spec.min_host_ram_gib:g} GiB"),
        ("Expected architecture", spec.architecture),
        (
            "Expected Linux distribution",
            f"os-release ID is '{distribution.lower()}'" if distribution else "any",
        ),
        ("WSL 2 required", _yes_no(spec.require_wsl2)),
        ("Docker required", _yes_no(spec.require_docker)),
        (
            "Expected Docker platform",
            f"name contains '{platform_text}'" if platform_text else "any",
        ),
        ("Tolerance on nominal capacities", f"{spec.nominal_tolerance:.0%}"),
        ("Memory headroom kept free", f"{spec.memory_headroom_gib:g} GiB"),
        ("Memory limit per trial", f"{spec.per_trial_memory_gib:g} GiB"),
        ("Upper bound on concurrent trials (memory only)", bound),
    ]
    return ["## Expected specification and capacity inputs", "", *_table(("Item", "Value"), rows)]


def _md_linux(info: LinuxInfo) -> list[str]:
    def rows() -> list[tuple[str, str]]:
        wsl2 = _show(info, "is_wsl2", _yes_no)
        if info.is_wsl2 is not None and info.wsl_evidence:
            wsl2 = f"{wsl2} ({info.wsl_evidence})"
        return [
            ("Distribution", _show(info, "distribution")),
            ("Kernel", _show(info, "kernel", _code)),
            ("Architecture", _show(info, "architecture", _code)),
            ("WSL 2", wsl2),
            ("WSL distribution name", _show(info, "wsl_distro_name")),
            ("CPU model", _show(info, "cpu_model")),
            ("Logical CPUs", _show(info, "logical_cpus")),
            ("Memory total", _show(info, "memory_total_bytes", _exact)),
            ("Memory available", _show(info, "memory_available_bytes", format_bytes)),
            ("Swap total", _show(info, "swap_total_bytes", _exact)),
            ("Swap free", _show(info, "swap_free_bytes", format_bytes)),
        ]

    return ["## Linux view", "", *_table(("Item", "Value"), _area_rows(info, rows))]


def _describe_modules(modules: Sequence[MemoryModule]) -> str:
    groups = Counter(
        (module.capacity_bytes, module.memory_type, module.configured_speed or module.speed)
        for module in modules
    )
    parts = []
    for (capacity, kind, speed), count in groups.items():
        size = format_bytes(capacity) if capacity is not None else "unreported size"
        text = f"{count} x {size} {kind or 'unreported type'}"
        parts.append(f"{text} at {speed} MT/s" if speed else text)
    return ", ".join(parts)


def _describe_disk(disk: PhysicalDisk) -> str:
    size = (
        f"{format_bytes(disk.size_bytes)} ({disk.size_bytes / 1e9:.2f} GB decimal)"
        if disk.size_bytes is not None
        else "size not reported"
    )
    return (
        f"{disk.model or 'model not reported'}: {disk.media_type or 'media type not reported'}, "
        f"{disk.bus_type or 'bus type not reported'}, {size}"
    )


def _md_windows(info: WindowsHostInfo) -> list[str]:
    def rows() -> list[tuple[str, str]]:
        build = _show(info, "build")
        if info.build is not None and info.update_revision is not None:
            build = f"{info.build}.{info.update_revision}"
        maker, model = info.system_manufacturer, info.system_model
        if maker and model and not model.lower().startswith(maker.lower()):
            system = f"{maker} {model}"
        else:
            system = model or maker or _missing(info, "system_model")
        installed = _show(info, "memory_installed_bytes", _exact)
        if info.memory_modules:
            installed = f"{installed}: {_describe_modules(info.memory_modules)}"
        pagefile = _show(info, "pagefile_allocated_bytes", format_bytes)
        if info.pagefile_allocated_bytes == 0:
            pagefile = "none in use"
        elif info.pagefile_allocated_bytes is not None:
            managed = {True: "system managed", False: "custom size", None: "management unknown"}
            pagefile = f"{pagefile} ({managed[info.pagefile_system_managed]})"
        table = [
            ("Edition", _show(info, "edition")),
            ("Version", _show(info, "version")),
            ("Build", build),
            ("Display version", _show(info, "display_version")),
            ("OS architecture", _show(info, "os_architecture")),
            ("System", system),
            ("CPU", _show(info, "cpu_name")),
            ("CPU cores", _show(info, "cpu_cores")),
            ("Logical processors", _show(info, "cpu_logical_processors")),
            ("Physical memory usable by Windows", _show(info, "memory_usable_bytes", _exact)),
            ("Physical memory installed", installed),
        ]
        if info.physical_disks:
            table.extend(
                (f"Physical disk {number}", _describe_disk(disk))
                for number, disk in enumerate(info.physical_disks)
            )
        else:
            table.append(("Physical disks", _missing(info, "physical_disks")))
        table.extend(
            [
                ("System drive", _show(info, "system_drive")),
                ("System drive filesystem", _show(info, "system_drive_filesystem")),
                ("System drive size", _show(info, "system_drive_size_bytes", _exact)),
                ("System drive free", _show(info, "system_drive_free_bytes", _exact)),
                ("Page file size", pagefile),
                ("Page file path", _show(info, "pagefile_path", _code)),
                ("Sleep after, on AC power", _show(info, "sleep_ac_timeout_s", format_timeout)),
                (
                    "Hibernate after, on AC power",
                    _show(info, "hibernate_ac_timeout_s", format_timeout),
                ),
                ("WSL version", _show(info, "wsl_version")),
                ("Kernel version reported by wsl.exe", _show(info, "wsl_kernel_version")),
            ]
        )
        return table

    return ["## Windows host", "", *_table(("Item", "Value"), _area_rows(info, rows))]


def _md_wsl_limits(info: WslLimitsInfo) -> list[str]:
    def configured(render: Callable[[WslConfig], str | None]) -> str:
        if info.wslconfig is None:
            if info.wslconfig_exists is False:
                return "not set (no .wslconfig)"
            return _missing(info, "wslconfig")
        return render(info.wslconfig) or "not set"

    def rows() -> list[tuple[str, str]]:
        if info.wslconfig_exists is None:
            existence = _missing(info, "wslconfig_exists")
        else:
            existence = "exists" if info.wslconfig_exists else "does not exist"
        memory = _show(info, "effective_memory_bytes", _exact)
        if info.memory_fraction_of_host is not None and info.host_memory_bytes is not None:
            memory = (
                f"{memory}, {info.memory_fraction_of_host:.1%} of the "
                f"{_gib(info.host_memory_bytes)} usable by Windows"
            )
        processors = _show(info, "effective_processors")
        if info.effective_processors is not None and info.host_logical_processors is not None:
            processors = f"{processors} (host has {info.host_logical_processors})"
        return [
            (".wslconfig path", _show(info, "wslconfig_path", _code)),
            (".wslconfig", existence),
            ("Limits come from", _show(info, "limits_source")),
            (
                "Configured memory",
                configured(
                    lambda c: (
                        f"{c.memory} ({_exact(c.memory_bytes)})"
                        if c.memory and c.memory_bytes is not None
                        else c.memory
                    )
                ),
            ),
            (
                "Configured processors",
                configured(lambda c: str(c.processors) if c.processors is not None else None),
            ),
            (
                "Configured swap",
                configured(
                    lambda c: (
                        f"{c.swap} ({_exact(c.swap_bytes)})"
                        if c.swap and c.swap_bytes is not None
                        else c.swap
                    )
                ),
            ),
            ("Memory seen in the VM", memory),
            ("Processors seen in the VM", processors),
            ("Swap seen in the VM", _show(info, "effective_swap_bytes", _exact)),
        ]

    return ["## WSL resource limits", "", *_table(("Item", "Value"), _area_rows(info, rows))]


def _md_disks(info: DisksInfo) -> list[str]:
    def size(value: int) -> str:
        return format_bytes(value, 1)

    headers = ("Item", "Repository root", "Docker data root")
    if not info.available:
        text = f"unavailable: {info.reason or 'no reason recorded'}"
        return ["## Disks", "", *_table(headers, [("All values", text, text)])]
    columns = (info.repository, info.docker_data_root)
    rows = [
        (label, *(_show(usage, name, render) for usage in columns))
        for label, name, render in (
            ("Path", "path", _code),
            ("Measured in", "measured_in", str),
            ("Device", "device", _code),
            ("Filesystem type", "filesystem_type", str),
            ("Size", "size_bytes", size),
            ("Used", "used_bytes", size),
            ("Free for non-root users", "free_bytes", size),
            ("Mount point", "mount_point", _code),
            ("Windows file backing it", "host_file", _code),
            ("Current size of that file", "host_file_bytes", size),
            ("Windows drive holding it", "host_drive", str),
            ("Free on that Windows drive", "host_drive_free_bytes", size),
        )
    ]
    return ["## Disks", "", *_table(headers, rows)]


def _md_gpu(info: GpuInfo) -> list[str]:
    def rows() -> list[tuple[str, str]]:
        table: list[tuple[str, str]] = []
        for device in info.gpus:
            label = f"GPU {device.index if device.index is not None else '?'}"
            table.extend(
                [
                    (f"{label} name", _show(device, "name")),
                    (f"{label} driver version", _show(device, "driver_version")),
                    (
                        f"{label} VRAM total",
                        _show(
                            device, "memory_total_mib", lambda v: f"{v} MiB ({v / 1024:.2f} GiB)"
                        ),
                    ),
                    (f"{label} VRAM used", _show(device, "memory_used_mib", lambda v: f"{v} MiB")),
                    (
                        f"{label} temperature",
                        _show(device, "temperature_c", lambda v: f"{v:g} \N{DEGREE SIGN}C"),
                    ),
                    (
                        f"{label} utilisation",
                        _show(device, "utilization_percent", lambda v: f"{v:g} %"),
                    ),
                ]
            )
        table.extend(
            [
                ("nvidia-smi version", _show(info, "nvidia_smi_version")),
                ("NVML version", _show(info, "nvml_version")),
                ("CUDA version reported by nvidia-smi", _show(info, "cuda_version")),
            ]
        )
        return table

    return ["## GPU", "", *_table(("Item", "Value"), _area_rows(info, rows))]


def _md_docker(info: DockerInfo) -> list[str]:
    def rows() -> list[tuple[str, str]]:
        containers = _show(info, "containers")
        if None not in (
            info.containers,
            info.containers_running,
            info.containers_paused,
            info.containers_stopped,
        ):
            containers = (
                f"{info.containers} ({info.containers_running} running, "
                f"{info.containers_paused} paused, {info.containers_stopped} stopped)"
            )
        return [
            ("Client version", _show(info, "client_version")),
            ("Server version", _show(info, "server_version")),
            ("Platform", _show(info, "platform_name")),
            ("Operating system", _show(info, "operating_system")),
            ("Kernel", _show(info, "kernel_version", _code)),
            ("Architecture", _show(info, "architecture", _code)),
            ("CPUs", _show(info, "cpus")),
            ("Memory", _show(info, "memory_bytes", _exact)),
            ("Storage driver", _show(info, "storage_driver")),
            ("Runtimes", _show(info, "runtimes", ", ".join)),
            ("Default runtime", _show(info, "default_runtime")),
            ("Cgroup version", _show(info, "cgroup_version")),
            ("Data root", _show(info, "root_dir", _code)),
            ("Compose version", _show(info, "compose_version")),
            ("buildx version", _show(info, "buildx_version")),
            ("Images", _show(info, "images")),
            ("Containers", containers),
        ]

    return ["## Docker", "", *_table(("Item", "Value"), _area_rows(info, rows))]


def _md_tools(info: ToolsInfo) -> list[str]:
    def rows() -> list[tuple[str, str]]:
        return [
            ("Python", _show(info, "python")),
            ("Python executable", _show(info, "python_executable", _code)),
            ("uv", _show(info, "uv")),
            ("Harbor", _show(info, "harbor")),
            ("git", _show(info, "git")),
        ]

    return ["## Tools", "", *_table(("Tool", "Version"), _area_rows(info, rows))]


def _md_io_test(info: IoTestResult | None) -> list[str]:
    lines = ["## I/O test", ""]
    if info is None:
        lines.extend(["Not run. Pass `--io-test` to measure sequential write and read speed.", ""])
        return lines

    def rows() -> list[tuple[str, str]]:
        read = _show(info, "read_mb_per_s", lambda v: f"{v:g} MB/s")
        if info.read_mb_per_s is not None and not info.page_cache_dropped:
            read = f"{read} (served from the page cache, so not a disk figure)"
        return [
            ("Directory", _show(info, "directory", _code)),
            ("File size", _show(info, "size_bytes", _exact)),
            ("Write, including fsync", _show(info, "write_mb_per_s", lambda v: f"{v:g} MB/s")),
            ("Write time", _show(info, "write_seconds", lambda v: f"{v:g} s")),
            ("Read", read),
            ("Read time", _show(info, "read_seconds", lambda v: f"{v:g} s")),
            ("Page cache dropped before the read", _show(info, "page_cache_dropped", _yes_no)),
        ]

    lines.extend(_table(("Item", "Value"), _area_rows(info, rows)))
    lines.extend(["1 MB/s is 10^6 bytes per second.", ""])
    return lines


def _md_sources() -> list[str]:
    rows = [
        (
            "Linux view",
            "uname, /etc/os-release, /proc/cpuinfo, /proc/meminfo; the WSL distribution name "
            "from the WSL_DISTRO_NAME variable, or from wslpath when it is not set",
        ),
        (
            "Windows host",
            "powershell.exe through WSL interop: Win32_OperatingSystem, Win32_ComputerSystem, "
            "Win32_Processor, Win32_PhysicalMemory, MSFT_PhysicalDisk, Win32_LogicalDisk, "
            "Win32_PageFileUsage, the Windows NT CurrentVersion registry key and "
            "powercfg /query; wsl.exe --version",
        ),
        (
            "WSL resource limits",
            "%USERPROFILE%\\.wslconfig read through powershell.exe (never written); "
            "VM figures from the Linux view, host figures from the Windows host view",
        ),
        (
            "Disks",
            "df -PTk for the repository; for Docker Desktop, df -PTk inside the "
            f"{DOCKER_DESKTOP_DISTRIBUTION} WSL distribution; virtual disk files from the "
            "Lxss registry key and the Docker Desktop data folder, and drive free space "
            "from Win32_LogicalDisk, through powershell.exe",
        ),
        ("GPU", "nvidia-smi --query-gpu and nvidia-smi --version"),
        ("Docker", "docker info and docker version in JSON format"),
        ("Tools", "the running interpreter; uv, harbor and git with --version"),
    ]
    return [
        "## How each area is read",
        "",
        "These sources are only read, and every command runs with a timeout. The optional "
        "I/O test is the one step that writes: a temporary file in the repository's `.scratch` "
        "directory, unlinked as soon as it is created so that nothing can stay behind. To "
        "refresh this record, run `scripts/diagnose.sh --markdown docs/HARDWARE.md` from the "
        "repository root.",
        "",
        *_table(("Area", "Source"), rows),
    ]


def _render_markdown(report: HardwareReport) -> str:
    stamp = report.generated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# Hardware and software environment",
        "",
        f"Generated {stamp} by `python -m cascadebench.hardware` in "
        f"{report.collection_seconds:.1f} s, for the repository at "
        f"`{report.repository_root}`.",
        "",
        "Sizes are binary: 1 GiB is 2^30 bytes and 1 MiB is 2^20 bytes. A value shown as "
        "`unavailable` could not be read, and the reason follows it; no value is guessed. "
        "Free memory, free disk space, GPU memory in use, temperature and utilisation, and "
        "image and container counts are a snapshot taken at the time above.",
        "",
        *_md_findings(report),
        *_md_expected(report),
        *_md_linux(report.linux),
        *_md_windows(report.windows),
        *_md_wsl_limits(report.wsl_limits),
        *_md_disks(report.disks),
        *_md_gpu(report.gpu),
        *_md_docker(report.docker),
        *_md_tools(report.tools),
        *_md_io_test(report.io_test),
        *_md_sources(),
    ]
    return "\n".join(lines).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _source_checkout(module_file: str | Path) -> Path | None:
    """The repository ``module_file`` belongs to, when it sits in a source checkout.

    That is the ``src/<package>/`` layout under a directory with a
    ``pyproject.toml``. A copy installed into ``site-packages`` has neither.
    """
    package = Path(module_file).resolve().parent
    checkout = package.parent.parent
    if package.parent.name == "src" and (checkout / "pyproject.toml").is_file():
        return checkout
    return None


def find_repo_root(
    start: Path, environ: Mapping[str, str], *, module_file: str | Path | None = __file__
) -> Path | None:
    """Repository root, or ``None`` when nothing identifies one.

    In order: ``$CASCADEBENCH_ROOT``; the source checkout this module runs from,
    which is the repository whatever the current directory happens to be; and,
    for an installed copy, the nearest parent of ``start`` with a
    ``pyproject.toml``. ``start`` itself is never assumed to be a repository:
    the report names its repository and the I/O test writes inside it.
    """
    configured = environ.get("CASCADEBENCH_ROOT")
    if configured:
        return Path(configured)
    checkout = _source_checkout(module_file) if module_file else None
    if checkout is not None:
        return checkout
    for candidate in (start, *start.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return None


def _number(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} is not a number") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"{text} is not a finite number")
    return value


def _non_negative(text: str) -> float:
    value = _number(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"{text} is negative")
    return value


def _positive(text: str) -> float:
    value = _number(text)
    if value <= 0:
        raise argparse.ArgumentTypeError(f"{text} is not positive")
    return value


def _fraction(text: str) -> float:
    value = _number(text)
    if not 0 <= value < 1:
        raise argparse.ArgumentTypeError(f"{text} is not in the range [0, 1)")
    return value


def _size_gib(text: str) -> float:
    """A size in GiB that an ``ExpectedSpec`` accepts: from 0 to ``MAX_SPEC_GIB``."""
    value = _non_negative(text)
    if value > MAX_SPEC_GIB:
        raise argparse.ArgumentTypeError(f"{text} is above the limit of 2**30 GiB")
    return value


def _trial_size_gib(text: str) -> float:
    """A per-trial memory limit in GiB: at least one byte, at most ``MAX_SPEC_GIB``."""
    value = _positive(text)
    if value < MIN_PER_TRIAL_GIB:
        raise argparse.ArgumentTypeError(f"{text} GiB is less than one byte")
    if value > MAX_SPEC_GIB:
        raise argparse.ArgumentTypeError(f"{text} is above the limit of 2**30 GiB")
    return value


def build_parser() -> argparse.ArgumentParser:
    """Argument parser of ``python -m cascadebench.hardware``."""
    defaults = ExpectedSpec()
    parser = argparse.ArgumentParser(
        prog="python -m cascadebench.hardware",
        description="Report the hardware and software this harness runs on and check it "
        "against the expected machine. Exits non-zero when any finding is 'fail'.",
    )
    parser.add_argument("--json", metavar="PATH", help="write the report as JSON to PATH")
    parser.add_argument("--markdown", metavar="PATH", help="write the report as Markdown to PATH")
    parser.add_argument(
        "--quiet", action="store_true", help="do not print the report to standard output"
    )
    parser.add_argument(
        "--io-test",
        action="store_true",
        help="also write and read back a 1 GiB temporary file with fsync under the "
        "repository's .scratch directory and report MB per second (off by default)",
    )
    parser.add_argument(
        "--repo-root",
        metavar="PATH",
        help="repository root, an existing directory (default: $CASCADEBENCH_ROOT, else the "
        "source checkout this module runs from, else the nearest parent directory with a "
        "pyproject.toml)",
    )
    parser.add_argument(
        "--timeout",
        type=_positive,
        default=DEFAULT_TIMEOUT_S,
        metavar="SECONDS",
        help="timeout for each command (default: %(default)g; Windows probes get three times this)",
    )
    expect = parser.add_argument_group("expected machine")
    expect.add_argument(
        "--expect-gpu",
        default=defaults.gpu_name_contains,
        metavar="TEXT",
        help="text the GPU name must contain; empty accepts any model (default: %(default)r)",
    )
    expect.add_argument(
        "--min-vram-gib",
        type=_size_gib,
        default=defaults.min_vram_gib,
        metavar="GIB",
        help="minimum GPU memory; 0 together with an empty --expect-gpu means no GPU is "
        "expected (default: %(default)g)",
    )
    expect.add_argument(
        "--min-host-ram-gib",
        type=_size_gib,
        default=defaults.min_host_ram_gib,
        metavar="GIB",
        help="minimum host RAM (default: %(default)g)",
    )
    expect.add_argument(
        "--expect-arch",
        default=defaults.architecture,
        metavar="ARCH",
        help="CPU architecture (default: %(default)s)",
    )
    expect.add_argument(
        "--expect-distribution",
        default=defaults.distribution_id,
        metavar="ID",
        help="ID of the Linux distribution in /etc/os-release; empty accepts any "
        "(default: %(default)r)",
    )
    expect.add_argument(
        "--no-require-wsl2", action="store_true", help="do not fail when this is not WSL 2"
    )
    expect.add_argument(
        "--no-require-docker",
        action="store_true",
        help="do not fail when the Docker daemon is unreachable",
    )
    expect.add_argument(
        "--expect-docker-platform",
        default=defaults.docker_platform_contains,
        metavar="TEXT",
        help="text the Docker platform or operating system name must contain; where WSL 2 "
        "is required the daemon must also run this system's kernel, as a WSL 2 backend "
        "does; empty accepts any (default: %(default)r)",
    )
    expect.add_argument(
        "--nominal-tolerance",
        type=_fraction,
        default=defaults.nominal_tolerance,
        metavar="FRACTION",
        help="how far below a nominal VRAM or RAM size still passes (default: %(default)g)",
    )
    capacity = parser.add_argument_group("concurrency bound")
    capacity.add_argument(
        "--memory-headroom-gib",
        type=_size_gib,
        default=defaults.memory_headroom_gib,
        metavar="GIB",
        help="memory kept free for the system and the harness (default: %(default)g)",
    )
    capacity.add_argument(
        "--per-trial-memory-gib",
        type=_trial_size_gib,
        default=defaults.per_trial_memory_gib,
        metavar="GIB",
        help="memory limit of one trial (default: %(default)g)",
    )
    return parser


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _print_report(stream: TextIO, text: str) -> None:
    """Write the report to ``stream``, which may not be able to encode all of it.

    The report holds a degree sign and whatever names the machine reports. On a
    stream limited to ASCII or another small character set, those characters are
    written as backslash escapes instead of ending the run with an encoding error.
    """
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(encoding, errors="backslashreplace").decode(encoding))


def _repo_root_argument(parser: argparse.ArgumentParser, given: str | None) -> Path:
    """The repository root to report on, or a usage error when there is none."""
    if given:
        root, origin = Path(given), " given by --repo-root"
    else:
        found = find_repo_root(Path.cwd(), os.environ)
        if found is None:
            parser.error(
                "no repository root was found: run this from the repository, set "
                "CASCADEBENCH_ROOT, or pass --repo-root"
            )
        configured = bool(os.environ.get("CASCADEBENCH_ROOT"))
        root, origin = found, " given by CASCADEBENCH_ROOT" if configured else ""
    root = root.resolve()
    if not root.is_dir():
        parser.error(f"the repository root{origin}, {root}, is not a directory")
    return root


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner = run_command,
    io_test_runner: Callable[[Path], IoTestResult] = run_io_test,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Entry point. Returns the process exit status: 1 if any finding is ``fail``."""
    parser = build_parser()
    args = parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    try:
        expected = ExpectedSpec(
            gpu_name_contains=args.expect_gpu,
            min_vram_gib=args.min_vram_gib,
            min_host_ram_gib=args.min_host_ram_gib,
            architecture=args.expect_arch,
            distribution_id=args.expect_distribution,
            require_wsl2=not args.no_require_wsl2,
            require_docker=not args.no_require_docker,
            docker_platform_contains=args.expect_docker_platform,
            nominal_tolerance=args.nominal_tolerance,
            memory_headroom_gib=args.memory_headroom_gib,
            per_trial_memory_gib=args.per_trial_memory_gib,
        )
    except ValidationError as exc:
        # The argument types above reject these first; this keeps a spec rule
        # they do not mirror from surfacing as a traceback.
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        parser.error(f"the expected machine is not valid: {problems}")
    root = _repo_root_argument(parser, args.repo_root)
    report = collect_report(
        runner=runner,
        repo_root=root,
        expected=expected,
        timeout=args.timeout,
        io_test=args.io_test,
        io_test_runner=io_test_runner,
    )
    markdown = report.to_markdown()
    try:
        if args.json:
            _write_text(Path(args.json), report.to_json())
        if args.markdown:
            _write_text(Path(args.markdown), markdown)
    except OSError as exc:
        print(f"error: could not write the report: {exc}", file=err)
        return 2
    if not args.quiet:
        _print_report(out, markdown)
    else:
        for finding in report.findings:
            if finding.status == "fail":
                print(f"FAIL {finding.check}: {finding.message}", file=err)
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
