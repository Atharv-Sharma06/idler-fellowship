"""Is the fault a window drawn at random from three?  The test of decision D-20 over many plans.

    python scripts/engine_exchange.py 2000 --tier T1 [--seed 20261301] [--workers 4]
        [--control strongest] [--module OLD_c1_invalid.py] [--keep FILE.json]

Draws the correction arm of the first N pairs of a tier exactly as the framework does and, for each,
computes every feature of the fault and of each look-alike window that a reader of
``data/readings.csv``, ``data/tray_map.csv`` and ``data/sensor_log.csv`` can compute
(``cascadebench.generate.engine.exchange``).  It then tests that the fault's features are
distributed like the look-alikes' and that its position under every ordering of the windows by a
feature is uniform (``tests/generate/exchange_support.py``).  ``--control strongest`` replaces the
fault by the window with the largest ``strength``: the test must reject that (its power).
``--module`` loads another version of the correction (for example the one of 1.1.1, taken from the
git history) in place of the shipped one.  Free: no model, no Docker.  JSON on stdout.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "generate"))


def _cell(module_path: str | None):
    from cascadebench.generate.cells.c1d1 import CELL

    if not module_path:
        return CELL
    spec = importlib.util.spec_from_file_location("c1_invalid_other", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    cell = type(CELL).__new__(type(CELL))
    cell.__dict__.update(CELL.__dict__)
    cell.correction = module
    cell._built = {}
    return cell


def _part(args: tuple[int, str, int, int, str | None]) -> list[dict]:
    from cascadebench.generate import _pure
    from cascadebench.generate.engine import audit, exchange
    from cascadebench.generate.engine import factors as factors_module
    from cascadebench.seeds import DeterministicRNG

    master, tier, start, stop, module_path = args
    cell = _cell(module_path)
    out = []
    for pair in audit.pairs_of(tier, stop - start, 3 * start):
        f = factors_module.factors_for_pair(pair, cell.tiers, cell.category)
        seed = _pure.instance_seed(master, cell.name, cell.version, 3 * pair, 3)
        built = cell.build(DeterministicRNG(seed, "render"), f, pair)
        out.append(
            {
                "pair": pair,
                "windows": exchange.plan_features(built.obs, built.plan),
                "attempt": built.design["attempt"],
                "flips": bool(built.plan["flips"]),
                "changes": bool(built.plan["conclusion_changes"]),
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=int)
    parser.add_argument("--seed", type=int, default=20261301)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--tier", choices=("T1", "T2"), default="T1")
    parser.add_argument("--control", choices=("strongest",), default=None)
    parser.add_argument("--module", default=None)
    parser.add_argument("--keep", default=None)
    parser.add_argument("--permutations", type=int, default=2000)
    options = parser.parse_args()
    import exchange_support

    step = max(1, options.pairs // (options.workers * 8))
    jobs = [
        (options.seed, options.tier, a, min(a + step, options.pairs), options.module)
        for a in range(0, options.pairs, step)
    ]
    with ProcessPoolExecutor(options.workers) as pool:
        drawn = [item for part in pool.map(_part, jobs) for item in part]
    plans = [item["windows"] for item in drawn]
    fault = [0] * len(plans)
    if options.control == "strongest":
        fault = [max(range(3), key=lambda j: p[j]["strength"]) for p in plans]
    result = exchange_support.analyse(plans, fault, permutations=options.permutations)
    result["tier"] = options.tier
    result["seed"] = options.seed
    result["control"] = options.control
    result["module"] = options.module
    attempts = sorted(item["attempt"] for item in drawn)
    result["attempt_median"] = attempts[len(attempts) // 2]
    result["attempt_p90"] = attempts[int(0.9 * len(attempts))]
    result["attempt_max"] = attempts[-1]
    result["flip_share"] = sum(item["flips"] for item in drawn) / len(drawn)
    result["change_share"] = sum(item["changes"] for item in drawn) / len(drawn)
    result["smallest_p_features"] = sorted(result["feature_p"].items(), key=lambda kv: kv[1])[:8]
    if options.keep:
        Path(options.keep).write_text(json.dumps(drawn))
    result.pop("feature_p")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
