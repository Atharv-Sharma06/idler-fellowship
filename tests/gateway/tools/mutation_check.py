"""Mutation check: break the gateway on purpose and confirm the tests notice.

Run from the repository root with the project environment: ``python tests/gateway/tools/mutation_check.py``
(takes about three minutes; edits files under src/cascadebench/gateway in place and restores them).

Each mutation edits one source file in place, runs a targeted subset of the tests, and restores
the file (always, in a finally block).  A mutation that the tests do NOT catch is reported as
SURVIVED, which would mean a missing test.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path.cwd()
SRC = ROOT / "src" / "cascadebench"

MUTATIONS = [
    (
        "ceiling check removed",
        SRC / "gateway" / "reservation.py",
        "        if exact_add(committed, amount) > limit:",
        "        if False:",
        [
            "tests/gateway/test_reservation.py",
            "tests/gateway/test_fail_closed.py",
            "tests/gateway/test_properties.py",
        ],
    ),
    (
        "uncertain billing not booked",
        SRC / "gateway" / "app.py",
        "            settlement = await asyncio.shield(\n                self._in_ledger(self.controller.settle_assumed, ticket, reason=reason)\n            )",
        "            settlement = await asyncio.shield(\n                self._in_ledger(self.controller.release_unbilled, ticket, reason=reason)\n            )",
        ["tests/gateway/test_uncertain_billing.py"],
    ),
    (
        "token check accepts anything",
        SRC / "gateway" / "app.py",
        "        if presented is None or not hmac.compare_digest(",
        "        if False and not hmac.compare_digest(",
        ["tests/gateway/test_fail_closed.py"],
    ),
    (
        "scrubber disabled",
        SRC / "gateway" / "credentials.py",
        '    def data(self, value: bytes) -> bytes:\n        """Return ``value`` with every known secret replaced."""\n',
        '    def data(self, value: bytes) -> bytes:\n        """Return ``value`` with every known secret replaced."""\n        return value\n',
        ["tests/gateway/test_no_secret_leaks.py"],
    ),
    (
        "worst case ignores the cache-write premium",
        SRC / "gateway" / "bounds.py",
        "INFER_PLACEHOLDER",
        "",
        [],
    ),
    (
        "recovery releases instead of booking",
        SRC / "gateway" / "admission.py",
        "        self._ledger.append_many(bodies)\n        return [\n            RecoveredUnit(",
        "        self._ledger.release(experiment=self._cfg.experiment, units=list(victims), reason='x')\n        return [\n            RecoveredUnit(",
        ["tests/gateway/test_recovery.py"],
    ),
    (
        "reservation not checked against the per-request cap",
        SRC / "gateway" / "app.py",
        "            if worst > self.config.per_request_cap_usd:",
        "            if False:",
        ["tests/gateway/test_fail_closed.py"],
    ),
    (
        "ledger corruption does not halt",
        SRC / "gateway" / "admission.py",
        '                "admitting requests until a person has checked it",\n                halt=True,',
        '                "admitting requests until a person has checked it",\n                halt=False,',
        ["tests/gateway/test_fail_closed.py"],
    ),
    (
        "max_tokens not required",
        SRC / "gateway" / "request.py",
        '    if "max_tokens" not in body:',
        "    if False:",
        ["tests/gateway/test_fail_closed.py"],
    ),
    (
        "unbilled errors booked in full",
        SRC / "gateway" / "app.py",
        "        if status in config.unbilled_error_statuses and _provider_error(body):",
        "        if False:",
        ["tests/gateway/test_uncertain_billing.py"],
    ),
    (
        "output tokens not priced in the worst case",
        SRC / "gateway" / "bounds.py",
        "prices.cost_bounds(model, Usage(**{field: input_tokens}, output_tokens=max_tokens)).upper",
        "prices.cost_bounds(model, Usage(**{field: input_tokens}, output_tokens=0)).upper",
        ["tests/gateway/test_properties.py", "tests/gateway/test_fail_closed.py"],
    ),
    (
        "worst case uses only the uncached input rate",
        SRC / "gateway" / "bounds.py",
        "        for field in INPUT_FIELDS\n    )",
        "        for field in INPUT_FIELDS[:1]\n    )",
        ["tests/gateway/test_properties.py"],
    ),
    (
        "model allow-list ignored",
        SRC / "gateway" / "request.py",
        "    if canonical not in config.models:",
        "    if False:",
        ["tests/gateway/test_fail_closed.py"],
    ),
    (
        "settlement books the reservation instead of the actual cost",
        SRC / "gateway" / "admission.py",
        "                amount=amount,\n                model=ticket.model,\n                source=CostSource.PRICE_TABLE,",
        "                amount=ticket.reserved,\n                model=ticket.model,\n                source=CostSource.PRICE_TABLE,",
        ["tests/gateway/test_happy_path.py"],
    ),
    (
        "rate cap off",
        SRC / "gateway" / "app.py",
        "        if len(window) >= self.config.max_requests_per_minute:",
        "        if False:",
        ["tests/gateway/test_fail_closed.py"],
    ),
]


def run(tests: list[str]) -> bool:
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode == 0


def main() -> int:
    survived = 0
    for name, path, old, new, tests in MUTATIONS:
        if not tests:
            continue
        original = path.read_text()
        if old not in original:
            print(f"SKIPPED  {name}: the code to mutate was not found")
            survived += 1
            continue
        try:
            path.write_text(original.replace(old, new, 1))
            passed = run(tests)
        finally:
            path.write_text(original)
        print(f"{'SURVIVED' if passed else 'killed  '} {name}")
        survived += passed
    return survived


if __name__ == "__main__":
    raise SystemExit(main())
