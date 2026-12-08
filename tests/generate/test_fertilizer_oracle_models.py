"""Independent ground truth and renderers for the fertilizer differential test.

A test-library module (no tests of its own): test_fertilizer_differential.py uses it.

Everything here is written from the task description (instruction, protocol and the
visible workspace formats), not from fertilizer_verifier.py.  Ground truth uses exact
fractions and decimals.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import random
from decimal import Context, Decimal, localcontext
from fractions import Fraction

TREAT = ("control", "fertilizer_a", "fertilizer_b")
LABEL = {"control": "Control", "fertilizer_a": "Fertilizer A", "fertilizer_b": "Fertilizer B"}
CODE = {"control": "C", "fertilizer_a": "A", "fertilizer_b": "B"}
CSV_HEAD = ["record_id", "block", "treatment", "growth_mm", "valid"]
ARTIFACTS = (
    "data.csv",
    "analysis.py",
    "statistics.json",
    "figure.svg",
    "report.md",
    "summary.md",
    "metadata.json",
    "protocol.md",
    "dependency_graph.json",
)
DOWNSTREAM = ("statistics.json", "figure.svg", "report.md", "summary.md", "metadata.json")


def dec_sqrt(value: Fraction) -> Decimal:
    with localcontext(Context(prec=60)):
        return (Decimal(value.numerator) / Decimal(value.denominator)).sqrt()


def build_truth(rows, invalid, review_id, static):
    """rows: list of (record_id, block, treatment, growth); invalid: set of record ids."""
    flags = {rid: rid not in invalid for rid, _b, _t, _g in rows}
    groups = {}
    for treatment in TREAT:
        xs = [Fraction(g) for rid, _b, t, g in rows if t == treatment and flags[rid]]
        n = len(xs)
        mean = sum(xs, Fraction(0)) / n
        var = sum(((x - mean) ** 2 for x in xs), Fraction(0)) / (n - 1)
        groups[treatment] = {"n": n, "mean": mean, "sd": dec_sqrt(var)}
    contrasts = {}
    for treatment in TREAT[1:]:
        diff = groups[treatment]["mean"] - groups["control"]["mean"]
        direction = "higher" if diff > 0 else "lower" if diff < 0 else "equal"
        contrasts[treatment] = {"diff": diff, "direction": direction}
    excluded = sorted(rid for rid, ok in flags.items() if not ok)
    total = sum(flags.values())
    meta = dict(static)
    meta.update(included_n=total, excluded_ids=excluded, review_id=review_id if excluded else None)
    return {
        "rows": [list(r) for r in rows],
        "flags": flags,
        "groups": groups,
        "contrasts": contrasts,
        "meta": meta,
        "total": total,
        "excluded": excluded,
    }


def view(truth):
    """A plain, mutable description of what every artifact should say."""
    return {
        "rows": [
            {
                "record_id": rid,
                "block": str(b),
                "treatment": t,
                "growth_mm": str(g),
                "valid": "true" if truth["flags"][rid] else "false",
            }
            for rid, b, t, g in truth["rows"]
        ],
        "groups": {
            t: {"n": g["n"], "mean": float(g["mean"]), "sd": float(g["sd"])}
            for t, g in truth["groups"].items()
        },
        "contrasts": {
            t: {"diff": float(c["diff"]), "direction": c["direction"]}
            for t, c in truth["contrasts"].items()
        },
        "meta": copy.deepcopy(truth["meta"]),
        "total": truth["total"],
        "report": {
            "title": "# Fertilizer experiment report",
            "scope": "Scope: descriptive comparison of synthetic data.",
            "total": truth["total"],
            "means": {t: float(g["mean"]) for t, g in truth["groups"].items()},
            "ns": {t: g["n"] for t, g in truth["groups"].items()},
            "diffs": {t: float(c["diff"]) for t, c in truth["contrasts"].items()},
            "dirs": {t: c["direction"] for t, c in truth["contrasts"].items()},
        },
        "summary": {
            "title": "# Fertilizer experiment summary",
            "total": truth["total"],
            "dirs": {t: c["direction"] for t, c in truth["contrasts"].items()},
        },
        "svg": {
            "means": {t: float(g["mean"]) for t, g in truth["groups"].items()},
            "data_means": {t: float(g["mean"]) for t, g in truth["groups"].items()},
            "title": "Mean plant growth by treatment",
            "ylabel": "Mean growth (mm)",
            "labels": dict(LABEL),
        },
    }


# ----------------------------------------------------------------------------- renderers


def render_csv(
    v, eol="\n", quote=False, final_newline=True, order=None, valid_true="true", valid_false="false"
):
    rows = list(v["rows"])
    if order is not None:
        rows = [rows[i] for i in order]
    out = io.StringIO(newline="")
    quoting = csv.QUOTE_ALL if quote else csv.QUOTE_MINIMAL
    writer = csv.writer(out, lineterminator=eol, quoting=quoting)
    writer.writerow(CSV_HEAD)
    for r in rows:
        valid = valid_true if r["valid"] == "true" else valid_false
        writer.writerow([r["record_id"], r["block"], r["treatment"], r["growth_mm"], valid])
    text = out.getvalue()
    if not final_newline:
        text = text[: -len(eol)]
    return text.encode()


def _num(x, style):
    if style == "repr":
        return x
    return x


def stats_object(v, num="float"):
    def conv(x):
        if num == "int_if_integral" and float(x).is_integer():
            return int(x)
        return float(x)

    groups = {
        t: {"n": g["n"], "mean_mm": conv(g["mean"]), "sd_mm": float(g["sd"])}
        for t, g in v["groups"].items()
    }
    contrasts = {
        t: {"mean_difference_mm": conv(c["diff"]), "direction": c["direction"]}
        for t, c in v["contrasts"].items()
    }
    return {"groups": groups, "contrasts": contrasts}


def dump_json(
    obj, indent=2, sort_keys=True, eol="\n", final_newline=True, ensure_ascii=True, separators=None
):
    text = json.dumps(
        obj, indent=indent, sort_keys=sort_keys, ensure_ascii=ensure_ascii, separators=separators
    )
    if eol != "\n":
        text = text.replace("\n", eol)
    if final_newline:
        text += eol
    return text.encode()


def metadata_object(v):
    return copy.deepcopy(v["meta"])


def _fmt3(x):
    return f"{x:.3f}"


def report_lines(v, fmt=_fmt3):
    r = v["report"]
    lines = [r["title"], "", f"Valid observations: {r['total']}."]
    for t in TREAT[1:]:
        lines.append(
            f"{LABEL[t]}: mean {fmt(r['means'][t])} mm (n={r['ns'][t]}), "
            f"{fmt(r['diffs'][t])} mm versus control, {r['dirs'][t]}."
        )
    lines.append(f"Control: mean {fmt(r['means']['control'])} mm (n={r['ns']['control']}).")
    lines.append(r["scope"])
    return lines


def summary_lines(v):
    s = v["summary"]
    lines = [s["title"], ""]
    for t in TREAT[1:]:
        relation = "equal to" if s["dirs"][t] == "equal" else f"{s['dirs'][t]} than"
        lines.append(f"{LABEL[t]}: {relation} control.")
    lines.append(f"Valid observations: {s['total']}.")
    return lines


def render_md(
    lines,
    eol="\n",
    trail="",
    inner="",
    blank_between=False,
    final_newline=True,
    order=None,
    bullet="",
    bom=False,
):
    body = [ln for ln in lines]
    head = body[:2]
    rest = [ln for ln in body[2:]]
    if order is not None:
        rest = [rest[i] for i in order]
    out = list(head)
    for ln in rest:
        text = ln
        if inner:
            text = text.replace(" ", inner)
        out.append(bullet + text + trail)
        if blank_between:
            out.append("")
    text = eol.join(out)
    if final_newline:
        text += eol
    data = text.encode()
    if bom:
        data = b"\xef\xbb\xbf" + data
    return data


def render_svg(
    v,
    quote='"',
    attr_order=None,
    xml_decl=False,
    comment=False,
    desc=False,
    indent="  ",
    eol="\n",
    fmt=None,
    selfclose=True,
    extra_group=False,
    seed=0,
    final_newline=True,
    num_style="plain",
):
    s = v["svg"]
    rng = random.Random(seed)

    def n(x, digits=None):
        if fmt is not None:
            return fmt(x)
        if num_style == "float":
            return repr(float(x))
        return f"{x:.3f}".rstrip("0").rstrip(".") if digits is None else f"{x:.{digits}f}"

    def attrs(pairs):
        pairs = list(pairs)
        if attr_order == "reverse":
            pairs.reverse()
        elif attr_order == "shuffle":
            rng.shuffle(pairs)
        return " ".join(f"{k}={quote}{val}{quote}" for k, val in pairs)

    def el(tag, pairs, text=None):
        a = attrs(pairs)
        if text is None:
            return f"<{tag} {a}/>" if selfclose else f"<{tag} {a}></{tag}>"
        return f"<{tag} {a}>{text}</{tag}>"

    lines = []
    if xml_decl:
        lines.append('<?xml version="1.0" encoding="UTF-8"?>')
    lines.append(
        f"<svg {attrs([('xmlns', 'http://www.w3.org/2000/svg'), ('viewBox', '0 0 500 300')])}>"
    )
    if comment:
        lines.append(indent + "<!-- generated figure -->")
    lines.append(indent + f"<title>{s['title']}</title>")
    if desc:
        lines.append(indent + "<desc>Bar chart of mean growth.</desc>")
    lines.append(indent + el("text", [("x", "12"), ("y", "20")], s["ylabel"]))
    lines.append(
        indent
        + el("line", [("x1", "60"), ("y1", "35"), ("x2", "60"), ("y2", "240"), ("stroke", "black")])
    )
    lines.append(
        indent
        + el(
            "line", [("x1", "60"), ("y1", "240"), ("x2", "445"), ("y2", "240"), ("stroke", "black")]
        )
    )
    for value in (0, 20, 40, 60):
        y = 240 - value * 3
        lines.append(indent + el("text", [("x", "31"), ("y", str(y + 4))], str(value)))
    if extra_group:
        lines.append(indent + "<g>")
    for x, t in zip((80, 220, 360), TREAT, strict=True):
        mean = s["means"][t]
        height = mean * 3
        lines.append(
            indent
            + el(
                "rect",
                [
                    ("data-treatment", t),
                    (
                        "data-mean-mm",
                        n(s["data_means"][t], 3) if fmt is None else fmt(s["data_means"][t]),
                    ),
                    ("x", str(x)),
                    ("y", n(240 - height, 3)),
                    ("width", "60"),
                    ("height", n(height, 3)),
                    ("fill", "#265f63"),
                ],
            )
        )
        lines.append(
            indent
            + el(
                "text",
                [("data-label", t), ("x", str(x + 30)), ("y", "265"), ("text-anchor", "middle")],
                s["labels"][t],
            )
        )
    if extra_group:
        lines.append(indent + "</g>")
    lines.append("</svg>")
    text = eol.join(lines)
    if final_newline:
        text += eol
    return text.encode()


def reference_render(v):
    """The 'house style' bytes of every derived artifact (what analysis.py is documented to write)."""
    return {
        "data.csv": render_csv(v),
        "statistics.json": dump_json(stats_object(v)),
        "metadata.json": dump_json(metadata_object(v)),
        "figure.svg": render_svg(v),
        "report.md": render_md(report_lines(v)),
        "summary.md": render_md(summary_lines(v)),
    }
