"""ResourceSampler with injected fake readers, and every reader with injected data sources."""

from __future__ import annotations

import json
import os
import time
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from cascadebench.profiling.readers import (
    CommandOutput,
    DockerInfoReader,
    DockerStatsReader,
    GpuReader,
    HostReader,
    ProcessTreeReader,
    default_readers,
    parse_docker_size,
    parse_percent,
)
from cascadebench.profiling.sampler import ResourceSampler

GIB = 1024**3
MIB = 1024**2


def _wait_for(predicate, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.005)


# --------------------------------------------------------------------------- sampler


def test_sampler_writes_jsonl_and_summarizes(tmp_path: Path, const_reader) -> None:
    reader = const_reader("fake", 0.01, {"value": 5.0, "count": 2})
    path = tmp_path / "nested" / "samples.jsonl"
    with ResourceSampler(path, readers=[reader]) as sampler:
        sampler.mark("job_start", level=4)
        _wait_for(lambda: reader.calls >= 3)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    sources = [line["source"] for line in lines]
    assert sources[0] == "sampler" and lines[0]["event"] == "start"
    assert sources[-1] == "sampler" and lines[-1]["event"] == "stop"
    assert {"source": "mark", "label": "job_start", "level": 4}.items() <= next(
        line for line in lines if line["source"] == "mark"
    ).items()
    samples = [line for line in lines if line["source"] == "fake"]
    assert len(samples) >= 3
    assert all({"t_unix", "t_rel_s", "value", "count"} <= line.keys() for line in samples)
    assert [line["t_rel_s"] for line in samples] == sorted(line["t_rel_s"] for line in samples)
    summary = sampler.summary()
    assert set(summary) == {"fake.count", "fake.value"}
    assert summary["fake.value"].mean == 5.0
    assert summary["fake.value"].n == len(samples)
    assert len(sampler.samples("fake")) == len(samples)


def test_sampler_runs_readers_on_their_own_intervals(const_reader) -> None:
    fast = const_reader("fast", 0.01, {"x": 1})
    slow = const_reader("slow", 10.0, {"y": 2})
    with ResourceSampler(None, readers=[fast, slow]):
        _wait_for(lambda: fast.calls >= 5)
    # the slow reader was read once at start (it has no prime) and never again
    assert slow.calls == 1
    assert fast.calls >= 5


def test_sampler_disables_reader_after_consecutive_errors(const_reader) -> None:
    class Failing:
        name = "bad"
        interval_s = 0.01

        def read(self) -> dict[str, Any]:
            raise RuntimeError("boom")

    good = const_reader("good", 0.01, {"x": 1})
    sampler = ResourceSampler(None, readers=[Failing(), good], max_consecutive_errors=3)
    with sampler:
        _wait_for(lambda: "bad" in sampler.disabled)
        _wait_for(lambda: good.calls >= 2)
    assert sampler.disabled["bad"] == "3 consecutive errors"
    assert sampler.error_counts["bad"] == 3
    errors = [r for r in sampler.records if r.get("source") == "bad" and "error" in r]
    assert [r["error"] for r in errors] == ["RuntimeError: boom"] * 3
    assert "bad.x" not in sampler.summary()
    assert sampler.summary()["good.x"].mean == 1


def test_sampler_disables_missing_program_immediately() -> None:
    class Missing:
        name = "gpu"
        interval_s = 0.01

        def read(self) -> dict[str, Any]:
            raise FileNotFoundError("nvidia-smi")

    sampler = ResourceSampler(None, readers=[Missing()])
    with sampler:
        _wait_for(lambda: "gpu" in sampler.disabled)
    assert sampler.error_counts["gpu"] == 1
    assert sampler.disabled["gpu"].startswith("program not found")


def test_sampler_primes_rate_readers_and_takes_final_sample() -> None:
    class Primed:
        name = "rate"
        interval_s = 60.0

        def __init__(self) -> None:
            self.primed = 0
            self.reads = 0

        def prime(self) -> None:
            self.primed += 1

        def read(self) -> dict[str, Any]:
            self.reads += 1
            return {"n": self.reads}

    reader = Primed()
    with ResourceSampler(None, readers=[reader]) as sampler:
        pass
    # primed once; no read during the first (60 s) interval; one final read at stop
    assert (reader.primed, reader.reads) == (1, 1)
    assert [r["n"] for r in sampler.samples("rate")] == [1]


def test_sampler_lifecycle_errors(const_reader) -> None:
    with pytest.raises(ValueError, match="unique"):
        ResourceSampler(None, readers=[const_reader("a", 1, {}), const_reader("a", 1, {})])
    with pytest.raises(ValueError, match="non-positive"):
        ResourceSampler(None, readers=[const_reader("a", 0, {})])
    with pytest.raises(ValueError):
        ResourceSampler(None, interval_s=0, readers=[])
    sampler = ResourceSampler(None, readers=[const_reader("a", 1, {"x": 1})])
    sampler.stop()  # never started: harmless
    sampler.start()
    with pytest.raises(RuntimeError, match="only once"):
        sampler.start()
    sampler.stop()
    sampler.stop()  # twice: harmless


def test_sampler_in_memory_only_and_not_kept(tmp_path: Path, const_reader) -> None:
    reader = const_reader("a", 0.01, {"x": 1})
    path = tmp_path / "s.jsonl"
    with ResourceSampler(path, readers=[reader], keep_in_memory=False) as sampler:
        _wait_for(lambda: reader.calls >= 2)
    assert sampler.records == []
    assert sum(1 for line in path.read_text().splitlines() if '"source":"a"' in line) >= 2


# --------------------------------------------------------------------------- host reader

CpuTimes = namedtuple("CpuTimes", "user nice system idle iowait irq softirq steal guest guest_nice")


def _cpu(user: float, idle: float, iowait: float = 0.0, guest: float = 0.0) -> CpuTimes:
    return CpuTimes(user, 0.0, 0.0, idle, iowait, 0.0, 0.0, 0.0, guest, 0.0)


class FakePs:
    def __init__(self) -> None:
        self.cpu = iter(
            [
                [_cpu(100, 900), _cpu(0, 1000)],
                # core 0: +50 busy (guest 30 is part of user, not extra), +50 idle -> 50 %
                # core 1: +80 idle, +20 iowait -> 0 % (iowait is idle time)
                [_cpu(150, 950, guest=30), _cpu(0, 1080, iowait=20)],
            ]
        )
        self.disks = iter(
            [
                {
                    "sda": SimpleNamespace(
                        read_bytes=1000, write_bytes=0, read_count=10, write_count=0
                    ),
                    "sda1": SimpleNamespace(
                        read_bytes=0, write_bytes=0, read_count=0, write_count=0
                    ),
                    "loop0": SimpleNamespace(
                        read_bytes=0, write_bytes=0, read_count=0, write_count=0
                    ),
                },
                {
                    "sda": SimpleNamespace(
                        read_bytes=3000, write_bytes=4000, read_count=30, write_count=8
                    ),
                    "sda1": SimpleNamespace(
                        read_bytes=10**9, write_bytes=10**9, read_count=10**6, write_count=10**6
                    ),
                    "loop0": SimpleNamespace(
                        read_bytes=10**9, write_bytes=0, read_count=5, write_count=0
                    ),
                },
            ]
        )

    def cpu_times(self, percpu: bool) -> list[CpuTimes]:
        assert percpu
        return next(self.cpu)

    def disk_io_counters(self, perdisk: bool) -> dict[str, SimpleNamespace]:
        assert perdisk
        return next(self.disks)

    def virtual_memory(self) -> SimpleNamespace:
        return SimpleNamespace(total=32 * GIB, available=20 * GIB, used=9 * GIB, free=1 * GIB)

    def swap_memory(self) -> SimpleNamespace:
        return SimpleNamespace(
            total=8 * GIB, used=3 * MIB, free=8 * GIB - 3 * MIB, percent=0.0, sin=4096, sout=8192
        )


def test_host_reader_hand_computed() -> None:
    clock = iter([0.0, 2.0])
    reader = HostReader(
        1.0,
        ps=FakePs(),
        loadavg=lambda: (1.5, 1.0, 0.5),
        disk_filter=lambda name: name == "sda",
        clock=lambda: next(clock),
    )
    reader.prime()
    sample = reader.read()
    assert sample["cpu_core_percent"] == [50.0, 0.0]
    assert sample["cpu_percent"] == 25.0
    assert sample["cpu_core_percent_max"] == 50.0
    assert sample["cpu_count"] == 2
    assert (sample["load1"], sample["load5"], sample["load15"]) == (1.5, 1.0, 0.5)
    assert sample["mem_total_bytes"] == 32 * GIB
    assert sample["mem_available_bytes"] == 20 * GIB
    assert sample["mem_used_bytes"] == 12 * GIB  # total - available, not psutil's "used"
    assert (sample["swap_total_bytes"], sample["swap_used_bytes"]) == (8 * GIB, 3 * MIB)
    assert (sample["swap_in_bytes_total"], sample["swap_out_bytes_total"]) == (4096, 8192)
    # sda only, over 2 s: read 2000 B, write 4000 B, 20 reads, 8 writes
    assert sample["disk_read_bytes_per_s"] == 1000.0
    assert sample["disk_write_bytes_per_s"] == 2000.0
    assert sample["disk_read_iops"] == 10.0
    assert sample["disk_write_iops"] == 4.0


def test_host_reader_without_prime_has_no_rates() -> None:
    clock = iter([0.0])
    reader = HostReader(
        1.0, ps=FakePs(), loadavg=lambda: (0.0, 0.0, 0.0), clock=lambda: next(clock)
    )
    sample = reader.read()
    assert sample["cpu_percent"] is None
    assert "disk_read_bytes_per_s" not in sample


def test_host_reader_on_this_machine() -> None:
    reader = HostReader(0.1)
    reader.prime()
    time.sleep(0.05)
    sample = reader.read()
    assert 0.0 <= sample["cpu_percent"] <= 100.0
    assert sample["cpu_count"] == psutil.cpu_count()
    assert 0 < sample["mem_used_bytes"] < sample["mem_total_bytes"]


# --------------------------------------------------------------------------- docker, gpu, process tree


def _runner(stdout: str, returncode: int = 0, stderr: str = ""):
    calls: list[list[str]] = []

    def run(argv, timeout_s):
        calls.append(list(argv))
        return CommandOutput(returncode, stdout, stderr)

    run.calls = calls  # type: ignore[attr-defined]
    return run


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.5MiB", 1572864),
        ("31.07GiB", round(31.07 * GIB)),
        ("512KiB", 524288),
        ("12.3kB", 12300),
        ("1.2MB", 1200000),
        ("0B", 0),
        (" 7 ", 7),
        ("--", None),
        ("5XB", None),
        ("", None),
    ],
)
def test_parse_docker_size(text: str, expected: int | None) -> None:
    assert parse_docker_size(text) == expected


def test_parse_percent() -> None:
    assert parse_percent("12.34%") == 12.34
    assert parse_percent(" 0.00% ") == 0.0
    assert parse_percent("--") is None
    assert parse_percent("nan%") is None


DOCKER_STATS = "\n".join(
    json.dumps(row)
    for row in [
        {
            "CPUPerc": "99.50%",
            "MemUsage": "1.5MiB / 31.07GiB",
            "Name": "pf-cpu__abcdefg__env-main-1",
            "PIDs": "3",
        },
        {
            "CPUPerc": "0.20%",
            "MemUsage": "512MiB / 31.07GiB",
            "Name": "someone-else-1",
            "PIDs": "10",
        },
        {
            "CPUPerc": "--",
            "MemUsage": "-- / --",
            "Name": "pf-cpu__hijklmn__env-main-1",
            "PIDs": "--",
        },
    ]
)


def test_docker_stats_reader_filters_our_containers() -> None:
    runner = _runner(DOCKER_STATS + "\n")
    reader = DockerStatsReader(
        5.0, container_filter=lambda name: name.startswith("pf-cpu__"), runner=runner
    )
    sample = reader.read()
    assert sample == {
        "containers_all": 3,
        "cpu_percent_all": 99.7,
        "mem_bytes_all": 1572864 + 512 * MIB,
        "containers": 2,
        "cpu_percent": 99.5,
        "mem_bytes": 1572864,
        "pids": 3,
    }
    assert runner.calls[0][:3] == ["docker", "stats", "--no-stream"]


def test_docker_stats_reader_without_filter_and_without_containers() -> None:
    assert DockerStatsReader(runner=_runner(DOCKER_STATS)).read()["containers"] == 3
    empty = DockerStatsReader(runner=_runner("")).read()
    assert empty == {
        "containers_all": 0,
        "cpu_percent_all": 0.0,
        "mem_bytes_all": 0,
        "containers": 0,
        "cpu_percent": 0.0,
        "mem_bytes": 0,
        "pids": 0,
    }


def test_docker_readers_raise_on_failure() -> None:
    with pytest.raises(RuntimeError, match="docker stats exited with 1: Cannot connect"):
        DockerStatsReader(runner=_runner("", 1, "Cannot connect to the Docker daemon\n")).read()
    with pytest.raises(RuntimeError, match="docker info exited with 1"):
        DockerInfoReader(runner=_runner("", 1, "error")).read()


def test_docker_info_reader() -> None:
    info = {
        "NCPU": 24,
        "MemTotal": 33363726336,
        "ContainersRunning": 2,
        "Containers": 3,
        "Images": 8,
        "X": "y",
    }
    sample = DockerInfoReader(runner=_runner(json.dumps(info))).read()
    assert sample == {
        "ncpu": 24,
        "mem_total_bytes": 33363726336,
        "containers_running": 2,
        "containers": 3,
        "images": 8,
    }


def test_gpu_reader() -> None:
    sample = GpuReader(runner=_runner("37, 1952, 32607\n[N/A], 100, 200\n")).read()
    assert sample == {
        "gpus": 2,
        "util_percent": [37.0, None],
        "mem_used_mib": [1952.0, 100.0],
        "mem_total_mib": [32607.0, 200.0],
    }
    with pytest.raises(RuntimeError, match="unexpected nvidia-smi line"):
        GpuReader(runner=_runner("1, 2\n")).read()
    with pytest.raises(RuntimeError, match="nvidia-smi exited with 9"):
        GpuReader(runner=_runner("NVIDIA-SMI has failed", 9)).read()


def test_process_tree_reader_follows_this_process() -> None:
    sample = ProcessTreeReader(os.getpid()).read()
    assert sample["processes"] >= 1
    assert sample["rss_bytes"] > 10 * MIB
    assert ProcessTreeReader(lambda: None).read() == {"processes": 0, "rss_bytes": 0}


def test_process_tree_reader_vanished_process() -> None:
    class Gone:
        NoSuchProcess = psutil.NoSuchProcess
        AccessDenied = psutil.AccessDenied

        @staticmethod
        def Process(pid: int):  # mirrors psutil.Process
            raise psutil.NoSuchProcess(pid)

    assert ProcessTreeReader(12345, ps=Gone).read() == {"processes": 0, "rss_bytes": 0}


def test_default_readers() -> None:
    names = [
        r.name
        for r in default_readers(
            docker_interval_s=None, docker_info_interval_s=0, gpu_interval_s=None
        )
    ]
    assert names == ["host"]
    names = [r.name for r in default_readers(process_pid=1)]
    assert names == ["host", "proctree", "docker", "docker_vm", "gpu"]
    intervals = {
        r.name: r.interval_s
        for r in default_readers(interval_s=0.5, docker_interval_s=3, gpu_interval_s=7)
    }
    assert intervals == {"host": 0.5, "docker": 3.0, "docker_vm": 30.0, "gpu": 7.0}
