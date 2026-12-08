"""The environment a Harbor process is started with: built from scratch, never inherited.

Harbor and the agents it runs act on ambient variables that are recorded
nowhere (docs/harbor/agents.md section 1, findings 3 to 6): a developer's
``ANTHROPIC_API_KEY``, ``CLAUDE_CODE_OAUTH_TOKEN``, ``ANTHROPIC_BASE_URL`` or
``OPENAI_BASE_URL`` would silently change who pays and where requests go.  So
:func:`build_child_env` copies nothing from the parent except

* ``HOME``, ``PATH``, ``LANG``, ``TERM`` (with safe defaults for the last two),
* every ``DOCKER_*`` variable that is set (so the Docker CLI reaches the same
  engine), except names that look like credentials (``DOCKER_TOKEN``,
  ``DOCKER_PASSWORD``, ...),

and adds

* ``TMPDIR`` = the caller's directory (Harbor and Compose put per-trial files
  there; the default ``/tmp`` is a shared RAM disk here, jobs.md P25),
* ``HARBOR_TELEMETRY=0`` and ``LITELLM_LOCAL_MODEL_COST_MAP=True``,
* for paid runs only, the **allow-listed** variables of the experiment's env
  file: the ``api_key_name`` of each paid agent plus the names the experiment
  lists explicitly (``env_allow``).  Every other variable of the file is
  ignored, with a warning that names it (never its value).

The env file is parsed here, not sourced by a shell: only literal
``KEY=value`` lines are accepted, and names that Harbor or Claude Code would
act on implicitly are refused (:data:`FORBIDDEN_ENV_FILE_NAMES`), as are the
names Harbor exports to its Compose process (a task may interpolate those).
The model key must live under a non-standard name and be selected with
``api_key_name``.  ``scripts/with_experiment_env.sh`` builds the same
environment for manual use (``--allow NAME`` for each name to pass).
"""

from __future__ import annotations

import logging
import os
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final

from cascadebench.harbor.hostenv import HARBOR_COMPOSE_NAMES

__all__ = [
    "BASE_VARIABLES",
    "FORBIDDEN_ENV_FILE_NAMES",
    "EnvFileError",
    "build_child_env",
    "parse_env_file",
    "select_env_values",
]

_LOG = logging.getLogger(__name__)

#: Variables copied from the parent environment (the only ones besides ``DOCKER_*``).
BASE_VARIABLES: Final = ("HOME", "PATH", "LANG", "TERM")

#: Names an experiment env file may not define.  They either replace something the
#: launcher sets itself, or are read implicitly by Harbor, Claude Code, LiteLLM or
#: Python, so defining them would bypass the selection-by-name rule.
FORBIDDEN_ENV_FILE_NAMES: Final = frozenset(
    {
        # set by the launcher
        "HOME",
        "PATH",
        "LANG",
        "TERM",
        "TMPDIR",
        "HARBOR_TELEMETRY",
        "LITELLM_LOCAL_MODEL_COST_MAP",
        # credentials and endpoints that agents pick up without being asked (agents.md 4.7, 5.4)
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
        # either one switches Harbor's claude-code to the Bedrock route, billed to an AWS account
        # (harbor agents/installed/claude_code.py:274-280, 2407-2439)
        "AWS_BEARER_TOKEN_BEDROCK",
        "CLAUDE_CODE_USE_BEDROCK",
        # ... and what that route reads (claude_code.py:2416-2435): AWS credentials and regions
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_PROFILE",
        "AWS_REGION",
        "ANTHROPIC_SMALL_FAST_MODEL_AWS_REGION",
        # Vertex / Google Cloud routes (Claude Code's own Vertex switch, and what Harbor's
        # agent_auth_resolution.py and LiteLLM read for Gemini / Vertex AI): billing elsewhere
        "CLAUDE_CODE_USE_VERTEX",
        "ANTHROPIC_VERTEX_PROJECT_ID",
        "CLOUD_ML_REGION",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_LOCATION",
        "GOOGLE_GENAI_USE_VERTEXAI",
        "VERTEXAI_PROJECT",
        "VERTEXAI_LOCATION",
        # Claude Code tuning that Harbor turns into flags without recording it (agents.md 4.3)
        "CLAUDE_CODE_EFFORT_LEVEL",
        "CLAUDE_CODE_MAX_TURNS",
        "MAX_THINKING_TOKENS",
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
        "CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING",
        # code injection into the Harbor process
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONHOME",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        # exported by Harbor to its Compose process; task compose files may interpolate them,
        # so they must never carry anything from the env file (cascadebench.harbor.hostenv)
        *HARBOR_COMPOSE_NAMES,
    }
)

_NAME: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_UNSAFE_UNQUOTED: Final = re.compile(r"[\s\"'`$\\;&|<>()#]")
#: ``DOCKER_*`` names that look like credentials are not copied (the Docker CLI reads none
#: of them; a registry token or password must not reach Harbor and its Compose files).
_CREDENTIAL_NAME: Final = re.compile(
    r"KEY|SECRET|TOKEN|PASSWORD|PASSPHRASE|CREDENTIAL|AUTH", re.IGNORECASE
)


class EnvFileError(ValueError):
    """The experiment env file is missing, malformed, or defines a forbidden name."""


def _parse_value(raw: str, where: str) -> str:
    if raw.startswith("'"):
        if len(raw) < 2 or not raw.endswith("'") or "'" in raw[1:-1]:
            raise EnvFileError(f"{where}: unterminated or nested single quote")
        return raw[1:-1]
    if raw.startswith('"'):
        body = raw[1:-1]
        if len(raw) < 2 or not raw.endswith('"') or any(ch in body for ch in '"$`\\'):
            raise EnvFileError(
                f"{where}: double-quoted values may not contain quotes, $, backquotes or"
                " backslashes (use single quotes for a literal value)"
            )
        return body
    if _UNSAFE_UNQUOTED.search(raw):
        raise EnvFileError(
            f"{where}: an unquoted value may only hold plain characters; quote it with ''"
        )
    return raw


def parse_env_file(path: str | os.PathLike[str]) -> dict[str, str]:
    """Read ``KEY=value`` lines from an experiment env file.

    Accepted: blank lines, ``#`` comment lines, an optional ``export`` prefix,
    and values that are plain, ``'single-quoted'`` (literal) or
    ``"double-quoted"`` without expansions.  Anything a shell would expand or
    split is refused, so the result equals what ``set -a; . FILE`` would
    export.  A name may appear once.

    Raises:
        EnvFileError: The file is missing or unreadable, a line is malformed,
            a name repeats, or a name is in :data:`FORBIDDEN_ENV_FILE_NAMES`
            or starts with ``DOCKER_``.
    """
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise EnvFileError(f"cannot read env file {file}: {exc}") from exc
    values: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        where = f"{file}:{number}"
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[len("export ") :].lstrip()
        name, sep, raw = stripped.partition("=")
        if not sep or not _NAME.fullmatch(name):
            raise EnvFileError(f"{where}: expected NAME=value")
        if name in FORBIDDEN_ENV_FILE_NAMES or name.startswith("DOCKER_"):
            raise EnvFileError(
                f"{where}: {name} may not be set in an experiment env file; store the key under"
                " a project-specific name and select it with api_key_name"
            )
        if name in values:
            raise EnvFileError(f"{where}: {name} is defined twice")
        values[name] = _parse_value(raw, where)
    return values


def select_env_values(
    values: Mapping[str, str], allow: Iterable[str]
) -> tuple[dict[str, str], tuple[str, ...]]:
    """Split parsed env-file ``values`` into ``(allowed values, ignored names)``.

    Only names in ``allow`` pass; the ignored names are returned sorted (names
    only, so they can be reported without the values).
    """
    allowed = set(allow)
    selected = {name: value for name, value in values.items() if name in allowed}
    ignored = tuple(sorted(name for name in values if name not in allowed))
    return selected, ignored


def build_child_env(
    *,
    tmp_dir: str | os.PathLike[str],
    env_file: str | os.PathLike[str] | None = None,
    parent_env: Mapping[str, str] | None = None,
    extra_path: str | os.PathLike[str] | None = None,
    env_allow: Iterable[str] = (),
    extra_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return the complete environment for a Harbor process.

    Args:
        tmp_dir: Becomes ``TMPDIR``; made absolute.
        env_file: The experiment's secrets file (paid runs only).  The whole
            file is validated by :func:`parse_env_file`; only the variables
            named in ``env_allow`` are added.
        parent_env: The environment to take ``HOME``, ``PATH``, ``LANG``,
            ``TERM`` and ``DOCKER_*`` (credential-like names excepted) from
            (default ``os.environ``).
        extra_path: A directory put in front of ``PATH`` if it is not on it
            already (the directory of the ``harbor`` executable).
        env_allow: The names that may pass from ``env_file`` (an allow-list;
            default: none).  Every other variable of the file is ignored and
            named in a logged warning.
        extra_env: Further variables to add, by name: the literal dummy key of a local
            route (``CB_LOCAL_*``) and the gateway's per-run token.  Names that the
            experiment env file may not define (:data:`FORBIDDEN_ENV_FILE_NAMES`, ``DOCKER_*``)
            and names the launcher sets itself are refused, so this can never become a way
            to inject a provider key or an endpoint.

    Raises:
        EnvFileError: See :func:`parse_env_file`.
    """
    parent = os.environ if parent_env is None else parent_env
    env: dict[str, str] = {}
    home = parent.get("HOME")
    if not home:
        home = str(Path.home())
    env["HOME"] = home
    path = parent.get("PATH") or os.defpath
    if extra_path is not None:
        first = str(Path(extra_path).absolute())
        if first not in path.split(os.pathsep):
            path = first + os.pathsep + path
    env["PATH"] = path
    env["LANG"] = parent.get("LANG") or "C.UTF-8"
    env["TERM"] = parent.get("TERM") or "dumb"
    for name, value in parent.items():
        if name.startswith("DOCKER_") and not _CREDENTIAL_NAME.search(name):
            env[name] = value
    env["TMPDIR"] = str(Path(tmp_dir).absolute())
    env["HARBOR_TELEMETRY"] = "0"
    env["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    if env_file is not None:
        selected, ignored = select_env_values(parse_env_file(env_file), env_allow)
        if ignored:
            _LOG.warning(
                "env file %s: ignoring %d variable(s) that are not allow-listed: %s",
                env_file,
                len(ignored),
                ", ".join(ignored),
            )
        env.update(selected)
    for name, value in (extra_env or {}).items():
        if (
            not _NAME.fullmatch(name)
            or name in FORBIDDEN_ENV_FILE_NAMES
            or name.startswith("DOCKER_")
            or name in env
        ):
            raise EnvFileError(
                f"{name!r} may not be added to Harbor's environment as an extra variable"
            )
        if not isinstance(value, str) or not value or any(ch in value for ch in "\n\r\0"):
            raise EnvFileError(f"the value of the extra variable {name} must be a one-line string")
        env[name] = value
    return env


def harbor_bin_dir() -> Path:
    """Directory of the running interpreter, where the venv's ``harbor`` script lives."""
    return Path(sys.executable).parent
