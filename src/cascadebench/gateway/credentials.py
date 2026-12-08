"""Handling of the real provider key and of the per-run client token.

The real key is read **only inside the gateway process**, from a file or from a named
environment variable, wrapped in :class:`Secret`, and revealed at the single place that builds
the upstream request headers.  This module guarantees the negative properties:

* ``repr``, ``str`` and ``format`` of a :class:`Secret` never show the value;
* a :class:`Secret` cannot be pickled, copied into a dict by accident or compared by ``==`` to
  a string (comparison is constant-time, and only between secrets);
* a :class:`Scrubber` removes the value (also in its JSON-escaped and URL-quoted spellings)
  from every text and byte string that leaves the gateway: log lines, error messages and
  response bodies.

What it cannot do: another process of the same operating-system user can read the key file or
``/proc/<pid>/environ`` of the gateway.  See the threat model in docs/GATEWAY.md.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final, NoReturn
from urllib.parse import quote

from cascadebench.gateway.errors import ConfigError

__all__ = [
    "REDACTED",
    "Scrubber",
    "Secret",
    "generate_token",
    "load_api_key",
    "read_token_file",
    "write_token_file",
]

REDACTED: Final = "[REDACTED]"
_MIN_SECRET_CHARS: Final = 8
_MAX_SECRET_CHARS: Final = 1024
_PRINTABLE_ASCII: Final = re.compile(r"[\x21-\x7e]+")


class Secret:
    """A string that refuses to be printed, logged, pickled or compared to plain text."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError("a Secret wraps a str")
        if not (_MIN_SECRET_CHARS <= len(value) <= _MAX_SECRET_CHARS):
            raise ConfigError(
                f"a credential must have between {_MIN_SECRET_CHARS} and {_MAX_SECRET_CHARS} "
                "characters"
            )
        if _PRINTABLE_ASCII.fullmatch(value) is None:
            raise ConfigError("a credential must be printable ASCII without white space")
        object.__setattr__(self, "_value", value)

    def reveal(self) -> str:
        """Return the value.  Call this only where the upstream request is built."""
        return str(object.__getattribute__(self, "_value"))

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("a Secret is immutable")

    def __repr__(self) -> str:
        return "Secret(<redacted>)"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return "<redacted>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("a Secret must not be pickled or copied")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Secret):
            return NotImplemented
        return hmac.compare_digest(self.reveal().encode(), other.reveal().encode())

    __hash__ = None  # type: ignore[assignment]


def _owner_only(path: Path, what: str) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise ConfigError(
            f"{what} {path} is accessible to other users (mode {mode:04o}); "
            f"restrict it first: chmod 600 {path}"
        )


def load_api_key(
    *,
    file: Path | None = None,
    env: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Secret:
    """Read the provider key from ``file`` (mode 0600 required) or from the variable ``env``.

    Exactly one source must be given.  Errors name the file or variable, never the value.
    """
    if (file is None) == (env is None):
        raise ConfigError("name exactly one of api_key_file and api_key_env")
    if file is not None:
        path = Path(file)
        try:
            _owner_only(path, "the API key file")
            text = path.read_text(encoding="ascii")
        except FileNotFoundError:
            raise ConfigError(f"the API key file {path} does not exist") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(
                f"the API key file {path} cannot be read as ASCII text ({type(exc).__name__})"
            ) from None
        return Secret(text.strip())
    source = os.environ if environ is None else environ
    value = source.get(str(env))
    if value is None or not value.strip():
        raise ConfigError(f"the environment variable {env} is not set or is empty")
    return Secret(value.strip())


def generate_token() -> str:
    """Return a fresh random per-run client token (256 bits, URL-safe, not an Anthropic prefix)."""
    return "cbgw-" + secrets.token_urlsafe(32)


def write_token_file(path: Path, token: str) -> None:
    """Write ``token`` to ``path`` with mode 0600, replacing any earlier file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        os.write(descriptor, (token + "\n").encode("ascii"))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read_token_file(path: Path) -> str:
    """Read a client token written by :func:`write_token_file` (mode 0600 required)."""
    _owner_only(path, "the token file")
    token = path.read_text(encoding="ascii").strip()
    if len(token) < 16 or _PRINTABLE_ASCII.fullmatch(token) is None:
        raise ConfigError(f"the token file {path} does not hold a plausible token")
    return token


class Scrubber:
    """Replaces known secret values in text and bytes with ``[REDACTED]``."""

    def __init__(self, secret_values: Iterable[Secret | str] = ()) -> None:
        self._variants: list[str] = []
        for item in secret_values:
            self.add(item)

    def add(self, item: Secret | str) -> None:
        """Start scrubbing ``item`` (a :class:`Secret` or a plain string)."""
        value = item.reveal() if isinstance(item, Secret) else item
        if len(value) < _MIN_SECRET_CHARS:
            return
        spellings = {value, json.dumps(value)[1:-1], quote(value, safe=""), quote(value)}
        for spelling in spellings:
            if spelling and spelling not in self._variants:
                self._variants.append(spelling)
        self._variants.sort(key=len, reverse=True)

    def text(self, value: str) -> str:
        """Return ``value`` with every known secret replaced."""
        for variant in self._variants:
            if variant in value:
                value = value.replace(variant, REDACTED)
        return value

    def data(self, value: bytes) -> bytes:
        """Return ``value`` with every known secret replaced."""
        for variant in self._variants:
            encoded = variant.encode("utf-8")
            if encoded in value:
                value = value.replace(encoded, REDACTED.encode("ascii"))
        return value

    def found_in(self, value: bytes) -> bool:
        """Whether any known secret occurs in ``value``."""
        return any(variant.encode("utf-8") in value for variant in self._variants)

    def __repr__(self) -> str:
        return f"Scrubber(<{len(self._variants)} spellings>)"
