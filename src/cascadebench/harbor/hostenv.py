"""Find where a task would read the environment of the ``harbor`` process.

Harbor's Compose process inherits the whole environment of the ``harbor``
process (docs/harbor/tasks.md 4.2), and for a paid job that environment holds
the experiment key.  A task compose file (or the experiment's Compose overlay)
that interpolates ``${NAME}`` or ``$NAME`` can therefore copy the key into a
container, the verifier or Harbor's TMPDIR; a ``${NAME}`` template in
``task.toml`` is resolved from the same environment.  The runner refuses paid
batches on such tasks and warns about them in free runs; :func:`run_job`
refuses paid jobs on them as well.

Reported (:func:`find_host_interpolation`):

* in ``task.toml``: every string value that contains ``${NAME`` (Harbor's
  template syntax), wherever it is;
* in every compose file of the task (``docker-compose.yaml``,
  ``docker-compose.yml``, ``compose.yaml``, ``compose.yml``, at any depth) and
  in ``extra_compose``: every ``${NAME`` and ``$NAME`` on a line that is not a
  comment (``$$`` is Compose's escape and is not a reference).

Not reported, in compose files only: the names Harbor itself exports to the
Compose process (:data:`HARBOR_COMPOSE_NAMES`; experiment env files may not
define them, ``cascadebench.harbor.env``) and, in a task's own compose files,
the keys of that task's ``[environment.env]`` table (Harbor passes their
values, which win over the inherited environment).  This matches the
validation gate T08b ("no host-environment templates").
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

__all__ = [
    "COMPOSE_FILE_NAMES",
    "HARBOR_COMPOSE_NAMES",
    "HostReference",
    "find_host_interpolation",
]

#: Variables Harbor 0.28.0 exports to the Compose process itself
#: (``environments/docker/compose_env.py``, ``ComposeInfraEnvVars``).
HARBOR_COMPOSE_NAMES: Final = frozenset(
    {
        "MAIN_IMAGE_NAME",
        "CONTEXT_DIR",
        "PREBUILT_IMAGE_NAME",
        "CPUS",
        "MEMORY",
        "EGRESS_CONTROL_SIDECAR_IMAGE_NAME",
        "EGRESS_CONTROL_INITIAL_NETWORK_MODE",
        "EGRESS_CONTROL_INITIAL_ALLOWED_HOSTS",
    }
)

#: File names Harbor treats as compose files.
COMPOSE_FILE_NAMES: Final = (
    "docker-compose.yaml",
    "docker-compose.yml",
    "compose.yaml",
    "compose.yml",
)

_BRACED: Final = re.compile(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)")
_BARE: Final = re.compile(r"(?<!\$)\$([A-Za-z_][A-Za-z0-9_]*)")


@dataclass(frozen=True)
class HostReference:
    """One place where a task reads a variable from Harbor's environment."""

    file: Path
    line: int | None
    name: str
    kind: str  # "task.toml", "compose" or "overlay"

    def describe(self) -> str:
        """``<file>[:<line>]: ${NAME} (<kind>)``."""
        where = f"{self.file}:{self.line}" if self.line is not None else str(self.file)
        return f"{where}: ${{{self.name}}} ({self.kind})"


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _task_toml(task_dir: Path) -> tuple[list[HostReference], set[str]]:
    """References in ``task.toml`` and the keys of its ``[environment.env]`` table."""
    path = task_dir / "task.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        # Unreadable: nothing can be shown to be safe.
        return [HostReference(path, None, f"? (task.toml unreadable: {exc})", "task.toml")], set()
    refs = [
        HostReference(path, None, name, "task.toml")
        for text in _strings(data)
        for name in _BRACED.findall(text)
    ]
    env = data.get("environment", {})
    env_table = env.get("env", {}) if isinstance(env, Mapping) else {}
    keys = {str(key) for key in env_table} if isinstance(env_table, Mapping) else set()
    return refs, keys


def _compose_refs(path: Path, allowed: frozenset[str] | set[str], kind: str) -> list[HostReference]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [HostReference(path, None, f"? (unreadable: {exc})", kind)]
    refs = []
    for number, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        for name in [*_BRACED.findall(line), *_BARE.findall(line)]:
            if name not in allowed:
                refs.append(HostReference(path, number, name, kind))
    return refs


def find_host_interpolation(
    task_dir: str | Path | None, *, extra_compose: str | Path | None = None
) -> tuple[HostReference, ...]:
    """Every place where the task (and the overlay) would read Harbor's environment.

    ``task_dir = None`` scans only ``extra_compose``.  An empty result means
    nothing is read from the host environment (under the rules of the module
    docstring).  Never raises for an unreadable file: it is reported as a
    reference, so callers refuse it.
    """
    refs: list[HostReference] = []
    if task_dir is not None:
        root = Path(task_dir)
        refs, env_keys = _task_toml(root)
        allowed_in_task = set(HARBOR_COMPOSE_NAMES) | env_keys
        for path in sorted(root.rglob("*")):
            if path.name in COMPOSE_FILE_NAMES and path.is_file():
                refs.extend(_compose_refs(path, allowed_in_task, "compose"))
    if extra_compose is not None:
        refs.extend(_compose_refs(Path(extra_compose), HARBOR_COMPOSE_NAMES, "overlay"))
    return tuple(refs)
