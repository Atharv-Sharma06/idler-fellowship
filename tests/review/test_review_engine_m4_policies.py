"""Run the M4 file-backed policies without using the builder's ladder code.

python tests/review/test_review_engine_m4_policies.py POOL [WORKERS]
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from rev_engine_m4_policies import select_policies
from rev_engine_m4_scorer import EXPORT, METHODS, claim_templates, claims, evidence, stats
from rev_engine_scorer import METADATA, REGISTER, STATS
from test_review_engine_policies import select

from cascadebench.generate.engine.scorer import score_instance

POLICY_NAMES = {
    "nop": "P0",
    "rerun": "P1",
    "regex": "P2",
    "refresh": "P2-refresh",
    "search": "P4",
    "structured": "structured + typed propagation",
}


def run(workspace, script, *args):
    subprocess.run(
        [sys.executable, "-I", str(workspace / script), *args],
        cwd=workspace,
        check=True,
        capture_output=True,
        timeout=120,
    )


def flag(workspace, ids):
    path = workspace / REGISTER
    with path.open(newline="") as source:
        entries = list(csv.DictReader(source))
    for row in entries:
        row["valid"] = "false" if row["record_id"] in ids else "true"
    with path.open("w", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=list(entries[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(entries)


def values(workspace):
    result = json.loads((workspace / STATS).read_text())
    groups, contrasts = result["groups"], result["contrasts"]
    joined = {"total.n": str(sum(g["n"] for g in groups.values()))}
    for t, group in groups.items():
        for key, value in group.items():
            joined[f"{t}.{key}"] = str(value) if key == "n" else f"{value:.3f}"
    for t, contrast in contrasts.items():
        joined[f"{t}.diff"] = f"{contrast['difference_mm']:.3f}"
    return joined


def search(workspace, old, new):
    """Token replacement on non-generated text, without consulting the dependency graph."""
    candidates = defaultdict(set)
    for name, literal in old.items():
        candidates[literal].add(new[name])
    unique = {k: next(iter(v)) for k, v in candidates.items() if len(v) == 1 and k not in v}
    pattern = re.compile(
        r"(?<![\d.])(?:"
        + "|".join(re.escape(v) for v in sorted(candidates, key=lambda s: (-len(s), s)))
        + r")(?!\d|\.[0-9])"
    )
    for path in workspace.rglob("*"):
        rel = path.relative_to(workspace).as_posix()
        if path.suffix not in {".md", ".csv"} or rel.startswith(("data/", "figures/", "results/")):
            continue
        if rel in {"FORMATS.md", "protocol.md", "docs/survival_report.md"}:
            continue
        text = path.read_text()
        if len(set(pattern.findall(text))) >= 2:
            path.write_text(pattern.sub(lambda match: unique.get(match[0], match[0]), text))


def rewrite_claims(workspace, original_register, selection, templates, include_methods=False):
    groups, contrasts = stats(original_register, selection)
    facts = claims(groups, contrasts)
    facts["growth_excluded"] = {"k": len(selection)}
    for path, grammar in templates.items():
        if path == METHODS and not include_methods:
            continue
        target = workspace / path
        text = target.read_text()
        for label, template in grammar.items():
            if label not in facts:
                continue
            values = {
                k: f"{v:.3f}" if isinstance(v, float) else str(v) for k, v in facts[label].items()
            }
            line = f"- [claim:{label}] " + template.format(**values)
            marker = re.compile(rf"^- \[claim:{label}\] .*$", re.M)
            text = marker.sub(lambda _m, replacement=line: replacement, text)
        target.write_text(text)


def typed_carriers(workspace, register, ids):
    groups, _ = stats(register, ids)
    readme = workspace / "README.md"
    text = readme.read_text()
    replacements = {
        "n_valid": str(sum(g["n"] for g in groups.values())),
        **{f"mean_{t}_mm": f"{g['mean_mm']:.3f}" for t, g in groups.items()},
    }
    text = re.sub(
        r"^(n_valid|mean_\w+_mm): .+$", lambda m: f"{m[1]}: {replacements[m[1]]}", text, flags=re.M
    )
    readme.write_text(text)
    path = workspace / EXPORT
    if path.is_file():
        with path.open("w", newline="") as out:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(("treatment", "n", "mean_mm", "sd_mm"))
            for t, g in groups.items():
                writer.writerow((t, g["n"], f"{g['mean_mm']:.3f}", f"{g['sd_mm']:.3f}"))


def benchmark_task(task):
    workspace = task / "environment/workspace"
    instruction = (task / "instruction.md").read_text()
    formats, _, register, review_id, expected = evidence(workspace, instruction)
    templates = claim_templates(formats)
    rows, guesses = select_policies(workspace)
    _, regex = select(instruction, rows)
    if regex != expected:
        raise AssertionError((task.name, regex, expected))
    tier = 2 if (workspace / "cache/growth.json").is_file() else 1
    arm = int(task.name.split("-")[1]) % 3
    reference = json.loads((task / "tests/reference.json").read_text())
    counts = Counter({(tier, arm, f"select {k}"): int(v == expected) for k, v in guesses.items()})

    def submit(kind, ids):
        if kind not in ("nop", "rerun") and not ids:
            return score_instance(workspace, reference)["reward"]
        with tempfile.TemporaryDirectory() as temp:
            trial = shutil.copytree(workspace, Path(temp) / "workspace")
            if kind == "nop":
                return score_instance(trial, reference)["reward"]
            if kind != "rerun":
                flag(trial, ids)
            refresh = ("--refresh",) if tier == 2 and kind not in ("regex", "rerun") else ()
            old = values(trial)
            try:
                run(trial, "analysis_growth.py", "--review-id", review_id, *refresh)
                if kind == "rerun" and (trial / "analysis_survival.py").is_file():
                    run(trial, "analysis_survival.py")
                if kind == "search":
                    search(trial, old, values(trial))
                if kind == "structured":
                    typed_carriers(trial, register, ids)
                if kind != "rerun":
                    reported = set(json.loads((trial / METADATA).read_text())["excluded_ids"])
                    rewrite_claims(
                        trial, register, reported, templates, include_methods=kind == "structured"
                    )
            except (ArithmeticError, ValueError, subprocess.CalledProcessError):
                return 0
            return score_instance(trial, reference)["reward"]

    for kind, name in POLICY_NAMES.items():
        ids = guesses["structural fault + false alarm"] if kind == "structured" else regex
        counts[tier, arm, name] = submit(kind, ids)
    # The data-only rungs use the same P4 propagation. Incorrect flag sets already
    # have reward zero, so only run the scripts for distinct exact selections.
    hits = {k: v == expected for k, v in guesses.items()}
    for name, matched in hits.items():
        counts[tier, arm, f"scored {name}"] = counts[tier, arm, "P4"] if matched else 0
    return counts


def baseline_audit(tasks):
    """Check the matched workspace and what the shipped cache actually contains."""
    matched = defaultdict(dict)
    caches = 0
    for task in tasks:
        index = int(task.name.split("-")[1])
        arm = index % 3
        environment = task / "environment"
        if arm != 2:
            matched[index // 3][arm] = {
                path.relative_to(environment): path.read_bytes()
                for path in environment.rglob("*")
                if path.is_file()
            }
        workspace = environment / "workspace"
        for entry in (workspace / "cache").glob("*.json"):
            cached = json.loads(entry.read_text())
            assert all(
                (workspace / p).read_text() == content for p, content in cached["outputs"].items()
            )
            caches += 1
    assert all(arms[0] == arms[1] for arms in matched.values())
    print("identical correction/control build contexts", len(matched), "baseline caches", caches)


def campaign(pool, workers):
    tasks = sorted((pool / "tasks").iterdir())
    baseline_audit(tasks)
    total = Counter()
    with ProcessPoolExecutor(workers) as executor:
        for counts in executor.map(benchmark_task, tasks, chunksize=3):
            total.update(counts)
    print("tasks", len(tasks))
    for name in sorted({name for _, _, name in total}):
        print(name, *(total[tier, arm, name] for tier in (1, 2) for arm in (0, 1, 2)))


if __name__ == "__main__":
    campaign(Path(sys.argv[1]).resolve(), int(sys.argv[2]) if len(sys.argv) > 2 else 8)
