"""Rebuild the survival results of the pot experiment from the plant register.

Usage, from the workspace directory:

    python3 analysis_survival.py

Reads data/survival.csv and config/analysis.toml and writes results/survival_stats.json and
figures/survival.svg. This branch is independent of the growth branch: it never reads the
readings register, the tray map or the sensor log, and the setting [survival] decimals is the only
part of the shared configuration that it uses. Running it twice, or on unchanged inputs, writes the
same bytes.
"""

from __future__ import annotations

import csv
import json
import re
import tomllib
from fractions import Fraction
from pathlib import Path

TREATMENTS = ("control", "fertilizer_a", "fertilizer_b")
LABELS = {"control": "Control", "fertilizer_a": "Fertilizer A", "fertilizer_b": "Fertilizer B"}
BAR_X = {"control": 80, "fertilizer_a": 220, "fertilizer_b": 360}


def json_text(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def read_text(path: Path) -> str:
    # newline="" keeps every carriage return as it is, so that read_csv can refuse a lone one
    with path.open(encoding="utf-8", newline="") as stream:
        return stream.read()


def read_csv(text: str) -> list[dict[str, str]]:
    # A line ends with LF or CRLF: a carriage return is accepted only before a line feed. Spaces
    # and tabs at the end of a line are ignored and blank lines are skipped, as in
    # analysis_growth.py and as the automatic check reads a CSV file (FORMATS.md R1).
    if re.search("\r(?!\n)", text):
        raise ValueError("a carriage return must be followed by a line feed")
    stripped = (line.rstrip(" \t\r") for line in text.split("\n"))
    return list(csv.DictReader(line for line in stripped if line))  # a blank line is no row


def derive(plants: list[dict[str, str]], config: dict) -> dict[str, str]:
    decimals = int(config["survival"]["decimals"])
    groups: dict[str, dict] = {}
    for treatment in TREATMENTS:
        flags = [int(p["survived"]) for p in plants if p["treatment"] == treatment]
        if not flags or any(flag not in (0, 1) for flag in flags):
            raise ValueError(f"{treatment}: survived must be 0 or 1")
        groups[treatment] = {"n": len(flags), "survivors": sum(flags)}
    rates = {t: Fraction(g["survivors"], g["n"]) for t, g in groups.items()}
    stats = {
        "contrasts": {
            t: {
                "difference": round(float(rates[t] - rates["control"]), decimals),
                "direction": "higher"
                if rates[t] > rates["control"]
                else "lower"
                if rates[t] < rates["control"]
                else "equal",
            }
            for t in TREATMENTS[1:]
        },
        "decimals": decimals,
        "groups": {
            t: {"n": g["n"], "rate": round(float(rates[t]), decimals), "survivors": g["survivors"]}
            for t, g in groups.items()
        },
    }
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 500 300">',
        "  <title>Survival rate by treatment</title>",
        '  <text x="12" y="20">Survival rate (percent)</text>',
        '  <line x1="60" y1="35" x2="60" y2="240" stroke="black"/>',
        '  <line x1="60" y1="240" x2="445" y2="240" stroke="black"/>',
    ]
    for t in TREATMENTS:
        percent = float(rates[t]) * 100
        lines.append(
            f'  <rect data-treatment="{t}" data-rate-percent="{percent:.3f}" '
            f'x="{BAR_X[t]}" y="{240 - 2 * percent:.3f}" width="60" height="{2 * percent:.3f}" '
            'fill="#7a4e2d"/>'
        )
        lines.append(
            f'  <text data-label="{t}" x="{BAR_X[t] + 30}" y="265" '
            f'text-anchor="middle">{LABELS[t]}</text>'
        )
    lines.append("</svg>")
    return {
        "results/survival_stats.json": json_text(stats),
        "figures/survival.svg": "\n".join(lines) + "\n",
    }


def rebuild(workspace: Path) -> None:
    config = tomllib.loads(read_text(workspace / "config" / "analysis.toml"))
    text = read_text(workspace / "data" / "survival.csv")
    outputs = derive(read_csv(text), config)
    for name, content in outputs.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    rebuild(Path(__file__).resolve().parent)
