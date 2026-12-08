"""Shared pieces of the ``cb`` command line: exit codes, errors, paths, settings, confirmation.

Exit codes (every command):

====  ==================================================================
0     success
1     a check failed, or an operation failed (the message says what)
2     usage error (unknown option, missing argument, invalid value)
3     refused by a safety rail (paid run without authorization, template
      placeholders, budget write without a terminal or confirmation)
4     a run stopped before every unit had its outcome (resume it)
====  ==================================================================
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from collections.abc import Callable, Iterator, Mapping
from functools import wraps
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import typer

if TYPE_CHECKING:
    from cascadebench.config import Settings
    from cascadebench.runner import ExperimentSpec

__all__ = [
    "AGENT_WARNING",
    "EXIT_DISK_LOW",
    "EXIT_FAILED",
    "EXIT_INCOMPLETE",
    "EXIT_OK",
    "EXIT_REFUSED",
    "EXIT_USAGE",
    "PLACEHOLDER",
    "CliError",
    "Refused",
    "confirm_typed",
    "echo",
    "fail",
    "find_placeholders",
    "handle_errors",
    "input_path",
    "load_cli_settings",
    "load_experiment",
    "output_path",
    "rename_experiment",
    "stdin_is_tty",
    "warn",
]

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_USAGE: Final = 2
EXIT_REFUSED: Final = 3
EXIT_INCOMPLETE: Final = 4
#: ``cb run`` / ``cb resume`` stopped because free disk space fell below the floor (resumable).
EXIT_DISK_LOW: Final = 5

#: A template placeholder: ``<<FILL: what to put here>>`` (any ``<<...>>``, or a stray ``<<FILL``).
PLACEHOLDER: Final = re.compile(r"<<[^<>]*>>|<<\s*FILL", re.IGNORECASE)

#: Shown wherever ``--yes-i-am-the-user`` is offered.
AGENT_WARNING: Final = (
    "Only the budget owner may pass this, typing the command themselves. "
    "Agents and scripts written by agents must never pass it."
)


class CliError(Exception):
    """A failure the command reports as one message and an exit code."""

    def __init__(self, message: str, code: int = EXIT_FAILED) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class Refused(CliError):
    """A safety rail refused the operation (exit code 3)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, EXIT_REFUSED)


def echo(message: str = "") -> None:
    """A line on standard output."""
    typer.echo(message)


def warn(message: str) -> None:
    """A line on standard error."""
    typer.echo(message, err=True)


def fail(message: str, code: int = EXIT_FAILED) -> None:
    """Raise :class:`CliError`."""
    raise CliError(message, code)


def handle_errors[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Turn :class:`CliError` (and Ctrl-C) into a message and an exit code."""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return func(*args, **kwargs)
        except CliError as exc:
            prefix = "refused" if exc.code == EXIT_REFUSED else "error"
            warn(f"{prefix}: {exc.message}")
            raise typer.Exit(exc.code) from None
        except KeyboardInterrupt:
            warn("interrupted")
            raise typer.Exit(130) from None

    return wrapper


# --------------------------------------------------------------------------- settings and paths


def load_cli_settings() -> Settings:
    """The project settings (``cascadebench.config.load_settings``), or a clean error."""
    from cascadebench.config import ConfigError, load_settings

    try:
        return load_settings()
    except ConfigError as exc:
        raise CliError(str(exc)) from exc


def input_path(
    text: str | Path, settings: Settings | None = None, *, must_exist: bool = True
) -> Path:
    """Resolve a path the user gave for something that should already exist.

    Absolute paths are used as given.  A relative path is resolved against the
    current directory; if nothing exists there but the path exists relative to
    the repository root (``settings.root``), that is used instead, so commands
    work the same from any directory.
    """
    path = Path(text).expanduser()
    if path.is_absolute():
        resolved = path
    else:
        resolved = Path.cwd() / path
        if not resolved.exists() and settings is not None:
            candidate = settings.root / path
            if candidate.exists():
                resolved = candidate
    resolved = Path(os.path.normpath(resolved))
    if must_exist and not resolved.exists():
        raise CliError(f"{text}: no such file or directory")
    return resolved


def output_path(text: str | Path) -> Path:
    """Resolve a path the user gave for something to be written (relative to the current directory)."""
    path = Path(text).expanduser()
    return Path(os.path.normpath(path if path.is_absolute() else Path.cwd() / path))


# --------------------------------------------------------------------------- experiment specs


def _walk(value: Any, where: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _walk(item, f"{where}.{key}" if where else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk(item, f"{where}[{index}]")


def find_placeholders(data: Mapping[str, Any]) -> list[str]:
    """Every ``<<...>>`` placeholder in a parsed TOML document, as ``key: value`` lines."""
    return [f"{where}: {value}" for where, value in _walk(data, "") if PLACEHOLDER.search(value)]


def load_experiment(path: Path) -> ExperimentSpec:
    """Load an experiment spec; refuse a template whose placeholders are not filled in."""
    from cascadebench.runner import SpecError, load_spec

    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise CliError(f"cannot read experiment spec {path}: {exc}") from exc
    placeholders = find_placeholders(data)
    if placeholders:
        listing = "\n".join(f"  {item}" for item in placeholders)
        raise Refused(
            f"{path} is a TEMPLATE: {len(placeholders)} placeholder(s) are not filled in:\n"
            f"{listing}\nCopy the file, replace every <<...>> value, and validate the copy with"
            " `cb run COPY --dry-run`."
        )
    try:
        return load_spec(path)
    except SpecError as exc:
        raise CliError(f"invalid experiment spec {path}: {exc}") from exc


def rename_experiment(spec: ExperimentSpec, name: str) -> ExperimentSpec:
    """The same spec under another experiment name (validated like a loaded spec)."""
    from cascadebench.runner import ExperimentSpec

    try:
        return ExperimentSpec.model_validate({**spec.model_dump(), "name": name})
    except ValueError as exc:
        raise CliError(f"invalid experiment name {name!r}: {exc}", code=EXIT_USAGE) from exc


# --------------------------------------------------------------------------- confirmation


def stdin_is_tty() -> bool:
    """Whether standard input is a terminal (a function so tests can replace it)."""
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def confirm_typed(expected: str, *, what: str, yes_i_am_the_user: bool) -> None:
    """Require the person at the keyboard to type ``expected``.

    Standard input must be a terminal.  ``yes_i_am_the_user`` allows a
    non-terminal standard input (the budget owner scripting the command
    themselves), but the confirmation line is still read from it and must
    match.  Raises :class:`Refused` otherwise.
    """
    if not stdin_is_tty() and not yes_i_am_the_user:
        raise Refused(
            "standard input is not a terminal, so nobody can confirm this interactively."
            " Nothing was written. Run the command yourself in a terminal."
            f" (--yes-i-am-the-user lifts this check. {AGENT_WARNING})"
        )
    typer.echo(
        f"To confirm, type {what} exactly ({expected}) and press Enter: ", err=True, nl=False
    )
    line = sys.stdin.readline()
    if not line:
        raise Refused("no confirmation was typed")
    if line.rstrip("\r\n") != expected:
        raise Refused(f"the confirmation did not match {what}; nothing was written")
