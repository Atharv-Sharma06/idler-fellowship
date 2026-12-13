"""Run extra seeded mutations after the previous independent reward differential."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest
import rev_engine_m4b_scorer as independent
from rev_engine_scorer import FIGURE
from test_review_engine_m4_contract import generated, solve
from test_review_engine_m4_parity import padded_title_with_description

from cascadebench.generate.engine.scorer import score_instance

EXPORT = independent.EXPORT
REPORT = "docs/growth_report.md"
REGISTER = "data/readings.csv"
TABLE = "results/growth_table.csv"
STATS = "results/growth_stats.json"
METADATA = "metadata.json"
LIMIT = 128 * 1024
LARGE_LIMIT = 512 * 1024


def reversed_body(text):
    header, *rows = text.splitlines()
    return "\n".join([header, *rows[::-1], ""])


def inherited_stroke(text):
    axis = re.search(r'<line [^>]*stroke="([^"]+)"[^>]*/>', text)
    assert axis
    line = axis[0].replace(f' stroke="{axis[1]}"', "")
    return text.replace(axis[0], f'<g stroke="{axis[1]}">{line}</g>', 1)


def clip_tick_labels(figure):
    return re.sub(
        r'<text x="[^"]+" (y="[^"]+")>([0-9]+)</text>',
        r'<text x="0" text-anchor="end" \1>\2</text>',
        figure,
    )


def size_cases(candidate):
    formats = (candidate / "FORMATS.md").read_text()
    for path in (REGISTER, REPORT):
        solved = (candidate / path).read_bytes()
        limit = LARGE_LIMIT if f"\x60{path}\x60 may be up to 512 KiB" in formats else LIMIT
        filled = solved + b"\n" * (limit - len(solved))
        yield path, "size boundary", filled
        yield path, "one byte over limit", filled + b"\n"


def extra_cases(candidate, correction):
    for path in (
        FIGURE,
        REPORT,
        REGISTER,
        STATS,
        TABLE,
        EXPORT,
        independent.README,
        independent.METHODS,
    ):
        target = candidate / path
        if not target.is_file():
            continue
        old = target.read_bytes()
        yield path, "BOM", b"\xef\xbb\xbf" + old
        yield path, "invalid UTF-8", old + b"\xff"
        yield path, "CRLF", old.replace(b"\n", b"\r\n")
    if not correction:
        return
    for path in (REGISTER, TABLE, EXPORT):
        target = candidate / path
        if not target.is_file():
            continue
        text = target.read_text()
        yield path, "row order", reversed_body(text).encode()
        yield path, "duplicate row", (text + text.splitlines()[1] + "\n").encode()
    for path, field in ((STATS, b'"ddof": 1'), (METADATA, b'"included_n": 1')):
        old = (candidate / path).read_bytes()
        yield path, "duplicate JSON key", b"{\n" + field + b"," + old[1:]
    yield from size_cases(candidate)
    figure = (candidate / FIGURE).read_text()
    variants = {
        "tick_move": re.sub(r'(<text x="[^"]*" y=")[^"]*("[^>]*>0</text>)', r"\g<1>232\2", figure),
        "label_move": figure.replace(
            'data-label="control" x="110"', 'data-label="control" x="116"', 1
        ),
        "padded_tick": figure.replace(">0</text>", "> 0</text>", 1),
        "root_role": figure.replace("<svg ", '<svg data-role="axis" ', 1),
        "bar_role": figure.replace("<rect ", '<rect data-role="axis" ', 1),
        "invalid_root_fill": figure.replace("<svg ", '<svg fill="none" ', 1),
        "oversized_stroke": figure.replace("<svg ", '<svg stroke-width="6" ', 1),
        "nested_title": figure.replace("<title>", "<title><g>").replace("</title>", "</g></title>"),
        "whitespace_decoy": padded_title_with_description(figure),
        "leading_zero_tick": figure.replace(">0</text>", ">00</text>", 1),
        "numeric_xml_reference": figure.replace(">0</text>", ">&#48;</text>", 1),
        "inherited_stroke": inherited_stroke(figure),
        "clipped_tick_labels": clip_tick_labels(figure),
        "tiny_viewport": figure.replace("<svg ", '<svg width="0.001" height="0.001" ', 1),
    }
    for variant, changed in variants.items():
        assert changed != figure, variant
        yield FIGURE, variant, changed.encode()
    readme = candidate / independent.README
    if b"n_valid:" in readme.read_bytes():
        yield independent.README, "lone final CR", readme.read_bytes() + b"\r"


def run_one(args):
    """Reuse the previous campaign's base probes and compare every new mutation."""
    import random
    import shutil
    import tempfile

    import test_review_engine_m4_parity as previous
    from test_review_engine_m4_parity import compare_task

    task, pool = args
    index = int(task.name.split("-")[1])
    counts, previous_differences = Counter(), Counter()
    original_reward = previous.reward
    try:
        previous.reward = independent.reward
        compare_task(task, pool, counts, previous_differences, random.Random(6718099693 + index))
    finally:
        previous.reward = original_reward

    reference = json.loads((task / "tests/reference.json").read_text())
    instruction = (task / "instruction.md").read_text()
    baseline = task / "environment/workspace"
    differences = []
    with tempfile.TemporaryDirectory(dir=pool) as tmp:
        candidate = Path(tmp) / "candidate"
        shutil.copytree(baseline, candidate)
        solve(task, candidate)
        for path, variant, data in extra_cases(candidate, index % 3 == 0):
            file = candidate / path
            old = file.read_bytes()
            file.write_bytes(data)
            try:
                wanted = independent.reward(instruction, baseline, candidate)
                actual = score_instance(candidate, reference)
                counts[1 + index // 3 % 3] += 1
                if wanted != actual["reward"]:
                    differences.append(
                        {
                            "index": index,
                            "path": path,
                            "variant": variant,
                            "independent": wanted,
                            "shipped": actual["reward"],
                            "incorrect": sorted(
                                p for p, c in actual["components"].items() if not c["correct"]
                            ),
                            "errors": {
                                p: c["error"] for p, c in actual["components"].items() if c["error"]
                            },
                        }
                    )
            finally:
                file.write_bytes(old)
    return index, sum(counts.values()), differences, list(previous_differences.items())


@pytest.mark.xfail(strict=True, reason="REVIEW M4b-04 R13 keeps the export rows in their places")
def test_export_preserves_treatment_row_order(tmp_path):
    candidate, reference = generated(21, tmp_path)
    solve(tmp_path, candidate)
    assert score_instance(candidate, reference)["reward"] == 1
    table = candidate / EXPORT
    table.write_text(reversed_body(table.read_text()))
    assert score_instance(candidate, reference)["reward"] == 0


@pytest.mark.xfail(
    strict=True, reason="REVIEW M4b-05 R4 permits visible SVG stroke inherited from a group"
)
def test_visible_axis_can_inherit_stroke(tmp_path):
    candidate, reference = generated(3, tmp_path)
    solve(tmp_path, candidate)
    assert score_instance(candidate, reference)["reward"] == 1
    figure = candidate / FIGURE
    figure.write_text(inherited_stroke(figure.read_text()))
    assert score_instance(candidate, reference)["reward"] == 1


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4b-06 R1 allows LF and CRLF, while R13 preserves the README skeleton",
)
def test_readme_rejects_a_lone_carriage_return(tmp_path):
    candidate, reference = generated(3, tmp_path)
    solve(tmp_path, candidate)
    assert score_instance(candidate, reference)["reward"] == 1
    readme = candidate / independent.README
    assert b"n_valid:" in readme.read_bytes()
    readme.write_bytes(readme.read_bytes() + b"\r")
    assert score_instance(candidate, reference)["reward"] == 0


@pytest.mark.xfail(
    strict=True,
    reason="REVIEW M4b-07 a chart with its tick labels outside the viewport is incomplete",
)
def test_tick_labels_remain_visible_in_the_plot(tmp_path):
    candidate, reference = generated(3, tmp_path)
    solve(tmp_path, candidate)
    assert score_instance(candidate, reference)["reward"] == 1
    figure = candidate / FIGURE
    original = figure.read_text()
    changed = clip_tick_labels(original)
    assert changed.count('text-anchor="end"') == 6
    figure.write_text(changed)
    assert score_instance(candidate, reference)["reward"] == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pool", type=Path)
    parser.add_argument("--workers", default=4, type=int)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    pool = args.pool.resolve()
    tasks = sorted((pool / "tasks").iterdir())
    with ProcessPoolExecutor(args.workers) as runner:
        results = list(runner.map(run_one, ((task, pool) for task in tasks)))
    args.out.write_text(json.dumps(results, indent=2) + "\n")
    print(sum(count for _, count, _, _ in results), "comparisons")
    print(
        Counter(
            (d["path"], d["variant"], d["independent"], d["shipped"])
            for _, _, items, _ in results
            for d in items
        )
    )
