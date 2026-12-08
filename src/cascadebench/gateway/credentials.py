"""Handling of the real provider key and of the per-run client token.

The real key is read **only inside the gateway process**, from a file or from a named
environment variable, wrapped in :class:`Secret`, and revealed at the single place that builds
the upstream request headers.  This module guarantees the negative properties:

* ``repr``, ``str`` and ``format`` of a :class:`Secret` never show the value;
* a :class:`Secret` cannot be pickled, copied into a dict by accident or compared by ``==`` to
  a string (comparison is constant-time, and only between secrets);
* a :class:`Scrubber` removes the value (also in its JSON-escaped, URL-quoted, hexadecimal and
  base64 spellings) from every text and byte string that leaves the gateway: log lines, error
  messages and response bodies.

What it cannot do: another process of the same operating-system user can read the key file or
``/proc/<pid>/environ`` of the gateway.  See the threat model in docs/GATEWAY.md.
"""

from __future__ import annotations

import base64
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


#: ``base64`` skips, by the number of bytes (0, 1 or 2) that come before the secret in the same
#: three-byte group: the leading characters that also encode bits of those other bytes.
_BASE64_LEADING_UNSTABLE: Final = (0, 2, 3)


def _base64_cores(raw: bytes) -> set[str]:
    """The stretches of base64 text that stand for ``raw`` wherever it sits in a longer encoding.

    Base64 turns every three bytes into four characters, so what the secret looks like depends on
    its position (0, 1 or 2 bytes into a group) and on the bytes around it: the characters that
    share bits with a neighbouring byte differ from one text to the next.  For each of the three
    alignments this keeps only the characters that depend on the secret alone, dropping the leading
    ones that share a group with earlier bytes and the last one of an incomplete trailing group
    (and the ``=`` padding, which is why padded and unpadded forms are both found).  The cores are
    given in the standard and in the URL-safe alphabet.  The shortest one for a secret of the
    minimum length (8 bytes) is 10 characters, so ordinary text does not contain one by chance.
    """
    cores: set[str] = set()
    for shift in range(3):
        block = base64.b64encode(b"\x00" * shift + raw).decode("ascii").rstrip("=")
        trailing = 1 if (shift + len(raw)) % 3 else 0
        core = block[_BASE64_LEADING_UNSTABLE[shift] : len(block) - trailing]
        cores.add(core)
        cores.add(core.replace("+", "-").replace("/", "_"))
    return cores


def _lower_escapes(text: str) -> str:
    """``text`` with the hexadecimal digits of its ``%XX`` escapes in lower case (``%2f``)."""
    return re.sub(r"%[0-9A-F]{2}", lambda found: found.group(0).lower(), text)


def _spellings(value: str) -> set[str]:
    """Every form of ``value`` that a log line, an error message or an echo can carry.

    The text itself, inside a JSON string, URL-quoted (with and without ``/`` kept, upper and
    lower case escapes), every character percent-encoded, in hexadecimal, and in base64 (standard
    and URL-safe alphabet, any position in a longer encoding, with or without padding).
    """
    raw = value.encode("utf-8")
    quoted = {quote(value, safe=""), quote(value)}
    everything = "".join(f"%{byte:02X}" for byte in raw)
    forms = {
        value,
        json.dumps(value)[1:-1],
        *quoted,
        *(_lower_escapes(form) for form in quoted),
        everything,
        _lower_escapes(everything),
        raw.hex(),
        raw.hex().upper(),
        *_base64_cores(raw),
    }
    return {form for form in forms if form}


class Scrubber:
    """Replaces known secret values in text and bytes with ``[REDACTED]``.

    A **literal-echo guard**, no more (independent review finding I06): it finds a secret where a
    log line, an error message or a provider that echoes the key back carries it *as it is*, in one
    of the spellings of :func:`_spellings`: the text itself; inside a JSON string; URL-quoted (with
    and without ``/`` kept, either case of the escapes, every character escaped); in hexadecimal
    (either case); and in base64 (standard and URL-safe alphabet, at any alignment inside a longer
    encoding, with or without padding).  A value shorter than eight characters is not scrubbed.  It
    does not find a secret that was split, reordered, compressed, encrypted or otherwise
    transformed (base64 of its hexadecimal form, interleaved with other text, ...), and it protects
    nothing against a process that can read the key from the gateway's own file or environment.
    """

    def __init__(self, secret_values: Iterable[Secret | str] = ()) -> None:
        self._variants: list[str] = []
        for item in secret_values:
            self.add(item)

    def add(self, item: Secret | str) -> None:
        """Start scrubbing ``item`` (a :class:`Secret` or a plain string)."""
        value = item.reveal() if isinstance(item, Secret) else item
        if len(value) < _MIN_SECRET_CHARS:
            return
        for spelling in _spellings(value):
            if spelling not in self._variants:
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
