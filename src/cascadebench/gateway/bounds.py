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
``multiplier`` (default 1.10) covers the one modelled surcharge the request cannot rule out:
``inference_geo = "us"`` multiplies every token category by 1.1 (pricing.toml ``[[unmodelled]]``).

Why the bytes of a request bound its tokens
-------------------------------------------
Used when the provider's free token-counting endpoint is unavailable.  A Claude token stands for
at least one byte of the text it was cut from (the tokenizer works on UTF-8 bytes; no token
stands for zero bytes of input).  The text the model reads is a subset of the request body: the
JSON syntax, the field names and the escape characters add bytes that are never tokenized, and
a JSON escape (``\\u00e9``) is longer than the UTF-8 character it stands for.  Hence the number
of text tokens never exceeds the number of body bytes.  What is not text is covered by a fixed
``fallback_overhead_tokens`` (role markers per message, the tool-use system prompt that
the provider adds when tools are present, and per-image or per-page charges: an image costs at
most about 1,600 tokens and a PDF page about 3,000, while their base64 text is many times
larger in bytes).  The bound is typically three to four times the true count, so a request
priced this way may be refused by the per-request cap even though it would have been cheap.
That error is in the safe direction.  An input count obtained from the provider is never
trusted alone: it is inflated by a margin and capped by this byte bound, and a response whose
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
    "ActualCost",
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


def worst_case_cost(
    prices: PriceTable,
    model: str,
    *,
    input_tokens: int,
    max_tokens: int,
    multiplier: Decimal = Decimal("1.1"),
) -> Decimal:
    """Return the most one request of ``model`` can cost, in USD (exact)."""
    if input_tokens < 0 or max_tokens < 1:
        raise ValueError("input_tokens must not be negative and max_tokens must be positive")
    dearest = max(
        prices.cost_bounds(model, Usage(**{field: input_tokens}, output_tokens=max_tokens)).upper
        for field in INPUT_FIELDS
    )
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
