"""Worst-case cost of a request before it is sent, and exact cost of its reported usage after.

The worst-case formula (docs/GATEWAY.md, section 5)
---------------------------------------------------
For a request of ``model`` with an input-token upper bound ``N`` and ``max_tokens = M``::

    worst = multiplier * max over f in {input, cache_read, cache_write_5m, cache_write_1h} of
            upper_bound_cost( Usage(f = N, output_tokens = M) )

where ``upper_bound_cost`` is :meth:`cascadebench.budget.PriceTable.cost_bounds` ``.upper``.
Putting all ``N`` tokens in the most expensive input-side field covers the cache-write premium
(1.25x for 5 minutes, 2x for 1 hour) and makes the bound independent of how the request is
split between cached and uncached tokens.  ``cost_bounds`` already takes the dearer rate card
rate by rate when a prompt-length tier (Haiku 5.5, above 100,000 tokens) could apply, output
included.  ``max_tokens`` bounds all output the model can bill, thinking tokens included.
``multiplier`` (default 1.10) covers the one surcharge that a request which passed the allow-list
can still be billed at: ``inference_geo = "us"`` multiplies every token category by 1.1
(pricing.toml ``[[unmodelled]]``).  The request cannot rule it out because the provider applies
the *workspace's* default inference geography when the request says nothing, and the request is
not allowed to say anything (``inference_geo`` is refused by name).  The other documented
surcharges are not reachable: fast mode (about 2x), the priority and batch tiers and server tools
(web search is 0.01 USD a call) each need a request field that the allow-list refuses, and a
response that reports one of them is booked at no less than its reservation and halts the
gateway (:func:`price_usage`).  The multiplier therefore has a **floor**,
:data:`MIN_WORST_CASE_MULTIPLIER`: a reservation below it could be exceeded by a response that is
billed at the regional price, and the ceiling would then be crossed with the request answered.
:func:`worst_case_cost` refuses a lower multiplier and the configuration loader does too.

Why the bytes of a request bound its tokens
-------------------------------------------
Used when the provider's free token-counting endpoint is unavailable.  A Claude token stands for
at least one byte of the text it was cut from (the tokenizer works on UTF-8 bytes; no token
stands for zero bytes of input).  The text the model reads is a subset of the request body: the
JSON syntax, the field names and the escape characters add bytes that are never tokenized, and
a JSON escape (``\\u00e9``) is longer than the UTF-8 character it stands for.  Hence the number
of text tokens never exceeds the number of body bytes.  What is not text is covered by a fixed
``fallback_overhead_tokens`` (role markers per message and the tool-use system prompt that
the provider adds when tools are present).  What is not text is covered otherwise.  A PDF, a
URL and a stored file are never accepted, because their tokens depend on pages or on a fetch.
An inline image is charged per image, not per byte: it costs ``ceil(width / 28) x
ceil(height / 28)`` tokens however far it compresses (a lossless WebP of one colour,
1,568 x 1,568 pixels, is about 150 bytes and 3,136 tokens), so the byte bound adds
``image_allowance_tokens`` for every image block of the request, at least
:data:`MIN_IMAGE_ALLOWANCE_TOKENS` (independent review finding R2-F1).  Images are off by default
(``allowed_content_types``).  The bound is typically three to four times the true count, so a
request priced this way may be refused by the per-request cap even though it would have been
cheap.  That error is in the safe direction.  An input count obtained from the provider is never
trusted alone: it is inflated by a margin and capped by this byte bound (so the allowance also
protects a request that carries images when the count endpoint answered), and a response whose
reported prompt is larger than the bound used halts the gateway (an anomaly, see ``app``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Any, Final

from cascadebench.budget import PriceTable, Usage
from cascadebench.budget.money import canonical, exact_mul

__all__ = [
    "INPUT_FIELDS",
    "KNOWN_USAGE_KEYS",
    "MIN_IMAGE_ALLOWANCE_TOKENS",
    "MIN_WORST_CASE_MULTIPLIER",
    "ActualCost",
    "dearest_cost",
    "input_token_bound",
    "price_usage",
    "same_model",
    "worst_case_cost",
]

#: The input-side fields of :class:`~cascadebench.budget.Usage`, from which the dearest is used.
INPUT_FIELDS: Final = (
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
)

_US_GEO_MULTIPLIER: Final = Decimal("1.1")
#: The least factor a reservation may carry (see the module docstring): the highest price
#: multiplier the gateway cannot exclude from a request, the one of US-only inference
#: (configs/pricing.toml ``us_only_inference``, docs/research/api_costs.md section 1.2).  The
#: configuration loader, the plan loader of ``estimate`` and :func:`worst_case_cost` all hold this
#: one number, so that the reservation, the estimate and the preflight cannot disagree about it.
MIN_WORST_CASE_MULTIPLIER: Final = _US_GEO_MULTIPLIER
#: The least charge per inline image that the byte bound adds: the most one image can cost, 4,784
#: input tokens (the cap on Claude 4.7 and later, whose images may be 2,576 pixels on a side; the
#: standard tier caps at 1,568).  The bytes of an image do not bound its tokens, which depend on its
#: pixel size alone.  Source: the Claude API vision documentation, read 2026-12-08, not measured
#: against the provider (the canary does not send an image: images are off by default).  The
#: configuration loader refuses a lower ``image_allowance_tokens``.
MIN_IMAGE_ALLOWANCE_TOKENS: Final = 4_784
_STANDARD_TIERS: Final = (None, "standard")
_STANDARD_SPEEDS: Final = (None, "standard")
_KNOWN_GEOS: Final = (None, "global", "not_available", "us")
#: Every key of a response's ``usage`` object that the provider documents
#: (docs/research/api_costs.md section 3.4).  A key that is not listed here may be a new billable
#: category, so the response is treated as one the price table does not model: the cost is
#: booked at no less than the reservation and the gateway halts, instead of reading the unknown
#: amount as zero.
KNOWN_USAGE_KEYS: Final = frozenset(
    {
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "cache_creation",
        "service_tier",
        "server_tool_use",
        "inference_geo",
        "speed",
        "iterations",
        "output_tokens_details",
    }
)
_KNOWN_CACHE_SPLIT_KEYS: Final = frozenset(
    {"ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens"}
)


_DATED_SNAPSHOT: Final = re.compile(r"-\d{8}")


def same_model(prices: PriceTable, requested: str, answered: str) -> bool:
    """Whether the model named in a response is the model that was requested.

    The same id, an alias of it in the price table, or the same id with a dated snapshot suffix
    (``claude-opus-5-5-20261101``) count as the same model.
    """
    if answered == requested:
        return True
    if prices.has_model(answered):
        return prices.price(answered).model_id == prices.price(requested).model_id
    canonical_id = prices.price(requested).model_id
    return (
        answered.startswith(canonical_id)
        and _DATED_SNAPSHOT.fullmatch(answered[len(canonical_id) :]) is not None
    )


def dearest_cost(prices: PriceTable, model: str, *, input_tokens: int, max_tokens: int) -> Decimal:
    """Return the most one request of ``model`` can cost at list price, in USD (exact).

    No surcharge margin: this is the arithmetic of the worst-case formula before ``multiplier``.
    A reservation is never made from it; use :func:`worst_case_cost`.
    """
    if input_tokens < 0 or max_tokens < 1:
        raise ValueError("input_tokens must not be negative and max_tokens must be positive")
    return max(
        prices.cost_bounds(model, Usage(**{field: input_tokens}, output_tokens=max_tokens)).upper
        for field in INPUT_FIELDS
    )


def worst_case_cost(
    prices: PriceTable,
    model: str,
    *,
    input_tokens: int,
    max_tokens: int,
    multiplier: Decimal = MIN_WORST_CASE_MULTIPLIER,
) -> Decimal:
    """Return the most one request of ``model`` can cost, in USD (exact).

    Raises ``ValueError`` for a ``multiplier`` below :data:`MIN_WORST_CASE_MULTIPLIER`: a
    reservation that small could be exceeded by a response billed at the US-only price.
    """
    if multiplier < MIN_WORST_CASE_MULTIPLIER:
        raise ValueError(
            f"the worst-case multiplier {multiplier} is below {MIN_WORST_CASE_MULTIPLIER}, the "
            "price multiplier of US-only inference that no request can rule out"
        )
    dearest = dearest_cost(prices, model, input_tokens=input_tokens, max_tokens=max_tokens)
    return canonical(exact_mul(dearest, multiplier))


def input_token_bound(
    *,
    byte_bound: int,
    counted: int | None,
    margin_factor: Decimal,
    margin_tokens: int,
    extra_tokens: int = 0,
) -> tuple[int, str]:
    """Return ``(upper bound on the prompt tokens, where it came from)``.

    Without a provider count the byte bound is used.  With one, the count is inflated by
    ``margin_factor`` and ``margin_tokens`` and never allowed to exceed the byte bound.
    ``extra_tokens`` covers parts of the request that reach the prompt but that the count
    endpoint was not asked about (the bytes of ``output_config``, which can hold a JSON schema).
    """
    if counted is None:
        return byte_bound, "bytes"
    inflated = int((Decimal(counted) * margin_factor).to_integral_value(rounding=ROUND_CEILING))
    from_count = inflated + margin_tokens + max(0, extra_tokens)
    if from_count < byte_bound:
        return from_count, "count_tokens"
    return byte_bound, "bytes"


@dataclass(frozen=True, slots=True)
class ActualCost:
    """The exact cost of one response's reported usage.

    ``unmodelled`` is empty when the usage can be priced exactly.  Otherwise the response
    reports something the price table does not model (fast mode, priority or batch tier, an
    unknown inference region, server tools, ``iterations``), and the caller must not trust
    ``cost``.
    """

    cost: Decimal
    usage: Usage
    unmodelled: tuple[str, ...]


def price_usage(
    prices: PriceTable,
    model: str,
    api_usage: Mapping[str, Any],
    *,
    response_model: str | None = None,
) -> ActualCost:
    """Price the ``usage`` object of one Messages API response.

    Raises ``ValueError`` or ``TypeError`` when the usage is malformed (a missing or negative
    count, a cache split that disagrees with its total, a float where a count belongs): the
    caller then treats billing as uncertain.

    Two rules lean towards the provider's dearer reading:

    * when cache writes are reported without the split by lifetime, every written token is
      priced at the 1-hour rate (the budget package would assume the cheaper 5-minute rate);
    * when the response names a different model than the request (a priced one), the higher of
      the two costs is returned and ``model`` is added to ``unmodelled`` so the caller books and
      flags it; an unpriced or unrelated model name is flagged too.
    """
    written = api_usage.get("cache_creation_input_tokens")
    # No split by lifetime (absent, or an explicit null): price every written token at the
    # dearest rate.  The budget package would read it as the cheaper 5-minute rate.
    if api_usage.get("cache_creation") is None and type(written) is int and written > 0:
        api_usage = {
            **api_usage,
            "cache_creation": {
                "ephemeral_5m_input_tokens": 0,
                "ephemeral_1h_input_tokens": written,
            },
        }
    usage = Usage.from_api_usage(api_usage)
    unmodelled: list[str] = []
    if api_usage.get("service_tier") not in _STANDARD_TIERS:
        unmodelled.append("service_tier")
    if api_usage.get("speed") not in _STANDARD_SPEEDS:
        unmodelled.append("speed")
    geo = api_usage.get("inference_geo")
    if geo not in _KNOWN_GEOS:
        unmodelled.append("inference_geo")
    tool_use = api_usage.get("server_tool_use")
    if tool_use not in (None, {}) and (
        not isinstance(tool_use, Mapping)
        or any(type(count) is not int or count != 0 for count in tool_use.values())
    ):
        unmodelled.append("server_tool_use")
    if api_usage.get("iterations"):
        unmodelled.append("iterations")
    extra_keys = sorted(str(key)[:40] for key in set(api_usage) - KNOWN_USAGE_KEYS)
    if extra_keys:
        unmodelled.append(f"usage fields {extra_keys[:5]}")
    split_keys = api_usage.get("cache_creation")
    if isinstance(split_keys, Mapping):
        extra_split = sorted(str(key)[:40] for key in set(split_keys) - _KNOWN_CACHE_SPLIT_KEYS)
        if extra_split:
            unmodelled.append(f"cache_creation fields {extra_split[:5]}")
    cost = prices.request_cost(model, usage)
    if response_model is not None and not same_model(prices, model, response_model):
        unmodelled.append("model")
        if prices.has_model(response_model):
            cost = max(cost, prices.request_cost(response_model, usage))
    if geo == "us":
        cost = exact_mul(cost, _US_GEO_MULTIPLIER)
    cost = canonical(cost)
    return ActualCost(cost=cost, usage=usage, unmodelled=tuple(unmodelled))
