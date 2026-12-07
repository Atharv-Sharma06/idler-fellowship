"""Canonical content hashing: JSON values, byte strings, files and directory trees.

Everything here answers one question reproducibly: "is this content the same as
that content?".  A digest computed today must equal the digest of the same
content computed on another machine, by another user, in another year.

Canonical JSON
--------------
:func:`canonical_json` maps a JSON value to exactly one byte string:

* object keys sorted by Unicode code point (equivalently, by UTF-8 bytes);
* no insignificant whitespace (separators ``,`` and ``:``);
* UTF-8 output; only ``"``, ``\\`` and control characters below U+0020 are
  escaped (``\\b \\t \\n \\f \\r`` or ``\\u00xx``);
* integers in decimal, floats in Python's shortest round-trip ``repr`` form;
* ``NaN`` and ``Infinity`` are rejected, as are non-string keys, lone
  surrogates, circular references and every non-JSON type.

``1`` and ``1.0`` are different values (``1`` vs ``1.0``), as are ``0.0`` and
``-0.0``, and a tuple is the same value as a list.  The form is close to
RFC 8785 (JCS) but is not JCS: number formatting and the key order of
characters outside the Basic Multilingual Plane differ.

Directory trees
---------------
:func:`hash_tree` reduces a directory to a list of entries and a digest.  The
digest depends only on:

* the relative path of every entry, in POSIX form, as UTF-8 bytes;
* the content of every regular file;
* the user-executable bit of every regular file;
* the target of every symbolic link (links are recorded, never followed);
* the presence of every empty directory.

It does not depend on modification times, ownership, group/other permission
bits, the umask in effect when the files were created, hard-link structure, or
the order in which the file system enumerates a directory.  This is the same
information ``git`` tracks, plus empty directories.

The digest is ``SHA-256`` over::

    u64be(len(domain)) || domain || u64be(number of entries) || entry records

with ``domain = b"cascadebench.hash_tree.v1"`` and the entries in ascending
byte order of their UTF-8 paths.  Each record is one kind byte, the
length-prefixed path, and a kind-specific tail::

    b"F" || u64be(len(path)) || path || sha256(content)        regular file
    b"X" || u64be(len(path)) || path || sha256(content)        file, user-executable
    b"L" || u64be(len(path)) || path || u64be(len(t)) || t     symlink with target t
    b"D" || u64be(len(path)) || path                           empty directory

``u64be`` is an unsigned 64-bit big-endian integer and ``sha256(content)`` is
the raw 32-byte digest.
"""

from __future__ import annotations

import fnmatch
import hashlib
import itertools
import json
import math
import os
import stat
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

__all__ = [
    "TreeDiff",
    "TreeEntry",
    "TreeHash",
    "TreeHashError",
    "canonical_json",
    "diff_trees",
    "hash_tree",
    "sha256_bytes",
    "sha256_file",
    "sha256_json",
]

_TREE_DOMAIN: Final = b"cascadebench.hash_tree.v1"
_MANIFEST_VERSION: Final = 1
_HEX_DIGITS: Final = frozenset("0123456789abcdef")

EntryKind = Literal["file", "symlink", "dir"]
IgnoreSpec = Iterable[str] | Callable[[str], bool] | None


# --------------------------------------------------------------------------- canonical JSON


def _format_location(location: list[str | int]) -> str:
    text = "$"
    for step in location:
        text += f"[{step}]" if isinstance(step, int) else f".{step}"
    return text


def _check_text(text: str, location: list[str | int], what: str) -> None:
    if text.isascii():
        return
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(
            f"{what} at {_format_location(location)} contains a lone surrogate and cannot be"
            f" encoded as UTF-8: {text!r}"
        ) from exc


def _check_canonical(value: Any, location: list[str | int], active: set[int]) -> None:
    """Raise unless ``value`` is made only of JSON types that have one canonical form."""
    if isinstance(value, str):
        _check_text(value, location, "string")
        return
    if value is None or isinstance(value, (bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(
                f"non-finite float {value!r} at {_format_location(location)} has no canonical"
                " JSON form"
            )
        if sys.float_repr_style != "short":  # pragma: no cover - no supported platform
            raise RuntimeError("this platform lacks shortest round-trip float repr")
        return
    if isinstance(value, (dict, list, tuple)):
        identity = id(value)
        if identity in active:
            raise ValueError(f"circular reference at {_format_location(location)}")
        active.add(identity)
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    raise TypeError(
                        f"object key {key!r} at {_format_location(location)} is a"
                        f" {type(key).__name__}; canonical JSON needs str keys"
                    )
                _check_text(key, location, f"object key {key!r}")
                location.append(key)
                _check_canonical(item, location, active)
                location.pop()
        else:
            for index, item in enumerate(value):
                location.append(index)
                _check_canonical(item, location, active)
                location.pop()
        active.discard(identity)
        return
    raise TypeError(
        f"{type(value).__name__} at {_format_location(location)} is not a JSON value; convert it"
        " to None, bool, int, float, str, list or dict first"
    )


def canonical_json(obj: Any) -> bytes:
    """Serialise a JSON value to its one canonical UTF-8 byte string.

    Equal values always give equal bytes, regardless of dict insertion order,
    platform or Python version; see the module docstring for the exact form.
    There is no trailing newline.

    Raises:
        TypeError: For a non-JSON type or a non-string object key.  Nothing is
            converted implicitly: sets, bytes, paths, datetimes, decimals and
            numpy scalars must be converted by the caller.
        ValueError: For ``NaN``, ``Infinity``, a lone surrogate in a string or
            key, or a circular reference.
    """
    _check_canonical(obj, [], set())
    text = json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return text.encode("utf-8")


# --------------------------------------------------------------------------- sha256 helpers


def sha256_bytes(data: bytes | bytearray | memoryview) -> str:
    """Return the lowercase hexadecimal SHA-256 digest of ``data``."""
    if isinstance(data, str):
        raise TypeError("sha256_bytes() needs bytes; encode the text first")
    return hashlib.sha256(data).hexdigest()


def sha256_json(obj: Any) -> str:
    """Return the SHA-256 digest of :func:`canonical_json` of ``obj``."""
    return hashlib.sha256(canonical_json(obj)).hexdigest()


def _digest_file(path: Path, chunk_size: int) -> tuple[str, int]:
    """Return (hex digest, number of bytes hashed) of the file at ``path``."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def sha256_file(path: str | os.PathLike[str], *, chunk_size: int = 1 << 20) -> str:
    """Return the SHA-256 digest of a file's content, read in ``chunk_size`` pieces.

    Memory use is bounded by ``chunk_size`` however large the file is.  A
    symbolic link is followed; a directory raises ``IsADirectoryError``.
    """
    if chunk_size <= 0:
        raise ValueError(f"chunk_size must be positive, got {chunk_size}")
    return _digest_file(Path(path), chunk_size)[0]


# --------------------------------------------------------------------------- directory trees


class TreeHashError(ValueError):
    """A tree (or tree manifest) cannot be hashed in a well-defined way."""


def _u64(value: int) -> bytes:
    return value.to_bytes(8, "big")


def _utf8(text: str, what: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise TreeHashError(
            f"{what} is not valid UTF-8 and has no portable form: {os.fsencode(text)!r}"
        ) from exc


def _show(path: str) -> str:
    return path if path.isprintable() else repr(path)


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """One entry of a hashed tree.

    Attributes:
        path: Path relative to the tree root, in POSIX form (``/`` separators).
        kind: ``"file"``, ``"symlink"`` or ``"dir"`` (an *empty* directory;
            non-empty directories are implied by the paths of their contents).
        sha256: Hex digest of the content (files only).
        size: Content length in bytes (files only; informational, the digest
            already covers the content).
        executable: Whether the user-executable bit is set (files only).
        target: Link target exactly as stored (symlinks only).
    """

    path: str
    kind: EntryKind
    sha256: str | None = None
    size: int | None = None
    executable: bool = False
    target: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path:
            raise TreeHashError(f"entry path must be a non-empty string, got {self.path!r}")
        if self.path.startswith("/") or any(
            part in ("", ".", "..") for part in self.path.split("/")
        ):
            raise TreeHashError(f"entry path is not a normalised relative path: {self.path!r}")
        _utf8(self.path, "entry path")
        if self.kind == "file":
            digest = self.sha256
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or not _HEX_DIGITS.issuperset(digest)
            ):
                raise TreeHashError(f"file entry {self.path!r} needs a lowercase sha256 hex digest")
            if isinstance(self.size, bool) or not isinstance(self.size, int) or self.size < 0:
                raise TreeHashError(f"file entry {self.path!r} needs a non-negative size")
            if not isinstance(self.executable, bool) or self.target is not None:
                raise TreeHashError(f"file entry {self.path!r} has inconsistent fields")
        elif self.kind == "symlink":
            if not isinstance(self.target, str):
                raise TreeHashError(f"symlink entry {self.path!r} needs a target")
            _utf8(self.target, f"target of symlink {self.path!r}")
            if self.sha256 is not None or self.size is not None or self.executable is not False:
                raise TreeHashError(f"symlink entry {self.path!r} has inconsistent fields")
        elif self.kind == "dir":
            if (
                self.sha256 is not None
                or self.size is not None
                or self.target is not None
                or self.executable is not False
            ):
                raise TreeHashError(f"directory entry {self.path!r} has inconsistent fields")
        else:
            raise TreeHashError(f"unknown entry kind {self.kind!r} for {self.path!r}")

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable form that :meth:`from_dict` reads back."""
        if self.kind == "file":
            return {
                "path": self.path,
                "kind": "file",
                "sha256": self.sha256,
                "size": self.size,
                "executable": self.executable,
            }
        if self.kind == "symlink":
            return {"path": self.path, "kind": "symlink", "target": self.target}
        return {"path": self.path, "kind": "dir"}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TreeEntry:
        """Rebuild an entry from :meth:`to_dict` output; unknown keys are an error."""
        if not isinstance(data, Mapping):
            raise TreeHashError(f"tree entry must be an object, got {type(data).__name__}")
        allowed = {"path", "kind", "sha256", "size", "executable", "target"}
        unknown = sorted(set(data) - allowed)
        if unknown or "path" not in data or "kind" not in data:
            raise TreeHashError(f"malformed tree entry (unknown keys {unknown}): {dict(data)!r}")
        return cls(
            path=data["path"],
            kind=data["kind"],
            sha256=data.get("sha256"),
            size=data.get("size"),
            executable=data.get("executable", False),
            target=data.get("target"),
        )

    def describe(self) -> str:
        """Return a short human-readable description (without the path)."""
        if self.kind == "file":
            flag = "executable file" if self.executable else "file"
            return f"{flag}, {self.size} bytes, sha256 {(self.sha256 or '')[:12]}"
        if self.kind == "symlink":
            return f"symlink -> {_show(self.target or '')}"
        return "empty directory"


def _record(entry: TreeEntry) -> bytes:
    """Return the digest record of one entry (see the module docstring)."""
    path = _utf8(entry.path, "entry path")
    head = _u64(len(path)) + path
    if entry.kind == "file":
        return (b"X" if entry.executable else b"F") + head + bytes.fromhex(entry.sha256 or "")
    if entry.kind == "symlink":
        target = _utf8(entry.target or "", "symlink target")
        return b"L" + head + _u64(len(target)) + target
    return b"D" + head


def _tree_digest(entries: Sequence[TreeEntry]) -> str:
    digest = hashlib.sha256()
    digest.update(_u64(len(_TREE_DOMAIN)))
    digest.update(_TREE_DOMAIN)
    digest.update(_u64(len(entries)))
    for entry in entries:
        digest.update(_record(entry))
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class TreeHash:
    """The digest of a directory tree together with the entries it was computed from.

    Attributes:
        digest: Hex SHA-256 over the entries (see the module docstring).  Two
            trees have the same digest exactly when their entry lists are equal.
        entries: Every file, symlink and empty directory, sorted by the UTF-8
            bytes of the relative path.

    Build instances with :func:`hash_tree`, :meth:`from_entries` or
    :meth:`from_dict`; those keep ``digest`` consistent with ``entries``.
    """

    digest: str
    entries: tuple[TreeEntry, ...]

    def __str__(self) -> str:
        return self.digest

    def __len__(self) -> int:
        return len(self.entries)

    @classmethod
    def from_entries(cls, entries: Iterable[TreeEntry]) -> TreeHash:
        """Sort ``entries`` canonically and compute their digest."""
        ordered = sorted(entries, key=lambda entry: entry.path.encode("utf-8"))
        for previous, current in itertools.pairwise(ordered):
            if previous.path == current.path:
                raise TreeHashError(f"duplicate tree entry for path {current.path!r}")
        return cls(digest=_tree_digest(ordered), entries=tuple(ordered))

    def by_path(self) -> dict[str, TreeEntry]:
        """Return the entries keyed by relative path."""
        return {entry.path: entry for entry in self.entries}

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable manifest that :meth:`from_dict` reads back."""
        return {
            "version": _MANIFEST_VERSION,
            "digest": self.digest,
            "entries": [entry.to_dict() for entry in self.entries],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TreeHash:
        """Rebuild a :class:`TreeHash` from a manifest and verify its digest.

        Raises:
            TreeHashError: If the manifest is malformed or its recorded digest
                does not match its entries (the manifest was altered).
        """
        if not isinstance(data, Mapping) or data.get("version") != _MANIFEST_VERSION:
            raise TreeHashError(f"not a version {_MANIFEST_VERSION} tree manifest")
        raw_entries = data.get("entries")
        if not isinstance(raw_entries, list):
            raise TreeHashError("tree manifest has no entry list")
        rebuilt = cls.from_entries(TreeEntry.from_dict(item) for item in raw_entries)
        if rebuilt.digest != data.get("digest"):
            raise TreeHashError(
                f"tree manifest digest {data.get('digest')!r} does not match its entries"
                f" ({rebuilt.digest})"
            )
        return rebuilt


def _compile_ignore(ignore: IgnoreSpec) -> Callable[[str, str, bool], bool]:
    """Turn an ignore specification into ``matcher(relative_path, name, is_dir)``."""
    if ignore is None:
        return lambda _relative, _name, _is_dir: False
    if callable(ignore):
        predicate = ignore
        return lambda relative, _name, _is_dir: bool(predicate(relative))
    if isinstance(ignore, (str, bytes)):
        raise TypeError(
            "ignore must be a list of patterns or a callable, not a single string"
            f" (did you mean [{ignore!r}]?)"
        )
    name_rules: list[tuple[str, bool]] = []
    path_rules: list[tuple[str, bool]] = []
    for pattern in ignore:
        if not isinstance(pattern, str):
            raise TypeError(f"ignore pattern must be a str, not {type(pattern).__name__}")
        if not pattern or "\x00" in pattern:
            raise ValueError(f"invalid ignore pattern {pattern!r}")
        if pattern.startswith("!"):
            raise ValueError(
                f"ignore pattern {pattern!r}: negation is not supported (to ignore a name that"
                " starts with '!', write '?' for it or pass a callable)"
            )
        body = pattern
        directories_only = body.endswith("/")
        if directories_only:
            body = body[:-1]
        anchored = "/" in body
        if body.startswith("/"):
            body = body[1:]
        if not body or body.startswith("/") or body.endswith("/"):
            raise ValueError(f"invalid ignore pattern {pattern!r}")
        (path_rules if anchored else name_rules).append((body, directories_only))

    def matcher(relative: str, name: str, is_dir: bool) -> bool:
        for rule, directories_only in name_rules:
            if (is_dir or not directories_only) and fnmatch.fnmatchcase(name, rule):
                return True
        for rule, directories_only in path_rules:
            if (is_dir or not directories_only) and fnmatch.fnmatchcase(relative, rule):
                return True
        return False

    return matcher


def hash_tree(
    root: str | os.PathLike[str], ignore: IgnoreSpec = None, *, chunk_size: int = 1 << 20
) -> TreeHash:
    """Hash the directory tree under ``root``.

    The result depends only on relative paths, file contents, the
    user-executable bit of files, symlink targets and the presence of empty
    directories; see the module docstring for the exact digest.  Modification
    times, ownership, other permission bits and enumeration order have no
    effect.  ``root`` itself (its name and location) is not part of the digest.

    Args:
        root: Directory to hash.  A symlink to a directory is accepted here;
            symlinks *inside* the tree are recorded and never followed.
        ignore: ``None`` (the default) hashes everything.  Otherwise either a
            callable ``f(relative_posix_path) -> bool`` returning ``True`` for
            entries to skip, or an iterable of glob patterns matched
            case-sensitively with ``fnmatch`` rules (``*`` also matches ``/``
            and ``**`` has no special meaning):

            * a pattern without ``/`` matches the *name* of an entry at any
              depth (``"__pycache__"``, ``"*.pyc"``);
            * a pattern containing ``/`` matches the whole relative path
              (``"build/*.log"``); a leading ``/`` anchors a single name to the
              root (``"/build"``);
            * a trailing ``/`` restricts the pattern to directories
              (``"cache/"``).

            These are not ``.gitignore`` rules: there is no negation, and a
            pattern that starts with ``!`` is rejected rather than misread.
            An ignored directory is not descended into.  A directory whose
            every entry is ignored counts as empty, so the digest is a function
            of the tree as seen through the filter.  Nothing is ignored by
            default, not even ``.git`` or ``__pycache__``: two trees are equal
            only if the caller says which differences do not matter.
        chunk_size: Read size used when hashing file contents.

    Raises:
        NotADirectoryError: If ``root`` is not a directory.
        TreeHashError: For a FIFO, socket or device node, or a file name or
            link target that is not valid UTF-8 (unless ignored).
        TypeError: If ``ignore`` is a single string instead of a list.
        ValueError: For an empty or otherwise malformed ignore pattern.
        OSError: If an entry cannot be read.  Nothing is skipped silently.

    The tree must not change while it is being hashed.
    """
    root_path = Path(root)
    if not root_path.is_dir():
        raise NotADirectoryError(f"hash_tree root is not a directory: {root_path}")
    if chunk_size <= 0:
        raise ValueError(f"chunk_size must be positive, got {chunk_size}")
    ignored = _compile_ignore(ignore)
    entries: list[TreeEntry] = []
    pending: list[tuple[Path, str]] = [(root_path, "")]
    while pending:
        directory, prefix = pending.pop()
        kept = 0
        for child in directory.iterdir():
            name = child.name
            relative = prefix + name
            mode = child.lstat().st_mode
            is_directory = stat.S_ISDIR(mode)
            if ignored(relative, name, is_directory):
                continue
            kept += 1
            _utf8(relative, "file name")
            if stat.S_ISLNK(mode):
                # os.readlink keeps the target verbatim; Path.readlink would normalise it.
                target = os.readlink(child)  # noqa: PTH115
                entries.append(TreeEntry(path=relative, kind="symlink", target=target))
            elif is_directory:
                pending.append((child, relative + "/"))
            elif stat.S_ISREG(mode):
                digest, size = _digest_file(child, chunk_size)
                entries.append(
                    TreeEntry(
                        path=relative,
                        kind="file",
                        sha256=digest,
                        size=size,
                        executable=bool(mode & stat.S_IXUSR),
                    )
                )
            else:
                raise TreeHashError(
                    f"unsupported file type at {_show(relative)!r} (mode {stat.filemode(mode)});"
                    " only regular files, directories and symlinks can be hashed"
                )
        if kept == 0 and prefix:
            entries.append(TreeEntry(path=prefix[:-1], kind="dir"))
    return TreeHash.from_entries(entries)


def _parents_with_content(tree: TreeHash) -> set[str]:
    """Return every directory path that has at least one entry below it."""
    parents: set[str] = set()
    for entry in tree.entries:
        parts = entry.path.split("/")
        for depth in range(1, len(parts)):
            parents.add("/".join(parts[:depth]))
    return parents


def _explain_change(old: TreeEntry, new: TreeEntry) -> str:
    if old.kind != new.kind:
        return f"was {old.describe()}; now {new.describe()}"
    reasons: list[str] = []
    if old.kind == "file":
        if old.sha256 != new.sha256:
            reasons.append(
                f"content changed: sha256 {(old.sha256 or '')[:12]} -> {(new.sha256 or '')[:12]},"
                f" {old.size} -> {new.size} bytes"
            )
        if old.executable != new.executable:
            reasons.append("executable bit set" if new.executable else "executable bit cleared")
    else:
        # Two empty-directory entries for one path are always equal, so this is a symlink.
        reasons.append(f"target changed: {_show(old.target or '')} -> {_show(new.target or '')}")
    return "; ".join(reasons)


@dataclass(frozen=True, slots=True)
class TreeDiff:
    """The difference between two hashed trees, ``a`` (old) and ``b`` (new).

    Attributes:
        added: Entries present only in ``b``.
        removed: Entries present only in ``a``.
        changed: ``(old, new)`` pairs for paths present in both with different
            content, executable bit, link target or kind.
        became_nonempty: Paths of directories that were empty in ``a`` and have
            content in ``b`` (a subset of the paths in ``removed``).
        became_empty: Paths of directories that had content in ``a`` and are
            empty in ``b`` (a subset of the paths in ``added``).

    The object is falsy when the trees are identical.  ``str(diff)`` gives a
    readable report, one line per difference, sorted by path.
    """

    added: tuple[TreeEntry, ...]
    removed: tuple[TreeEntry, ...]
    changed: tuple[tuple[TreeEntry, TreeEntry], ...]
    became_nonempty: frozenset[str] = frozenset()
    became_empty: frozenset[str] = frozenset()

    @property
    def identical(self) -> bool:
        """Whether the two trees have the same entries (and so the same digest)."""
        return not (self.added or self.removed or self.changed)

    def __bool__(self) -> bool:
        return not self.identical

    def lines(self) -> list[str]:
        """Return one readable line per difference, sorted by path."""
        rows: list[tuple[bytes, str]] = []
        for entry in self.added:
            if entry.kind == "dir" and entry.path in self.became_empty:
                text = f"~ {_show(entry.path)}/  (directory became empty)"
            else:
                suffix = "/" if entry.kind == "dir" else ""
                text = f"+ {_show(entry.path)}{suffix}  (added: {entry.describe()})"
            rows.append((entry.path.encode("utf-8"), text))
        for entry in self.removed:
            if entry.kind == "dir" and entry.path in self.became_nonempty:
                text = f"~ {_show(entry.path)}/  (directory is no longer empty)"
            else:
                suffix = "/" if entry.kind == "dir" else ""
                text = f"- {_show(entry.path)}{suffix}  (removed: {entry.describe()})"
            rows.append((entry.path.encode("utf-8"), text))
        for old, new in self.changed:
            rows.append(
                (new.path.encode("utf-8"), f"~ {_show(new.path)}  ({_explain_change(old, new)})")
            )
        rows.sort()
        return [text for _, text in rows]

    def summary(self) -> str:
        """Return a one-line count of the differences."""
        if self.identical:
            return "trees are identical"
        return (
            f"trees differ: {len(self.added)} added, {len(self.removed)} removed,"
            f" {len(self.changed)} changed"
        )

    def __str__(self) -> str:
        return "\n".join([self.summary(), *self.lines()])


def diff_trees(a: TreeHash, b: TreeHash) -> TreeDiff:
    """Explain how tree ``b`` differs from tree ``a``.

    The result is empty (falsy) exactly when ``a.digest == b.digest``.
    """
    if not isinstance(a, TreeHash) or not isinstance(b, TreeHash):
        raise TypeError("diff_trees() compares two TreeHash objects; call hash_tree() first")
    old = a.by_path()
    new = b.by_path()
    added = tuple(entry for entry in b.entries if entry.path not in old)
    removed = tuple(entry for entry in a.entries if entry.path not in new)
    changed = tuple(
        (old[entry.path], entry)
        for entry in b.entries
        if entry.path in old and old[entry.path] != entry
    )
    became_nonempty: frozenset[str] = frozenset()
    became_empty: frozenset[str] = frozenset()
    if any(entry.kind == "dir" for entry in removed):
        filled = _parents_with_content(b)
        became_nonempty = frozenset(
            entry.path for entry in removed if entry.kind == "dir" and entry.path in filled
        )
    if any(entry.kind == "dir" for entry in added):
        filled = _parents_with_content(a)
        became_empty = frozenset(
            entry.path for entry in added if entry.kind == "dir" and entry.path in filled
        )
    return TreeDiff(
        added=added,
        removed=removed,
        changed=changed,
        became_nonempty=became_nonempty,
        became_empty=became_empty,
    )
