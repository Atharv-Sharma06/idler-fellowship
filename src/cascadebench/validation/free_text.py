"""Text that a task family's *published* rules leave free (gate T04c).

T04c changes the meaning of one preserved line at a time and requires the scorer to reject it.
That is right wherever the scorer judges the line.  Some families state in the documents the
agent reads that part of a file is not judged: the ``fertilizer-pipeline`` workspace says
(``FORMATS.md`` R6, R9 and R11) that comments of ``config/analysis.toml`` and the headings, fenced
blocks and digit-free prose of the hand-written documents are free text, so a typo there is no
defect and a scorer that accepts it is correct.  Treating every such line as a blind spot of the
scorer would fail a correct scorer; ignoring the lines would weaken the gate.

A *policy* is the gate's reading of those published rules.  For each preserved line it returns:

* ``None``: the line is judged; the ordinary edit applies;
* :class:`Skip`: the family's rules leave the line free; it is listed in the evidence, with the
  rule, and not edited;
* :class:`Replace`: the family's rules judge the line by a *different* property than the ordinary
  edit changes; the edit that breaks that property is used instead (for digit-free prose, a digit).

Policies exist only for families named here, are derived from the family's public documents
(never from its scorer), and never apply to files the family requires to stay byte-identical.
The default is strict: an unknown family has no free text.  Standard library only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

__all__ = ["POLICIES", "LinePolicy", "Replace", "Skip", "policy_for"]


@dataclass(frozen=True)
class Skip:
    """The family's published rules leave this line free."""

    reason: str


@dataclass(frozen=True)
class Replace:
    """The family judges this line by a property the ordinary edit does not change."""

    after: str
    reason: str


#: ``policy(artifact, lines, index)`` for the preserved line ``lines[index]`` of ``artifact``.
LinePolicy = Callable[[str, list[str], int], Skip | Replace | None]

_FENCE: Final = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING: Final = re.compile(r"^\s{0,3}#{1,6}(?: |$)")
_CLAIM: Final = re.compile(r"^- \[claim:")


def _fenced(lines: list[str], index: int) -> bool:
    """Whether ``lines[index]`` lies inside (or opens, or closes) a fenced block (R6)."""
    opener: str | None = None
    for number, line in enumerate(lines[: index + 1]):
        match = _FENCE.match(line)
        if match is None:
            continue
        fence = match.group(1)
        if opener is None:
            opener = fence
            if number == index:
                return True
        elif fence[0] == opener[0] and len(fence) >= len(opener):
            opener = None
            if number == index:
                return True
    return opener is not None


def _reachable(workspace: Path, source: str) -> set[str]:
    """Files reachable from ``source`` through ``dependency_graph.json`` (FORMATS.md R1)."""
    try:
        graph = json.loads((workspace / "dependency_graph.json").read_text(encoding="utf-8"))
        edges = [(str(e["from"]), str(e["to"])) for e in graph["edges"]]
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    found: set[str] = set()
    pending = [source]
    while pending:
        node = pending.pop()
        for start, end in edges:
            if start == node and end not in found:
                found.add(end)
                pending.append(end)
    return found


def _pipeline(workspace: Path) -> LinePolicy:
    """The ``fertilizer-pipeline`` rules (``FORMATS.md`` R1, R6, R9, R11).

    * R9: ``config/analysis.toml`` is compared by value, "comments and layout are free": a
      comment line is free.
    * R1: a file the correction affects (reachable from the register in the dependency graph) is
      compared by its values; a file it does not affect must stay byte-for-byte unchanged, so
      nothing in it is free.
    * R6: in the hand-written ``docs/*.md`` that the correction affects, headings, blank lines
      and fenced blocks are free; every other line that is not a claim line must hold no digit
      and none of the listed words, so a digit is what changes its meaning.
    """
    affected = _reachable(workspace, "data/readings.csv")

    def policy(artifact: str, lines: list[str], index: int) -> Skip | Replace | None:
        line = lines[index]
        if artifact.endswith(".toml"):
            if line.lstrip().startswith("#"):
                return Skip("comment of the configuration: FORMATS.md R9 compares it by value")
            return None
        if artifact.startswith("docs/") and artifact.endswith(".md") and artifact in affected:
            if _CLAIM.match(line):
                return None
            if _HEADING.match(line):
                return Skip("heading of a document: FORMATS.md R6 exempts headings")
            if _fenced(lines, index):
                return Skip("fenced block of a document: FORMATS.md R6 exempts it")
            return Replace(
                f"{line} 7",
                "untagged prose of a document holds no digit (FORMATS.md R6): a digit is the edit",
            )
        return None

    return policy


#: Family name (``[metadata.generator].family``) -> policy builder taking the baseline workspace.
#: ``cascade-c1d1`` (the engine's first cell, docs/ENGINE.md) keeps the pipeline family's file
#: names and its FORMATS.md rules R1, R6, R9 and R11 (generated from the same spec objects as its
#: scorer), so the same published rules leave the same lines free.  Every further engine cell
#: needs its own entry or, better, a declaration in the task (docs/DECISIONS.md R-4 and the
#: gates review, decision 14).
POLICIES: Final[Mapping[str, Callable[[Path], LinePolicy]]] = {
    "fertilizer-pipeline": _pipeline,
    "cascade-c1d1": _pipeline,
}


def policy_for(family: object, workspace: Path) -> LinePolicy | None:
    """The policy of ``family`` read from its baseline ``workspace``, or None (strict)."""
    build = POLICIES.get(family) if isinstance(family, str) else None
    return None if build is None else build(workspace)
