"""Verifier kit, layer 1: safe file access.  Standard library only; knows no task family.

The kit is copied next to ``score.py`` into every task's ``tests/`` directory, so it must stay
importable with the standard library alone (``python3 -I score.py`` has no other path).  A scorer
reads a candidate workspace with these functions only: they never follow a link, never open more
than one regular file at a time, never read more than ``MAX_BYTES`` and never execute anything.

Public names: ``MAX_BYTES``, ``InvalidArtifact``, ``open_directory``, ``read_regular``,
``decode_text``, ``sha256_hex``.
"""

from __future__ import annotations

import hashlib
import os
import stat

MAX_BYTES = 128 * 1024


class InvalidArtifact(ValueError):
    """A candidate artifact cannot be interpreted under its public schema.

    Every defect of candidate *content* must surface as this exception (or as a fact that does not
    match); anything else raised by a scorer is a scorer fault and must end the run.
    """


def open_directory(path: str | os.PathLike[str]) -> int:
    """A file descriptor of the candidate directory (no symbolic link at the last component).

    Raises:
        OSError: if the directory cannot be opened.
    """
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)


def read_regular(root_fd: int, relative: str, max_bytes: int = MAX_BYTES) -> bytes:
    """Read one regular file below ``root_fd`` without following any link on the way.

    ``relative`` is a POSIX path; every directory component is opened with ``O_NOFOLLOW`` and
    ``O_DIRECTORY``, the file with ``O_NOFOLLOW`` and ``O_NONBLOCK`` (so that a FIFO cannot block).
    Hard links are fine: only the file type is checked.

    Raises:
        InvalidArtifact: the file is not regular, is larger than ``max_bytes`` or holds a NUL byte.
        OSError: the path does not exist, a component is a link or not a directory.
    """
    parts = relative.split("/")
    opened: list[int] = []
    try:
        directory = root_fd
        for part in parts[:-1]:
            directory = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            opened.append(directory)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise InvalidArtifact("expected a regular file")
            if info.st_size > max_bytes:
                raise InvalidArtifact("artifact exceeds verifier size limit")
            content = stream.read(max_bytes + 1)
    finally:
        for descriptor in opened:
            os.close(descriptor)
    if len(content) > max_bytes or b"\x00" in content:
        raise InvalidArtifact("artifact exceeds text limits")
    return content


def decode_text(content: bytes) -> str:
    """Strict UTF-8 without a byte order mark (a ``UnicodeDecodeError`` is a ``ValueError``)."""
    text = content.decode("utf-8")
    if text.startswith("\ufeff"):
        raise InvalidArtifact("byte order mark")
    return text


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
