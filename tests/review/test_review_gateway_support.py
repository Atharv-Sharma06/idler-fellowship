"""Shared fixtures and helpers of the gateway review tests (``test_review_gateway_*.py``).

The review of ``cascadebench.gateway`` (docs/reviews/gateway_review.md) reuses the gateway's own
test harness (a fake provider on a loopback port, a ledger in a temporary directory, a fake key)
instead of copying it.  ``tests/gateway`` is put on ``sys.path`` and the fixtures are imported
here, so a review test module only needs::

    from test_review_gateway_support import *  # noqa: F403

This module holds no test of its own.  Nothing here reaches a real provider: the only upstream
is :class:`mock_upstream.MockUpstream` on ``127.0.0.1``.
"""

from __future__ import annotations

import sys
from pathlib import Path

_GATEWAY_TESTS = Path(__file__).resolve().parents[1] / "gateway"
if str(_GATEWAY_TESTS) not in sys.path:
    sys.path.insert(0, str(_GATEWAY_TESTS))

from collections.abc import Callable  # noqa: E402
from decimal import Decimal  # noqa: E402
from typing import Any  # noqa: E402

from gwsupport import (  # noqa: E402
    EXPERIMENT,
    MODELS,
    PRICING_PATH,
    REPO_ROOT,
    Harness,
    TickingClock,
    gateway,
    key_file,
    make_config,
    make_ledger,
    mock,
    price_table,
    start_gateway,
)
from mock_upstream import (  # noqa: E402
    FAKE_KEY,
    Hang,
    MockUpstream,
    Reply,
    Reset,
    Stream,
    Truncated,
    usage,
)

D = Decimal
Factory = Callable[..., Harness]

__all__ = [
    "EXPERIMENT",
    "FAKE_KEY",
    "MODELS",
    "PRICING_PATH",
    "REPO_ROOT",
    "D",
    "Factory",
    "Hang",
    "Harness",
    "MockUpstream",
    "Reply",
    "Reset",
    "Stream",
    "TickingClock",
    "Truncated",
    "gateway",
    "key_file",
    "make_config",
    "make_ledger",
    "mock",
    "price_table",
    "provider_error",
    "start_gateway",
    "usage",
]


def provider_error(kind: str = "api_error", message: str = "x") -> dict[str, Any]:
    """An Anthropic-shaped error body."""
    return {"type": "error", "error": {"type": kind, "message": message}}
