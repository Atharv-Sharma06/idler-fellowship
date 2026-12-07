"""Price table and exact cost arithmetic.

Everything in this module is pure except :func:`load_price_table`, which reads
one file and hands its text to :meth:`PriceTable.from_toml`.

What is priced
--------------
Token charges of the first-party Claude API at list price: uncached input,
output, cache reads, and cache writes with a 5-minute or a 1-hour lifetime.
Rates are dollars per million tokens and come from ``configs/pricing.toml``,
which also records, for every number, whether it was verified against the live
pricing page.

What is not priced
------------------
Per-request fees (web search), fast mode, the Batch API discount and the
US-only inference multiplier.  The pricing file lists them under
``[[unmodelled]]`` so that nobody mistakes their absence for a zero price.

Prompt-length tiers
-------------------
A model may carry a ``long_prompt`` tier: a request whose prompt (uncached
input plus cache writes plus cache reads) is longer than a threshold pays a
second rate card for every token of that request, output included.  The rule
applies to each request on its own, so:

* :meth:`PriceTable.request_cost` prices the usage of *one* request, exactly;
* :meth:`PriceTable.cost_bounds` takes usage *summed over several requests* and
  returns a lower and an upper bound, which coincide whenever the sum can be
  priced exactly (no tier, or the summed prompt is within the threshold);
* :meth:`PriceTable.aggregate_cost` returns the exact cost of summed usage and
  raises :class:`~cascadebench.budget.errors.TierAmbiguityError` when only
  bounds exist, unless the caller explicitly asks for one of the bounds.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal

from cascadebench.budget.errors import (
    MoneyError,
    PriceTableError,
    StalePriceTableError,
    TierAmbiguityError,
    UnknownModelError,
)
from cascadebench.budget.money import canonical, exact_mul, exact_sum, to_money

__all__ = [
    "PRICING_SCHEMA_VERSION",
    "RATE_NAMES",
    "CostBounds",
    "ModelPrice",
    "PriceTable",
    "PromptTier",
    "Rate",
    "RateCard",
    "UnmodelledCharge",
    "Usage",
    "default_pricing_path",
    "load_price_table",
]

PRICING_SCHEMA_VERSION: Final = 1
#: Names of the five per-token rates, as spelled in the pricing file.
RATE_NAMES: Final = ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read")

_CURRENCY: Final = "USD"
_UNIT: Final = "usd_per_million_tokens"
_PER_TOKEN: Final = Decimal("0.000001")
_USAGE_FIELDS: Final = (
    "uncached_input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
)


def _token_count(value: object, what: str) -> int:
    if type(value) is not int:
        raise TypeError(f"{what} must be an int, not {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{what} must not be negative, got {value}")
    return value


@dataclass(frozen=True, slots=True)
class Usage:
    """Token counts of one API request, or of several requests added together.

    ``uncached_input_tokens`` is input that was neither read from nor written to
    the prompt cache (the API's ``input_tokens``).  It is *not* a total: totals
    that include cached tokens, such as Harbor's ``n_input_tokens``, must not
    be passed here.
    """

    uncached_input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0

    def __post_init__(self) -> None:
        for name in _USAGE_FIELDS:
            _token_count(getattr(self, name), name)

    @property
    def cache_write_tokens(self) -> int:
        """Tokens written to the cache at either lifetime."""
        return self.cache_write_5m_tokens + self.cache_write_1h_tokens

    @property
    def prompt_tokens(self) -> int:
        """Prompt length: uncached input plus cache writes plus cache reads."""
        return self.uncached_input_tokens + self.cache_write_tokens + self.cache_read_tokens

    @property
    def total_tokens(self) -> int:
        """Every token counted here, output included."""
        return self.prompt_tokens + self.output_tokens

    def __add__(self, other: object) -> Usage:
        if not isinstance(other, Usage):
            return NotImplemented
        return Usage(
            uncached_input_tokens=self.uncached_input_tokens + other.uncached_input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_5m_tokens=self.cache_write_5m_tokens + other.cache_write_5m_tokens,
            cache_write_1h_tokens=self.cache_write_1h_tokens + other.cache_write_1h_tokens,
        )

    @classmethod
    def total(cls, usages: Iterable[Usage]) -> Usage:
        """Return the field-wise sum of ``usages``."""
        result = cls()
        for usage in usages:
            result = result + usage
        return result

    def to_record(self) -> dict[str, int]:
        """Return the JSON-ready form used in the ledger."""
        return {name: getattr(self, name) for name in _USAGE_FIELDS}

    @classmethod
    def from_record(cls, record: object) -> Usage:
        """Inverse of :meth:`to_record`; unknown or missing keys are an error."""
        if type(record) is not dict:
            raise TypeError(f"usage must be an object, not {type(record).__name__}")
        if set(record) != set(_USAGE_FIELDS):
            raise ValueError(
                f"usage must have exactly the keys {sorted(_USAGE_FIELDS)}, got {sorted(record)}"
            )
        return cls(**record)

    @classmethod
    def from_api_usage(cls, usage: Mapping[str, Any]) -> Usage:
        """Build a ``Usage`` from the ``usage`` object of one Messages API response.

        Reads ``input_tokens``, ``output_tokens``, ``cache_read_input_tokens``,
        ``cache_creation_input_tokens`` and the optional split
        ``cache_creation.ephemeral_5m_input_tokens`` /
        ``cache_creation.ephemeral_1h_input_tokens``.  When the split is absent
        every cache write is taken to be a 5-minute write, the API's default
        lifetime (an inference recorded in ``docs/research/api_costs.md``,
        section 3.4).  A split that disagrees with the total is an error.

        Per-request fees such as web searches are not token charges and are
        ignored here; see the ``[[unmodelled]]`` list in the pricing file.
        """
        if not isinstance(usage, Mapping):
            raise TypeError(f"usage must be a mapping, not {type(usage).__name__}")
        for required in ("input_tokens", "output_tokens"):
            if usage.get(required) is None:
                raise ValueError(f"usage has no {required!r}; refusing to assume zero")
        written = _optional_count(usage, "cache_creation_input_tokens")
        split = usage.get("cache_creation")
        if split is None:
            write_5m, write_1h = (written or 0), 0
        else:
            if not isinstance(split, Mapping):
                raise TypeError("usage['cache_creation'] must be a mapping")
            write_5m = _optional_count(split, "ephemeral_5m_input_tokens") or 0
            write_1h = _optional_count(split, "ephemeral_1h_input_tokens") or 0
            if written is not None and written != write_5m + write_1h:
                raise ValueError(
                    f"cache_creation_input_tokens is {written} but the 5-minute and 1-hour "
                    f"parts add up to {write_5m + write_1h}"
                )
        return cls(
            uncached_input_tokens=_token_count(usage["input_tokens"], "input_tokens"),
            output_tokens=_token_count(usage["output_tokens"], "output_tokens"),
            cache_read_tokens=_optional_count(usage, "cache_read_input_tokens") or 0,
            cache_write_5m_tokens=write_5m,
            cache_write_1h_tokens=write_1h,
        )

    @classmethod
    def from_claude_code_model_usage(
        cls, model_usage: Mapping[str, Any], *, cache_write_ttl: Literal["5m", "1h"]
    ) -> Usage:
        """Build a ``Usage`` from one entry of Claude Code's ``modelUsage`` result object.

        Reads ``inputTokens``, ``outputTokens``, ``cacheReadInputTokens`` and
        ``cacheCreationInputTokens`` (the keys Harbor 0.28.0 reads as well); all
        four must be present.  These are session totals for one model, so on a
        model with a prompt-length tier they can only be priced with
        :meth:`PriceTable.cost_bounds`.

        ``modelUsage`` does not say which cache lifetime was used, so the caller
        must state it: Claude Code run with an API key writes with the 5-minute
        lifetime unless it was configured otherwise.
        """
        if not isinstance(model_usage, Mapping):
            raise TypeError(f"model_usage must be a mapping, not {type(model_usage).__name__}")
        if cache_write_ttl not in ("5m", "1h"):
            raise ValueError(f"cache_write_ttl must be '5m' or '1h', not {cache_write_ttl!r}")
        counts: dict[str, int] = {}
        for key in (
            "inputTokens",
            "outputTokens",
            "cacheReadInputTokens",
            "cacheCreationInputTokens",
        ):
            if key not in model_usage:
                raise ValueError(f"modelUsage entry has no {key!r}; refusing to assume zero")
            counts[key] = _token_count(model_usage[key], key)
        written = counts["cacheCreationInputTokens"]
        return cls(
            uncached_input_tokens=counts["inputTokens"],
            output_tokens=counts["outputTokens"],
            cache_read_tokens=counts["cacheReadInputTokens"],
            cache_write_5m_tokens=written if cache_write_ttl == "5m" else 0,
            cache_write_1h_tokens=written if cache_write_ttl == "1h" else 0,
        )


def _optional_count(mapping: Mapping[str, Any], key: str) -> int | None:
    value = mapping.get(key)
    return None if value is None else _token_count(value, key)


@dataclass(frozen=True, slots=True)
class Rate:
    """One price in USD per million tokens, with its verification flag."""

    usd_per_mtok: Decimal
    verified_live: bool

    def __post_init__(self) -> None:
        value = to_money(self.usd_per_mtok, what="usd_per_mtok")
        if value < 0:
            raise MoneyError(f"usd_per_mtok must not be negative, got {value}")
        if type(self.verified_live) is not bool:
            raise TypeError("verified_live must be a bool")
        object.__setattr__(self, "usd_per_mtok", value)


@dataclass(frozen=True, slots=True)
class RateCard:
    """The five per-token rates of a model (or of one of its tiers)."""

    input: Rate
    output: Rate
    cache_write_5m: Rate
    cache_write_1h: Rate
    cache_read: Rate

    def cost(self, usage: Usage) -> Decimal:
        """Return the exact cost in USD of ``usage`` at these rates."""
        per_million = exact_sum(
            (
                exact_mul(self.input.usd_per_mtok, usage.uncached_input_tokens),
                exact_mul(self.output.usd_per_mtok, usage.output_tokens),
                exact_mul(self.cache_read.usd_per_mtok, usage.cache_read_tokens),
                exact_mul(self.cache_write_5m.usd_per_mtok, usage.cache_write_5m_tokens),
                exact_mul(self.cache_write_1h.usd_per_mtok, usage.cache_write_1h_tokens),
            )
        )
        return canonical(exact_mul(per_million, _PER_TOKEN))

    @property
    def all_verified_live(self) -> bool:
        """Whether every rate on this card was verified against the live page."""
        return all(getattr(self, name).verified_live for name in RATE_NAMES)

    def _combine(self, other: RateCard, choose: Callable[[Decimal, Decimal], Decimal]) -> RateCard:
        rates = {
            name: Rate(
                choose(getattr(self, name).usd_per_mtok, getattr(other, name).usd_per_mtok),
                getattr(self, name).verified_live and getattr(other, name).verified_live,
            )
            for name in RATE_NAMES
        }
        return RateCard(**rates)


@dataclass(frozen=True, slots=True)
class PromptTier:
    """Rates for a request whose prompt is longer than ``prompt_tokens_over`` tokens."""

    prompt_tokens_over: int
    threshold_verified_live: bool
    rates: RateCard
    rule: str

    def __post_init__(self) -> None:
        if type(self.prompt_tokens_over) is not int or self.prompt_tokens_over < 0:
            raise ValueError("prompt_tokens_over must be a non-negative int")
        if type(self.threshold_verified_live) is not bool:
            raise TypeError("threshold_verified_live must be a bool")


@dataclass(frozen=True, slots=True)
class CostBounds:
    """Lower and upper bound, in USD, on the cost of summed usage."""

    lower: Decimal
    upper: Decimal

    def __post_init__(self) -> None:
        if self.lower > self.upper:
            raise ValueError(f"lower bound {self.lower} exceeds upper bound {self.upper}")

    @property
    def is_exact(self) -> bool:
        """Whether the two bounds coincide."""
        return self.lower == self.upper

    @property
    def exact(self) -> Decimal | None:
        """The exact cost when the bounds coincide, otherwise ``None``."""
        return self.lower if self.is_exact else None


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """Prices of one model."""

    model_id: str
    display_name: str
    rates: RateCard
    long_prompt: PromptTier | None = None
    aliases: tuple[str, ...] = ()
    source_url: str = ""
    note: str = ""

    @property
    def all_verified_live(self) -> bool:
        """Whether every number of this model, tier included, was verified live."""
        tier = self.long_prompt
        return self.rates.all_verified_live and (
            tier is None or (tier.threshold_verified_live and tier.rates.all_verified_live)
        )

    def card_for_request(self, usage: Usage) -> RateCard:
        """Return the rate card that applies to one request with this ``usage``."""
        tier = self.long_prompt
        if tier is not None and usage.prompt_tokens > tier.prompt_tokens_over:
            return tier.rates
        return self.rates

    def request_cost(self, usage: Usage) -> Decimal:
        """Return the exact cost in USD of one request."""
        return self.card_for_request(usage).cost(usage)

    def cost_bounds(self, usage: Usage) -> CostBounds:
        """Bound the cost of usage summed over any number of requests.

        Without a tier, or when the summed prompt is within the threshold (no
        single request can then exceed it), the bounds coincide.  Otherwise
        each token was billed on one of the two rate cards, so the cost lies
        between "every token at the cheaper rate" and "every token at the
        dearer rate", taken rate by rate.
        """
        tier = self.long_prompt
        if tier is None or usage.prompt_tokens <= tier.prompt_tokens_over:
            exact = self.rates.cost(usage)
            return CostBounds(exact, exact)
        return CostBounds(
            self.rates._combine(tier.rates, min).cost(usage),
            self.rates._combine(tier.rates, max).cost(usage),
        )


@dataclass(frozen=True, slots=True)
class UnmodelledCharge:
    """A charge the provider makes that this package does not compute."""

    name: str
    detail: str
    verified_live: bool


@dataclass(frozen=True, slots=True)
class PriceTable:
    """Per-model prices with their provenance.  Build one with :func:`load_price_table`."""

    as_of: date
    source: str
    evidence: str
    scope: str
    models: Mapping[str, ModelPrice]
    unmodelled: tuple[UnmodelledCharge, ...] = ()
    currency: str = _CURRENCY
    unit: str = _UNIT
    schema_version: int = PRICING_SCHEMA_VERSION
    _lookup: Mapping[str, ModelPrice] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.as_of) is not date:
            raise PriceTableError("as_of must be a date")
        if self.currency != _CURRENCY:
            raise PriceTableError(f"currency must be {_CURRENCY!r}, not {self.currency!r}")
        if self.unit != _UNIT:
            raise PriceTableError(f"unit must be {_UNIT!r}, not {self.unit!r}")
        if self.schema_version != PRICING_SCHEMA_VERSION:
            raise PriceTableError(
                f"unsupported pricing schema_version {self.schema_version!r}; "
                f"this code reads version {PRICING_SCHEMA_VERSION}"
            )
        if not self.models:
            raise PriceTableError("the price table has no models")
        lookup: dict[str, ModelPrice] = {}
        for model_id, price in self.models.items():
            if model_id != price.model_id:
                raise PriceTableError(f"model key {model_id!r} does not match {price.model_id!r}")
            for name in (model_id, *price.aliases):
                if name in lookup:
                    raise PriceTableError(
                        f"model name {name!r} is used by both {lookup[name].model_id!r} "
                        f"and {model_id!r}"
                    )
                lookup[name] = price
        object.__setattr__(self, "models", MappingProxyType(dict(self.models)))
        object.__setattr__(self, "unmodelled", tuple(self.unmodelled))
        object.__setattr__(self, "_lookup", MappingProxyType(lookup))

    # ------------------------------------------------------------------ lookup

    @property
    def model_ids(self) -> tuple[str, ...]:
        """Model ids in file order (aliases not included)."""
        return tuple(self.models)

    def has_model(self, model: str) -> bool:
        """Whether ``model`` is a known id or alias."""
        return model in self._lookup

    def price(self, model: str) -> ModelPrice:
        """Return the prices of ``model`` (an id or an alias).

        Raises :class:`~cascadebench.budget.errors.UnknownModelError` for any
        other name.  Provider prefixes and date suffixes are not guessed.
        """
        try:
            return self._lookup[model]
        except (KeyError, TypeError):
            raise UnknownModelError(str(model), self.model_ids) from None

    # -------------------------------------------------------------------- cost

    def request_cost(self, model: str, usage: Usage) -> Decimal:
        """Return the exact cost in USD of ONE request of ``model`` with ``usage``."""
        return self.price(model).request_cost(usage)

    def requests_cost(self, model: str, usages: Iterable[Usage]) -> Decimal:
        """Return the exact total cost in USD of several requests, each priced on its own."""
        price = self.price(model)
        return canonical(exact_sum(price.request_cost(usage) for usage in usages))

    def cost_bounds(self, model: str, usage: Usage) -> CostBounds:
        """Bound the cost of ``usage`` summed over any number of requests of ``model``."""
        return self.price(model).cost_bounds(usage)

    def aggregate_cost(
        self,
        model: str,
        usage: Usage,
        *,
        if_ambiguous: Literal["raise", "upper", "lower"] = "raise",
    ) -> Decimal:
        """Return the cost in USD of ``usage`` summed over several requests of ``model``.

        Exact whenever the summed usage determines the cost.  When it does not
        (a prompt-length tier may or may not have applied), the default is to
        raise :class:`~cascadebench.budget.errors.TierAmbiguityError`;
        ``if_ambiguous="upper"`` or ``"lower"`` returns that bound instead.
        """
        if if_ambiguous not in ("raise", "upper", "lower"):
            raise ValueError(
                f"if_ambiguous must be 'raise', 'upper' or 'lower', not {if_ambiguous!r}"
            )
        price = self.price(model)
        bounds = price.cost_bounds(usage)
        if bounds.is_exact or if_ambiguous == "lower":
            return bounds.lower
        if if_ambiguous == "upper":
            return bounds.upper
        raise TierAmbiguityError(price.model_id, bounds.lower, bounds.upper)

    # -------------------------------------------------------------- provenance

    def unverified(self) -> tuple[str, ...]:
        """Name every number that was not verified live, as ``model.rate``."""
        names: list[str] = []
        for model_id, price in self.models.items():
            names.extend(
                f"{model_id}.{name}"
                for name in RATE_NAMES
                if not getattr(price.rates, name).verified_live
            )
            tier = price.long_prompt
            if tier is not None:
                if not tier.threshold_verified_live:
                    names.append(f"{model_id}.long_prompt.prompt_tokens_over")
                names.extend(
                    f"{model_id}.long_prompt.{name}"
                    for name in RATE_NAMES
                    if not getattr(tier.rates, name).verified_live
                )
        return tuple(names)

    def age_days(self, today: date) -> int:
        """Days between ``as_of`` and ``today`` (negative if ``as_of`` is in the future)."""
        return (today - self.as_of).days

    def ensure_fresh(self, *, today: date, max_age_days: int) -> None:
        """Raise :class:`StalePriceTableError` if the table is too old or post-dated."""
        age = self.age_days(today)
        if age < 0:
            raise StalePriceTableError(
                f"price table is dated {self.as_of}, which is after today ({today})"
            )
        if age > max_age_days:
            raise StalePriceTableError(
                f"price table is dated {self.as_of}, {age} days before {today}; "
                f"the limit is {max_age_days} days. Re-verify the prices."
            )

    # ----------------------------------------------------------------- parsing

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> PriceTable:
        """Build a table from the parsed content of a pricing file (strict)."""
        top = _Reader(data, "pricing file")
        schema_version = top.take("schema_version", int)
        as_of = top.take("as_of", date)
        currency = top.take("currency", str)
        unit = top.take("unit", str)
        source = top.take("source", str)
        evidence = top.take("evidence", str)
        scope = top.take("scope", str)
        raw_unmodelled = top.take("unmodelled", list, default=[])
        raw_models = top.take("models", dict)
        top.finish()

        unmodelled = []
        for index, raw in enumerate(raw_unmodelled):
            item = _Reader(raw, f"unmodelled[{index}]")
            unmodelled.append(
                UnmodelledCharge(
                    name=item.take("name", str),
                    detail=item.take("detail", str),
                    verified_live=item.take("verified_live", bool),
                )
            )
            item.finish()

        models: dict[str, ModelPrice] = {}
        for model_id, raw in raw_models.items():
            models[model_id] = _parse_model(model_id, raw)
        return cls(
            as_of=as_of,
            source=source,
            evidence=evidence,
            scope=scope,
            models=models,
            unmodelled=tuple(unmodelled),
            currency=currency,
            unit=unit,
            schema_version=schema_version,
        )

    @classmethod
    def from_toml(cls, text: str) -> PriceTable:
        """Parse the text of a pricing file.

        Rates must be written as quoted decimal strings.  A bare TOML number is
        rejected, so no reader of the file can ever turn a price into a float.
        """
        try:
            data = tomllib.loads(text, parse_float=Decimal)
        except tomllib.TOMLDecodeError as exc:
            raise PriceTableError(f"pricing file is not valid TOML: {exc}") from exc
        return cls.from_mapping(data)


_MISSING: Final = object()


class _Reader:
    """Strict access to one TOML table: every key must be read, none may be left over."""

    def __init__(self, data: object, where: str) -> None:
        if not isinstance(data, Mapping):
            raise PriceTableError(f"{where} must be a table")
        self._data = dict(data)
        self._where = where

    def take(self, key: str, kind: type, *, default: Any = _MISSING) -> Any:
        if key not in self._data:
            if default is _MISSING:
                raise PriceTableError(f"{self._where}: missing key {key!r}")
            return default
        value = self._data.pop(key)
        # Exact type match: a bool is not an int and a datetime is not a date here.
        if type(value) is not kind:
            raise PriceTableError(
                f"{self._where}: {key!r} must be of type {kind.__name__}, "
                f"not {type(value).__name__}"
            )
        if kind is str and not value.strip():
            raise PriceTableError(f"{self._where}: {key!r} must not be empty")
        return value

    def finish(self) -> None:
        if self._data:
            raise PriceTableError(f"{self._where}: unknown key(s) {sorted(self._data)}")


def _parse_rate(raw: object, where: str) -> Rate:
    reader = _Reader(raw, where)
    text = reader.take("usd_per_mtok", str)
    verified = reader.take("verified_live", bool)
    reader.finish()
    try:
        return Rate(to_money(text, what=f"{where}.usd_per_mtok"), verified)
    except MoneyError as exc:
        raise PriceTableError(f"{where}: {exc}") from exc


def _parse_card(reader: _Reader, where: str) -> RateCard:
    return RateCard(
        **{name: _parse_rate(reader.take(name, dict), f"{where}.{name}") for name in RATE_NAMES}
    )


def _parse_model(model_id: object, raw: object) -> ModelPrice:
    if not isinstance(model_id, str) or not model_id.strip():
        raise PriceTableError(f"model id must be a non-empty string, got {model_id!r}")
    where = f"models.{model_id}"
    reader = _Reader(raw, where)
    display_name = reader.take("display_name", str)
    source_url = reader.take("source_url", str)
    note = reader.take("note", str, default="")
    raw_aliases = reader.take("aliases", list, default=[])
    rates = _parse_card(reader, where)
    raw_tier = reader.take("long_prompt", dict, default=None)
    reader.finish()

    for alias in raw_aliases:
        if not isinstance(alias, str) or not alias.strip():
            raise PriceTableError(f"{where}: aliases must be non-empty strings")

    tier: PromptTier | None = None
    if raw_tier is not None:
        tier_where = f"{where}.long_prompt"
        tier_reader = _Reader(raw_tier, tier_where)
        threshold = _Reader(
            tier_reader.take("prompt_tokens_over", dict), f"{tier_where}.prompt_tokens_over"
        )
        tokens = threshold.take("tokens", int)
        threshold_verified = threshold.take("verified_live", bool)
        threshold.finish()
        rule = tier_reader.take("rule", str)
        tier_rates = _parse_card(tier_reader, tier_where)
        tier_reader.finish()
        if tokens < 0:
            raise PriceTableError(f"{tier_where}: prompt_tokens_over must not be negative")
        tier = PromptTier(
            prompt_tokens_over=tokens,
            threshold_verified_live=threshold_verified,
            rates=tier_rates,
            rule=rule,
        )
    return ModelPrice(
        model_id=model_id,
        display_name=display_name,
        rates=rates,
        long_prompt=tier,
        aliases=tuple(raw_aliases),
        source_url=source_url,
        note=note,
    )


def default_pricing_path() -> Path:
    """Return ``configs/pricing.toml`` of the source checkout this module lives in.

    Path arithmetic only: no environment variable is read.  In a checkout the
    package sits at ``<root>/src/cascadebench/budget``.
    """
    return Path(__file__).resolve().parents[3] / "configs" / "pricing.toml"


def load_price_table(path: str | Path) -> PriceTable:
    """Read and validate a pricing file.  This is the only I/O in this module."""
    location = Path(path)
    try:
        text = location.read_text(encoding="utf-8")
    except OSError as exc:
        raise PriceTableError(f"cannot read pricing file {location}: {exc}") from exc
    try:
        return PriceTable.from_toml(text)
    except PriceTableError as exc:
        raise PriceTableError(f"{location}: {exc}") from exc
