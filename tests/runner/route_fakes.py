"""Fakes for the route tests (imported as ``route_fakes``): a model server, a GPU, a gateway.

Nothing here opens a socket, starts a process or contacts a provider.  ``FakeOllama`` answers the
requests of the local-model preflight from memory (its fields can be changed between calls to play
a relay that dies, a model that is replaced, a smaller context); ``FakeGateway`` plays the
runner's gateway client, with a request log the tests fill in.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from cascadebench.harbor import GatewayAttestation
from cascadebench.harbor.routes import DEFAULT_LOCAL_ALIAS
from cascadebench.runner import (
    ConditionSpec,
    CostAssumption,
    GatewayReport,
    GatewayUnavailable,
    ModelInfoSpec,
    RouteChecks,
    SamplingSpec,
)

LOCAL_URL = "http://127.0.0.1:11435/v1"
GATEWAY_URL = "http://127.0.0.1:18435"


class FakeOllama:
    """An Ollama server in memory, usable as the ``http`` of :class:`RouteChecks`."""

    def __init__(self, *, alias: str = DEFAULT_LOCAL_ALIAS) -> None:
        self.alias = alias
        self.down = False
        self.version = "0.40.19"
        self.digest = "ca6a412929ae5774d89b0f0e7739a42f2150b5537fc542e16f16bcf2f4f8e402"
        self.weights = "f5ee307a2982106a6eb82b62b2c00b575c9072145a759ae4660378acda8dcf2d"
        self.num_ctx: int | None = 65536
        self.loaded_context: int | None = 65536
        self.quantization = "Q4_K_M"
        self.known = True
        self.stays_loaded = True
        self.calls: list[tuple[str, str]] = []

    def __call__(
        self,
        method: str,
        url: str,
        body: bytes | None,
        timeout_s: float,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, bytes]:
        path = "/" + url.split("://", 1)[1].partition("/")[2]
        self.calls.append((method, path))
        if self.down:
            raise OSError("connection refused")
        if path == "/api/version":
            return self._ok({"version": self.version})
        if path == "/api/show":
            if not self.known:
                return 404, b'{"error":"model not found"}'
            parameters = "temperature 1\ntop_k 20"
            if self.num_ctx is not None:
                parameters += f"\nnum_ctx {self.num_ctx}"
            return self._ok(
                {
                    "details": {
                        "family": "qwen35moe",
                        "parameter_size": "36.0B",
                        "quantization_level": self.quantization,
                        "format": "gguf",
                        "parent_model": "qwen3.6:latest",
                    },
                    "parameters": parameters,
                    "modelfile": f"FROM /blobs/sha256-{self.weights}\nPARAMETER num_ctx 1",
                    "model_info": {"qwen35moe.context_length": 262144},
                    "modified_at": "2026-12-07T18:38:00-05:00",
                }
            )
        if path == "/api/tags":
            return self._ok(
                {
                    "models": [
                        {
                            "name": f"{self.alias}:latest",
                            "digest": self.digest,
                            "size": 23938333295,
                        }
                    ]
                }
            )
        if path == "/api/generate":
            return self._ok({"done": True, "load_duration": 1, "eval_count": 8})
        if path == "/api/ps":
            models = (
                [
                    {
                        "name": f"{self.alias}:latest",
                        "size": 24_000_000_000,
                        "size_vram": 24_000_000_000,
                        "context_length": self.loaded_context,
                    }
                ]
                if self.stays_loaded
                else []
            )
            return self._ok({"models": models})
        return 404, b"{}"

    @staticmethod
    def _ok(document: dict[str, Any]) -> tuple[int, bytes]:
        return 200, json.dumps(document).encode()


def fake_gpu() -> dict[str, Any]:
    return {
        "name": "NVIDIA GeForce RTX 5090",
        "driver": "621.24",
        "memory_used_mib": 27197,
        "memory_total_mib": 32607,
        "source": "nvidia-smi",
    }


def local_checks(ollama: FakeOllama | None = None) -> RouteChecks:
    return RouteChecks(http=ollama or FakeOllama(), gpu=fake_gpu, warm_up=True)


def local_condition(cid: str = "local-qwen", **changes: Any) -> ConditionSpec:
    params: dict[str, Any] = {
        "id": cid,
        "agent": "terminus-2",
        "route": "local",
        "model": f"openai/{DEFAULT_LOCAL_ALIAS}",
        "base_url": LOCAL_URL,
        "api_key_name": "CB_LOCAL_DUMMY",
        "api_key_value": "dummy",
        "sampling": SamplingSpec(temperature=1.0, max_tokens=8192, seed="unseeded"),
        "model_info": ModelInfoSpec(max_input_tokens=57344, max_output_tokens=8192),
    }
    params.update(changes)
    return ConditionSpec(**params)


def gateway_condition(cid: str = "opus-gw", **changes: Any) -> ConditionSpec:
    params: dict[str, Any] = {
        "id": cid,
        "agent": "terminus-2",
        "route": "gateway",
        "model": "anthropic/claude-opus-5-5",
        "base_url": GATEWAY_URL,
        "api_key_name": "CB_GATEWAY_TOKEN",
        "sampling": SamplingSpec(temperature="provider-default", max_tokens=4096, seed="unseeded"),
        "cost": CostAssumption(expected_usd="0.40", upper_usd="1.25", assumption="test fixture"),
    }
    params.update(changes)
    return ConditionSpec(**params)


@dataclass(frozen=True)
class GatewayFiles:
    """A real gateway configuration and plan on disk (what ``[routes]`` of a spec points at)."""

    config: Path
    plan: Path | None

    @property
    def routes(self) -> dict[str, str]:
        """The ``routes`` of an :class:`ExperimentSpec` that uses these files."""
        routes = {"gateway_config": str(self.config)}
        if self.plan is not None:
            routes["gateway_plan"] = str(self.plan)
        return routes


def gateway_files(
    tmp_path: Path,
    *,
    experiment: str = "rt-gw",
    cap: str | None = "4",
    max_output_tokens: int = 8192,
    models: tuple[str, ...] = ("claude-opus-5-5",),
    halt_on_account_error: bool = True,
    uncertain: str | None = "2.00",
    plan: bool = True,
    plan_condition: str = "opus-gw",
    plan_model: str = "claude-opus-5-5",
    plan_max_tokens: int = 4096,
    directory: str = "gwfiles",
    ceiling: str = "17",
    per_request_cap: str = "2.00",
    extra: dict[str, str] | None = None,
) -> GatewayFiles:
    """Write a gateway TOML (and a plan for its ``estimate``) the real gateway package reads.

    The defaults describe a sound pilot: an estimate of ``OK`` for ``gateway_condition()``.  The
    provider key file holds a placeholder, never a key (the gateway is not started).
    """
    base = tmp_path / directory
    base.mkdir(parents=True, exist_ok=True)
    key = base / "provider.key"
    key.write_text("placeholder\n")
    key.chmod(0o600)
    lines = [
        "[gateway]",
        f'experiment = "{experiment}"',
        f'ledger = "{base / "ledger.jsonl"}"',
        f'ceiling_usd = "{ceiling}"',
        f'per_request_cap_usd = "{per_request_cap}"',
        'count_tokens = "off"',  # no call to the provider's count endpoint, ever
        f"models = {json.dumps(list(models))}",
        f'api_key_file = "{key}"',
        f'state_dir = "{base / "state"}"',
        f"max_output_tokens = {max_output_tokens}",
        "allow_stale_prices = true",
        f"halt_on_account_error = {str(halt_on_account_error).lower()}",
    ]
    if cap is not None:
        lines.append(f'per_session_cap_usd = "{cap}"')
    if uncertain is not None:
        lines.append(f'max_uncertain_spend_usd = "{uncertain}"')
    lines += [f"{key} = {value}" for key, value in (extra or {}).items()]  # raw TOML values
    config = base / "gateway.toml"
    config.write_text("\n".join(lines) + "\n")
    plan_path: Path | None = None
    if plan:
        plan_path = base / "plan.toml"
        plan_path.write_text(
            "[plan]\n"
            'name = "rt-plan"\n'
            'ceiling_usd = "17"\n'
            "concurrency = 2\n"
            "[[conditions]]\n"
            f'id = "{plan_condition}"\n'
            f'model = "{plan_model}"\n'
            "trials = 4\n"
            f"max_tokens = {plan_max_tokens}\n"
            "[conditions.typical]\n"
            "requests = 10\nprefix_tokens = 4000\ntool_result_tokens = 400\n"
            "output_tokens = 400\nuncached_input_tokens = 100\n"
            "[conditions.pessimistic]\n"
            "requests = 25\nprefix_tokens = 4000\ntool_result_tokens = 800\n"
            "output_tokens = 800\nuncached_input_tokens = 200\n"
        )
    return GatewayFiles(config=config, plan=plan_path)


def log_row(session: str, *, key: str | None = None, **fields: Any) -> dict[str, Any]:
    """A line of the gateway's request log: ``client_session`` and the ``session_key`` it maps to.

    ``key`` defaults to ``session`` (a trial's own id); give the trial's id as ``key`` for a
    ``<id>-summarization-1-summary`` or ``<id>-cont-1`` client session.
    """
    row: dict[str, Any] = {
        "client_session": session,
        "session_key": key if key is not None else session,
        "outcome": "ok",
        "status": 200,
    }
    row.update(fields)
    return row


def real_refusal_text(
    code: str, message: str = "the budget does not allow this request", *, paused: bool = False
) -> str:
    """What LiteLLM raises for one of the gateway's own refusals, built by the gateway's own code.

    ``cascadebench.gateway.errors`` builds the client text and the Anthropic error envelope, and the
    real ``litellm.AuthenticationError`` (or ``RateLimitError`` for a transient refusal) wraps it
    the way Harbor records it in ``exception_message``; nothing here is hand-written text.
    """
    import litellm

    from cascadebench.gateway.errors import Refusal, error_envelope

    refusal = Refusal(code, message, retryable=paused)
    body = json.dumps(error_envelope(refusal.http_status, refusal.client_text, "req_test"))
    error_class = litellm.RateLimitError if paused else litellm.AuthenticationError
    error = error_class(
        message=f"AnthropicException - {body}", llm_provider="anthropic", model="claude-opus-5-5"
    )
    return str(error)


class FakeGateway:
    """The runner's gateway client, in memory (``attest``, ``status`` and ``request_log``)."""

    def __init__(self, tmp_path: Path, *, experiment: str, available: str = "10") -> None:
        self.experiment = experiment
        self.available = Decimal(available)
        self.unavailable: str | None = None
        self.rows: list[dict[str, Any]] = []
        self.sessions: dict[str, dict[str, Any]] = {}
        self.status_error: str | None = None
        self.log_error: str | None = None
        self.attested = 0
        token = tmp_path / "gateway-token"
        token.write_text("token-for-tests\n")
        token.chmod(0o600)
        self.token_file = token

    def refused_for_cap(self, key: str) -> None:
        """Mark session ``key`` as refused for its own cap in the per-session records."""
        self.sessions[key] = {
            "spent_usd": "0.3",
            "reserved_usd": "0",
            "committed_usd": "0.3",
            "cap_usd": "4",
            "refused_for_cap": True,
            "cap_refusals": 1,
        }

    def status(self, config_path: Path) -> dict[str, Any]:
        if self.status_error is not None:
            raise GatewayUnavailable(self.status_error)
        return {"schema_version": 1, "sessions": dict(self.sessions)}

    def attest(
        self, config_path: Path, *, base_url: str, experiment: str, ledger: Path | None
    ) -> GatewayReport:
        if self.unavailable is not None:
            raise GatewayUnavailable(self.unavailable)
        self.attested += 1
        attestation = GatewayAttestation(
            base_url=base_url,
            experiment=experiment,
            ledger=str(ledger),
            session="s1",
            token_file=self.token_file,
            checked_at=datetime.now(UTC),
            available_under_ceiling_usd=str(self.available),
        )
        return GatewayReport(
            attestation=attestation,
            halted=False,
            ceiling_usd=Decimal("17"),
            spent_usd=Decimal("0"),
            reserved_usd=Decimal("0"),
            available_under_ceiling_usd=self.available,
            authorization_usd=Decimal("17"),
            request_log=None,
            per_session_cap_usd=Decimal("4"),
            status={"schema_version": 1, "ready": True},
        )

    def request_log(self, config_path: Path) -> list[dict[str, Any]]:
        if self.log_error is not None:
            raise GatewayUnavailable(self.log_error)
        return list(self.rows)
