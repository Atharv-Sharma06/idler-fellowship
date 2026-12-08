"""Measure tier T2 of ``cascade-c1d1``: generation time, task size and scoring time per rows class.

    python scripts/engine_t2_measure.py [--pairs 18] [--master 20261208] [--out FILE]

For each of the first ``pairs`` T2 pairs it renders the matched trio (timed), writes the three tasks
to a scratch directory (sizes of the task directories), solves the correction with its own oracle,
and times the scoring of the solved workspace twice: in process and through the shipped bundle
(``python3 -I tests/score.py WORKSPACE``, as ``tests/test.sh`` runs it).  The table is printed as
JSON and as a Markdown table by rows class (``S``, ``M``, ``L``).  Free: no model, no Docker.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "generate"))


def _size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=18)
    parser.add_argument("--master", type=int, default=20261208)
    parser.add_argument("--out", default=str(ROOT / ".scratch" / "engine" / "t2-measure.json"))
    options = parser.parse_args()

    import engine_support as support

    from cascadebench.generate import GenerationConfig, MasterSeed
    from cascadebench.generate.instance import render_instance

    master = MasterSeed("measure", options.master, public=True)
    family = support.FAMILY
    rows: list[dict] = []
    for j in range(options.pairs):
        pair = support.t2(j)
        trio = []
        started = time.perf_counter()
        for role in range(3):
            trio.append(render_instance(family, master, 3 * pair + role, GenerationConfig()))
        generation = time.perf_counter() - started
        correction = trio[0]
        ref = json.loads(correction.files["tests/reference.json"].content)
        factors = ref["factors"]
        with tempfile.TemporaryDirectory(dir=support.SCRATCH_DIR) as tmp:
            root = Path(tmp)
            sizes = []
            for instance in trio:
                for path, spec in instance.files.items():
                    target = root / instance.name / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(spec.content)
                sizes.append(_size(root / instance.name))
            workspace = support.solved(correction, root / "solve")
            tests = support.install_private_tests(correction, root / "tests")
            t0 = time.perf_counter()
            in_process = support.score(workspace, correction)
            t_in = time.perf_counter() - t0
            t0 = time.perf_counter()
            done = subprocess.run(
                [sys.executable, "-I", str(tests / "score.py"), str(workspace)],
                capture_output=True,
                text=True,
                check=True,
            )
            t_cli = time.perf_counter() - t0
            assert json.loads(done.stdout)["reward"] == in_process["reward"] == 1
            shutil.rmtree(root / "solve", ignore_errors=True)
        rows.append(
            {
                "pair": pair,
                "rows_class": factors["rows_class"],
                "register_rows": len(ref["world_obs"]["tables"]["readings"]),
                "hidden_dependents": factors["hidden_dependents"],
                "cache_key": factors["cache_key"],
                "generation_s": round(generation, 2),
                "task_bytes": sizes,
                "score_in_process_s": round(t_in, 3),
                "score_bundle_s": round(t_cli, 3),
            }
        )
        print(json.dumps(rows[-1]), file=sys.stderr, flush=True)
    Path(options.out).parent.mkdir(parents=True, exist_ok=True)
    Path(options.out).write_text(json.dumps(rows, indent=2) + "\n")
    print(
        "| class | pairs | rows | generation of a trio (s) | one task (KiB) | scoring, in process (s) | scoring, bundle (s) |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for name in ("S", "M", "L"):
        group = [r for r in rows if r["rows_class"] == name]
        if not group:
            continue
        gen = [r["generation_s"] for r in group]
        size = [s / 1024 for r in group for s in r["task_bytes"]]
        proc = [r["score_in_process_s"] for r in group]
        cli = [r["score_bundle_s"] for r in group]
        n = [r["register_rows"] for r in group]
        print(
            f"| {name} | {len(group)} | {min(n)}-{max(n)} | {statistics.median(gen):.1f} "
            f"(max {max(gen):.1f}) | {statistics.median(size):.0f} (max {max(size):.0f}) | "
            f"{statistics.median(proc):.2f} (max {max(proc):.2f}) | "
            f"{statistics.median(cli):.2f} (max {max(cli):.2f}) |"
        )


if __name__ == "__main__":
    main()
