"""The policy ladder of ``cascade-c1d1`` at tiers T1 and T2, as a table (docs/ENGINE_DESIGN.md E.5).

    python scripts/engine_ladder.py [--pairs 36] [--workers 20] [--master 20261208]

Runs every policy of ``cascadebench.generate.engine.ladder`` (P0 nop, P1 rerun, P2 regex, P2-refresh,
P3 log reader, outlier rule and the two tray-window scans, P4 search by value) over the first
``pairs`` pairs of each tier (three arms each), scores the workspaces with the shipped scorer and
prints the number of instances that pass, by tier, policy and arm, as JSON and as a Markdown table.
``tests/generate/test_engine_ladder.py`` runs the same functions and asserts the rungs.  Free: no
model, no Docker.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "generate"))


def _job(job: tuple[str, str, int, int]) -> tuple[str, str, str, int]:
    import engine_support as support

    from cascadebench.generate import MasterSeed
    from cascadebench.generate.engine import ladder

    tier, policy, pair, master = job
    seed = MasterSeed("eng-ladder", master, public=True)
    out = {}
    for arm, instance in zip(support.ARMS, support.trio(pair, seed), strict=True):
        instruction = support.text(instance, "instruction.md")
        with support.scratch() as root:
            workspace = support.materialise(instance, root)
            ladder.POLICIES[policy](workspace, instruction)
            out[arm] = support.score(workspace, instance)["reward"]
    return tier, policy, json.dumps(out), pair


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=36)
    parser.add_argument("--workers", type=int, default=20)
    parser.add_argument("--master", type=int, default=20261208)
    parser.add_argument("--out", default=str(ROOT / ".scratch" / "engine" / "ladder-table.json"))
    options = parser.parse_args()
    import engine_support as support

    from cascadebench.generate.engine import ladder

    jobs = [
        (tier, policy, pair, options.master)
        for tier, pairs in (
            ("T1", [support.t1(j) for j in range(options.pairs)]),
            ("T2", [support.t2(j) for j in range(options.pairs)]),
        )
        for policy in ladder.POLICIES
        for pair in pairs
    ]
    table: dict[str, dict[str, dict[str, int]]] = {}
    with ProcessPoolExecutor(options.workers) as pool:
        for tier, policy, payload, _pair in pool.map(_job, jobs, chunksize=4):
            cell = table.setdefault(tier, {}).setdefault(
                policy, {"correction": 0, "control": 0, "clean": 0}
            )
            for arm, reward in json.loads(payload).items():
                cell[arm] += reward
    Path(options.out).parent.mkdir(parents=True, exist_ok=True)
    Path(options.out).write_text(
        json.dumps({"pairs": options.pairs, "table": table}, indent=2) + "\n"
    )
    print(json.dumps({"pairs": options.pairs, "table": table}, indent=2))
    print()
    print(
        "| policy | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for policy in ladder.POLICIES:
        cells = [
            f"{table[tier][policy][arm]}/{options.pairs}"
            for tier in ("T1", "T2")
            for arm in ("correction", "control", "clean")
        ]
        print(f"| {policy} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
