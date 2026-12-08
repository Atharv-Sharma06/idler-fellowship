"""File-backed repeat of the M4 reward differential.

python tests/review/test_review_engine_m4_parity.py .scratch/review-m4-parity
"""

from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from rev_engine_m4_scorer import FIGURE_TITLE, METHODS, README, reward
from rev_engine_scorer import FIGURE

from cascadebench.generate.engine.scorer import score_instance


def move_results(text, pattern):
    """Move the original values to before the title, retaining the same prose lines."""
    lines = text.splitlines(keepends=True)
    moved = [s for s in lines if re.match(pattern, s)]
    assert moved
    return "".join(moved + [s for s in lines if not re.match(pattern, s)])


def moved_readme(text):
    return move_results(text, r"n_valid:|mean_\w+_mm:")


def moved_methods(text):
    return move_results(text, r"- \[claim:")


def padded_title_with_description(text):
    return text.replace(
        f"<title>{FIGURE_TITLE}</title>",
        f"<title>{FIGURE_TITLE.replace('plant growth', 'plant  growth')}</title>"
        f"<desc>{FIGURE_TITLE}</desc>",
    )


def extra_role_on_bar(text):
    return text.replace("<rect ", '<rect data-role="axis" ', 1)


def compare_task(task, root, counts, differences, rng):
    index = int(task.name.split("-")[1])
    tier = 1 + (index // 3 % 3)
    assert tier in (1, 2)
    instruction = (task / "instruction.md").read_text()
    baseline = task / "environment/workspace"
    reference = json.loads((task / "tests/reference.json").read_text())
    is_correction = index % 3 == 0
    with tempfile.TemporaryDirectory(dir=root) as temp:
        work = Path(temp) / "workspace"
        shutil.copytree(baseline, work)

        def compare(case, expected=None):
            independent = reward(instruction, baseline, work)
            shipped = score_instance(work, reference)["reward"]
            counts[tier] += 1
            if expected is not None:
                assert independent == expected, (task.name, case, independent, expected)
            if independent != shipped:
                print("DIFFERENCE", task.name, tier, case, independent, shipped)
                differences[case, independent, shipped] += 1

        compare("nop", int(not is_correction))
        subprocess.run(
            ["bash", str(task.resolve() / "solution/solve.sh")],
            cwd=work,
            env={"CASCADEBENCH_WORKSPACE": str(work.resolve()), "PATH": "/usr/bin:/bin"},
            check=True,
            stdout=subprocess.DEVNULL,
        )
        compare("oracle", 1)
        for path in sorted(p for p in work.rglob("*") if p.is_file()):
            rel = path.relative_to(work).as_posix()
            solved = path.read_bytes()
            original = (baseline / rel).read_bytes()
            if solved != original:
                path.write_bytes(original)
                compare("stale " + rel, 0)
            path.write_bytes(solved + b"\0")
            compare("NUL " + rel, int(rel.startswith("cache/")))
            offset = rng.randrange(len(solved))
            path.write_bytes(solved[:offset] + bytes([rng.randrange(256)]) + solved[offset + 1 :])
            compare("byte edit " + rel)
            path.write_bytes(solved)
        for rel, name, mutate in (
            (FIGURE, "padded title exact decoy", padded_title_with_description),
            (FIGURE, "bar with data-role", extra_role_on_bar),
            (README, "moved README block", moved_readme),
            (METHODS, "moved methods claims", moved_methods),
        ):
            path = work / rel
            if not is_correction or not path.is_file():
                continue
            solved = path.read_text()
            if rel == README and "n_valid:" not in solved:
                continue
            mutant = mutate(solved)
            assert mutant != solved
            path.write_text(mutant)
            compare(name, 0)
            path.write_text(solved)
        for rel in ("docs", "results"):
            before = work / rel
            renamed = Path(temp) / f"{rel}-real"
            before.rename(renamed)
            before.symlink_to(renamed, target_is_directory=True)
            compare("linked directory " + rel, 0)
            before.unlink()
            renamed.rename(before)
        (work / "extra.txt").write_text("extra files are outside the interface\n")
        compare("added file", 1)
        if (work / "cache").exists():
            shutil.rmtree(work / "cache")
            compare("missing cache", 1)


def campaign(root):
    counts, differences = Counter(), Counter()
    rng = random.Random(859673)
    for task in sorted((root / "tasks").iterdir()):
        compare_task(task, root, counts, differences, rng)
    print("comparisons", sorted(counts.items()))
    print("disagreements", sorted(differences.items()))


if __name__ == "__main__":
    campaign(Path(sys.argv[1]).resolve())
