"""Metric readers used by :class:`~cascadebench.profiling.sampler.ResourceSampler`.

A reader has a ``name`` (the ``source`` of its records), an ``interval_s``
(how often the sampler calls it) and a ``read()`` method that returns one
dictionary of numbers.  A reader whose values are rates over time also has a
``prime()`` method, which the sampler calls once before the first ``read()``.

Every reader takes its data source as an argument (a psutil-like module, a
command runner, a callable), so tests can inject fakes and no reader needs a
real machine to be exercised.

What the readers see on this workstation
----------------------------------------
Under WSL 2 every distribution, including Docker Desktop's ``docker-desktop``
distribution, runs inside one lightweight VM with one shared Linux kernel.
``/proc/stat``, ``/proc/meminfo`` and ``/proc/diskstats`` read from the Ubuntu
distribution are therefore the VM-wide figures, and they already include the
Docker daemon, BuildKit and every container.  :class:`HostReader` is the
"Docker Desktop VM view" for CPU, memory, swap and disk.
:class:`DockerInfoReader` adds what the Docker daemon itself reports (CPUs,
memory, running containers), which costs one ``docker info`` call.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol, runtime_checkable

import psutil

__all__ = [
    "CommandOutput",
    "CommandRunner",
    "DockerInfoReader",
    "DockerStatsReader",
    "GpuReader",
    "HostReader",
    "ProcessTreeReader",
    "Reader",
    "default_readers",
    "is_whole_disk",
    "parse_docker_size",
    "parse_percent",
    "run_command",
]


@runtime_checkable
class Reader(Protocol):
    """Anything the sampler can poll."""

    name: str
    interval_s: float

    def read(self) -> dict[str, Any]:
        """Return one sample as a mapping of metric name to number (or list of numbers)."""
        ...


# --------------------------------------------------------------------------- commands


@dataclass(frozen=True)
class CommandOutput:
    """Exit status and decoded output of one command."""

    returncode: int
    stdout: str
    stderr: str


#: ``runner(argv, timeout_s) -> CommandOutput``; raises ``FileNotFoundError`` if
#: the program does not exist and ``subprocess.TimeoutExpired`` on timeout.
CommandRunner = Callable[[Sequence[str], float], CommandOutput]


def run_command(argv: Sequence[str], timeout_s: float) -> CommandOutput:
    """Run a command with stdin closed and return its output."""
    completed = subprocess.run(
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
    )
    return CommandOutput(completed.returncode, completed.stdout, completed.stderr)


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


# --------------------------------------------------------------------------- parsing helpers

_SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]*)\s*$")
_SIZE_UNITS = {
    "": 1,
    "b": 1,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "tb": 1000**4,
}


def parse_docker_size(text: str) -> int | None:
    """Parse a size printed by ``docker stats`` into bytes.

    Docker prints memory with binary units (``1.5MiB``, ``31.07GiB``) and block
    and network I/O with decimal units (``12.3kB``, ``1.2MB``); both are
    understood.  Returns ``None`` for ``--`` or anything unparsable.
    """
    match = _SIZE_RE.match(text)
    if match is None:
        return None
    unit = match.group(2).lower()
    if unit not in _SIZE_UNITS:
        return None
    return round(float(match.group(1)) * _SIZE_UNITS[unit])


def parse_percent(text: str) -> float | None:
    """Parse ``"12.34%"`` into ``12.34``; ``None`` for ``--`` or anything unparsable."""
    cleaned = text.strip().rstrip("%").strip()
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


# --------------------------------------------------------------------------- host


def is_whole_disk(name: str) -> bool:
    """True for a whole block device (not a partition, loop or RAM device)."""
    if name.startswith(("loop", "ram", "zram")):
        return False
    return Path("/sys/block", name).exists()


def _fields(record: Any) -> dict[str, float]:
    if hasattr(record, "_asdict"):
        raw = record._asdict()
    elif isinstance(record, Mapping):
        raw = dict(record)
    else:
        raw = vars(record)
    return {key: float(value) for key, value in raw.items()}


def _cpu_total_idle(times: Any) -> tuple[float, float]:
    fields = _fields(times)
    # On Linux guest and guest_nice are already included in user and nice.
    total = math.fsum(v for k, v in fields.items() if k not in ("guest", "guest_nice"))
    idle = fields.get("idle", 0.0) + fields.get("iowait", 0.0)
    return total, idle


class HostReader:
    """CPU, load, memory, swap and disk throughput of the (VM-wide) Linux kernel.

    CPU percentages come from the difference of ``cpu_times`` between two
    reads: busy time is everything except ``idle`` and ``iowait``.  Disk
    throughput is the difference of the read and write byte counters of whole
    disks divided by the elapsed time.  ``mem_used_bytes`` is
    ``total - available`` (what is not available to new allocations), not
    psutil's narrower ``used``.
    """

    def __init__(
        self,
        interval_s: float = 1.0,
        *,
        name: str = "host",
        ps: ModuleType | Any = psutil,
        loadavg: Callable[[], tuple[float, float, float]] = os.getloadavg,
        disk_filter: Callable[[str], bool] = is_whole_disk,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        self.name = name
        self.interval_s = float(interval_s)
        self._ps = ps
        self._loadavg = loadavg
        self._disk_filter = disk_filter
        if clock is None:
            import time

            clock = time.monotonic
        self._clock = clock
        self._last_cpu: list[tuple[float, float]] | None = None
        self._last_disk: tuple[float, float, float, float, float] | None = None

    def _cpu_snapshot(self) -> list[tuple[float, float]]:
        return [_cpu_total_idle(core) for core in self._ps.cpu_times(percpu=True)]

    def _disk_snapshot(self) -> tuple[float, float, float, float, float]:
        counters = self._ps.disk_io_counters(perdisk=True) or {}
        read_bytes = write_bytes = read_count = write_count = 0.0
        for disk, record in counters.items():
            if not self._disk_filter(disk):
                continue
            fields = _fields(record)
            read_bytes += fields.get("read_bytes", 0.0)
            write_bytes += fields.get("write_bytes", 0.0)
            read_count += fields.get("read_count", 0.0)
            write_count += fields.get("write_count", 0.0)
        return (self._clock(), read_bytes, write_bytes, read_count, write_count)

    def prime(self) -> None:
        """Take the reference snapshot that the first ``read()`` is compared against."""
        self._last_cpu = self._cpu_snapshot()
        self._last_disk = self._disk_snapshot()

    def read(self) -> dict[str, Any]:
        cpu_now = self._cpu_snapshot()
        disk_now = self._disk_snapshot()
        sample: dict[str, Any] = {}
        if self._last_cpu is not None and len(self._last_cpu) == len(cpu_now):
            per_core: list[float] = []
            busy_sum = total_sum = 0.0
            for (total0, idle0), (total1, idle1) in zip(self._last_cpu, cpu_now, strict=True):
                d_total = max(total1 - total0, 0.0)
                d_idle = min(max(idle1 - idle0, 0.0), d_total)
                busy = d_total - d_idle
                busy_sum += busy
                total_sum += d_total
                per_core.append(round(100.0 * busy / d_total, 2) if d_total > 0 else 0.0)
            sample["cpu_percent"] = round(100.0 * busy_sum / total_sum, 2) if total_sum > 0 else 0.0
            sample["cpu_core_percent"] = per_core
            sample["cpu_core_percent_max"] = max(per_core) if per_core else 0.0
        else:
            sample["cpu_percent"] = None
        sample["cpu_count"] = len(cpu_now)
        load1, load5, load15 = self._loadavg()
        sample["load1"], sample["load5"], sample["load15"] = load1, load5, load15

        memory = _fields(self._ps.virtual_memory())
        total = int(memory.get("total", 0))
        available = int(memory.get("available", 0))
        sample["mem_total_bytes"] = total
        sample["mem_available_bytes"] = available
        sample["mem_used_bytes"] = total - available
        swap = _fields(self._ps.swap_memory())
        sample["swap_total_bytes"] = int(swap.get("total", 0))
        sample["swap_used_bytes"] = int(swap.get("used", 0))
        sample["swap_in_bytes_total"] = int(swap.get("sin", 0))
        sample["swap_out_bytes_total"] = int(swap.get("sout", 0))

        if self._last_disk is not None:
            elapsed = disk_now[0] - self._last_disk[0]
            if elapsed > 0:
                deltas = [
                    max(now - before, 0.0)
                    for now, before in zip(disk_now[1:], self._last_disk[1:], strict=True)
                ]
                sample["disk_read_bytes_per_s"] = round(deltas[0] / elapsed, 1)
                sample["disk_write_bytes_per_s"] = round(deltas[1] / elapsed, 1)
                sample["disk_read_iops"] = round(deltas[2] / elapsed, 2)
                sample["disk_write_iops"] = round(deltas[3] / elapsed, 2)
        self._last_cpu = cpu_now
        self._last_disk = disk_now
        return sample


class ProcessTreeReader:
    """Resident memory and process count of one process and all its descendants.

    ``pid`` is a process id or a callable returning one (or ``None`` while the
    process has not started yet).  Shared pages are counted once per process,
    so the sum is an upper bound on the memory the tree really uses.
    """

    def __init__(
        self,
        pid: int | Callable[[], int | None],
        interval_s: float = 1.0,
        *,
        name: str = "proctree",
        ps: ModuleType | Any = psutil,
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        self.name = name
        self.interval_s = float(interval_s)
        self._pid = pid if callable(pid) else (lambda: pid)
        self._ps = ps

    def read(self) -> dict[str, Any]:
        pid = self._pid()
        if pid is None:
            return {"processes": 0, "rss_bytes": 0}
        try:
            root = self._ps.Process(pid)
            processes = [root, *root.children(recursive=True)]
        except (self._ps.NoSuchProcess, self._ps.AccessDenied):
            return {"processes": 0, "rss_bytes": 0}
        rss = 0
        count = 0
        for process in processes:
            try:
                rss += int(process.memory_info().rss)
                count += 1
            except (self._ps.NoSuchProcess, self._ps.AccessDenied):
                continue
        return {"processes": count, "rss_bytes": rss}


# --------------------------------------------------------------------------- docker


class DockerStatsReader:
    """Running containers and their aggregate CPU and memory, from ``docker stats``.

    ``docker stats --no-stream`` samples every running container for about a
    second, so this reader belongs on a slower interval than the host reader.
    ``container_filter(name)`` selects "our" containers (for a sweep: those of
    the trials of the job being measured); the unfiltered totals are reported
    as ``*_all``.  CPU percentages are Docker's: 100 means one full CPU.
    """

    def __init__(
        self,
        interval_s: float = 5.0,
        *,
        name: str = "docker",
        container_filter: Callable[[str], bool] | None = None,
        runner: CommandRunner = run_command,
        timeout_s: float = 30.0,
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        self.name = name
        self.interval_s = float(interval_s)
        self._filter = container_filter
        self._runner = runner
        self._timeout_s = timeout_s

    def read(self) -> dict[str, Any]:
        output = self._runner(
            ["docker", "stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"],
            self._timeout_s,
        )
        if output.returncode != 0:
            raise RuntimeError(
                f"docker stats exited with {output.returncode}: {_first_line(output.stderr)}"
            )
        rows: list[dict[str, Any]] = []
        for line in output.stdout.splitlines():
            if line.strip():
                rows.append(json.loads(line))
        ours = [
            row for row in rows if self._filter is None or self._filter(str(row.get("Name", "")))
        ]

        def totals(selected: list[dict[str, Any]]) -> tuple[float, int, int]:
            cpu = math.fsum(parse_percent(str(row.get("CPUPerc", ""))) or 0.0 for row in selected)
            memory = 0
            pids = 0
            for row in selected:
                used = str(row.get("MemUsage", "")).split("/")[0]
                memory += parse_docker_size(used) or 0
                with contextlib.suppress(ValueError):
                    pids += int(str(row.get("PIDs", "0")).strip())
            return round(cpu, 2), memory, pids

        cpu_all, mem_all, _ = totals(rows)
        cpu_ours, mem_ours, pids_ours = totals(ours)
        return {
            "containers_all": len(rows),
            "cpu_percent_all": cpu_all,
            "mem_bytes_all": mem_all,
            "containers": len(ours),
            "cpu_percent": cpu_ours,
            "mem_bytes": mem_ours,
            "pids": pids_ours,
        }


class DockerInfoReader:
    """What the Docker daemon reports about its VM: CPUs, memory, containers, images."""

    def __init__(
        self,
        interval_s: float = 30.0,
        *,
        name: str = "docker_vm",
        runner: CommandRunner = run_command,
        timeout_s: float = 30.0,
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        self.name = name
        self.interval_s = float(interval_s)
        self._runner = runner
        self._timeout_s = timeout_s

    def read(self) -> dict[str, Any]:
        output = self._runner(["docker", "info", "--format", "{{json .}}"], self._timeout_s)
        if output.returncode != 0:
            raise RuntimeError(
                f"docker info exited with {output.returncode}: {_first_line(output.stderr)}"
            )
        info = json.loads(output.stdout)
        if not isinstance(info, dict):
            raise RuntimeError("docker info did not return a JSON object")

        def number(key: str) -> int | None:
            value = info.get(key)
            return (
                int(value)
                if isinstance(value, int | float) and not isinstance(value, bool)
                else None
            )

        return {
            "ncpu": number("NCPU"),
            "mem_total_bytes": number("MemTotal"),
            "containers_running": number("ContainersRunning"),
            "containers": number("Containers"),
            "images": number("Images"),
        }


# --------------------------------------------------------------------------- gpu


def _gpu_cell(text: str) -> float | None:
    cleaned = text.strip()
    try:
        value = float(cleaned)
    except ValueError:
        return None  # "[N/A]", "[Not Supported]"
    return value if math.isfinite(value) else None


class GpuReader:
    """GPU utilisation and memory from ``nvidia-smi`` (one list entry per GPU)."""

    def __init__(
        self,
        interval_s: float = 10.0,
        *,
        name: str = "gpu",
        runner: CommandRunner = run_command,
        timeout_s: float = 15.0,
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        self.name = name
        self.interval_s = float(interval_s)
        self._runner = runner
        self._timeout_s = timeout_s

    def read(self) -> dict[str, Any]:
        output = self._runner(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            self._timeout_s,
        )
        if output.returncode != 0:
            raise RuntimeError(
                f"nvidia-smi exited with {output.returncode}: {_first_line(output.stderr or output.stdout)}"
            )
        util: list[float | None] = []
        used: list[float | None] = []
        total: list[float | None] = []
        for line in output.stdout.splitlines():
            if not line.strip():
                continue
            cells = [cell.strip() for cell in line.split(",")]
            if len(cells) != 3:
                raise RuntimeError(f"unexpected nvidia-smi line: {line!r}")
            util.append(_gpu_cell(cells[0]))
            used.append(_gpu_cell(cells[1]))
            total.append(_gpu_cell(cells[2]))
        return {
            "gpus": len(util),
            "util_percent": util,
            "mem_used_mib": used,
            "mem_total_mib": total,
        }


# --------------------------------------------------------------------------- defaults


def default_readers(
    *,
    interval_s: float = 1.0,
    docker_interval_s: float | None = 5.0,
    docker_info_interval_s: float | None = 30.0,
    gpu_interval_s: float | None = 10.0,
    container_filter: Callable[[str], bool] | None = None,
    process_pid: int | Callable[[], int | None] | None = None,
    runner: CommandRunner = run_command,
) -> list[Reader]:
    """Build the standard set of readers; an interval of ``None`` or ``0`` disables one.

    * ``host`` every ``interval_s``;
    * ``proctree`` every ``interval_s`` when ``process_pid`` is given;
    * ``docker`` (``docker stats``) every ``docker_interval_s``;
    * ``docker_vm`` (``docker info``) every ``docker_info_interval_s``;
    * ``gpu`` (``nvidia-smi``) every ``gpu_interval_s``.
    """
    readers: list[Reader] = [HostReader(interval_s)]
    if process_pid is not None:
        readers.append(ProcessTreeReader(process_pid, interval_s))
    if docker_interval_s:
        readers.append(
            DockerStatsReader(docker_interval_s, container_filter=container_filter, runner=runner)
        )
    if docker_info_interval_s:
        readers.append(DockerInfoReader(docker_info_interval_s, runner=runner))
    if gpu_interval_s:
        readers.append(GpuReader(gpu_interval_s, runner=runner))
    return readers
