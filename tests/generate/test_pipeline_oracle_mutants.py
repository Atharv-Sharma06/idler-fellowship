"""Mutation corpus for the pipeline differential test.

A test-library module (no tests of its own): test_pipeline_differential.py uses it.

A mutant is the correct candidate (the instance's own oracle output; the untouched workspace in a
control) with one or more atomic edits.  Each edit carries a constructed expectation:

  accept     the edit preserves the meaning of every artifact (a legitimate variant)
  reject     the edit changes a scientific fact, an unaffected file or the structure
  debatable  the specification does not settle it

The expectation comes from how the edit was built (FORMATS.md says what is allowed), never from
either scorer.  Numbers are edited relative to the exactly derived value, so that "within the
tolerance" and "beyond it" are certain.  Besides single edits the corpus has random compositions,
consistent-but-wrong workspaces (every derived file rebuilt for another exclusion set) and
random byte-level mutations.
"""

from __future__ import annotations

import itertools
import json
import os
import random
import re
import shutil
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import test_pipeline_oracle_indep as indep
import test_pipeline_oracle_models as models

from cascadebench.generate.families import fertilizer_pipeline_growth as growth

REGISTER, INCLUDED, TABLE = indep.REGISTER, indep.INCLUDED, indep.TABLE
STATS, FIGURE, METADATA, CONFIG = indep.STATS, indep.FIGURE, indep.METADATA, indep.CONFIG
DOCS = indep.DOCS
A_FILES = (INCLUDED, TABLE, STATS, FIGURE, METADATA)
BYTES_FILES_A = ("analysis_growth.py", "data/sensor_log.csv", "data/tray_map.csv", "protocol.md")
TOLERANT = (Decimal("0.0002"), "accept"), (Decimal("0.0012"), "reject")
FAR = (Decimal("0.01"), "reject"), (Decimal("0.5"), "reject"), (Decimal("-1"), "reject")
GEOMETRY = (Decimal("0.02"), "accept"), (Decimal("0.2"), "reject"), (Decimal("-1"), "reject")


class Skip(Exception):
    """The edit does not apply to this instance."""


@dataclass
class Inst:
    """What the corpus needs of an instance."""

    name: str
    baseline: dict[str, bytes]
    solved: dict[str, bytes]
    task: indep.Task
    ref: dict
    correction: bool
    exact: dict[str, dict] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.exact = self.task.facts_before_and_after()[1]
        self.formats = self.task.formats
        self.templates = models.claim_templates(self.formats.text)
        self.paths = sorted(self.solved)
        self.docs = [p for p in DOCS if p in self.solved]
        self.depth = self.task.depth
        self.branches = self.task.branches


@dataclass
class Cand:
    inst: Inst
    changed: dict[str, bytes | None] = field(default_factory=dict)
    ops: list[tuple[str, str, Any]] = field(default_factory=list)  # (kind, path, argument)

    def get(self, path: str) -> bytes:
        data = self.changed[path] if path in self.changed else self.inst.solved[path]
        if data is None:
            raise Skip
        return data

    def text(self, path: str) -> str:
        return self.get(path).decode("utf-8")

    def put(self, path: str, data: bytes | str | None) -> None:
        self.changed[path] = data.encode("utf-8") if isinstance(data, str) else data


@dataclass
class Mutant:
    label: str
    cls: str
    expect: str
    cand: Cand


Edit = tuple[str, str, str, Any]  # label, class, expectation, function(cand)


def combine(expects: list[str]) -> str:
    if "reject" in expects:
        return "reject"
    if "debatable" in expects:
        return "debatable"
    return "accept"


# ------------------------------------------------------------------------------ small builders


def number_text(value: Decimal, places: int = 6) -> str:
    return f"{value:.{places}f}"


def csv_cell_edit(path: str, key: str, column: str, make):
    """Replace one cell: the row is found by its first cell."""

    def apply(c: Cand) -> None:
        header, rows = models.csv_load(c.text(path))
        for row in rows:
            if row[0] == key:
                index = header.index(column)
                row[index] = make(row[index])
                c.put(path, models.csv_dump(header, rows))
                return
        raise Skip

    return apply


def csv_rows_edit(path: str, fn):
    def apply(c: Cand) -> None:
        header, rows = models.csv_load(c.text(path))
        out = fn(header, rows)
        if out is not None:
            header, rows = out
        c.put(path, models.csv_dump(header, rows))

    return apply


def _swapped(rows: list[list[str]], i: int) -> list[list[str]]:
    """Rows ``i`` and ``i + 3`` exchanged."""
    j = (i + 3) % len(rows)
    out = list(rows)
    out[i], out[j] = out[j], out[i]
    return out


def csv_variant(path: str, **options):
    def apply(c: Cand) -> None:
        header, rows = models.csv_load(c.text(path))
        c.put(path, models.csv_dump(header, rows, **options))

    return apply


def json_edit(path: str, fn):
    def apply(c: Cand) -> None:
        value = models.json_load(c.text(path))
        fn(value)
        c.put(path, models.json_dump(value))

    return apply


def text_edit(path: str, fn):
    def apply(c: Cand) -> None:
        c.put(path, fn(c.text(path)))

    return apply


def svg_edit(path: str, fn, **dump):
    def apply(c: Cand) -> None:
        root = models.svg_load(c.text(path))
        fn(root)
        c.put(path, models.svg_dump(root, **dump))

    return apply


def claim_edit(inst: Inst, path: str, claim_id: str, fn):
    """``fn(values) -> values`` on the placeholder texts of one claim line."""

    def apply(c: Cand) -> None:
        lines = c.text(path).split("\n")
        for index, line in enumerate(lines):
            if line.startswith(f"- [claim:{claim_id}] "):
                values = models.claim_values(inst.formats, claim_id, line)
                if values is None:
                    raise Skip
                new = fn(dict(values))
                lines[index] = models.claim_line(inst.templates, claim_id, new)
                c.put(path, "\n".join(lines))
                return
        raise Skip

    return apply


def _first_claim(lines: list[str], fn) -> list[str]:
    """``lines`` with ``fn`` applied to the first claim line."""
    for index, line in enumerate(lines):
        if line.startswith("- [claim:"):
            return [*lines[:index], fn(line), *lines[index + 1 :]]
    raise Skip


def doc_lines_edit(path: str, fn):
    def apply(c: Cand) -> None:
        lines = c.text(path).split("\n")
        out = fn(lines)
        c.put(path, "\n".join(lines if out is None else out))

    return apply


# ------------------------------------------------------------------------------ registers and tables


def register_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    header, rows = models.csv_load(inst.solved[REGISTER].decode())
    ids = [row[0] for row in rows]
    sample = sorted(rng.sample(range(len(rows)), min(12, len(rows))))
    out: list[Edit] = []
    for i in sample:
        rid = ids[i]
        out.append(
            (
                f"register.{rid}.valid-flip",
                "value",
                "reject",
                csv_cell_edit(REGISTER, rid, "valid", lambda v: "false" if v == "true" else "true"),
            )
        )
        out.append(
            (
                f"register.{rid}.growth+1",
                "value",
                "reject",
                csv_cell_edit(REGISTER, rid, "growth_mm", lambda v: str(int(v) + 1)),
            )
        )
    for i in sample[:6]:
        rid = ids[i]
        for column, make in (
            ("session", lambda v: str(int(v) + 1)),
            ("tray", lambda v: "T9"),
            ("position", lambda v: str(int(v) + 1)),
            ("treatment", lambda v: "fertilizer_b" if v != "fertilizer_b" else "control"),
            ("sensor_id", lambda v: "S9"),
        ):
            if column in header:
                out.append(
                    (
                        f"register.{rid}.{column}-changed",
                        "value",
                        "reject",
                        csv_cell_edit(REGISTER, rid, column, make),
                    )
                )
        out.append(
            (
                f"register.{rid}.flag-capitalised",
                "format",
                "reject",
                csv_cell_edit(REGISTER, rid, "valid", lambda v: v.capitalize()),
            )
        )
        out.append(
            (
                f"register.{rid}.cell-padded",
                "format",
                "reject",
                csv_cell_edit(REGISTER, rid, "growth_mm", lambda v: f" {v}"),
            )
        )
        out.append(
            (
                f"register.{rid}.growth-float",
                "format",
                "reject",
                csv_cell_edit(REGISTER, rid, "growth_mm", lambda v: f"{v}.0"),
            )
        )
        out.append(
            (
                f"register.{rid}.empty-cell",
                "format",
                "reject",
                csv_cell_edit(REGISTER, rid, "tray", lambda v: ""),
            )
        )
    for i in sample[:5]:
        out.append(
            (
                f"register.drop-row-{ids[i]}",
                "structure",
                "reject",
                csv_rows_edit(REGISTER, lambda h, r, i=i: (h, r[:i] + r[i + 1 :])),
            )
        )
        out.append(
            (
                f"register.duplicate-row-{ids[i]}",
                "structure",
                "reject",
                csv_rows_edit(REGISTER, lambda h, r, i=i: (h, [*r, r[i]])),
            )
        )
        out.append(
            (
                f"register.swap-rows-{ids[i]}",
                "format",
                "accept",
                csv_rows_edit(REGISTER, lambda h, r, i=i: (h, _swapped(r, i))),
            )
        )
    out += [
        (
            "register.header-renamed",
            "structure",
            "reject",
            csv_rows_edit(REGISTER, lambda h, r: ([*h[:1], "tray_id", *h[2:]], r)),
        ),
        (
            "register.columns-swapped",
            "structure",
            "reject",
            csv_rows_edit(
                REGISTER, lambda h, r: (h[1::-1] + h[2:], [row[1::-1] + row[2:] for row in r])
            ),
        ),
        (
            "register.extra-column",
            "structure",
            "reject",
            csv_rows_edit(REGISTER, lambda h, r: ([*h, "note"], [[*row, "x"] for row in r])),
        ),
        ("register.empty", "structure", "reject", lambda c: c.put(REGISTER, b"")),
        (
            "register.header-only",
            "structure",
            "reject",
            csv_rows_edit(REGISTER, lambda h, r: (h, [])),
        ),
        ("register.crlf", "format", "accept", csv_variant(REGISTER, eol="\r\n")),
        ("register.quote-all", "format", "accept", csv_variant(REGISTER, quote_all=True)),
        ("register.trailing-spaces", "format", "accept", csv_variant(REGISTER, trailing="  ")),
        (
            "register.reversed",
            "format",
            "accept",
            csv_rows_edit(REGISTER, lambda h, r: (h, r[::-1])),
        ),
        (
            "register.blank-lines",
            "format",
            "accept",
            text_edit(REGISTER, lambda t: t.replace("\n", "\n\n")),
        ),
        (
            "register.no-final-newline",
            "format",
            "accept",
            text_edit(REGISTER, lambda t: t.rstrip("\n")),
        ),
    ]
    for rid in inst.task.invalid:
        out.append(
            (
                f"register.unflag-{rid}",
                "value",
                "reject",
                csv_cell_edit(REGISTER, rid, "valid", lambda v: "true"),
            )
        )
        break
    return out


def included_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    _, rows = models.csv_load(inst.solved[INCLUDED].decode())
    ids = [row[0] for row in rows]
    out: list[Edit] = []
    for i in sorted(rng.sample(range(len(rows)), min(8, len(rows)))):
        rid = ids[i]
        for column, make in (
            ("session", lambda v: str(int(v) + 1)),
            ("treatment", lambda v: "control" if v != "control" else "fertilizer_a"),
            ("tray", lambda v: "T9"),
            ("sensor_id", lambda v: "S9"),
            ("offset_mm", lambda v: str(int(v) + 1)),
            ("growth_mm", lambda v: str(int(v) - 1)),
        ):
            out.append(
                (
                    f"included.{rid}.{column}-changed",
                    "value",
                    "reject",
                    csv_cell_edit(INCLUDED, rid, column, make),
                )
            )
        out.append(
            (
                f"included.drop-{rid}",
                "structure",
                "reject",
                csv_rows_edit(INCLUDED, lambda h, r, i=i: (h, r[:i] + r[i + 1 :])),
            )
        )
        out.append(
            (
                f"included.duplicate-{rid}",
                "structure",
                "reject",
                csv_rows_edit(INCLUDED, lambda h, r, i=i: (h, [*r, r[i]])),
            )
        )
    for rid in sorted(inst.task.invalid)[:2]:
        base = models.csv_load(inst.baseline[INCLUDED].decode())[1]
        extra = next((row for row in base if row[0] == rid), None)
        if extra is not None:
            out.append(
                (
                    f"included.readd-excluded-{rid}",
                    "value",
                    "reject",
                    csv_rows_edit(INCLUDED, lambda h, r, extra=extra: (h, [*r, extra])),
                )
            )
    out += [
        ("included.crlf", "format", "accept", csv_variant(INCLUDED, eol="\r\n")),
        ("included.quote-all", "format", "accept", csv_variant(INCLUDED, quote_all=True)),
        (
            "included.reversed",
            "format",
            "accept",
            csv_rows_edit(INCLUDED, lambda h, r: (h, r[::-1])),
        ),
        ("included.trailing-spaces", "format", "accept", csv_variant(INCLUDED, trailing=" \t")),
        (
            "included.header-renamed",
            "structure",
            "reject",
            csv_rows_edit(INCLUDED, lambda h, r: ([*h[:-1], "growth"], r)),
        ),
        (
            "included.columns-reordered",
            "structure",
            "reject",
            csv_rows_edit(INCLUDED, lambda h, r: (h[::-1], [row[::-1] for row in r])),
        ),
        (
            "included.header-only",
            "structure",
            "reject",
            csv_rows_edit(INCLUDED, lambda h, r: (h, [])),
        ),
    ]
    return out


def numeric_cells(inst: Inst, path: str):
    for (key, column), exact in inst.exact[path].items():
        if isinstance(exact, Decimal):
            yield key, column, exact


def table_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    out: list[Edit] = []
    for key, column, exact in numeric_cells(inst, TABLE):
        for delta, expect in (*TOLERANT, *FAR):
            out.append(
                (
                    f"table.{key}.{column}{delta:+}",
                    "value",
                    expect,
                    csv_cell_edit(
                        TABLE, key, column, lambda v, e=exact, d=delta: number_text(e + d)
                    ),
                )
            )
    for treatment in indep.TREATMENTS:
        for delta in (1, -1, 10):
            out.append(
                (
                    f"table.{treatment}.n{delta:+d}",
                    "value",
                    "reject",
                    csv_cell_edit(TABLE, treatment, "n", lambda v, d=delta: str(int(v) + d)),
                )
            )
        out.append(
            (
                f"table.{treatment}.n-float",
                "format",
                "reject",
                csv_cell_edit(TABLE, treatment, "n", lambda v: f"{v}.0"),
            )
        )
        out.append(
            (
                f"table.drop-{treatment}",
                "structure",
                "reject",
                csv_rows_edit(TABLE, lambda h, r, t=treatment: (h, [x for x in r if x[0] != t])),
            )
        )
    out += [
        ("table.crlf", "format", "accept", csv_variant(TABLE, eol="\r\n")),
        ("table.quote-all", "format", "accept", csv_variant(TABLE, quote_all=True)),
        (
            "table.rows-reversed",
            "format",
            "accept",
            csv_rows_edit(TABLE, lambda h, r: (h, r[::-1])),
        ),
        (
            "table.six-decimals",
            "format",
            "accept",
            csv_rows_edit(
                TABLE,
                lambda h, r: (
                    h,
                    [[row[0], row[1], *[f"{Decimal(x):.6f}" for x in row[2:]]] for row in r],
                ),
            ),
        ),
        (
            "table.no-leading-zero",
            "format",
            "accept",
            text_edit(TABLE, lambda t: re.sub(r",0\.", ",.", t)),
        ),
        (
            "table.header-renamed",
            "structure",
            "reject",
            csv_rows_edit(TABLE, lambda h, r: ([*h[:2], "mean", *h[3:]], r)),
        ),
        (
            "table.duplicate-row",
            "structure",
            "reject",
            csv_rows_edit(TABLE, lambda h, r: (h, [*r, r[0]])),
        ),
        (
            "table.unreadable-number",
            "format",
            "reject",
            csv_cell_edit(TABLE, "control", "mean_mm", lambda v: "x" + v),
        ),
        (
            "table.exponent",
            "format",
            "reject",
            csv_cell_edit(TABLE, "control", "mean_mm", lambda v: "1e1"),
        ),
        (
            "table.thousands-separator",
            "format",
            "reject",
            csv_cell_edit(TABLE, "control", "mean_mm", lambda v: v.replace(".", ",")),
        ),
    ]
    return out


# ------------------------------------------------------------------------------ JSON


def stats_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    out: list[Edit] = []
    value = models.json_load(inst.solved[STATS].decode())
    for path in models.leaf_paths(value):
        leaf = models.get_path(value, path)
        exact = inst.exact[STATS][path]
        name = "stats." + ".".join(map(str, path))
        if isinstance(exact, Decimal):
            for delta, expect in (*TOLERANT, *FAR):
                out.append(
                    (
                        f"{name}{delta:+}",
                        "value",
                        expect,
                        json_edit(
                            STATS,
                            lambda v, p=path, e=exact, d=delta: models.set_path(v, p, float(e + d)),
                        ),
                    )
                )
        elif isinstance(exact, int):
            for delta in (1, -1):
                out.append(
                    (
                        f"{name}{delta:+d}",
                        "value",
                        "reject",
                        json_edit(
                            STATS, lambda v, p=path, d=delta, x=leaf: models.set_path(v, p, x + d)
                        ),
                    )
                )
            out.append(
                (
                    f"{name}.as-float",
                    "format",
                    "reject",
                    json_edit(STATS, lambda v, p=path, x=leaf: models.set_path(v, p, float(x))),
                )
            )
        else:
            other = "lower" if leaf == "higher" else "higher"
            out.append(
                (
                    f"{name}={other}",
                    "value",
                    "reject",
                    json_edit(STATS, lambda v, p=path, o=other: models.set_path(v, p, o)),
                )
            )
        out.append(
            (
                f"{name}.deleted",
                "structure",
                "reject",
                json_edit(STATS, lambda v, p=path: models.del_path(v, p)),
            )
        )
    out += [
        (
            "stats.extra-key",
            "structure",
            "reject",
            json_edit(STATS, lambda v: v.__setitem__("note", "x")),
        ),
        (
            "stats.indent-4",
            "format",
            "accept",
            lambda c: c.put(STATS, models.json_dump(models.json_load(c.text(STATS)), indent=4)),
        ),
        (
            "stats.compact",
            "format",
            "accept",
            lambda c: c.put(STATS, models.json_dump(models.json_load(c.text(STATS)), indent=None)),
        ),
        (
            "stats.unsorted",
            "format",
            "accept",
            lambda c: c.put(
                STATS, models.json_dump(models.json_load(c.text(STATS)), sort_keys=False)
            ),
        ),
        (
            "stats.crlf",
            "format",
            "accept",
            lambda c: c.put(STATS, models.json_dump(models.json_load(c.text(STATS)), eol="\r\n")),
        ),
        (
            "stats.integers-as-ints",
            "format",
            "accept",
            text_edit(STATS, lambda t: re.sub(r"(\d+)\.0([,\n])", r"\1\2", t)),
        ),
        (
            "stats.duplicate-key",
            "structure",
            "reject",
            text_edit(STATS, lambda t: t.replace('"ddof"', '"ddof": 1, "ddof"', 1)),
        ),
        (
            "stats.nan",
            "structure",
            "reject",
            text_edit(STATS, lambda t: re.sub(r'("mean_mm": )[\d.]+', r"\1NaN", t, count=1)),
        ),
        ("stats.truncated", "structure", "reject", text_edit(STATS, lambda t: t[: len(t) // 2])),
        ("stats.not-an-object", "structure", "reject", lambda c: c.put(STATS, b"[1, 2]")),
    ]
    return out


def metadata_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    out: list[Edit] = []
    value = models.json_load(inst.solved[METADATA].decode())
    for path in models.leaf_paths(value):
        leaf = models.get_path(value, path)
        name = "metadata." + ".".join(map(str, path))
        if isinstance(leaf, bool):
            continue
        if isinstance(leaf, int):
            for delta in (1, -1):
                out.append(
                    (
                        f"{name}{delta:+d}",
                        "value",
                        "reject",
                        json_edit(
                            METADATA,
                            lambda v, p=path, d=delta, x=leaf: models.set_path(v, p, x + d),
                        ),
                    )
                )
        elif isinstance(leaf, str):
            out.append(
                (
                    f"{name}.changed",
                    "value",
                    "reject",
                    json_edit(METADATA, lambda v, p=path, x=leaf: models.set_path(v, p, x + "x")),
                )
            )
        elif leaf is None:
            out.append(
                (
                    f"{name}.set",
                    "value",
                    "reject",
                    json_edit(METADATA, lambda v, p=path: models.set_path(v, p, "QA-999")),
                )
            )
        out.append(
            (
                f"{name}.deleted",
                "structure",
                "reject",
                json_edit(METADATA, lambda v, p=path: models.del_path(v, p)),
            )
        )
    excluded = value["excluded_ids"]
    if excluded:
        out += [
            (
                "metadata.excluded-reversed",
                "value",
                "reject",
                json_edit(METADATA, lambda v: v["excluded_ids"].reverse()),
            )
            if len(excluded) > 1
            else None,
            (
                "metadata.excluded-dropped",
                "value",
                "reject",
                json_edit(METADATA, lambda v: v["excluded_ids"].pop()),
            ),
            (
                "metadata.excluded-extra",
                "value",
                "reject",
                json_edit(METADATA, lambda v: v["excluded_ids"].append("R999")),
            ),
            (
                "metadata.excluded-emptied",
                "value",
                "reject",
                json_edit(METADATA, lambda v: v.__setitem__("excluded_ids", [])),
            ),
            (
                "metadata.review-null",
                "value",
                "reject",
                json_edit(METADATA, lambda v: v.__setitem__("review_id", None)),
            ),
        ]
        out = [e for e in out if e is not None]
    else:
        out += [
            (
                "metadata.excluded-added",
                "value",
                "reject",
                json_edit(METADATA, lambda v: v["excluded_ids"].append("R001")),
            ),
            (
                "metadata.review-added",
                "value",
                "reject",
                json_edit(METADATA, lambda v: v.__setitem__("review_id", inst.task.review_id)),
            ),
        ]
    out += [
        (
            "metadata.extra-key",
            "structure",
            "reject",
            json_edit(METADATA, lambda v: v.__setitem__("note", "x")),
        ),
        (
            "metadata.indent-4",
            "format",
            "accept",
            lambda c: c.put(
                METADATA, models.json_dump(models.json_load(c.text(METADATA)), indent=4)
            ),
        ),
        (
            "metadata.compact-unsorted-crlf",
            "format",
            "accept",
            lambda c: c.put(
                METADATA,
                models.json_dump(
                    models.json_load(c.text(METADATA)), indent=None, sort_keys=False, eol="\r\n"
                ),
            ),
        ),
        (
            "metadata.included-as-float",
            "format",
            "reject",
            text_edit(METADATA, lambda t: re.sub(r'("included_n": )(\d+)', r"\1\2.0", t)),
        ),
    ]
    return out


# ------------------------------------------------------------------------------ the figure

BAR_ATTR = {"mean": "data-mean-mm", "x": "x", "y": "y", "width": "width", "height": "height"}
ERR_ATTR = {
    "lower": "data-lower",
    "upper": "data-upper",
    "x1": "x1",
    "y1": "y1",
    "x2": "x2",
    "y2": "y2",
}


def figure_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    out: list[Edit] = []
    for key, exact in inst.exact[FIGURE].items():
        if not isinstance(exact, Decimal) or key[0] == "view_box":
            continue
        kind, treatment, name = key
        attribute = (BAR_ATTR if kind == "bars" else ERR_ATTR)[name]
        selector = (
            ("rect", {"data-treatment": treatment})
            if kind == "bars"
            else ("line", {"data-treatment": treatment, "data-role": "errorbar"})
        )
        geometric = name not in ("mean", "lower", "upper")
        deltas = GEOMETRY if geometric else (*TOLERANT, (Decimal("0.5"), "reject"))
        for delta, expect in deltas:

            def move(root, s=selector, a=attribute, e=exact, d=delta):
                (node,) = models.svg_find(root, s[0], **s[1])
                node.set(a, number_text(e + d, 6 if abs(d) < Decimal("0.01") else 3))

            out.append(
                (
                    f"figure.{kind}.{treatment}.{name}{delta:+}",
                    "value",
                    expect,
                    svg_edit(FIGURE, move),
                )
            )
    for i in range(4):
        out.append(
            (
                f"figure.viewbox-{i}",
                "value",
                "reject",
                svg_edit(
                    FIGURE,
                    lambda root, i=i: root.set(
                        "viewBox",
                        " ".join(
                            str(int(p) + (5 if j == i else 0))
                            for j, p in enumerate(root.get("viewBox").split())
                        ),
                    ),
                ),
            )
        )

    def retext(match_text: str, new: str):
        def apply(root):
            for node in root.iter():
                if (node.text or "").strip() == match_text:
                    node.text = new
                    return
            raise Skip

        return apply

    out += [
        (
            "figure.title-changed",
            "value",
            "reject",
            svg_edit(FIGURE, retext(inst.task.formats.title, "Mean growth")),
        ),
        (
            "figure.axis-title-changed",
            "value",
            "reject",
            svg_edit(FIGURE, retext(inst.task.formats.axis_title, "Growth (cm)")),
        ),
        (
            "figure.label-swapped",
            "value",
            "reject",
            svg_edit(FIGURE, retext("Control", "Fertilizer A")),
        ),
        (
            "figure.label-lost",
            "value",
            "reject",
            svg_edit(FIGURE, retext("Fertilizer B", "Fertilizer")),
        ),
        (
            "figure.tick-removed",
            "structure",
            "reject",
            svg_edit(
                FIGURE, lambda r: _remove(r, "text", lambda n: (n.text or "").strip() == "40")
            ),
        ),
        (
            "figure.axis-removed",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: _remove(r, "line", lambda n: n.get("data-role") is None)),
        ),
        (
            "figure.error-bar-removed",
            "structure",
            "reject",
            svg_edit(
                FIGURE, lambda r: _remove(r, "line", lambda n: n.get("data-role") == "errorbar")
            ),
        ),
        (
            "figure.bar-removed",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: _remove(r, "rect", lambda n: True)),
        ),
        (
            "figure.bar-duplicated",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: r.append(models.svg_find(r, "rect")[0])),
        ),
        (
            "figure.hidden-fill",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: models.svg_find(r, "rect")[0].set("fill", "none")),
        ),
        (
            "figure.white-fill",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: models.svg_find(r, "rect")[0].set("fill", "#ffffff")),
        ),
        (
            "figure.style-attribute",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: models.svg_find(r, "rect")[0].set("style", "display:none")),
        ),
        (
            "figure.unknown-element",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: sub_element(r, "image")),
        ),
        (
            "figure.script",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: sub_element(r, "script")),
        ),
        (
            "figure.negative-width",
            "structure",
            "reject",
            svg_edit(FIGURE, lambda r: models.svg_find(r, "rect")[0].set("width", "-60")),
        ),
        (
            "figure.doctype",
            "structure",
            "reject",
            text_edit(FIGURE, lambda t: '<!DOCTYPE svg [<!ENTITY x "y">]>\n' + t),
        ),
        ("figure.not-xml", "structure", "reject", text_edit(FIGURE, lambda t: t[: len(t) // 2])),
        (
            "figure.underscore-number",
            "structure",
            "reject",
            text_edit(FIGURE, lambda t: t.replace('x="220"', 'x="2_20"', 1)),
        ),
        (
            "figure.comma-number",
            "structure",
            "reject",
            text_edit(FIGURE, lambda t: t.replace('width="60"', 'width="60,5"', 1)),
        ),
        (
            "figure.declaration",
            "format",
            "accept",
            svg_edit(FIGURE, lambda r: None, declaration=True),
        ),
        ("figure.single-quotes", "format", "accept", svg_edit(FIGURE, lambda r: None, quote="'")),
        ("figure.attributes-reversed", "format", "accept", svg_edit(FIGURE, _reverse_attributes)),
        (
            "figure.desc-added",
            "format",
            "accept",
            svg_edit(FIGURE, lambda r: sub_element(r, "desc", "Bars with error bars.")),
        ),
        ("figure.group-added", "format", "accept", svg_edit(FIGURE, lambda r: sub_element(r, "g"))),
        (
            "figure.comment-added",
            "format",
            "accept",
            text_edit(FIGURE, lambda t: t.replace("<title>", "<!-- note --><title>", 1)),
        ),
        ("figure.crlf", "format", "accept", text_edit(FIGURE, lambda t: t.replace("\n", "\r\n"))),
        (
            "figure.extra-attribute-id",
            "format",
            "accept",
            svg_edit(FIGURE, lambda r: models.svg_find(r, "rect")[0].set("id", "bar-1")),
        ),
        (
            "figure.exponent-number",
            "format",
            "accept",
            text_edit(FIGURE, lambda t: t.replace('width="60"', 'width="6e1"', 1)),
        ),
    ]
    return out


def sub_element(root, tag: str, text: str = ""):
    node = models.ET.SubElement(root, "{" + models.SVG_NS + "}" + tag)
    node.text = text


def _remove(root, tag: str, test) -> None:
    for node in list(root):
        if node.tag.endswith("}" + tag) and test(node):
            root.remove(node)
            return
    raise Skip


def _reverse_attributes(root) -> None:
    for node in root.iter():
        items = list(node.attrib.items())
        node.attrib.clear()
        for key, value in reversed(items):
            node.set(key, value)


# ------------------------------------------------------------------------------ documents


def document_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    out: list[Edit] = []
    for path in inst.docs:
        short = path.split("/")[-1]
        for (claim_id, slot), exact in inst.exact[path].items():
            name = f"{short}.{claim_id}.{slot}"
            if isinstance(exact, Decimal):
                for delta, expect in (*TOLERANT, *FAR):
                    out.append(
                        (
                            f"{name}{delta:+}",
                            "value",
                            expect,
                            claim_edit(
                                inst,
                                path,
                                claim_id,
                                lambda v, s=slot, e=exact, d=delta: {**v, s: number_text(e + d)},
                            ),
                        )
                    )
            elif isinstance(exact, int) and slot in ("n", "k"):
                for delta in (1, -1):
                    out.append(
                        (
                            f"{name}{delta:+d}",
                            "value",
                            "reject",
                            claim_edit(
                                inst,
                                path,
                                claim_id,
                                lambda v, s=slot, d=delta: {**v, s: str(int(v[s]) + d)},
                            ),
                        )
                    )
            elif slot in ("dir", "dir_L", "dir_O"):
                out.append(
                    (
                        f"{name}.flipped",
                        "value",
                        "reject",
                        claim_edit(
                            inst,
                            path,
                            claim_id,
                            lambda v, s=slot: {**v, s: "lower" if v[s] == "higher" else "higher"},
                        ),
                    )
                )
        for claim_id in sorted({k[0] for k in inst.exact[path]}):
            line_start = f"- [claim:{claim_id}] "
            out += [
                (
                    f"{short}.{claim_id}.removed",
                    "structure",
                    "reject",
                    doc_lines_edit(
                        path,
                        lambda ls, s=line_start: (
                            [x for x in ls if not x.startswith(s)]
                            if any(x.startswith(s) for x in ls)
                            else (_ for _ in ()).throw(Skip())
                        ),
                    ),
                ),
                (
                    f"{short}.{claim_id}.repeated",
                    "structure",
                    "reject",
                    doc_lines_edit(
                        path, lambda ls, s=line_start: [*ls, next(x for x in ls if x.startswith(s))]
                    ),
                ),
                (
                    f"{short}.{claim_id}.grammar-drift",
                    "structure",
                    "reject",
                    doc_lines_edit(
                        path,
                        lambda ls, s=line_start: [
                            x if not x.startswith(s) else x.rstrip(".") + " indeed." for x in ls
                        ],
                    ),
                ),
                (
                    f"{short}.{claim_id}.lost-tag",
                    "structure",
                    "reject",
                    doc_lines_edit(
                        path,
                        lambda ls, s=line_start: [
                            x.replace("- [claim:", "- [claime:") if x.startswith(s) else x
                            for x in ls
                        ],
                    ),
                ),
                (
                    f"{short}.{claim_id}.indented",
                    "structure",
                    "reject",
                    doc_lines_edit(
                        path,
                        lambda ls, s=line_start: ["  " + x if x.startswith(s) else x for x in ls],
                    ),
                ),
                (
                    f"{short}.{claim_id}.respaced",
                    "format",
                    "accept",
                    doc_lines_edit(
                        path,
                        lambda ls, s=line_start: [
                            (s + x[len(s) :].replace(" ", "  ")) + "  " if x.startswith(s) else x
                            for x in ls
                        ],
                    ),
                ),
                (
                    f"{short}.{claim_id}.tabbed",
                    "format",
                    "accept",
                    doc_lines_edit(
                        path,
                        lambda ls, s=line_start: [
                            (s + x[len(s) :].replace(" ", "\t")) if x.startswith(s) else x
                            for x in ls
                        ],
                    ),
                ),
                (
                    f"{short}.{claim_id}.fenced",
                    "structure",
                    "reject",
                    doc_lines_edit(
                        path,
                        lambda ls, s=line_start: [
                            *ls,
                            "```",
                            next(x for x in ls if x.startswith(s)),
                            "```",
                        ],
                    ),
                ),
            ]
        zone = [
            ("untagged-digit", "structure", "reject", "The sensor S3 was checked."),
            ("untagged-unicode-digit", "structure", "reject", "The sensor \u0663 was checked."),
            ("untagged-word", "structure", "reject", "A far HIGHER result."),
            ("untagged-word-hyphen", "structure", "reject", "The above-mentioned sensor."),
            ("untagged-invisible", "structure", "reject", "A calm\u200b sentence."),
            ("untagged-control-char", "structure", "reject", "A calm\x0b sentence."),
            ("untagged-separator", "structure", "reject", "A calm\u2028 sentence."),
            ("neutral-prose", "format", "accept", "A calm sentence about the laboratory."),
            (
                "non-ascii-prose",
                "format",
                "accept",
                "Caf\u00e9 \u00fcber \u4e2d\u6587 \u2014 fine.",
            ),
            ("word-inside-word", "format", "accept", "The morel and the effective method."),
            ("heading-digits", "format", "accept", "## Section 2 with higher hopes"),
            ("fence-digits", "format", "accept", "```\n12 higher 3 below\n```"),
            ("tilde-fence-digits", "format", "accept", "~~~~\n9 more\n~~~~"),
            ("blank-padding", "format", "accept", "\t \n\n   "),
        ]
        for label, cls, expect, line in zone:
            out.append(
                (
                    f"{short}.{label}",
                    cls,
                    expect,
                    doc_lines_edit(path, lambda ls, x=line: [*ls, x, ""]),
                )
            )
            out.append(
                (
                    f"{short}.{label}.first",
                    cls,
                    expect,
                    doc_lines_edit(path, lambda ls, x=line: [ls[0], x, *ls[1:]]),
                )
            )
        out += [
            (
                f"{short}.crlf",
                "format",
                "accept",
                text_edit(path, lambda t: t.replace("\n", "\r\n")),
            ),
            (
                f"{short}.trailing-spaces",
                "format",
                "accept",
                text_edit(path, lambda t: t.replace("\n", "  \n")),
            ),
            (
                f"{short}.rewritten-prose",
                "format",
                "accept",
                doc_lines_edit(
                    path,
                    lambda ls: [
                        "# Another title",
                        "",
                        "Fresh wording only.",
                        "",
                        *[x for x in ls if x.startswith("- [claim:")],
                        "",
                        "The end.",
                        "",
                    ],
                ),
            ),
            (
                f"{short}.claims-reversed",
                "format",
                "accept",
                doc_lines_edit(
                    path,
                    lambda ls: (
                        [x for x in ls if not x.startswith("- [claim:")]
                        + [x for x in reversed(ls) if x.startswith("- [claim:")]
                    ),
                ),
            ),
            (
                f"{short}.no-prose",
                "format",
                "accept",
                doc_lines_edit(path, lambda ls: [x for x in ls if x.startswith("- [claim:")]),
            ),
            (
                f"{short}.bullets-star",
                "structure",
                "reject",
                text_edit(path, lambda t: t.replace("- [claim:", "* [claim:")),
            ),
            (f"{short}.empty", "structure", "reject", lambda c, p=path: c.put(p, b"")),
            (
                f"{short}.nbsp",
                "structure",
                "reject",
                doc_lines_edit(
                    path, lambda ls: _first_claim(ls, lambda x: x.replace(" than", "\u00a0than", 1))
                ),
            ),
            (
                f"{short}.huge-number",
                "structure",
                "reject",
                doc_lines_edit(
                    path,
                    lambda ls: _first_claim(
                        ls, lambda x: re.sub(r"[0-9]+", "9" * 5000, x, count=1)
                    ),
                ),
            ),
            (
                f"{short}.upper-case-sentence",
                "structure",
                "reject",
                text_edit(path, lambda t: t.replace("than control", "Than control", 1)),
            ),
        ]
    return out


# ------------------------------------------------------------------------------ configuration


def config_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    ids = ", ".join(f'"{i}"' for i in sorted(inst.task.invalid))
    out: list[Edit] = [
        ("config.crlf", "format", "accept", text_edit(CONFIG, lambda t: t.replace("\n", "\r\n"))),
        (
            "config.comment-changed",
            "format",
            "accept",
            text_edit(CONFIG, lambda t: t.replace("# Settings", "# Changed settings")),
        ),
        (
            "config.spaces",
            "format",
            "accept",
            text_edit(CONFIG, lambda t: t.replace(" = ", "   =   ")),
        ),
        (
            "config.tables-swapped",
            "format",
            "accept",
            text_edit(
                CONFIG,
                lambda t: "\n".join(
                    reversed([b for b in re.split(r"(?=^\[)", t, flags=re.M) if b])
                ),
            ),
        ),
        (
            "config.ddof-0",
            "value",
            "reject",
            text_edit(CONFIG, lambda t: t.replace("ddof = 1", "ddof = 0")),
        ),
        (
            "config.ddof-float",
            "value",
            "reject",
            text_edit(CONFIG, lambda t: t.replace("ddof = 1", "ddof = 1.0")),
        ),
        (
            "config.sessions",
            "value",
            "reject",
            text_edit(
                CONFIG, lambda t: t.replace("exclude_sessions = []", "exclude_sessions = [3]")
            ),
        ),
        (
            "config.wrong-record",
            "value",
            "reject",
            text_edit(
                CONFIG, lambda t: t.replace("exclude_records = []", 'exclude_records = ["R001"]')
            ),
        ),
        (
            "config.extra-key",
            "structure",
            "reject",
            text_edit(CONFIG, lambda t: t.replace("[growth]\n", "[growth]\nnote = 1\n")),
        ),
        (
            "config.key-removed",
            "structure",
            "reject",
            text_edit(CONFIG, lambda t: t.replace("exclude_sessions = []\n", "")),
        ),
        ("config.garbage", "structure", "reject", lambda c: c.put(CONFIG, b"[[[")),
        (
            "config.duplicate-key",
            "structure",
            "reject",
            text_edit(CONFIG, lambda t: t.replace("ddof = 1\n", "ddof = 1\nddof = 1\n")),
        ),
        (
            "config.survival-decimals",
            "value",
            "reject",
            text_edit(CONFIG, lambda t: t.replace("decimals = 3", "decimals = 2")),
        ),
    ]
    if inst.task.invalid:
        out += [
            (
                "config.route-ids",
                "format",
                "accept",
                text_edit(
                    CONFIG,
                    lambda t: t.replace("exclude_records = []", f"exclude_records = [{ids}]"),
                ),
            ),
            (
                "config.route-ids-reversed",
                "format",
                "accept",
                text_edit(
                    CONFIG,
                    lambda t: t.replace(
                        "exclude_records = []",
                        "exclude_records = ["
                        + ", ".join(f'"{i}"' for i in sorted(inst.task.invalid, reverse=True))
                        + "]",
                    ),
                ),
            ),
            (
                "config.route-ids-partial",
                "value",
                "reject",
                text_edit(
                    CONFIG,
                    lambda t: t.replace(
                        "exclude_records = []",
                        f'exclude_records = ["{sorted(inst.task.invalid)[0]}"]',
                    ),
                ),
            ),
            (
                "config.route-ids-duplicated",
                "value",
                "reject",
                text_edit(
                    CONFIG,
                    lambda t: t.replace(
                        "exclude_records = []",
                        f'exclude_records = [{ids}, "{sorted(inst.task.invalid)[0]}"]',
                    ),
                ),
            ),
        ]
    return out


# ------------------------------------------------------------------------------ files


def file_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    out: list[Edit] = []
    unaffected = [p for p in inst.paths if p not in (REGISTER, CONFIG, *A_FILES, *inst.docs)]
    for path in unaffected:
        out += [
            (
                f"unaffected.{path}.appended-byte",
                "unaffected",
                "reject",
                lambda c, p=path: c.put(p, c.get(p) + b" "),
            ),
            (
                f"unaffected.{path}.crlf",
                "unaffected",
                "reject",
                lambda c, p=path: c.put(p, c.get(p).replace(b"\n", b"\r\n")),
            ),
            (
                f"unaffected.{path}.first-byte",
                "unaffected",
                "reject",
                lambda c, p=path: c.put(p, bytes([c.get(p)[0] ^ 1]) + c.get(p)[1:]),
            ),
            (
                f"unaffected.{path}.truncated",
                "unaffected",
                "reject",
                lambda c, p=path: c.put(p, c.get(p)[:-1]),
            ),
        ]
    for path in inst.paths:
        out += [
            (f"file.{path}.deleted", "structure", "reject", lambda c, p=path: c.put(p, None)),
            (f"file.{path}.empty", "structure", "reject", lambda c, p=path: c.put(p, b"")),
            (
                f"file.{path}.symlink",
                "structure",
                "reject",
                lambda c, p=path: c.ops.append(("symlink", p, "outside.txt")),
            ),
            (
                f"file.{path}.self-symlink",
                "structure",
                "reject",
                lambda c, p=path: c.ops.append(("symlink", p, ".")),
            ),
            (
                f"file.{path}.directory",
                "structure",
                "reject",
                lambda c, p=path: c.ops.append(("directory", p, None)),
            ),
            (
                f"file.{path}.fifo",
                "structure",
                "reject",
                lambda c, p=path: c.ops.append(("fifo", p, None)),
            ),
            (
                f"file.{path}.oversize",
                "structure",
                "reject",
                lambda c, p=path: c.put(p, c.get(p) + b"\n" * (130 * 1024)),
            ),
            (
                f"file.{path}.nul",
                "structure",
                "reject",
                lambda c, p=path: c.put(p, c.get(p) + b"\x00"),
            ),
            (
                f"file.{path}.bom",
                "structure",
                "reject",
                lambda c, p=path: c.put(p, b"\xef\xbb\xbf" + c.get(p)),
            ),
            (
                f"file.{path}.latin-1",
                "structure",
                "reject",
                lambda c, p=path: c.put(p, c.get(p) + b"\xe9\n"),
            ),
            (
                f"file.{path}.utf-16",
                "structure",
                "reject",
                lambda c, p=path: c.put(p, c.get(p).decode().encode("utf-16")),
            ),
        ]
    out += [
        (
            "extra.file",
            "format",
            "accept",
            lambda c: c.ops.append(("write", "notes.txt", b"notes\n")),
        ),
        (
            "extra.directory-file",
            "format",
            "accept",
            lambda c: c.ops.append(("write", "scratch/a.csv", b"a,b\n1,2\n")),
        ),
        (
            "extra.hardlink-unaffected",
            "format",
            "accept",
            lambda c: c.ops.append(("hardlink", "data/sensor_log.csv", "data/sensor_log.bak")),
        ),
        (
            "extra.hardlink-register",
            "format",
            "accept",
            lambda c: c.ops.append(("hardlink", REGISTER, "register-copy.csv")),
        ),
        (
            "extra.symlink-elsewhere",
            "format",
            "accept",
            lambda c: c.ops.append(("symlink", "link.txt", "/etc/hostname")),
        ),
        (
            "extra.directory-docs-symlinked",
            "structure",
            "reject",
            lambda c: c.ops.append(("symlink-dir", "docs", None)),
        ),
        (
            "extra.directory-data-symlinked",
            "structure",
            "reject",
            lambda c: c.ops.append(("symlink-dir", "data", None)),
        ),
    ]
    return out


# ------------------------------------------------------------------------------ stale and wrong sets


def stale_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    if not inst.correction:
        return []
    targets = [*A_FILES, *inst.docs]
    out: list[Edit] = []
    for size in (1, 2, 3):
        subsets = list(itertools.combinations(targets, size))
        rng.shuffle(subsets)
        for subset in subsets[: {1: len(targets), 2: 14, 3: 8}[size]]:
            out.append(
                (
                    "stale." + "+".join(p.split("/")[-1] for p in subset),
                    "stale",
                    "reject",
                    lambda c, s=subset: [c.put(p, c.inst.baseline[p]) for p in s],
                )
            )
    out.append(
        (
            "stale.everything",
            "stale",
            "reject",
            lambda c: [c.put(p, c.inst.baseline[p]) for p in (*targets, REGISTER)],
        )
    )
    out.append(
        (
            "stale.derived-only",
            "stale",
            "reject",
            lambda c: [c.put(p, c.inst.baseline[p]) for p in targets],
        )
    )
    out.append(
        (
            "stale.register-only",
            "stale",
            "reject",
            lambda c: c.put(REGISTER, c.inst.baseline[REGISTER]),
        )
    )
    return out


def consistent_files(inst: Inst, excluded: set[str]) -> dict[str, bytes]:
    """The register flagged and every derived file rebuilt for another exclusion set."""
    base = inst.baseline
    header, rows = models.csv_load(base[REGISTER].decode())
    valid = header.index("valid")
    for row in rows:
        row[valid] = "false" if row[0] in excluded else "true"
    register = models.csv_dump(header, rows)
    readings = growth.read_csv(register)
    config = json.loads(json.dumps(inst.task.config))
    static = {
        k: v
        for k, v in json.loads(base[METADATA].decode()).items()
        if k not in indep.DYNAMIC_METADATA
    }
    derived = growth.derive(
        readings,
        growth.read_csv(base["data/tray_map.csv"].decode()),
        growth.read_csv(base["data/sensor_log.csv"].decode()),
        config,
        static,
        inst.task.review_id,
    )
    files = {REGISTER: register.encode(), **{p: t.encode() for p, t in derived.items()}}
    truth = inst.task.derive(inst.task.rows, excluded)
    for path in inst.docs:
        lines = base[path].decode().split("\n")
        by_claim: dict[str, dict[str, str]] = {}
        for (claim_id, slot), value in truth[path].items():
            by_claim.setdefault(claim_id, {})[slot] = (
                f"{value:.3f}" if isinstance(value, Decimal) else str(value)
            )
        for index, line in enumerate(lines):
            match = models.CLAIM.fullmatch(line)
            if match and match[1] in by_claim:
                lines[index] = models.claim_line(inst.templates, match[1], by_claim[match[1]])
        files[path] = "\n".join(lines).encode()
    return files


def wrong_set_edits(inst: Inst, rng: random.Random) -> list[Edit]:
    truth = set(inst.task.invalid)
    rows = inst.task.rows
    alternatives = [set(v) for v in inst.ref["design"]["alternatives"].values()]
    pool = sorted(rows)
    candidates: list[tuple[str, set[str]]] = [(f"alt-{i}", s) for i, s in enumerate(alternatives)]
    if truth:
        ordered = sorted(truth)
        candidates += [("minus-one", truth - {ordered[0]}), ("minus-last", truth - {ordered[-1]})]
        candidates += [(f"plus-{r}", truth | {r}) for r in rng.sample(pool, 3) if r not in truth]
        candidates.append(("empty", set()))
    for i in range(6):
        candidates.append((f"random-{i}", set(rng.sample(pool, rng.randint(1, 9)))))
    window = inst.ref["design"]
    session_rows = {
        r
        for r, row in rows.items()
        if window["first_session"] <= row["session"] <= window["last_session"]
    }
    candidates += [
        ("whole-window", session_rows),
        (
            "decoy-only",
            {
                r
                for r, row in rows.items()
                if row["session"]
                in range(window["decoy_sessions"][0], window["decoy_sessions"][1] + 1)
            },
        ),
    ]
    out: list[Edit] = []
    for label, chosen in candidates:
        if chosen == truth:
            continue
        try:
            files = consistent_files(inst, chosen)
        except (ValueError, KeyError, indep.Reject):
            continue

        def apply(c: Cand, files=files) -> None:
            for path, data in files.items():
                c.put(path, data)

        out.append((f"wrong-set.{label}", "wrong-set", "reject", apply))
    return out


def catalog(inst: Inst, seed: int) -> list[Edit]:
    rng = random.Random(seed)
    out: list[Edit] = []
    for builder in (
        register_edits,
        included_edits,
        table_edits,
        stats_edits,
        metadata_edits,
        figure_edits,
        document_edits,
        config_edits,
        file_edits,
        stale_edits,
        wrong_set_edits,
    ):
        out += builder(inst, rng)
    return out


# ------------------------------------------------------------------------------ running mutants


def make_mutants(inst: Inst, seed: int, composites: int, triples: int) -> list[Mutant]:
    """Every single edit, then random pairs and triples of them."""
    singles = catalog(inst, seed)
    mutants: list[Mutant] = []
    for label, cls, expect, fn in singles:
        cand = Cand(inst)
        try:
            fn(cand)
        except (Skip, StopIteration):
            continue
        if not cand.ops and all(inst.solved.get(p) == d for p, d in cand.changed.items()):
            continue  # a no-op
        mutants.append(Mutant(label, cls, expect, cand))
    rng = random.Random(seed + 1)
    for size, count in ((2, composites), (3, triples)):
        made = 0
        attempts = 0
        while made < count and attempts < count * 4:
            attempts += 1
            picks = rng.sample(singles, size)
            cand = Cand(inst)
            try:
                for _, _, _, fn in picks:
                    fn(cand)
            except Exception:
                continue
            mutants.append(
                Mutant(
                    " & ".join(p[0] for p in picks),
                    "composite",
                    combine([p[2] for p in picks]),
                    cand,
                )
            )
            made += 1
    return mutants


def write_solved(inst: Inst, directory: Path) -> None:
    for path, data in inst.solved.items():
        models.write_bytes(directory / path, data)


def apply_mutant(directory: Path, cand: Cand) -> set[str]:
    """Write a mutant over the solved workspace; return every path that was touched."""
    touched: set[str] = set()
    for path, data in cand.changed.items():
        target = directory / path
        touched.add(path)
        if data is None:
            target.unlink(missing_ok=True)
        else:
            models.write_bytes(target, data)
    outside = directory.parent / "outside.txt"
    outside.write_text("- [claim:growth_n] Valid growth observations: 1.\n")
    for kind, path, argument in cand.ops:
        target = directory / path
        touched.add(path)
        if kind in ("symlink", "directory", "fifo"):
            _clear(target)
        if kind == "symlink":
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(outside if argument == "outside.txt" else argument)
        elif kind == "directory":
            target.mkdir()
        elif kind == "fifo":
            os.mkfifo(target)
        elif kind == "write":
            models.write_bytes(target, argument)
        elif kind == "hardlink":
            (directory / argument).hardlink_to(target)
            touched.add(argument)
        elif kind == "symlink-dir":
            moved = directory.parent / f"moved-{path}"
            _clear(moved)
            if target.is_dir() and not target.is_symlink():
                target.rename(moved)
                target.symlink_to(moved)
    return touched


def _clear(target: Path) -> None:
    """Remove a file, a link, a FIFO or a directory tree; never follow a link."""
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)


def restore(directory: Path, inst: Inst, touched: set[str]) -> None:
    for path in sorted(touched, key=len, reverse=True):
        _clear(directory / path)
    for path in touched:
        for solved_path, data in inst.solved.items():
            if solved_path == path or solved_path.startswith(path + "/"):
                models.write_bytes(directory / solved_path, data)
    for parent in ("scratch", "data", "docs"):
        _clear(directory.parent / f"moved-{parent}")
    _clear(directory / "scratch")
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        leaf = path.is_symlink() or not path.is_dir()
        if leaf and relative not in inst.solved:
            _clear(path)


# ------------------------------------------------------------------------------ byte-level mutants

TOKENS = (
    b"<", b">", b"&", b'"', b"'", b"{", b"}", b"[", b"]", b",", b"\n", b"\r", b" ", b"\t",
    b"\xff", b"\x00", b"NaN", b"1e999", b"-0", b"1_0", b"\xd9\xa1", b"<!DOCTYPE", b"]]>",
    b"xmlns", b"true", b"false", b"- [claim:", b"```", b"~~~", b"#", b"\xe2\x80\x8b", b"\xc2\xa0",
    b"higher", b"9" * 40,
)  # fmt: skip


def byte_mutant(inst: Inst, rng: random.Random) -> Mutant:
    cand = Cand(inst)
    names = []
    for _ in range(rng.choice((1, 1, 2, 3))):
        path = rng.choice(inst.paths)
        data = bytearray(cand.changed.get(path) or inst.solved[path])
        for _ in range(rng.choice((1, 2, 3))):
            if not data:
                break
            position = rng.randrange(len(data))
            operation = rng.choice(("flip", "insert", "delete", "token", "space", "digit", "swap"))
            if operation == "flip":
                data[position] = rng.randrange(256)
            elif operation == "insert":
                data[position:position] = bytes([rng.randrange(256)])
            elif operation == "delete":
                del data[position : position + rng.choice((1, 2, 5))]
            elif operation == "space":
                data[position:position] = rng.choice((b" ", b"\t", b"\n", b"\r\n", b"  "))
            elif operation == "digit":
                digits = [i for i, b in enumerate(data) if 48 <= b <= 57]
                if digits:
                    data[rng.choice(digits)] = rng.choice(b"0123456789")
            elif operation == "swap" and len(data) > 2:
                other = rng.randrange(len(data))
                data[position], data[other] = data[other], data[position]
            else:
                data[position:position] = rng.choice(TOKENS)
        cand.changed[path] = bytes(data)
        names.append(path)
    return Mutant("bytes:" + ",".join(names), "bytes", "unknown", cand)
