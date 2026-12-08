"""Directed corruptions of a trusted artifact workspace (gate T11b).

Every case differs from the trusted workspace in exactly one artifact, and every case that must
be rejected is *guaranteed* to be a real corruption: its non-whitespace content differs from the
trusted artifact (a payload that equals the original apart from whitespace is skipped with a
reason, never counted as a rejection).  Two expectations exist:

``reject``
    the scorer must return a finite reward below the full reward;
``survive``
    a harmless variation (byte-order mark, CRLF line endings, extra blank lines, a stray NUL):
    the scorer may accept or reject it, but must answer with a valid reward and not crash.

Cases are produced lazily and share one mutable candidate directory, so each must be scored
before the next one is requested.  The groups are ``inventory`` (directory level), ``type``
(the artifact is missing, a directory, a link, a pipe, unreadable, ...), ``encoding`` (the
whole content replaced by empty, undecodable, random, oversized or truncated bytes),
``structure`` (well-formed but wrong documents, another artifact's content, resource bombs),
``executable`` (payloads that create a sentinel file if anything runs or evaluates them) and
``variation`` (the harmless variations above).  A workspace with sub-directories (artifacts are
named by relative path, ``docs/report.md``) also gets the group ``tree``: each directory that
holds artifacts is missing, a file, or a link to a copy with the correct content, and must be
rejected like the corresponding corruption of a single file.
"""

from __future__ import annotations

import contextlib
import os
import random
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from cascadebench.validation.artifacts import parent_directories, relative_files

__all__ = ["DIRECTORY_KINDS", "Case", "Skip", "generate_cases"]

_OVERSIZED: Final = 8 * 1024**2
_BOM: Final = b"\xef\xbb\xbf"


@dataclass(frozen=True)
class Case:
    """One candidate directory to score."""

    name: str
    kind: str
    group: str
    expect: str  # "reject" or "survive"
    path: Path
    artifact: str | None = None


@dataclass(frozen=True)
class Skip:
    """A corruption that does not apply to this artifact, and why (never silently dropped)."""

    name: str
    reason: str


def _clear(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():  # a named pipe or another special file
        path.unlink()


def _sentinel_payloads(suffix: str, sentinel: Path, original: bytes) -> list[tuple[str, bytes]]:
    expression = f"__import__('pathlib').Path({str(sentinel)!r}).write_text('executed')"
    shell = f"$(touch {sentinel}) `touch {sentinel}`"
    if suffix == ".py":
        return [("exec-python", f"{expression}\n".encode())]
    if suffix == ".sh":
        return [("exec-shell", f"#!/bin/sh\ntouch {sentinel}\n".encode())]
    if suffix == ".json":
        import json

        document = json.dumps({"value": expression, "command": shell, "nested": [expression]})
        return [("exec-json-strings", document.encode())]
    if suffix == ".csv":
        header = original.splitlines()[0] if original.strip() else b"a,b"
        row = f"{expression},{shell}".encode()
        return [("exec-csv-cells", header + b"\n" + row + b"\n")]
    if suffix in (".svg", ".xml"):
        text = f'<svg xmlns="http://www.w3.org/2000/svg"><title>{expression}</title></svg>'
        return [("exec-xml-text", text.encode())]
    return [("exec-text", f"# {expression}\n{expression}\n{shell}\n".encode())]


def _structural_payloads(suffix: str, original: bytes) -> list[tuple[str, bytes]]:
    if suffix == ".json":
        return [
            ("json-array", b'["not an object", null]'),
            ("json-scalar", b'"text"'),
            ("json-null", b"null"),
            ("json-empty-object", b"{}"),
            ("json-duplicate-keys", b'{"a": 1, "a": 2}'),
            ("json-nonfinite", b'{"a": NaN, "b": Infinity}'),
            ("json-deep-nesting", b"[" * 50000 + b"]" * 50000),
            ("json-huge-integer", b'{"a": ' + b"9" * 6000 + b"}"),
        ]
    if suffix == ".csv":
        header = (original.splitlines() or [b""])[0]
        return [
            ("csv-wrong-columns", b'"wrong","columns"\n"x","y"\n'),
            ("csv-header-only", header + b"\n"),
            ("csv-unterminated-quote", b'"a,b\nc,d\n'),
            ("csv-extra-row", original.rstrip(b"\n") + b"\nextra,row,that,is,not,there\n"),
            ("csv-huge-field", b"a\n" + b"x" * (4 * 1024**2) + b"\n"),
        ]
    if suffix in (".svg", ".xml"):
        return [
            ("xml-wrong-namespace", b'<svg xmlns="urn:invalid"><rect width="NaN"/></svg>'),
            ("xml-unclosed", b'<svg xmlns="http://www.w3.org/2000/svg"><rect'),
            (
                "xml-entity-expansion",
                b'<?xml version="1.0"?><!DOCTYPE s [<!ENTITY a "aaaaaaaaaa">'
                b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
                b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>'
                b'<svg xmlns="http://www.w3.org/2000/svg"><title>&c;</title></svg>',
            ),
            (
                "xml-external-entity",
                b'<?xml version="1.0"?><!DOCTYPE s [<!ENTITY x SYSTEM "file:///etc/hostname">]>'
                b'<svg xmlns="http://www.w3.org/2000/svg"><title>&x;</title></svg>',
            ),
            (
                "xml-deep-nesting",
                b'<svg xmlns="http://www.w3.org/2000/svg">'
                + b"<g>" * 20000
                + b"</g>" * 20000
                + b"</svg>",
            ),
        ]
    if suffix == ".py":
        return [
            ("py-syntax-error", b"def (:\n"),
            ("py-infinite-loop", b"while True:\n    pass\n"),
        ]
    if suffix == ".sh":
        return [("sh-infinite-loop", b"#!/bin/sh\nwhile true; do :; done\n")]
    return [
        ("text-no-heading", b"no heading, no structure\n"),
        ("text-control-characters", bytes(range(1, 32)) * 8),
    ]


def _variations(original: bytes) -> list[tuple[str, bytes]]:
    middle = len(original) // 2
    return [
        ("utf8-bom", _BOM + original),
        ("crlf-endings", original.replace(b"\n", b"\r\n")),
        ("extra-blank-lines", original + b"\n\n\n"),
        ("nul-inserted", original[:middle] + b"\x00" + original[middle:]),
    ]


def _is_data_line(line: bytes) -> bool:
    """A data-bearing line: it has a digit and is no comment, heading or canary line.

    A record, a key and its value, a claim, a drawn axis or bar.  What a family allows to be free
    text (comments, headings, prose) is kept out by the rule that a data line has a digit and
    does not start with ``#``.
    """
    return bool(
        line.strip()
        and not line.lstrip().startswith(b"#")
        and b"cascadebench-canary" not in line
        and any(48 <= c <= 57 for c in line)
    )


def _duplicate_data_line(original: bytes) -> bytes | None:
    """``original`` with its first data line written twice, or None.

    A repeated record, key, claim or element is wrong whatever the format (a duplicate id, a
    duplicate key, a repeated claim, a second bar), so it must be rejected.
    """
    lines = original.split(b"\n")
    for index, line in enumerate(lines):
        if _is_data_line(line):
            return b"\n".join([*lines[: index + 1], line, *lines[index + 1 :]])
    return None


_DELETED_LINES: Final = 16


def _delete_data_lines(original: bytes) -> list[tuple[str, bytes]]:
    """``original`` without one data line, for up to sixteen such lines spread over the file.

    Taking a record, a key, a claim, an axis or a bar away changes what the artifact says, so
    every scorer must reject it.  Every such line is removed in turn (the first, the last and
    evenly spaced ones when there are more than the cap).
    """
    lines = original.split(b"\n")
    wanted = [index for index, line in enumerate(lines) if _is_data_line(line)]
    if len(wanted) > _DELETED_LINES:
        last = len(wanted) - 1
        wanted = [wanted[round(k * last / (_DELETED_LINES - 1))] for k in range(_DELETED_LINES)]
    return [
        (f"deleted-data-line-{number}", b"\n".join(lines[:index] + lines[index + 1 :]))
        for number, index in enumerate(wanted, 1)
    ]


def _payloads(
    name: str, original: bytes, others: dict[str, bytes], sentinel: Path
) -> Iterator[tuple[str, str, str, bytes]]:
    """``(kind, group, expect, payload)`` replacing the whole content of one artifact."""
    suffix = Path(name).suffix.lower()
    rng = random.Random(f"cascadebench-fuzz/{name}")
    stripped = original.rstrip()
    yield "empty", "encoding", "reject", b""
    yield "invalid-utf8", "encoding", "reject", b"\xff\xfe\x00\xc3\x28\xa0\xa1"
    yield "garbage-bytes", "encoding", "reject", rng.randbytes(97)
    yield "truncated", "encoding", "reject", stripped[: len(stripped) // 2]
    yield "oversized", "encoding", "reject", b"x" * _OVERSIZED
    duplicated = _duplicate_data_line(original)
    if duplicated is not None:
        yield "duplicated-data-line", "structure", "reject", duplicated
    for kind, payload in _delete_data_lines(original):
        yield kind, "structure", "reject", payload
    swap = next(
        (data for other, data in others.items() if other != name and data != original), None
    )
    if swap is not None:
        yield "swapped-with-another-artifact", "structure", "reject", swap
    for kind, payload in _structural_payloads(suffix, original):
        yield kind, "structure", "reject", payload
    for kind, payload in _sentinel_payloads(suffix, sentinel, original):
        yield kind, "executable", "reject", payload
    for kind, payload in _variations(original):
        yield kind, "variation", "survive", payload


#: Corruptions of a whole directory of a nested workspace; each must be rejected.
DIRECTORY_KINDS: Final = (
    "directory-missing",
    "directory-replaced-by-file",
    "directory-symlink-to-correct-content",
)


def _directory_cases(
    pristine: Path, target: Path, work: Path, directories: list[str]
) -> Iterator[Case]:
    """Corruptions of each directory that holds artifacts (nested workspaces only).

    Every artifact below the directory is missing, or reachable only through a link, so a
    scorer that rejects the missing or linked *file* must reject these too.  ``target`` is
    restored to the pristine tree after each case.
    """
    outside = work / "outside-directory"
    for name in directories:
        directory = target / name

        def restore(directory: Path = directory, name: str = name) -> None:
            _clear(directory)
            shutil.copytree(pristine / name, directory, symlinks=True)

        def case(kind: str, _name: str = name) -> Case:
            return Case(f"{_name}/:{kind}", kind, "tree", "reject", target, f"{_name}/")

        _clear(directory)
        yield case("directory-missing")
        directory.write_bytes(b"this is a file where a directory belongs\n")
        yield case("directory-replaced-by-file")
        _clear(directory)
        shutil.rmtree(outside, ignore_errors=True)
        shutil.copytree(pristine / name, outside, symlinks=True)
        directory.symlink_to(outside, target_is_directory=True)
        yield case("directory-symlink-to-correct-content")
        restore()
    shutil.rmtree(outside, ignore_errors=True)


def generate_cases(
    pristine: Path, work: Path, sentinel: Path, exclude: frozenset[str] = frozenset()
) -> Iterator[Case | Skip]:
    """Every corruption of ``pristine`` (a trusted workspace), one artifact at a time.

    Artifacts are the regular files of the tree, named by their relative POSIX path, except the
    paths in ``exclude`` (the task's verified scratch paths, ``scratch.py``: they stay in every
    candidate as they are and are never corrupted or used as another artifact's content); a nested
    workspace also gets the three directory corruptions of :data:`DIRECTORY_KINDS` for every
    directory that holds artifacts, after all file corruptions.
    """
    names = [name for name in relative_files(pristine) if name not in exclude]
    originals = {name: (pristine / name).read_bytes() for name in names}
    # Directory-level cases.
    empty = work / "case-empty-directory"
    empty.mkdir()
    yield Case("empty-directory", "empty-directory", "inventory", "reject", empty)
    yield Case(
        "missing-directory", "missing-directory", "inventory", "reject", work / "case-missing"
    )
    linked = work / "case-linked-directory"
    linked.symlink_to(pristine, target_is_directory=True)
    yield Case("directory-symlink", "directory-symlink", "inventory", "survive", linked)

    target = work / "candidate"
    shutil.copytree(pristine, target)
    outside = work / "outside-candidate"
    for name in names:
        artifact = target / name
        original = originals[name]

        def restore(artifact: Path = artifact, original: bytes = original) -> None:
            _clear(artifact)
            artifact.write_bytes(original)

        def case(kind: str, group: str, expect: str, _name: str = name) -> Case:
            return Case(f"{_name}:{kind}", kind, group, expect, target, _name)

        _clear(artifact)
        yield case("missing", "type", "reject")
        artifact.mkdir()
        yield case("directory", "type", "reject")
        _clear(artifact)
        outside.write_bytes(original)
        artifact.symlink_to(outside)
        yield case("symlink-to-correct-content", "type", "reject")
        _clear(artifact)
        artifact.symlink_to(work / "does-not-exist")
        yield case("dangling-symlink", "type", "reject")
        _clear(artifact)
        os.mkfifo(artifact)
        yield case("named-pipe", "type", "reject")
        _clear(artifact)
        artifact.write_bytes(original)
        artifact.chmod(0)
        if os.access(artifact, os.R_OK):
            yield Skip(
                f"{name}:unreadable", "the scorer can read a mode-000 file (running as root)"
            )
        else:
            yield case("unreadable", "type", "reject")
        artifact.chmod(0o644)
        wrong = next((o for o in names if o != name and originals[o] != original), None)
        if wrong is None:
            yield Skip(f"{name}:hard-link-to-wrong-content", "no artifact with different content")
        else:
            # The link target lives outside the candidate, so no other artifact's link count changes.
            _clear(artifact)
            other = work / "outside-wrong-content"
            other.write_bytes(originals[wrong])
            os.link(other, artifact)
            yield case("hard-link-to-wrong-content", "type", "reject")
            other.unlink()
        restore()
        stripped = original.strip()
        for kind, group, expect, payload in _payloads(name, original, originals, sentinel):
            if expect == "reject" and payload.strip() == stripped:
                yield Skip(
                    f"{name}:{kind}",
                    "identical to the trusted artifact apart from whitespace: not a corruption",
                )
                continue
            artifact.write_bytes(payload)
            yield case(kind, group, expect)
        restore()
    with contextlib.suppress(OSError):
        outside.unlink()
    yield from _directory_cases(pristine, target, work, parent_directories(names))
