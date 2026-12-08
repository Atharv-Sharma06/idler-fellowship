"""Verifier kit, layer 2: strict parsers that turn an artifact into typed *facts*.

Standard library only; knows no task family.  A *fact* is one typed value under a key (a tuple of
strings and integers): a CSV cell, a JSON leaf, a claim slot, a figure attribute.  Parsers never
execute or evaluate anything from the candidate.  Every defect of candidate content raises
``InvalidArtifact`` (or a library error that ``read_candidate`` in ``pipeline_kit_score`` maps to
one); a family layer decides which facts it expects.

Public names: ``Facts``, ``Parsed``, ``flatten_facts``, ``json_load``, ``toml_load``,
``ascii_integer``, ``ascii_decimal``, ``svg_number``, ``csv_table``, ``SvgNode``, ``SvgDocument``,
``parse_svg``, ``ClaimSpec``, ``ZoneRules``, ``parse_claim_lines``.
"""

from __future__ import annotations

import csv
import json
import math
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree

try:
    from cascadebench.generate.families.pipeline_kit_io import InvalidArtifact
except ImportError:  # copied next to score.py in a task's tests/ directory
    from pipeline_kit_io import InvalidArtifact

FactKey = tuple[str | int, ...]
Facts = dict[FactKey, Any]

# ASCII digits only: `\d` and float() also accept other scripts' digits (and float() accepts "1_0").
INTEGER_RE = re.compile(r"[+-]?[0-9]+")
DECIMAL_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
SVG_NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
SVG_NS = "{http://www.w3.org/2000/svg}"
PAINT_RE = re.compile(r"#[0-9a-f]{3}(?:[0-9a-f]{3})?|[a-z]+", re.IGNORECASE)
INVISIBLE_PAINT = {"none", "transparent", "white", "#fff", "#ffffff"}
#: Unicode general categories of characters that cannot be seen: control, format, separators.
INVISIBLE_CATEGORIES = ("Cc", "Cf", "Zl", "Zp")


@dataclass
class Parsed:
    """The facts of one artifact and, optionally, the typed structure behind them."""

    facts: Facts
    data: Any = None


# ----------------------------------------------------------------------------- generic values


def flatten_facts(value: Any, prefix: FactKey = ()) -> Facts:
    """Every leaf of nested dicts and lists under its path; an empty container is one leaf."""
    if isinstance(value, dict) and value:
        return {
            key: item
            for name, part in value.items()
            for key, item in flatten_facts(part, (*prefix, name)).items()
        }
    if isinstance(value, list) and value:
        return {
            key: item
            for index, part in enumerate(value)
            for key, item in flatten_facts(part, (*prefix, index)).items()
        }
    return {prefix: value}


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key, value in pairs:
        if key in values:
            raise InvalidArtifact("duplicate JSON key")
        values[key] = value
    return values


def _bad_json_number(_: str) -> Any:
    raise InvalidArtifact("non-finite JSON number")


def _json_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise InvalidArtifact("non-finite JSON number")
    return value


def json_load(text: str) -> Any:
    """JSON with duplicate keys and non-finite numbers (NaN, Infinity, 1e999) refused."""
    return json.loads(
        text,
        object_pairs_hook=_object,
        parse_constant=_bad_json_number,
        parse_float=_json_float,
    )


def toml_load(text: str) -> dict[str, Any]:
    """TOML through ``tomllib`` (duplicate keys and tables are refused by the parser)."""
    return tomllib.loads(text)


def ascii_integer(text: str) -> int:
    """An integer in ASCII: an optional sign and digits, nothing else."""
    if INTEGER_RE.fullmatch(text) is None:
        raise InvalidArtifact("not an integer")
    return int(text)


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise InvalidArtifact("non-finite number")
    return value


def ascii_decimal(text: str) -> float:
    """A decimal number in ASCII: sign, digits, one point; no exponent, separator or underscore."""
    if DECIMAL_RE.fullmatch(text) is None:
        raise InvalidArtifact("not a decimal number")
    return _finite(float(text))


def svg_number(text: str) -> float:
    """An SVG attribute number: ASCII decimal with an optional exponent."""
    stripped = text.strip()
    if SVG_NUMBER_RE.fullmatch(stripped) is None:
        raise InvalidArtifact("attribute is not an SVG number")
    return _finite(float(stripped))


# ----------------------------------------------------------------------------- CSV


def csv_table(text: str, header: tuple[str, ...]) -> list[dict[str, str]]:
    """Rows of a CSV file whose header is exactly ``header``.

    Spaces and tabs at the end of a line are ignored, blank lines are skipped, quoting and the
    line ending (LF or CRLF) are free.  A row with another number of cells, an empty cell or no row
    at all is invalid.
    """
    lines = (line.rstrip(" \t\r") for line in text.split("\n"))
    rows = [r for r in csv.reader(lines, strict=True) if r]
    if not rows or rows[0] != list(header):
        raise InvalidArtifact("unexpected CSV header")
    out = []
    for cells in rows[1:]:
        if len(cells) != len(header) or any(not cell for cell in cells):
            raise InvalidArtifact("incomplete CSV row")
        out.append(dict(zip(header, cells, strict=True)))
    if not out:
        raise InvalidArtifact("no CSV rows")
    return out


# ----------------------------------------------------------------------------- SVG


@dataclass
class SvgNode:
    tag: str  # local name; empty for an element outside the SVG namespace
    attrs: dict[str, str]
    text: str  # the text content, whitespace collapsed


@dataclass
class SvgDocument:
    root: dict[str, str]
    nodes: list[SvgNode] = field(default_factory=list)  # in document order, root first


def _visible_paint(value: str) -> bool:
    paint = value.strip().lower()
    return PAINT_RE.fullmatch(paint) is not None and paint not in INVISIBLE_PAINT


def parse_svg(
    text: str,
    allowed_elements: set[str],
    allowed_attributes: set[str],
    max_stroke_width: float = 5.0,
) -> SvgDocument:
    """An SVG document under a plot schema; the family layer interprets the nodes.

    Refused: a DOCTYPE or ENTITY declaration; an element or attribute outside the allow-lists
    (namespaced attributes included); a nested ``svg``; children inside ``line``, ``text``,
    ``rect``, ``title`` or ``desc``; a ``width``, ``height`` or ``font-size`` that is not a
    positive number; a ``fill`` on ``svg``, ``rect``, ``text`` or ``g`` that hides content; a
    ``line`` with a hidden stroke or a stroke wider than ``max_stroke_width``.
    """
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, flags=re.IGNORECASE):
        raise InvalidArtifact("document declarations are outside the plot schema")
    root = ElementTree.fromstring(text)
    if root.tag != f"{SVG_NS}svg":
        raise InvalidArtifact("expected an SVG root")
    if not root.attrib.get("viewBox"):
        raise InvalidArtifact("missing SVG viewBox")
    nodes = []
    for node in root.iter():
        tag = node.tag.removeprefix(SVG_NS) if node.tag.startswith(SVG_NS) else ""
        if tag not in allowed_elements or node.attrib.keys() - allowed_attributes:
            raise InvalidArtifact("SVG has elements or attributes outside the plot schema")
        if tag == "svg" and node is not root:
            raise InvalidArtifact("nested plot viewport")
        if tag not in {"svg", "g"} and len(node):
            raise InvalidArtifact("plot elements are unexpectedly nested")
        if tag in {"svg", "rect", "text", "g"}:
            for key in ("width", "height", "font-size"):
                if key in node.attrib and svg_number(node.attrib[key].removesuffix("px")) <= 0:
                    raise InvalidArtifact("SVG has nonpositive plotting dimensions")
            if "fill" in node.attrib and not _visible_paint(node.attrib["fill"]):
                raise InvalidArtifact("SVG hides plotting content")
        if tag == "line" and (
            not _visible_paint(node.get("stroke", ""))
            or not 0
            < svg_number(node.get("stroke-width", "1").removesuffix("px"))
            <= max_stroke_width
        ):
            raise InvalidArtifact("hidden chart line")
        nodes.append(SvgNode(tag, dict(node.attrib), " ".join((node.text or "").split())))
    return SvgDocument(dict(root.attrib), nodes)


# ----------------------------------------------------------------------------- claim lines

CLAIM_LINE = re.compile(r"- \[claim:([a-z0-9_]+)\] (.+)")
HEADING = re.compile(r"#{1,6}(?: |$)")
FENCE_OPEN = re.compile(r" {0,3}(`{3,}|~{3,})")
FENCE_CLOSE = re.compile(r" {0,3}(`{3,}|~{3,})[ \t]*")


@dataclass(frozen=True)
class ClaimSpec:
    """The grammar of one claim id: the document it belongs to, a pattern and its slots.

    ``pattern`` is a regular expression for the whole normalised sentence (ASCII, no flags);
    each of its groups fills one slot, ``slots`` is a tuple of ``(name, kind)`` with ``kind`` one
    of ``"int"`` (digits), ``"decimal"`` (an ASCII decimal number) or ``"word"`` (the text).
    """

    document: str
    pattern: str
    slots: tuple[tuple[str, str], ...]


class ZoneRules:
    """The no-claim zone: what an untagged line of a hand-maintained document may not contain.

    A line violates the zone if it holds a Unicode number character (a digit of any script, a
    fraction, a superscript), an invisible character (control other than tab, format, line or
    paragraph separator) or one of ``words`` (ASCII-case-insensitive, as a whole word: the
    neighbouring characters are not ASCII letters).
    """

    def __init__(self, words: tuple[str, ...]) -> None:
        self.words = tuple(words)
        self._pattern = re.compile(
            r"(?<![A-Za-z])(?:" + "|".join(re.escape(w) for w in self.words) + r")(?![A-Za-z])",
            re.IGNORECASE | re.ASCII,
        )

    def violates(self, line: str) -> bool:
        for char in line:
            category = unicodedata.category(char)
            if category.startswith("N") or (char != "\t" and category in INVISIBLE_CATEGORIES):
                return True
        return self._pattern.search(line) is not None


def _slot_value(kind: str, text: str) -> Any:
    if kind == "decimal":
        return ascii_decimal(text)
    if kind == "int":
        return int(text)
    return text


def parse_claim_lines(
    text: str, document: str, grammar: dict[str, ClaimSpec], zone: ZoneRules
) -> Facts:
    """The claim lines of a hand-maintained Markdown document as facts.

    A claim line starts in the first column with ``- [claim:ID] `` and counts wherever it is,
    inside a fenced block too.  Its sentence (spaces and tabs collapsed) must match the grammar of
    ``ID`` for this ``document``; the slots become facts ``(ID, slot)``.  An unknown id, an id of
    another document, a repeated id or a sentence that does not match is an *extra* fact
    ``("extra", i)`` holding the line.  Every other line is untagged: blank lines, headings and
    lines inside a fenced block are exempt, the others must satisfy ``zone`` or they become
    ``("untagged", i)`` facts.  Lines end at LF (a CR before it is dropped); nothing is evaluated.
    """
    facts: Facts = {}
    extras: list[str] = []
    untagged: list[str] = []
    seen: set[str] = set()
    fence: tuple[str, int] | None = None
    for raw in text.split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw
        match = CLAIM_LINE.fullmatch(line)
        if match is not None:
            claim_id, sentence = match.groups()
            sentence = re.sub(r"[ \t]+", " ", sentence).strip(" \t")
            spec = grammar.get(claim_id)
            values = None
            if spec is not None and spec.document == document and claim_id not in seen:
                found = re.fullmatch(spec.pattern, sentence)
                if found is not None:
                    try:
                        values = {
                            name: _slot_value(kind, group)
                            for (name, kind), group in zip(spec.slots, found.groups(), strict=True)
                        }
                    except (InvalidArtifact, ValueError):
                        values = None  # an unreadable number (for example 5000 digits)
            if values is None:
                extras.append(line)
            else:
                seen.add(claim_id)
                facts.update({(claim_id, slot): value for slot, value in values.items()})
            continue
        if fence is not None:
            closing = FENCE_CLOSE.fullmatch(line)
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= fence[1]:
                fence = None
            continue
        opening = FENCE_OPEN.match(line)
        if opening is not None:
            fence = (opening.group(1)[0], len(opening.group(1)))
            continue
        if not line.strip(" \t") or HEADING.match(line):
            continue
        if zone.violates(line):
            untagged.append(line)
    facts.update({("extra", i): line for i, line in enumerate(extras)})
    facts.update({("untagged", i): line for i, line in enumerate(untagged)})
    return facts
