"""Held-out splits: secrets, commitments and their verification.

Split assignment itself is a pure function of the instance seed
(:func:`cascadebench.generate._pure.is_held_out`).  This module keeps what
must stay private and lets the held-out set be published later and checked:

* :class:`SecretStore` is a small JSON file holding secret master seeds and
  the commitment salt.  Its name must end in ``.key``, which the repository's
  ``.gitignore`` excludes everywhere (``*.key``), and it is written with mode
  0600.  When it lies inside a git work tree, ``git check-ignore`` must agree
  that it is ignored, or nothing is written.
* :func:`held_out_commitment` is ``SHA-256`` over the canonical JSON of
  ``{"domain", "salt", "tree_digests": sorted held-out tree digests}``.  It
  can be published at once.  Later, publishing the salt and the held-out task
  directories lets anyone recompute it (:func:`verify_held_out_reveal`).
* :func:`seed_fingerprint` identifies a master seed in the manifest without
  revealing it (salted for secret seeds, so a small seed cannot be guessed).

The salt only hides the commitment; it does not hide the held-out tasks.
Those are hidden only as long as the master seed (and the full manifest,
which lists instance seeds) stay private.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Final

from cascadebench.generate._pure import GenerationError
from cascadebench.hashing import canonical_json, hash_tree, sha256_json

__all__ = [
    "SecretStore",
    "git_ignored",
    "held_out_commitment",
    "seed_fingerprint",
    "verify_held_out_commitment",
    "verify_held_out_reveal",
]

_COMMITMENT_DOMAIN: Final = "cascadebench.generate.held-out-commitment/1"
_SEED_DOMAIN: Final = "cascadebench.generate.master-seed/1"
_STORE_FORMAT: Final = "cascadebench.generate.secrets/1"
_HEX64: Final = re.compile(r"^[0-9a-f]{64}$")


def git_ignored(path: str | os.PathLike[str]) -> bool | None:
    """Whether git would ignore ``path``: True, False, or None if that cannot be decided.

    Runs the read-only ``git check-ignore``.  ``None`` means git is missing or
    ``path`` is not inside a work tree (nothing can be committed by accident).
    """
    git = shutil.which("git")
    if git is None:
        return None
    target = Path(path).absolute()
    directory = target.parent
    while not directory.exists():
        directory = directory.parent
    try:
        completed = subprocess.run(
            [git, "-C", str(directory), "check-ignore", "-q", "--no-index", "--", str(target)],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode == 0:
        return True
    if completed.returncode == 1:
        return False
    return None


def _require_private_location(path: Path, what: str) -> None:
    if git_ignored(path) is False:
        raise GenerationError(
            f"refusing to write {what} to {path}: git does not ignore that path, so it could be"
            " committed; put it under a git-ignored directory (e.g. generated/ or .scratch/)"
        )


def _atomic_write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        temporary.chmod(mode)
        temporary.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise


def _require_hex64(value: object, what: str) -> str:
    if not isinstance(value, str) or not _HEX64.match(value):
        raise GenerationError(f"{what} must be 64 lowercase hex digits")
    return value


class SecretStore:
    """Secret master seeds and the commitment salt, in a git-ignored ``*.key`` JSON file.

    Args:
        path: The store file; its name must end in ``.key``.
        require_ignored: Refuse to write unless git ignores the path (or git
            cannot tell, e.g. outside a repository).
    """

    def __init__(self, path: str | os.PathLike[str], *, require_ignored: bool = True) -> None:
        self.path = Path(path)
        if not self.path.name.endswith(".key"):
            raise GenerationError(
                f"secret store {self.path} must have a .key name (the repository ignores *.key)"
            )
        self.require_ignored = require_ignored

    def __repr__(self) -> str:
        return f"SecretStore({str(self.path)!r})"

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"format": _STORE_FORMAT, "commitment_salt": None, "master_seeds": {}}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("format") != _STORE_FORMAT:
            raise GenerationError(f"{self.path} is not a cascadebench.generate secret store")
        return data

    def _write(self, data: dict[str, Any]) -> None:
        if self.require_ignored:
            _require_private_location(self.path, "secrets")
        _atomic_write(self.path, canonical_json(data) + b"\n", 0o600)

    def exists(self) -> bool:
        return self.path.exists()

    def salt(self, *, create: bool = True) -> str | None:
        """The commitment salt (64 hex digits), created from the OS CSPRNG on first use."""
        data = self._read()
        salt = data.get("commitment_salt")
        if salt is None and create:
            salt = secrets.token_hex(32)
            data["commitment_salt"] = salt
            self._write(data)
        return None if salt is None else _require_hex64(salt, "commitment salt")

    def master_seed(self, name: str) -> int | None:
        """The secret master seed called ``name``, or None."""
        value = self._read().get("master_seeds", {}).get(name)
        return None if value is None else int(value)

    def put_master_seed(self, name: str, value: int) -> None:
        """Store a secret master seed; an existing different value under ``name`` is an error."""
        if isinstance(value, bool) or not isinstance(value, int):
            raise GenerationError("master seed value must be an int")
        data = self._read()
        seeds = data.setdefault("master_seeds", {})
        if name in seeds:
            if int(seeds[name]) != value:
                raise GenerationError(f"secret store already holds a different seed {name!r}")
            return
        seeds[name] = str(value)
        self._write(data)


def seed_fingerprint(name: str, value: int, salt: str) -> str:
    """Identify a master seed without revealing it.

    ``salt`` is ``""`` for a public seed and the store's commitment salt for a
    secret one, so a small secret seed cannot be found by trying values.
    """
    return sha256_json({"domain": _SEED_DOMAIN, "name": name, "value": str(value), "salt": salt})


def held_out_commitment(tree_digests: Iterable[str], salt: str) -> str:
    """SHA-256 commitment to a set of held-out instances (their ``hash_tree`` digests)."""
    digests = sorted(_require_hex64(d, "tree digest") for d in tree_digests)
    _require_hex64(salt, "commitment salt")
    return sha256_json({"domain": _COMMITMENT_DOMAIN, "salt": salt, "tree_digests": digests})


def verify_held_out_commitment(commitment: str, tree_digests: Iterable[str], salt: str) -> bool:
    """Whether ``commitment`` commits to exactly these digests under ``salt``."""
    return secrets.compare_digest(held_out_commitment(tree_digests, salt), commitment)


def verify_held_out_reveal(
    commitment: str, task_dirs: Iterable[str | os.PathLike[str]], salt: str
) -> bool:
    """Check revealed held-out task directories against a published commitment."""
    return verify_held_out_commitment(
        commitment, [hash_tree(Path(d)).digest for d in task_dirs], salt
    )
