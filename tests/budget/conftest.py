"""Shared fixtures for the budget tests.

Every ledger used here lives under pytest's temporary directory.  No test
touches a real project ledger, and none records an authorization anywhere else.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cascadebench.budget import Ledger, PriceTable, load_price_table

REPO_ROOT = Path(__file__).resolve().parents[2]
PRICING_PATH = REPO_ROOT / "configs" / "pricing.toml"


class TickingClock:
    """A deterministic clock: starts at a fixed instant and advances one second per call."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start if start is not None else datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        current = self._now
        self._now = current + timedelta(seconds=1)
        return current


@pytest.fixture(scope="session")
def price_table() -> PriceTable:
    """The project's real price table, loaded once."""
    return load_price_table(PRICING_PATH)


@pytest.fixture
def clock() -> TickingClock:
    return TickingClock()


@pytest.fixture
def ledger(tmp_path: Path, clock: TickingClock) -> Ledger:
    """An empty ledger in a fresh temporary directory, with a deterministic clock."""
    return Ledger(tmp_path / "budget" / "ledger.jsonl", clock=clock)


@pytest.fixture
def make_ledger(tmp_path: Path) -> Iterator[Callable[[str], Ledger]]:
    """Factory for additional ledgers in the same temporary directory."""

    def factory(name: str) -> Ledger:
        return Ledger(tmp_path / name / "ledger.jsonl", clock=TickingClock())

    yield factory
