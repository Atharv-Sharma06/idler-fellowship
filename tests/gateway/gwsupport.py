"""Shared helpers and fixtures for the gateway tests (and for ``tests/review/test_review_gateway_*``).

Everything here is local: a fake provider on a loopback port, a ledger in a temporary directory,
a fake key.  No test reads a real credential, opens a connection to the Internet, or records an
authorization anywhere but in its own temporary ledger.

Why this is not simply ``conftest.py``: several test directories have a ``conftest.py`` and none
of them is a package, so ``from conftest import X`` resolves to whichever ``conftest`` module was
imported last.  ``pytest tests/gateway tests/budget`` therefore failed at collection with an
ImportError.  This module has a name that is unique in the whole test tree; ``conftest.py``
re-exports the fixtures so pytest finds them, and the test modules import the helper classes
from here.
"""

from __future__ import annotations

import json
import os

# Before anything imports LiteLLM or Harbor: no price-table download, no telemetry.
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
os.environ["HARBOR_TELEMETRY"] = "0"

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from mock_upstream import FAKE_KEY, MockUpstream

from cascadebench.budget import Ledger, PriceTable, load_price_table, record_authorization
from cascadebench.gateway import GatewayConfig, GatewayServer

REPO_ROOT = Path(__file__).resolve().parents[2]
PRICING_PATH = REPO_ROOT / "configs" / "pricing.toml"
#: The date of the real price table. The tests' clocks are set relative to it, so that
#: re-reading the live prices on the day of a run (docs/PILOT_RUNBOOK.md 0.4), which moves
#: as_of, does not break them.
PRICES_AS_OF: date = load_price_table(PRICING_PATH).as_of
EXPERIMENT = "pilot"
MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2")

__all__ = [
    "EXPERIMENT",
    "MODELS",
    "PRICES_AS_OF",
    "PRICING_PATH",
    "REPO_ROOT",
    "Harness",
    "TickingClock",
    "gateway",
    "key_file",
    "make_config",
    "make_ledger",
    "mock",
    "price_table",
    "start_gateway",
]


class TickingClock:
    """Deterministic ledger clock: one second per call."""

    def __init__(self) -> None:
        self._now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        current = self._now
        self._now = current + timedelta(seconds=1)
        return current


def make_ledger(path: Path, *, grant: str = "200", limit: str | None = "17") -> Ledger:
    """A ledger with a credit grant and (unless ``limit`` is None) an authorization."""
    ledger = Ledger(path, lock_timeout_s=60, clock=TickingClock())
    if grant:
        ledger.grant(amount=Decimal(grant), source="test credit", ref="test-grant")
    if limit is not None:
        record_authorization(
            ledger,
            experiment=EXPERIMENT,
            limit=Decimal(limit),
            approved_by="test suite",
            instruction="unit test on a ledger in a temporary directory",
        )
    return ledger


@pytest.fixture(scope="session")
def price_table() -> PriceTable:
    return load_price_table(PRICING_PATH)


@pytest.fixture
def mock() -> Iterator[MockUpstream]:
    with MockUpstream() as upstream:
        yield upstream


@pytest.fixture
def key_file(tmp_path: Path) -> Path:
    path = tmp_path / "keys" / "provider.key"
    path.parent.mkdir()
    path.write_text(FAKE_KEY + "\n", encoding="ascii")
    path.chmod(0o600)
    return path


@dataclass
class Harness:
    """A running gateway, its fake provider, its ledger and an HTTP client."""

    server: GatewayServer
    mock: MockUpstream
    config: GatewayConfig
    ledger: Ledger
    token: str
    client: httpx.Client
    extra_clients: list[httpx.Client] = field(default_factory=list)

    @property
    def base_url(self) -> str:
        return self.server.base_url

    def body(self, **fields: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": "claude-opus-5-5",
            "max_tokens": 1000,
            "messages": [{"role": "user", "content": "hello"}],
        }
        body.update(fields)
        return {key: value for key, value in body.items() if value is not None}

    def post(
        self,
        body: dict[str, Any] | bytes | None = None,
        *,
        headers: dict[str, str] | None = None,
        token: str | None = ...,  # type: ignore[assignment]
        **fields: Any,
    ) -> httpx.Response:
        merged = {"anthropic-version": "2023-06-01", "content-type": "application/json"}
        if token is ...:
            token = self.token
        if token is not None:
            merged["x-api-key"] = token
        merged.update(headers or {})
        content = body if isinstance(body, bytes) else json.dumps(body or self.body(**fields))
        return self.client.post("/v1/messages", content=content, headers=merged)

    def log(self) -> list[dict[str, Any]]:
        path = self.config.request_log_path
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]

    def state(self):  # type: ignore[no-untyped-def]
        return self.ledger.state()

    def spent(self) -> Decimal:
        return self.ledger.state().total.spent

    def reserved(self) -> Decimal:
        return self.ledger.state().total.reserved

    def status(self) -> dict[str, Any]:
        return self.client.get("/_cb/status", headers={"x-api-key": self.token}).json()


@pytest.fixture
def make_config(tmp_path: Path, mock: MockUpstream, key_file: Path) -> Callable[..., GatewayConfig]:
    def factory(**overrides: Any) -> GatewayConfig:
        values: dict[str, Any] = {
            "experiment": EXPERIMENT,
            "ledger": tmp_path / "ledger" / "ledger.jsonl",
            "ceiling_usd": Decimal("17"),
            "per_request_cap_usd": Decimal("3"),
            "models": MODELS,
            "api_key_file": key_file,
            "upstream_base_url": mock.base_url,
            "state_dir": tmp_path / "run",
            "max_requests_per_minute": 100_000,
            "max_concurrent": 64,
            "request_timeout_s": 20.0,
            "shutdown_grace_s": 5.0,
        }
        values.update(overrides)
        return GatewayConfig(**values)

    return factory


@pytest.fixture
def start_gateway(
    tmp_path: Path, mock: MockUpstream, make_config: Callable[..., GatewayConfig]
) -> Iterator[Callable[..., Harness]]:
    started: list[Harness] = []

    def factory(
        *,
        ledger: Ledger | None = None,
        ledger_path: Path | None = None,
        grant: str = "200",
        limit: str | None = "17",
        today: Callable[[], date] | None = None,
        prepare_ledger: Callable[[Ledger], None] | None = None,
        **overrides: Any,
    ) -> Harness:
        if ledger is not None and ledger_path is None:
            ledger_path = ledger.path
        if ledger_path is not None:
            overrides["ledger"] = ledger_path
        config = make_config(**overrides)
        ledger_object = (
            ledger if ledger is not None else make_ledger(config.ledger, grant=grant, limit=limit)
        )
        if prepare_ledger is not None:
            prepare_ledger(ledger_object)
        server = GatewayServer(
            config,
            ledger=Ledger(config.ledger, lock_timeout_s=60, clock=TickingClock()),
            # the table's own date unless a test sets one: gateways built here do not age with the calendar
            today=today if today is not None else (lambda: PRICES_AS_OF),
        )
        server.start()
        client = httpx.Client(base_url=server.base_url, timeout=60.0, trust_env=False)
        harness = Harness(server, mock, config, ledger_object, server.token, client)
        started.append(harness)
        return harness

    yield factory
    for harness in started:
        harness.client.close()
        for extra in harness.extra_clients:
            extra.close()
        harness.server.stop()


@pytest.fixture
def gateway(start_gateway: Callable[..., Harness]) -> Harness:
    """A gateway with a 17 USD ceiling, a 3 USD per-request cap and a funded ledger."""
    return start_gateway()
