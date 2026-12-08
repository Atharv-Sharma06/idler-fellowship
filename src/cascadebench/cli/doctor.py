"""``cb doctor``: a health check that runs in seconds.

Each check yields ``ok``, ``warn`` or ``fail``; any ``fail`` makes the command
exit 1.  Environment variables that look like credentials are reported by
name only; their values are never read into the report.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from cascadebench.cli.cleanup import (
    DEFAULT_MIN_AGE_S,
    LeftoverScan,
    scan_leftovers,
    uninspected_text,
)

if TYPE_CHECKING:
    from cascadebench.config import Settings

__all__ = [
    "DEVELOPER_CREDENTIAL_NAMES",
    "EXPECTED_ENV",
    "HARBOR_PIN",
    "Check",
    "credential_names",
    "env_file_names",
    "run_checks",
]

#: The Harbor version the experimental record is pinned to (pyproject.toml).
HARBOR_PIN: Final = "0.28.0"
#: What ``scripts/env.sh`` exports.
EXPECTED_ENV: Final = {"HARBOR_TELEMETRY": "0", "LITELLM_LOCAL_MODEL_COST_MAP": "True"}
GIB: Final = 1024**3

#: Variables Harbor, Claude Code or LiteLLM act on implicitly (docs/harbor/agents.md 1, 4.7, 5.4).
DEVELOPER_CREDENTIAL_NAMES: Final = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_API_BASE",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_FORCE_OAUTH",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "HARBOR_API_KEY",
        "AWS_BEARER_TOKEN_BEDROCK",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_EFFORT_LEVEL",
        "CLAUDE_CODE_MAX_TURNS",
        "MAX_THINKING_TOKENS",
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
        "CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "HF_TOKEN",
        "HUGGING_FACE_HUB_TOKEN",
    }
)
_SECRET_SUFFIX: Final = re.compile(
    r"(_API_KEY|_APIKEY|_TOKEN|_SECRET|_SECRET_KEY|_PASSWORD|_ACCESS_KEY|_ACCESS_KEY_ID)$"
)
_NOT_SECRETS: Final = frozenset({"SSH_AUTH_SOCK", "GPG_AGENT_INFO", "XAUTHORITY"})
_ENV_NAME: Final = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=")

Runner = Callable[[Sequence[str], float], tuple[int, str, str]]


@dataclass(frozen=True)
class Check:
    """One finding of ``cb doctor``."""

    name: str
    status: str  # ok | warn | fail
    message: str


def _run(argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
    try:
        done = subprocess.run(
            list(argv),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout:g} s"
    return done.returncode, done.stdout, done.stderr


def env_file_names(path: Path) -> list[str]:
    """Variable names defined in an env file (values are not kept)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    names = []
    for line in text.splitlines():
        match = _ENV_NAME.match(line)
        if match and not line.lstrip().startswith("#"):
            names.append(match.group(1))
    return names


def credential_names(environ: Mapping[str, str]) -> list[str]:
    """Names in ``environ`` that are, or look like, credentials or agent tuning (sorted)."""
    found = set()
    for name in environ:
        if name in _NOT_SECRETS:
            continue
        if name in DEVELOPER_CREDENTIAL_NAMES or _SECRET_SUFFIX.search(name.upper()):
            found.add(name)
    return sorted(found)


def _gib(value: int) -> str:
    return f"{value / GIB:.1f} GiB"


def _disk(name: str, path: Path, fail_gib: float, warn_gib: float) -> Check:
    try:
        free = shutil.disk_usage(path).free
    except OSError as exc:
        return Check(name, "fail", f"cannot read free space of {path}: {exc}")
    if free < fail_gib * GIB:
        return Check(name, "fail", f"{path}: only {_gib(free)} free (minimum {fail_gib:g} GiB)")
    if free < warn_gib * GIB:
        return Check(name, "warn", f"{path}: {_gib(free)} free (below {warn_gib:g} GiB)")
    return Check(name, "ok", f"{path}: {_gib(free)} free")


def _leftover_checks(scan: LeftoverScan) -> list[Check]:
    if scan.docker_error is not None:
        checks = [Check("harbor.orphans", "warn", f"not checked: {scan.docker_error}")]
        if scan.uninspected:
            checks.append(
                Check(
                    "harbor.uninspected",
                    "warn",
                    uninspected_text(scan.uninspected, scan.uninspected_examples),
                )
            )
        return checks
    orphans = scan.removable_projects()
    in_use = [p for p in scan.projects if p.verdict in ("in-use", "too-young")]
    unmatched = [p for p in scan.projects if p.verdict == "unmatched"]
    foreign = [p for p in scan.projects if p.verdict == "foreign"]
    tail = f"; {len(in_use)} in use by running jobs; {len(foreign)} not this project's"
    # With skipped paths "nothing found" is not "clean": the checks say so and are not `ok`.
    partial = (
        f"; INCOMPLETE: {uninspected_text(scan.uninspected)}, see harbor.uninspected"
        if scan.uninspected
        else ""
    )
    clean = "warn" if scan.uninspected else "ok"
    found = " found" if scan.uninspected else ""
    checks = []
    if orphans or unmatched:
        names = ", ".join(p.project.name for p in [*orphans, *unmatched][:6])
        checks.append(
            Check(
                "harbor.orphans",
                "warn",
                f"{len(orphans)} orphaned and {len(unmatched)} unmatched Compose project(s) of this"
                f" project ({names}){tail}{partial}. Inspect with `cb cleanup --dry-run`.",
            )
        )
    else:
        checks.append(
            Check("harbor.orphans", clean, f"no orphaned Compose project{found}{tail}{partial}")
        )
    stale = scan.stale_temp_dirs
    if stale:
        checks.append(
            Check(
                "harbor.temp_dirs",
                "warn",
                f"{len(stale)} stale Harbor temp dir(s), e.g. {stale[0].path}{partial}; see"
                " `cb cleanup --dry-run`",
            )
        )
    else:
        checks.append(
            Check(
                "harbor.temp_dirs",
                clean,
                f"no stale Harbor temp dir of this project{found}{partial}",
            )
        )
    if scan.uninspected:
        checks.append(
            Check(
                "harbor.uninspected",
                "warn",
                uninspected_text(scan.uninspected, scan.uninspected_examples)
                + ". Orphans or stale temp dirs below them, if any, were not looked for; the"
                " usual cause is a directory nested past the path limit or one that is not"
                " searchable (the paths above are the first of them).",
            )
        )
    return checks


def run_checks(
    settings: Settings,
    *,
    environ: Mapping[str, str] | None = None,
    runner: Runner = _run,
    docker_timeout: float = 15.0,
    min_free_repo_gib: float = 5.0,
    warn_free_repo_gib: float = 50.0,
    min_free_tmp_gib: float = 1.0,
    warn_free_tmp_gib: float = 4.0,
    check_leftovers: bool = True,
    scan: Callable[[], LeftoverScan] | None = None,
) -> list[Check]:
    """Every ``cb doctor`` check, in display order."""
    env = os.environ if environ is None else environ
    root = settings.root
    checks: list[Check] = [
        Check(
            "settings",
            "ok",
            f"repository {root}; concurrency.trials = {settings.concurrency.trials};"
            f" jobs directory {settings.paths.jobs}",
        )
    ]
    py = sys.version_info
    checks.append(
        Check(
            "python",
            "ok" if (py.major, py.minor) == (3, 13) else "warn",
            f"Python {py.major}.{py.minor}.{py.micro} at {sys.executable}",
        )
    )

    # ---- Docker
    code, out, err = runner(["docker", "info", "--format", "{{.ServerVersion}}"], docker_timeout)
    docker_ok = code == 0 and bool(out.strip())
    if docker_ok:
        checks.append(Check("docker", "ok", f"Docker Engine {out.strip()} is reachable"))
        code, out, err = runner(["docker", "compose", "version", "--short"], docker_timeout)
        checks.append(
            Check("docker.compose", "ok", f"Docker Compose {out.strip()}")
            if code == 0
            else Check(
                "docker.compose", "fail", f"docker compose is not usable: {err.strip()[:200]}"
            )
        )
    else:
        detail = (err or out).strip().splitlines()
        checks.append(
            Check(
                "docker",
                "fail",
                "Docker is not reachable"
                + (f": {detail[-1][:200]}" if detail else "")
                + " (start Docker Desktop on Windows)",
            )
        )

    # ---- Harbor
    from cascadebench.harbor import harbor_version, resolve_harbor_bin

    version = harbor_version()
    if version == HARBOR_PIN:
        checks.append(Check("harbor.version", "ok", f"Harbor {version} (pinned {HARBOR_PIN})"))
    else:
        checks.append(
            Check(
                "harbor.version",
                "fail",
                f"Harbor {version or 'is not installed'}; the project is pinned to {HARBOR_PIN}"
                " (run `uv sync`)",
            )
        )
    try:
        checks.append(Check("harbor.bin", "ok", resolve_harbor_bin()))
    except FileNotFoundError as exc:
        checks.append(Check("harbor.bin", "fail", str(exc)))

    # ---- environment of this shell
    for name, wanted in EXPECTED_ENV.items():
        value = env.get(name)
        if value == wanted:
            checks.append(Check(f"env.{name}", "ok", f"{name}={wanted}"))
        else:
            shown = "unset" if value is None else f"set to {value!r}"
            checks.append(
                Check(
                    f"env.{name}",
                    "fail",
                    f"{name} is {shown}, expected {wanted!r}: run `source scripts/env.sh`"
                    " (cb gives Harbor a clean environment, but manual harbor commands in this"
                    " shell would not be covered)",
                )
            )
    if env.get("CASCADEBENCH_ROOT"):
        checks.append(Check("env.CASCADEBENCH_ROOT", "ok", env["CASCADEBENCH_ROOT"]))
    else:
        checks.append(Check("env.CASCADEBENCH_ROOT", "warn", "unset; run `source scripts/env.sh`"))

    experiment_file = root / ".env.experiment"
    experiment_names = set(env_file_names(experiment_file))
    experiment_names |= {
        name for name in env if name.startswith("CASCADEBENCH_") and _SECRET_SUFFIX.search(name)
    }
    leaked = sorted(name for name in experiment_names if name in env)
    if leaked:
        checks.append(
            Check(
                "credentials.experiment",
                "fail",
                "experiment key variable(s) visible in this shell: "
                + ", ".join(leaked)
                + ". The experiment key must stay in .env.experiment and reach Harbor only"
                " through the runner; unset it here.",
            )
        )
    else:
        checks.append(
            Check("credentials.experiment", "ok", "no experiment key variable in this shell")
        )
    developer = [name for name in credential_names(env) if name not in experiment_names]
    if developer:
        checks.append(
            Check(
                "credentials.developer",
                "warn",
                "credential-like variable(s) in this shell (names only): "
                + ", ".join(developer)
                + ". cb never passes them to Harbor; a manual harbor command would.",
            )
        )
    else:
        checks.append(
            Check("credentials.developer", "ok", "no credential-like variable in this shell")
        )
    if experiment_file.exists():
        mode = experiment_file.stat().st_mode & 0o777
        checks.append(
            Check(
                "credentials.env_file",
                "ok" if mode & 0o077 == 0 else "warn",
                f"{experiment_file} mode {mode:04o}"
                + ("" if mode & 0o077 == 0 else " (expected 0600)"),
            )
        )
    if (root / ".env.local").exists():
        checks.append(
            Check(
                "credentials.env_local",
                "warn",
                f"{root / '.env.local'} exists; Harbor loads .env.local from its working"
                " directory (cb starts Harbor elsewhere, but manual runs from the root would read it)",
            )
        )

    # ---- disk
    checks.append(_disk("disk.repository", root, min_free_repo_gib, warn_free_repo_gib))
    checks.append(_disk("disk.tmp", Path("/tmp"), min_free_tmp_gib, warn_free_tmp_gib))
    if env.get("TMPDIR") and Path(env["TMPDIR"]).is_dir():
        checks.append(
            _disk("disk.tmpdir", Path(env["TMPDIR"]), min_free_tmp_gib, warn_free_tmp_gib)
        )

    # ---- leftovers
    if check_leftovers and docker_ok:
        result = (
            scan()
            if scan is not None
            else scan_leftovers(
                root,
                [settings.paths.jobs, root / ".scratch"],
                min_age_s=DEFAULT_MIN_AGE_S,
            )
        )
        checks.extend(_leftover_checks(result))
    elif check_leftovers:
        checks.append(Check("harbor.orphans", "warn", "not checked: Docker is not reachable"))
    return checks
