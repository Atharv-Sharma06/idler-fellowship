"""Design audit of an engine cell over many seeds (detectability and calibration, I-4).

    python scripts/engine_audit.py 30000 [--seed 20261208] [--workers 6]

Draws the correction arm of pairs ``0 .. N-1`` of the master seed exactly as the framework does and
reports the share of instances that each data-only detector solves, the range of the z-band, the
conclusion-change rate and the number of redraws.  Free: no model, no Docker.  The output is JSON on
stdout; it names no secret.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def _part(args: tuple[int, int, int]) -> dict:
    from cascadebench.generate.cells.c1d1 import CELL
    from cascadebench.generate.engine import audit

    master, start, stop = args
    return audit.simulate(CELL, master, range(start, stop))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=int)
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--workers", type=int, default=6)
    options = parser.parse_args()
    from cascadebench.generate.engine import audit

    step = max(1, options.pairs // (options.workers * 8))
    jobs = [(options.seed, a, min(a + step, options.pairs)) for a in range(0, options.pairs, step)]
    with ProcessPoolExecutor(options.workers) as pool:
        merged = audit.merge(list(pool.map(_part, jobs)))
    values = merged.pop("z_values")
    merged["z_quantiles"] = {
        q: values[int(len(values) * q)] for q in (0.0, 0.05, 0.25, 0.5, 0.75, 0.95)
    }
    merged["solved_share"] = {k: v / merged["pairs"] for k, v in sorted(merged["solved"].items())}
    print(json.dumps(merged, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
