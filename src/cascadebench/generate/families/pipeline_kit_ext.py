"""Verifier kit, layer 4 (additive): per-artifact size limits and a ``key: value`` parser.

Standard library only; knows no task family.  The three frozen kit modules (``pipeline_kit_io``,
``_parse`` and ``_score``) are pinned by the golden digests of ``fertilizer-pipeline`` 1.0.0, so
the two extensions that the engine needs are made here, as a new module that is copied next to
``score.py`` like the others.  Nothing in the three frozen modules changes (a test pins their
SHA-256 digests); every function below is a superset of what it extends:

* :func:`read_candidate` is ``pipeline_kit_score.read_candidate`` with an optional table of size
  limits per path.  Without ``limits`` it returns exactly what the frozen function returns (a
  differential test compares them on random directories).
* :func:`parse_key_values` reads README-style blocks of ``key: value`` lines (a hidden dependent
  that is a collaborator note, T2 of docs/ENGINE_DESIGN.md C.1).

Public names: ``read_candidate``, ``parse_key_values``, ``claim_skeleton_digest``,
``prose_digest``, ``KEY_RE``, ``HARD_LIMIT``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

try:
    from cascadebench.generate.families import pipeline_kit_io as kit_io
    from cascadebench.generate.families import pipeline_kit_parse as kit_parse
    from cascadebench.generate.families import pipeline_kit_score as kit_score
except ImportError:  # copied next to score.py in a task's tests/ directory
    import pipeline_kit_io as kit_io
    import pipeline_kit_parse as kit_parse
    import pipeline_kit_score as kit_score

#: No artifact may be larger than this, whatever a spec asks for (a spec is trusted, but a typo is
#: not: an unbounded read would let a candidate exhaust the verifier's memory).
HARD_LIMIT = 8 * 1024 * 1024
KEY_RE = re.compile(r"[a-z][a-z0-9_]*")
KINDS = ("int", "decimal", "word")


def read_candidate(
    candidate_dir: str | os.PathLike[str],
    paths: list[str],
    parse: Callable[[str, bytes], Any],
    limits: Mapping[str, int] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """``pipeline_kit_score.read_candidate`` with a size limit per path.

    ``limits`` maps a path to the largest size in bytes that the artifact may have; a path that is
    not listed uses ``pipeline_kit_io.MAX_BYTES`` (128 KiB).  A path that is missing, not a regular
    file, too large, not decodable or malformed gets an entry in the returned ``errors`` and none
    in ``parsed``, exactly as in the frozen function.

    Raises:
        ValueError: a limit is not an int in ``1 .. HARD_LIMIT`` (a spec fault, never a candidate's).
    """
    sizes = dict(limits or {})
    for path, size in sizes.items():
        if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= HARD_LIMIT:
            raise ValueError(f"size limit of {path!r} must be an int in 1..{HARD_LIMIT}")
    parsed: dict[str, Any] = {}
    errors: dict[str, str] = {}
    try:
        root_fd = kit_io.open_directory(Path(candidate_dir))
    except OSError:
        return parsed, dict.fromkeys(paths, "unavailable artifact directory")
    try:
        for path in paths:
            try:
                content = kit_io.read_regular(root_fd, path, sizes.get(path, kit_io.MAX_BYTES))
                parsed[path] = parse(path, content)
            except kit_io.InvalidArtifact as exc:
                errors[path] = str(exc)
            except kit_score.CANDIDATE_ERRORS:
                errors[path] = "artifact unavailable or malformed"
    finally:
        os.close(root_fd)
    return parsed, errors


def _value(kind: str, text: str) -> Any:
    if kind == "int":
        return kit_parse.ascii_integer(text)
    if kind == "decimal":
        return kit_parse.ascii_decimal(text)
    if kind == "word":
        return text
    raise ValueError(f"unknown key-value kind {kind!r}")


def prose_digest(text: str, keys: Mapping[str, str]) -> str:
    """The digest that :func:`parse_key_values` reports as ``("prose",)`` for ``text``."""
    return parse_key_values(text, keys, prose=True)[("prose",)]  # type: ignore[no-any-return]


def claim_skeleton_digest(text: str) -> str:
    """The SHA-256 of the skeleton of a document: its lines, a claim line reduced to its id.

    A claim line starts in the first column with ``- [claim:``, wherever it is (a fenced block
    included, as the claim grammar counts it); the digest holds its id and not its sentence, in
    the place where the line is.  Every other line is in it as it is, in order, so an edit of a
    sentence of prose, a claim line moved above the title or into another section, and a lost or
    added line all change it; the sentence of a claim line does not.  A carriage return before a
    line feed is dropped.
    """
    lines = []
    for raw in text.split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw
        if line.startswith("- [claim:"):
            lines.append("\0" + line[len("- [claim:") :].partition("]")[0])
        else:
            lines.append(line)
    return kit_io.sha256_hex("\n".join(lines).encode())


def parse_key_values(text: str, keys: Mapping[str, str], *, prose: bool = False) -> kit_parse.Facts:
    """The declared ``key: value`` lines of a free-text document as facts ``(key,)``.

    ``keys`` maps each declared key to its kind: ``"int"`` (ASCII digits with an optional sign),
    ``"decimal"`` (an ASCII decimal number) or ``"word"`` (the rest of the line).  A line counts
    when it starts in the first column with a declared key, a colon, spaces or tabs and a value;
    it counts wherever it is, inside a fenced block too (as a claim line does).  A line whose key is
    not declared is prose and is ignored.  A declared key that is repeated, or whose value does not
    fit its kind (for example a 5,000-digit number), makes an ``("extra", i)`` fact holding the
    line, so the document is not exact; a declared key that never appears is a missing fact.
    Lines end at LF (a CR before it is dropped); nothing is evaluated.

    With ``prose=True`` every other line is *prose* and must stay as it is, and every result
    line must stay in its place among them: the fact ``("prose",)`` is the SHA-256 of the lines of
    the text joined by LF with each result line reduced to its key, so an edit of a line that is
    not a result line, a result line that moved, was lost or was added all change it, and the value
    of a result line does not.
    """
    for name, kind in keys.items():
        if kind not in KINDS or KEY_RE.fullmatch(name) is None:
            raise ValueError(f"malformed key-value declaration {name!r}: {kind!r}")
    facts: kit_parse.Facts = {}
    extras: list[str] = []
    others: list[str] = []
    for raw in text.split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw
        key, colon, rest = line.partition(":")  # no regular expression on the value: no ReDoS
        if not colon or key not in keys or rest[:1] not in (" ", "\t"):
            others.append(line)
            continue
        value = rest.strip(" \t")
        if not value or KEY_RE.fullmatch(key) is None:
            others.append(line)
            continue
        if (key,) in facts:
            extras.append(line)
            continue
        try:
            facts[(key,)] = _value(keys[key], value)
        except (kit_io.InvalidArtifact, ValueError):
            extras.append(line)
        else:
            others.append("\0" + key)  # the result line stays where it is: its value is free
    facts.update({("extra", i): line for i, line in enumerate(extras)})
    if prose:
        facts[("prose",)] = kit_io.sha256_hex("\n".join(others).encode())
    return facts
