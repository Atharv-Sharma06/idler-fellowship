"""Run family code with the clock, environment, file system and network switched off.

A family must be a pure function of ``(params, rng)``.  :func:`purity_guard`
enforces the parts of that contract that can be enforced from inside one
Python process: while it is active, the common ways of reading the clock,
the host environment, the file system, the network, other processes and
non-deterministic randomness raise :class:`PurityViolation` instead.

What it cannot catch (documented in docs/GENERATION.md, "Determinism
contract"):

* a function object captured before the guard started, e.g. ``from time
  import time`` or ``from datetime import datetime`` at module import time
  (``datetime.datetime.now`` lives on a C type and cannot be patched; the
  guard replaces the ``datetime.datetime`` *module attribute* only);
* C extensions and lower-level modules (``posix``, ``_io``, ``_socket``)
  called directly;
* ``hash()`` of ``str`` and ``bytes`` and the iteration order of sets of
  strings, which depend on ``PYTHONHASHSEED`` (``hash`` itself is not
  blocked, because frozen dataclasses and models call it legitimately; the
  cross-interpreter check runs families under different hash seeds instead);
* anything done at import time of the family module.

The guard patches module attributes process-wide, so it is not thread-safe:
do not run other threads while it is active.  Nested use is allowed.
"""

from __future__ import annotations

import builtins
import contextlib
import datetime
import io
import os
import random
import secrets
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator, MutableMapping
from typing import Any, Final

__all__ = ["PurityViolation", "purity_guard"]


class PurityViolation(RuntimeError):
    """Family code touched the clock, environment, file system, network or OS randomness."""


def _blocker(what: str) -> Any:
    def blocked(*_args: Any, **_kwargs: Any) -> Any:
        raise PurityViolation(
            f"{what} was called while rendering; family code must be a pure function of"
            " (params, rng): use the DeterministicRNG it is given and nothing else"
        )

    blocked.__name__ = f"blocked_{what.replace('.', '_')}"
    return blocked


class _BlockedEnviron(MutableMapping[str, str]):
    """Stands in for ``os.environ``: every access raises."""

    def _fail(self, *_args: Any) -> Any:
        raise PurityViolation(
            "os.environ was accessed while rendering; a task must not depend on the host"
            " environment (docs/harbor/tasks.md 4.6)"
        )

    __getitem__ = __setitem__ = __delitem__ = __iter__ = __len__ = _fail
    __contains__ = get = copy = _fail  # type: ignore[assignment]


class _GuardedDatetime(datetime.datetime):
    @classmethod
    def now(cls, tz: Any = None) -> Any:  # type: ignore[override]
        raise PurityViolation("datetime.datetime.now was called while rendering")

    @classmethod
    def utcnow(cls) -> Any:  # type: ignore[override]
        raise PurityViolation("datetime.datetime.utcnow was called while rendering")

    @classmethod
    def today(cls) -> Any:  # type: ignore[override]
        raise PurityViolation("datetime.datetime.today was called while rendering")


class _GuardedDate(datetime.date):
    @classmethod
    def today(cls) -> Any:  # type: ignore[override]
        raise PurityViolation("datetime.date.today was called while rendering")


_TARGETS: Final[tuple[tuple[Any, str, str], ...]] = (
    # clock
    (time, "time", "time.time"),
    (time, "time_ns", "time.time_ns"),
    (time, "monotonic", "time.monotonic"),
    (time, "monotonic_ns", "time.monotonic_ns"),
    (time, "perf_counter", "time.perf_counter"),
    (time, "perf_counter_ns", "time.perf_counter_ns"),
    (time, "process_time", "time.process_time"),
    (time, "localtime", "time.localtime"),
    (time, "gmtime", "time.gmtime"),
    (time, "ctime", "time.ctime"),
    (time, "asctime", "time.asctime"),
    (time, "strftime", "time.strftime"),
    # environment, process and host identity
    (os, "getenv", "os.getenv"),
    (os, "getpid", "os.getpid"),
    (os, "getcwd", "os.getcwd"),
    (os, "uname", "os.uname"),
    (socket, "gethostname", "socket.gethostname"),
    # file system
    (builtins, "open", "open"),
    (io, "open", "io.open"),
    (os, "open", "os.open"),
    (os, "stat", "os.stat"),
    (os, "lstat", "os.lstat"),
    (os, "listdir", "os.listdir"),
    (os, "scandir", "os.scandir"),
    (os, "walk", "os.walk"),
    (builtins, "input", "input"),
    # network and other processes
    (socket, "socket", "socket.socket"),
    (socket, "create_connection", "socket.create_connection"),
    (socket, "getaddrinfo", "socket.getaddrinfo"),
    (subprocess, "Popen", "subprocess.Popen"),
    (subprocess, "run", "subprocess.run"),
    (os, "system", "os.system"),
    (os, "popen", "os.popen"),
    # randomness other than DeterministicRNG
    (os, "urandom", "os.urandom"),
    (random, "random", "random.random"),
    (random, "randint", "random.randint"),
    (random, "randrange", "random.randrange"),
    (random, "getrandbits", "random.getrandbits"),
    (random, "choice", "random.choice"),
    (random, "choices", "random.choices"),
    (random, "shuffle", "random.shuffle"),
    (random, "sample", "random.sample"),
    (random, "uniform", "random.uniform"),
    (random, "seed", "random.seed"),
    (random, "Random", "random.Random"),
    (random, "SystemRandom", "random.SystemRandom"),
    (secrets, "token_bytes", "secrets.token_bytes"),
    (secrets, "token_hex", "secrets.token_hex"),
    (secrets, "token_urlsafe", "secrets.token_urlsafe"),
    (secrets, "randbelow", "secrets.randbelow"),
    (secrets, "randbits", "secrets.randbits"),
    (secrets, "choice", "secrets.choice"),
    (uuid, "uuid1", "uuid.uuid1"),
    (uuid, "uuid4", "uuid.uuid4"),
)

_depth = 0


@contextlib.contextmanager
def purity_guard(enabled: bool = True) -> Iterator[None]:
    """Block impure APIs for the duration of the ``with`` block.

    Args:
        enabled: ``False`` makes this a no-op (for debugging a family).

    Raises:
        PurityViolation: from inside the block, when guarded code calls a
            blocked API.
    """
    global _depth
    if not enabled:
        yield
        return
    if _depth:
        _depth += 1
        try:
            yield
        finally:
            _depth -= 1
        return
    saved: list[tuple[Any, str, Any]] = []
    _depth = 1
    try:
        for module, attribute, label in _TARGETS:
            if hasattr(module, attribute):
                saved.append((module, attribute, getattr(module, attribute)))
                setattr(module, attribute, _blocker(label))
        saved.append((os, "environ", os.environ))
        os.environ = _BlockedEnviron()  # type: ignore[assignment]  # noqa: B003
        saved.append((datetime, "datetime", datetime.datetime))
        datetime.datetime = _GuardedDatetime  # type: ignore[misc]
        saved.append((datetime, "date", datetime.date))
        datetime.date = _GuardedDate  # type: ignore[misc]
        yield
    finally:
        for module, attribute, original in reversed(saved):
            setattr(module, attribute, original)
        _depth = 0
