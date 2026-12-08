"""Routes: where a condition's model calls go, and the rules that keep each route honest.

Every condition declares one route.  The route decides who can spend money and
which endpoint the model calls may reach, and it is checked twice (when the
experiment spec is loaded, and again when a Harbor job is built and launched)
with the very same function, :func:`check_route`:

==========  ==========================================================  =========
route       what it is                                                  costs
==========  ==========================================================  =========
``free``    ``oracle`` and ``nop``: no model is called                  nothing
``direct``  an in-container agent (``claude-code``) talks to the        money
            provider itself; the per-trial cap, the secrets file and
            the budget permit are the bound
``local``   the host-side agent (Terminus-2) talks to an OpenAI-        nothing
            compatible server on the WSL loopback (the Ollama relay)
``gateway`` the host-side agent talks to the local spend-bounding       money
            gateway on the WSL loopback; the ledger, an authorization
            and the gateway are the bound
==========  ==========================================================  =========

Why the rules are so literal: a *local* condition must be unable to spend
money, whatever mistake is made in a file.  So the endpoint must be an ``http``
URL whose host is spelled exactly ``127.0.0.1``, ``localhost`` or ``[::1]``,
the port must be in a configured allow-list that never contains the gateway's
port, the model must be ``openai/<alias>`` with the alias in an allow-list, and
the "API key" is a short literal dummy held in the spec itself and selected by
name.  Anything that looks like a credential is refused.  Nothing here reads
the environment, a file with secrets, or the network.

A *direct* condition may not set a ``base_url`` at all (it has no business
sending a provider key anywhere else), and a host-side agent may not use the
direct route (it has no per-trial spend cap of its own).

This module is the one place that lists which agents may run on which route
(:data:`ROUTE_AGENTS`); the runner, the launcher and the tests all use it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "DEFAULT_GATEWAY_PORT",
    "DEFAULT_LOCAL_ALIAS",
    "DEFAULT_LOCAL_CONTEXT_TOKENS",
    "DEFAULT_LOCAL_PORT",
    "DEFAULT_ROUTE_POLICY",
    "DEFAULT_TEMPERATURE",
    "ENDPOINT_KWARGS",
    "FREE_AGENTS",
    "GATEWAY_AGENT_OPTIONS",
    "GATEWAY_MODEL_PREFIX",
    "GATEWAY_SESSION_HEADERS",
    "HOST_SIDE_AGENTS",
    "LOCAL_KEY_PREFIX",
    "LOCAL_MODEL_PREFIX",
    "LOOPBACK_HOSTS",
    "PAID_SAMPLING",
    "PAID_TEMPERATURE_MAX",
    "PROVIDER_DEFAULT",
    "ROUTES",
    "ROUTE_AGENTS",
    "LoopbackUrl",
    "Route",
    "RouteError",
    "RoutePolicy",
    "RouteRequest",
    "check_dummy_key",
    "check_harbor_config",
    "check_route",
    "default_route",
    "is_free_agent",
    "is_host_side_agent",
    "looks_like_credential",
    "model_kind",
    "parse_loopback_url",
    "route_is_paid",
    "task_network_isolated",
]

Route = Literal["free", "direct", "local", "gateway"]

#: Every route, in the order they are documented.
ROUTES: Final = ("free", "direct", "local", "gateway")

#: Agents that never call a model and therefore never cost money.
FREE_AGENTS: Final = frozenset({"oracle", "nop"})

#: Agents whose model calls are made by the Harbor process on the host (not in the task
#: container).  Terminus-2 drives the task shell through ``docker exec`` and calls the model
#: from the host.  Only these agents can use the ``local`` and ``gateway`` routes, and they
#: cannot use ``direct`` (they have no per-trial spend cap of their own).
HOST_SIDE_AGENTS: Final = frozenset({"terminus-2"})

#: Which agents may run on which route; ``None`` means "any agent that is neither free nor
#: host-side" (the in-container agents, each of which brings its own provider access and cap).
ROUTE_AGENTS: Final[Mapping[str, frozenset[str] | None]] = {
    "free": FREE_AGENTS,
    "direct": None,
    "local": HOST_SIDE_AGENTS,
    "gateway": HOST_SIDE_AGENTS,
}

#: The local alias verified on this workstation (Qwen3.6-35B-A3B, Q4_K_M, 65,536-token context).
DEFAULT_LOCAL_ALIAS: Final = "cb-qwen36-35b-a3b-q4km-c64k"
DEFAULT_LOCAL_CONTEXT_TOKENS: Final = 65_536
#: The WSL loopback port of the Ollama relay (``scripts/local_llm/relay.sh``).
DEFAULT_LOCAL_PORT: Final = 11435
#: The WSL loopback port of the spend-bounding gateway.  Deliberately far from the local port,
#: so that a typo cannot turn one route into the other.
DEFAULT_GATEWAY_PORT: Final = 18435

#: LiteLLM model id prefix of the local route (any OpenAI-compatible server).
LOCAL_MODEL_PREFIX: Final = "openai/"
#: LiteLLM model id prefix of the gateway route (the gateway speaks the Anthropic Messages API).
GATEWAY_MODEL_PREFIX: Final = "anthropic/"
#: Names of the dummy key variables of the local route.
LOCAL_KEY_PREFIX: Final = "CB_LOCAL_"
#: The header through which Terminus-2 sends its per-trial session id; the gateway attributes
#: every request (and so its cost and any refusal) to a trial through it (docs/GATEWAY.md 4).
GATEWAY_SESSION_HEADERS: Final = ("X-Session-ID",)
_ESTIMATE_FLAG: Final = re.compile(r"[A-Z][A-Z0-9_]{2,63}")

#: The only spellings of a loopback host that a route accepts, compared as exact text.
LOOPBACK_HOSTS: Final = ("127.0.0.1", "localhost", "[::1]")

#: Agent kwargs that would move an endpoint; never allowed in ``kwargs`` of any condition.
ENDPOINT_KWARGS: Final = frozenset({"api_base", "base_url", "llm_kwargs", "api_version"})

#: What a condition's ``sampling.temperature`` says when it sends no temperature at all: the
#: provider's own default applies and nothing is claimed about it.  The word is written in the spec
#: and recorded in its hash and in the manifest; the agent options carry no ``temperature`` then
#: (Terminus-2 sends none when it is ``None``).
PROVIDER_DEFAULT: Final = "provider-default"

#: The default sampling temperature of the Claude API: the one number that a model which rejects
#: every non-default value still accepts.
DEFAULT_TEMPERATURE: Final = 1.0

#: The largest temperature the Claude API accepts (API version 2023-06-01: "must be 0.0-1.0"), which
#: is narrower than the 0 to 2 of an OpenAI-style local server: a paid condition may not send more.
PAID_TEMPERATURE_MAX: Final = 1.0

#: How each model of the paid (gateway) route treats a sampling temperature that the *client* sets,
#: by model id (without the ``anthropic/`` prefix).  The one place that says so:
#:
#: * ``"none"``: the model removed ``temperature``, ``top_p`` and ``top_k``: any value is HTTP 400;
#: * ``"default"``: only the default (1.0) is accepted: any other value is HTTP 400;
#: * ``"range"``: a value of the API's own range, 0.0 to :data:`PAID_TEMPERATURE_MAX`.
#:
#: Source: the Claude API reference, "Thinking & Effort" table and its error list (the claude-api
#: skill, models cached 2026-11-03), checked by the orchestrator on 2026-12-08.  Not tested against
#: the provider: the canary is the first real test.  A model that is not in the table fails closed
#: (it is sent no temperature), and ``tests/harbor/test_harbor_paid_sampling.py`` fails when a model
#: of ``configs/pricing.toml`` is missing here.  An API version of 2026-10-21 or later rejects the
#: three parameters on every model; the gateway forwards only 2023-06-01
#: (``allowed_anthropic_versions``).
PAID_SAMPLING: Final[Mapping[str, str]] = MappingProxyType(
    {
        # removed: any value is rejected
        "claude-fable-5-2": "none",
        "claude-fable-5-1": "none",
        "claude-fable-5": "none",
        "claude-mythos-5-2": "none",
        "claude-mythos-5-1": "none",
        "claude-mythos-5": "none",
        "claude-opus-5-5": "none",
        "claude-opus-5": "none",
        "claude-opus-4-8": "none",
        "claude-opus-4-7": "none",
        "claude-sonnet-5": "none",
        # non-default values are rejected
        "claude-sonnet-5-5": "default",
        "claude-haiku-5-5": "default",
        # still accepted (rejected with API version 2026-10-21 or later)
        "claude-opus-4-6": "range",
        "claude-opus-4-5": "range",
        "claude-sonnet-4-6": "range",
        "claude-haiku-4-5": "range",
    }
)

#: The agent options a ``gateway`` (paid) condition may carry, by name: everything else is refused.
#: Each is either set by the runner from a dedicated field of the condition (and checked on its
#: own) or a bound of the agent loop with no effect on what a request contains beyond its size.
#: Adding a name is a decision about the paid route: say why in a comment.
GATEWAY_AGENT_OPTIONS: Final = frozenset(
    {
        # set by the runner from sampling, model_info, effort and the route
        "temperature",
        "llm_call_kwargs",
        "model_info",
        "record_terminal_session",
        "session_id_headers",
        "reasoning_effort",
        # bounds and housekeeping of the loop, written by the owner under ``kwargs``
        "max_turns",
        "enable_summarize",
        "proactive_summarization_threshold",
        "parser_name",
    }
)

#: Options that are refused on a ``gateway`` condition, with the reason that the message gives.
_GATEWAY_REFUSED_OPTIONS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "extra_env": (
            "Terminus-2 puts it into the shell environment of the task container: a channel from"
            " the specification into the container"
        ),
        "llm_backend": "only the LiteLLM client has been checked against the gateway",
        "use_responses_api": (
            "it sends to a path that the gateway does not serve (POST /v1/messages only)"
        ),
        "max_thinking_tokens": (
            "it asks for a fixed thinking budget (budget_tokens), which the Claude 5.5 models"
            " reject with HTTP 400; thinking depth is set with the condition's effort"
        ),
        "interleaved_thinking": (
            "it puts the model's reasoning back into the prompt, which has not been checked"
        ),
    }
)

_ENV_NAME: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ALIAS: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$")
_LOCAL_KEY_NAME: Final = re.compile(r"^CB_LOCAL_[A-Z0-9_]{1,40}$")
# A dummy key is a few lower-case words: "dummy", "not-a-key", "local-dummy".
_DUMMY_VALUE: Final = re.compile(r"^[a-z][a-z0-9]{0,9}(?:[-_][a-z0-9]{1,10}){0,2}$")
_CREDENTIAL_WORDS: Final = re.compile(
    r"^(?:sk|pk|rk|ak|key|tok|token|secret|pass|passwd|password|bearer|ghp|gho|ghs|xox[abprs]|"
    r"akia|aiza|eyj)(?:[-_]|$)",
    re.IGNORECASE,
)
_CREDENTIAL_SHAPES: Final = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    # a long unbroken token of key characters (hex, base64url) with letters and digits; a path
    # (it has slashes) or a plain word is not one
    re.compile(
        r"(?<![A-Za-z0-9_/.-])(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])"
        r"[A-Za-z0-9_-]{40,}(?![A-Za-z0-9_/.-])"
    ),
)
_MODEL_INFO_KEYS: Final = frozenset(
    {"max_input_tokens", "max_output_tokens", "input_cost_per_token", "output_cost_per_token"}
)


class RouteError(ValueError):
    """A condition's route, or something it needs, is invalid (always names the route)."""


# --------------------------------------------------------------------------- basic predicates


def is_free_agent(name: str) -> bool:
    """Whether the agent ``name`` is free (``oracle`` or ``nop``)."""
    return name in FREE_AGENTS


def is_host_side_agent(name: str) -> bool:
    """Whether ``name`` makes its model calls in the Harbor process on the host."""
    return name in HOST_SIDE_AGENTS


def default_route(agent: str) -> str:
    """The route a condition has when it declares none: ``free`` for ``oracle``/``nop``, else ``direct``."""
    return "free" if is_free_agent(agent) else "direct"


def route_is_paid(route: str) -> bool:
    """Whether a route can spend money: ``direct`` and ``gateway`` can, ``free`` and ``local`` cannot."""
    return route in ("direct", "gateway")


def model_kind(route: str) -> str | None:
    """``"local"`` or ``"api"`` for routes that call a model, ``None`` for ``free``."""
    if route == "local":
        return "local"
    if route in ("direct", "gateway"):
        return "api"
    return None


def looks_like_credential(text: str) -> bool:
    """Whether ``text`` contains something shaped like an API key or token."""
    return any(shape.search(text) for shape in _CREDENTIAL_SHAPES)


# --------------------------------------------------------------------------- the policy


class RoutePolicy(BaseModel):
    """The configured allow-lists of the host-side routes.

    Attributes:
        local_aliases: Model aliases the local route may use, each with the context length
            (tokens) its server is configured with.  Default: the alias verified on this
            workstation at 65,536 tokens.
        local_ports: Loopback ports a local endpoint may use (default: the relay's 11435).
        gateway_port: The one loopback port a gateway endpoint may use.  It must not be in
            ``local_ports``: a local condition can never reach the gateway.
        gateway_config: Path of the gateway's own TOML (required by a ``gateway`` condition):
            the spec is checked against it when it is loaded (per-trial cost cap, models,
            ``max_tokens``) and the preflight cross-checks the running gateway against it
            (experiment name, host, port).
        gateway_plan: Optional path of the pilot plan used with the gateway's ``estimate``
            (docs/GATEWAY.md section 9): ``cb run --dry-run`` prints its verdict and flags, and a
            real run is refused while the verdict is ``NOT_FEASIBLE`` or has a flag that is not in
            ``accepted_estimate_flags``.
        accepted_estimate_flags: Flags of the estimate (for example ``TAIL_STARVATION``) that the
            budget owner has accepted knowingly, in writing, by listing them in the spec.  A
            ``NOT_FEASIBLE`` verdict is never accepted.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    local_aliases: dict[str, int] = Field(
        default_factory=lambda: {DEFAULT_LOCAL_ALIAS: DEFAULT_LOCAL_CONTEXT_TOKENS}
    )
    local_ports: tuple[int, ...] = (DEFAULT_LOCAL_PORT,)
    gateway_port: int = DEFAULT_GATEWAY_PORT
    gateway_config: str | None = None
    gateway_plan: str | None = None
    accepted_estimate_flags: tuple[str, ...] = ()

    @field_validator("local_aliases")
    @classmethod
    def _aliases(cls, value: dict[str, int]) -> dict[str, int]:
        if not value:
            raise ValueError("local_aliases must list at least one alias")
        for alias, context in value.items():
            if not _ALIAS.fullmatch(alias):
                raise ValueError(f"local alias {alias!r} is not a plain model name")
            if isinstance(context, bool) or not isinstance(context, int) or context < 512:
                raise ValueError(f"local alias {alias!r}: context tokens must be an integer >= 512")
        return dict(sorted(value.items()))

    @field_validator("local_ports")
    @classmethod
    def _ports(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not value:
            raise ValueError("local_ports must list at least one port")
        for port in value:
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise ValueError(f"local port {port!r} is not a TCP port")
        return tuple(sorted(set(value)))

    @field_validator("gateway_port")
    @classmethod
    def _gateway_port(cls, value: int) -> int:
        if isinstance(value, bool) or not 1 <= value <= 65535:
            raise ValueError(f"gateway_port {value!r} is not a TCP port")
        return value

    @field_validator("accepted_estimate_flags")
    @classmethod
    def _flags(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for flag in value:
            if not isinstance(flag, str) or not _ESTIMATE_FLAG.fullmatch(flag):
                raise ValueError(f"accepted_estimate_flags: {flag!r} is not an estimate flag name")
        return tuple(sorted(set(value)))

    @model_validator(mode="after")
    def _disjoint(self) -> RoutePolicy:
        if self.gateway_port in self.local_ports:
            raise ValueError(
                f"gateway_port {self.gateway_port} is also a local port: a local condition could"
                " then reach the paid gateway. Use different ports"
            )
        return self

    @property
    def is_default(self) -> bool:
        """Whether this is the built-in policy (it is then left out of the spec hash)."""
        return self == DEFAULT_ROUTE_POLICY


DEFAULT_ROUTE_POLICY: Final = RoutePolicy()


# --------------------------------------------------------------------------- loopback URLs


@dataclass(frozen=True)
class LoopbackUrl:
    """A parsed loopback URL: ``scheme://host:port`` plus a path."""

    url: str
    host: str
    port: int
    path: str

    @property
    def origin(self) -> str:
        """``http://host:port`` (no path)."""
        return f"http://{self.host}:{self.port}"


def parse_loopback_url(url: Any, *, what: str, paths: tuple[str, ...]) -> LoopbackUrl:
    """Parse ``url``, which must be a plain ``http`` URL on a loopback host with an explicit port.

    The host text must be exactly one of :data:`LOOPBACK_HOSTS` (no ``127.0.0.2``, ``0.0.0.0``,
    ``127.1``, ``LOCALHOST``, ``localhost.``, no user info, no query, no fragment) and the path
    one of ``paths`` (a trailing slash is ignored).  Nothing is resolved or contacted.

    Raises:
        RouteError: The URL is not acceptable; the message says why.
    """
    if not isinstance(url, str) or not url:
        raise RouteError(f"{what}: a base_url is required (a string such as http://127.0.0.1:PORT)")
    if url != url.strip() or any(ord(ch) < 33 or ord(ch) == 127 for ch in url):
        raise RouteError(f"{what}: the base_url contains spaces or control characters: {url!r}")
    scheme, sep, rest = url.partition("://")
    if not sep or scheme != "http":
        raise RouteError(
            f"{what}: the base_url must start with http:// (a loopback server, no TLS), got {url!r}"
        )
    if any(ch in rest for ch in "?#;") or "\\" in rest:
        raise RouteError(f"{what}: the base_url must not carry a query, fragment or parameters")
    netloc, slash, tail = rest.partition("/")
    path = (slash + tail).rstrip("/") if slash else ""
    if "@" in netloc:
        raise RouteError(f"{what}: the base_url must not carry user information")
    if netloc.startswith("["):
        close = netloc.find("]")
        host = netloc[: close + 1] if close != -1 else netloc
        port_text = netloc[close + 1 :].removeprefix(":") if close != -1 else ""
        has_port = netloc[close + 1 :].startswith(":") if close != -1 else False
    else:
        host, colon, port_text = netloc.partition(":")
        has_port = bool(colon)
    if host not in LOOPBACK_HOSTS:
        raise RouteError(
            f"{what}: the host of the base_url must be exactly 127.0.0.1, localhost or [::1],"
            f" got {host!r} ({url!r}); a non-loopback endpoint is never allowed on this route"
        )
    if not has_port or not port_text.isascii() or not port_text.isdigit():
        raise RouteError(f"{what}: the base_url needs an explicit numeric port, got {url!r}")
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise RouteError(f"{what}: port {port} is not a TCP port")
    if path not in paths:
        allowed = " or ".join(repr(p or "(none)") for p in paths)
        raise RouteError(f"{what}: the path of the base_url must be {allowed}, got {path!r}")
    return LoopbackUrl(url=url, host=host, port=port, path=path)


# --------------------------------------------------------------------------- the dummy key


def check_dummy_key(name: Any, value: Any, *, what: str) -> None:
    """Check the dummy API key of a local condition (its variable name and its literal value).

    The variable must be named ``CB_LOCAL_<NAME>``; the value must be a few lower-case words
    (``dummy``, ``not-a-key``) and must not start like a credential (``sk-``, ``key``,
    ``token``, ...).  A real key is never a short lower-case word, and a mistake is refused.

    Raises:
        RouteError: The name or value is not acceptable.
    """
    if not isinstance(name, str) or not _LOCAL_KEY_NAME.fullmatch(name):
        raise RouteError(
            f"{what}: api_key_name must be CB_LOCAL_<NAME> (the local server ignores the key;"
            f" a real key variable must never be selected), got {name!r}"
        )
    if not isinstance(value, str) or not value:
        raise RouteError(
            f'{what}: api_key_value is required: the literal dummy (for example "dummy"); the'
            " local server ignores it and no secrets file is used"
        )
    if (
        not _DUMMY_VALUE.fullmatch(value)
        or _CREDENTIAL_WORDS.match(value)
        or looks_like_credential(value)
    ):
        raise RouteError(
            f"{what}: api_key_value does not look like a dummy (it must be a few lower-case"
            ' words such as "dummy" or "not-a-key", and must not look like a credential)'
        )


# --------------------------------------------------------------------------- the request


@dataclass(frozen=True)
class RouteRequest:
    """What :func:`check_route` looks at: one condition or agent entry, flattened.

    ``kwargs`` holds every agent option as it will be sent to Harbor (strings and structured
    values such as ``model_info`` and ``llm_call_kwargs``).
    """

    agent: str
    route: str
    model: str | None = None
    base_url: str | None = None
    api_key_name: str | None = None
    api_key_value: str | None = None
    kwargs: Mapping[str, Any] = field(default_factory=dict)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _strings(item)]
    return []


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_endpoint_kwargs(request: RouteRequest, what: str) -> None:
    for name in request.kwargs:
        if name in ENDPOINT_KWARGS:
            raise RouteError(
                f"{what}: the agent option {name!r} would set an endpoint or key; the endpoint is"
                " set only through the condition's base_url and the key by api_key_name"
            )


def _temperature_number(value: Any) -> float | None:
    """``value`` as a temperature from 0 to 2 (a number or numeric text), else ``None``."""
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    if not _is_number(value) or not 0 <= float(value) <= 2:  # a NaN fails both comparisons
        return None
    return float(value)


def _check_local_temperature(request: RouteRequest, what: str) -> None:
    """A local condition states its temperature as a number: a local server's default is not a
    setting that was chosen or recorded (docs/LOCAL_MODELS.md)."""
    if _temperature_number(request.kwargs.get("temperature")) is None:
        raise RouteError(
            f"{what}: an explicit sampling temperature between 0 and 2 is required"
            f' (the word "{PROVIDER_DEFAULT}" is for the gateway route only)'
        )


def _check_paid_temperature(model: str | None, kwargs: Mapping[str, Any], what: str) -> None:
    """The temperature of a gateway condition: none (the provider's default), or one the model takes.

    ``kwargs`` are the agent options as Harbor gets them: a spec that says ``"provider-default"``
    sends no ``temperature`` at all (``None`` counts as none: Terminus-2 sends nothing for it).
    Any number is looked up in :data:`PAID_SAMPLING`; a model that is not there takes none, so
    that the answer for a model nobody has checked is the one that cannot be wrong.
    """
    value = kwargs.get("temperature")
    if value is None:
        return
    number = _temperature_number(value)
    if number is None:
        raise RouteError(
            f"{what}: the temperature {value!r} is not a number from 0 to {PAID_TEMPERATURE_MAX}"
            " (the Claude API range); a condition that sends none writes"
            f' sampling.temperature = "{PROVIDER_DEFAULT}" in its spec, which leaves the option out'
        )
    prefix = GATEWAY_MODEL_PREFIX
    model_id = model[len(prefix) :] if isinstance(model, str) and model.startswith(prefix) else None
    treatment = PAID_SAMPLING.get(model_id) if model_id is not None else None
    hint = f'write sampling.temperature = "{PROVIDER_DEFAULT}" instead'
    if treatment is None:
        raise RouteError(
            f"{what}: model {model_id!r} is not in the table of models that take a sampling"
            f" temperature (harbor/routes.py PAID_SAMPLING), so none may be sent; {hint}"
        )
    if treatment == "none":
        raise RouteError(
            f"{what}: {model_id} removed temperature, top_p and top_k: the provider answers any"
            f" value with HTTP 400 and every trial would fail; {hint}"
        )
    if treatment == "default" and number != DEFAULT_TEMPERATURE:
        raise RouteError(
            f"{what}: {model_id} accepts only the default temperature ({DEFAULT_TEMPERATURE}), not"
            f" {number}: the provider answers any other value with HTTP 400; {hint}"
        )
    if number > PAID_TEMPERATURE_MAX:
        raise RouteError(
            f"{what}: the Claude API takes a temperature from 0 to {PAID_TEMPERATURE_MAX}, not"
            f" {number} (the local route's 0 to 2 is an OpenAI-style range); {hint}"
        )


def _check_gateway_options(kwargs: Mapping[str, Any], what: str) -> None:
    """Refuse every agent option of a gateway condition that is not on :data:`GATEWAY_AGENT_OPTIONS`."""
    unknown = sorted(set(kwargs) - GATEWAY_AGENT_OPTIONS)
    if not unknown:
        return
    reasons = "; ".join(
        f"{name}: {_GATEWAY_REFUSED_OPTIONS.get(name, 'not on the allow-list of the paid route')}"
        for name in unknown
    )
    raise RouteError(
        f"{what}: these agent options are not allowed on a gateway condition: {reasons}"
        f" (allowed: {', '.join(sorted(GATEWAY_AGENT_OPTIONS))})"
    )


def _check_sampling(
    request: RouteRequest, what: str, *, allow_seed: bool, paid: bool = False
) -> dict[str, Any]:
    kwargs = request.kwargs
    if paid:
        _check_paid_temperature(request.model, kwargs, what)
    else:
        _check_local_temperature(request, what)
    call = kwargs.get("llm_call_kwargs")
    if not isinstance(call, Mapping):
        raise RouteError(
            f"{what}: llm_call_kwargs (max_tokens, optionally seed) are required; without"
            " max_tokens a model can run to the end of its context"
        )
    unknown = sorted(set(call) - {"max_tokens", "seed"})
    if unknown:
        raise RouteError(
            f"{what}: llm_call_kwargs may hold only max_tokens and seed, not {unknown}"
            " (the temperature is set by sampling.temperature alone; top_p and top_k are never"
            " sent: the Claude 5.5 models reject non-default values and Opus 5.5 any)"
        )
    max_tokens = call.get("max_tokens")
    if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens < 1:
        raise RouteError(f"{what}: llm_call_kwargs.max_tokens must be a positive integer")
    if "seed" in call:
        seed = call["seed"]
        if not allow_seed:
            raise RouteError(f"{what}: this route sends no seed (the provider API has none)")
        if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
            raise RouteError(f"{what}: llm_call_kwargs.seed must be a non-negative integer")
    return dict(call)


def _check_terminal_recording(request: RouteRequest, what: str) -> None:
    if request.kwargs.get("record_terminal_session") not in (False, "false", "False"):
        raise RouteError(
            f"{what}: record_terminal_session must be false: the recorder (asciinema) is"
            " installed into the task container at run time, and the isolated container has no"
            " network"
        )


def _check_model_info(
    request: RouteRequest, what: str, *, zero_cost: bool, required: bool, context: int | None
) -> None:
    info = request.kwargs.get("model_info")
    if info is None:
        if required:
            raise RouteError(
                f"{what}: model_info (max_input_tokens, max_output_tokens, zero costs) is"
                " required; without it Terminus-2 assumes a 1,000,000-token context"
            )
        return
    if not isinstance(info, Mapping):
        raise RouteError(f"{what}: model_info must be a table")
    unknown = sorted(set(info) - _MODEL_INFO_KEYS)
    if unknown:
        raise RouteError(f"{what}: model_info has unknown keys {unknown}")
    for key in ("max_input_tokens", "max_output_tokens"):
        value = info.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise RouteError(f"{what}: model_info.{key} must be a positive integer")
    for key in ("input_cost_per_token", "output_cost_per_token"):
        value = info.get(key)
        if zero_cost and value != 0:
            raise RouteError(f"{what}: model_info.{key} must be 0 on a zero-cost route")
        if value is not None and (not _is_number(value) or value < 0):
            raise RouteError(f"{what}: model_info.{key} must be a non-negative number")
    if context is not None and info["max_input_tokens"] + info["max_output_tokens"] > context:
        raise RouteError(
            f"{what}: max_input_tokens ({info['max_input_tokens']}) + max_output_tokens"
            f" ({info['max_output_tokens']}) must not exceed the model's configured context"
            f" ({context} tokens); the server silently drops the start of a longer prompt"
        )
    call = request.kwargs.get("llm_call_kwargs")
    if (
        isinstance(call, Mapping)
        and isinstance(call.get("max_tokens"), int)
        and call["max_tokens"] > info["max_output_tokens"]
    ):
        raise RouteError(
            f"{what}: llm_call_kwargs.max_tokens ({call['max_tokens']}) exceeds"
            f" model_info.max_output_tokens ({info['max_output_tokens']})"
        )


def check_route(request: RouteRequest, policy: RoutePolicy = DEFAULT_ROUTE_POLICY) -> None:
    """Refuse a condition whose route, agent, model, endpoint or key do not fit together.

    This is the single enforcement function; the experiment spec calls it when it is loaded
    and the job builder calls it again before a job is launched (see
    :func:`check_harbor_config` for the last look at the document handed to Harbor).

    Raises:
        RouteError: With a message that names the route and what is wrong.
    """
    route, agent = request.route, request.agent
    what = f"route {route}"
    if route not in ROUTES:
        raise RouteError(f"unknown route {route!r}; the routes are {', '.join(ROUTES)}")
    allowed = ROUTE_AGENTS[route]
    if route == "free":
        if agent not in FREE_AGENTS:
            raise RouteError(
                f"{what}: agent {agent!r} calls a model; only oracle and nop are free. Declare"
                " route = direct (an in-container agent), local or gateway (terminus-2)"
            )
    elif route == "direct":
        if agent in FREE_AGENTS:
            raise RouteError(f"{what}: oracle and nop call no model; their route is free")
        if agent in HOST_SIDE_AGENTS:
            raise RouteError(
                f"{what}: agent {agent!r} makes its model calls from the Harbor process on the"
                " host and has no per-trial spend cap, so it cannot use the direct route. Use"
                " route = gateway (paid, bounded by the spend-bounding gateway) or route = local"
                " (zero cost)"
            )
    else:
        assert allowed is not None
        if agent not in allowed:
            hint = (
                "claude-code runs inside the task container and would call a provider itself;"
                " use route = direct"
                if agent == "claude-code"
                else f"only {', '.join(sorted(allowed))} can run on this route"
            )
            raise RouteError(f"{what}: agent {agent!r} cannot run on this route: {hint}")
    _check_endpoint_kwargs(request, what)
    for text in (request.model or "", request.base_url or "", *_strings(dict(request.kwargs))):
        if looks_like_credential(text):
            raise RouteError(
                f"{what}: a value looks like a credential and is refused: {text[:6]}..."
            )

    if route in ("free", "direct"):
        if request.base_url is not None:
            raise RouteError(
                f"{what}: base_url is not allowed. A {route} condition never sets an endpoint:"
                " a loopback address would send a provider key (or nothing) to a local service,"
                " and any other address is never allowed"
            )
        if request.api_key_value is not None:
            raise RouteError(f"{what}: api_key_value is only for route local (a literal dummy)")
        return

    _check_terminal_recording(request, what)
    if route == "local":
        _check_local(request, policy, what)
    else:
        _check_gateway(request, policy, what)


def _check_local(request: RouteRequest, policy: RoutePolicy, what: str) -> None:
    model = request.model
    if not isinstance(model, str) or not model.startswith(LOCAL_MODEL_PREFIX):
        raise RouteError(
            f"{what}: model must be a LiteLLM id openai/<alias> (the OpenAI-compatible route), got"
            f" {model!r}"
        )
    alias = model[len(LOCAL_MODEL_PREFIX) :]
    if alias not in policy.local_aliases:
        raise RouteError(
            f"{what}: the alias {alias!r} is not in the allow-list of local aliases"
            f" ({', '.join(sorted(policy.local_aliases))}); list it under [routes] local_aliases"
            " if it really is a local model"
        )
    url = parse_loopback_url(request.base_url, what=what, paths=("/v1",))
    if url.port not in policy.local_ports:
        raise RouteError(
            f"{what}: port {url.port} is not in the allow-list of local ports"
            f" ({', '.join(map(str, policy.local_ports))})"
        )
    check_dummy_key(request.api_key_name, request.api_key_value, what=what)
    _check_sampling(request, what, allow_seed=True)
    _check_model_info(
        request, what, zero_cost=True, required=True, context=policy.local_aliases[alias]
    )


def _check_gateway(request: RouteRequest, policy: RoutePolicy, what: str) -> None:
    model = request.model
    if not isinstance(model, str) or not model.startswith(GATEWAY_MODEL_PREFIX) or len(model) <= 10:
        raise RouteError(
            f"{what}: model must be a LiteLLM id anthropic/<model> (the gateway speaks the"
            f" Anthropic Messages API), got {model!r}"
        )
    url = parse_loopback_url(request.base_url, what=what, paths=("",))
    if url.port != policy.gateway_port:
        raise RouteError(
            f"{what}: port {url.port} is not the configured gateway port {policy.gateway_port}"
        )
    name = request.api_key_name
    if not isinstance(name, str) or not _ENV_NAME.fullmatch(name):
        raise RouteError(f"{what}: api_key_name (the gateway client token, by name) is required")
    if name.startswith(LOCAL_KEY_PREFIX):
        raise RouteError(f"{what}: api_key_name must not be a local dummy key name ({name})")
    if request.api_key_value is not None:
        raise RouteError(
            f"{what}: api_key_value is only for route local; the gateway token is secret"
        )
    _check_sampling(request, what, allow_seed=False, paid=True)
    _check_model_info(request, what, zero_cost=False, required=False, context=None)
    if request.kwargs.get("session_id_headers") != list(GATEWAY_SESSION_HEADERS):
        raise RouteError(
            f"{what}: session_id_headers must be {list(GATEWAY_SESSION_HEADERS)}: the gateway"
            " attributes each request (and its cost) to a trial through that header"
        )
    if "session_id" in request.kwargs:
        raise RouteError(
            f"{what}: the agent option session_id must not be set: one fixed id would make every"
            " trial of the condition one session (one shared cost cap, costs that cannot be told"
            " apart). Terminus-2 derives a unique id from each trial's own name"
        )
    # Last, so that the specific messages above keep their words.  An allow-list, not a list of
    # known evils: a new Terminus-2 option cannot open a channel on the paid route unnoticed.
    _check_gateway_options(request.kwargs, what)


# --------------------------------------------------------------------------- the last look


def check_harbor_config(
    config: Mapping[str, Any],
    routes: list[str],
    policy: RoutePolicy = DEFAULT_ROUTE_POLICY,
    *,
    declared_urls: list[str | None] | None = None,
) -> None:
    """Look at the Harbor job document itself, right before it is handed to Harbor.

    ``routes[i]`` is the declared route of ``config["agents"][i]``.  Whatever the Python
    objects said, the document must agree: ``free`` and ``direct`` entries carry no endpoint
    at all, and ``local`` and ``gateway`` entries carry exactly their declared loopback URL,
    on a port that route allows, with no other endpoint hidden in the kwargs.

    Raises:
        RouteError: The document does not match the declared routes.
    """
    entries = config.get("agents")
    if not isinstance(entries, list) or len(entries) != len(routes):
        raise RouteError("the Harbor document and the declared routes do not have the same agents")
    for index, (entry, route) in enumerate(zip(entries, routes, strict=True)):
        if not isinstance(entry, Mapping):
            raise RouteError(f"agent entry {index} of the Harbor document is not a table")
        what = f"route {route} (agent entry {index}, {entry.get('name')!r})"
        kwargs = entry.get("kwargs") or {}
        hidden = [name for name in kwargs if name in ENDPOINT_KWARGS]
        if hidden:
            raise RouteError(f"{what}: the agent kwargs {hidden} would set an endpoint or key")
        url = entry.get("base_url")
        if route in ("free", "direct"):
            if url is not None:
                raise RouteError(f"{what}: the Harbor document carries a base_url ({url!r})")
            continue
        paths = ("/v1",) if route == "local" else ("",)
        parsed = parse_loopback_url(url, what=what, paths=paths)
        if declared_urls is not None and declared_urls[index] != url:
            raise RouteError(f"{what}: the document's base_url differs from the declared one")
        if route == "local" and parsed.port not in policy.local_ports:
            raise RouteError(f"{what}: port {parsed.port} is not an allowed local port")
        if route == "gateway" and parsed.port != policy.gateway_port:
            raise RouteError(f"{what}: port {parsed.port} is not the gateway port")
        key = entry.get("model_api_key_name")
        if route == "local" and not (isinstance(key, str) and _LOCAL_KEY_NAME.fullmatch(key)):
            raise RouteError(f"{what}: the selected key {key!r} is not a CB_LOCAL_* dummy")
        if route == "gateway" and not isinstance(key, str):
            raise RouteError(f"{what}: no key is selected for the gateway")
        if route == "gateway":
            # the same two rules the route check applied to the Python objects, on the document
            _check_paid_temperature(entry.get("model_name"), kwargs, what)
            _check_gateway_options(kwargs, what)


# --------------------------------------------------------------------------- task isolation


#: Harbor's name for the task container, the one the agent works in
#: (``harbor.environments.docker`` ``MAIN_SERVICE_NAME``).
_MAIN_SERVICE: Final = "main"
#: The ``network_mode`` of a service that has no network at all.
_NO_NETWORK: Final = "none"
#: The ``network_mode`` of a service that joins the main service's network namespace: it sees
#: exactly what the main service sees, so it is isolated when the main service is.
_SHARES_MAIN: Final = f"service:{_MAIN_SERVICE}"


def _compose_services(path: Path) -> dict[str, dict[str, Any]] | None:
    """The ``services`` of one Compose file by name, or ``None`` if isolation cannot be judged.

    ``None`` for a file that cannot be read or parsed, that is not a mapping, whose ``services``
    is not a mapping, or that ``include`` s other files (services that cannot be seen here).
    """
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    if document is None:
        return {}
    if not isinstance(document, Mapping) or "include" in document:
        return None
    services = document.get("services")
    if services is None:
        return {}
    if not isinstance(services, Mapping):
        return None
    found: dict[str, dict[str, Any]] = {}
    for name, definition in services.items():
        if not isinstance(name, str) or not (definition is None or isinstance(definition, Mapping)):
            return None
        found[name] = dict(definition or {})
    return found


def task_network_isolated(task_dir: str | Path, extra_compose: str | Path | None = None) -> bool:
    """Whether nothing of the task can reach the network (``network_mode: none`` on ``main``).

    Judged on what Harbor runs: the task's ``environment/docker-compose.yaml`` (the one Compose
    file Harbor 0.28.0 reads there; ``compose.yaml`` and the other names it ignores do not count)
    and then the experiment's ``extra_compose``, merged service by service with the later file
    winning, as ``docker compose -f a -f b`` does.  It is isolated only if

    * the ``main`` service sets ``network_mode: none`` (Harbor's own definition of it has a
      network, so a file that does not mention it leaves it open), **and**
    * every other service of the merged file is isolated as well (``network_mode: none``) or joins
      the main service's network namespace (``network_mode: service:main``).  A sidecar with a
      network of its own is a way out for the main service (a shared volume, a socket), so a task
      that has one is not isolated.

    Anything that cannot be judged counts as "not isolated", since isolation is never assumed: a
    file that cannot be read or parsed (one of the two, wherever it sits in the order: it could
    override what the other says), an ``extra_compose`` that does not exist, an ``include``, a
    service without a ``network_mode`` of its own (``extends`` may bring one from a file that is
    not read here).
    """
    paths = [Path(task_dir) / "environment" / "docker-compose.yaml"]
    if extra_compose is not None:
        paths.append(Path(extra_compose))
    merged: dict[str, dict[str, Any]] = {}
    for position, path in enumerate(paths):
        if position == 0 and not path.is_file():
            continue  # a task without a Compose file of its own
        services = _compose_services(path)
        if services is None:
            return False
        for name, definition in services.items():
            merged.setdefault(name, {}).update(definition)
    main = merged.get(_MAIN_SERVICE)
    if main is None or main.get("network_mode") != _NO_NETWORK:
        return False
    return all(
        definition.get("network_mode") in (_NO_NETWORK, _SHARES_MAIN)
        for name, definition in merged.items()
        if name != _MAIN_SERVICE
    )
