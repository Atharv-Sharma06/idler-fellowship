"""The policy ladder of ``cascade-c1d1`` at tiers T1 and T2, as a table (docs/ENGINE_DESIGN.md E.5).

    python scripts/engine_ladder.py [--pairs 36] [--workers 20] [--master 20261208]
    python scripts/engine_ladder.py --seed-name pilot-1 --master 20261215 --pair-list 0,1,3,4

Runs every policy of ``cascadebench.generate.engine.ladder`` (P0 nop, P1 rerun, P2 regex, P2-refresh,
P3 log reader, outlier rule and the two tray-window scans, P4 search by value) over the first
``pairs`` pairs of each tier (three arms each), scores the workspaces with the shipped scorer and
prints the number of instances that pass, by tier, policy and arm, as JSON and as a Markdown table.
``tests/generate/test_engine_ladder.py`` runs the same functions and asserts the rungs.  Free: no
model, no Docker.

The instances are those of the public master seed ``--seed-name`` (default ``eng-ladder``) with
value ``--master``.  ``--pair-list`` replaces ``--pairs`` with explicit pair numbers: pair ``p`` is
instances ``3p`` to ``3p + 2``, T1 when ``p % 3 == 0`` and T2 when ``p % 3 == 1`` (T3 is not built).
With ``--seed-name pilot-1 --master 20261215`` and the pilot's pairs, these are the instances that
``cb generate generate --seed-name pilot-1 --seed 20261215 --public`` writes.  When either option is
given, the JSON also records the seed, the pair numbers of each tier (``pairs`` is then the count
per tier) and the reward of every arm of every pair (``per_pair``).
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

DEFAULT_SEED_NAME = "eng-ladder"
TIER_OF_PAIR = {0: "T1", 1: "T2"}  # pair p % 3; T3 (p % 3 == 2) is not built


def tier_pairs(count: int, pair_list: str | None) -> dict[str, list[int]]:
    """The pairs to run, by tier: the first ``count`` of each tier, or those of ``pair_list``."""
    import engine_support as support

    if pair_list is None:
        return {
            "T1": [support.t1(j) for j in range(count)],
            "T2": [support.t2(j) for j in range(count)],
        }
    pairs = [int(item) for item in pair_list.split(",") if item.strip()]
    if not pairs:
        raise ValueError("--pair-list names no pair")
    if len(set(pairs)) != len(pairs):
        raise ValueError(f"--pair-list repeats a pair: {pair_list}")
    out: dict[str, list[int]] = {}
    for pair in sorted(pairs):
        if pair < 0 or pair % 3 not in TIER_OF_PAIR:
            raise ValueError(f"pair {pair} is not a T1 or T2 pair (p % 3 must be 0 or 1)")
        out.setdefault(TIER_OF_PAIR[pair % 3], []).append(pair)
    return {tier: out[tier] for tier in ("T1", "T2") if tier in out}


def _job(job: tuple[str, str, int, int, str]) -> tuple[str, str, str, int]:
    import engine_support as support

    from cascadebench.generate import MasterSeed
    from cascadebench.generate.engine import ladder

    tier, policy, pair, master, seed_name = job
    seed = MasterSeed(seed_name, master, public=True)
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
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--pairs", type=int, default=36)
    which.add_argument(
        "--pair-list", default=None, help="comma-separated pair numbers, e.g. 0,1,3,4"
    )
    parser.add_argument("--workers", type=int, default=20)
    parser.add_argument("--master", type=int, default=20261208)
    parser.add_argument("--seed-name", default=DEFAULT_SEED_NAME)
    parser.add_argument("--out", default=str(ROOT / ".scratch" / "engine" / "ladder-table.json"))
    options = parser.parse_args()
    try:
        tiers = tier_pairs(options.pairs, options.pair_list)
    except ValueError as error:
        parser.error(str(error))
    from cascadebench.generate.engine import ladder

    jobs = [
        (tier, policy, pair, options.master, options.seed_name)
        for tier, pairs in tiers.items()
        for policy in ladder.POLICIES
        for pair in pairs
    ]
    table: dict[str, dict[str, dict[str, int]]] = {}
    per_pair: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    with ProcessPoolExecutor(options.workers) as pool:
        for tier, policy, payload, pair in pool.map(_job, jobs, chunksize=4):
            cell = table.setdefault(tier, {}).setdefault(
                policy, {"correction": 0, "control": 0, "clean": 0}
            )
            rewards = json.loads(payload)
            for arm, reward in rewards.items():
                cell[arm] += reward
            per_pair.setdefault(tier, {}).setdefault(policy, {})[str(pair)] = rewards
    if options.pair_list is None and options.seed_name == DEFAULT_SEED_NAME:
        record = {"pairs": options.pairs, "table": table}
    else:
        record = {
            "seed_name": options.seed_name,
            "master": options.master,
            "pairs": {tier: len(pairs) for tier, pairs in tiers.items()},
            "pair_numbers": tiers,
            "table": table,
            "per_pair": per_pair,
        }
    Path(options.out).parent.mkdir(parents=True, exist_ok=True)
    Path(options.out).write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))
    print()
    arms = ("correction", "control", "clean")
    print("| policy | " + " | ".join(f"{tier} {arm}" for tier in tiers for arm in arms) + " |")
    print("| " + " | ".join(["---"] * (1 + len(arms) * len(tiers))) + " |")
    for policy in ladder.POLICIES:
        cells = [f"{table[tier][policy][arm]}/{len(tiers[tier])}" for tier in tiers for arm in arms]
        print(f"| {policy} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
