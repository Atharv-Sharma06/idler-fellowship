"""The host-callable artifact-scorer contract and the bounded processes that exercise it.

A task *uses the contract* when it ships all three of these:

``environment/workspace/``
    the artifacts as the agent first sees them: a tree of regular files and plain
    directories (the baseline).  Paths are relative to the workspace root and
    compared in a fixed order; a symbolic link, a hard link, a special file (pipe,
    socket, device), a name that cannot be carried safely, or a tree beyond
    :class:`WorkspaceLimits` is a defect of the task, never silently accepted;
``tests/score.py``
    the trusted scorer.  ``python -I score.py <directory>`` reads the candidate
    directory as *data* (it never runs candidate code) and prints one JSON
    object with a finite number under the reward key (``reward``) and,
    optionally, ``metrics``: a JSON object of diagnostic values;
``solution/solve.sh``
    the trusted reference solution.  Run with ``CASCADEBENCH_WORKSPACE=<dir>``
    it edits that directory in place instead of ``/app/workspace``.  The script
    must name the variable: a solution that cannot be redirected is refused
    rather than run against the host.

Everything the gates execute here (the solution, the scorer, the task's own
analysis program) is task content written by the benchmark's generators and
therefore trusted; it runs on the host in a throwaway directory with a cleaned
environment, in its own session, under resource limits and a time limit, and
its whole process group is killed afterwards.  Do not point these gates at
tasks from an untrusted source.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Final

__all__ = [
    "STALE_SIGNALS",
    "UNNECESSARY_SIGNALS",
    "WORKSPACE_ENV",
    "WORKSPACE_LIMITS",
    "WRONG_UPDATE_SIGNALS",
    "Completed",
    "Contract",
    "Prepared",
    "Scan",
    "Score",
    "WorkspaceError",
    "WorkspaceLimits",
    "detect_contract",
    "diff_workspaces",
    "inventory",
    "moved_signals",
    "names_workspace_variable",
    "parent_directories",
    "prepare_workspaces",
    "relative_files",
    "run_bounded",
    "run_python",
    "run_script",
    "scan_workspace",
    "score_directory",
    "scratch_dir",
]

#: The variable that redirects a solution to a scratch workspace.
WORKSPACE_ENV: Final = "CASCADEBENCH_WORKSPACE"

#: Documented metrics (docs/RESEARCH_SPECIFICATION.md section 4) that a defect of the named kind
#: must move, with the direction of "worse": +1 the value rises, -1 it falls.  A boolean
#: (end-to-end consistency) is worse when it becomes false.
STALE_SIGNALS: Final = {
    "stale_artifact_rate": 1,
    "correction_propagation_completeness": -1,
    "end_to_end_workflow_consistency": -1,
}
UNNECESSARY_SIGNALS: Final = {
    "unnecessary_modification_rate": 1,
    "preservation_of_unaffected_information": -1,
}
#: A value of a corrected artifact that is wrong (neither the baseline's nor the solution's): the
#: artifact is not correct, so the correction metrics fall and the workflow is inconsistent.
WRONG_UPDATE_SIGNALS: Final = {
    "correction_propagation_completeness": -1,
    "downstream_artifact_correctness": -1,
    "scientific_conclusion_correctness": -1,
    "end_to_end_workflow_consistency": -1,
}

_MEMORY_BYTES: Final = 8 * 1024**3
_FILE_BYTES: Final = 256 * 1024**2
_OUTPUT_BYTES: Final = 1024**2


# =============================================================================== processes


@dataclass(frozen=True)
class Completed:
    """A finished bounded process."""

    returncode: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool

    def stderr_tail(self, limit: int = 300) -> str:
        return self.stderr.decode("utf-8", errors="replace").strip()[-limit:]


def _limits(cpu_s: int) -> Any:
    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_FSIZE, (_FILE_BYTES, _FILE_BYTES))
        resource.setrlimit(resource.RLIMIT_AS, (_MEMORY_BYTES, _MEMORY_BYTES))

    return apply


def run_bounded(
    argv: list[str], *, cwd: Path, env: Mapping[str, str], timeout_s: float
) -> Completed:
    """Run ``argv`` with a time limit, resource limits and output caps; kill its process group.

    The child leads its own session, so a timeout (or stray background processes
    left by the program) is cleaned up with one signal to the group.
    """
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            start_new_session=True,
            preexec_fn=_limits(int(timeout_s) + 5),
        )
        timed_out = False
        try:
            process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        out.seek(0)
        err.seek(0)
        return Completed(
            process.returncode, out.read(_OUTPUT_BYTES), err.read(_OUTPUT_BYTES), timed_out
        )


def run_python(
    script: Path, args: list[str], *, cwd: Path, work: Path, timeout_s: float
) -> Completed:
    """Run ``python -I -B script args`` the way the scorer is run (cleaned environment, limits).

    ``-B`` keeps the interpreter from writing ``__pycache__`` next to the modules it imports:
    ``-I`` ignores ``PYTHONDONTWRITEBYTECODE``, and a scorer that imports its own helper modules
    would otherwise leave bytecode in the task's ``tests/`` directory, changing the task.
    """
    return run_bounded(
        [sys.executable, "-I", "-B", str(script), *args],
        cwd=cwd,
        env=_clean_env(work),
        timeout_s=timeout_s,
    )


def scratch_dir(base: Path | None, prefix: str) -> tempfile.TemporaryDirectory[str]:
    """A temporary directory under ``base`` (the validator's work directory when known)."""
    if base is not None:
        base.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=base)


def _clean_env(work: Path, **extra: str) -> dict[str, str]:
    home = work / "home"
    scratch = work / "tmp"
    home.mkdir(exist_ok=True)
    scratch.mkdir(exist_ok=True)
    # The project's interpreter first: ``python3`` in a reference solution then resolves to the
    # Python minor version the task images use, whatever the host's system Python is.
    path = os.pathsep.join([str(Path(sys.executable).parent), "/usr/local/bin", "/usr/bin", "/bin"])
    return {
        "LC_ALL": "C.UTF-8",
        "PATH": path,
        "HOME": str(home),
        "TMPDIR": str(scratch),
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        **extra,
    }


# =============================================================================== the contract


@dataclass(frozen=True)
class Contract:
    """Whether and how a task uses the artifact-scorer contract.

    ``applicable`` is False when the task has none of the three parts; ``problem`` is set when
    it has some of them but the contract is not met (a defect of the task, not of the host).
    """

    applicable: bool
    problem: str | None
    scorer: Path
    baseline: Path
    oracle: Path


# =============================================================================== the workspace tree


@dataclass(frozen=True)
class WorkspaceLimits:
    """What the host-level gates accept of a workspace tree (every limit is a defect of the task).

    The gates copy the whole workspace for every case they score (hundreds of copies), so a tree
    that is large, deep or wide is refused rather than slowly processed; the limits are generous
    for hand-sized benchmark workspaces (the second family holds 14 to 21 files in 5 directories).
    """

    max_files: int = 256
    max_directories: int = 64
    max_depth: int = 6
    max_file_bytes: int = 8 * 1024**2
    max_total_bytes: int = 64 * 1024**2
    #: Longest relative path in bytes: well below Harbor's and Docker's path limits.
    max_path_bytes: int = 200


WORKSPACE_LIMITS: Final = WorkspaceLimits()


class WorkspaceError(ValueError):
    """The workspace has a layout the gates cannot handle: a defect of the task."""


@dataclass(frozen=True)
class Scan:
    """What a workspace directory holds, read without following a link.

    ``files`` and ``directories`` are relative POSIX paths in a fixed order (sorted); ``odd`` pairs
    the path of every symbolic link, hard-linked file and special file with what it is;
    ``problems`` are the other defects (limits, unusable names).
    """

    files: tuple[str, ...] = ()
    directories: tuple[str, ...] = ()
    total_bytes: int = 0
    odd: tuple[tuple[str, str], ...] = ()
    problems: tuple[str, ...] = ()

    def defect(self, name: str) -> str | None:
        """One sentence naming everything the gates refuse, or None for a usable tree."""
        parts = []
        unlinked = [f"{path} ({kind})" for path, kind in self.odd if kind != "hard link"]
        if unlinked:
            parts.append(
                f"{name} holds entries that are not regular files or directories: "
                + ", ".join(unlinked[:8])
            )
        hard = [path for path, kind in self.odd if kind == "hard link"]
        if hard:
            parts.append(
                f"{name} holds hard-linked files, whose content can change through another "
                f"path: {', '.join(hard[:8])}"
            )
        parts += [f"{name}: {problem}" for problem in self.problems[:8]]
        return "; ".join(parts) or None


def _kind_of(mode: int) -> str:
    for check, label in (
        (stat.S_ISLNK, "symbolic link"),
        (stat.S_ISFIFO, "named pipe"),
        (stat.S_ISSOCK, "socket"),
        (stat.S_ISCHR, "character device"),
        (stat.S_ISBLK, "block device"),
    ):
        if check(mode):
            return label
    return "special file"


def _name_problem(name: str) -> str | None:
    """Why a file name cannot be carried safely (into Docker, a report, a shell), or None."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return f"{name!r} is not valid UTF-8"
    if any(ord(c) < 32 or ord(c) == 127 for c in name) or "\\" in name:
        return f"{name!r} contains a control character or a backslash"
    if name != name.strip() or not name:
        return f"{name!r} starts or ends with whitespace"
    return None


def scan_workspace(directory: Path, limits: WorkspaceLimits = WORKSPACE_LIMITS) -> Scan:
    """Walk ``directory`` (never following a link) and report what it holds and what is refused.

    The walk is bounded: it stops listing as soon as a count limit is exceeded, so a hostile tree
    cannot make a gate slow.  Never raises for the content of the tree; a directory that cannot
    be listed is a problem.
    """
    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        return Scan(problems=("not a real directory (missing, a file or a link)",))
    files: list[str] = []
    directories: list[str] = []
    odd: list[tuple[str, str]] = []
    problems: list[str] = []
    total = 0
    stack: list[tuple[Path, str, int]] = [(root, "", 0)]
    while stack:
        current, prefix, depth = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda entry: os.fsencode(entry.name))
        except OSError as exc:
            problems.append(f"{prefix or '.'} cannot be listed ({exc.strerror})")
            continue
        for entry in entries:
            relative = f"{prefix}{entry.name}"
            issue = _name_problem(entry.name)
            if issue:
                problems.append(f"entry {issue}")
            if len(relative.encode("utf-8", errors="replace")) > limits.max_path_bytes:
                problems.append(f"path {relative!r} is longer than {limits.max_path_bytes} bytes")
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                problems.append(f"{relative} cannot be read ({exc.strerror})")
                continue
            mode = info.st_mode
            if stat.S_ISDIR(mode):
                directories.append(relative)
                if depth + 1 > limits.max_depth:
                    problems.append(
                        f"{relative} is deeper than {limits.max_depth} directory levels"
                    )
                else:
                    stack.append((Path(entry.path), f"{relative}/", depth + 1))
            elif stat.S_ISREG(mode):
                files.append(relative)
                total += info.st_size
                if info.st_nlink > 1:
                    odd.append((relative, "hard link"))
                if info.st_size > limits.max_file_bytes:
                    problems.append(
                        f"{relative} is {info.st_size} bytes, more than {limits.max_file_bytes}"
                    )
            else:
                odd.append((relative, _kind_of(mode)))
        if len(files) > limits.max_files or len(directories) > limits.max_directories:
            problems.append(
                f"more than {limits.max_files} files or {limits.max_directories} directories "
                "(the gates copy the workspace for every case they score)"
            )
            break
    if total > limits.max_total_bytes:
        problems.append(f"{total} bytes in all, more than {limits.max_total_bytes}")
    return Scan(
        files=tuple(sorted(files)),
        directories=tuple(sorted(directories)),
        total_bytes=total,
        odd=tuple(sorted(odd)),
        problems=tuple(problems),
    )


def inventory(directory: Path, limits: WorkspaceLimits = WORKSPACE_LIMITS) -> Scan:
    """The :class:`Scan` of ``directory``, or :class:`WorkspaceError` naming what is refused."""
    scan = scan_workspace(directory, limits)
    defect = scan.defect(Path(directory).name)
    if defect:
        raise WorkspaceError(defect)
    return scan


def relative_files(directory: Path) -> list[str]:
    """Relative POSIX paths of the regular files below ``directory``, sorted, links not followed.

    Lenient: it lists what is there (a link or a special file is not listed) and never raises for
    the content; use :func:`inventory` to refuse a layout.
    """
    found: list[str] = []
    for current, names, files in os.walk(directory, followlinks=False):
        base = Path(current)
        names[:] = [n for n in names if not (base / n).is_symlink()]
        for name in files:
            path = base / name
            if path.is_file() and not path.is_symlink():
                found.append(path.relative_to(directory).as_posix())
    return sorted(found)


def parent_directories(paths: Sequence[str]) -> list[str]:
    """Every directory (relative POSIX path, no trailing slash) that holds some of ``paths``."""
    found: set[str] = set()
    for path in paths:
        found.update(
            parent.as_posix() for parent in PurePosixPath(path).parents if parent.as_posix() != "."
        )
    return sorted(found)


def _flat_files(directory: Path) -> str | None:
    """Why ``directory`` is not a nonempty tree of regular files and directories, else None.

    (The name is historical: version 1 of the contract wanted one flat directory.)
    """
    scan = scan_workspace(directory)
    defect = scan.defect(Path(directory).name)
    if defect:
        return defect
    if not scan.files:
        empty = not scan.directories
        return (
            f"{Path(directory).name} is empty"
            if empty
            else (f"{Path(directory).name} holds no regular file (directories only)")
        )
    return None


def detect_contract(root: Path) -> Contract:
    """Inspect a task directory for the artifact-scorer contract (see the module docstring)."""
    scorer = root / "tests" / "score.py"
    baseline = root / "environment" / "workspace"
    oracle = root / "solution" / "solve.sh"

    def contract(problem: str | None, *, applicable: bool = True) -> Contract:
        return Contract(applicable, problem, scorer, baseline, oracle)

    if not scorer.exists() and not baseline.exists():
        return contract(None, applicable=False)
    for path in (scorer, oracle):
        if path.is_symlink() or not path.is_file():
            return contract(f"{path.relative_to(root)} is missing or not a regular file")
    problem = _flat_files(baseline)
    if problem:
        return contract(f"environment/workspace: {problem}")
    text = oracle.read_text(encoding="utf-8", errors="replace")
    if WORKSPACE_ENV not in text:
        return contract(
            f"solution/solve.sh does not read {WORKSPACE_ENV}, so it cannot be run against a "
            "scratch workspace without touching the host"
        )
    runner = root / "tests" / "test.sh"
    if not runner.is_file() or "score.py" not in runner.read_text(
        encoding="utf-8", errors="replace"
    ):
        return contract(
            "tests/test.sh does not run tests/score.py: the scorer these gates examine is not "
            "the one that decides the reward"
        )
    return contract(None)


def diff_workspaces(before: Path, after: Path) -> tuple[list[str], list[str]]:
    """``(changed, unchanged)`` relative paths of two workspaces with the same inventory.

    Every regular file of ``before`` is listed (sorted); it is unchanged when ``after`` holds a
    regular file of that path with the same bytes.  A file only ``after`` holds is not listed (the
    callers check the inventory first).
    """
    changed, unchanged = [], []
    for name in relative_files(before):
        other = after / name
        same = (
            other.is_file()
            and not other.is_symlink()
            and other.read_bytes() == (before / name).read_bytes()
        )
        (unchanged if same else changed).append(name)
    return changed, unchanged


@dataclass
class Prepared:
    """The baseline and the oracle-solved workspace of a task, in throwaway copies.

    ``error`` is an infrastructure problem (the oracle timed out or exited non-zero on this
    host): no evidence either way.  ``problem`` is a defect of the task (the solution changed
    the inventory of artifacts).
    """

    baseline: Path | None = None
    solved: Path | None = None
    error: str | None = None
    problem: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


def run_script(script: Path, workspace: Path, *, work: Path, timeout_s: float) -> Completed:
    """Run a shell script (a solution or a negative control) against ``workspace``.

    The script sees the workspace only through ``CASCADEBENCH_WORKSPACE``; the caller has checked
    that it names the variable.
    """
    return run_bounded(
        ["bash", str(script)],
        cwd=work,
        env=_clean_env(work, **{WORKSPACE_ENV: str(workspace)}),
        timeout_s=timeout_s,
    )


def names_workspace_variable(script: Path) -> bool:
    """Whether a script reads ``CASCADEBENCH_WORKSPACE``, so that it can be redirected."""
    try:
        return WORKSPACE_ENV in script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def prepare_workspaces(contract: Contract, work: Path, *, timeout_s: float) -> Prepared:
    """Copy the baseline twice and run the reference solution on one copy.

    The solved tree must hold exactly the baseline's files and directories (relative paths): a
    solution that adds, removes or replaces one, or leaves a link or a special file, changed the
    inventory of artifacts, which is a defect of the task.
    """
    baseline, solved = work / "baseline", work / "solved"
    shutil.copytree(contract.baseline, baseline, symlinks=True)
    shutil.copytree(contract.baseline, solved, symlinks=True)
    done = run_script(contract.oracle, solved, work=work, timeout_s=timeout_s)
    prepared = Prepared(baseline=baseline, solved=solved)
    if done.timed_out:
        prepared.error = f"the reference solution did not finish within {timeout_s:.0f} s"
    elif done.returncode != 0:
        prepared.error = (
            f"the reference solution exited {done.returncode} on this host: {done.stderr_tail()}"
        )
    if prepared.error:
        return prepared
    before, after = scan_workspace(baseline), scan_workspace(solved)
    added = sorted(set(after.files) - set(before.files))
    removed = sorted(set(before.files) - set(after.files))
    new_dirs = sorted(set(after.directories) - set(before.directories))
    gone_dirs = sorted(set(before.directories) - set(after.directories))
    odd = [f"{path} ({kind})" for path, kind in after.odd]
    if added or removed or new_dirs or gone_dirs or odd or after.problems:
        shape = (
            f", directories added {new_dirs} removed {gone_dirs}" if new_dirs or gone_dirs else ""
        )
        prepared.problem = (
            "the reference solution changed the inventory of artifacts "
            f"(added {added}, removed {removed}, not regular files {sorted(odd)}{shape})"
            + (f"; {'; '.join(after.problems[:4])}" if after.problems else "")
        )
    return prepared


# =============================================================================== scoring


@dataclass(frozen=True)
class Score:
    """What the scorer said about one candidate directory."""

    reward: float | None
    metrics: dict[str, Any] | None
    error: str | None
    detail: str = ""


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite JSON constant {name}")


def score_directory(
    scorer: Path, candidate: Path, *, work: Path, reward_key: str, timeout_s: float
) -> Score:
    """Run the scorer on ``candidate``; an unusable answer is an ``error``, never a reward."""
    done = run_bounded(
        [sys.executable, "-I", "-B", str(scorer), str(candidate)],
        cwd=work,
        env=_clean_env(work),
        timeout_s=timeout_s,
    )
    if done.timed_out:
        return Score(None, None, f"timed out after {timeout_s:.0f} s")
    if done.returncode != 0:
        return Score(None, None, f"scorer exited {done.returncode}", done.stderr_tail())
    try:
        data = json.loads(done.stdout.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return Score(None, None, "scorer output is not one JSON document", done.stderr_tail())
    if not isinstance(data, dict) or reward_key not in data:
        return Score(None, None, f"scorer output has no {reward_key!r} key")
    reward = data[reward_key]
    if isinstance(reward, bool) or not isinstance(reward, (int, float)):
        return Score(None, None, "reward is not a number")
    if not math.isfinite(reward):
        return Score(None, None, "reward is not finite")
    metrics = data.get("metrics")
    return Score(float(reward), metrics if isinstance(metrics, dict) else None, None)


def moved_signals(
    perfect: Mapping[str, Any] | None,
    observed: Mapping[str, Any] | None,
    signals: Mapping[str, int],
) -> list[str]:
    """Names of the documented ``signals`` that are worse in ``observed`` than in ``perfect``.

    Only metrics present as numbers (or booleans) in both are compared; a metric the scorer does
    not report, or reports as null (an empty denominator), cannot show anything.
    """
    moved = []
    for name, direction in signals.items():
        before = (perfect or {}).get(name)
        after = (observed or {}).get(name)
        if isinstance(before, bool) and isinstance(after, bool):
            if before and not after:
                moved.append(name)
            continue
        numbers = (before, after)
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in numbers):
            continue
        if not all(math.isfinite(v) for v in numbers):
            continue
        if (after - before) * direction > 1e-12:
            moved.append(name)
    return moved
