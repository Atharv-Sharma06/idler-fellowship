"""Print a fixed battery of ``cascadebench.seeds`` outputs as JSON.

``test_core_seeds.py`` runs this file in child interpreters with different
``PYTHONHASHSEED`` values and compares the output with the same battery
evaluated in the test process.  The battery deliberately uses strings (whose
``hash()`` changes with the hash seed) as namespace parts and as the elements
that are chosen, shuffled and sampled.
"""

from __future__ import annotations

import json
import sys

from cascadebench.seeds import DeterministicRNG, derive_seed

WORDS = ["delta", "alpha", "echo", "charlie", "bravo", "golf", "foxtrot", "hotel"]


def battery() -> dict[str, object]:
    """Return a JSON-serialisable record of many seed-dependent results."""
    out: dict[str, object] = {}
    out["derive"] = [
        derive_seed(7),
        derive_seed(7, "task", "\xe9l\xe8ve", 3),
        derive_seed(-12345678901234567890, "x" * 100, bits=256),
        derive_seed(0, *WORDS, bits=32),
    ]
    rng = DeterministicRNG(2026, "hash-seed-check", "\U00002713")
    out["bits"] = [rng.randbits(width) for width in (1, 31, 64, 257)]
    out["below"] = [rng.randbelow(bound) for bound in (2, 7, 10**6, 2**70 + 3)]
    out["floats"] = [rng.random().hex() for _ in range(4)] + [rng.uniform(-1.0, 3.5).hex()]
    out["choices"] = [rng.choice(WORDS) for _ in range(10)]
    shuffled = list(WORDS)
    rng.shuffle(shuffled)
    out["shuffled"] = shuffled
    out["sample"] = rng.sample(WORDS, 5)
    out["sample_tuple"] = rng.sample(tuple(sorted(set(WORDS))), 8)
    children = [rng.spawn(word) for word in WORDS]
    out["children"] = [child.randbits(64) for child in children]
    out["position"] = rng.position
    return out


if __name__ == "__main__":
    # ``str_hash`` is what PYTHONHASHSEED changes; reporting it lets the test confirm that the
    # child interpreters really did run with different hash seeds.
    report = {"battery": battery(), "str_hash": hash("cascadebench")}
    json.dump(report, sys.stdout, sort_keys=True)
