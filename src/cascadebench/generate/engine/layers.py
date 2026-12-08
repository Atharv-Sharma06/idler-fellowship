"""The true dependency graph, the published graph, depth and reachability.

Standard library only.  A *graph* is a list of ``(source, destination, kind)`` triples with kind
``generated`` (a script rebuilds the destination) or ``manual`` (a person maintains it).  The scenario
supplies the TRUE graph; the published graph (``dependency_graph.json``) is the true graph minus
the edges that touch a hidden dependent (an artifact with ``in_graph=False``, T2 and up).  At T1
the two are equal.

Three questions the rest of the engine asks:

* :func:`reachable`: which artifacts can a correction of ``starts`` reach?  The scorer compares
  exactly these by value and every other artifact byte for byte (invariant I-6).
* :func:`longest_chain`: the ``dependency_depth`` factor, measured on the TRUE graph.
* :func:`ancestors`: the inputs, configuration and code that the reachable artifacts are built from
  (the files an end-to-end check must be able to trust).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

try:
    from cascadebench.generate.engine.model import ArtifactSpec, EngineError
except ImportError:  # copied next to score.py in a task's tests/ directory
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from engine_model import ArtifactSpec, EngineError

__all__ = [
    "ancestors",
    "check_edges",
    "graph_json_text",
    "longest_chain",
    "published_edges",
    "reachable",
]

Edge = tuple[str, str, str]


def check_edges(edges: Iterable[Edge], paths: Iterable[str]) -> None:
    """Every edge joins known paths, has a kind, and the graph has no cycle.

    Raises:
        EngineError: naming the first defect.
    """
    known = set(paths)
    children: dict[str, list[str]] = {}
    for source, destination, kind in edges:
        if source not in known or destination not in known:
            raise EngineError(f"edge {source} -> {destination} names an unknown artifact")
        if kind not in ("generated", "manual"):
            raise EngineError(f"edge {source} -> {destination} has kind {kind!r}")
        children.setdefault(source, []).append(destination)
    state: dict[str, int] = {}

    def visit(node: str) -> None:
        if state.get(node) == 1:
            raise EngineError(f"the dependency graph has a cycle through {node}")
        if state.get(node) == 2:
            return
        state[node] = 1
        for child in children.get(node, []):
            visit(child)
        state[node] = 2

    for node in sorted(known):
        visit(node)


def _children(edges: Iterable[Edge]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for source, destination, _ in edges:
        out.setdefault(source, []).append(destination)
    return out


def reachable(edges: Iterable[Edge], starts: Iterable[str]) -> set[str]:
    """Every artifact that can be reached from ``starts`` along edges (the starts excluded)."""
    children = _children(edges)
    starts = set(starts)
    seen: set[str] = set()
    stack = list(starts)
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in seen:
                seen.add(child)
                stack.append(child)
    return seen - starts


def ancestors(edges: Iterable[Edge], targets: Iterable[str]) -> set[str]:
    """Every artifact from which one of ``targets`` can be reached (the targets excluded)."""
    reverse = _children((destination, source, kind) for source, destination, kind in edges)
    targets = set(targets)
    seen: set[str] = set()
    stack = list(targets)
    while stack:
        for parent in reverse.get(stack.pop(), []):
            if parent not in seen:
                seen.add(parent)
                stack.append(parent)
    return seen - targets


def longest_chain(edges: Iterable[Edge], start: str) -> int:
    """The number of edges on the longest path that starts at ``start`` (0 if there is none)."""
    children = _children(edges)
    memo: dict[str, int] = {}

    def longest(node: str) -> int:
        if node not in memo:
            memo[node] = max((1 + longest(child) for child in children.get(node, [])), default=0)
        return memo[node]

    return longest(start)


def published_edges(edges: Iterable[Edge], specs: Iterable[ArtifactSpec]) -> list[Edge]:
    """The edges that ``dependency_graph.json`` lists: those between artifacts that are in the graph."""
    hidden = {spec.path for spec in specs if not spec.in_graph}
    return [e for e in edges if e[0] not in hidden and e[1] not in hidden]


def graph_json_text(edges: Iterable[Edge]) -> str:
    """``dependency_graph.json`` as ``fertilizer-pipeline`` 1.0.0 wrote it: sorted, indented, LF."""
    ordered = sorted({(s, d, k) for s, d, k in edges})
    value: dict[str, Any] = {
        "edges": [{"from": s, "kind": k, "to": d} for s, d, k in ordered],
        "nodes": sorted({n for s, d, _ in ordered for n in (s, d)}),
    }
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
