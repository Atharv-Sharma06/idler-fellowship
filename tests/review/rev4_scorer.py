"""Third, independent scorer of the fertilizer-pipeline family (review rev4).

Written from the agent-visible ``instruction.md`` and ``FORMATS.md`` of generated instances only:
it shares no code with the shipped scorer or its kit and it never runs candidate code. It decides
pass or fail (reward only); the diagnostic metrics cannot be derived from the instruction alone.

    PairScorer(public_workspace, instruction_path).score(candidate_dir) -> Verdict

Every place where the instruction or FORMATS.md left this author unsure is marked ``AMBIGUOUS-n``
in a comment; the review report lists them as fairness findings.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import math
import os
import re
import stat
import sys
import tomllib
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

MAX_BYTES = 128 * 1024
TOL = Fraction(5, 10000)  # 0.0005
GEOM_TOL = Fraction(5, 100)  # 0.05
EPS = Fraction(1, 10**9)  # float noise allowance on the exact boundary
TREATMENTS = ("control", "fertilizer_a", "fertilizer_b")
FERTILIZERS = ("fertilizer_a", "fertilizer_b")
LABELS = {"control": "Control", "fertilizer_a": "Fertilizer A", "fertilizer_b": "Fertilizer B"}
BAR_X = {"control": 80, "fertilizer_a": 220, "fertilizer_b": 360}
SVG_NS = "http://www.w3.org/2000/svg"
SVG_TITLE = "Mean plant growth by treatment (error bars: sample sd)"
SVG_AXIS_TITLE = "Mean growth (mm)"
SVG_ELEMENTS = {"svg", "title", "desc", "g", "line", "text", "rect"}
SVG_ATTRS = {
    "aria-label",
    "aria-labelledby",
    "data-label",
    "data-lower",
    "data-mean-mm",
    "data-role",
    "data-treatment",
    "data-upper",
    "dominant-baseline",
    "fill",
    "font-family",
    "font-size",
    "font-weight",
    "height",
    "id",
    "role",
    "stroke",
    "stroke-dasharray",
    "stroke-width",
    "text-anchor",
    "version",
    "viewBox",
    "width",
    "x",
    "x1",
    "x2",
    "y",
    "y1",
    "y2",
}
BANNED_WORDS = (
    "higher",
    "lower",
    "more",
    "less",
    "greater",
    "fewer",
    "increase",
    "increases",
    "increased",
    "decrease",
    "decreases",
    "decreased",
    "above",
    "below",
    "significant",
    "significantly",
    "effect",
    "effects",
    "better",
    "worse",
)
WORD_RE = re.compile(
    r"(?<![A-Za-z])(?:" + "|".join(BANNED_WORDS) + r")(?![A-Za-z])", re.ASCII | re.IGNORECASE
)
INT_RE = re.compile(r"[+-]?[0-9]+")
DEC_RE = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")  # AMBIGUOUS-1: "30." and ".5" are refused here
SVGNUM_RE = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
CLAIM_RE = re.compile(r"- \[claim:([a-z0-9_]+)\] (.*)", re.DOTALL)
SLOT_RE = {
    "n": r"[+-]?[0-9]+",
    "k": r"[+-]?[0-9]+",
    "mean": r"[+-]?[0-9]+(?:\.[0-9]+)?",
    "diff": r"[+-]?[0-9]+(?:\.[0-9]+)?",
    "dir": r"higher|lower",
    "dir_L": r"higher|lower",
    "dir_O": r"higher|lower",
    "L": r"A|B",
    "O": r"A|B",
}


class Fail(Exception):
    """A defect of the candidate (never a crash of the scorer)."""


class Unmodelled(Exception):
    """The instruction or FORMATS.md has a form this scorer does not model (scorer limitation)."""


@dataclass
class Verdict:
    reward: int
    failures: dict[str, list[str]] = field(default_factory=dict)
    internal_error: str | None = None

    def add(self, rel: str, why: str) -> None:
        self.failures.setdefault(rel, []).append(why)


class Num:
    """A JSON number with its raw token."""

    def __init__(self, raw: str, is_int: bool) -> None:
        self.raw, self.is_int = raw, is_int

    def value(self) -> Fraction:
        return Fraction(self.raw)


def _int_of(token: str) -> int:
    if not INT_RE.fullmatch(token):
        raise Fail(f"not an integer: {token!r}")
    return int(token)


def _dec_of(token: str) -> Fraction:
    if not DEC_RE.fullmatch(token):
        raise Fail(f"not a decimal: {token!r}")
    return Fraction(token)


def _within(candidate: Fraction, expected: float | Fraction, tol: Fraction) -> bool:
    return abs(candidate - Fraction(expected)) <= tol + EPS


def read_checked(root: Path, rel: str) -> tuple[bytes, str]:
    """R10: regular file, <= 128 KiB, UTF-8, no NUL, no BOM."""
    path = root / rel
    try:
        walked = root
        for part in rel.split("/")[:-1]:  # no directory of the path may be a link either
            walked = walked / part
            if stat.S_ISLNK(os.lstat(walked).st_mode):
                raise Fail("a directory of the path is a symbolic link")
        info = os.lstat(path)
    except FileNotFoundError:
        raise Fail("missing") from None
    except OSError as exc:
        raise Fail(f"cannot stat: {exc.__class__.__name__}") from None
    if not stat.S_ISREG(info.st_mode):
        raise Fail("not a regular file")
    if info.st_size > MAX_BYTES:
        raise Fail("larger than 128 KiB")
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
    except OSError as exc:
        raise Fail(f"cannot read: {exc.__class__.__name__}") from None
    if len(data) > MAX_BYTES:
        raise Fail("larger than 128 KiB")
    if b"\x00" in data:
        raise Fail("NUL byte")
    if data.startswith(b"\xef\xbb\xbf"):
        raise Fail("byte order mark")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Fail("not UTF-8") from None
    return data, text


def csv_rows(text: str) -> list[list[str]]:
    """Rows of a CSV text; trailing spaces of a line and fully blank lines do not matter."""
    if re.search(r"\r(?!\n)", text):
        raise Fail("a line ends with a lone CR")  # R1: line endings are LF or CRLF
    lines = [line.rstrip(" ") for line in text.replace("\r\n", "\n").split("\n")]
    # AMBIGUOUS-2: blank lines inside a CSV are skipped here (FORMATS.md does not say)
    body = "\n".join(line for line in lines if line != "")
    try:
        return [row for row in csv.reader(io.StringIO(body, newline=""), strict=True) if row]
    except csv.Error as exc:
        raise Fail(f"unreadable CSV: {exc}") from None


def table(text: str, header: list[str]) -> list[dict[str, str]]:
    rows = csv_rows(text)
    if not rows or rows[0] != header:
        raise Fail(f"header is not exactly {','.join(header)}")
    out = []
    for row in rows[1:]:
        if len(row) != len(header):
            raise Fail("a row has the wrong number of fields")
        out.append(dict(zip(header, row, strict=True)))
    return out


def load_json_strict(text: str) -> object:
    def reject(token: str) -> object:
        raise Fail(f"non-finite JSON constant {token}")

    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        out: dict[str, object] = {}
        for key, value in items:
            if key in out:  # AMBIGUOUS-3: duplicate keys are refused here
                raise Fail(f"duplicate JSON key {key!r}")
            out[key] = value
        return out

    try:
        return json.loads(
            text,
            parse_float=lambda s: Num(s, False),
            parse_int=lambda s: Num(s, True),
            parse_constant=reject,
            object_pairs_hook=pairs,
        )
    except json.JSONDecodeError as exc:
        raise Fail(f"unreadable JSON: {exc.msg}") from None
    except RecursionError:
        raise Fail("JSON nested too deeply") from None


def norm_json(value: object) -> object:
    if isinstance(value, Num):
        return ("int" if value.is_int else "float", value.value())
    if isinstance(value, list):
        return [norm_json(item) for item in value]
    if isinstance(value, dict):
        return {key: norm_json(item) for key, item in value.items()}
    return value


def j_int(value: object) -> int:
    if not isinstance(value, Num) or not value.is_int:
        raise Fail(f"not an integer: {value!r}")
    return int(value.raw)


def j_dec(value: object) -> Fraction:
    if not isinstance(value, Num):
        raise Fail(f"not a number: {value!r}")
    if not DEC_RE.fullmatch(value.raw):
        raise Fail(f"number notation not allowed: {value.raw!r}")
    return value.value()


def describe(values: list[int], ddof: int) -> tuple[int, Fraction, float, float]:
    n = len(values)
    mean = Fraction(sum(values), n)
    var = sum((Fraction(v) - mean) ** 2 for v in values) / (n - ddof)
    sd = math.sqrt(var)
    return n, mean, sd, sd / math.sqrt(n)


class PairScorer:
    """Scores candidates of one instance against the pair's public workspace."""

    def __init__(
        self,
        public: str | Path,
        instruction: str | Path,
        invalid: set[str] | None = None,
    ) -> None:
        """``invalid`` replaces the set that the review rule selects (to model a wrong rule)."""
        self.public = Path(public)
        self.files: dict[str, bytes] = {}
        for base, _dirs, names in os.walk(self.public):
            for name in names:
                full = Path(base) / name
                self.files[full.relative_to(self.public).as_posix()] = full.read_bytes()
        self.instruction = Path(instruction).read_text(encoding="utf-8")
        self.formats = self.files["FORMATS.md"].decode("utf-8")
        self._override = None if invalid is None else set(invalid)
        self._parse_rule()
        self._parse_public()
        self._compute()

    # ----------------------------------------------------------------- set-up
    def _parse_rule(self) -> None:
        text = self.instruction
        match = re.search(r"Quality review (QA-[0-9]+)", text)
        if not match:
            raise Unmodelled("no review id in the instruction")
        self.review_id = match.group(1)
        ids = re.search(r"growth readings (.+?) (?:was|were) captured", text, re.DOTALL)
        rng = re.search(
            r"sensor `(S[0-9]+)` was out of calibration during sessions ([0-9]+) to ([0-9]+)"
            r" inclusive",
            text,
        )
        self.rule_ids: set[str] = set()
        self.sensor = ""
        self.first = self.last = 0
        if ids:
            self.form = "ids"
            self.rule_ids = set(re.findall(r"`(R[0-9]+)`", ids.group(1)))
        elif rng:
            self.sensor, self.first, self.last = rng.group(1), int(rng.group(2)), int(rng.group(3))
            if "assigns to the reading" in text:
                self.form = "join"
            elif "columns of data/readings.csv" in text:
                self.form = "flag"
            else:
                raise Unmodelled("range rule without a stated way to find the sensor")
        else:
            raise Unmodelled("review rule not recognised")
        claims = []
        for line in self.formats.split("\n"):
            m = re.fullmatch(r"\| `([a-z0-9_]+)` \| `([^`]+)` \| `(.+)` \|", line)
            if m:
                claims.append((m.group(1), m.group(2), m.group(3)))
        self.claim_table = claims

    def _parse_public(self) -> None:
        def text_of(rel: str) -> str:
            return self.files[rel].decode("utf-8")

        reg_header = text_of("data/readings.csv").split("\n", 1)[0].split(",")
        self.reg_header = reg_header
        self.register = table(text_of("data/readings.csv"), reg_header)
        self.tray_map = table(
            text_of("data/tray_map.csv"), ["tray", "sensor_id", "from_session", "to_session"]
        )
        self.sensor_log = table(
            text_of("data/sensor_log.csv"),
            ["session", "sensor_id", "calibration_state", "offset_mm"],
        )
        self.graph = json.loads(text_of("dependency_graph.json"))
        self.config = tomllib.loads(text_of("config/analysis.toml"))
        self.metadata = json.loads(text_of("metadata.json"))
        self.has_survival = "data/survival.csv" in self.files
        if self.has_survival:
            self.survival = table(
                text_of("data/survival.csv"), ["plant_id", "treatment", "survived"]
            )

    def sensor_of(self, tray: str, session: int) -> str:
        hits = [
            row["sensor_id"]
            for row in self.tray_map
            if row["tray"] == tray and int(row["from_session"]) <= session <= int(row["to_session"])
        ]
        if len(hits) != 1:
            raise Unmodelled(f"tray {tray} has {len(hits)} sensors in session {session}")
        return hits[0]

    def _compute(self) -> None:
        # the invalid set, from the rule
        reg_ids = {row["record_id"] for row in self.register}
        invalid: set[str] = set()
        for row in self.register:
            session = int(row["session"])
            if self.form == "ids":
                hit = row["record_id"] in self.rule_ids
            else:
                sensor = (
                    row["sensor_id"]
                    if self.form == "flag"
                    else self.sensor_of(row["tray"], session)
                )
                hit = sensor == self.sensor and self.first <= session <= self.last
            if hit:
                invalid.add(row["record_id"])
        if self._override is not None:
            invalid = set(self._override)
        self.invalid = invalid
        self.unknown_ids = self.rule_ids - reg_ids
        # AMBIGUOUS-4: a reading that was already valid=false before the review stays invalid
        self.final_invalid = invalid | {
            row["record_id"] for row in self.register if row["valid"] == "false"
        }
        # corrected register
        self.exp_register = {
            row["record_id"]: {
                **row,
                "valid": "false" if row["record_id"] in self.final_invalid else "true",
            }
            for row in self.register
        }
        # the included readings
        offsets = {
            (int(r["session"]), r["sensor_id"]): int(r["offset_mm"]) for r in self.sensor_log
        }
        self.exp_included: dict[str, dict[str, object]] = {}
        for row in self.register:
            rid = row["record_id"]
            if rid in self.final_invalid:
                continue
            session = int(row["session"])
            sensor = self.sensor_of(row["tray"], session)
            self.exp_included[rid] = {
                "record_id": rid,
                "session": session,
                "treatment": row["treatment"],
                "tray": row["tray"],
                "sensor_id": sensor,
                "offset_mm": offsets[(session, sensor)],
                "growth_mm": int(row["growth_mm"]),
            }
        self.ddof = 1
        self.groups: dict[str, dict[str, object]] = {}
        for treatment in TREATMENTS:
            values = [
                int(v["growth_mm"])
                for v in self.exp_included.values()
                if v["treatment"] == treatment
            ]
            n, mean, sd, se = describe(values, self.ddof)
            self.groups[treatment] = {"n": n, "mean": mean, "sd": sd, "se": se}
        control_mean = self.groups["control"]["mean"]
        for treatment in TREATMENTS:
            self.groups[treatment]["diff"] = self.groups[treatment]["mean"] - control_mean
        self.excluded_ids = sorted(self.final_invalid)
        self.included_n = len(self.exp_included)
        # survival branch (never affected)
        self.surv: dict[str, dict[str, object]] = {}
        if self.has_survival:
            for treatment in TREATMENTS:
                vals = [int(r["survived"]) for r in self.survival if r["treatment"] == treatment]
                self.surv[treatment] = {"n": len(vals), "rate": Fraction(sum(vals), len(vals))}
            for treatment in TREATMENTS:
                self.surv[treatment]["diff"] = (
                    self.surv[treatment]["rate"] - self.surv["control"]["rate"]
                )
        # affected files: reachable from the register through the graph
        edges: dict[str, list[str]] = {}
        for edge in self.graph["edges"]:
            edges.setdefault(edge["from"], []).append(edge["to"])
        affected = {"data/readings.csv"}
        todo = ["data/readings.csv"]
        while todo:
            for nxt in edges.get(todo.pop(), []):
                if nxt not in affected:
                    affected.add(nxt)
                    todo.append(nxt)
        self.affected = affected
        self.affected_docs = sorted(p for p in affected if p.startswith("docs/"))

    # ----------------------------------------------------------------- claims
    @staticmethod
    def _dir(diff: Fraction) -> str:
        return "higher" if diff > 0 else "lower"

    def claim_expectation(self, cid: str) -> dict[str, object]:
        g, s = self.groups, self.surv
        a, b = "fertilizer_a", "fertilizer_b"
        if cid in ("growth_n", "summary_growth_n"):
            return {"n": self.included_n}
        if cid == "growth_excluded":
            return {"k": len(self.excluded_ids)}
        if cid == "growth_control":
            return {"mean": g["control"]["mean"], "n": g["control"]["n"]}
        if cid in ("growth_a", "growth_b"):
            t = a if cid.endswith("_a") else b
            return {
                "mean": g[t]["mean"],
                "n": g[t]["n"],
                "diff": g[t]["diff"],
                "dir": self._dir(g[t]["diff"]),
            }
        if cid in ("summary_growth_a", "summary_growth_b"):
            return {"dir": self._dir(g[a if cid.endswith("_a") else b]["diff"])}
        if cid == "summary_survival_n":
            return {"n": sum(s[t]["n"] for t in TREATMENTS)}
        if cid in ("summary_survival_a", "summary_survival_b"):
            return {"dir": self._dir(s[a if cid.endswith("_a") else b]["diff"])}
        if cid in ("headline_growth", "headline_survival"):
            src = g if cid == "headline_growth" else s
            key = "mean" if cid == "headline_growth" else "rate"
            lead = a if src[a][key] > src[b][key] else b
            other = b if lead == a else a
            letter = {a: "A", b: "B"}
            n = self.included_n if cid == "headline_growth" else sum(s[t]["n"] for t in TREATMENTS)
            return {
                "n": n,
                "L": letter[lead],
                "O": letter[other],
                "dir_L": self._dir(src[lead]["diff"]),
                "dir_O": self._dir(src[other]["diff"]),
            }
        raise Unmodelled(f"claim id {cid} is not modelled")

    @staticmethod
    def _matcher(template: str) -> tuple[re.Pattern[str], list[str]]:
        parts, slots = [], []
        for token in template.split():
            pieces = re.split(r"(\{[A-Za-z_]+\})", token)
            rx = ""
            for piece in pieces:
                if piece.startswith("{") and piece.endswith("}"):
                    slots.append(piece[1:-1])
                    rx += "(" + SLOT_RE[piece[1:-1]] + ")"
                else:
                    rx += re.escape(piece)
            parts.append(rx)
        return re.compile("[ \t]+".join(parts)), slots

    def claim_sentence(self, cid: str, template: str) -> str:
        """The sentence of a claim id for this scorer's expectation (three decimals)."""
        want = self.claim_expectation(cid)
        out = template
        for name in ("dir_L", "dir_O", "mean", "diff", "dir", "n", "k", "L", "O"):
            if name in want:
                value = want[name]
                text = f"{float(value):.3f}" if name in ("mean", "diff") else str(value)
                out = out.replace("{" + name + "}", text)
        return out

    def check_claim_sentence(self, cid: str, template: str, sentence: str) -> None:
        pattern, slots = self._matcher(template)
        match = pattern.fullmatch(sentence.strip(" \t"))
        if not match:
            raise Fail(f"claim {cid}: sentence does not follow the grammar")
        want = self.claim_expectation(cid)
        for name, token in zip(slots, match.groups(), strict=True):
            if name in ("n", "k"):
                if _int_of(token) != want[name]:
                    raise Fail(f"claim {cid}: {name}={token}, expected {want[name]}")
            elif name in ("mean", "diff"):
                if not _within(_dec_of(token), want[name], TOL):
                    raise Fail(f"claim {cid}: {name}={token}, expected {float(want[name]):.4f}")
            elif token != want[name]:
                raise Fail(f"claim {cid}: {name}={token}, expected {want[name]}")

    def check_doc(self, rel: str, text: str) -> list[str]:
        problems: list[str] = []
        lines = text.replace("\r\n", "\n").split("\n")
        found: dict[str, list[str]] = {}
        fence: tuple[str, int] | None = None
        violations = 0
        for line in lines:
            m = CLAIM_RE.fullmatch(line)
            if m:
                found.setdefault(m.group(1), []).append(m.group(2))
                continue
            if fence is not None:
                ch, count = fence
                stripped = line.rstrip(" \t")
                if stripped and set(stripped) == {ch} and len(stripped) >= count:
                    fence = None
                continue
            opener = re.match(r"(`{3,}|~{3,})", line)
            if opener:
                fence = (opener.group(1)[0], len(opener.group(1)))
                # AMBIGUOUS-5: the opening fence line itself is judged like prose here
            if line.strip(" \t") == "":
                continue
            if re.match(r"#{1,6}(?: |$)", line):
                continue
            if self._line_violates(line):
                violations += 1
        if violations:
            problems.append(
                f"{violations} untagged line(s) with a digit, an invisible character"
                " or a listed word"
            )
        expected = [(cid, tpl) for cid, doc, tpl in self.claim_table if doc == rel]
        known = {cid for cid, _ in expected}
        for cid in found:
            if cid not in known:
                problems.append(f"unknown claim id {cid}")
        for cid, tpl in expected:
            hits = found.get(cid, [])
            if not hits:
                problems.append(f"claim {cid} missing")
            elif len(hits) > 1:
                problems.append(f"claim {cid} repeated")
            else:
                try:
                    self.check_claim_sentence(cid, tpl, hits[0])
                except Fail as exc:
                    problems.append(str(exc))
        return problems

    @staticmethod
    def _line_violates(line: str) -> bool:
        for ch in line:
            cat = unicodedata.category(ch)
            if cat[0] == "N":
                return True
            if (cat == "Cc" and ch != "\t") or cat in ("Cf", "Zl", "Zp"):
                return True
        return WORD_RE.search(line) is not None

    # ------------------------------------------------------------ file checks
    def check_register(self, text: str) -> None:
        rows = table(text, self.reg_header)
        seen: dict[str, dict[str, str]] = {}
        for row in rows:
            if row["record_id"] in seen:
                raise Fail(f"duplicate record {row['record_id']}")
            seen[row["record_id"]] = row
        if set(seen) != set(self.exp_register):
            raise Fail("the set of record ids changed")
        for rid, want in self.exp_register.items():
            got = seen[rid]
            for col in self.reg_header:
                if col in ("session", "position", "growth_mm"):
                    ok = _int_of(got[col]) == int(want[col])
                else:
                    ok = got[col] == want[col]
                if not ok:
                    raise Fail(f"{rid}: column {col} is {got[col]!r}, expected {want[col]!r}")

    def check_included(self, text: str) -> None:
        header = [
            "record_id",
            "session",
            "treatment",
            "tray",
            "sensor_id",
            "offset_mm",
            "growth_mm",
        ]
        rows = table(text, header)
        seen = {}
        for row in rows:
            if row["record_id"] in seen:
                raise Fail(f"duplicate included record {row['record_id']}")
            seen[row["record_id"]] = row
        if set(seen) != set(self.exp_included):
            raise Fail("the set of included readings is wrong")
        for rid, want in self.exp_included.items():
            for col in header:
                got = seen[rid][col]
                if col in ("session", "offset_mm", "growth_mm"):
                    ok = _int_of(got) == want[col]
                else:
                    ok = got == want[col]
                if not ok:
                    raise Fail(f"{rid}: column {col} is {got!r}, expected {want[col]!r}")

    def check_table(self, text: str) -> None:
        rows = table(text, ["treatment", "n", "mean_mm", "sd_mm", "se_mm", "difference_mm"])
        if sorted(r["treatment"] for r in rows) != sorted(TREATMENTS):
            raise Fail("the three treatment rows are not exactly control, a, b")
        for row in rows:
            g = self.groups[row["treatment"]]
            if _int_of(row["n"]) != g["n"]:
                raise Fail(f"n of {row['treatment']}")
            for col, key in (
                ("mean_mm", "mean"),
                ("sd_mm", "sd"),
                ("se_mm", "se"),
                ("difference_mm", "diff"),
            ):
                if not _within(_dec_of(row[col]), g[key], TOL):
                    raise Fail(f"{col} of {row['treatment']}")

    def check_stats(self, text: str) -> None:
        doc = load_json_strict(text)
        if not isinstance(doc, dict) or set(doc) != {"contrasts", "ddof", "groups"}:
            raise Fail("keys are not exactly contrasts, ddof, groups")
        if j_int(doc["ddof"]) != self.ddof:
            raise Fail("ddof")
        contrasts, groups = doc["contrasts"], doc["groups"]
        if not isinstance(contrasts, dict) or set(contrasts) != set(FERTILIZERS):
            raise Fail("contrasts keys")
        if not isinstance(groups, dict) or set(groups) != set(TREATMENTS):
            raise Fail("groups keys")
        for t in FERTILIZERS:
            c = contrasts[t]
            if not isinstance(c, dict) or set(c) != {"difference_mm", "direction"}:
                raise Fail(f"contrast keys of {t}")
            if not _within(j_dec(c["difference_mm"]), self.groups[t]["diff"], TOL):
                raise Fail(f"difference_mm of {t}")
            if c["direction"] != self._dir(self.groups[t]["diff"]):
                raise Fail(f"direction of {t}")
        for t in TREATMENTS:
            g = groups[t]
            if not isinstance(g, dict) or set(g) != {"mean_mm", "n", "sd_mm", "se_mm"}:
                raise Fail(f"group keys of {t}")
            if j_int(g["n"]) != self.groups[t]["n"]:
                raise Fail(f"n of {t}")
            for col, key in (("mean_mm", "mean"), ("sd_mm", "sd"), ("se_mm", "se")):
                if not _within(j_dec(g[col]), self.groups[t][key], TOL):
                    raise Fail(f"{col} of {t}")

    def check_metadata(self, text: str) -> None:
        doc = load_json_strict(text)
        dynamic = {"included_n", "excluded_ids", "review_id"}
        static = {k: v for k, v in self.metadata.items() if k not in dynamic}
        if not isinstance(doc, dict) or set(doc) != set(static) | dynamic:
            raise Fail("metadata keys changed")
        got_static = {k: norm_json(v) for k, v in doc.items() if k not in dynamic}
        want_static = {
            k: norm_json(
                json.loads(
                    json.dumps(v),
                    parse_float=lambda s: Num(s, False),
                    parse_int=lambda s: Num(s, True),
                )
            )
            for k, v in static.items()
        }
        if got_static != want_static:
            raise Fail("a static metadata value changed")
        if j_int(doc["included_n"]) != self.included_n:
            raise Fail("included_n")
        if doc["excluded_ids"] != self.excluded_ids:
            raise Fail("excluded_ids")
        want_review = self.review_id if self.excluded_ids else None
        if doc["review_id"] != want_review:
            raise Fail(f"review_id is {doc['review_id']!r}, expected {want_review!r}")

    def check_config(self, text: str) -> None:
        try:
            doc = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise Fail(f"unreadable TOML: {exc}") from None
        want = json.loads(json.dumps(self.config, default=str))
        got = json.loads(json.dumps(doc, default=str))
        records = (
            got.get("growth", {}).get("exclude_records")
            if isinstance(got.get("growth"), dict)
            else None
        )
        if not (isinstance(records, list) and all(isinstance(x, str) for x in records)):
            raise Fail("[growth] exclude_records is not a list of strings")
        # AMBIGUOUS-6: order and duplicates of exclude_records ("list exactly the ids")
        if records not in ([], sorted(self.final_invalid)) and set(records) != self.final_invalid:
            raise Fail("[growth] exclude_records is neither empty nor exactly the invalid ids")
        if len(set(records)) != len(records):
            raise Fail("[growth] exclude_records repeats an id")
        got["growth"]["exclude_records"] = want["growth"]["exclude_records"]
        if got != want or type(doc["growth"].get("ddof")) is not int:
            raise Fail("the configuration changed")

    def check_svg(self, data: bytes, text: str) -> None:
        if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.IGNORECASE):
            raise Fail("DOCTYPE or entity declaration")
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise Fail(f"unreadable XML: {exc}") from None
        if root.tag != f"{{{SVG_NS}}}svg":
            raise Fail("root is not an svg element in the SVG namespace")
        titles, texts, lines, rects = [], [], [], []
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            ns, _, name = el.tag.rpartition("}")
            if ns != "{" + SVG_NS or name not in SVG_ELEMENTS:
                raise Fail(f"element {el.tag} is not allowed")
            for attr in el.attrib:
                if attr not in SVG_ATTRS:
                    raise Fail(f"attribute {attr} is not allowed")
                if attr in ("fill", "stroke") and not self._visible(el.attrib[attr]):
                    raise Fail(f"{attr}={el.attrib[attr]!r} is not a visible colour")
            body = "".join(el.itertext()).strip()
            if name == "title":
                titles.append(body)
            elif name == "text":
                texts.append((el.attrib, body))
            elif name == "line":
                lines.append(el.attrib)
            elif name == "rect":
                rects.append(el.attrib)
        view = re.split(r"[\s,]+", root.attrib.get("viewBox", "").strip())
        if (
            len(view) != 4
            or not all(SVGNUM_RE.fullmatch(v) for v in view)
            or [Fraction(v) for v in view] != [0, 0, 500, 300]
        ):
            raise Fail("viewBox is not 0 0 500 300")
        if SVG_TITLE not in titles:
            raise Fail("figure title missing")
        if not any(body == SVG_AXIS_TITLE for _a, body in texts):
            raise Fail("axis title missing")

        def num(attrs: dict[str, str], key: str) -> Fraction:
            raw = attrs.get(key)
            if raw is None or not SVGNUM_RE.fullmatch(raw.strip()):
                raise Fail(f"attribute {key} missing or not a number")
            return Fraction(raw.strip())

        def has_line(x1: int, y1: int, x2: int, y2: int) -> bool:
            for attrs in lines:
                try:
                    vals = [num(attrs, k) for k in ("x1", "y1", "x2", "y2")]
                except Fail:
                    continue
                if all(
                    abs(v - w) <= GEOM_TOL + EPS
                    for v, w in zip(vals, (x1, y1, x2, y2), strict=True)
                ):
                    return True
            return False

        if not has_line(60, 35, 60, 240) or not has_line(60, 240, 445, 240):
            raise Fail("axis line missing")
        for tick in (0, 20, 40, 60, 80, 100):
            ok = False
            for attrs, body in texts:
                if body == str(tick):
                    with contextlib.suppress(Fail):
                        ok = ok or abs(num(attrs, "y") - (244 - 2 * tick)) <= GEOM_TOL + EPS
            if not ok:
                raise Fail(f"tick label {tick} missing or misplaced")
        for t in TREATMENTS:
            g = self.groups[t]
            mean, sd = g["mean"], Fraction(g["sd"])
            x = BAR_X[t]
            mine = [r for r in rects if r.get("data-treatment") == t]
            if len(mine) != 1:  # AMBIGUOUS-7: exactly one bar per treatment is demanded here
                raise Fail(f"{t}: {len(mine)} bars")
            r = mine[0]
            if not _within(num(r, "data-mean-mm"), mean, TOL):
                raise Fail(f"{t}: data-mean-mm")
            for key, want in (("x", x), ("width", 60), ("y", 240 - 2 * mean), ("height", 2 * mean)):
                if not _within(num(r, key), want, GEOM_TOL):
                    raise Fail(f"{t}: bar {key}")
            bars = [
                ln
                for ln in lines
                if ln.get("data-role") == "errorbar" and ln.get("data-treatment") == t
            ]
            if len(bars) != 1:
                raise Fail(f"{t}: {len(bars)} error bars")
            e = bars[0]
            lower, upper = mean - sd, mean + sd
            if not _within(num(e, "data-lower"), lower, TOL) or not _within(
                num(e, "data-upper"), upper, TOL
            ):
                raise Fail(f"{t}: error bar data")
            for key, want in (
                ("x1", x + 30),
                ("x2", x + 30),
                ("y1", 240 - 2 * upper),
                ("y2", 240 - 2 * lower),
            ):
                if not _within(num(e, key), want, GEOM_TOL):
                    raise Fail(f"{t}: error bar {key}")
            labels = [(a, b) for a, b in texts if b == LABELS[t] and "data-label" in a]
            if len(labels) != 1:
                raise Fail(f"{t}: {len(labels)} labels")
            a = labels[0][0]
            if not _within(num(a, "x"), x + 30, GEOM_TOL) or not _within(
                num(a, "y"), 265, GEOM_TOL
            ):
                raise Fail(f"{t}: label position")

    @staticmethod
    def _visible(value: str) -> bool:
        # AMBIGUOUS-8: FORMATS.md does not define "visible colours"; only the invisible ones fail
        v = value.strip().lower()
        if v in ("", "none", "transparent"):
            return False
        if re.fullmatch(r"#[0-9a-f]{4}", v) and v[4] == "0":
            return False
        if re.fullmatch(r"#[0-9a-f]{8}", v) and v[7:] == "00":
            return False
        m = re.fullmatch(r"(?:rgba|hsla)\(.*,\s*0(?:\.0+)?\s*\)", v)
        return m is None

    # ------------------------------------------------------------------ score
    def score(self, candidate: str | Path) -> Verdict:
        root = Path(candidate)
        verdict = Verdict(reward=1)
        for rel, public_bytes in sorted(self.files.items()):
            try:
                data, text = read_checked(root, rel)
                if rel in self.affected:
                    self._check_affected(rel, data, text, verdict)
                elif rel == "config/analysis.toml":
                    self.check_config(text)
                elif data != public_bytes:
                    raise Fail("changed, but the review does not affect it")
            except Fail as exc:
                verdict.add(rel, str(exc))
        if verdict.failures:
            verdict.reward = 0
        return verdict

    def _check_affected(self, rel: str, data: bytes, text: str, verdict: Verdict) -> None:
        if rel == "data/readings.csv":
            self.check_register(text)
        elif rel == "results/included_readings.csv":
            self.check_included(text)
        elif rel == "results/growth_table.csv":
            self.check_table(text)
        elif rel == "results/growth_stats.json":
            self.check_stats(text)
        elif rel == "metadata.json":
            self.check_metadata(text)
        elif rel == "figures/growth.svg":
            self.check_svg(data, text)
        elif rel.startswith("docs/") and rel.endswith(".md"):
            for problem in self.check_doc(rel, text):
                verdict.add(rel, problem)
        else:
            raise Unmodelled(f"affected file {rel} has no modelled check")

    def score_safe(self, candidate: str | Path) -> Verdict:
        """Like :meth:`score` but an unexpected exception becomes an internal-error verdict."""
        try:
            return self.score(candidate)
        except Exception as exc:
            return Verdict(reward=0, internal_error=f"{exc.__class__.__name__}: {exc}")


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(
            "usage: rev4_scorer.py PUBLIC_WORKSPACE INSTRUCTION.md CANDIDATE_DIR", file=sys.stderr
        )
        return 2
    verdict = PairScorer(argv[1], argv[2]).score_safe(argv[3])
    print(
        json.dumps(
            {
                "reward": verdict.reward,
                "failures": verdict.failures,
                "internal_error": verdict.internal_error,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
