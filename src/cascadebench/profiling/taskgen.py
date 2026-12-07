"""Generate the synthetic load tasks in ``tasks/profiling/``.

These are profiling tasks, not benchmark tasks: each one puts a known,
deterministic load on one resource so that a concurrency sweep can see how
that resource behaves when many trials run at once.

``pf-cpu``
    The oracle runs a fixed amount of single-threaded integer work: ``N``
    steps of the linear congruential recurrence ``x <- (A*x + C) mod M`` in
    ``awk``.  ``N`` is ``cpu_seconds * cpu_iterations_per_second``; the rate is
    a calibration constant measured on this workstation (mawk on an idle
    core), so the nominal duration is approximate while the work is exact.
    Under CPU contention the same work takes longer, which is what the sweep
    should see.
``pf-mem``
    The oracle allocates ``mem_mb`` MiB in one ``perl`` process, writes every
    byte, writes a page-specific value into the first byte of every 4 KiB
    page, checksums the buffer, holds it for ``mem_hold_s`` seconds and
    checksums it again.
``pf-io``
    The oracle writes ``io_mb`` MiB as ``io_files`` files with ``dd
    conv=fsync`` (each file is flushed to stable storage before ``dd``
    exits), hashes them back and deletes them.

Each oracle writes its result to ``/app/result.txt``; a separate verifier
(a fresh container of the same image, with ``tests/`` uploaded only at
verification time) compares it byte for byte with the value this module
computed, and writes reward 1 or 0.  The do-nothing agent therefore scores 0.

Every task uses the smoke task's base image pinned by digest, installs
nothing and copies nothing into the image: the only file in each build
context is the Dockerfile (``docs/harbor/tasks.md`` section 4.3).

Run ``python -m cascadebench.profiling.taskgen --out tasks/profiling`` to
(re)generate and ``... --check`` to verify that the committed files are
exactly what the fixed parameters produce.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

__all__ = [
    "BASE_IMAGE",
    "TASK_NAMES",
    "ProfilingTaskParams",
    "check_tasks",
    "expected_results",
    "io_digest",
    "lcg_value",
    "main",
    "mem_checksum",
    "render_tasks",
    "write_tasks",
]

#: The smoke task's base image: ubuntu:24.04, multi-arch index digest resolved 2026-12-05.
BASE_IMAGE = "ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391"

TASK_NAMES: tuple[str, ...] = ("pf-cpu", "pf-mem", "pf-io")
PACKAGE_ORG = "cascadebench-profiling"
_EXECUTABLE = 0o755
_REGULAR = 0o644


@dataclass(frozen=True)
class ProfilingTaskParams:
    """The fixed parameters of the profiling task family.

    The defaults are the committed tasks; change them only together with a
    regeneration of ``tasks/profiling``.
    """

    version: str = "1.0.0"
    cpus: int = 1
    base_memory_mb: int = 512
    # pf-cpu
    cpu_seconds: float = 10.0
    #: Calibration: mawk 1.3.4 ran 200,000,000 steps in 5.42 s and 5.45 s (about
    #: 36.8 million per second) on an idle core of this workstation, 2026-12-05.
    cpu_iterations_per_second: int = 36_000_000
    lcg_a: int = 48271
    lcg_c: int = 12345
    lcg_m: int = 67108859
    lcg_seed: int = 20261205
    # pf-mem
    mem_mb: int = 1024
    mem_hold_s: int = 5
    mem_limit_headroom_mb: int = 512
    # pf-io
    io_mb: int = 1024
    io_files: int = 8
    io_pattern: str = "cascadebench-profiling-io"
    # timeouts (seconds)
    verifier_timeout_s: float = 120.0
    build_timeout_s: float = 600.0
    io_agent_timeout_s: float = 300.0

    def __post_init__(self) -> None:
        if self.cpu_seconds <= 0 or self.cpu_iterations_per_second <= 0:
            raise ValueError("cpu_seconds and cpu_iterations_per_second must be positive")
        if min(self.lcg_a, self.lcg_m) < 2 or self.lcg_c < 0 or not 0 <= self.lcg_seed < self.lcg_m:
            raise ValueError("invalid LCG constants")
        # awk computes in IEEE doubles: every intermediate value must be an exact integer.
        if self.lcg_a * (self.lcg_m - 1) + self.lcg_c >= 2**53:
            raise ValueError("LCG constants too large for exact double arithmetic")
        if self.mem_mb < 1 or self.mem_hold_s < 0 or self.mem_limit_headroom_mb < 64:
            raise ValueError("invalid memory parameters")
        if self.io_mb < 1 or self.io_files < 1 or (self.io_mb * 1024 * 1024) % self.io_files:
            raise ValueError("io_mb MiB must split evenly into io_files files")
        if not self.io_pattern or not all(ch.isalnum() or ch in "-_." for ch in self.io_pattern):
            raise ValueError("io_pattern may contain only letters, digits, '-', '_' and '.'")
        if self.cpus < 1 or self.base_memory_mb < 64:
            raise ValueError("invalid resource limits")

    @property
    def cpu_iterations(self) -> int:
        return round(self.cpu_seconds * self.cpu_iterations_per_second)

    @property
    def mem_bytes(self) -> int:
        return self.mem_mb * 1024 * 1024

    @property
    def io_bytes_per_file(self) -> int:
        return self.io_mb * 1024 * 1024 // self.io_files

    @property
    def cpu_agent_timeout_s(self) -> float:
        return float(max(120, math.ceil(10 * self.cpu_seconds)))

    @property
    def mem_agent_timeout_s(self) -> float:
        return float(120 + self.mem_hold_s)


# --------------------------------------------------------------------------- expected values


def lcg_value(a: int, c: int, m: int, x0: int, n: int) -> int:
    """``x_n`` of ``x_{k+1} = (a * x_k + c) mod m`` in O(log n) steps.

    The map ``x -> a*x + c`` is composed with itself by repeated squaring of
    the affine pair ``(a, c)``: applying ``(a1, c1)`` then ``(a2, c2)`` is
    ``(a2*a1, a2*c1 + c2)``.
    """
    if n < 0:
        raise ValueError("n must not be negative")
    result_a, result_c = 1, 0
    step_a, step_c = a % m, c % m
    while n:
        if n & 1:
            result_a, result_c = (step_a * result_a) % m, (step_a * result_c + step_c) % m
        step_a, step_c = (step_a * step_a) % m, (step_a * step_c + step_c) % m
        n >>= 1
    return (result_a * x0 + result_c) % m


def mem_checksum(mem_mb: int) -> int:
    """Sum of all bytes of the pf-mem buffer, modulo 2**32.

    Every byte is 1 except the first byte of each 4096-byte page ``i``, which
    is ``i mod 256``.
    """
    total = mem_mb * 1024 * 1024
    pages = total // 4096
    full, rest = divmod(pages, 256)
    page_bytes = full * (255 * 256 // 2) + rest * (rest - 1) // 2
    return (total - pages + page_bytes) % 2**32


def io_digest(params: ProfilingTaskParams) -> str:
    """SHA-256 of the pf-io files concatenated in name order.

    Each file is the output of ``yes <pattern>`` (the pattern and a newline,
    repeated) cut to ``io_bytes_per_file`` bytes.
    """
    line = (params.io_pattern + "\n").encode("ascii")
    size = params.io_bytes_per_file
    content = (line * (size // len(line) + 1))[:size]
    digest = hashlib.sha256()
    for _ in range(params.io_files):
        digest.update(content)
    return digest.hexdigest()


def expected_results(params: ProfilingTaskParams) -> dict[str, str]:
    """The exact content of ``/app/result.txt`` that each oracle must produce."""
    n = params.cpu_iterations
    value = lcg_value(params.lcg_a, params.lcg_c, params.lcg_m, params.lcg_seed, n)
    return {
        "pf-cpu": f"iterations={n}\nvalue={value}\n",
        "pf-mem": f"bytes={params.mem_bytes}\nchecksum={mem_checksum(params.mem_mb)}\n",
        "pf-io": f"bytes={params.io_mb * 1024 * 1024}\nfiles={params.io_files}\nsha256={io_digest(params)}\n",
    }


# --------------------------------------------------------------------------- file templates

_GITIGNORE = """\
# Harbor hashes a task's files into its content digest and consults this file
# when it does. Keep generated junk out of the digest.
.DS_Store
*.swp
*.swo
*~
__pycache__/
*.pyc
dist.tar.gz
"""

_DOCKERFILE = f"""\
# Image of a CascadeBench profiling task (generated by
# cascadebench.profiling.taskgen; do not edit by hand).
#
# The smoke task's base image, pinned by digest. Nothing is installed and
# nothing is copied in: the oracle solutions need only bash, coreutils, dd,
# awk (mawk) and perl (perl-base), which the base image already ships. This
# Dockerfile is the only file in the build context, so no per-task file can be
# served stale by BuildKit (docs/harbor/tasks.md, section 4.3).
FROM {BASE_IMAGE}

WORKDIR /app
"""

_TEST_SH = """\
#!/bin/bash
# Verifier for {name} (generated by cascadebench.profiling.taskgen; do not edit).
#
# Runs in the separate verifier container, a fresh instance of the task image.
# Harbor has re-created the agent's /app/result.txt there (it is listed under
# `artifacts` in task.toml) and has just uploaded this directory to /tests.
#
# Reward contract:
#   1  /app/result.txt is a regular file, byte-for-byte equal to the fixture
#   0  it is missing, not a regular file, or differs in any byte
# A missing fixture means the verifier itself is broken: no reward is written,
# so Harbor reports an error instead of a silent 0.
#
# PF_APP_DIR, PF_TESTS_DIR and PF_REWARD_FILE exist only so that the unit tests
# can run this script outside a container; Harbor never sets them.
set -u

app_dir="${{PF_APP_DIR:-/app}}"
tests_dir="${{PF_TESTS_DIR:-/tests}}"
reward_file="${{PF_REWARD_FILE:-/logs/verifier/reward.txt}}"
target="$app_dir/result.txt"
expected="$tests_dir/expected_result.txt"

if [ ! -f "$expected" ]; then
  echo "verifier error: fixture $expected is missing" >&2
  exit 2
fi

echo "expected:"
cat -- "$expected"

reward=0
if [ -L "$target" ]; then
  echo "FAIL: $target is a symbolic link, not a regular file"
elif [ ! -f "$target" ]; then
  echo "FAIL: $target does not exist or is not a regular file"
else
  echo "actual (first 512 bytes):"
  head -c 512 -- "$target"
  echo
  if cmp -s -- "$target" "$expected"; then
    echo "PASS: $target matches the expected result exactly"
    reward=1
  else
    echo "FAIL: $target differs from the expected result"
  fi
fi

echo "$reward" > "$reward_file"
echo "reward: $reward"
"""

_SOLVE_HEADER = """\
#!/bin/bash
# Oracle solution for {name} (generated by cascadebench.profiling.taskgen; do
# not edit). Harbor's oracle agent uploads solution/ to /solution and runs it.
#
# PF_APP_DIR exists only so that the unit tests can run this script outside a
# container; Harbor never sets it.
set -euo pipefail

app_dir="${{PF_APP_DIR:-/app}}"
"""


def _solve_cpu(p: ProfilingTaskParams) -> str:
    return (
        _SOLVE_HEADER.format(name="pf-cpu")
        + f"""
# A fixed amount of single-threaded integer work: {p.cpu_iterations} steps of
# x <- ({p.lcg_a} * x + {p.lcg_c}) mod {p.lcg_m}, starting at x = {p.lcg_seed}. Every
# intermediate value is an integer below 2^53, so awk's double arithmetic is
# exact and the result is deterministic. About {p.cpu_seconds:g} s on an idle core.
command -v awk > /dev/null || {{ echo "awk is missing from the image" >&2; exit 3; }}

start_ns=$(date +%s%N)
awk -v n={p.cpu_iterations} -v a={p.lcg_a} -v c={p.lcg_c} -v m={p.lcg_m} -v x={p.lcg_seed} \\
  'BEGIN {{ for (i = 0; i < n; i++) x = (a * x + c) % m; printf "iterations=%.0f\\nvalue=%.0f\\n", n, x }}' \\
  > "$app_dir/result.txt.partial"
mv -- "$app_dir/result.txt.partial" "$app_dir/result.txt"
end_ns=$(date +%s%N)
echo "pf-cpu: {p.cpu_iterations} steps in $(( (end_ns - start_ns) / 1000000 )) ms"
cat -- "$app_dir/result.txt"
"""
    )


def _solve_mem(p: ProfilingTaskParams) -> str:
    return (
        _SOLVE_HEADER.format(name="pf-mem")
        + f"""
# Allocate {p.mem_mb} MiB in one process and touch every byte: grow a string to the
# full size (zero-filled), turn every byte into 0x01 in place, then write
# (page index mod 256) into the first byte of every 4096-byte page. The byte
# sum modulo 2^32 is the checksum. The buffer is then held for {p.mem_hold_s} s so that
# concurrent trials overlap in memory, and checksummed again to prove it was
# still intact. Every step works in place: peak RSS is the buffer plus a few MiB.
command -v perl > /dev/null || {{ echo "perl is missing from the image" >&2; exit 3; }}

start_ns=$(date +%s%N)
perl -e '
use strict;
use warnings;
my ($mb, $hold) = @ARGV;
my $bytes = $mb * 1048576;
my $buf = "";
vec($buf, $bytes - 1, 8) = 0;
$buf =~ tr/\\0/\\001/;
for (my $p = 0; $p < $bytes; $p += 4096) {{ vec($buf, $p, 8) = ($p >> 12) & 255; }}
my $sum = unpack("%32C*", $buf);
sleep($hold);
my $again = unpack("%32C*", $buf);
die "checksum changed while holding the buffer\\n" if $again != $sum;
print "bytes=$bytes\\nchecksum=$sum\\n";
' {p.mem_mb} {p.mem_hold_s} > "$app_dir/result.txt.partial"
mv -- "$app_dir/result.txt.partial" "$app_dir/result.txt"
end_ns=$(date +%s%N)
echo "pf-mem: {p.mem_mb} MiB held {p.mem_hold_s} s, $(( (end_ns - start_ns) / 1000000 )) ms in total"
cat -- "$app_dir/result.txt"
"""
    )


def _solve_io(p: ProfilingTaskParams) -> str:
    return (
        _SOLVE_HEADER.format(name="pf-io")
        + f"""
# Write {p.io_mb} MiB as {p.io_files} files of {p.io_bytes_per_file} bytes, each the
# line "{p.io_pattern}" repeated. dd conv=fsync flushes every file to stable
# storage before dd exits. The files are then hashed back in name order and
# deleted, so only the small result leaves the container.
work="$app_dir/pf-io-data"
rm -rf -- "$work"
mkdir -p -- "$work"

start_ns=$(date +%s%N)
for i in $(seq -w 1 {p.io_files}); do
  head -c {p.io_bytes_per_file} < <(yes "{p.io_pattern}") \\
    | dd of="$work/part-$i.bin" bs=1M iflag=fullblock conv=fsync status=none
done
written_ns=$(date +%s%N)
digest=$(cat -- "$work"/part-*.bin | sha256sum | cut -d" " -f1)
total=$(stat -c %s -- "$work"/part-*.bin | awk '{{ s += $1 }} END {{ printf "%.0f", s }}')
count=$(find "$work" -maxdepth 1 -name "part-*.bin" | wc -l)
printf "bytes=%s\\nfiles=%s\\nsha256=%s\\n" "$total" "$count" "$digest" > "$app_dir/result.txt.partial"
mv -- "$app_dir/result.txt.partial" "$app_dir/result.txt"
rm -rf -- "$work"
end_ns=$(date +%s%N)
echo "pf-io: wrote {p.io_mb} MiB with fsync in $(( (written_ns - start_ns) / 1000000 )) ms, $(( (end_ns - start_ns) / 1000000 )) ms in total"
cat -- "$app_dir/result.txt"
"""
    )


def _instruction(name: str, p: ProfilingTaskParams) -> str:
    if name == "pf-cpu":
        return f"""\
Compute a number and write it to `/app/result.txt`.

Start from x = {p.lcg_seed} and apply the step

    x <- ({p.lcg_a} * x + {p.lcg_c}) mod {p.lcg_m}

exactly {p.cpu_iterations} times. Then write the file `/app/result.txt` with exactly these two
lines, each ending in a newline (`\\n`) and nothing else:

    iterations={p.cpu_iterations}
    value=<x after the last step, in decimal>
"""
    if name == "pf-mem":
        return f"""\
Allocate and check a block of memory, then write a summary to `/app/result.txt`.

In a single process, allocate a buffer of {p.mem_bytes} bytes ({p.mem_mb} MiB) and keep all of it
in memory. Set every byte to 1. Then, for every offset `p` that is a multiple of 4096, set
the byte at `p` to `(p / 4096) mod 256`. Compute the sum of all bytes of the buffer modulo
2^32. Keep the buffer allocated for {p.mem_hold_s} seconds, then write `/app/result.txt` with
exactly these two lines, each ending in a newline:

    bytes={p.mem_bytes}
    checksum=<the sum, in decimal>
"""
    return f"""\
Write data to disk durably, then write a summary to `/app/result.txt`.

Create the directory `/app/pf-io-data` and write {p.io_files} files into it, named
`part-1.bin` to `part-{p.io_files}.bin`. Each file is exactly {p.io_bytes_per_file} bytes long and
consists of the line `{p.io_pattern}` followed by a newline, repeated, cut off at that length.
Flush each file to stable storage (fsync) after writing it. Then compute the SHA-256 of the
concatenation of all files in name order, write `/app/result.txt` with exactly these three
lines, each ending in a newline:

    bytes={p.io_mb * 1024 * 1024}
    files={p.io_files}
    sha256=<the digest, lower-case hexadecimal>

and finally delete `/app/pf-io-data`.
"""


def _task_toml(name: str, p: ProfilingTaskParams) -> str:
    kinds = {"pf-cpu": "cpu", "pf-mem": "memory", "pf-io": "disk"}
    descriptions = {
        "pf-cpu": f"Profiling load: about {p.cpu_seconds:g} s of single-threaded integer work ({p.cpu_iterations} LCG steps).",
        "pf-mem": f"Profiling load: allocate and touch {p.mem_mb} MiB, hold it {p.mem_hold_s} s.",
        "pf-io": f"Profiling load: write {p.io_mb} MiB in {p.io_files} files with fsync, read back, delete.",
    }
    agent_timeout = {
        "pf-cpu": p.cpu_agent_timeout_s,
        "pf-mem": p.mem_agent_timeout_s,
        "pf-io": p.io_agent_timeout_s,
    }[name]
    memory_mb = p.mem_mb + p.mem_limit_headroom_mb if name == "pf-mem" else p.base_memory_mb
    return f"""\
schema_version = "1.4"

# Generated by `python -m cascadebench.profiling.taskgen`; do not edit by hand.
# A synthetic load task for concurrency profiling (docs/PROFILING.md), not a
# benchmark task.

# The verifier runs in its own container and sees only what is listed here.
artifacts = ["/app/result.txt"]

[task]
name = "{PACKAGE_ORG}/{name}"
version = "{p.version}"
description = "{descriptions[name]}"
keywords = ["profiling", "synthetic", "{kinds[name]}"]

[metadata]
category = "profiling"
difficulty = "easy"
tags = ["profiling", "{kinds[name]}"]
load = "{kinds[name]}"

[agent]
# Wall-clock limit for the agent phase, far above the oracle's nominal time.
timeout_sec = {agent_timeout:.1f}

[verifier]
timeout_sec = {p.verifier_timeout_s:.1f}
# A fresh container runs tests/test.sh; tests/ is uploaded only at verification
# time, so the agent's container never holds the expected result.
environment_mode = "separate"

[environment]
build_timeout_sec = {p.build_timeout_s:.1f}
# Hard limits (cgroup cpu.max / memory.max) under Harbor's default policy.
cpus = {p.cpus}
memory_mb = {memory_mb}
# Not "no-network": this workstation's WSL2 kernel cannot enforce it and Harbor
# would abort the job (docs/harbor/tasks.md). The task never uses the network.
network_mode = "public"
"""


def _readme(name: str, p: ProfilingTaskParams) -> str:
    rows = {
        "pf-cpu": [
            (
                "Load",
                f"{p.cpu_iterations} steps of an integer recurrence in awk, 1 CPU, about {p.cpu_seconds:g} s idle",
            ),
            (
                "Limits",
                f"cpus = {p.cpus}, memory_mb = {p.base_memory_mb}, agent timeout {p.cpu_agent_timeout_s:g} s",
            ),
        ],
        "pf-mem": [
            ("Load", f"{p.mem_mb} MiB allocated and touched in perl, held {p.mem_hold_s} s"),
            (
                "Limits",
                f"cpus = {p.cpus}, memory_mb = {p.mem_mb + p.mem_limit_headroom_mb}, agent timeout {p.mem_agent_timeout_s:g} s",
            ),
        ],
        "pf-io": [
            (
                "Load",
                f"{p.io_mb} MiB written as {p.io_files} files with dd conv=fsync, hashed back, deleted",
            ),
            (
                "Limits",
                f"cpus = {p.cpus}, memory_mb = {p.base_memory_mb}, agent timeout {p.io_agent_timeout_s:g} s",
            ),
        ],
    }[name]
    table = "\n".join(f"| {key} | {value} |" for key, value in rows)
    return f"""\
# {PACKAGE_ORG}/{name}

A synthetic load task for concurrency profiling, generated by
`python -m cascadebench.profiling.taskgen`. Not a benchmark task.

| Aspect | Value |
| --- | --- |
{table}
| Oracle | writes `/app/result.txt`; expected reward **1** |
| Do-nothing agent (`nop`) | expected reward **0** |
| Check | `cmp` of `/app/result.txt` against `tests/expected_result.txt` (computed by the generator) |
| Base image | `{BASE_IMAGE}`, nothing installed, nothing copied in |
| Verifier | separate, fresh container of the same image; tests uploaded at verification time |

See `docs/PROFILING.md`.
"""


def _family_readme(p: ProfilingTaskParams) -> str:
    params = "\n".join(f"| `{key}` | `{value}` |" for key, value in asdict(p).items())
    return f"""\
# Profiling tasks

Synthetic load tasks for the concurrency sweep (`docs/PROFILING.md`). They are
not benchmark tasks. Everything in this directory is generated:

```bash
python -m cascadebench.profiling.taskgen --out tasks/profiling          # regenerate
python -m cascadebench.profiling.taskgen --out tasks/profiling --check  # verify
```

| Task | Load |
| --- | --- |
| `pf-cpu` | about {p.cpu_seconds:g} s of single-threaded integer work ({p.cpu_iterations} steps) |
| `pf-mem` | {p.mem_mb} MiB allocated, touched and held for {p.mem_hold_s} s |
| `pf-io` | {p.io_mb} MiB written in {p.io_files} files with fsync, read back, deleted |

Fixed parameters:

| Parameter | Value |
| --- | --- |
{params}
"""


def render_tasks(params: ProfilingTaskParams | None = None) -> dict[str, tuple[str, int]]:
    """Every generated file: relative path -> (content, mode)."""
    p = params or ProfilingTaskParams()
    expected = expected_results(p)
    solvers = {"pf-cpu": _solve_cpu, "pf-mem": _solve_mem, "pf-io": _solve_io}
    files: dict[str, tuple[str, int]] = {"README.md": (_family_readme(p), _REGULAR)}
    for name in TASK_NAMES:
        files[f"{name}/task.toml"] = (_task_toml(name, p), _REGULAR)
        files[f"{name}/instruction.md"] = (_instruction(name, p), _REGULAR)
        files[f"{name}/README.md"] = (_readme(name, p), _REGULAR)
        files[f"{name}/.gitignore"] = (_GITIGNORE, _REGULAR)
        files[f"{name}/environment/Dockerfile"] = (_DOCKERFILE, _REGULAR)
        files[f"{name}/solution/solve.sh"] = (solvers[name](p), _EXECUTABLE)
        files[f"{name}/tests/test.sh"] = (_TEST_SH.format(name=name), _EXECUTABLE)
        files[f"{name}/tests/expected_result.txt"] = (expected[name], _REGULAR)
    for path, (content, _) in files.items():
        if not content.isascii():
            raise ValueError(f"generated file {path} is not ASCII")
    return files


def write_tasks(out_dir: Path, params: ProfilingTaskParams | None = None) -> list[Path]:
    """Write the task family under ``out_dir`` and return the files written.

    Existing generated files are overwritten; nothing else is touched.
    """
    written: list[Path] = []
    for relative, (content, mode) in render_tasks(params).items():
        target = Path(out_dir) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="ascii", newline="\n") as handle:
            handle.write(content)
        target.chmod(mode)
        written.append(target)
    return written


def check_tasks(out_dir: Path, params: ProfilingTaskParams | None = None) -> list[str]:
    """Differences between ``out_dir`` and what :func:`write_tasks` would write (empty: identical).

    Reports missing files, files with other content or another executable
    bit, and unexpected files inside the task directories.
    """
    problems: list[str] = []
    expected = render_tasks(params)
    root = Path(out_dir)
    for relative, (content, mode) in expected.items():
        target = root / relative
        if not target.is_file():
            problems.append(f"missing: {relative}")
            continue
        if target.read_bytes() != content.encode("ascii"):
            problems.append(f"content differs: {relative}")
        if bool(target.stat().st_mode & 0o111) != bool(mode & 0o111):
            problems.append(f"executable bit differs: {relative}")
    for name in TASK_NAMES:
        task_dir = root / name
        if not task_dir.is_dir():
            continue
        for path in sorted(task_dir.rglob("*")):
            if path.is_file() and path.relative_to(root).as_posix() not in expected:
                problems.append(f"unexpected file: {path.relative_to(root).as_posix()}")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m cascadebench.profiling.taskgen",
        description="Generate (or check) the synthetic profiling tasks with their fixed parameters.",
    )
    parser.add_argument(
        "--out", type=Path, default=Path("tasks/profiling"), help="output directory"
    )
    parser.add_argument(
        "--check", action="store_true", help="verify instead of writing; exit 1 on any difference"
    )
    args = parser.parse_args(argv)
    if args.check:
        problems = check_tasks(args.out)
        for problem in problems:
            print(problem)
        print("tasks are up to date" if not problems else f"{len(problems)} difference(s)")
        return 1 if problems else 0
    for path in write_tasks(args.out):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
