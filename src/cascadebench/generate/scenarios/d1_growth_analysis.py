"""Rebuild the growth results of the pot experiment from the readings register.

Usage, from the workspace directory:

    python3 analysis_growth.py [--review-id QA-123]

Reads data/readings.csv, data/tray_map.csv, data/sensor_log.csv, config/analysis.toml and
metadata.json. Writes results/included_readings.csv, results/growth_table.csv,
results/growth_stats.json, figures/growth.svg and metadata.json. It does not write the documents
under docs/: those are maintained by hand.

A reading is included when its valid flag is true, its record id is not listed in
[growth] exclude_records and its session is not listed in [growth] exclude_sessions. The offset
that data/sensor_log.csv records for the sensor of a reading is written next to the reading for
information. It is never applied to a measurement. Pass --review-id when readings are excluded
for the first time, so that metadata.json can name the review.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import tomllib
from fractions import Fraction
from pathlib import Path

TREATMENTS = ("control", "fertilizer_a", "fertilizer_b")
LABELS = {"control": "Control", "fertilizer_a": "Fertilizer A", "fertilizer_b": "Fertilizer B"}
INCLUDED_FIELDS = (
    "record_id",
    "session",
    "treatment",
    "tray",
    "sensor_id",
    "offset_mm",
    "growth_mm",
)
TABLE_FIELDS = ("treatment", "n", "mean_mm", "sd_mm", "se_mm", "difference_mm")
# Figure layout: 2 px per mm on an axis from 0 to 100 mm; the bars start at the x values below.
BAR_X = {"control": 80, "fertilizer_a": 220, "fertilizer_b": 360}
TICKS = (0, 20, 40, 60, 80, 100)


def csv_text(fields: tuple[str, ...], rows: list[dict]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def json_text(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def read_text(path: Path) -> str:
    # newline="" keeps every carriage return as it is, so that read_csv can refuse a lone one
    with path.open(encoding="utf-8", newline="") as stream:
        return stream.read()


def read_csv(text: str) -> list[dict[str, str]]:
    # A line ends with LF or CRLF: a carriage return is accepted only before a line feed. Spaces
    # and tabs at the end of a line are ignored and blank lines are skipped, exactly as the
    # automatic check reads a CSV file (FORMATS.md R1).
    if re.search("\r(?!\n)", text):
        raise ValueError("a carriage return must be followed by a line feed")
    stripped = (line.rstrip(" \t\r") for line in text.split("\n"))
    return list(csv.DictReader(line for line in stripped if line))  # a blank line is no row


def sensor_of(spans: dict[str, list[tuple[int, int, str]]], tray: str, session: int) -> str:
    """The sensor that the tray map assigns to a tray in a session (from/to are inclusive)."""
    hits = [s for first, last, s in spans.get(tray, []) if first <= session <= last]
    if len(hits) != 1:
        raise ValueError(f"tray {tray} has {len(hits)} sensors in session {session}")
    return hits[0]


def describe(values: list[int], ddof: int) -> tuple[int, Fraction, float, float]:
    """Count, mean (exact), standard deviation and standard error of the readings."""
    n = len(values)
    if n <= ddof:
        raise ValueError("a treatment needs more included readings than the degrees of freedom")
    mean = Fraction(sum(values), n)
    variance = sum((Fraction(v) - mean) ** 2 for v in values) / (n - ddof)
    sd = math.sqrt(float(variance))
    return n, mean, sd, sd / math.sqrt(n)


def draw(groups: dict[str, dict]) -> str:
    """The bar chart: bar = mean, error bar = mean plus and minus one standard deviation."""

    def y(value: float) -> str:
        return f"{240 - 2 * value:.3f}"

    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 500 300">',
        "  <title>Mean plant growth by treatment (error bars: sample sd)</title>",
        '  <text x="12" y="20">Mean growth (mm)</text>',
        '  <line x1="60" y1="35" x2="60" y2="240" stroke="black"/>',
        '  <line x1="60" y1="240" x2="445" y2="240" stroke="black"/>',
    ]
    for tick in TICKS:
        lines.append(f'  <text x="31" y="{240 - 2 * tick + 4}">{tick}</text>')
    for treatment in TREATMENTS:
        x = BAR_X[treatment]
        mean, sd = groups[treatment]["mean"], groups[treatment]["sd"]
        lines.append(
            f'  <rect data-treatment="{treatment}" data-mean-mm="{mean:.3f}" '
            f'x="{x}" y="{y(mean)}" width="60" height="{2 * mean:.3f}" fill="#265f63"/>'
        )
        lines.append(
            f'  <line data-role="errorbar" data-treatment="{treatment}" '
            f'data-lower="{mean - sd:.3f}" data-upper="{mean + sd:.3f}" '
            f'x1="{x + 30}" y1="{y(mean + sd)}" x2="{x + 30}" y2="{y(mean - sd)}" stroke="black"/>'
        )
        lines.append(
            f'  <text data-label="{treatment}" x="{x + 30}" y="265" '
            f'text-anchor="middle">{LABELS[treatment]}</text>'
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def derive(
    readings: list[dict[str, str]],
    tray_map: list[dict[str, str]],
    sensor_log: list[dict[str, str]],
    config: dict,
    metadata: dict,
    review_id: str | None = None,
) -> dict[str, str]:
    """The generated files of the growth branch, as text, keyed by workspace path."""
    growth = config["growth"]
    ddof = int(growth.get("ddof", 1))
    excluded_records = set(growth.get("exclude_records", []))
    excluded_sessions = {int(session) for session in growth.get("exclude_sessions", [])}
    spans: dict[str, list[tuple[int, int, str]]] = {}
    for row in tray_map:
        spans.setdefault(row["tray"], []).append(
            (int(row["from_session"]), int(row["to_session"]), row["sensor_id"])
        )
    offsets = {(int(row["session"]), row["sensor_id"]): int(row["offset_mm"]) for row in sensor_log}

    included: list[dict] = []
    excluded: list[str] = []
    for row in readings:
        if row["valid"] not in ("true", "false"):
            raise ValueError(f"{row['record_id']}: valid must be true or false")
        session = int(row["session"])
        if (
            row["valid"] == "true"
            and row["record_id"] not in excluded_records
            and session not in excluded_sessions
        ):
            sensor = sensor_of(spans, row["tray"], session)
            included.append(
                {
                    "record_id": row["record_id"],
                    "session": session,
                    "treatment": row["treatment"],
                    "tray": row["tray"],
                    "sensor_id": sensor,
                    "offset_mm": offsets[(session, sensor)],
                    "growth_mm": int(row["growth_mm"]),
                }
            )
        else:
            excluded.append(row["record_id"])
    included.sort(key=lambda item: item["record_id"])

    groups: dict[str, dict] = {}
    for treatment in TREATMENTS:
        values = [item["growth_mm"] for item in included if item["treatment"] == treatment]
        n, mean, sd, se = describe(values, ddof)
        groups[treatment] = {"n": n, "exact": mean, "mean": float(mean), "sd": sd, "se": se}
    table, contrasts = [], {}
    for treatment in TREATMENTS:
        group = groups[treatment]
        difference = group["exact"] - groups["control"]["exact"]
        table.append(
            {
                "treatment": treatment,
                "n": group["n"],
                "mean_mm": f"{group['mean']:.3f}",
                "sd_mm": f"{group['sd']:.3f}",
                "se_mm": f"{group['se']:.3f}",
                "difference_mm": f"{float(difference):.3f}",
            }
        )
        if treatment != "control":
            direction = "higher" if difference > 0 else "lower" if difference < 0 else "equal"
            contrasts[treatment] = {
                "difference_mm": round(float(difference), 6),
                "direction": direction,
            }
    stats = {
        "contrasts": contrasts,
        "ddof": ddof,
        "groups": {
            treatment: {
                "mean_mm": round(group["mean"], 6),
                "n": group["n"],
                "sd_mm": round(group["sd"], 6),
                "se_mm": round(group["se"], 6),
            }
            for treatment, group in groups.items()
        },
    }

    excluded.sort()
    if excluded and review_id is None:
        review_id = metadata.get("review_id")
        if not review_id:
            raise ValueError("Provide the review ID with --review-id when applying new exclusions.")
    record = {
        **{
            k: v
            for k, v in metadata.items()
            if k not in ("included_n", "excluded_ids", "review_id")
        },
        "included_n": len(included),
        "excluded_ids": excluded,
        "review_id": review_id if excluded else None,
    }
    return {
        "results/included_readings.csv": csv_text(INCLUDED_FIELDS, included),
        "results/growth_table.csv": csv_text(TABLE_FIELDS, table),
        "results/growth_stats.json": json_text(stats),
        "figures/growth.svg": draw(groups),
        "metadata.json": json_text(record),
    }


def rebuild(workspace: Path, review_id: str | None = None) -> None:
    def text(name: str) -> str:
        return read_text(workspace / name)

    config = tomllib.loads(text("config/analysis.toml"))
    metadata = json.loads(text("metadata.json"))
    outputs = derive(
        read_csv(text("data/readings.csv")),
        read_csv(text("data/tray_map.csv")),
        read_csv(text("data/sensor_log.csv")),
        config,
        metadata,
        review_id,
    )
    for name, content in outputs.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-id")
    rebuild(Path(__file__).resolve().parent, parser.parse_args().review_id)
