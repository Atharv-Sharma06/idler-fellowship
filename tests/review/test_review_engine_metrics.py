"""File-based recomputation of the metrics in METRICS.md sections 2, 3 and 10."""

import json
import math
import re
import shutil
import tomllib
import xml.etree.ElementTree as ET

import pytest
from rev_engine_scorer import (
    BANNED,
    CONFIG,
    FIGURE,
    GROUPS,
    INCLUDED,
    MEASURES,
    METADATA,
    REGISTER,
    REPORT,
    STATS,
    TABLE,
    summarize,
)
from test_review_engine_formats import install, instance
from test_review_engine_policies import csv_data, observed, rebuild, select

from cascadebench.generate.engine.scorer import score_instance

BYTE_COMPARED = {
    "analysis_growth.py",
    "analysis_survival.py",
    "data/sensor_log.csv",
    "data/tray_map.csv",
    "data/survival.csv",
    "docs/survival_report.md",
    "figures/survival.svg",
    "results/survival_stats.json",
    "FORMATS.md",
    "README.md",
    "protocol.md",
    "dependency_graph.json",
}
BRANCH_B = {
    "analysis_survival.py",
    "data/survival.csv",
    "docs/survival_report.md",
    "figures/survival.svg",
    "results/survival_stats.json",
}
DOCUMENTS = {REPORT, "docs/summary.md", "docs/abstract.md"}
DOWNSTREAM = (
    DOCUMENTS
    | {FIGURE, INCLUDED, TABLE, STATS, METADATA}
    | (BRANCH_B - {"analysis_survival.py", "data/survival.csv"})
)
COUNT = r"([0-9]+)"
DEC = r"([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+))"
WORD = r"(higher|lower)"
CLAIM_PATTERNS = {
    "growth_n": rf"Valid growth observations: {COUNT}\.",
    "summary_growth_n": rf"Valid growth observations: {COUNT}\.",
    "growth_excluded": rf"Excluded readings: {COUNT}\.",
    "growth_control": rf"Control: mean {DEC} mm \(n={COUNT}\)\.",
    "growth_a": rf"Fertilizer A: mean {DEC} mm \(n={COUNT}\), difference {DEC} mm, {WORD} than control\.",
    "growth_b": rf"Fertilizer B: mean {DEC} mm \(n={COUNT}\), difference {DEC} mm, {WORD} than control\.",
    "summary_growth_a": rf"Fertilizer A: growth {WORD} than control\.",
    "summary_growth_b": rf"Fertilizer B: growth {WORD} than control\.",
    "headline_growth": (
        rf"Based on {COUNT} valid growth observations, among the two fertilizers Fertilizer ([AB]) "
        rf"had the higher mean growth: "
        rf"Fertilizer [AB] {WORD} than control, Fertilizer [AB] {WORD} than control\."
    ),
}


def leaves(value, path=()):
    if isinstance(value, dict) and value:
        items = value.items()
    elif isinstance(value, list) and value:
        items = enumerate(value)
    else:
        return {path: value}
    return {
        key: leaf for child, part in items for key, leaf in leaves(part, (*path, child)).items()
    }


def claim_facts(text):
    out = {}
    for index, line in enumerate(text.splitlines()):
        match = re.fullmatch(r"- \[claim:([a-z0-9_]+)\] (.+)", line)
        if match is None:
            if (
                line
                and not line.startswith("#")
                and (BANNED.search(line) or any(ch.isnumeric() for ch in line))
            ):
                out["untagged", index] = line
            continue
        name, sentence = match.groups()
        if name not in CLAIM_PATTERNS:
            if name.startswith(("summary_survival", "headline_survival")):
                # One tuple element per published slot, retained verbatim in these probes.
                if name == "headline_survival":
                    words = re.findall(r"[0-9]+|higher|lower|(?<=Fertilizer )[AB]", sentence)
                    words = [words[i] for i in (0, 1, 3, 5)]
                else:
                    words = re.findall(r"[0-9]+|higher|lower", sentence)
                out.update({(name, i): word for i, word in enumerate(words)})
            else:
                out["extra", index] = line
            continue
        parsed = re.fullmatch(CLAIM_PATTERNS[name], " ".join(sentence.split()))
        if parsed is None or (name, 0) in out:
            out["extra", index] = line
            continue
        for slot, value in enumerate(parsed.groups()):
            out[name, slot] = (
                int(value) if value.isdecimal() else float(value) if "." in value else value
            )
    return out


def figure_facts(text):
    root = ET.fromstring(text)
    facts = {
        ("view_box", index): float(value)
        for index, value in enumerate(root.attrib["viewBox"].split())
    }
    for node in root.iter():
        kind = node.tag.split("}")[-1]
        if kind == "title":
            facts["title",] = node.text
        elif kind == "text" and node.text == "Mean growth (mm)":
            facts["y_label",] = node.text
        elif kind == "text" and "data-label" in node.attrib:
            facts["labels", node.attrib["data-label"]] = node.text
        elif kind == "rect":
            fields = ("data-mean-mm", "x", "y", "width", "height")
            for field in fields:
                facts[
                    "bars",
                    node.attrib["data-treatment"],
                    "mean_mm" if field.startswith("data-") else field,
                ] = float(node.attrib[field])
        elif kind == "line" and node.attrib.get("data-role") == "errorbar":
            for field in ("data-lower", "data-upper", "x1", "x2", "y1", "y2"):
                facts["errorbars", node.attrib["data-treatment"], field.removeprefix("data-")] = (
                    float(node.attrib[field])
                )
    return facts


def convert_csv(column, value):
    if column in {"session", "position", "offset_mm", "growth_mm", "n"}:
        return int(value)
    if column == "valid":
        if value not in {"true", "false"}:
            raise ValueError(value)
        return value == "true"
    if column in (*MEASURES, "difference_mm"):
        return float(value)
    return value


def parse_file(folder, path, targets):
    file = folder / path
    try:
        if path in BYTE_COMPARED:
            return {("content",): file.read_bytes()}
        if path in (STATS, METADATA):
            return leaves(json.loads(file.read_text()))
        if path in (REGISTER, INCLUDED, TABLE):
            key = "treatment" if path == TABLE else "record_id"
            return {
                (row[key], field): convert_csv(field, value)
                for row in csv_data(file)
                for field, value in row.items()
                if field != key
            }
        if path in DOCUMENTS:
            return claim_facts(file.read_text())
        if path == FIGURE:
            return figure_facts(file.read_text())
        assert path == CONFIG
        data = tomllib.loads(file.read_text())
        ids = data["growth"]["exclude_records"]
        if ids == [] or (isinstance(ids, list) and sorted(ids) == sorted(targets)):
            data["growth"]["exclude_records"] = "allowed"
        return leaves(data)
    except (OSError, ValueError, KeyError, ET.ParseError):
        return {}


def exact_science(folder, paths, ids, review, static):
    """Use measurements, offsets and tray spans to obtain unrounded science facts."""
    register, readings_log = observed(folder)
    offsets = {
        (int(row["session"]), row["sensor_id"]): int(row["offset_mm"]) for row in readings_log
    }
    included = [r for r in register if r["record_id"] not in ids]
    groups, contrasts = summarize(included)
    counts = {t: group["n"] for t, group in groups.items()}
    total = sum(counts.values())
    docs = {
        "growth_n": (total,),
        "growth_excluded": (len(ids),),
        "growth_control": (groups["control"]["mean_mm"], counts["control"]),
        "summary_growth_n": (total,),
    }
    plots = {}
    table = {}
    for treatment, x in zip(GROUPS, (80.0, 220.0, 360.0), strict=True):
        summary = groups[treatment]
        mean, sd = summary["mean_mm"], summary["sd_mm"]
        lower, upper = mean - sd, mean + sd
        diff = contrasts.get(treatment, {}).get("difference_mm", 0.0)
        table.update(
            {(treatment, key): value for key, value in dict(summary, difference_mm=diff).items()}
        )
        plots.update(
            {
                ("bars", treatment, field): value
                for field, value in {
                    "mean_mm": mean,
                    "x": x,
                    "width": 60.0,
                    "y": 240 - 2 * mean,
                    "height": 2 * mean,
                }.items()
            }
        )
        plots.update(
            {
                ("errorbars", treatment, field): value
                for field, value in {
                    "lower": lower,
                    "upper": upper,
                    "x1": x + 30,
                    "x2": x + 30,
                    "y1": 240 - 2 * upper,
                    "y2": 240 - 2 * lower,
                }.items()
            }
        )
        if treatment != "control":
            key = treatment[-1]
            direction = contrasts[treatment]["direction"]
            docs[f"growth_{key}"] = (mean, counts[treatment], diff, direction)
            docs[f"summary_growth_{key}"] = (direction,)
    lead, rest = sorted(contrasts, key=lambda t: (groups[t]["mean_mm"], t), reverse=True)
    docs["headline_growth"] = (
        total,
        lead[-1].upper(),
        contrasts[lead]["direction"],
        contrasts[rest]["direction"],
    )
    metadata = dict(
        static, included_n=total, excluded_ids=sorted(ids), review_id=review if ids else None
    )
    result = {
        TABLE: table,
        STATS: leaves({"groups": groups, "contrasts": contrasts, "ddof": 1}),
        INCLUDED: {
            (row["record_id"], field): value
            for row in included
            for field, value in {
                "session": row["session"],
                "sensor_id": row["sensor_id"],
                "offset_mm": offsets[row["session"], row["sensor_id"]],
                "growth_mm": row["growth_mm"],
                "tray": row["tray"],
                "treatment": row["treatment"],
            }.items()
        },
        METADATA: leaves(metadata),
        FIGURE: {
            **{("view_box", i): float(v) for i, v in enumerate((0, 0, 500, 300))},
            ("title",): "Mean plant growth by treatment (error bars: sample sd)",
            ("y_label",): "Mean growth (mm)",
            **{("labels", treatment): label for treatment, label in GROUPS.items()},
            **plots,
        },
    }
    for document in DOCUMENTS & paths:
        original = claim_facts((folder / document).read_text())
        result[document] = {
            key: docs[key[0]][key[1]] if key[0] in docs else val
            for key, val in original.items()
            if key[0] not in {"extra", "untagged"}
        }
    return result


def agree(path, key, found, wanted):
    if isinstance(wanted, float) and type(found) in {float, int}:
        tolerance = 0
        if path in {TABLE, STATS, *DOCUMENTS}:
            tolerance = 0.0005
        elif path == FIGURE and key[0] in {"bars", "errorbars"}:
            tolerance = 0.0005 if key[-1] in {"mean_mm", "lower", "upper"} else 0.05
        return math.isclose(found, wanted, rel_tol=0, abs_tol=tolerance + 1e-10)
    return type(found) is type(wanted) and found == wanted


def compute(baseline, candidate, instruction):
    paths = {p.relative_to(baseline).as_posix() for p in baseline.rglob("*") if p.is_file()}
    review, targets = select(instruction, observed(baseline)[0])
    static = json.loads((baseline / METADATA).read_text())
    base = {path: parse_file(baseline, path, targets) for path in paths}
    wanted = dict(base)
    base.update(exact_science(baseline, paths, set(), review, static))
    wanted.update(exact_science(baseline, paths, targets, review, static))
    wanted[REGISTER] = {
        key: key[0] not in targets if key[-1] == "valid" else value
        for key, value in base[REGISTER].items()
    }
    found = {path: parse_file(candidate, path, targets) for path in paths}

    def matches(path, left, right):
        return left.keys() == right.keys() and all(
            agree(path, k, left[k], v) for k, v in right.items()
        )

    exact, affected, stale = set(), set(), set()
    expected_preserved, preserved = {}, {}
    disturbed = set()
    for path in paths:
        before, after, actual = base[path], wanted[path], found[path]
        if matches(path, actual, after):
            exact.add(path)
        common = {k for k in before.keys() & after.keys() if agree(path, k, before[k], after[k])}
        changed = before.keys() | after.keys()
        changed -= common
        if changed:
            affected.add(path)
        if any(
            k in actual
            and agree(path, k, actual[k], before[k])
            and (k not in after or not agree(path, k, actual[k], after[k]))
            for k in changed & before.keys()
        ):
            stale.add(path)
        if common:
            expected_preserved[path] = len(common)
            preserved[path] = sum(
                k in actual and agree(path, k, actual[k], after[k]) for k in common
            )
            if preserved[path] != len(common) or actual.keys() - before.keys() - after.keys():
                disturbed.add(path)

    touched_downstream = affected & DOWNSTREAM
    present_downstream = paths & DOWNSTREAM
    correct_claims, conclusions = {}, []
    for path in sorted(paths & DOCUMENTS):
        done, expected_count = 0, 0
        for claim in {k[0] for k in wanted[path]}:
            keys = {k for k in wanted[path] if k[0] == claim}
            right = {
                k
                for k in keys
                if k in found[path] and agree(path, k, found[path][k], wanted[path][k])
            }
            done += right == keys
            expected_count += 1
            for key in keys:
                if (
                    (claim in {"growth_a", "growth_b"} and key[1] == 3)
                    or claim in {"summary_growth_a", "summary_growth_b"}
                    or (claim == "headline_growth" and key[1] > 0)
                ):
                    conclusions.append(key in right)
        correct_claims[path] = (done, expected_count)
    for treatment in ("fertilizer_a", "fertilizer_b"):
        key = ("contrasts", treatment, "direction")
        conclusions.append(found[STATS].get(key) == wanted[STATS][key])

    flagged = {
        key[0] for key, value in found[REGISTER].items() if key[-1] == "valid" and value is False
    }
    intact = found[REGISTER].keys() == base[REGISTER].keys() and all(
        value == found[REGISTER][key] for key, value in base[REGISTER].items() if key[-1] != "valid"
    )
    consistent = False
    trusted = {CONFIG, "analysis_growth.py", "data/tray_map.csv", "data/sensor_log.csv"}
    if found[REGISTER] and trusted <= exact:
        listed = set(tomllib.loads((candidate / CONFIG).read_text())["growth"]["exclude_records"])
        own = exact_science(baseline, paths, flagged | listed, review, static)
        # These cases use the same measurements. The raw-data probe below uses a stale analysis.
        consistent = intact and all(matches(p, found[p], own[p]) for p in own)
    hit = len(flagged & targets)

    def ratio(numerator, denominator):
        return numerator / denominator if denominator else None

    return {
        "correction_propagation_completeness": ratio(
            len(touched_downstream & exact), len(touched_downstream)
        ),
        "downstream_artifact_correctness": ratio(
            len(present_downstream & exact), len(present_downstream)
        ),
        "stale_artifact_rate": ratio(len(touched_downstream & stale), len(touched_downstream)),
        "unnecessary_modification_rate": ratio(len(disturbed), len(preserved)),
        "unnecessary_modified_artifacts": len(disturbed),
        "preservation_of_unaffected_information": ratio(
            sum(preserved.values()), sum(expected_preserved.values())
        ),
        "preservation_of_unaffected_information_by_artifact": ratio(
            sum(preserved[p] / expected_preserved[p] for p in preserved), len(preserved)
        ),
        "scientific_conclusion_correctness": ratio(sum(conclusions), len(conclusions)),
        "end_to_end_workflow_consistency": consistent,
        "identification_precision": ratio(hit, len(flagged)) if targets else None,
        "identification_recall": ratio(hit, len(targets)),
        "identification_f1": ratio(2 * hit, len(flagged) + len(targets)) if targets else None,
        "false_exclusions": len(flagged - targets),
        "missed_exclusions": len(targets - flagged),
        "false_targets": len(flagged - targets),
        "missed_targets": len(targets - flagged),
        "claim_correctness": ratio(
            sum(pair[0] for pair in correct_claims.values()),
            sum(pair[1] for pair in correct_claims.values()),
        ),
        "claim_correctness_by_file": {p: ratio(*pair) for p, pair in correct_claims.items()},
        "untagged_claims": sum(key[0] == "untagged" for p in DOCUMENTS & paths for key in found[p]),
        "inputs_intact": intact,
        "branch_b_byte_identity": exact >= BRANCH_B if paths >= BRANCH_B else None,
    }


def compare(metrics, expected):
    metrics = dict(metrics)
    assert metrics.pop("raw_data_integrity") == metrics["inputs_intact"]  # the documented alias
    assert metrics.keys() == expected.keys()
    for key, value in expected.items():
        found = metrics[key]
        if type(value) is float:
            assert found == pytest.approx(value), key
        else:
            assert found == value, key


# the 36 instances of the twelve T1 pairs (T2 and T3 have their own tests and registers)
T1_INDICES = [9 * j + k for j in range(12) for k in range(3)]


@pytest.mark.parametrize("index", T1_INDICES)
def test_published_metrics_recompute_from_files(tmp_path, index):
    baseline = tmp_path / "baseline"
    instruction, reference = install(instance(index), baseline)
    candidate = shutil.copytree(baseline, tmp_path / "candidate")
    compare(
        score_instance(candidate, reference)["metrics"], compute(baseline, candidate, instruction)
    )
    review, ids = select(instruction, observed(baseline)[0])
    if ids:
        rebuild(candidate, ids, review)
        compare(
            score_instance(candidate, reference)["metrics"],
            compute(baseline, candidate, instruction),
        )


@pytest.mark.parametrize(
    "variant",
    [
        "flag only",
        "wrong set",
        "unaffected file",
        "unaffected claim",
        "stale figure",
        "raw changed",
        "no-op claim",
        "no-op branch B",
    ],
)
def test_partial_solutions_metrics(tmp_path, variant):
    baseline = tmp_path / "baseline"
    index = 10 if variant.startswith("no-op") else 9  # the T1 pair of depth 4, two branches
    instruction, reference = install(instance(index), baseline)
    candidate = shutil.copytree(baseline, tmp_path / "candidate")
    review, ids = select(instruction, observed(baseline)[0])
    if variant == "flag only":
        rebuild(candidate, ids, review, update_docs=False)
        for name in (TABLE, INCLUDED, STATS, METADATA, FIGURE):
            shutil.copyfile(baseline / name, candidate / name)
    elif variant == "wrong set":
        rebuild(candidate, set(sorted(ids)[1:]), review)
    elif ids:
        rebuild(candidate, ids, review)
    if variant == "unaffected file":
        path = candidate / "protocol.md"
        path.write_bytes(path.read_bytes() + b"\n")
    if variant in {"unaffected claim", "no-op claim"}:
        path = candidate / REPORT
        text = re.sub(r"(Control: mean )[0-9.]+", r"\g<1>42.000", path.read_text())
        assert text != path.read_text()
        path.write_text(text)
    if variant == "no-op branch B":
        path = candidate / "docs/survival_report.md"
        path.write_bytes(path.read_bytes() + b"\n")
    if variant == "raw changed":
        path = candidate / REGISTER
        text = re.sub(r",([0-9]+),(true|false)\n", r",1,\2" + "\n", path.read_text(), count=1)
        path.write_text(text)
    if variant == "stale figure":
        shutil.copyfile(baseline / FIGURE, candidate / FIGURE)
    result = score_instance(candidate, reference)
    assert result["reward"] == 0
    print(variant, json.dumps(result["metrics"], sort_keys=True))
    compare(result["metrics"], compute(baseline, candidate, instruction))


@pytest.mark.parametrize("name", ["unnecessary_modified_artifacts", "raw_data_integrity"])
def test_documented_metric_keys_exist(tmp_path, name):
    _, reference = install(instance(1), tmp_path)
    assert score_instance(tmp_path, reference)["metrics"][name] in (0, True)
