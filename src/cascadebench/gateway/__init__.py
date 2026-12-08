"""Host-side spend-bounding gateway for paid model requests.

Terminus-2 has no spending limit of its own, and the task container (which has no network) is
not where it calls the provider: the Harbor process on the host does.  This package is the
component every paid model request must pass through.  It speaks the Anthropic Messages API on
a loopback port, holds the real API key (which never enters Harbor), reserves each request's
worst-case cost atomically on the :mod:`cascadebench.budget` ledger *before* forwarding it, and
settles the actual cost afterwards.  If a request cannot be reserved, the ledger cannot be
verified, or billing is uncertain, it fails closed.

Read ``docs/GATEWAY.md`` first.  Modules:

``config``       the configuration (TOML), strict
``credentials``  the real key and the per-run client token; redaction
``errors``       refusals and what the client sees
``request``      allow-list validation of a Messages API request
``bounds``       worst-case cost, input-token bounds, exact cost of reported usage
``admission``    the only code that talks to the ledger (reserve, settle, recover)
``app``          the ASGI application: the pipeline, forwarding, streaming, settlement
``upstream``     the only code that holds the key and talks to the provider
``server``       single-instance lock, recovery, loopback socket, uvicorn; SIGINT and SIGTERM as a
                 graceful stop (``StopSignals``)
``reqlog``       the JSON-lines request log
``estimate``     cost and feasibility of a pilot plan
``status``       the machine-readable status (``status --json``): readiness, halt, budget,
                 open reservations, per-session totals and cap refusals
``cli``          ``python -m cascadebench.gateway {serve,verify,status,recover,estimate}``

The reservation under the absolute ceiling (and the per-session cap) is a public primitive of
the budget package, :meth:`cascadebench.budget.Ledger.reserve_under_ceiling`.
"""

from __future__ import annotations

from cascadebench.gateway.admission import BudgetController, Ticket
from cascadebench.gateway.app import GatewayApp
from cascadebench.gateway.bounds import price_usage, worst_case_cost
from cascadebench.gateway.config import GatewayConfig, load_config
from cascadebench.gateway.credentials import Scrubber, Secret, generate_token, load_api_key
from cascadebench.gateway.errors import ConfigError, GatewayError, Refusal, StartupError
from cascadebench.gateway.estimate import PlanReport, PlanSpec, evaluate_plan, load_plan
from cascadebench.gateway.server import GatewayServer, StopSignals

__all__ = [
    "BudgetController",
    "ConfigError",
    "GatewayApp",
    "GatewayConfig",
    "GatewayError",
    "GatewayServer",
    "PlanReport",
    "PlanSpec",
    "Refusal",
    "Scrubber",
    "Secret",
    "StartupError",
    "StopSignals",
    "Ticket",
    "evaluate_plan",
    "generate_token",
    "load_api_key",
    "load_config",
    "load_plan",
    "price_usage",
    "worst_case_cost",
]
