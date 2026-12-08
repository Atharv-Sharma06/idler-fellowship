"""An independent scorer for fertilizer-pipeline candidates.

A test-library module (no tests of its own): test_pipeline_differential.py uses it.

It was written from three public documents only: the task's ``instruction.md``, the
``FORMATS.md`` of its workspace and docs/METRICS.md section 10, plus the baseline workspace that
the agent receives.  It shares no code with the shipped scorer or with the verifier kit and did not
read them.  Where the two documents leave a choice open, the choice is made here in a different way
on purpose (exact Decimal arithmetic instead of floats, a claim grammar compiled from the table of
FORMATS.md instead of hand-written patterns, a whole-text CSV state machine, a token based
vocabulary check, ``lstat`` path checks instead of ``O_NOFOLLOW``).

Even the ground truth is derived here: the invalid readings come from the review paragraph of the
instruction applied to the baseline files, not from the hidden reference.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
import tomllib
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from decimal import Decimal, getcontext
from pathlib import Path

getcontext().prec = 60

LIMIT = 128 * 1024
TOL_NUMBER = Decimal("0.0005")
TOL_GEOMETRY = Decimal("0.05")
TREATMENTS = ("control", "fertilizer_a", "fertilizer_b")
FERTILIZERS = TREATMENTS[1:]
DYNAMIC_METADATA = {"included_n", "excluded_ids", "review_id"}


class Reject(Exception):
    """The candidate artifact is unusable under its published format."""


# ------------------------------------------------------------------------------ file access


def read_artifact(directory: Path, relative: str) -> bytes:
    """One regular file below ``directory``; no link on the way, at most 128 KiB, no NUL."""
    current = Path(directory)
    parts = relative.split("/")
    try:
        for part in parts[:-1]:
            current = current / part
            info = current.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise Reject("a path component is not a plain directory")
        current = current / parts[-1]
        info = current.lstat()
    except OSError as exc:
        raise Reject(f"unavailable: {type(exc).__name__}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise Reject("not a regular file")
    if info.st_size > LIMIT:
        raise Reject("too large")
    try:
        with current.open("rb") as stream:
            data = stream.read(LIMIT + 1)
    except OSError as exc:
        raise Reject("unreadable") from exc
    if len(data) > LIMIT or b"\x00" in data:
        raise Reject("too large or binary")
    return data


def as_text(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Reject("not UTF-8") from exc
    if text[:1] == "\ufeff":
        raise Reject("byte order mark")
    return text


# ------------------------------------------------------------------------------ numbers

_INT = re.compile(r"[+-]?[0-9]+")
_DEC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
_SVGNUM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def to_int(cell: str) -> int:
    if _INT.fullmatch(cell) is None:
        raise Reject("not an integer")
    return int(cell)


def _finite(value: Decimal) -> Decimal:
    if not value.is_finite() or value.adjusted() > 308:
        raise Reject("not finite")
    return value


def to_decimal(cell: str) -> Decimal:
    if _DEC.fullmatch(cell) is None:
        raise Reject("not a decimal")
    return _finite(Decimal(cell))


def svg_decimal(cell: str) -> Decimal:
    cell = cell.strip()
    if _SVGNUM.fullmatch(cell) is None:
        raise Reject("not an svg number")
    try:
        value = Decimal(cell)
    except ArithmeticError as exc:
        raise Reject("bad number") from exc
    return _finite(value)


# ------------------------------------------------------------------------------ CSV


def split_records(text: str) -> list[list[str]]:
    """RFC 4180 records of a whole text; a record ends at an unquoted LF (CRLF is accepted).

    A quote that starts a cell opens a quoted cell; a quote inside an unquoted cell is an ordinary
    character; after a closing quote only a comma, the end of the record or spaces and tabs before
    the end of the record may follow.
    """
    records: list[list[str]] = []
    cells: list[str] = []
    buf: list[str] = []
    i, n = 0, len(text)
    in_quote = quoted = padded = False
    while i < n:
        c = text[i]
        if in_quote:
            if c == '"':
                if i + 1 < n and text[i + 1] == '"':
                    buf.append('"')
                    i += 2
                    continue
                in_quote = False
            else:
                buf.append(c)
            i += 1
            continue
        if c == '"' and not buf and not quoted:
            in_quote = quoted = True
        elif c == '"' and quoted:
            raise Reject("text after a closing quote")
        elif c == ",":
            if padded:
                raise Reject("text after a closing quote")
            cells.append("".join(buf))
            buf, quoted, padded = [], False, False
        elif c == "\r":
            # FORMATS.md R1: the line ending is LF or CRLF.  A CR that is followed by anything but
            # blanks and the LF is not a line ending and not a character of a cell: refused.
            end = text.find("\n", i)
            end = n if end < 0 else end
            if text[i:end].strip(" \t\r"):
                raise Reject("a carriage return that is not part of CRLF")
            i = end
            continue
        elif c == "\n":
            last = "".join(buf)
            cells.append(last if quoted else last.rstrip(" \t"))
            records.append(cells)
            cells, buf, quoted, padded = [], [], False, False
        elif quoted:
            if c not in " \t":
                raise Reject("text after a closing quote")
            padded = True
        else:
            buf.append(c)
        i += 1
    if in_quote:
        raise Reject("unterminated quote")
    if buf or cells or quoted:
        last = "".join(buf)
        cells.append(last if quoted else last.rstrip(" \t"))
        records.append(cells)
    return records


def csv_rows(text: str, header: list[str]) -> list[dict[str, str]]:
    """Rows under an exact header; spaces and tabs at the end of an unquoted record are dropped."""
    out: list[dict[str, str]] = []
    records = []
    for record in split_records(text):
        if len(record) == 1 and record[0].strip(" \t") == "":
            continue
        records.append(record)
    if not records or records[0] != header:
        raise Reject("header")
    for record in records[1:]:
        if len(record) != len(header):
            # trailing spaces after the last unquoted cell were already dropped by strip below
            raise Reject("row width")
        out.append(dict(zip(header, record, strict=True)))
    if not out:
        raise Reject("no rows")
    for row in out:
        for cell in row.values():
            if cell == "":
                raise Reject("empty cell")
    return out


# ------------------------------------------------------------------------------ artifact parsers

REGISTER, INCLUDED, TABLE = (
    "data/readings.csv",
    "results/included_readings.csv",
    "results/growth_table.csv",
)
STATS, FIGURE, METADATA = "results/growth_stats.json", "figures/growth.svg", "metadata.json"
CONFIG = "config/analysis.toml"
DOCS = ("docs/growth_report.md", "docs/summary.md", "docs/abstract.md")
INCLUDED_HEADER = [
    "record_id",
    "session",
    "treatment",
    "tray",
    "sensor_id",
    "offset_mm",
    "growth_mm",
]
TABLE_HEADER = ["treatment", "n", "mean_mm", "sd_mm", "se_mm", "difference_mm"]
A_DERIVED = (INCLUDED, TABLE, STATS, FIGURE, METADATA)


def parse_register(data: bytes, header: list[str]) -> tuple[dict, dict]:
    """(facts, rows by id) of a register."""
    facts: dict = {}
    rows: dict = {}
    for cells in csv_rows(as_text(data), header):
        rid = cells["record_id"]
        if rid in rows:
            raise Reject("duplicate id")
        if cells["valid"] not in ("true", "false"):
            raise Reject("valid flag")
        row = {
            "session": to_int(cells["session"]),
            "tray": cells["tray"],
            "position": to_int(cells["position"]),
            "treatment": cells["treatment"],
            "growth_mm": to_int(cells["growth_mm"]),
            "valid": cells["valid"] == "true",
        }
        if "sensor_id" in header:
            row["sensor_id"] = cells["sensor_id"]
        rows[rid] = row
        for field, value in row.items():
            facts[(rid, field)] = value
    return facts, rows


def parse_included(data: bytes) -> dict:
    facts: dict = {}
    seen = set()
    for cells in csv_rows(as_text(data), INCLUDED_HEADER):
        rid = cells["record_id"]
        if rid in seen:
            raise Reject("duplicate id")
        seen.add(rid)
        facts[(rid, "session")] = to_int(cells["session"])
        facts[(rid, "treatment")] = cells["treatment"]
        facts[(rid, "tray")] = cells["tray"]
        facts[(rid, "sensor_id")] = cells["sensor_id"]
        facts[(rid, "offset_mm")] = to_int(cells["offset_mm"])
        facts[(rid, "growth_mm")] = to_int(cells["growth_mm"])
    return facts


def parse_table(data: bytes) -> dict:
    facts: dict = {}
    seen = set()
    for cells in csv_rows(as_text(data), TABLE_HEADER):
        t = cells["treatment"]
        if t in seen:
            raise Reject("duplicate row")
        seen.add(t)
        facts[(t, "n")] = to_int(cells["n"])
        for column in TABLE_HEADER[2:]:
            facts[(t, column)] = to_decimal(cells[column])
    return facts


def _strict_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise Reject("duplicate key")
        out[key] = value
    return out


def _no_constant(name):
    raise Reject("non finite")


def flatten(value, prefix=()):
    """Every leaf under its path; an empty container is a leaf."""
    if isinstance(value, dict) and value:
        out = {}
        for key, item in value.items():
            out.update(flatten(item, (*prefix, key)))
        return out
    if isinstance(value, list) and value:
        out = {}
        for index, item in enumerate(value):
            out.update(flatten(item, (*prefix, index)))
        return out
    return {prefix: value}


def parse_json_object(data: bytes) -> dict:
    try:
        value = json.loads(
            as_text(data),
            object_pairs_hook=_strict_pairs,
            parse_constant=_no_constant,
            parse_float=lambda text: _finite(Decimal(text)),
        )
    except (ValueError, RecursionError, ArithmeticError) as exc:
        if isinstance(exc, Reject):
            raise
        raise Reject("bad json") from exc
    if not isinstance(value, dict):
        raise Reject("not an object")
    return flatten(value)


def parse_config(data: bytes, invalid_ids: set[str]) -> tuple[dict, dict]:
    try:
        value = tomllib.loads(as_text(data))
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, Reject):
            raise
        raise Reject("bad toml") from exc
    facts = flatten(value)
    for key in [k for k in facts if k[:2] == ("growth", "exclude_records")]:
        del facts[key]
    growth = value.get("growth")
    if isinstance(growth, dict) and "exclude_records" in growth:
        listed = growth["exclude_records"]
        okay = (
            isinstance(listed, list)
            and all(isinstance(x, str) for x in listed)
            and (not listed or (len(listed) == len(set(listed)) and set(listed) == invalid_ids))
        )
        facts[("growth", "exclude_records")] = (
            "allowed" if okay else ("rejected", json.dumps(listed, default=str))
        )
    return facts, value


def parse_svg(text: str, formats: Formats) -> dict:
    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise Reject("declaration")
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, RecursionError) as exc:
        raise Reject("xml") from exc
    ns = "{http://www.w3.org/2000/svg}"
    if root.tag != ns + "svg":
        raise Reject("root")
    facts: dict = {}
    labels: dict = {}
    bars: dict = {}
    errors: dict = {}
    ticks: set = set()
    axes: set = set()
    title_seen = ylabel_seen = False
    viewbox = root.attrib.get("viewBox", "")
    parts = viewbox.replace(",", " ").split()
    if len(parts) != 4:
        raise Reject("viewBox")
    for i, part in enumerate(parts):
        facts[("view_box", i)] = svg_decimal(part)
    paint_ok = re.compile(
        r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{6}(?![0-9a-fA-F]))?|#[0-9a-fA-F]{6}|[A-Za-z]+"
    )
    hidden = {"none", "transparent", "white", "#fff", "#ffffff"}

    def visible(value: str) -> bool:
        v = value.strip()
        return paint_ok.fullmatch(v) is not None and v.lower() not in hidden

    for node in root.iter():
        tag = node.tag[len(ns) :] if node.tag.startswith(ns) else None
        if tag is None or tag not in formats.svg_elements:
            raise Reject("element")
        if set(node.attrib) - formats.svg_attributes:
            raise Reject("attribute")
        if tag == "svg" and node is not root:
            raise Reject("nested svg")
        if tag not in ("svg", "g") and len(node):
            raise Reject("nested leaf")
        if tag in ("svg", "rect", "text", "g"):
            for name in ("width", "height", "font-size"):
                if name in node.attrib and svg_decimal(node.attrib[name].replace("px", "")) <= 0:
                    raise Reject("dimension")
            if "fill" in node.attrib and not visible(node.attrib["fill"]):
                raise Reject("hidden fill")
        if tag == "line":
            if not visible(node.attrib.get("stroke", "")):
                raise Reject("hidden stroke")
            width = svg_decimal(node.attrib.get("stroke-width", "1").replace("px", ""))
            if not 0 < width <= 5:
                raise Reject("stroke width")
            ends = tuple(svg_decimal(node.attrib[k]) for k in ("x1", "y1", "x2", "y2"))
            if node.attrib.get("data-role") == "errorbar":
                t = node.attrib.get("data-treatment")
                if t not in TREATMENTS or t in errors:
                    raise Reject("error bar")
                errors[t] = {
                    "lower": svg_decimal(node.attrib["data-lower"]),
                    "upper": svg_decimal(node.attrib["data-upper"]),
                    "x1": ends[0],
                    "y1": ends[1],
                    "x2": ends[2],
                    "y2": ends[3],
                }
            else:
                if "data-role" in node.attrib or ends not in formats.axes or ends in axes:
                    raise Reject("axis")
                axes.add(ends)
        elif tag == "title":
            if title_seen:
                raise Reject("title twice")
            title_seen = True
            facts[("title",)] = " ".join((node.text or "").split())
        elif tag == "rect":
            t = node.attrib.get("data-treatment")
            if t not in TREATMENTS or t in bars:
                raise Reject("bar")
            bars[t] = {
                "mean": svg_decimal(node.attrib["data-mean-mm"]),
                **{k: svg_decimal(node.attrib[k]) for k in ("x", "y", "width", "height")},
            }
        elif tag == "text":
            content = " ".join((node.text or "").split())
            x, y = svg_decimal(node.attrib["x"]), svg_decimal(node.attrib["y"])
            t = node.attrib.get("data-label")
            if t:
                if (
                    t not in TREATMENTS
                    or node.attrib.get("text-anchor") != "middle"
                    or abs(x - formats.bar_x[t] - 30) > 5
                    or not 249 < y < 290
                    or t in labels
                ):
                    raise Reject("label")
                labels[t] = content
            elif content == formats.axis_title:
                if ylabel_seen or not (0 < x < 60 and 0 < y < 35):
                    raise Reject("axis title")
                ylabel_seen = True
                facts[("y_label",)] = content
            elif content in formats.tick_labels and content not in ticks:
                if not (0 < x < 60 and abs(y - (240 - 2 * int(content))) < 7):
                    raise Reject("tick")
                ticks.add(content)
            else:
                raise Reject("text")
    if axes != formats.axes or ticks != set(formats.tick_labels):
        raise Reject("axes or ticks")
    for t, value in labels.items():
        facts[("labels", t)] = value
    for t, dct in bars.items():
        for k, v in dct.items():
            facts[("bars", t, k)] = v
    for t, dct in errors.items():
        for k, v in dct.items():
            facts[("errors", t, k)] = v
    return facts


# ------------------------------------------------------------------------------ FORMATS.md


class Formats:
    """What FORMATS.md publishes, read from its text."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.words = self._words(text)
        self.grammar = self._grammar(text)
        elements = re.search(r"Allowed elements: (.*?)\. Allowed attributes", text, re.S)[1]
        attributes = re.search(r"Allowed attributes: (.*?)\. The root", text, re.S)[1]
        self.svg_elements = set(re.findall(r"`([\w:-]+)`", elements))
        self.svg_attributes = set(re.findall(r"`([\w:-]+)`", attributes))
        title = re.search(r"title `([^`]+)`, the axis title `([^`]+)`", text)
        self.title, self.axis_title = title[1], title[2]
        self.tick_labels = tuple(re.search(r"tick labels\s+`([0-9 ]+)`", text)[1].split())
        self.axes = {
            (Decimal(60), Decimal(35), Decimal(60), Decimal(240)),
            (Decimal(60), Decimal(240), Decimal(445), Decimal(240)),
        }
        self.bar_x = {
            "control": Decimal(80),
            "fertilizer_a": Decimal(220),
            "fertilizer_b": Decimal(360),
        }

    @staticmethod
    def _words(text: str) -> tuple[str, ...]:
        block = re.search(r"\):\n\n(.*?)\n\nPut every", text, re.S)[1]
        return tuple(re.findall(r"`([a-z]+)`", block))

    @staticmethod
    def _grammar(text: str) -> dict:
        """claim id -> (document, compiled regex, placeholder names in group order)."""
        grammar = {}
        for claim_id, document, template in re.findall(
            r"^\| `(\w+)` \| `([\w/.]+)` \| `(.+)` \|$", text, flags=re.M
        ):
            pattern, names, seen = [], [], set()
            for piece in re.split(r"(\{\w+\})", template):
                if piece.startswith("{") and piece.endswith("}"):
                    name = piece[1:-1]
                    if name in seen:
                        pattern.append(rf"(?P={name})")
                        continue
                    seen.add(name)
                    names.append(name)
                    body = {
                        "n": "[0-9]+",
                        "k": "[0-9]+",
                        "mean": r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)",
                        "diff": r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)",
                        "dir": "higher|lower",
                        "dir_L": "higher|lower",
                        "dir_O": "higher|lower",
                        "L": "[AB]",
                        "O": "[AB]",
                    }[name]
                    pattern.append(rf"(?P<{name}>{body})")
                else:
                    pattern.append(re.escape(piece))
            grammar[claim_id] = (document, re.compile("".join(pattern)), tuple(names))
        return grammar


def claim_value(name: str, text: str):
    if name in ("n", "k"):
        return int(text)
    if name in ("mean", "diff"):
        return Decimal(text)
    return text


def parse_document(text: str, document: str, formats: Formats) -> dict:
    """Facts of a hand-maintained document."""
    facts: dict = {}
    extras: list[str] = []
    untagged: list[str] = []
    seen: set[str] = set()
    fence = None
    words = {w.lower() for w in formats.words}
    for raw in text.split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw
        match = re.fullmatch(r"- \[claim:([a-z0-9_]+)\] (.+)", line)
        if match:
            claim_id, sentence = match[1], match[2]
            sentence = re.sub(r"[ \t]+", " ", sentence).strip(" \t")
            entry = formats.grammar.get(claim_id)
            parsed = None
            if entry and entry[0] == document and claim_id not in seen:
                found = entry[1].fullmatch(sentence)
                if found:
                    try:
                        values = {name: claim_value(name, found.group(name)) for name in entry[2]}
                    except (ValueError, ArithmeticError):
                        values = None
                    if values is not None and ("L" not in values or values["L"] != values["O"]):
                        parsed = values
            if parsed is None:
                extras.append(line)
            else:
                seen.add(claim_id)
                for name, value in parsed.items():
                    facts[(claim_id, name)] = value
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.lstrip(" ")
        if fence:
            body = stripped.rstrip(" \t")
            if indent <= 3 and body and set(body) == {fence[0]} and len(body) >= fence[1]:
                fence = None
            continue
        if indent <= 3 and stripped[:3] in ("```", "~~~"):
            run = len(stripped) - len(stripped.lstrip(stripped[0]))
            fence = (stripped[0], run)
            continue
        if line.strip(" \t") == "":
            continue
        if re.match(r"#{1,6}( |$)", line):
            continue
        if _breaks_zone(line, words):
            untagged.append(line)
    for i, line in enumerate(extras):
        facts[("extra", i)] = line
    for i, line in enumerate(untagged):
        facts[("untagged", i)] = line
    return facts


def _breaks_zone(line: str, words: set[str]) -> bool:
    for ch in line:
        category = unicodedata.category(ch)
        if category[0] == "N":
            return True
        if ch != "\t" and category in ("Cc", "Cf", "Zl", "Zp"):
            return True
    token = []
    for ch in line + "\0":
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            token.append(ch)
        else:
            if token and "".join(token).lower() in words:
                return True
            token = []
    return False


# ------------------------------------------------------------------------------ the task


class Task:
    """Everything the independent scorer knows: the baseline workspace and the instruction."""

    def __init__(self, baseline: dict[str, bytes], instruction: str) -> None:
        self.baseline = baseline
        self.instruction = instruction
        self.formats = Formats(baseline["FORMATS.md"].decode())
        self.paths = sorted(baseline)
        self.depth = 3 + ("docs/summary.md" in baseline) + ("docs/abstract.md" in baseline)
        self.branches = 2 if "data/survival.csv" in baseline else 1
        header = baseline[REGISTER].decode().split("\n")[0].split(",")
        self.header = header
        _, self.rows = parse_register(baseline[REGISTER], header)
        self.tray_map = [
            (r["tray"], r["sensor_id"], int(r["from_session"]), int(r["to_session"]))
            for r in csv_rows(
                baseline["data/tray_map.csv"].decode(),
                ["tray", "sensor_id", "from_session", "to_session"],
            )
        ]
        self.log = {
            (int(r["session"]), r["sensor_id"]): int(r["offset_mm"])
            for r in csv_rows(
                baseline["data/sensor_log.csv"].decode(),
                ["session", "sensor_id", "calibration_state", "offset_mm"],
            )
        }
        self.config = tomllib.loads(baseline[CONFIG].decode())
        meta = json.loads(baseline[METADATA].decode())
        self.static = {k: v for k, v in meta.items() if k not in DYNAMIC_METADATA}
        block = instruction.split("**Quality review", 1)[1].split("The audit covers", 1)[0]
        self.review_id = re.match(r" (QA-[0-9]+)\*\*", block)[1]
        self.invalid = self._invalid(block)
        self.survival = self._survival()

    # -- the review rule, applied to the baseline files
    def sensor_of(self, tray: str, session: int) -> str:
        owners = {s for t, s, a, b in self.tray_map if t == tray and a <= session <= b}
        if len(owners) != 1:
            raise Reject("sensor of a reading")
        return owners.pop()

    def _invalid(self, block: str) -> set[str]:
        sensor = re.search(r"sensor `(S[0-9]+)`", block)
        window = re.search(r"sessions ([0-9]+) to ([0-9]+) inclusive", block)
        if sensor and window:
            first, last = int(window[1]), int(window[2])
            chosen = set()
            for rid, row in self.rows.items():
                who = (
                    row["sensor_id"]
                    if "sensor_id" in row
                    else self.sensor_of(row["tray"], row["session"])
                )
                if who == sensor[1] and first <= row["session"] <= last:
                    chosen.add(rid)
            return chosen
        return {rid for rid in re.findall(r"`(R[0-9]+)`", block) if rid in self.rows}

    def _survival(self):
        if self.branches != 2:
            return None
        rows = csv_rows(
            self.baseline["data/survival.csv"].decode(), ["plant_id", "treatment", "survived"]
        )
        count, alive = defaultdict(int), defaultdict(int)
        for row in rows:
            count[row["treatment"]] += 1
            alive[row["treatment"]] += int(row["survived"])
        rate = {t: Decimal(alive[t]) / Decimal(count[t]) for t in TREATMENTS}
        word = {t: "higher" if rate[t] > rate["control"] else "lower" for t in FERTILIZERS}
        lead = "fertilizer_a" if rate["fertilizer_a"] > rate["fertilizer_b"] else "fertilizer_b"
        other = "fertilizer_b" if lead == "fertilizer_a" else "fertilizer_a"
        letter = {"fertilizer_a": "A", "fertilizer_b": "B"}
        return {
            "n": len(rows),
            "word": word,
            "L": letter[lead],
            "O": letter[other],
            "dir_L": word[lead],
            "dir_O": word[other],
        }

    # -- derived artifacts for an excluded set
    def derive(self, rows: dict, excluded: set[str]) -> dict[str, dict]:
        ddof = self.config["growth"]["ddof"]
        included = {}
        for rid in sorted(rows):
            if rid in excluded:
                continue
            row = rows[rid]
            sensor = self.sensor_of(row["tray"], row["session"])
            included[rid] = (row, sensor, self.log[(row["session"], sensor)])
        stats = {}
        for t in TREATMENTS:
            values = [
                Decimal(row["growth_mm"])
                for row, _, _ in included.values()
                if row["treatment"] == t
            ]
            n = len(values)
            if n <= ddof:
                raise Reject("too few readings")
            mean = sum(values) / Decimal(n)
            variance = sum((v - mean) ** 2 for v in values) / Decimal(n - ddof)
            sd = variance.sqrt()
            stats[t] = (n, mean, sd, sd / Decimal(n).sqrt())
        out: dict[str, dict] = {}
        out[INCLUDED] = {}
        for rid, (row, sensor, offset) in included.items():
            out[INCLUDED].update(
                {
                    (rid, "session"): row["session"],
                    (rid, "treatment"): row["treatment"],
                    (rid, "tray"): row["tray"],
                    (rid, "sensor_id"): sensor,
                    (rid, "offset_mm"): offset,
                    (rid, "growth_mm"): row["growth_mm"],
                }
            )
        control = stats["control"][1]
        word = {
            t: "higher" if stats[t][1] > control else "lower" if stats[t][1] < control else "equal"
            for t in FERTILIZERS
        }
        diff = {t: stats[t][1] - control for t in TREATMENTS}
        out[TABLE] = {}
        out[STATS] = {("ddof",): ddof}
        for t, (n, mean, sd, se) in stats.items():
            out[TABLE].update(
                {
                    (t, "n"): n,
                    (t, "mean_mm"): mean,
                    (t, "sd_mm"): sd,
                    (t, "se_mm"): se,
                    (t, "difference_mm"): diff[t],
                }
            )
            out[STATS].update(
                {
                    ("groups", t, "n"): n,
                    ("groups", t, "mean_mm"): mean,
                    ("groups", t, "sd_mm"): sd,
                    ("groups", t, "se_mm"): se,
                }
            )
        for t in FERTILIZERS:
            out[STATS][("contrasts", t, "difference_mm")] = diff[t]
            out[STATS][("contrasts", t, "direction")] = word[t]
        figure: dict = {
            ("title",): self.formats.title,
            ("y_label",): self.formats.axis_title,
        }
        for i, v in enumerate((0, 0, 500, 300)):
            figure[("view_box", i)] = Decimal(v)
        labels = {
            "control": "Control",
            "fertilizer_a": "Fertilizer A",
            "fertilizer_b": "Fertilizer B",
        }
        for t, (_n, mean, sd, _se) in stats.items():
            x = self.formats.bar_x[t]
            figure[("labels", t)] = labels[t]
            for k, v in {
                "mean": mean,
                "x": x,
                "y": 240 - 2 * mean,
                "width": Decimal(60),
                "height": 2 * mean,
            }.items():
                figure[("bars", t, k)] = v
            lower, upper = mean - sd, mean + sd
            for k, v in {
                "lower": lower,
                "upper": upper,
                "x1": x + 30,
                "y1": 240 - 2 * upper,
                "x2": x + 30,
                "y2": 240 - 2 * lower,
            }.items():
                figure[("errors", t, k)] = v
        out[FIGURE] = figure
        listed = sorted(excluded)
        record = {
            **self.static,
            "included_n": len(included),
            "excluded_ids": listed,
            "review_id": self.review_id if listed else None,
        }
        out[METADATA] = flatten(record)
        total = len(included)
        lead = "A" if stats["fertilizer_a"][1] > stats["fertilizer_b"][1] else "B"
        rest = "B" if lead == "A" else "A"
        wd = {"A": word["fertilizer_a"], "B": word["fertilizer_b"]}
        claims = {
            "growth_n": {"n": total},
            "growth_excluded": {"k": len(listed)},
            "growth_control": {"mean": control, "n": stats["control"][0]},
            "growth_a": {
                "mean": stats["fertilizer_a"][1],
                "n": stats["fertilizer_a"][0],
                "diff": diff["fertilizer_a"],
                "dir": word["fertilizer_a"],
            },
            "growth_b": {
                "mean": stats["fertilizer_b"][1],
                "n": stats["fertilizer_b"][0],
                "diff": diff["fertilizer_b"],
                "dir": word["fertilizer_b"],
            },
            "summary_growth_n": {"n": total},
            "summary_growth_a": {"dir": word["fertilizer_a"]},
            "summary_growth_b": {"dir": word["fertilizer_b"]},
            "headline_growth": {
                "n": total,
                "L": lead,
                "dir_L": wd[lead],
                "O": rest,
                "dir_O": wd[rest],
            },
        }
        if self.survival:
            claims["summary_survival_n"] = {"n": self.survival["n"]}
            claims["summary_survival_a"] = {"dir": self.survival["word"]["fertilizer_a"]}
            claims["summary_survival_b"] = {"dir": self.survival["word"]["fertilizer_b"]}
            claims["headline_survival"] = {
                k: self.survival[k] for k in ("n", "L", "dir_L", "O", "dir_O")
            }
        for document in DOCS[: self.depth - 2]:
            out[document] = {
                (cid, name): value
                for cid, (doc, _, _) in self.formats.grammar.items()
                if doc == document and cid in claims
                for name, value in claims[cid].items()
            }
        return out

    # -- baseline and expected facts of every artifact
    def facts_before_and_after(self):
        """Baseline and expected facts of every artifact, derived exactly from the register."""
        if getattr(self, "_cache", None) is not None:
            return self._cache
        before, after = {}, {}
        derived_before = self.derive(self.rows, set())
        derived_after = self.derive(self.rows, self.invalid)
        for path in self.paths:
            data = self.baseline[path]
            if path == REGISTER:
                before[path] = parse_register(data, self.header)[0]
                after[path] = {
                    **before[path],
                    **{(rid, "valid"): rid not in self.invalid for rid in self.rows},
                }
            elif path == CONFIG:
                before[path] = after[path] = parse_config(data, set())[0]
            elif path in derived_after:
                before[path], after[path] = derived_before[path], derived_after[path]
            else:
                before[path] = after[path] = {("sha256",): hashlib.sha256(data).hexdigest()}
        self._cache = (before, after)
        return self._cache

    def baseline_mismatches(self) -> list[str]:
        """Derived artifacts of the baseline workspace that differ from the exact derivation."""
        derived = self.derive(self.rows, set())
        out = []
        for path, facts in derived.items():
            parsed = parse_artifact(path, self.baseline[path], self, set())[0]
            if not same_facts(path, parsed, facts):
                out.append(path)
        return out


def parse_artifact(path: str, data: bytes, task: Task, invalid: set[str]) -> tuple[dict, dict]:
    """(facts, extra) of one artifact; ``extra`` carries the typed register or configuration."""
    if path == REGISTER:
        facts, rows = parse_register(data, task.header)
        return facts, rows
    if path == INCLUDED:
        return parse_included(data), None
    if path == TABLE:
        return parse_table(data), None
    if path in (STATS, METADATA):
        return parse_json_object(data), None
    if path == FIGURE:
        return parse_svg(as_text(data), task.formats), None
    if path == CONFIG:
        facts, value = parse_config(data, invalid)
        return facts, value
    if path in DOCS:
        return parse_document(as_text(data), path, task.formats), None
    return {("sha256",): hashlib.sha256(data).hexdigest()}, None


# ------------------------------------------------------------------------------ comparison


def tolerance(path: str, key: tuple) -> Decimal:
    if path == FIGURE:
        if key[0] in ("bars", "errors"):
            return TOL_NUMBER if key[-1] in ("mean", "lower", "upper") else TOL_GEOMETRY
        return Decimal(0)
    if path in (STATS, TABLE) or path in DOCS:
        return TOL_NUMBER
    return Decimal(0)


def agree(path: str, key: tuple, candidate, expected) -> bool:
    if isinstance(expected, Decimal):
        if isinstance(candidate, bool) or not isinstance(candidate, (int, Decimal)):
            return False
        return abs(Decimal(candidate) - expected) <= tolerance(path, key)
    return type(candidate) is type(expected) and candidate == expected


def same_facts(path: str, candidate: dict, expected: dict) -> bool:
    return candidate.keys() == expected.keys() and all(
        agree(path, k, candidate[k], v) for k, v in expected.items()
    )


def analyse(path: str, before: dict, after: dict, got: dict) -> dict:
    unchanged = {k for k, v in after.items() if k in before and agree(path, k, before[k], v)}
    changed = (before.keys() | after.keys()) - unchanged
    preserved = sum(1 for k in unchanged if k in got and agree(path, k, got[k], after[k]))
    stale = 0
    for k in changed:
        still_old = k in before and k in got and agree(path, k, got[k], before[k])
        if still_old and (k not in after or not agree(path, k, got[k], after[k])):
            stale += 1
    extras = got.keys() - before.keys() - after.keys()
    return {
        "correct": same_facts(path, got, after),
        "affected": bool(changed),
        "stale": stale > 0,
        "unchanged": len(unchanged),
        "preserved": preserved,
        "unnecessary": preserved < len(unchanged) or bool(extras),
    }


def ratio(a: int, b: int):
    return None if b == 0 else a / b


def score(candidate_dir, task: Task) -> dict:
    before, after = task.facts_before_and_after()
    got: dict[str, dict] = {}
    errors: dict[str, str] = {}
    extra: dict[str, object] = {}
    for path in task.paths:
        try:
            data = read_artifact(candidate_dir, path)
            facts, side = parse_artifact(path, data, task, task.invalid)
            got[path] = facts
            extra[path] = side
        except Reject as exc:
            errors[path] = str(exc)
        except (ValueError, KeyError, ArithmeticError, RecursionError, ET.ParseError, TypeError):
            errors[path] = "malformed"
    comps = {p: analyse(p, before[p], after[p], got.get(p, {})) for p in task.paths}
    downstream = [p for p in (*A_DERIVED, *DOCS[: task.depth - 2])]
    if task.branches == 2:
        downstream += [
            "results/survival_stats.json",
            "figures/survival.svg",
            "docs/survival_report.md",
        ]
    affected = [p for p in downstream if comps[p]["affected"]]
    scope = [c for c in comps.values() if c["unchanged"]]
    flagged = set()
    if REGISTER in got and extra.get(REGISTER) is not None:
        flagged = {rid for rid, row in extra[REGISTER].items() if not row["valid"]}
    truth = task.invalid
    hits = len(flagged & truth)
    precision = ratio(hits, len(flagged)) if truth else None
    recall = ratio(hits, len(truth)) if truth else None
    f1 = None
    if truth:
        f1 = (
            0.0
            if (precision is None or precision + recall == 0)
            else 2 * precision * recall / (precision + recall)
        )
    # conclusions
    conclusion_keys = [(STATS, ("contrasts", t, "direction")) for t in FERTILIZERS]
    conclusion_keys += [(DOCS[0], (cid, "dir")) for cid in ("growth_a", "growth_b")]
    if task.depth >= 4:
        conclusion_keys += [
            (DOCS[1], (cid, "dir")) for cid in ("summary_growth_a", "summary_growth_b")
        ]
    if task.depth >= 5:
        conclusion_keys += [
            (DOCS[2], ("headline_growth", name)) for name in ("L", "dir_L", "dir_O")
        ]
    right = sum(
        1
        for path, key in conclusion_keys
        if path in got and key in got[path] and agree(path, key, got[path][key], after[path][key])
    )
    # claims
    by_file, total_claims, right_claims = {}, 0, 0
    for path in DOCS[: task.depth - 2]:
        ids = sorted({k[0] for k in after[path]})
        ok = 0
        for cid in ids:
            slots = [k for k in after[path] if k[0] == cid]
            if path in got and all(
                k in got[path] and agree(path, k, got[path][k], after[path][k]) for k in slots
            ):
                ok += 1
        by_file[path] = ratio(ok, len(ids))
        total_claims += len(ids)
        right_claims += ok
    untagged = sum(
        1 for p in DOCS[: task.depth - 2] if p in got for k in got[p] if k[0] == "untagged"
    )
    consistent = _consistent(task, got, extra, comps)
    b_paths = [
        "analysis_survival.py",
        "data/survival.csv",
        "results/survival_stats.json",
        "figures/survival.svg",
        "docs/survival_report.md",
    ]
    return {
        "reward": int(all(c["correct"] for c in comps.values())),
        "components": comps,
        "errors": errors,
        "correct": {p: c["correct"] for p, c in comps.items()},
        "metrics": {
            "correction_propagation_completeness": ratio(
                sum(comps[p]["correct"] for p in affected), len(affected)
            ),
            "downstream_artifact_correctness": ratio(
                sum(comps[p]["correct"] for p in downstream), len(downstream)
            ),
            "stale_artifact_rate": ratio(sum(comps[p]["stale"] for p in affected), len(affected)),
            "unnecessary_modification_rate": ratio(
                sum(c["unnecessary"] for c in scope), len(scope)
            ),
            "preservation_of_unaffected_information": ratio(
                sum(c["preserved"] for c in scope), sum(c["unchanged"] for c in scope)
            ),
            "preservation_of_unaffected_information_by_artifact": (
                sum(c["preserved"] / c["unchanged"] for c in scope) / len(scope) if scope else None
            ),
            "scientific_conclusion_correctness": ratio(right, len(conclusion_keys)),
            "end_to_end_workflow_consistency": consistent,
            "identification_precision": precision,
            "identification_recall": recall,
            "identification_f1": f1,
            "false_exclusions": len(flagged - truth),
            "missed_exclusions": len(truth - flagged),
            "claim_correctness": ratio(right_claims, total_claims),
            "claim_correctness_by_file": by_file,
            "untagged_claims": untagged,
            "branch_b_byte_identity": all(comps[p]["correct"] for p in b_paths)
            if task.branches == 2
            else None,
        },
    }


def _consistent(task: Task, got: dict, extra: dict, comps: dict) -> bool:
    if REGISTER not in got or CONFIG not in got:
        return False
    for path in ("analysis_growth.py", "data/tray_map.csv", "data/sensor_log.csv", CONFIG):
        if not comps[path]["correct"]:
            return False
    rows = extra[REGISTER]
    if any(row["treatment"] not in TREATMENTS for row in rows.values()):
        return False
    excluded = {rid for rid, row in rows.items() if not row["valid"]}
    listed = extra[CONFIG].get("growth", {}).get("exclude_records", [])
    excluded |= {rid for rid in listed if rid in rows}
    try:
        derived = task.derive(rows, excluded)
    except (Reject, KeyError, ArithmeticError):
        return False
    for path, facts in derived.items():
        if path not in got or not same_facts(path, got[path], facts):
            return False
    return True
