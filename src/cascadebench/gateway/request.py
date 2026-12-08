"""Validation of an incoming Messages API request, before anything is priced or sent.

Policy: **allow-list**.  Only the fields Terminus-2 and LiteLLM are known to send (verified
against LiteLLM 1.112.2 and Harbor 0.28.0, docs/GATEWAY.md section 4) and the other documented
fields that cannot change what a request costs beyond its tokens are accepted.  Everything else
is refused by name, in particular every option that can change the price in a way the price
table does not model or the worst-case formula cannot bound:

========================  ===========================================================
``speed``                 fast mode has its own, higher prices
``service_tier``          priority or batch tiers
``inference_geo``         US-only inference (x1.1)
``mcp_servers``           remote tools of unknown cost
``container``             code execution billed by container hour
``context_management``    server-side compaction (usage appears only in ``iterations``)
typed tools               server tools (web search is billed per search); only ``custom``
                          client tools are accepted
``anthropic-beta``        any value that is not in ``allowed_betas``
``anthropic-version``     any value that is not in ``allowed_anthropic_versions`` (by default
                          only the 2023-06-01 that LiteLLM sends)
content blocks            any type that is not in ``allowed_content_types`` (by default
                          text, tool_use, tool_result, thinking): a document or an image that
                          the provider fetches (URL, stored file) or renders per page (PDF) has
                          tokens that the bytes of the request do not bound; an inline image
                          that is allowed is charged ``image_allowance_tokens`` on top of its
                          bytes
========================  ===========================================================

The body that is forwarded is **re-serialized from what was validated**, so the provider sees
exactly what the gateway checked (a duplicated key cannot mean one thing to the gateway and
another to the provider; duplicates are refused).  The one client-side extension tolerated is
``session_id`` (LiteLLM adds it for summarization sub-calls; the provider's API would reject
it): it is removed before forwarding and only used to attribute log lines to a trial.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from cascadebench.budget import PriceTable, UnknownModelError
from cascadebench.gateway.config import GatewayConfig
from cascadebench.gateway.errors import Refusal

__all__ = [
    "ALLOWED_FIELDS",
    "COUNT_FIELDS",
    "DEFAULT_SESSION_KEY",
    "AnalyzedRequest",
    "analyze_request",
    "clean_session_id",
    "session_key",
    "session_unit_part",
]

ALLOWED_FIELDS: Final = frozenset(
    {
        "model",
        "messages",
        "max_tokens",
        "system",
        "stream",
        "temperature",
        "top_p",
        "top_k",
        "stop_sequences",
        "metadata",
        "thinking",
        "output_config",
        "tools",
        "tool_choice",
        "cache_control",
        "session_id",
    }
)
#: Fields the provider's token-counting endpoint accepts.
COUNT_FIELDS: Final = ("model", "messages", "system", "tools", "tool_choice", "thinking")

_VERSION: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_SESSION: Final = re.compile(r"[A-Za-z0-9._:/-]{1,128}")
#: Terminus-2 derives more session ids from the trial's: ``<id>-cont-<n>`` after a context
#: hand-off and ``<id>-summarization-<n>-<kind>`` for its summarisation sub-calls.  All of them
#: belong to one trial, so they share one session key (and one cost cap).
_SESSION_SUFFIX: Final = re.compile(r"-(?:cont|summarization)-")
#: The key of requests that carry no (valid) session id.  It contains characters that a client
#: session id cannot, so no client can choose it.
DEFAULT_SESSION_KEY: Final = "(no-session)"
_MAX_BLOCK_DEPTH: Final = 4
_DEFAULT_VERSION: Final = "2023-06-01"
_COST_AFFECTING: Final = {
    "speed": "fast mode has prices the table does not model",
    "service_tier": "priority and batch tiers are not priced",
    "inference_geo": "regional pricing is not part of the request bound",
    "mcp_servers": "remote tool calls have an unbounded cost",
    "container": "code execution is billed per container hour",
    "context_management": "server-side compaction reports usage outside the priced fields",
    "betas": "beta features can add charges",
}


@dataclass(frozen=True, slots=True)
class AnalyzedRequest:
    """A request the gateway is willing to price."""

    model: str
    max_tokens: int
    stream: bool
    forward_body: bytes
    count_body: bytes
    byte_bound_tokens: int
    session_id: str | None
    anthropic_version: str
    anthropic_beta: tuple[str, ...]
    n_messages: int
    raw_bytes: int
    client_session: str | None = None
    session_key: str = DEFAULT_SESSION_KEY
    uncounted_bytes: int = 0
    #: Inline images in the messages (each one adds ``image_allowance_tokens`` to the byte bound).
    images: int = 0

    @property
    def body_sha256(self) -> str:
        """Hash of the forwarded body (logged only when content hashing is enabled)."""
        return hashlib.sha256(self.forward_body).hexdigest()


def clean_session_id(value: object) -> str | None:
    """Return ``value`` if it is a short identifier fit for the log, else ``None``."""
    if isinstance(value, str) and _SESSION.fullmatch(value) is not None:
        return value
    return None


def session_key(client_session: str | None) -> str:
    """Return the cost-cap key of ``client_session``: the trial that an id belongs to.

    ``<id>-cont-<n>`` and ``<id>-summarization-<n>-<kind>`` (Terminus-2) map to ``<id>``; no id
    at all maps to :data:`DEFAULT_SESSION_KEY`.
    """
    if client_session is None:
        return DEFAULT_SESSION_KEY
    root = _SESSION_SUFFIX.split(client_session, maxsplit=1)[0]
    return root if root else DEFAULT_SESSION_KEY


def session_unit_part(key: str) -> str:
    """Return ``key`` as one path segment of a ledger unit id (``/`` becomes ``~``)."""
    return key.replace("/", "~")


def _echo(value: object) -> str:
    text = repr(value)
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text if len(text) <= 60 else text[:57] + "..."


def _refuse(code: str, message: str) -> Refusal:
    return Refusal(code, message)


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_object(body: Mapping[str, Any], key: str, allowed: frozenset[str]) -> None:
    value = body[key]
    if not isinstance(value, dict):
        raise _refuse("bad_request", f"{key} must be an object")
    extra = sorted(set(value) - allowed)
    if extra:
        raise _refuse(
            "unsupported_option", f"{key} contains fields the gateway does not price: {extra[:5]}"
        )


def _check_blocks(content: object, where: str, allowed: frozenset[str], depth: int = 0) -> int:
    """Refuse any content block whose tokens the bytes of the request do not bound.

    Returns the number of inline images in ``content``, nested blocks included: an image is charged
    by its pixels, not its bytes, so the byte bound adds an allowance for each (R2-F1).
    """
    if isinstance(content, str):
        return 0
    if not isinstance(content, list) or depth > _MAX_BLOCK_DEPTH:
        raise _refuse("bad_request", f"{where} must be a string or a list of content blocks")
    images = 0
    for block in content:
        if not isinstance(block, dict) or not isinstance(block.get("type"), str):
            raise _refuse("bad_request", f"every content block of {where} needs a type")
        kind = block["type"]
        if kind not in allowed:
            raise _refuse(
                "unsupported_option",
                f"content block type {_echo(kind)} in {where} is not accepted "
                f"(allowed: {sorted(allowed)}): its tokens are not bounded by the request bytes",
            )
        source = block.get("source")
        if kind == "image":
            if not (isinstance(source, dict) and source.get("type") == "base64"):
                raise _refuse(
                    "unsupported_option",
                    f"an image in {where} must be inline base64: a URL or a stored file is fetched "
                    "by the provider and its tokens are not bounded by the request bytes",
                )
            images += 1
        if kind == "document":
            if not isinstance(source, dict) or source.get("type") not in ("text", "content"):
                raise _refuse(
                    "unsupported_option",
                    f"a document in {where} must be plain text: a PDF, a URL or a stored file is "
                    "priced per page or fetched, and its tokens are not bounded by the bytes",
                )
            if source.get("type") == "content":
                images += _check_blocks(
                    source.get("content"), f"{where} document", allowed, depth + 1
                )
        if kind == "tool_result" and "content" in block:
            images += _check_blocks(block["content"], f"{where} tool_result", allowed, depth + 1)
    return images


def _check_options(body: dict[str, Any]) -> None:
    for name in ("temperature", "top_p", "top_k"):
        if name in body and not _is_number(body[name]):
            raise _refuse("bad_request", f"{name} must be a number")
    if "stream" in body and type(body["stream"]) is not bool:
        raise _refuse("bad_request", "stream must be true or false")
    if "stop_sequences" in body and (
        not isinstance(body["stop_sequences"], list)
        or not all(isinstance(item, str) for item in body["stop_sequences"])
    ):
        raise _refuse("bad_request", "stop_sequences must be a list of strings")
    if "system" in body and not isinstance(body["system"], (str, list)):
        raise _refuse("bad_request", "system must be a string or a list of text blocks")
    if "metadata" in body:
        _check_object(body, "metadata", frozenset({"user_id"}))
    if "thinking" in body:
        _check_object(body, "thinking", frozenset({"type", "budget_tokens", "display"}))
        if body["thinking"].get("type") not in ("enabled", "adaptive", "disabled"):
            raise _refuse("bad_request", "thinking.type must be enabled, adaptive or disabled")
        budget = body["thinking"].get("budget_tokens")
        if budget is not None and (type(budget) is not int or budget < 0):
            raise _refuse("bad_request", "thinking.budget_tokens must be a non-negative integer")
    if "output_config" in body:
        _check_object(body, "output_config", frozenset({"effort", "format"}))
    if "cache_control" in body and not isinstance(body["cache_control"], dict):
        raise _refuse("bad_request", "cache_control must be an object")
    if "tool_choice" in body and not isinstance(body["tool_choice"], dict):
        raise _refuse("bad_request", "tool_choice must be an object")
    tools = body.get("tools")
    if "tools" in body:
        if not isinstance(tools, list):
            raise _refuse("bad_request", "tools must be a list")
        for tool in tools:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                raise _refuse("bad_request", "every tool must be an object with a name")
            if tool.get("type", "custom") != "custom":
                raise _refuse(
                    "unsupported_option",
                    f"typed tool {_echo(tool.get('type'))} is not accepted: server tools are "
                    "billed outside tokens and only custom client tools can be bounded",
                )


def _check_headers(
    headers: Mapping[str, str], config: GatewayConfig
) -> tuple[str, tuple[str, ...]]:
    version = headers.get("anthropic-version", _DEFAULT_VERSION).strip()
    if _VERSION.fullmatch(version) is None:
        raise _refuse("bad_request", "anthropic-version must look like 2023-06-01")
    if version not in config.allowed_anthropic_versions:
        # A newer API version can change what a request means and what it costs, and the bounds
        # of the gateway were checked against the one LiteLLM sends; a second one is a decision.
        raise _refuse(
            "unsupported_version",
            f"the API version {_echo(version)} is not on the gateway's allow-list "
            f"{list(config.allowed_anthropic_versions)} (a newer version can change what a "
            "request means and what it costs)",
        )
    raw_beta = headers.get("anthropic-beta", "")
    betas = tuple(part.strip() for part in raw_beta.split(",") if part.strip())
    for beta in betas:
        if beta not in config.allowed_betas:
            raise _refuse(
                "unsupported_beta",
                f"the beta feature {_echo(beta)} is not on the gateway's allow-list "
                "(a beta can add charges the price table does not model)",
            )
    return version, betas


def analyze_request(
    raw: bytes, headers: Mapping[str, str], *, config: GatewayConfig, prices: PriceTable
) -> AnalyzedRequest:
    """Validate ``raw`` (the request body) and its headers, or raise :class:`Refusal`."""
    try:
        parsed = json.loads(raw, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except (ValueError, RecursionError) as exc:
        raise _refuse("bad_request", f"the body is not valid JSON ({type(exc).__name__})") from None
    if not isinstance(parsed, dict):
        raise _refuse("bad_request", "the body must be a JSON object")
    body: dict[str, Any] = parsed

    for name, why in _COST_AFFECTING.items():
        if name in body:
            raise _refuse("unsupported_option", f"{name} is not accepted: {why}")
    unknown = sorted(set(body) - ALLOWED_FIELDS)
    if unknown:
        raise _refuse(
            "unsupported_option",
            f"the request has fields the gateway does not price: {[_echo(k) for k in unknown[:5]]}",
        )

    model = body.get("model")
    if not isinstance(model, str) or not model:
        raise _refuse("bad_request", "model is required")
    try:
        canonical = prices.price(model).model_id
    except UnknownModelError:
        raise _refuse(
            "unknown_model", f"model {_echo(model)} has no price in the price table"
        ) from None
    if canonical not in config.models:
        raise _refuse("model_not_allowed", f"model {canonical} is not on the gateway's allow-list")
    body["model"] = canonical

    if "max_tokens" not in body:
        raise _refuse(
            "missing_max_tokens",
            "max_tokens is required: without it the worst-case output cost cannot be bounded "
            "(set llm_call_kwargs max_tokens on the agent)",
        )
    max_tokens = body["max_tokens"]
    if type(max_tokens) is not int or max_tokens < 1:
        raise _refuse("bad_request", "max_tokens must be a positive integer")
    if max_tokens > config.max_output_tokens:
        raise _refuse(
            "max_tokens_over_limit",
            f"max_tokens {max_tokens} is above the gateway limit of {config.max_output_tokens} "
            "(set a lower max_tokens through llm_call_kwargs on the agent)",
        )

    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise _refuse("bad_request", "messages must be a non-empty list")
    if not all(isinstance(m, dict) and isinstance(m.get("role"), str) for m in messages):
        raise _refuse("bad_request", "every message must be an object with a role")

    _check_options(body)
    allowed_blocks = frozenset(config.allowed_content_types)
    images = 0
    for message in messages:
        if "content" in message:
            images += _check_blocks(message["content"], "a message", allowed_blocks)
    if isinstance(body.get("system"), list):
        _check_blocks(body["system"], "system", frozenset({"text"}))  # text only: no image

    session_id: str | None = None
    if "session_id" in body:
        candidate = body.pop("session_id")
        if not isinstance(candidate, str) or _SESSION.fullmatch(candidate) is None:
            raise _refuse("bad_request", "session_id must be a short identifier")
        session_id = candidate

    version, betas = _check_headers(headers, config)
    client_session = session_id or clean_session_id(headers.get("x-session-id"))
    # output_config can carry a JSON schema that the provider adds to the prompt.  The token
    # count endpoint is not asked about it, so its bytes are added to the input bound.
    uncounted = (
        len(json.dumps(body["output_config"], ensure_ascii=False).encode("utf-8", "replace"))
        if "output_config" in body
        else 0
    )
    forward = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    try:
        forward_bytes = forward.encode("utf-8")
    except UnicodeEncodeError:
        forward_bytes = json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    count_payload = {key: body[key] for key in COUNT_FIELDS if key in body}
    return AnalyzedRequest(
        model=canonical,
        max_tokens=max_tokens,
        stream=bool(body.get("stream", False)),
        forward_body=forward_bytes,
        count_body=json.dumps(
            count_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8", "replace"),
        # The bytes bound the text; an image is charged by its pixels, however few bytes it takes.
        byte_bound_tokens=(
            len(raw) + config.fallback_overhead_tokens + images * config.image_allowance_tokens
        ),
        session_id=session_id,
        anthropic_version=version,
        anthropic_beta=betas,
        n_messages=len(messages),
        raw_bytes=len(raw),
        client_session=client_session,
        session_key=session_key(client_session),
        uncounted_bytes=uncounted,
        images=images,
    )
