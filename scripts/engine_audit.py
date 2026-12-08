"""Design audit of an engine cell over many seeds (detectability and calibration, I-4).

    python scripts/engine_audit.py 30000 [--tier T1] [--seed 20261208] [--workers 20]

Draws the correction arm of the first N pairs of a tier (docs/ENGINE_DESIGN.md A.5: pair ``p`` is T1
for ``p % 3 == 0`` and T2 for ``p % 3 == 1``) of the master seed exactly as the framework does and
reports the share of instances that each data-only detector solves (the log readers, the outlier
rules, the group-shift detectors and the tray-window scans of the independent review), the range of
the z-band, the conclusion-change rate and the number of redraws.  Free: no model, no Docker.  The
output is JSON on stdout; it names no secret.  T1 draws take a fraction of a second, T2 draws
seconds (large registers): use a smaller N for T2.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def _part(args: tuple[int, str, int, int]) -> dict:
    from cascadebench.generate.cells.c1d1 import CELL
    from cascadebench.generate.engine import audit

    master, tier, start, stop = args
    return audit.simulate(CELL, master, audit.pairs_of(tier, stop - start, 3 * start))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=int)
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--workers", type=int, default=20)
    parser.add_argument("--tier", choices=("T1", "T2"), default="T1")
    options = parser.parse_args()
    from cascadebench.generate.engine import audit

    step = max(1, options.pairs // (options.workers * 8))
    jobs = [
        (options.seed, options.tier, a, min(a + step, options.pairs))
        for a in range(0, options.pairs, step)
    ]
    with ProcessPoolExecutor(options.workers) as pool:
        merged = audit.merge(list(pool.map(_part, jobs)))
    values = merged.pop("z_values")
    merged["z_quantiles"] = {
        q: values[int(len(values) * q)] for q in (0.0, 0.05, 0.25, 0.5, 0.75, 0.95)
    }
    merged["tier"] = options.tier
    merged["solved_share"] = {k: v / merged["pairs"] for k, v in sorted(merged["solved"].items())}
    merged["flip_share"] = merged["flips"] / merged["pairs"]
    print(json.dumps(merged, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
