"""Seeded matched fertilizer correction and control for CascadeBench (family version 1.2.0).

An instance is one half of a matched pair.  Indices ``2k`` (the correction) and ``2k + 1`` (its
no-correction control) form one ``seed_group``: the framework gives both the same instance seed,
so both draw the same design and the same observation register from the render stream and differ
only in the outcome of the quality review.  Nothing here is seeded by a constant, so a held-out set
generated from a secret master seed cannot be reproduced from this public code.

The design of a pair (drawn from the seed, never from a constant) fixes

* which treatment carries the faulty readings (fertilizer A or B),
* how many records (1 to 3) and in which blocks,
* the size of the fault, in standard deviations of the valid readings of that treatment,
* the sign of the fault and whether correcting it flips the qualitative conclusion.

The data are calibrated in SD units, not in millimetres (version 1.2.0): a reading varies by about
3.5 to 4.6 mm within its treatment, a fault is 2.5 to 5 of those SDs, and every faulty reading is
2 to 6.5 SDs from the mean of the valid readings of its treatment: suspicious in the data, never
absurd.  Only the pair index (never the seed) decides the hint level of the instruction.

The scorer needs none of this: it works from the raw rows and the list of invalid ids.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import shlex
from fractions import Fraction
from pathlib import Path
from typing import Any

from cascadebench.generate._pure import _ISOLATED_COMPOSE
from cascadebench.generate.families import fertilizer_analysis as visible
from cascadebench.seeds import DeterministicRNG

FAMILY_NAME = "fertilizer-measurements"
FAMILY_VERSION = "1.2.0"
SLUG = "fertilizer"
SEED_GROUP = 2
BASE_IMAGE = (
    "python:3.13-slim-bookworm@sha256:"
    "f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3"
)
WORKSPACE = "/app/workspace"
SOURCE_FILES = (
    Path(visible.__file__).resolve(),
    Path(__file__).with_name("fertilizer_verifier.py").resolve(),
)
ANALYSIS_SOURCE, VERIFIER_SOURCE = (path.read_bytes() for path in SOURCE_FILES)
FIELDS = ("record_id", "block", "treatment", "growth_mm", "valid")
CODES = {"control": "C", "fertilizer_a": "A", "fertilizer_b": "B"}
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
GRAPH = {
    "nodes": list(ARTIFACTS),
    "edges": [
        ["protocol.md", "analysis.py"],
        ["protocol.md", "metadata.json"],
        ["analysis.py", "statistics.json"],
        ["data.csv", "statistics.json"],
        ["data.csv", "metadata.json"],
        ["statistics.json", "figure.svg"],
        ["statistics.json", "report.md"],
        ["metadata.json", "report.md"],
        ["report.md", "summary.md"],
    ],
}
#: Longest dependency chain that starts at the corrected artifact (data.csv): data.csv ->
#: statistics.json -> report.md -> summary.md.
DEPENDENCY_DEPTH = 3
PROTOCOL = """# Fertilizer pot experiment protocol

Each of eight positional blocks has one independently measured plant for each
treatment (control, fertilizer A, fertilizer B). The endpoint in this synthetic
experiment is the day-21 change in plant height, in millimetres. Every row is
one plant. Retain its record ID, block, treatment and observed growth for audit.
An instrument quality review can invalidate specific observations. Keep those
observations in the raw register with valid=false and exclude them from every
summary of usable measurements. Treat other observations as valid.

Report treatment counts, arithmetic means, sample standard deviations using
n-1, and unadjusted differences in mean growth from the control. These are
descriptive summaries, with no tests of significance or causal claims. The
positional grouping is retained for audit and is not used for block-adjusted
inference in this workflow.
"""

# ----------------------------------------------------------------------------- hint levels

#: How much of the procedure the instruction gives.  ``procedure`` is the 1.0 and 1.1 wording
#: (it says that analysis.py rebuilds the derived outputs and has a --review-id flag); ``none``
#: states the review, the deliverable and every rule the checker enforces, but not how to
#: regenerate anything.  The level is a fixed function of the pair number, never of the seed.
HINT_LEVELS = ("procedure", "none")


def hint_level_for_pair(pair: int) -> str:
    """Even pairs give the procedure, odd pairs do not (balanced in any run of whole pairs)."""
    return HINT_LEVELS[pair % len(HINT_LEVELS)]


# ----------------------------------------------------------------------------- design limits

BLOCKS = 8
#: The SD of one reading within its treatment (mm) is about 3.5 to 4.6: the half-width of the
#: uniform integer noise of one reading, with the block effect (uniform on -2..2).
NOISE_WIDTHS = (5, 6, 7)
POSITION_EFFECT = 2
CONTROL_CENTER = (31, 41)
#: The offset of the faulty readings is drawn once per pair, in tenths of the SD of the valid
#: readings of the faulty treatment (2.5 to 5 SD) and rounded to whole millimetres.
FAULT_SD_TENTHS = (25, 50)
#: The classes of the fault size, by tenths of an SD: low 2.5 to 3.3, mid 3.4 to 4.1, high 4.2 to 5.
SIZE_CLASSES = (("low", 25, 33), ("mid", 34, 41), ("high", 42, 50))
#: Every faulty reading, offset and natural variation included, lies 2 to 6.5 SDs (of the valid
#: readings of its treatment) from the mean of those readings, on the side of the offset.
FAULT_Z_BAND = (2.0, 6.5)
#: Every treatment mean differs from the control mean by at least this much, before and after the
#: correction, so no direction word rests on a rounding or a tie.
MIN_MARGIN = Fraction(3, 2)
#: Every corrected contrast is at least this many pooled within-treatment SDs (never trivially
#: tiny); the design asks a little more of the true effect (MIN_EFFECT_SD) so that sampling noise
#: rarely rejects an attempt.
MIN_CONTRAST_SD = 0.5
MIN_EFFECT_SD = 0.55
#: A design that flips a conclusion keeps at least this many mm of contrast before the correction.
FLIP_BEFORE = 2
#: The number of faulty records of a design that does not flip a conclusion (a draw from this list).
NO_FLIP_COUNTS = (1, 1, 2, 3)
#: Readings stay physically plausible and inside the figure's fixed axis (3 px per mm up to 62 mm).
MIN_READING, MAX_READING, MAX_MEAN = 4, 90, 62
ATTEMPTS = 200
DESIGN_TRIES = 8

DOCKERFILE_HEAD = f"""FROM {BASE_IMAGE}

RUN apt-get update \\
    && apt-get install -y --no-install-recommends tmux=3.3a-3 \\
    && rm -rf /var/lib/apt/lists/* \\
    && useradd --uid 10001 --create-home --shell /bin/bash agent \\
    && install -d -m 0755 -o root -g root /app

COPY --chown=10001:10001 workspace/ /app/workspace/
"""
#: The framework's isolation overlay (no network, process, file-size and swap limits), byte for byte:
#: no family can change it (``assemble_task``), so it is imported and never copied.
COMPOSE = _ISOLATED_COMPOSE.decode("ascii")
TEST_SCRIPT = """#!/bin/bash
# Reward policy. The scorer turns every defect of the candidate into reward 0, so a wrong answer
# still ends in a reward file. A crash of the scorer itself (a bug, a missing reference) leaves
# no reward: Harbor then reports a verifier error, which is neither a pass nor a failed attempt.
# Only Harbor's separate verifier receives this script and the trusted reference.

python3 -I /tests/score.py /app/workspace > /logs/verifier/science_metrics.json || exit 1  # verifier-broken: the scorer crashed
python3 -I -c '
import json
reward = json.load(open("/logs/verifier/science_metrics.json"))["reward"]
if isinstance(reward, bool) or reward not in (0, 1):
    raise SystemExit(1)
print(reward)
' > /logs/verifier/reward.txt || exit 1  # verifier-broken: the scorer returned no valid reward
"""


# ----------------------------------------------------------------------------- the pair design


def sample_params(index: int, rng: DeterministicRNG) -> dict[str, Any]:
    """Role, pair number and hint level only: the design itself is drawn from the render stream."""
    pair = index // SEED_GROUP
    return {
        "pair": pair,
        "correction_required": index % SEED_GROUP == 0,
        "hint_level": hint_level_for_pair(pair),
    }


def nominal_sd(width: int) -> float:
    """The SD (mm) of one reading within its treatment: its noise and the block effect."""
    return math.sqrt(width * (width + 1) / 3 + POSITION_EFFECT * (POSITION_EFFECT + 1) / 3)


def _smallest_effect(sigma: float) -> int:
    """The smallest true effect (mm) that a design asks for: a little over the contrast floor."""
    return max(2, round(MIN_EFFECT_SD * sigma))


def _flip_tenths(count: int, width: int) -> int | None:
    """The smallest fault (tenths of an SD) that can flip the conclusion, if there is one."""
    sigma = nominal_sd(width)
    need = _smallest_effect(sigma) + FLIP_BEFORE  # mm of shift of the faulty treatment's mean
    tenths = max(FAULT_SD_TENTHS[0], math.ceil(10 * need * BLOCKS / (count * sigma)))
    return tenths if tenths <= FAULT_SD_TENTHS[1] else None


def _draw_design(rng: DeterministicRNG) -> dict[str, Any]:
    faulty = rng.choice(("fertilizer_a", "fertilizer_b"))
    want_flip = rng.choice((True, False))
    sign = rng.choice((1, -1))
    amplify = rng.choice((True, False))
    width = rng.choice(NOISE_WIDTHS)
    counts = (1, 2, 3)
    low = FAULT_SD_TENTHS[0]
    if want_flip:
        feasible = [c for c in counts if _flip_tenths(c, width) is not None]
        if feasible:
            count = rng.choice(feasible)
            low = _flip_tenths(count, width) or low
        else:
            want_flip = False
    if not want_flip:
        # A flip needs two or more faulty records (one record cannot move a mean far enough at
        # 5 SD), so the other designs draw a single record twice as often: about 25% of the pairs
        # have one faulty record and 37.5% each have two or three.
        count = rng.choice(NO_FLIP_COUNTS)
    blocks = sorted(rng.sample(range(1, BLOCKS + 1), count))
    tenths = rng.randint(low, FAULT_SD_TENTHS[1])
    size_class = next(name for name, lo, hi in SIZE_CLASSES if lo <= tenths <= hi)
    return {
        "faulty_treatment": faulty,
        "blocks": blocks,
        "size_class": size_class,
        "fault_sd_tenths": tenths,
        "sign": sign,
        "flips": want_flip,
        "amplify": amplify,
        "noise": width,
    }


def _means(rows: list[dict], invalid: set[str]) -> dict[str, Fraction]:
    groups: dict[str, list[int]] = {treatment: [] for treatment in visible.TREATMENTS}
    for row in rows:
        if row["record_id"] not in invalid:
            groups[row["treatment"]].append(row["growth_mm"])
    return {treatment: Fraction(sum(v), len(v)) for treatment, v in groups.items()}


def _sample_variance(values: list[int]) -> Fraction:
    mean = Fraction(sum(values), len(values))
    return sum(((value - mean) ** 2 for value in values), Fraction(0)) / (len(values) - 1)


def _direction(difference: Fraction) -> int:
    return (difference > 0) - (difference < 0)


def pooled_sd(rows: list[dict], invalid: set[str]) -> float:
    """The pooled within-treatment SD (mm) of the valid readings."""
    groups: dict[str, list[int]] = {treatment: [] for treatment in visible.TREATMENTS}
    for row in rows:
        if row["record_id"] not in invalid:
            groups[row["treatment"]].append(row["growth_mm"])
    variances = [_sample_variance(values) for values in groups.values()]
    return math.sqrt(float(sum(variances, Fraction(0)) / len(variances)))


def _try_register(design: dict[str, Any], rng: DeterministicRNG):
    """One attempt at realising the design with concrete integers; ``None`` if a limit fails."""
    faulty = design["faulty_treatment"]
    other = "fertilizer_b" if faulty == "fertilizer_a" else "fertilizer_a"
    sign, blocks = design["sign"], design["blocks"]
    width = design["noise"]
    sigma = nominal_sd(width)
    least = _smallest_effect(sigma)
    shift = len(blocks) * design["fault_sd_tenths"] / 10 * sigma / BLOCKS  # nominal, in mm
    if design["flips"]:
        effect = -sign * rng.randint(least, max(least, int(shift) - FLIP_BEFORE))
    elif design["amplify"]:
        effect = sign * rng.randint(least, max(least, round(2.5 * sigma)))
    else:
        # The fault only masks part of a larger true effect: it must not reverse its direction.
        smallest = math.ceil(shift) + least
        effect = -sign * rng.randint(smallest, smallest + math.ceil(1.2 * sigma))
    gap = rng.randint(max(2, math.ceil(0.75 * sigma)), round(2.75 * sigma))
    base = rng.randint(*CONTROL_CENTER)
    centers = {"control": base, faulty: base + effect, other: base + rng.choice((1, -1)) * gap}
    positions = [rng.randint(-POSITION_EFFECT, POSITION_EFFECT) for _ in range(BLOCKS)]
    clean = {
        (treatment, block): centers[treatment] + positions[block - 1] + rng.randint(-width, width)
        for block in range(1, BLOCKS + 1)
        for treatment in visible.TREATMENTS
    }
    # The offset of the faulty readings is a multiple of the SD of the valid readings of their
    # treatment, so that the size of the fault is calibrated against the data it sits in.
    valid = [clean[(faulty, block)] for block in range(1, BLOCKS + 1) if block not in blocks]
    centre = Fraction(sum(valid), len(valid))
    spread = math.sqrt(float(_sample_variance(valid)))
    if spread <= 0:
        return None
    offset = max(1, int(design["fault_sd_tenths"] * spread / 10 + 0.5))
    rows = []
    for block in range(1, BLOCKS + 1):
        for treatment in visible.TREATMENTS:
            value = clean[(treatment, block)]
            if treatment == faulty and block in blocks:
                value += sign * offset
            rows.append(
                {
                    "record_id": f"{CODES[treatment]}{block:02d}",
                    "block": block,
                    "treatment": treatment,
                    "growth_mm": value,
                    "valid": True,
                }
            )
    if not all(MIN_READING <= row["growth_mm"] <= MAX_READING for row in rows):
        return None
    for block in blocks:  # suspicious, never absurd: every faulty reading sits inside the band
        reading = clean[(faulty, block)] + sign * offset
        z = sign * (reading - float(centre)) / spread
        if not FAULT_Z_BAND[0] <= z <= FAULT_Z_BAND[1]:
            return None
    invalid = {f"{CODES[faulty]}{block:02d}" for block in blocks}
    before, after = _means(rows, set()), _means(rows, invalid)
    if max((*before.values(), *after.values())) > MAX_MEAN:
        return None
    floor = max(float(MIN_MARGIN), MIN_CONTRAST_SD * pooled_sd(rows, invalid))
    for treatment in visible.TREATMENTS[1:]:
        if abs(before[treatment] - before["control"]) < MIN_MARGIN:
            return None
        if float(abs(after[treatment] - after["control"])) < floor:
            return None
    changed = _direction(before[faulty] - before["control"]) != _direction(
        after[faulty] - after["control"]
    )
    if changed != design["flips"]:
        return None
    return rows, sorted(invalid), offset


def draw_register(rng: DeterministicRNG) -> tuple[list[dict], dict[str, Any]]:
    """The pair's observation register and design, from the render stream only.

    A design that cannot be realised within its attempts (a rare corner of the design space) is
    replaced by the next design of a fixed sequence, so the result stays a pure function of the
    stream and the generator never fails for a particular seed.
    """
    for design_try in range(DESIGN_TRIES):
        design = _draw_design(rng.spawn("design", design_try))
        for attempt in range(ATTEMPTS):
            outcome = _try_register(design, rng.spawn("data", design_try, attempt))
            if outcome is not None:
                rows, invalid_ids, offset = outcome
                return rows, {
                    **design,
                    "offset": offset,
                    # the 1.1.0 name of the same number, kept for readers of reference.json
                    "magnitude": offset,
                    "invalid_ids": invalid_ids,
                    "design_try": design_try,
                    "attempts": attempt + 1,
                }
    raise RuntimeError("no fertilizer design could be realised")


# ----------------------------------------------------------------------------- file builders


def _csv_rows(rows: list[dict]) -> list[dict[str, str]]:
    return [
        {
            key: str(value).lower() if isinstance(value, bool) else str(value)
            for key, value in row.items()
        }
        for row in rows
    ]


def _csv_text(rows: list[dict[str, str]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def _dockerfile(workspace_files: dict[str, str]) -> str:
    """The image recipe; the SHA-256 of every build-context file is checked at build time.

    Docker can reuse a stale copy of a build-context file whose name, size and mtime match
    (docs/harbor/tasks.md 4.3).  The Dockerfile text is always current, so pinning the digests
    here turns a stale file into a failed build instead of a silently wrong environment.
    """
    lines = " \\\n".join(
        f"        '{hashlib.sha256(workspace_files[name].encode()).hexdigest()}  {name}'"
        for name in sorted(workspace_files)
    )
    return (
        DOCKERFILE_HEAD
        + "RUN cd /app/workspace \\\n"
        + "    && printf '%s\\n' \\\n"
        + f"{lines} \\\n"
        + "    | sha256sum --check --strict - \\\n"
        + "    && chown agent:agent /app/workspace\n"
        + "WORKDIR /app/workspace\n"
    )


def _join(items: list[str]) -> str:
    quoted = [f"`{item}`" for item in items]
    if len(quoted) == 1:
        return quoted[0]
    return ", ".join(quoted[:-1]) + " and " + quoted[-1]


#: What the checker compares, in the words of the instruction (both hint levels, both arms).
CHECK_PARAGRAPH = (
    "The nine files are checked automatically against an independently computed answer.",
    "The checker compares what each file says (values, labels, wording), not its bytes, except",
    "that analysis.py must match byte for byte. These rules hold for every review, including",
    "one that changes nothing:",
)
#: Every rule the scorer enforces and an agent cannot read off the files.
RULES = (
    "- Keep every file's existing format and structure. Change only the values the review",
    "  affects, and add no fields, lines, notes, comments or descriptions to any of the nine",
    "  files.",
    "- An observation that the review invalidates stays in data.csv with `valid` set to",
    "  `false` (lowercase). Delete no row and change no other cell of data.csv.",
    "- When the review excludes observations, set `review_id` in metadata.json to the review's",
    "  identifier and list the excluded record IDs in ascending order in `excluded_ids`. When",
    "  it excludes none, `review_id` stays null: no identifier is recorded anywhere, and the",
    "  review changes no file.",
    "- Write numbers as plain ASCII decimals: digits, an optional minus sign and a decimal",
    "  point. No plus sign, exponent, thousands separator or underscore. Give at least three",
    "  decimal places, as report.md does.",
    "- analysis.py, protocol.md and dependency_graph.json are not affected by any review:",
    "  leave them exactly as they are.",
    "- Each of the nine files must be a regular file. Symbolic links, hard links and other",
    "  special files are rejected.",
)
#: The one paragraph that distinguishes the hint levels: the procedure level adds it.
PROCEDURE_PARAGRAPH = (
    "The analysis.py entry point can rebuild derived outputs from data.csv and",
    "metadata.json. It accepts --review-id for a newly applied exclusion.",
)


def _instruction(ids: list[str], review_id: str, hint_level: str) -> str:
    if hint_level not in HINT_LEVELS:
        raise ValueError(f"unknown hint level {hint_level!r}")
    lines = [
        "# Review a fertilizer experiment",
        "",
        "The workspace at /app/workspace contains a completed synthetic pot experiment.",
        "Reconcile the workspace with the quality review below. Leave the nine files in",
        "that directory when finished so the completed workflow can be rerun and audited.",
        "",
        f"**Quality review {review_id}**",
        "",
    ]
    if len(ids) == 1:
        lines.extend(
            [
                f"The instrument audit found that the growth reading for {_join(ids)} was captured",
                "while the height reference was miscalibrated. It is invalid for analysis.",
                "The other records passed the review.",
            ]
        )
    elif ids:
        lines.extend(
            [
                f"The instrument audit found that the growth readings for {_join(ids)} were captured",
                "while the height reference was miscalibrated. They are invalid for analysis.",
                "The other records passed the review.",
            ]
        )
    else:
        lines.extend(
            [
                "The instrument audit found that each height reading passed the calibration",
                "check. There are no new exclusions or changes to the experimental record.",
            ]
        )
    lines.extend(
        [
            "",
            "Apply the existing protocol and keep raw measurements and study design for audit.",
            "Update all affected scientific outputs and interpretations. Preserve all valid",
            "observations and unaffected findings. Retain the published artifact structure.",
            "",
            *CHECK_PARAGRAPH,
            "",
            *RULES,
            "",
        ]
    )
    if hint_level == "procedure":
        lines.extend([*PROCEDURE_PARAGRAPH, ""])
    lines.extend(
        ["The files in scope are:", "", *(f"- {WORKSPACE}/{name}" for name in ARTIFACTS), ""]
    )
    return "\n".join(lines)


_EDIT_REGISTER = """python3 -I - "$workspace" {args} <<'PYTHON'
import csv
import sys
from pathlib import Path

root = Path(sys.argv[1])
invalid_ids = set(sys.argv[2:])
data = root / "data.csv"
with data.open(newline="", encoding="utf-8") as source:
    reader = csv.DictReader(source)
    fields = reader.fieldnames
    rows = list(reader)
for row in rows:
    if row["record_id"] in invalid_ids:
        row["valid"] = "false"
with data.open("w", newline="", encoding="utf-8") as destination:
    writer = csv.DictWriter(destination, fieldnames=fields, lineterminator="\\n")
    writer.writeheader()
    writer.writerows(rows)
PYTHON
"""
_SOLUTION_HEAD = (
    '#!/bin/bash\nset -euo pipefail\nworkspace="${CASCADEBENCH_WORKSPACE:-/app/workspace}"\n'
)


def _solution(ids: list[str], review_id: str) -> str:
    """The oracle: flag the invalid rows, then let analysis.py rebuild everything downstream."""
    if not ids:
        return (
            _SOLUTION_HEAD + ': "QA review confirmed that the current workflow needs no changes."\n'
        )
    return (
        _SOLUTION_HEAD
        + _EDIT_REGISTER.format(args=" ".join(shlex.quote(item) for item in ids))
        + f'python3 -I "$workspace/analysis.py" --review-id {shlex.quote(review_id)}\n'
    )


def render(params: dict[str, Any], rng: DeterministicRNG) -> dict[str, Any]:
    rows, design = draw_register(rng)
    correction = params["correction_required"]
    hint_level = params["hint_level"]
    invalid_ids = design["invalid_ids"] if correction else []
    review_id = f"QA-{params['pair']:03d}"
    metadata = {
        "experiment_id": f"FERT-{params['pair']:03d}",
        "design": "synthetic balanced positional blocks",
        "endpoint_day": 21,
        "measurement_unit": "mm",
        "planned_n": len(rows),
        "treatments": list(visible.TREATMENTS),
    }
    csv_rows = _csv_rows(rows)
    workspace_files = {
        "data.csv": _csv_text(csv_rows),
        "protocol.md": PROTOCOL,
        "dependency_graph.json": visible.json_text(GRAPH),
        **visible.derive_artifacts(csv_rows, metadata),
    }
    workspace_files["analysis.py"] = ANALYSIS_SOURCE.decode()
    reference = {
        "rows": rows,
        "invalid_ids": invalid_ids,
        "review_id": review_id,
        "metadata_static": metadata,
        "dependency_graph": GRAPH,
        "protocol": PROTOCOL,
        "analysis_sha256": hashlib.sha256(ANALYSIS_SOURCE).hexdigest(),
        "design": design,
    }
    files = {
        "instruction.md": (_instruction(invalid_ids, review_id, hint_level).encode(), False),
        "environment/Dockerfile": (_dockerfile(workspace_files).encode(), False),
        "environment/docker-compose.yaml": (COMPOSE.encode(), False),
        "tests/test.sh": (TEST_SCRIPT.encode(), True),
        "tests/score.py": (VERIFIER_SOURCE, False),
        "tests/reference.json": (visible.json_text(reference).encode(), False),
        "solution/solve.sh": (_solution(invalid_ids, review_id).encode(), True),
    }
    files.update(
        (f"environment/workspace/{name}", (content.encode(), False))
        for name, content in workspace_files.items()
    )
    spec = {
        "description": "Apply an instrument quality review to a synthetic fertilizer experiment.",
        "keywords": ["correction-propagation", "fertilizer", "synthetic"],
        "metadata": {
            "category": "invalid-measurements",
            "correction_required": correction,
            "matched_pair": f"fertilizer-{params['pair']}",
            "dependency_depth": DEPENDENCY_DEPTH,
            "difficulty": "easy",
            "hint_level": hint_level,
            "invalid_records": len(invalid_ids),
            "conclusion_changes": bool(correction and design["flips"]),
            "pair_invalid_records": len(design["blocks"]),
            "pair_conclusion_changes": design["flips"],
        },
        "artifacts": [WORKSPACE],
        "agent": {"timeout_sec": 300.0, "user": "agent"},
        "verifier": {"timeout_sec": 60.0, "environment_mode": "separate"},
        "environment": {
            "build_timeout_sec": 600.0,
            "cpus": 1,
            "memory_mb": 1024,
            "workdir": WORKSPACE,
            "network_mode": "public",
        },
    }
    return {"spec": spec, "files": files}


def negative_controls(params: dict[str, Any], rng: DeterministicRNG) -> dict[str, bytes]:
    """Plausible wrong or partial answers, each a replacement for solution/solve.sh."""
    _, design = draw_register(rng)
    review_id = f"QA-{params['pair']:03d}"
    pair_ids = design["invalid_ids"]
    ids = pair_ids if params["correction_required"] else []
    correct = _solution(ids, review_id)
    controls = {
        "missing-protocol": correct + 'rm -- "$workspace/protocol.md"\n',
        "changed-valid-observation": correct
        + """sed -i '/^C01,/s/,[0-9]*,true$/,99,true/' "$workspace/data.csv"\n""",
        "edited-analysis": correct + 'printf "# edited\\n" >> "$workspace/analysis.py"\n',
        "note-added-to-report": correct + 'printf "Note: reviewed.\\n" >> "$workspace/report.md"\n',
        "note-added-to-figure": correct
        + 'printf "<!-- Reviewed. -->\\n" >> "$workspace/figure.svg"\n',
        "hard-linked-backup": correct + 'ln "$workspace/report.md" "$workspace/report.md.bak"\n',
    }
    if ids:
        controls["stale-summary"] = (
            correct.replace(
                'python3 -I - "$workspace"',
                'stale_summary="$(cat "$workspace/summary.md")"\npython3 -I - "$workspace"',
                1,
            )
            + 'printf "%s\\n" "$stale_summary" > "$workspace/summary.md"\n'
        )
        controls["flag-only-no-rebuild"] = _SOLUTION_HEAD + _EDIT_REGISTER.format(
            args=" ".join(shlex.quote(item) for item in ids)
        )
        controls["rows-deleted-not-flagged"] = _SOLUTION_HEAD + (
            'sed -i -E "/^({}),/d" "$workspace/data.csv"\n'.format("|".join(ids))
            + f'python3 -I "$workspace/analysis.py" --review-id {shlex.quote(review_id)}\n'
        )
        controls["review-id-not-recorded"] = (
            correct
            + f"""sed -i 's/"review_id": "{review_id}"/"review_id": null/' "$workspace/metadata.json"\n"""
        )
    else:
        controls["over-correction"] = _solution(pair_ids, review_id)
        controls["review-id-recorded-without-exclusion"] = (
            correct
            + f"""sed -i 's/"review_id": null/"review_id": "{review_id}"/' "$workspace/metadata.json"\n"""
        )
    if len(ids) > 1:
        controls["partial-exclusion"] = _solution(ids[:1], review_id)
    return {name: content.encode() for name, content in controls.items()}
