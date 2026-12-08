"""How long does one ledger operation take as the ledger grows?  (Local, no network.)"""

from __future__ import annotations

import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

from cascadebench.budget import CostSource, Ledger, Spend, record_authorization
from cascadebench.budget.entries import Release, Reservation

root = Path(tempfile.mkdtemp(prefix="bench-", dir=sys.argv[1]))
ledger = Ledger(root / "ledger.jsonl", lock_timeout_s=60)
ledger.grant(amount=Decimal("200"), source="bench", ref="g1")
record_authorization(
    ledger, experiment="pilot", limit=Decimal("17"), approved_by="bench", instruction="bench"
)

for size in (500, 2000, 5000):
    # grow with triples reservation + spend + release
    start = len(ledger.entries())
    bodies = []
    n = start // 3 + 1
    while len(bodies) < (size * 3 - start + 2):
        unit = f"gw/bench/{n:08d}/claude-opus-5-5"
        bodies.append(Reservation(experiment="pilot", units={unit: Decimal("0.01")}, basis="b"))
        bodies.append(
            Spend(
                experiment="pilot",
                unit=unit,
                amount=Decimal("0.0004"),
                model="claude-opus-5-5",
                source=CostSource.PRICE_TABLE,
                source_ref=f"r{n}",
            )
        )
        bodies.append(Release(experiment="pilot", units={unit: Decimal("0.0096")}, reason="bench"))
        n += 1
    for i in range(0, len(bodies), 600):
        ledger.append_many(bodies[i : i + 600])
    entries = len(ledger.entries())
    t = time.perf_counter()
    for _ in range(3):
        ledger.read()
    read_ms = (time.perf_counter() - t) / 3 * 1000
    t = time.perf_counter()
    for k in range(3):
        ledger.reserve_under_ceiling(
            experiment="pilot",
            units={f"gw/bench/z{size}{k}/claude-opus-5-5": Decimal("0.01")},
            basis="b",
            ceiling=Decimal("17"),
        )
    reserve_ms = (time.perf_counter() - t) / 3 * 1000
    print(f"{entries:6d} entries: read {read_ms:7.1f} ms, reserve {reserve_ms:7.1f} ms", flush=True)
