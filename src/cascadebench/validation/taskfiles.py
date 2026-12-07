"""A read-only, parsed view of one task directory for the static gates.

Everything is read lazily and at most once.  Parsing problems are recorded,
never raised, so that each gate can report the problem it is about and the
other gates can still run.
"""

from __future__ import annotations

import functools
import re
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml

from cascadebench.validation import _harbor

__all__ = ["DockerInstruction", "TaskFiles", "dockerfile_instructions", "get_path"]

COMPOSE_NAMES: Final = ("docker-compose.yaml", "docker-compose.yml", "compose.yaml", "compose.yml")


@dataclass(frozen=True, slots=True)
class DockerInstruction:
    """One logical Dockerfile instruction (continuation lines joined)."""

    line: int
    keyword: str
    args: str


_PARSER_DIRECTIVE: Final = re.compile(r"^#\s*([A-Za-z][A-Za-z0-9_-]*)\s*=\s*(\S*)\s*$")


def _escape_character(lines: list[str]) -> str:
    """The escape character set by a parser directive (Docker reads them only at the top)."""
    escape = "\\"
    for raw in lines:
        match = _PARSER_DIRECTIVE.match(raw.strip())
        if match is None:  # the first comment, blank line or instruction ends the directives
            break
        if match.group(1).lower() == "escape" and match.group(2) in ("\\", "`"):
            escape = match.group(2)
    return escape


def dockerfile_instructions(text: str) -> list[DockerInstruction]:
    """Split a Dockerfile into logical instructions; comments and blank lines are dropped.

    Handles line continuations with the escape character (backslash, or the
    one a leading ``# escape=`` parser directive sets) and comment lines inside
    a continued instruction.  Heredocs are not expanded; their bodies are kept
    in the arguments of the instruction that opens them.
    """
    lines = text.splitlines()
    escape = _escape_character(lines)
    instructions: list[DockerInstruction] = []
    buffer: list[str] = []
    start = 0
    for number, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not buffer and (not stripped or stripped.startswith("#")):
            continue
        if buffer and stripped.startswith("#"):
            continue
        if not buffer:
            start = number
        if stripped.endswith(escape):
            buffer.append(stripped[:-1])
            continue
        buffer.append(stripped)
        joined = " ".join(part.strip() for part in buffer if part.strip())
        buffer = []
        keyword, _, args = joined.partition(" ")
        instructions.append(DockerInstruction(start, keyword.upper(), args.strip()))
    if buffer:
        joined = " ".join(part.strip() for part in buffer if part.strip())
        keyword, _, args = joined.partition(" ")
        instructions.append(DockerInstruction(start, keyword.upper(), args.strip()))
    return instructions


def get_path(data: Any, *keys: str | int) -> Any:
    """``data[k1][k2]...`` or None when any step is missing."""
    current = data
    for key in keys:
        if isinstance(key, int):
            if not isinstance(current, list) or key >= len(current):
                return None
        elif not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]
    return current


_COMMENT_RE: Final = re.compile(r"^\s*#")


class TaskFiles:
    """Parsed view of a task directory."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.dir_name = self.root.name

    # ------------------------------------------------------------------ raw files
    def exists(self, relative: str) -> bool:
        return (self.root / relative).exists()

    def read_bytes(self, relative: str) -> bytes | None:
        try:
            return (self.root / relative).read_bytes()
        except OSError:
            return None

    def read_text(self, relative: str) -> str | None:
        data = self.read_bytes(relative)
        if data is None:
            return None
        return data.decode("utf-8", errors="replace")

    def files_under(self, relative: str) -> list[str]:
        """Relative POSIX paths of the regular files below ``relative`` (sorted)."""
        base = self.root / relative
        if not base.is_dir():
            return []
        found = [
            path.relative_to(self.root).as_posix()
            for path in base.rglob("*")
            if path.is_file() and not path.is_symlink()
        ]
        return sorted(found)

    # ------------------------------------------------------------------ task.toml
    @functools.cached_property
    def _toml(self) -> tuple[dict[str, Any] | None, str | None]:
        text = self.read_text("task.toml")
        if text is None:
            return None, "task.toml is missing"
        try:
            return tomllib.loads(text), None
        except tomllib.TOMLDecodeError as exc:
            return None, f"task.toml is not valid TOML: {exc}"

    @property
    def raw(self) -> dict[str, Any] | None:
        """task.toml as parsed by ``tomllib`` (None if missing or malformed)."""
        return self._toml[0]

    @property
    def toml_error(self) -> str | None:
        return self._toml[1]

    @functools.cached_property
    def _config(self) -> tuple[Any | None, str | None]:
        if self.raw is None:
            return None, self.toml_error
        return _harbor.validate_task_config(self.raw)

    @property
    def config(self) -> Any | None:
        """task.toml validated by Harbor's ``TaskConfig`` (None if invalid)."""
        return self._config[0]

    @property
    def config_error(self) -> str | None:
        return self._config[1]

    @property
    def step_names(self) -> list[str]:
        steps = get_path(self.raw, "steps")
        if not isinstance(steps, list):
            return []
        return [str(step.get("name")) for step in steps if isinstance(step, Mapping)]

    @property
    def is_multi_step(self) -> bool:
        return bool(self.step_names)

    @property
    def task_name(self) -> str | None:
        name = get_path(self.raw, "task", "name")
        return name if isinstance(name, str) else None

    @property
    def docker_image(self) -> str | None:
        image = get_path(self.raw, "environment", "docker_image")
        return image if isinstance(image, str) else None

    def artifact_sources(self) -> list[str]:
        """Container paths of every declared artifact (task level and steps)."""
        entries: list[Any] = list(get_path(self.raw, "artifacts") or [])
        for index in range(len(self.step_names)):
            entries += list(get_path(self.raw, "steps", index, "artifacts") or [])
        sources = []
        for entry in entries:
            if isinstance(entry, str):
                sources.append(entry)
            elif isinstance(entry, Mapping) and isinstance(entry.get("source"), str):
                sources.append(entry["source"])
        return sources

    # ------------------------------------------------------------------ verification layout
    def verifier_tables(self) -> list[tuple[str, Mapping[str, Any]]]:
        """``("verifier", table)`` plus ``("steps[i].verifier", table)`` for each step."""
        tables: list[tuple[str, Mapping[str, Any]]] = [
            ("verifier", get_path(self.raw, "verifier") or {})
        ]
        for index in range(len(self.step_names)):
            tables.append(
                (f"steps[{index}].verifier", get_path(self.raw, "steps", index, "verifier") or {})
            )
        return tables

    def test_dirs(self) -> list[str]:
        """``tests`` plus ``steps/<name>/tests`` for steps that have one."""
        dirs = ["tests"] if (self.root / "tests").is_dir() else []
        for name in self.step_names:
            if (self.root / "steps" / name / "tests").is_dir():
                dirs.append(f"steps/{name}/tests")
        return dirs

    def solution_dirs(self) -> list[str]:
        dirs = ["solution"] if (self.root / "solution").is_dir() else []
        for name in self.step_names:
            if (self.root / "steps" / name / "solution").is_dir():
                dirs.append(f"steps/{name}/solution")
        return dirs

    def test_scripts(self) -> list[str]:
        return [f"{d}/test.sh" for d in self.test_dirs() if (self.root / d / "test.sh").is_file()]

    def solve_scripts(self) -> list[str]:
        return [
            f"{d}/solve.sh" for d in self.solution_dirs() if (self.root / d / "solve.sh").is_file()
        ]

    def shell_scripts(self) -> list[str]:
        """Every ``*.sh`` under tests/, solution/ and steps/."""
        found: list[str] = []
        for base in ("tests", "solution", "steps"):
            found += [p for p in self.files_under(base) if p.endswith(".sh")]
        return sorted(set(found))

    def instruction_files(self) -> list[str]:
        if self.is_multi_step:
            return [f"steps/{name}/instruction.md" for name in self.step_names]
        return ["instruction.md"]

    # ------------------------------------------------------------------ images
    def compose_files(self) -> list[str]:
        """Compose files Harbor may merge: environment/, tests/, steps/*/tests/."""
        found = []
        for base in ["environment", *self.test_dirs()]:
            for name in COMPOSE_NAMES:
                if (self.root / base / name).is_file():
                    found.append(f"{base}/{name}")
        return found

    def dockerfiles(self) -> list[str]:
        found = []
        for base in ["environment", *self.test_dirs()]:
            if (self.root / base / "Dockerfile").is_file():
                found.append(f"{base}/Dockerfile")
        return found

    def compose_data(self, relative: str) -> tuple[Any | None, str | None]:
        text = self.read_text(relative)
        if text is None:
            return None, f"{relative} is missing"
        try:
            return yaml.safe_load(text) or {}, None
        except yaml.YAMLError as exc:
            return None, f"{relative} is not valid YAML: {exc}"

    def build_contexts(self) -> list[str]:
        """Directories Docker receives as build contexts.

        ``environment/`` when Harbor builds the agent image from its
        Dockerfile (no prebuilt ``docker_image``), and each tests directory
        that has its own Dockerfile or compose file (a bundled verifier image).
        """
        contexts = []
        if (self.root / "environment" / "Dockerfile").is_file() and not self.docker_image:
            contexts.append("environment")
        for base in self.test_dirs():
            if (self.root / base / "Dockerfile").is_file() or any(
                (self.root / base / name).is_file() for name in COMPOSE_NAMES
            ):
                contexts.append(base)
        return contexts

    # ------------------------------------------------------------------ script lines
    def code_lines(self, relative: str) -> Iterator[tuple[int, str]]:
        """``(line number, text)`` of non-comment, non-blank lines of a script."""
        text = self.read_text(relative) or ""
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip() or _COMMENT_RE.match(line):
                continue
            yield number, line
