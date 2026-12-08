"""Rebuild the published fertilizer results from the retained observations."""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path

TREATMENTS = ("control", "fertilizer_a", "fertilizer_b")
LABELS = ("Control", "Fertilizer A", "Fertilizer B")


def json_text(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def draw(groups: dict) -> str:
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 500 300">',
        "  <title>Mean plant growth by treatment</title>",
        '  <text x="12" y="20">Mean growth (mm)</text>',
        '  <line x1="60" y1="35" x2="60" y2="240" stroke="black"/>',
        '  <line x1="60" y1="240" x2="445" y2="240" stroke="black"/>',
    ]
    for value in (0, 20, 40, 60):
        y = 240 - value * 3
        lines.append(f'  <text x="31" y="{y + 4}">{value}</text>')
    for x, treatment, label in zip((80, 220, 360), TREATMENTS, LABELS, strict=True):
        mean = groups[treatment]["mean_mm"]
        height = mean * 3
        lines.append(
            f'  <rect data-treatment="{treatment}" data-mean-mm="{mean:.3f}" '
            f'x="{x}" y="{240 - height:.3f}" width="60" height="{height:.3f}" fill="#265f63"/>'
        )
        lines.append(
            f'  <text data-label="{treatment}" x="{x + 30}" y="265" '
            f'text-anchor="middle">{label}</text>'
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def derive_artifacts(
    rows: list[dict[str, str]], metadata: dict, review_id: str | None = None
) -> dict[str, str]:
    groups = {}
    for treatment in TREATMENTS:
        retained = [
            int(row["growth_mm"])
            for row in rows
            if row["valid"] == "true" and row["treatment"] == treatment
        ]
        groups[treatment] = {
            "n": len(retained),
            "mean_mm": statistics.mean(retained),
            "sd_mm": statistics.stdev(retained),
        }

    contrasts = {}
    for treatment in TREATMENTS[1:]:
        difference = groups[treatment]["mean_mm"] - groups["control"]["mean_mm"]
        direction = "equal"
        if difference > 0:
            direction = "higher"
        elif difference < 0:
            direction = "lower"
        contrasts[treatment] = {"mean_difference_mm": difference, "direction": direction}

    excluded = sorted(row["record_id"] for row in rows if row["valid"] == "false")
    if excluded and review_id is None:
        review_id = metadata.get("review_id")
        if not review_id:
            raise ValueError("Provide the review ID with --review-id when applying new exclusions.")
    total = sum(group["n"] for group in groups.values())
    metadata = {
        **metadata,
        "included_n": total,
        "excluded_ids": excluded,
        "review_id": review_id if excluded else None,
    }

    report = ["# Fertilizer experiment report", "", f"Valid observations: {total}."]
    summary = ["# Fertilizer experiment summary", ""]
    for treatment, label in zip(TREATMENTS[1:], LABELS[1:], strict=True):
        group = groups[treatment]
        contrast = contrasts[treatment]
        mean = group["mean_mm"]
        difference = contrast["mean_difference_mm"]
        direction = contrast["direction"]
        report.append(
            f"{label}: mean {mean:.3f} mm (n={group['n']}), "
            f"{difference:.3f} mm versus control, {direction}."
        )
        relation = "equal to" if direction == "equal" else f"{direction} than"
        summary.append(f"{label}: {relation} control.")
    control = groups["control"]
    report.extend(
        [
            f"Control: mean {control['mean_mm']:.3f} mm (n={control['n']}).",
            "Scope: descriptive comparison of synthetic data.",
        ]
    )
    summary.append(f"Valid observations: {total}.")
    return {
        "statistics.json": json_text({"groups": groups, "contrasts": contrasts}),
        "metadata.json": json_text(metadata),
        "figure.svg": draw(groups),
        "report.md": "\n".join(report) + "\n",
        "summary.md": "\n".join(summary) + "\n",
    }


def rebuild(workspace: Path, review_id: str | None = None) -> None:
    metadata = json.loads((workspace / "metadata.json").read_text(encoding="utf-8"))
    with (workspace / "data.csv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))

    for name, text in derive_artifacts(rows, metadata, review_id).items():
        (workspace / name).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-id")
    rebuild(Path(__file__).resolve().parent, parser.parse_args().review_id)
