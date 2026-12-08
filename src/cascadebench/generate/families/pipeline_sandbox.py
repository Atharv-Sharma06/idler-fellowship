# ruff: noqa: PTH100, PTH101, PTH102, PTH106, PTH108, PTH110, PTH112, PTH113, PTH114, PTH116, PTH118, PTH119, PTH120, PTH123, PTH208
# The pathlib rules do not apply here: this module is descriptor-relative, no-follow file handling.
"""Sandboxed behavioural scoring kit.  Standard library only; copy it next to the scorer.

Some corrections can only be scored by RUNNING the analysis script the agent edited, on hidden
inputs, and comparing its outputs with independently computed expected values (checking only the
visible output files would accept hard-coded outputs).  The scorer runs as root in the separate
verifier container, so the agent's code must be run as something that cannot reach the scorer.

``run_candidate`` runs one script as a dedicated unprivileged uid/gid in a fresh working
directory, under resource limits, with a scrubbed environment, no inherited descriptors, a new
session, bounded stdout/stderr files and a wall-clock timeout, and then removes every process,
file and IPC object the candidate left.  Everything it returns is untrusted DATA: bytes.

Failure policy (docs/SANDBOX.md):

* the CANDIDATE crashed, timed out, was killed, wrote too much or wrote nothing -> a
  ``CandidateResult`` with an ``outcome`` and a machine-readable ``reason``: a legitimate failed
  check (the scorer's metric is 0);
* the KIT or its environment is unfit (not root, ``/tests`` readable by the candidate uid, no
  writable working directory, survivors that cannot be killed, ...) -> a ``SandboxError``:
  a verifier error, never a pass and never a failed attempt.  Let it propagate so that the
  scorer exits without writing a reward.

Lines that end in ``# measure: <id>`` are single isolation measures.  The mutation tests remove
them one at a time to show that the matching attack test then fails.  Do not reflow them.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import grp
import itertools
import json
import math
import os
import pwd
import re
import resource
import select
import signal
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, NoReturn

try:  # no_new_privs, parent-death signal, subreaper and SysV IPC cleanup need libc
    import ctypes
except ImportError:  # pragma: no cover - the pinned image always has ctypes
    ctypes = None  # type: ignore[assignment]

KIT_VERSION: Final = "1.0.0"

#: A numeric uid/gid with no passwd entry (docs/SANDBOX.md section 4): no image change is needed.
DEFAULT_UID: Final = 62001
DEFAULT_GID: Final = 62001
DEFAULT_TIMEOUT_S: Final = 10.0
DEFAULT_MEMORY_MB: Final = 256
DEFAULT_MAX_OUTPUT_BYTES: Final = 1 << 20
DEFAULT_MAX_PROCESSES: Final = 8
DEFAULT_MAX_OPEN_FILES: Final = 64
DEFAULT_MAX_WORKDIR_BYTES: Final = 32 << 20
DEFAULT_MAX_WORKDIR_ENTRIES: Final = 1000
MAX_WORKDIR_DEPTH: Final = 40
MAX_INPUT_BYTES: Final = 16 << 20
MAX_INPUT_FILES: Final = 256
MAX_OUTPUT_FILES: Final = 64
MAX_SCRIPT_BYTES: Final = 1 << 20
MAX_ARGS: Final = 64
MAX_ARG_BYTES: Final = 4096
TEXT_LIMIT: Final = 4000
LISTING_LIMIT: Final = 64
SAFE_PATH: Final = "/usr/local/bin:/usr/bin:/bin"
#: World-writable directories the candidate can reach; its leftovers there are removed.
DEFAULT_SCRUB_DIRS: Final = ("/tmp", "/var/tmp", "/dev/shm", "/run/lock")
DEFAULT_HIDDEN_PATHS: Final = ("/tests",)
#: Harbor creates both ``/logs/verifier`` and ``/logs/artifacts`` as ``0777`` in the verifier container
#: (the second holds what the agent left in its convention directory), so an unsealed one is a
#: directory the candidate can write and that outlives its run.
DEFAULT_READONLY_PATHS: Final = ("/logs/verifier", "/logs/artifacts")
#: Default read-only paths that are skipped, not refused, when the container has none.
OPTIONAL_READONLY_PATHS: Final = ("/logs/artifacts",)
#: Entries below a read-only path that ``probe_paths`` tries to write (it never refuses for more).
READONLY_SCAN_LIMIT: Final = 20000
#: Python without ``site`` (no site-packages, sitecustomize, usercustomize or .pth), without the
#: user site, without the script directory on ``sys.path`` and without bytecode files.  ``-I``
#: would also ignore ``PYTHONHASHSEED``, which the kit sets, so the same isolation is built from
#: the individual flags plus an environment the kit fully controls.
PYTHON_FLAGS: Final = ("-S", "-s", "-P", "-B")
PYTHON_FLAGS_SCRIPT_IMPORTS: Final = ("-S", "-s", "-B")

COMPLETED: Final = "completed"
NONZERO_EXIT: Final = "nonzero_exit"
SIGNALED: Final = "signaled"
TIMEOUT: Final = "timeout"
MEMORY_LIMIT: Final = "memory_limit"
OUTPUT_LIMIT: Final = "output_limit"
WORKDIR_LIMIT: Final = "workdir_limit"
START_FAILED: Final = "start_failed"
OUTCOMES: Final = (
    COMPLETED,
    NONZERO_EXIT,
    SIGNALED,
    TIMEOUT,
    MEMORY_LIMIT,
    OUTPUT_LIMIT,
    WORKDIR_LIMIT,
    START_FAILED,
)

_COMPONENT: Final = re.compile(r"[A-Za-z0-9._+=,@-]{1,100}")
_CHILD_FAILED: Final = 127
_PR_SET_PDEATHSIG: Final = 1
_PR_SET_CHILD_SUBREAPER: Final = 36
_PR_SET_NO_NEW_PRIVS: Final = 38
_IPC_RMID: Final = 0


# ----------------------------------------------------------------------------- errors


class SandboxError(RuntimeError):
    """The kit or its environment is unfit.  A verifier error: never a pass, never a failed attempt."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class SandboxUnavailable(SandboxError):
    """The kit cannot isolate here (not root, cannot drop privileges, no working directory...)."""


class UnsafeEnvironment(SandboxError):
    """The environment would let the candidate reach the scorer (readable /tests, uid collision...)."""


class SandboxFault(SandboxError):
    """The kit itself failed while running (survivors, cleanup, an unexpected internal error)."""


class UnreadableFile(Exception):
    """``read_regular_file`` refused a path; ``code`` says why."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


# ----------------------------------------------------------------------------- pure helpers


def safe_text(data: bytes | bytearray | memoryview | str, *, limit: int = TEXT_LIMIT) -> str:
    """A single-line, printable-ASCII rendering of untrusted bytes, at most ``limit`` characters.  Never raises.

    Backslash, newline, carriage return, tab and every byte outside 0x20-0x7e become escapes, so
    the text cannot start a line of its own, forge a JSON object boundary, move a cursor or hide
    anything.  Rendering stops once ``limit`` characters are written and a count of the bytes
    left out follows.
    """
    raw = data.encode("utf-8", "backslashreplace") if isinstance(data, str) else bytes(data)
    parts: list[str] = []
    used = 0
    for position, byte in enumerate(raw):
        if byte == 0x5C:
            piece = "\\\\"
        elif 0x20 <= byte <= 0x7E:
            piece = chr(byte)
        elif byte == 0x0A:
            piece = "\\n"
        elif byte == 0x0D:
            piece = "\\r"
        elif byte == 0x09:
            piece = "\\t"
        else:
            piece = f"\\x{byte:02x}"
        if used + len(piece) > limit:
            parts.append(f"...[{len(raw) - position} more bytes]")
            break
        parts.append(piece)
        used += len(piece)
    return "".join(parts)


def validate_relative_path(name: str) -> tuple[str, ...]:
    """Split a staged or collected file name into safe components, or raise ``ValueError``."""
    if not isinstance(name, str) or not name or len(name) > 400 or "\x00" in name:
        raise ValueError(f"unsafe relative path: {safe_text(str(name), limit=80)}")
    parts = tuple(name.split("/"))
    if len(parts) > 8 or any(p in ("", ".", "..") or not _COMPONENT.fullmatch(p) for p in parts):
        raise ValueError(f"unsafe relative path: {safe_text(name, limit=80)}")
    return parts


def scrubbed_env(workdir: str) -> dict[str, str]:
    """The entire environment of the candidate.  Nothing is inherited from the scorer."""
    return {
        "PATH": SAFE_PATH,
        "HOME": workdir,
        "TMPDIR": workdir,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUTF8": "1",
    }


def python_argv(
    python: str, script: str, args: Sequence[str], *, allow_script_imports: bool = False
) -> list[str]:
    """The interpreter command line: isolation flags, the staged script, the caller's arguments."""
    flags = PYTHON_FLAGS_SCRIPT_IMPORTS if allow_script_imports else PYTHON_FLAGS
    return [python, *flags, script, *args]


def mode_allows(
    mode: int, owner: int, group: int, uid: int, gid: int, groups: Iterable[int], want: int
) -> bool:
    """Classic UNIX permission test for ``want`` (a mix of 4=read, 2=write, 1=execute).

    A cross-check for the unit tests and diagnostics only: the kit itself decides by trying the
    access as the candidate (``probe_paths``), which also sees ACLs and mount options.
    """
    if uid == 0:
        return True
    if uid == owner:
        bits = (mode >> 6) & 7
    elif gid == group or group in tuple(groups):
        bits = (mode >> 3) & 7
    else:
        bits = mode & 7
    return bits & want == want


def classify(
    *,
    exit_code: int | None,
    term_signal: int | None,
    supervisor_kill: str | None,
    stdout_size: int,
    stderr_size: int,
    max_output_bytes: int,
    stderr_tail: bytes = b"",
    oom_killed: bool = False,
    oversized_output: bool = False,
) -> tuple[str, str]:
    """(outcome, reason) of a finished candidate.  Pure.  See docs/SANDBOX.md section 6."""
    if supervisor_kill is not None:
        if supervisor_kill.startswith("wall"):
            return TIMEOUT, supervisor_kill
        if supervisor_kill.startswith("memory"):
            return MEMORY_LIMIT, supervisor_kill
        return WORKDIR_LIMIT, supervisor_kill
    if term_signal == signal.SIGXCPU:
        return TIMEOUT, "cpu_limit"
    if term_signal == signal.SIGXFSZ:
        return OUTPUT_LIMIT, "file_size_signal"
    if stdout_size > max_output_bytes:
        return OUTPUT_LIMIT, "stdout_bytes"
    if stderr_size > max_output_bytes:
        return OUTPUT_LIMIT, "stderr_bytes"
    if term_signal is not None:
        if term_signal == signal.SIGKILL and oom_killed:
            return MEMORY_LIMIT, "oom_kill"
        return SIGNALED, f"signal:{_signal_name(term_signal)}"
    if exit_code == 0:
        return COMPLETED, "exit:0"
    if exit_code and (oversized_output or b"File too large" in stderr_tail):
        return OUTPUT_LIMIT, "file_size_error"
    if exit_code is not None and b"MemoryError" in stderr_tail:
        return MEMORY_LIMIT, "memory_error"
    return NONZERO_EXIT, f"exit:{exit_code}"


def _signal_name(number: int) -> str:
    try:
        return signal.Signals(number).name
    except ValueError:
        return f"SIG{number}"


def parse_proc_status(text: str) -> dict[str, str]:
    """``/proc/<pid>/status`` as a mapping of field name to the raw value."""
    fields: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key] = value.strip()
    return fields


@dataclass(frozen=True)
class ProcInfo:
    """One process as ``/proc`` shows it."""

    pid: int
    ppid: int
    state: str
    uids: tuple[int, int, int, int]
    rss_kb: int
    name: str

    @property
    def zombie(self) -> bool:
        return self.state.startswith(("Z", "X"))

    def has_uid(self, uid: int) -> bool:
        return uid in self.uids


def read_proc(pid: int) -> ProcInfo | None:
    """One process, or ``None`` if it vanished or cannot be read."""
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8", errors="replace") as handle:
            fields = parse_proc_status(handle.read())
        uids = tuple(int(x) for x in fields["Uid"].split())
        rss = int(fields.get("VmRSS", "0 kB").split()[0])
        return ProcInfo(
            pid=pid,
            ppid=int(fields["PPid"]),
            state=fields["State"],
            uids=(uids[0], uids[1], uids[2], uids[3]),
            rss_kb=rss,
            name=fields.get("Name", ""),
        )
    except (OSError, KeyError, ValueError, IndexError):
        return None


def list_processes() -> list[ProcInfo]:
    """Every process visible in ``/proc`` (raises ``SandboxUnavailable`` without ``/proc``)."""
    try:
        names = os.listdir("/proc")
    except OSError as exc:
        raise SandboxUnavailable("proc_unavailable", f"cannot list /proc: {exc}") from exc
    found = (read_proc(int(n)) for n in names if n.isdigit())
    return [info for info in found if info is not None]


def processes_of_uid(uid: int, *, include_zombies: bool = False) -> list[ProcInfo]:
    """Processes holding ``uid`` as real, effective, saved or filesystem uid."""
    return [p for p in list_processes() if p.has_uid(uid) and (include_zombies or not p.zombie)]


def tree_pss_kb(processes: Iterable[ProcInfo]) -> int:
    """Proportional memory of the processes (resident, shared pages split), in kB."""
    total = 0
    for proc in processes:
        try:
            with open(f"/proc/{proc.pid}/smaps_rollup", encoding="ascii", errors="replace") as fh:
                for line in fh:
                    if line.startswith("Pss:"):
                        total += int(line.split()[1])
                        break
                else:
                    total += proc.rss_kb
        except (OSError, ValueError, IndexError):
            total += proc.rss_kb
    return total


def _oom_kill_count() -> int | None:
    """The container cgroup's OOM-kill counter (cgroup v2), or ``None`` if unreadable."""
    try:
        with open("/sys/fs/cgroup/memory.events", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("oom_kill "):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


# ----------------------------------------------------------------------------- files


def read_regular_file(
    path: str | os.PathLike[str], *, max_bytes: int, root: str | os.PathLike[str] | None = None
) -> bytes:
    """Read an untrusted file safely: a regular, unlinked, not-too-large file, or ``UnreadableFile``.

    The last component is never followed if it is a link, special files are never opened for
    blocking I/O, a hard-linked file is refused and the size bound is checked before and while
    reading.  With ``root`` (a directory that contains ``path``) no directory below ``root`` may
    be a link either, so ``workspace/sub -> /tests`` cannot lead the reader out of the artifact.
    """
    text = os.fspath(path)
    if root is None:
        directory, _, name = text.rpartition("/")
        if not name:
            raise UnreadableFile("not_regular", text)
        parts: tuple[str, ...] = (name,)
        top = directory or ("/" if text.startswith("/") else ".")
    else:
        top = os.fspath(root)
        prefix = top.rstrip("/") + "/"
        if not text.startswith(prefix) or not text[len(prefix) :]:
            raise UnreadableFile("outside_root", text)
        parts = tuple(text[len(prefix) :].split("/"))
        if any(p in ("", ".", "..") for p in parts):
            raise UnreadableFile("outside_root", text)
    try:
        top_fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError as exc:
        code = "missing" if exc.errno in (errno.ENOENT, errno.ENOTDIR) else "io_error"
        raise UnreadableFile(code, str(exc)) from exc
    try:
        return read_relative_file(top_fd, parts, max_bytes, owner=None)
    finally:
        os.close(top_fd)


_OPEN_FLAGS: Final = os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC
_DIR_FLAGS: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC


def _read_at(dir_fd: int, name: str, max_bytes: int, *, owner: int | None) -> bytes:
    flags = _OPEN_FLAGS | os.O_NOFOLLOW  # measure: no_follow
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            raise UnreadableFile("missing", name) from exc
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            raise UnreadableFile("symlink", name) from exc
        raise UnreadableFile(
            "not_regular" if exc.errno == errno.ENXIO else "io_error", str(exc)
        ) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise UnreadableFile("not_regular", name)
        if info.st_nlink != 1:
            raise UnreadableFile("hard_link", name)
        foreign = owner is not None and info.st_uid != owner  # measure: owner_check
        if foreign:
            raise UnreadableFile("foreign_owner", name)
        if info.st_size > max_bytes:
            raise UnreadableFile("too_large", name)
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            block = os.read(fd, min(remaining, 1 << 16))
            if not block:
                break
            chunks.append(block)
            remaining -= len(block)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise UnreadableFile("too_large", name)
        return data
    except OSError as exc:
        raise UnreadableFile("io_error", str(exc)) from exc
    finally:
        os.close(fd)


def _is_link(name: str, dir_fd: int) -> bool:
    try:
        return stat.S_ISLNK(os.lstat(name, dir_fd=dir_fd).st_mode)
    except OSError:
        return False


def read_relative_file(
    root_fd: int, parts: Sequence[str], max_bytes: int, *, owner: int | None
) -> bytes:
    """Read ``parts`` below the directory ``root_fd`` without following any link on the way."""
    current = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            dir_flags = _DIR_FLAGS | os.O_NOFOLLOW  # measure: no_follow_dirs
            try:
                nxt = os.open(part, dir_flags, dir_fd=current)
            except OSError as exc:
                if exc.errno == errno.ENOENT:
                    raise UnreadableFile("missing", "/".join(parts)) from exc
                if exc.errno in (errno.ELOOP, errno.EMLINK) or _is_link(part, current):
                    raise UnreadableFile("symlink", "/".join(parts)) from exc
                raise UnreadableFile("not_regular", "/".join(parts)) from exc
            os.close(current)
            current = nxt
        return _read_at(current, parts[-1], max_bytes, owner=owner)
    finally:
        os.close(current)


def remove_tree(path: str) -> int:
    """Delete a directory tree of any depth with one open descriptor, never following a link.

    Returns the number of entries removed.  Works for trees deeper than ``PATH_MAX`` and than
    Python's recursion limit, which is what a hostile candidate leaves behind.  Run as root it
    ignores the permission bits the candidate set.
    """
    removed = 0
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return 0
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    names: list[str] = []
    try:
        while True:
            with os.scandir(fd) as it:
                batch = [
                    (e.name, e.is_dir(follow_symlinks=False)) for e in itertools.islice(it, 256)
                ]
            descended = False
            for name, is_dir in batch:
                if is_dir:
                    child = os.open(name, dir_flags, dir_fd=fd)
                    os.close(fd)
                    fd = child
                    names.append(name)
                    descended = True
                    break
                os.unlink(name, dir_fd=fd)
                removed += 1
            if descended or batch:
                continue
            if not names:
                break
            parent = os.open("..", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = parent
            os.rmdir(names.pop(), dir_fd=fd)
            removed += 1
    finally:
        os.close(fd)
    os.rmdir(path)
    return removed + 1


@dataclass(frozen=True)
class TreeStats:
    entries: int
    bytes: int
    depth: int
    over: str | None


def _open_chain(top_fd: int, names: Sequence[str], flags: int) -> int | None:
    """Open the directory ``names`` below ``top_fd`` one component at a time without following a link; ``None`` if it is gone or a link."""
    current = os.dup(top_fd)
    try:
        for name in names:
            following = os.open(name, flags, dir_fd=current)
            os.close(current)
            current = following
        return current
    except OSError:
        os.close(current)
        return None


def scan_tree(path: str, *, max_entries: int, max_bytes: int, max_depth: int) -> TreeStats:
    """Count entries, allocated bytes and depth below ``path``.

    No link is ever followed, not even one the candidate swaps in for a directory while this
    runs (the poll is a root process: ``os.scandir(path)`` would walk into ``/tests`` or ``/``).
    """
    entries = total = deepest = 0
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC  # measure: scan_no_follow
    try:
        top = os.open(path, flags)
    except OSError:
        return TreeStats(0, 0, 0, None)
    stack: list[tuple[tuple[str, ...], int]] = [((), 0)]
    try:
        while stack:
            names, depth = stack.pop()
            deepest = max(deepest, depth)
            if depth > max_depth:
                return TreeStats(entries, total, deepest, "workdir_depth")
            fd = _open_chain(top, names, flags)
            if fd is None:
                continue
            try:
                with os.scandir(fd) as it:
                    for entry in it:
                        entries += 1
                        if entries > max_entries:
                            return TreeStats(entries, total, deepest, "workdir_entries")
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        total += info.st_blocks * 512
                        if total > max_bytes:
                            return TreeStats(entries, total, deepest, "workdir_bytes")
                        if stat.S_ISDIR(info.st_mode):
                            stack.append(((*names, entry.name), depth + 1))
            except OSError:
                continue
            finally:
                os.close(fd)
    finally:
        os.close(top)
    return TreeStats(entries, total, deepest, None)


def list_tree(path: str, *, limit: int = LISTING_LIMIT) -> tuple[str, ...]:
    """Relative names below ``path`` (bounded; links are not followed), for diagnostics."""
    found: list[str] = []
    stack: list[tuple[str, str]] = [(path, "")]
    while stack and len(found) < limit:
        current, prefix = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in sorted(it, key=lambda e: e.name):
                    found.append(prefix + entry.name)
                    if len(found) >= limit:
                        break
                    if entry.is_dir(follow_symlinks=False) and prefix.count("/") < 6:
                        stack.append((entry.path, prefix + entry.name + "/"))
        except OSError:
            continue
    return tuple(sorted(found))


# ----------------------------------------------------------------------------- privileges and libc


def _libc() -> Any:
    if ctypes is None:
        return None
    try:
        return ctypes.CDLL(None, use_errno=True)
    except OSError:  # pragma: no cover
        return None


_LIBC: Any = _libc()


def _prctl(option: int, arg2: int = 0) -> int:
    """prctl(option, arg2, 0, 0, 0); returns its result or raises ``OSError``."""
    if _LIBC is None:
        raise OSError(errno.ENOSYS, "ctypes/libc unavailable")
    result = _LIBC.prctl(
        ctypes.c_int(option),
        ctypes.c_ulong(arg2),
        ctypes.c_ulong(0),
        ctypes.c_ulong(0),
        ctypes.c_ulong(0),
    )
    if result < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return int(result)


def _drop_privileges(uid: int, gid: int) -> None:
    """Become ``uid``/``gid`` for good (real, effective and saved) and prove it.  Raises ``OSError``."""
    os.setgroups([])  # measure: drop_groups
    os.setresgid(gid, gid, gid)  # measure: drop_gid
    os.setresuid(uid, uid, uid)  # measure: drop_uid
    _verify_dropped(uid, gid)  # measure: verify_drop


def _verify_dropped(uid: int, gid: int) -> None:
    _verify_credentials((uid, uid, uid), (gid, gid, gid))


def _verify_credentials(uids: tuple[int, int, int], gids: tuple[int, int, int]) -> None:
    """The process holds exactly these (real, effective, saved) ids, no groups, no capabilities, and cannot regain root."""
    if os.getresuid() != uids or os.getresgid() != gids or os.getgroups():
        raise OSError(errno.EPERM, "credentials were not fully dropped")
    for regain, target in ((os.setuid, 0), (os.setgid, 0), (os.seteuid, 0), (os.setegid, 0)):
        try:
            regain(target)
        except OSError:
            continue
        raise OSError(errno.EPERM, "the dropped process can become root again")
    with open("/proc/self/status", encoding="ascii", errors="replace") as handle:
        fields = parse_proc_status(handle.read())
    if int(fields.get("CapEff", "1"), 16) or int(fields.get("CapPrm", "1"), 16):
        raise OSError(errno.EPERM, "the dropped process still holds capabilities")


def _wait_exit(pid: int) -> int:
    """Reap ``pid`` and return its raw wait status."""
    while True:
        try:
            return os.waitpid(pid, 0)[1]
        except InterruptedError:
            continue
        except ChildProcessError as exc:
            raise SandboxFault(
                "child_lost", "waitpid found no such child (is SIGCHLD ignored in the scorer?)"
            ) from exc


#: How long a helper child of the kit (it holds the candidate uid for a moment) may take.  Helpers
#: never legitimately need seconds; a stopped or hung one must not hang the scorer.
HELPER_TIMEOUT_S: Final = 15.0


def _kill_helper(pid: int) -> None:
    """SIGKILL helper ``pid`` as root (it ends even a stopped process) and reap it."""
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)
    _wait_exit(pid)


def _wait_helper(pid: int, timeout: float = HELPER_TIMEOUT_S) -> int:
    """Reap helper ``pid`` and return its raw wait status; kill it and raise ``SandboxFault`` after ``timeout``."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            done, status = os.waitpid(pid, os.WNOHANG)
        except InterruptedError:
            continue
        except ChildProcessError as exc:
            raise SandboxFault("child_lost", "waitpid found no such helper") from exc
        if done == pid:
            return status
        if time.monotonic() >= deadline:
            _kill_helper(pid)
            message = f"a helper process did not exit within {timeout:.0f} s"
            raise SandboxFault("helper_hung", message)
        time.sleep(0.001)


def _read_all(fd: int, deadline: float | None = None) -> bytes:
    chunks = []
    try:
        while True:
            if deadline is not None:
                ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
                if not ready:
                    raise SandboxFault("helper_hung", "a helper process sent nothing in time")
            block = os.read(fd, 65536)
            if not block:
                break
            chunks.append(block)
    finally:
        os.close(fd)
    return b"".join(chunks)


def _in_dropped_child(uid: int, gid: int, work: Any) -> bytes:
    """Run ``work()`` (returns bytes) in a forked child after dropping to the candidate uid."""
    read_end, write_end = os.pipe()
    pid = os.fork()
    if pid == 0:  # the child: never returns
        payload = b""
        try:
            os.close(read_end)
            _drop_privileges(uid, gid)
            payload = work()
        except BaseException as exc:
            payload = json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode()
        with contextlib.suppress(OSError):
            os.write(write_end, payload)
        os._exit(0)
    os.close(write_end)
    deadline = time.monotonic() + HELPER_TIMEOUT_S
    try:
        data = _read_all(read_end, deadline)
    except BaseException:
        _kill_helper(pid)
        raise
    _wait_helper(pid, max(1.0, deadline - time.monotonic()))
    return data


def probe_paths(
    uid: int,
    gid: int,
    *,
    hidden: Mapping[str, Sequence[str]],
    readonly: Sequence[str],
    executables: Sequence[str] = (),
) -> list[str]:
    """Try the accesses AS the candidate (in a forked child) and list every one that works.

    ``hidden`` maps a directory or file to sample files below it (read as root beforehand): the
    candidate must be unable to check-for-access, list, open or write any of them.  ``readonly``
    paths may be readable but must not be writable (create, replace or delete inside them).
    ``executables`` must be runnable by the candidate.  Findings are strings; none means safe.
    """

    def work() -> bytes:
        findings: list[str] = []
        for path, samples in hidden.items():
            findings.extend(_probe_hidden(path, samples))
        for path in readonly:
            if os.access(path, os.W_OK):
                findings.append(f"writable:{path}")
            findings.extend(_probe_readonly_tree(path))
        for path in executables:
            if not os.access(path, os.X_OK):
                findings.append(f"not-executable:{path}")
        return json.dumps(findings).encode()

    raw = _in_dropped_child(uid, gid, work)
    try:
        decoded = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        raise SandboxFault("probe_failed", "the access probe returned nothing readable") from exc
    if isinstance(decoded, dict):
        raise SandboxUnavailable("cannot_drop_privileges", str(decoded.get("error", "")))
    return [str(item) for item in decoded]


def _probe_readonly_tree(path: str, *, limit: int = READONLY_SCAN_LIMIT) -> list[str]:
    """Entries below the read-only directory ``path`` that the candidate could write (run as the candidate).

    A sealed directory is not enough: a reward file that exists, root-owned, with mode 0666 (a
    ``umask 0`` in a ``test.sh``, a copy that keeps permissive modes) is overwritten through it.
    Links are skipped (the kit never follows them).  The walk stops after ``limit`` entries, even
    inside one huge directory (the agent decides what its workspace holds): it never refuses for their number.
    """
    found: list[str] = []
    seen = 0
    stack = [path]
    while stack and seen < limit:
        current = stack.pop()
        try:
            iterator = os.scandir(current)
        except OSError:
            continue
        with iterator:
            for entry in iterator:
                seen += 1
                if seen >= limit:
                    break
                try:
                    is_link = entry.is_symlink()
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_link:
                    continue
                if os.access(entry.path, os.W_OK):
                    found.append(f"writable:{entry.path}")
                    if len(found) >= 12:
                        return found
                if is_dir:
                    stack.append(entry.path)
    return found


def _probe_hidden(path: str, samples: Sequence[str]) -> list[str]:
    found: list[str] = []
    try:
        isdir = stat.S_ISDIR(os.stat(path).st_mode)
    except OSError:
        isdir = False
    checks = [("read", os.R_OK), ("write", os.W_OK)]
    if isdir:
        checks.append(("search", os.X_OK))
    for label, want in checks:
        if os.access(path, want):
            found.append(f"{label}:{path}")
    if isdir:
        with contextlib.suppress(OSError):
            os.listdir(path)
            found.append(f"list:{path}")
    else:
        with contextlib.suppress(OSError), open(path, "rb") as handle:
            handle.read(1)
            found.append(f"open:{path}")
    for sample in samples:
        with contextlib.suppress(OSError), open(sample, "rb") as handle:
            handle.read(1)
            found.append(f"open:{sample}")
        with contextlib.suppress(OSError):
            os.close(os.open(sample, os.O_WRONLY))
            found.append(f"open-for-write:{sample}")
    return found


def _shadow_id(uid: int) -> int:
    """An id that is neither 0 nor ``uid`` and that no process holds: the sweeper's real and saved uid."""
    taken = {x for proc in list_processes() for x in proc.uids}
    for candidate in (uid + 1, uid - 1, uid + 2, uid - 2, uid + 3, uid - 3):
        if 0 < candidate < 2**31 and candidate != uid and candidate not in taken:
            return candidate
    raise SandboxFault("refusing_to_sweep", f"no unused uid next to {uid} for the sweeper")


def kill_all_of_uid(uid: int, gid: int) -> None:
    """SIGKILL every process of ``uid`` by sending ``kill(-1)`` from a process whose EFFECTIVE uid is that uid.

    The kernel lets a process signal the processes whose real or saved uid equals its real or
    effective uid, and nothing else, so the kit, the scorer and everything else owned by root are
    safe even if ``uid`` is mistaken for another account (uid 0 and the kit's own uid are
    refused).  The sweeper's REAL and SAVED uid is an unused "shadow" id, not ``uid``: a surviving
    candidate process (same uid) can therefore neither kill nor stop the sweeper, which a
    sweeper that was simply that uid could not prevent (a SIGSTOP storm from one setsid child
    kept it from ever signalling, and the scorer waited for it forever).  A fork that races the
    sweep is caught by the caller's retry loop.
    """
    if uid <= 0 or uid in (os.getuid(), os.geteuid()):
        raise SandboxFault("refusing_to_sweep", f"uid {uid} is not a dedicated candidate uid")
    shadow = _shadow_id(uid)
    pid = os.fork()
    if pid == 0:
        code = 3
        try:
            os.setgroups([])
            os.setresgid(shadow, gid, shadow)
            os.setresuid(shadow, uid, shadow)  # measure: sweeper_shadow
            ids, gids = (shadow, uid, shadow), (shadow, gid, shadow)
            _verify_credentials(ids, gids)  # measure: sweeper_verify
            if os.getresuid() != ids:  # never signal everything as root
                code = 2
            else:
                code = 0
                with contextlib.suppress(OSError):  # ESRCH: nothing of the uid is left
                    os.kill(-1, signal.SIGKILL)
        finally:
            os._exit(code)
    status = _wait_helper(pid)
    if os.WIFEXITED(status) and os.WEXITSTATUS(status) in (2, 3):
        raise SandboxFault("sweep_failed", "the sweeper could not take its credentials")


def _sysv_remove(uid: int, gid: int) -> int:
    """Remove SysV shared memory, semaphores and message queues created or owned by ``uid``.

    IPC_RMID needs the object's owner or CAP_SYS_ADMIN, which the container's root lacks, so the
    removal runs in a child that has become the candidate.
    """
    if _LIBC is None:
        return 0

    def work() -> bytes:
        removed = 0
        specs = (
            ("/proc/sysvipc/shm", 1, (7, 9), "shmctl", lambda f, i: f(i, _IPC_RMID, None)),
            ("/proc/sysvipc/sem", 1, (4, 6), "semctl", lambda f, i: f(i, 0, _IPC_RMID)),
            ("/proc/sysvipc/msg", 1, (7, 9), "msgctl", lambda f, i: f(i, _IPC_RMID, None)),
        )
        for table, id_column, owner_columns, symbol, call in specs:
            try:
                with open(table, encoding="ascii", errors="replace") as handle:
                    rows = [line.split() for line in handle.read().splitlines()[1:]]
            except OSError:
                continue
            function = getattr(_LIBC, symbol, None)
            if function is None:
                continue
            for row in rows:
                try:
                    owners = {int(row[c]) for c in owner_columns}
                    if uid in owners and call(function, int(row[id_column])) == 0:
                        removed += 1
                except (ValueError, IndexError):
                    continue
        return str(removed).encode()

    try:
        return int(_in_dropped_child(uid, gid, work))
    except ValueError:
        return 0


def audit_writable_dirs(uid: int, gid: int, *, limit: int = 500) -> list[str]:
    """Every directory the candidate can create files in, found by trying as the candidate.

    A diagnostic for image authors and the tests: it walks the file system (not ``/proc``,
    ``/sys`` or device nodes) in a forked, privilege-dropped child.
    """

    def work() -> bytes:
        found: list[str] = []
        skip = {"/proc", "/sys", "/dev"}
        for root, dirs, _files in os.walk("/", followlinks=False):
            dirs[:] = [d for d in dirs if os.path.join(root, d) not in skip]
            if os.access(root, os.W_OK | os.X_OK) and len(found) < limit:
                found.append(root)
        if os.access("/dev/shm", os.W_OK | os.X_OK):
            found.append("/dev/shm")
        return json.dumps(sorted(found)).encode()

    decoded = json.loads(_in_dropped_child(uid, gid, work).decode())
    if isinstance(decoded, dict):
        raise SandboxUnavailable("cannot_drop_privileges", str(decoded.get("error", "")))
    return [str(item) for item in decoded]


def harden_verifier_paths(
    hidden: Sequence[str] = DEFAULT_HIDDEN_PATHS,
    readonly: Sequence[str] = DEFAULT_READONLY_PATHS,
) -> None:
    """What the scorer's ``test.sh`` must do first, as root: close the hidden paths, seal the others.

    ``hidden`` trees become ``root:root`` with no group or other permission; ``readonly``
    directories become ``root:root`` 0755 (Harbor creates ``/logs/verifier`` as 0777, which would
    let the candidate write ``reward.json``, and Harbor prefers ``reward.json`` over
    ``reward.txt``).  ``Sandbox.run`` still re-checks every path by trying the access.
    """
    if os.geteuid() != 0:
        raise SandboxUnavailable("not_root", "only root can seal the verifier paths")
    for top in hidden:
        for root, dirs, files in os.walk(top, followlinks=False):
            for name in (*dirs, *files):
                full = os.path.join(root, name)
                if not os.path.islink(full):
                    os.chown(full, 0, 0)
                    os.chmod(full, os.stat(full).st_mode & 0o700)
        os.chown(top, 0, 0)
        os.chmod(top, 0o700 if os.path.isdir(top) else os.stat(top).st_mode & 0o700)
    for path in readonly:
        if path in OPTIONAL_READONLY_PATHS and not os.path.exists(path):
            continue
        os.chown(path, 0, 0)
        os.chmod(path, 0o755)


# ----------------------------------------------------------------------------- results


@dataclass(frozen=True)
class ResourceUsage:
    wall_s: float
    cpu_user_s: float
    cpu_system_s: float
    max_rss_kb: int
    peak_tree_pss_kb: int
    peak_workdir_bytes: int
    peak_workdir_entries: int

    def to_record(self) -> dict[str, float | int]:
        return {
            "wall_s": round(self.wall_s, 4),
            "cpu_user_s": round(self.cpu_user_s, 4),
            "cpu_system_s": round(self.cpu_system_s, 4),
            "max_rss_kb": self.max_rss_kb,
            "peak_tree_pss_kb": self.peak_tree_pss_kb,
            "peak_workdir_bytes": self.peak_workdir_bytes,
            "peak_workdir_entries": self.peak_workdir_entries,
        }


@dataclass(frozen=True)
class CandidateResult:
    """What one candidate run produced.  Every byte in it is untrusted data."""

    outcome: str
    reason: str
    exit_code: int | None
    term_signal: int | None
    started: bool
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool
    stderr_truncated: bool
    stdout_size: int
    stderr_size: int
    outputs: dict[str, bytes]
    output_problems: dict[str, str]
    workdir_listing: tuple[str, ...]
    usage: ResourceUsage
    isolation: dict[str, Any] = field(default_factory=dict)
    cleanup: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """The candidate exited 0 within every limit.  Says nothing about its outputs."""
        return self.outcome == COMPLETED

    @property
    def signal_name(self) -> str | None:
        return None if self.term_signal is None else _signal_name(self.term_signal)

    @property
    def stdout_text(self) -> str:
        return safe_text(self.stdout)

    @property
    def stderr_text(self) -> str:
        return safe_text(self.stderr)

    def to_record(self) -> dict[str, Any]:
        """A JSON-safe, bounded summary (no raw bytes) for the scorer's diagnostics."""
        return {
            "outcome": self.outcome,
            "reason": self.reason,
            "exit_code": self.exit_code,
            "signal": self.signal_name,
            "started": self.started,
            "stdout": self.stdout_text,
            "stderr": self.stderr_text,
            "stdout_truncated": self.stdout_truncated,
            "stderr_truncated": self.stderr_truncated,
            "output_sizes": {
                safe_text(k, limit=100): len(v) for k, v in sorted(self.outputs.items())
            },
            "output_problems": {
                safe_text(k, limit=100): v for k, v in sorted(self.output_problems.items())
            },
            "workdir_listing": [safe_text(n, limit=100) for n in self.workdir_listing],
            "usage": self.usage.to_record(),
        }


def _failed_to_start(reason: str) -> CandidateResult:
    return CandidateResult(
        outcome=START_FAILED,
        reason=reason,
        exit_code=None,
        term_signal=None,
        started=False,
        stdout=b"",
        stderr=b"",
        stdout_truncated=False,
        stderr_truncated=False,
        stdout_size=0,
        stderr_size=0,
        outputs={},
        output_problems={},
        workdir_listing=(),
        usage=ResourceUsage(0.0, 0.0, 0.0, 0, 0, 0, 0),
    )


@dataclass(frozen=True)
class _Plan:
    """Everything the forked child needs, resolved in the parent before the fork."""

    python: str
    argv: list[str]
    env: dict[str, str]
    workdir: str
    uid: int
    gid: int
    parent_pid: int
    stdin_fd: int
    stdout_fd: int
    stderr_fd: int
    error_fd: int
    cpu_s: int
    memory_bytes: int
    max_output_bytes: int
    max_processes: int
    max_open_files: int


@dataclass
class _Supervision:
    status: int
    rusage: Any
    kill: str | None
    wall_s: float
    peak_pss_kb: int = 0
    peak_workdir_bytes: int = 0
    peak_workdir_entries: int = 0


# ----------------------------------------------------------------------------- the child


def _best_effort(action: Any) -> None:
    with contextlib.suppress(OSError):
        action()


def _apply_rlimits(plan: _Plan) -> None:
    """Resource limits.  The hard limit equals the soft one, so the candidate cannot raise it."""
    setrlimit = resource.setrlimit
    setrlimit(resource.RLIMIT_CPU, (plan.cpu_s, plan.cpu_s + 1))  # measure: rlimit_cpu
    setrlimit(resource.RLIMIT_AS, (plan.memory_bytes, plan.memory_bytes))  # measure: rlimit_as
    fsize = plan.max_output_bytes + 1
    setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))  # measure: rlimit_fsize
    procs, files = plan.max_processes, plan.max_open_files
    setrlimit(resource.RLIMIT_NPROC, (procs, procs))  # measure: rlimit_nproc
    setrlimit(resource.RLIMIT_NOFILE, (files, files))  # measure: rlimit_nofile
    setrlimit(resource.RLIMIT_CORE, (0, 0))  # measure: rlimit_core
    setrlimit(resource.RLIMIT_MSGQUEUE, (0, 0))  # measure: rlimit_msgqueue
    setrlimit(resource.RLIMIT_MEMLOCK, (0, 0))  # measure: rlimit_memlock
    setrlimit(resource.RLIMIT_STACK, (8 << 20, 8 << 20))  # measure: rlimit_stack
    setrlimit(resource.RLIMIT_RTPRIO, (0, 0))  # measure: rlimit_rtprio


def _above_stdio(fd: int) -> int:
    """``fd`` itself if it is above 2, else a duplicate above 2 (a scorer may have closed stdio)."""
    if fd > 2:
        return fd
    moved = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)
    os.close(fd)
    return moved


def _close_inherited_fds(keep: Sequence[int]) -> None:
    try:
        fds = [int(n) for n in os.listdir("/proc/self/fd") if n.isdigit()]
    except OSError:
        fds = list(range(3, 4096))
    for fd in fds:
        if fd not in keep:
            with contextlib.suppress(OSError):
                os.close(fd)


def _reset_signals() -> None:
    """Every catchable signal back to its default: the scorer may ignore SIGPIPE, SIGXFSZ..."""
    for number in signal.valid_signals():
        with contextlib.suppress(OSError, ValueError, RuntimeError):
            signal.signal(number, signal.SIG_DFL)


def _child_setup(plan: _Plan, stage: list[str]) -> None:
    # Descriptors first: RLIMIT_NOFILE (applied below) must not meet the scorer's open descriptors.
    stage[0] = "descriptors"
    os.dup2(plan.stdin_fd, 0)
    os.dup2(plan.stdout_fd, 1)
    os.dup2(plan.stderr_fd, 2)
    _close_inherited_fds((0, 1, 2, plan.error_fd))  # measure: close_fds
    stage[0] = "signals"
    _reset_signals()  # measure: signal_reset
    signal.pthread_sigmask(signal.SIG_SETMASK, ())
    stage[0] = "session"
    os.setsid()  # measure: new_session
    stage[0] = "limits"
    _apply_rlimits(plan)
    os.chdir(plan.workdir)
    os.umask(0o077)
    # Advisory: the OOM killer prefers the candidate.  Without CAP_SYS_RESOURCE (the default in a
    # container) the candidate can write the value back, so the memory guard is the real defence.
    _best_effort(lambda: _write_proc("/proc/self/oom_score_adj", "1000"))  # measure: oom_adj
    _best_effort(lambda: os.nice(10))  # measure: nice
    stage[0] = "drop"
    _drop_privileges(plan.uid, plan.gid)
    stage[0] = "hardening"
    _prctl(_PR_SET_NO_NEW_PRIVS, 1)  # measure: no_new_privs
    _prctl(_PR_SET_PDEATHSIG, int(signal.SIGKILL))  # measure: pdeathsig
    if os.getppid() != plan.parent_pid:
        raise OSError(errno.ESRCH, "the scorer exited while the candidate was starting")
    stage[0] = "exec"
    os.execve(plan.python, plan.argv, plan.env)


def _write_proc(path: str, text: str) -> None:
    fd = os.open(path, os.O_WRONLY)
    try:
        os.write(fd, text.encode("ascii"))
    finally:
        os.close(fd)


def _child(plan: _Plan) -> NoReturn:
    """The forked child.  Reports any failure through the error pipe and never returns."""
    stage = ["start"]
    try:
        _child_setup(plan, stage)
    except BaseException as exc:
        with contextlib.suppress(BaseException):
            text = f"FAIL {stage[0]} {type(exc).__name__}: {exc}"
            os.write(plan.error_fd, text.encode("utf-8", "replace"))
    os._exit(_CHILD_FAILED)


# ----------------------------------------------------------------------------- checks of the kit


def _validate_arguments(
    args: Sequence[str],
    inputs: Mapping[str, bytes],
    outputs: Sequence[str],
    timeout_s: float,
    memory_mb: int,
    max_output_bytes: int,
    max_processes: int,
    max_open_files: int,
    max_workdir_bytes: int,
    max_workdir_entries: int,
) -> None:
    if isinstance(args, (str, bytes)) or len(args) > MAX_ARGS:
        raise ValueError("args must be a short sequence of strings")
    for arg in args:
        if (
            not isinstance(arg, str)
            or "\x00" in arg
            or len(arg.encode("utf-8", "replace")) > MAX_ARG_BYTES
        ):
            raise ValueError("each argument must be a string without NUL, at most 4096 bytes")
    if len(inputs) > MAX_INPUT_FILES:
        raise ValueError(f"at most {MAX_INPUT_FILES} staged files")
    total = 0
    for name, data in inputs.items():
        validate_relative_path(name)
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"staged input {name!r} must be bytes")
        total += len(data)
    if total > MAX_INPUT_BYTES:
        raise ValueError(f"staged inputs exceed {MAX_INPUT_BYTES} bytes")
    for name in inputs:
        parts = name.split("/")
        for i in range(1, len(parts)):
            if "/".join(parts[:i]) in inputs:
                raise ValueError(
                    f"staged input {name!r} sits below the file {'/'.join(parts[:i])!r}"
                )
    if len(outputs) > MAX_OUTPUT_FILES or len(set(outputs)) != len(outputs):
        raise ValueError("expected_outputs must be a short list of distinct paths")
    for name in outputs:
        validate_relative_path(name)
    if not (
        isinstance(timeout_s, (int, float)) and math.isfinite(timeout_s) and 0 < timeout_s <= 3600
    ):
        raise ValueError("timeout_s must be in (0, 3600]")
    bounds = (
        ("memory_mb", memory_mb, 32, 16384),
        ("max_output_bytes", max_output_bytes, 1, 256 << 20),
        ("max_processes", max_processes, 1, 256),
        ("max_open_files", max_open_files, 8, 4096),
        ("max_workdir_bytes", max_workdir_bytes, 1 << 12, 8 << 30),
        ("max_workdir_entries", max_workdir_entries, 1, 1_000_000),
    )
    for label, value, low, high in bounds:
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise ValueError(f"{label} must be an integer in [{low}, {high}]")


def _path_has_a_link(path: str) -> bool:
    """Whether any component of ``path`` (not only the last) is a symbolic link."""
    return os.path.realpath(path) != os.path.normpath(os.path.abspath(path))


def _mentions(text: str, path: str) -> bool:
    return re.search(r"(?<![\w.-])" + re.escape(path.rstrip("/")) + r"(?![\w.-])", text) is not None


_SELFTEST_SOURCE: Final = """
import json, os, resource, sys
st = {}
for line in open("/proc/self/status"):
    key, _, value = line.partition(":")
    st[key] = value.strip()
with os.scandir("/proc/self/fd") as it:
    fds = sorted(int(e.name) for e in it)
lim = {n: list(resource.getrlimit(getattr(resource, "RLIMIT_" + n)))
       for n in ("NPROC", "AS", "CPU", "FSIZE", "NOFILE", "CORE", "MSGQUEUE", "MEMLOCK", "STACK", "RTPRIO")}
print(json.dumps({
    "uids": [int(x) for x in st["Uid"].split()], "gids": [int(x) for x in st["Gid"].split()],
    "groups": st.get("Groups", ""), "cap_eff": st["CapEff"], "cap_prm": st["CapPrm"],
    "no_new_privs": st.get("NoNewPrivs"), "fds": fds, "limits": lim,
    "sig_ign": st.get("SigIgn"), "sig_blk": st.get("SigBlk"),
    "flags": {"no_site": sys.flags.no_site, "no_user_site": sys.flags.no_user_site,
              "safe_path": bool(sys.flags.safe_path),
              "dont_write_bytecode": sys.flags.dont_write_bytecode,
              "hash_randomization": sys.flags.hash_randomization},
    "env": dict(os.environ), "cwd": os.getcwd(), "sid_is_pid": os.getsid(0) == os.getpid(),
    "nice": os.nice(0), "umask": os.umask(0o077),
    "oom_score_adj": open("/proc/self/oom_score_adj").read().strip(),
    "sys_path": list(sys.path),
}, sort_keys=True))
"""
_SELFTEST_LIMITS: Final = {
    "timeout_s": 10.0,
    "memory_mb": DEFAULT_MEMORY_MB,
    "max_output_bytes": 1 << 16,
    "max_processes": 4,
    "max_open_files": 16,
}
_SELFTEST_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_RUN_LOCK = threading.Lock()


#: SIGPIPE and SIGXFSZ: the only dispositions that Python itself sets to "ignore" at start-up.
_PYTHON_IGNORED: Final = (1 << (signal.SIGPIPE - 1)) | (1 << (signal.SIGXFSZ - 1))


def _hex_field(value: Any) -> int | None:
    try:
        return int(str(value), 16)
    except ValueError:
        return None


def _path_ok(seen: Mapping[str, Any], script_imports: bool) -> bool:
    """The working directory is on ``sys.path`` exactly when the caller asked for script imports."""
    cwd, paths = seen.get("cwd", "?"), seen.get("sys_path", [])
    on_path = any(p in ("", cwd) for p in paths)
    return on_path if script_imports else not any(cwd in p for p in paths) and "" not in paths


def _selftest_problems(
    seen: Mapping[str, Any], uid: int, gid: int, script_imports: bool
) -> list[str]:
    """What the sandboxed interpreter reports about itself, checked against what was asked for."""
    lim = _SELFTEST_LIMITS
    cpu = math.ceil(lim["timeout_s"]) + 1
    expected_limits = {
        "NPROC": [lim["max_processes"]] * 2,
        "AS": [lim["memory_mb"] << 20] * 2,
        "CPU": [cpu, cpu + 1],
        "FSIZE": [lim["max_output_bytes"] + 1] * 2,
        "NOFILE": [lim["max_open_files"]] * 2,
        "CORE": [0, 0],
        "MSGQUEUE": [0, 0],
        "MEMLOCK": [0, 0],
        "STACK": [8 << 20, 8 << 20],
        "RTPRIO": [0, 0],
    }
    ignored = _hex_field(seen.get("sig_ign"))
    wanted_flags = {
        "no_site": 1,
        "no_user_site": 1,
        "safe_path": not script_imports,
        "dont_write_bytecode": 1,
        "hash_randomization": 0,
    }
    # (what is checked, the field of the self-test report that shows it, does it hold)
    checks = (
        ("uids", "uids", seen.get("uids") == [uid] * 4),
        ("gids", "gids", seen.get("gids") == [gid] * 4),
        ("supplementary groups", "groups", seen.get("groups") in ("", None)),
        (
            "capabilities",
            "cap_eff",
            seen.get("cap_eff") == seen.get("cap_prm") == "0000000000000000",
        ),
        ("no_new_privs", "no_new_privs", seen.get("no_new_privs") == "1"),
        ("open descriptors", "fds", seen.get("fds") == [0, 1, 2, 3]),
        ("rlimits", "limits", seen.get("limits") == expected_limits),
        ("python flags", "flags", seen.get("flags") == wanted_flags),
        (
            "environment",
            "env",
            set(seen.get("env", {})) == set(scrubbed_env(""))
            and seen.get("env", {}).get("HOME") == seen.get("cwd"),
        ),
        ("own session", "sid_is_pid", seen.get("sid_is_pid") is True),
        ("nice", "nice", seen.get("nice") == 10),
        ("umask", "umask", seen.get("umask") == 0o077),
        ("oom_score_adj", "oom_score_adj", seen.get("oom_score_adj") == "1000"),
        ("sys.path", "sys_path", _path_ok(seen, script_imports)),
        ("signal mask", "sig_blk", _hex_field(seen.get("sig_blk")) == 0),
        ("ignored signals", "sig_ign", ignored is not None and ignored & ~_PYTHON_IGNORED == 0),
    )
    problems = []
    for label, key, ok in checks:
        if not ok:
            problems.append(f"{label}: saw {safe_text(json.dumps(seen.get(key, '?')), limit=160)}")
    return problems


# ----------------------------------------------------------------------------- the sandbox


class Sandbox:
    """A configured sandbox: who the candidate is, what must stay out of its reach, where it works.

    One candidate runs at a time per working-directory root.  Create one per scorer process or
    just call ``run_candidate``.
    """

    def __init__(
        self,
        *,
        uid: int = DEFAULT_UID,
        gid: int | None = None,
        hidden_paths: Sequence[str] | None = None,
        readonly_paths: Sequence[str] | None = None,
        workdir_root: str | os.PathLike[str] | None = None,
        python: str | None = None,
        scrub_dirs: Sequence[str] = DEFAULT_SCRUB_DIRS,
        require_no_network: bool = True,
        allow_existing_account: bool = False,
        allow_foreign_processes: bool = False,
        allow_script_imports: bool = False,
    ) -> None:
        self.uid = uid
        self.gid = uid if gid is None else gid
        self.explicit_hidden = hidden_paths is not None
        self.explicit_readonly = readonly_paths is not None
        self.hidden_paths = list(DEFAULT_HIDDEN_PATHS if hidden_paths is None else hidden_paths)
        self.readonly_paths = list(
            DEFAULT_READONLY_PATHS if readonly_paths is None else readonly_paths
        )
        self.workdir_root = os.fspath(workdir_root) if workdir_root is not None else None
        self.python = python
        self.scrub_dirs = list(scrub_dirs)
        self.require_no_network = require_no_network
        self.allow_existing_account = allow_existing_account
        self.allow_foreign_processes = allow_foreign_processes
        self.allow_script_imports = allow_script_imports

    # ------------------------------------------------------------------ preflight

    def _python(self) -> str:
        if self.python is not None:
            if os.path.isfile(self.python) and os.access(self.python, os.X_OK):
                return self.python
            raise SandboxUnavailable(
                "interpreter_unusable", f"{self.python} is not an executable file"
            )
        for found in (sys.executable, "/usr/local/bin/python3", "/usr/bin/python3"):
            if found and os.path.isfile(found) and os.access(found, os.X_OK):
                return found
        raise SandboxUnavailable(
            "interpreter_unusable", "no Python interpreter to run the candidate"
        )

    def _root(self) -> str:
        return self.workdir_root if self.workdir_root is not None else tempfile.gettempdir()

    @staticmethod
    def _scorer_dirs() -> list[str]:
        found: list[str] = []
        for source in (__file__, sys.argv[0] if sys.argv else ""):
            if source and os.path.isfile(source):
                directory = os.path.dirname(os.path.realpath(source))
                if directory not in ("", "/") and directory not in found:
                    found.append(directory)
        return found

    def _protected(self) -> tuple[list[str], list[str]]:
        hidden = [p for p in self.hidden_paths if self.explicit_hidden or os.path.exists(p)]
        readonly = [p for p in self.readonly_paths if self.explicit_readonly or os.path.exists(p)]
        # Harbor makes /logs/artifacts 0777: whatever list the family gave, it is checked too
        for optional in OPTIONAL_READONLY_PATHS:
            if os.path.exists(optional) and optional not in readonly:
                readonly.append(optional)
        for path in (*hidden, *readonly):
            if not os.path.exists(path):
                raise UnsafeEnvironment("protected_path_missing", f"{path} does not exist")
        for directory in self._scorer_dirs():
            if directory not in hidden:
                hidden.append(directory)
        return hidden, readonly

    def preflight(self, python: str | None = None) -> dict[str, Any]:
        """Check that this environment can isolate a candidate; raise ``SandboxError`` if not."""
        if os.geteuid() != 0:
            raise SandboxUnavailable(
                "not_root",
                f"the kit must run as root to drop privileges (euid={os.geteuid()}); "
                "a non-root verifier cannot sandbox a candidate",
            )
        if not (0 < self.uid < 2**31 and 0 < self.gid < 2**31):
            raise UnsafeEnvironment("uid_invalid", f"uid={self.uid} gid={self.gid}")
        if self.uid in (os.getuid(), os.geteuid()) or self.gid in (os.getgid(), os.getegid()):
            raise UnsafeEnvironment("uid_collision", "the candidate ids equal the kit's own ids")
        if not self.allow_existing_account:
            self._check_accounts()
        hidden, readonly = self._protected()
        python = python or self._python()
        self._check_not_under(python, hidden, "interpreter_in_protected_path")
        self._check_not_under(self._root(), hidden, "workdir_root_in_protected_path")
        self._check_ownership(hidden + readonly)
        if self.require_no_network:
            self._check_network()
        self._check_processes()
        samples = {path: self._samples(path) for path in hidden}
        probe = {"hidden": samples, "readonly": readonly, "executables": [python]}
        findings = probe_paths(self.uid, self.gid, **probe)  # measure: protected_check
        if findings:
            kind = (
                "interpreter_unusable"
                if any(f.startswith("not-exec") for f in findings)
                else "protected_path_accessible"
            )
            # names below a read-only path come from the agent: render them safely
            detail = safe_text("the candidate uid could: " + "; ".join(findings[:12]), limit=800)
            raise UnsafeEnvironment(kind, detail)
        return {"hidden": hidden, "readonly": readonly, "python": python}

    def _check_accounts(self) -> None:
        with contextlib.suppress(KeyError):
            entry = pwd.getpwuid(self.uid)
            raise UnsafeEnvironment(
                "uid_collision", f"uid {self.uid} belongs to the account {entry.pw_name!r}"
            )
        with contextlib.suppress(KeyError):
            group = grp.getgrgid(self.gid)
            raise UnsafeEnvironment(
                "uid_collision", f"gid {self.gid} belongs to the group {group.gr_name!r}"
            )

    def _check_ownership(self, paths: Sequence[str]) -> None:
        for path in paths:
            try:
                info = os.stat(path)
            except OSError:
                continue
            if info.st_uid == self.uid or info.st_gid == self.gid:
                raise UnsafeEnvironment(
                    "protected_path_owned_by_candidate",
                    f"{path} is owned by uid {info.st_uid} gid {info.st_gid}",
                )

    @staticmethod
    def _check_not_under(path: str, hidden: Sequence[str], code: str) -> None:
        real = os.path.realpath(path)
        for protected in hidden:
            top = os.path.realpath(protected)
            if real == top or real.startswith(top.rstrip("/") + "/"):
                raise UnsafeEnvironment(code, f"{path} is inside {protected}")

    @staticmethod
    def _samples(path: str, limit: int = 64) -> list[str]:
        if not os.path.isdir(path):
            return []
        found: list[str] = []
        for root, _dirs, files in os.walk(path, followlinks=False):
            for name in files:
                found.append(os.path.join(root, name))
                if len(found) >= limit:
                    return found
        return found

    def _check_network(self) -> None:
        try:
            with open("/proc/net/dev", encoding="ascii", errors="replace") as handle:
                names = [line.split(":")[0].strip() for line in handle.read().splitlines()[2:]]
        except OSError as exc:
            raise SandboxUnavailable("proc_unavailable", f"/proc/net/dev: {exc}") from exc
        extra = [n for n in names if n and n != "lo"]
        if extra:
            raise UnsafeEnvironment(
                "network_present",
                f"the verifier container has network interfaces {extra}; use network_mode: none",
            )

    def _check_processes(self) -> None:
        mine = {0, os.geteuid(), os.getuid()}
        for proc in list_processes():
            if proc.zombie:
                continue
            if proc.has_uid(self.uid):
                raise UnsafeEnvironment(
                    "uid_busy",
                    f"process {proc.pid} ({proc.name}) already runs as uid {self.uid}",
                )
            if not self.allow_foreign_processes and not set(proc.uids) <= mine:
                raise UnsafeEnvironment(
                    "foreign_processes",
                    f"process {proc.pid} ({proc.name}) runs as uid {proc.uids[0]}: "
                    "the kit needs a fresh verifier container, not the agent's",
                )

    def _refuse_protected_strings(
        self, argv: Sequence[str], env: Mapping[str, str], hidden: Sequence[str]
    ) -> None:
        """The candidate is never handed a path inside the scorer's directories."""
        for text in (*argv, *env.values()):
            for path in hidden:
                if _mentions(text, path):
                    raise SandboxError(
                        "protected_path_in_candidate_input",
                        f"{safe_text(text, limit=80)} mentions the protected path {path}",
                    )

    # ------------------------------------------------------------------ the run

    def run(
        self,
        script_path: str | os.PathLike[str],
        args: Sequence[str] = (),
        inputs: Mapping[str, bytes] | None = None,
        expected_outputs: Sequence[str] = (),
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        memory_mb: int = DEFAULT_MEMORY_MB,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
        max_processes: int = DEFAULT_MAX_PROCESSES,
        max_open_files: int = DEFAULT_MAX_OPEN_FILES,
        max_workdir_bytes: int = DEFAULT_MAX_WORKDIR_BYTES,
        max_workdir_entries: int = DEFAULT_MAX_WORKDIR_ENTRIES,
        script_name: str | None = None,
        script_root: str | os.PathLike[str] | None = None,
    ) -> CandidateResult:
        """Run ``script_path`` as the candidate.  See the module docstring and docs/SANDBOX.md."""
        staged = dict(inputs or {})
        wanted = list(expected_outputs)
        _validate_arguments(
            args, staged, wanted, timeout_s, memory_mb, max_output_bytes,
            max_processes, max_open_files, max_workdir_bytes, max_workdir_entries,
        )  # fmt: skip
        name = script_name or os.path.basename(os.fspath(script_path))
        if len(validate_relative_path(name)) != 1 or name in staged:
            raise ValueError("script_name must be one path component that no input reuses")
        # A staged file is owned by the candidate, so it passes the owner check when collected:
        # an expected output that is also a staged file would be "produced" by a candidate that did nothing.
        clash = sorted(w for w in wanted if w == name or w in staged)
        if clash:
            raise ValueError(f"expected_outputs {clash} are also staged files")
        limits = {
            "timeout_s": float(timeout_s),
            "memory_mb": memory_mb,
            "max_output_bytes": max_output_bytes,
            "max_processes": max_processes,
            "max_open_files": max_open_files,
            "max_workdir_bytes": max_workdir_bytes,
            "max_workdir_entries": max_workdir_entries,
        }
        with _RUN_LOCK:
            lock_fd = self._lock()
            try:
                report = self.preflight()
                self._selftest(report["python"])
                if script_root is None and _path_has_a_link(os.fspath(script_path)):
                    # a family that forgot script_root: the agent could make the root reader open a hidden
                    # file as "the script" through a symlinked directory of its path
                    return _failed_to_start("script:symlink")
                try:
                    source = read_regular_file(
                        script_path, max_bytes=MAX_SCRIPT_BYTES, root=script_root
                    )
                except UnreadableFile as exc:
                    return _failed_to_start(f"script:{exc.code}")
                return self._run_checked(source, name, list(args), staged, wanted, report, limits)
            finally:
                os.close(lock_fd)

    def _lock(self) -> int:
        root = self._root()
        try:
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except OSError as exc:
            raise SandboxUnavailable("workdir_unavailable", f"{root}: {exc}") from exc
        deadline = time.monotonic() + 30
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except OSError:
                if time.monotonic() > deadline:
                    os.close(fd)
                    raise UnsafeEnvironment(
                        "uid_busy", "another sandbox run holds the lock"
                    ) from None
                time.sleep(0.05)

    def _selftest(self, python: str) -> dict[str, Any]:
        key = (python, self.uid, self.gid, self.allow_script_imports)
        cached = _SELFTEST_CACHE.get(key)
        if cached is not None:
            return cached
        report = {"hidden": [], "readonly": [], "python": python}
        result = self._run_checked(
            _SELFTEST_SOURCE.encode(), "selftest.py", [], {}, [], report,
            {**_SELFTEST_LIMITS, "max_workdir_bytes": 1 << 20, "max_workdir_entries": 50},
        )  # fmt: skip
        if result.outcome != COMPLETED:
            raise SandboxUnavailable(
                "selftest_failed",
                f"the interpreter does not run as uid {self.uid}: {result.reason} "
                f"{result.stderr_text[:300]}",
            )
        try:
            seen = json.loads(result.stdout.decode("ascii"))
        except ValueError as exc:
            raise SandboxUnavailable("selftest_failed", "unreadable self-test output") from exc
        check = (seen, self.uid, self.gid, self.allow_script_imports)
        problems = _selftest_problems(*check)  # measure: selftest_verify
        if problems:
            raise SandboxUnavailable("isolation_not_verified", "; ".join(problems))
        _SELFTEST_CACHE[key] = seen
        return seen

    def _run_checked(
        self,
        source: bytes,
        name: str,
        args: list[str],
        staged: dict[str, bytes],
        wanted: list[str],
        report: Mapping[str, Any],
        limits: Mapping[str, Any],
    ) -> CandidateResult:
        root = self._root()
        try:
            run_dir = tempfile.mkdtemp(prefix="sbx-", dir=root)
        except OSError as exc:
            raise SandboxUnavailable(
                "workdir_unavailable", f"cannot create a working directory in {root}: {exc}"
            ) from exc
        cleanup: dict[str, Any] = {"swept": False}
        try:
            workdir = os.path.join(run_dir, "work")
            try:
                os.chmod(run_dir, 0o711)  # measure: run_dir_mode
                self._stage(workdir, name, source, staged)
            except OSError as exc:
                raise SandboxUnavailable(
                    "workdir_unavailable", f"cannot stage the working directory: {exc}"
                ) from exc
            return self._execute(run_dir, workdir, name, args, wanted, report, limits, cleanup)
        except BaseException:
            with contextlib.suppress(Exception):
                self._kill_everything()
            raise
        finally:
            self._remove_run_dir(run_dir, cleanup)

    def _stage(self, workdir: str, name: str, source: bytes, staged: Mapping[str, bytes]) -> None:
        os.mkdir(workdir, 0o700)
        os.chown(workdir, self.uid, self.gid)
        dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        root_fd = os.open(workdir, dir_flags)
        try:
            for relative, data in {name: source, **staged}.items():
                parts = validate_relative_path(relative)
                current = os.dup(root_fd)
                try:
                    for part in parts[:-1]:
                        with contextlib.suppress(FileExistsError):
                            os.mkdir(part, 0o700, dir_fd=current)
                            os.chown(
                                part, self.uid, self.gid, dir_fd=current, follow_symlinks=False
                            )
                        nxt = os.open(part, dir_flags, dir_fd=current)
                        os.close(current)
                        current = nxt
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
                    fd = os.open(parts[-1], flags, 0o600, dir_fd=current)
                    try:
                        os.fchown(fd, self.uid, self.gid)
                        view = memoryview(bytes(data))
                        while view:
                            view = view[os.write(fd, view) :]
                    finally:
                        os.close(fd)
                finally:
                    os.close(current)
        finally:
            os.close(root_fd)

    def _remove_run_dir(self, run_dir: str, cleanup: dict[str, Any]) -> None:
        """Remove the working directory and the candidate's leftovers elsewhere.  Never silent."""
        problem = ""
        try:
            remove_tree(run_dir)  # measure: workdir_cleanup
        except OSError as exc:
            problem = f"{type(exc).__name__}: {exc}"
        cleanup["scrubbed"] = self._scrub()
        leftover = os.path.lexists(run_dir)  # measure: cleanup_verify
        if leftover:
            raise SandboxFault("cleanup_failed", f"{run_dir} could not be removed ({problem})")

    def _scrub(self) -> list[str]:
        """Remove the candidate's files from world-writable directories and its IPC objects."""
        removed: list[str] = []
        removed.extend(self._scrub_directories())  # measure: scrub_tmp
        ipc = _sysv_remove(self.uid, self.gid)  # measure: scrub_ipc
        if ipc:
            removed.append(f"sysv-ipc:{ipc}")
        return removed

    def _scrub_directories(self) -> list[str]:
        removed: list[str] = []
        for directory in self.scrub_dirs:
            try:
                entries = list(os.scandir(directory))
            except OSError:
                continue
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if info.st_uid != self.uid and info.st_gid != self.gid:
                    continue
                with contextlib.suppress(OSError):
                    if stat.S_ISDIR(info.st_mode):
                        remove_tree(entry.path)
                    else:
                        os.unlink(entry.path)
                    removed.append(entry.path)
        return removed

    def _kill_everything(self) -> None:
        """SIGKILL every process of the candidate uid until none is left, or raise."""
        alive: list[ProcInfo] = []
        for attempt in range(300):
            try:
                kill_all_of_uid(self.uid, self.gid)
            except (
                BlockingIOError
            ):  # the container's pids limit is full: wait for the dying to free a slot
                time.sleep(0.01)
            self._reap_zombies()
            alive = processes_of_uid(self.uid)
            if not alive:
                # A process that died after the reaping above is a zombie now, and nothing can die after
                # this scan: reap those too (a race that left a zombie in about 5% of runs).
                self._reap_zombies(settle=True)
                return
            time.sleep(0.002 * min(attempt + 1, 10))
        raise SandboxFault(
            "survivors",
            "processes of the candidate uid survived SIGKILL: "
            + ", ".join(f"{p.pid}:{p.state}" for p in alive[:8]),
        )

    def _reap_zombies(self, *, settle: bool = False) -> None:
        """Reap the dead children of the kit that belong to the candidate uid (with ``settle``: until none is left)."""
        me = os.getpid()
        for _ in range(50 if settle else 1):
            mine = [
                p
                for p in processes_of_uid(self.uid, include_zombies=True)
                if p.zombie and p.ppid == me
            ]
            for proc in mine:
                with contextlib.suppress(ChildProcessError, OSError):
                    os.waitpid(proc.pid, os.WNOHANG)
            if not settle or not mine:
                return
            time.sleep(0.001)

    # ------------------------------------------------------------------ one execution

    def _execute(
        self,
        run_dir: str,
        workdir: str,
        name: str,
        args: list[str],
        wanted: list[str],
        report: Mapping[str, Any],
        limits: Mapping[str, Any],
        cleanup: dict[str, Any],
    ) -> CandidateResult:
        python = report["python"]
        argv = python_argv(
            python,
            os.path.join(workdir, name),
            args,
            allow_script_imports=self.allow_script_imports,
        )
        env = scrubbed_env(workdir)  # measure: env_scrub
        self._refuse_protected_strings(argv, env, report["hidden"] + report["readonly"])
        max_output = limits["max_output_bytes"]
        run_fd = _above_stdio(os.open(run_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
        fds: list[int] = [run_fd]
        try:
            sink = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC
            out_fd = _above_stdio(os.open("stdout.bin", sink, 0o600, dir_fd=run_fd))
            fds.append(out_fd)
            err_fd = _above_stdio(os.open("stderr.bin", sink, 0o600, dir_fd=run_fd))
            fds.append(err_fd)
            null_fd = _above_stdio(
                os.open("/dev/null", os.O_RDONLY | os.O_CLOEXEC)
            )  # stdin: at EOF
            fds.append(null_fd)
            err_r, err_w = (_above_stdio(fd) for fd in os.pipe2(os.O_CLOEXEC))
            fds.extend((err_r, err_w))
            plan = _Plan(
                python=python,
                argv=argv,
                env=env,
                workdir=workdir,
                uid=self.uid,
                gid=self.gid,
                parent_pid=os.getpid(),
                stdin_fd=null_fd,
                stdout_fd=out_fd,
                stderr_fd=err_fd,
                error_fd=err_w,
                cpu_s=math.ceil(limits["timeout_s"]) + 1,
                memory_bytes=limits["memory_mb"] << 20,
                max_output_bytes=max_output,
                max_processes=limits["max_processes"],
                max_open_files=limits["max_open_files"],
            )
            reaper = self._enable_subreaper()
            oom_before = _oom_kill_count()
            started = time.monotonic()
            try:
                try:
                    pid = os.fork()
                except OSError as exc:
                    raise SandboxFault("fork_failed", f"cannot start the candidate: {exc}") from exc
                if pid == 0:
                    _child(plan)
                os.close(err_w)
                fds.remove(err_w)
                self._check_started(err_r, pid)
                supervision = self._supervise(pid, workdir, started, limits)
                self._kill_everything()  # measure: kill_tree
                cleanup["swept"] = True
            finally:
                if reaper:
                    _best_effort(lambda: _prctl(_PR_SET_CHILD_SUBREAPER, 0))
            oom = (_oom_kill_count() or 0) > (oom_before or 0)
            return self._collect(run_fd, workdir, wanted, report, limits, supervision, oom, cleanup)
        finally:
            for fd in fds:
                with contextlib.suppress(OSError):
                    os.close(fd)

    @staticmethod
    def _enable_subreaper() -> bool:
        try:
            _prctl(_PR_SET_CHILD_SUBREAPER, 1)
        except OSError:
            return False
        return True

    def _check_started(self, err_r: int, pid: int) -> None:
        """Wait for the exec (end of the error pipe); a message means the child failed first."""
        deadline = time.monotonic() + 20
        message = b""
        while True:
            ready, _, _ = select.select([err_r], [], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL)
                _wait_exit(pid)
                raise SandboxFault("start_timeout", "the candidate did not reach exec in 20 s")
            block = os.read(err_r, 4096)
            if not block:
                break
            message += block
        if not message:
            return
        _wait_exit(pid)
        text = message.decode("utf-8", "replace")
        if text.startswith("FAIL drop "):
            raise SandboxUnavailable("cannot_drop_privileges", safe_text(text, limit=300))
        raise SandboxFault("start_failed", safe_text(text, limit=300))

    def _supervise(
        self, pid: int, workdir: str, started: float, limits: Mapping[str, Any]
    ) -> _Supervision:
        pgid = os.getpgid(pid)
        if pgid != pid or pgid == os.getpgrp():
            raise SandboxFault("session_not_new", "the candidate shares the scorer's process group")
        deadline = started + limits["timeout_s"]
        memory_kb = limits["memory_mb"] * 1024
        kill: str | None = None
        peaks = {"pss": 0, "bytes": 0, "entries": 0}
        next_scan = started
        interval = 0.002
        status = -1
        rusage: Any = None
        killed_at: float | None = None
        while True:
            done, raw, usage = os.wait4(pid, os.WNOHANG)
            if done == pid and (os.WIFEXITED(raw) or os.WIFSIGNALED(raw)):
                status, rusage = raw, usage
                break
            now = time.monotonic()
            if kill is None:
                expired = now >= deadline  # measure: wall_timeout
                if expired:
                    kill = "wall_timeout"
                elif now >= next_scan:
                    next_scan = now + 0.02
                    kill = self._check_limits(workdir, memory_kb, limits, peaks)
            if kill is not None:
                killed_at = now if killed_at is None else killed_at
                with contextlib.suppress(OSError):
                    os.killpg(pgid, signal.SIGKILL)
                if now - killed_at > 20:
                    raise SandboxFault("survivors", "the candidate did not die after SIGKILL")
            time.sleep(interval)
            interval = min(interval * 1.5, 0.02)
        return _Supervision(
            status=status,
            rusage=rusage,
            kill=kill,
            wall_s=time.monotonic() - started,
            peak_pss_kb=peaks["pss"],
            peak_workdir_bytes=peaks["bytes"],
            peak_workdir_entries=peaks["entries"],
        )

    def _check_limits(
        self, workdir: str, memory_kb: int, limits: Mapping[str, Any], peaks: dict[str, int]
    ) -> str | None:
        pss = tree_pss_kb(processes_of_uid(self.uid))
        peaks["pss"] = max(peaks["pss"], pss)
        over_memory = pss > memory_kb  # measure: memory_guard
        if over_memory:
            return "memory_rss"
        bounds = {
            "max_entries": limits["max_workdir_entries"],
            "max_bytes": limits["max_workdir_bytes"],
            "max_depth": MAX_WORKDIR_DEPTH,
        }
        stats = scan_tree(workdir, **bounds)  # measure: workdir_quota
        peaks["bytes"] = max(peaks["bytes"], stats.bytes)
        peaks["entries"] = max(peaks["entries"], stats.entries)
        return stats.over

    def _collect(
        self,
        run_fd: int,
        workdir: str,
        wanted: list[str],
        report: Mapping[str, Any],
        limits: Mapping[str, Any],
        supervision: _Supervision,
        oom_killed: bool,
        cleanup: dict[str, Any],
    ) -> CandidateResult:
        max_output = limits["max_output_bytes"]
        stdout, stdout_size = self._read_stream(run_fd, "stdout.bin", max_output)
        stderr, stderr_size = self._read_stream(run_fd, "stderr.bin", max_output)
        raw = supervision.status
        exit_code = os.WEXITSTATUS(raw) if os.WIFEXITED(raw) else None
        term_signal = os.WTERMSIG(raw) if os.WIFSIGNALED(raw) else None
        outputs: dict[str, bytes] = {}
        problems: dict[str, str] = {}
        if wanted:
            work_fd = os.open(workdir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                for relative in wanted:
                    try:
                        outputs[relative] = read_relative_file(
                            work_fd, validate_relative_path(relative), max_output, owner=self.uid
                        )
                    except UnreadableFile as exc:
                        problems[relative] = exc.code
            finally:
                os.close(work_fd)
        outcome, reason = classify(
            exit_code=exit_code,
            term_signal=term_signal,
            supervisor_kill=supervision.kill,
            stdout_size=stdout_size,
            stderr_size=stderr_size,
            max_output_bytes=max_output,
            stderr_tail=stderr[-4096:],
            oom_killed=oom_killed,
            oversized_output="too_large" in problems.values(),
        )
        usage = supervision.rusage
        isolation = {
            "kit": KIT_VERSION,
            "uid": self.uid,
            "gid": self.gid,
            "python_flags": list(
                PYTHON_FLAGS_SCRIPT_IMPORTS if self.allow_script_imports else PYTHON_FLAGS
            ),
            "limits": dict(limits),
            "protected_hidden": list(report["hidden"]),
            "protected_readonly": list(report["readonly"]),
        }
        return CandidateResult(
            outcome=outcome,
            reason=reason,
            exit_code=exit_code,
            term_signal=term_signal,
            started=True,
            stdout=stdout,
            stderr=stderr,
            stdout_truncated=stdout_size > max_output,
            stderr_truncated=stderr_size > max_output,
            stdout_size=stdout_size,
            stderr_size=stderr_size,
            outputs=outputs,
            output_problems=problems,
            workdir_listing=list_tree(workdir),
            usage=ResourceUsage(
                wall_s=supervision.wall_s,
                cpu_user_s=float(usage.ru_utime),
                cpu_system_s=float(usage.ru_stime),
                max_rss_kb=int(usage.ru_maxrss),
                peak_tree_pss_kb=supervision.peak_pss_kb,
                peak_workdir_bytes=supervision.peak_workdir_bytes,
                peak_workdir_entries=supervision.peak_workdir_entries,
            ),
            isolation=isolation,
            cleanup=cleanup,
        )

    @staticmethod
    def _read_stream(run_fd: int, name: str, max_bytes: int) -> tuple[bytes, int]:
        """The first ``max_bytes`` of a stream file and its true size."""
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=run_fd)
        try:
            size = os.fstat(fd).st_size
            data = os.read(fd, min(size, max_bytes)) if size else b""
            return data, size
        finally:
            os.close(fd)


_SANDBOX_OPTIONS: Final = frozenset(
    {
        "uid",
        "gid",
        "hidden_paths",
        "readonly_paths",
        "python",
        "scrub_dirs",
        "require_no_network",
        "allow_existing_account",
        "allow_foreign_processes",
        "allow_script_imports",
    }
)
_RUN_OPTIONS: Final = frozenset(
    {"max_open_files", "max_workdir_bytes", "max_workdir_entries", "script_name", "script_root"}
)


def run_candidate(
    script_path: str | os.PathLike[str],
    args: Sequence[str] = (),
    inputs: Mapping[str, bytes] | None = None,
    expected_outputs: Sequence[str] = (),
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    memory_mb: int = DEFAULT_MEMORY_MB,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    max_processes: int = DEFAULT_MAX_PROCESSES,
    workdir_root: str | os.PathLike[str] | None = None,
    **options: Any,
) -> CandidateResult:
    """Run one candidate script in the sandbox.  The module docstring and docs/SANDBOX.md say how.

    ``script_path`` is read with the safe reader (a regular, unlinked file) and staged as
    ``<workdir>/<basename>``; ``inputs`` maps relative names to bytes staged beside it;
    ``expected_outputs`` lists the relative paths to collect afterwards.  ``options`` are the
    ``Sandbox`` constructor options (``uid``, ``hidden_paths``, ...) and the extra run limits
    (``max_open_files``, ``max_workdir_bytes``, ``max_workdir_entries``, ``script_name``).
    """
    unknown = set(options) - _SANDBOX_OPTIONS - _RUN_OPTIONS
    if unknown:
        raise TypeError(f"unknown option(s): {sorted(unknown)}")
    sandbox = Sandbox(
        workdir_root=workdir_root, **{k: v for k, v in options.items() if k in _SANDBOX_OPTIONS}
    )
    return sandbox.run(
        script_path,
        args,
        inputs,
        expected_outputs,
        timeout_s=timeout_s,
        memory_mb=memory_mb,
        max_output_bytes=max_output_bytes,
        max_processes=max_processes,
        **{k: v for k, v in options.items() if k in _RUN_OPTIONS},
    )


def check_isolation(**sandbox_options: Any) -> dict[str, Any]:
    """Run the preflight and the interpreter self-test; raise ``SandboxError`` if anything is unfit.

    Call it once at the start of the scorer to turn a misconfigured verifier into an immediate
    verifier error instead of a late one.  Returns what was checked.
    """
    sandbox = Sandbox(**sandbox_options)
    with _RUN_LOCK:
        lock_fd = sandbox._lock()
        try:
            report = sandbox.preflight()
            seen = sandbox._selftest(report["python"])
        finally:
            os.close(lock_fd)
    return {**report, "selftest": seen}


__all__ = [
    "COMPLETED",
    "DEFAULT_GID",
    "DEFAULT_UID",
    "KIT_VERSION",
    "MEMORY_LIMIT",
    "NONZERO_EXIT",
    "OUTCOMES",
    "OUTPUT_LIMIT",
    "SIGNALED",
    "START_FAILED",
    "TIMEOUT",
    "WORKDIR_LIMIT",
    "CandidateResult",
    "ResourceUsage",
    "Sandbox",
    "SandboxError",
    "SandboxFault",
    "SandboxUnavailable",
    "UnreadableFile",
    "UnsafeEnvironment",
    "audit_writable_dirs",
    "check_isolation",
    "classify",
    "harden_verifier_paths",
    "mode_allows",
    "read_regular_file",
    "run_candidate",
    "safe_text",
    "scrubbed_env",
    "validate_relative_path",
]
