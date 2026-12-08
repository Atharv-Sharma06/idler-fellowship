"""Gateway configuration: one TOML table, strict, with safe refusals instead of defaults for money.

Nothing in a configuration is secret.  The provider key is *named* (``api_key_file`` or
``api_key_env``), never included; the client token lives in its own 0600 file.  Relative paths
are resolved against the directory of the configuration file.

Money fields have no default on purpose: the ceiling and the per-request cap must be written
down by a person.  A bare TOML number is accepted (and read as an exact ``Decimal``), but a
quoted decimal string is recommended.

See ``gateway.example.toml`` in this package for an annotated example.
"""

from __future__ import annotations

import ipaddress
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal
from urllib.parse import urlsplit

from cascadebench.budget import MoneyError, to_money
from cascadebench.gateway.bounds import MIN_IMAGE_ALLOWANCE_TOKENS, MIN_WORST_CASE_MULTIPLIER
from cascadebench.gateway.errors import ConfigError

__all__ = [
    "DEFAULT_ALLOWED_BETAS",
    "DEFAULT_ANTHROPIC_VERSIONS",
    "DEFAULT_CONTENT_TYPES",
    "DEFAULT_UNBILLED_STATUSES",
    "ENFORCED_LIMITS",
    "GatewayConfig",
    "limits_differences",
    "load_config",
]

#: The settings that bound what the gateway spends, or what it does about a provider account
#: problem, and so the ones whose value a runner must take from the *running* gateway, never from
#: the configuration file on disk: the file can be edited after the gateway started, and only a
#: restart makes the gateway read it again.  The running gateway records them in ``gateway.json``
#: and in its live status (docs/GATEWAY.md section 10.1).
ENFORCED_LIMITS: Final = (
    "ceiling_usd",
    "per_request_cap_usd",
    "per_session_cap_usd",
    "max_uncertain_spend_usd",
    "worst_case_multiplier",
    "halt_on_account_error",
)

#: HTTP statuses for which an Anthropic-shaped error body means "rejected before any
#: generation, not billed" (docs/research/api_costs.md section 1.3, "Failed requests").  Every
#: other non-2xx status, and every response that is not a well-formed provider error, books the
#: full reservation.
DEFAULT_UNBILLED_STATUSES: Final = (400, 401, 403, 404, 413, 422, 429, 500, 529)

#: ``anthropic-beta`` values the gateway forwards.  Each one is known not to change prices.
#: Any other value is refused: a beta can introduce a surcharge the price table does not model.
DEFAULT_ALLOWED_BETAS: Final = (
    "effort-2025-11-24",
    "interleaved-thinking-2025-05-14",
    "thinking-display-updates-2026-08-18",
)

#: Content block types a request may carry.  The input-token bound rests on "a token stands for
#: at least one byte of the request body", which holds for text but not for a document that the
#: provider fetches (a URL, a stored file) or renders page by page (a PDF).  ``image`` and
#: ``document`` are therefore opt-in, and even then only inline base64 images and text documents
#: are accepted (docs/GATEWAY.md, section 5.2).
DEFAULT_CONTENT_TYPES: Final = ("text", "tool_use", "tool_result", "thinking", "redacted_thinking")

#: The ``anthropic-version`` values the gateway forwards: the one LiteLLM 1.112.2 sends
#: (docs/GATEWAY.md section 4), and no other unless the configuration lists it.  A newer version can
#: change what a request means and what it costs (2026-10-21 rejects ``temperature``, ``top_p`` and
#: ``top_k`` on every model), and every bound of the gateway was checked against this one only
#: (independent review of 2026-12-08, second round).  A request without the header is sent as
#: 2023-06-01 (the gateway always sets the header), and so must have that version listed too.
DEFAULT_ANTHROPIC_VERSIONS: Final = ("2023-06-01",)

_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_API_VERSION: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_ENV_NAME: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")


def _money(value: object, what: str, *, positive: bool = True) -> Decimal:
    if isinstance(value, float):  # only possible when built by hand, tomllib is told otherwise
        raise ConfigError(f"{what} must be a decimal string, not a float")
    try:
        amount = to_money(value, what=what)
    except MoneyError as exc:
        raise ConfigError(str(exc)) from exc
    if positive and amount <= 0:
        raise ConfigError(f"{what} must be positive, got {amount}")
    if not positive and amount < 0:
        raise ConfigError(f"{what} must not be negative, got {amount}")
    return amount


def _factor(value: object, what: str) -> Decimal:
    amount = _money(value, what)
    if amount < 1:
        raise ConfigError(f"{what} must be at least 1, got {amount}")
    return amount


def _int(value: object, what: str, *, minimum: int, maximum: int | None = None) -> int:
    if type(value) is not int:
        raise ConfigError(f"{what} must be an integer")
    if value < minimum or (maximum is not None and value > maximum):
        bound = f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
        raise ConfigError(f"{what} must be {bound}, got {value}")
    return value


def _seconds(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ConfigError(f"{what} must be a number of seconds")
    seconds = float(value)
    if not (0 < seconds <= 86_400):
        raise ConfigError(f"{what} must be between 0 and 86400 seconds")
    return seconds


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{what} must be a non-empty string")
    return value


def _bool(value: object, what: str) -> bool:
    if type(value) is not bool:
        raise ConfigError(f"{what} must be true or false")
    return value


def _path(value: object, what: str, base: Path) -> Path:
    path = Path(_text(value, what)).expanduser()
    return path if path.is_absolute() else (base / path).resolve()


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class GatewayConfig:
    """Everything the gateway needs to know, validated.

    ``ceiling_usd`` is the gateway's own absolute limit on recorded spend plus open
    reservations over the whole ledger, independent of any authorization.
    ``per_session_cap_usd`` (optional) limits the spent plus reserved money of one client session
    (one trial); requests without a session id share one session with the same cap.
    """

    experiment: str
    ledger: Path
    ceiling_usd: Decimal
    per_request_cap_usd: Decimal
    models: tuple[str, ...]
    per_session_cap_usd: Decimal | None = None
    max_uncertain_spend_usd: Decimal | None = None
    api_key_file: Path | None = None
    api_key_env: str | None = None
    upstream_base_url: str = "https://api.anthropic.com"
    pricing_path: Path | None = None
    max_price_age_days: int = 30
    allow_stale_prices: bool = False
    host: str = "127.0.0.1"
    port: int = 0
    state_dir: Path | None = None
    token_file: Path | None = None
    log_path: Path | None = None
    log_content_hashes: bool = False
    max_output_tokens: int = 16_384
    max_request_bytes: int = 16 * 1024 * 1024
    count_tokens: Literal["auto", "off"] = "auto"
    count_margin_factor: Decimal = Decimal("1.10")
    count_margin_tokens: int = 512
    fallback_overhead_tokens: int = 8192
    worst_case_multiplier: Decimal = Decimal("1.10")
    max_concurrent: int = 8
    max_requests_per_minute: int = 120
    max_requests_total: int | None = None
    connect_timeout_s: float = 10.0
    request_timeout_s: float = 1200.0
    count_timeout_s: float = 30.0
    unbilled_error_statuses: tuple[int, ...] = DEFAULT_UNBILLED_STATUSES
    allowed_betas: tuple[str, ...] = DEFAULT_ALLOWED_BETAS
    allowed_content_types: tuple[str, ...] = DEFAULT_CONTENT_TYPES
    image_allowance_tokens: int = MIN_IMAGE_ALLOWANCE_TOKENS
    allowed_anthropic_versions: tuple[str, ...] = DEFAULT_ANTHROPIC_VERSIONS
    max_consecutive_upstream_failures: int = 8
    halt_on_anomaly: bool = True
    halt_on_account_error: bool = True
    ledger_lock_timeout_s: int = 60
    shutdown_grace_s: float = 30.0
    source: Path | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if _NAME.fullmatch(self.experiment) is None:
            raise ConfigError(
                "experiment must be 1 to 64 characters: letters, digits, '.', '_' or '-'"
            )
        if self.ceiling_usd <= 0:
            raise ConfigError("ceiling_usd must be positive")
        if not (0 < self.per_request_cap_usd <= self.ceiling_usd):
            raise ConfigError("per_request_cap_usd must be positive and at most ceiling_usd")
        if self.per_session_cap_usd is not None and not (
            0 < self.per_session_cap_usd <= self.ceiling_usd
        ):
            raise ConfigError("per_session_cap_usd must be positive and at most ceiling_usd")
        if self.max_uncertain_spend_usd is not None and not (
            0 < self.max_uncertain_spend_usd <= self.ceiling_usd
        ):
            raise ConfigError("max_uncertain_spend_usd must be positive and at most ceiling_usd")
        if not self.models or len(set(self.models)) != len(self.models):
            raise ConfigError("models must list at least one model id, each once")
        if (self.api_key_file is None) == (self.api_key_env is None):
            raise ConfigError("name exactly one of api_key_file and api_key_env")
        if self.api_key_env is not None and _ENV_NAME.fullmatch(self.api_key_env) is None:
            raise ConfigError("api_key_env must be the NAME of an environment variable")
        if not _is_loopback(self.host):
            raise ConfigError(
                f"host {self.host!r} is not a loopback address; the gateway serves only 127.0.0.1"
                " or ::1 (anything else would offer the budget to other machines)"
            )
        if not (0 <= self.port <= 65535):
            raise ConfigError("port must be between 0 and 65535")
        self._check_upstream()
        if self.count_tokens not in ("auto", "off"):
            raise ConfigError("count_tokens must be 'auto' or 'off'")
        if self.max_concurrent < 1 or self.max_requests_per_minute < 1:
            raise ConfigError("max_concurrent and max_requests_per_minute must be at least 1")
        if self.max_requests_total is not None and self.max_requests_total < 1:
            raise ConfigError("max_requests_total must be at least 1 when set")
        if self.count_margin_factor < 1:
            raise ConfigError("count_margin_factor must be at least 1")
        if self.worst_case_multiplier < MIN_WORST_CASE_MULTIPLIER:
            raise ConfigError(
                f"worst_case_multiplier must be at least {MIN_WORST_CASE_MULTIPLIER}, got "
                f"{self.worst_case_multiplier}: that is the price multiplier of US-only inference, "
                "which the gateway cannot exclude (the workspace's default inference geography is "
                "not visible in a request), and a reservation below it lets a response billed at "
                "that price cross the ceiling (docs/GATEWAY.md section 5.2)"
            )
        if any(not (100 <= status <= 599) for status in self.unbilled_error_statuses):
            raise ConfigError("unbilled_error_statuses must be HTTP statuses")
        if any(200 <= status < 300 for status in self.unbilled_error_statuses):
            raise ConfigError("unbilled_error_statuses must not contain success statuses")
        known_types = {"text", "tool_use", "tool_result", "thinking", "redacted_thinking"}
        known_types |= {"image", "document"}
        if not self.allowed_content_types or set(self.allowed_content_types) - known_types:
            raise ConfigError(
                f"allowed_content_types must be a non-empty subset of {sorted(known_types)}"
            )
        if self.image_allowance_tokens < MIN_IMAGE_ALLOWANCE_TOKENS:
            raise ConfigError(
                f"image_allowance_tokens must be at least {MIN_IMAGE_ALLOWANCE_TOKENS}, got "
                f"{self.image_allowance_tokens}: that is the most one inline image can cost, and "
                "the bytes of an image do not bound its tokens (docs/GATEWAY.md section 5.2)"
            )
        if not self.allowed_anthropic_versions or any(
            _API_VERSION.fullmatch(version) is None for version in self.allowed_anthropic_versions
        ):
            raise ConfigError(
                "allowed_anthropic_versions must be a non-empty list of API versions written as "
                "dates, such as 2023-06-01"
            )

    def _check_upstream(self) -> None:
        parts = urlsplit(self.upstream_base_url)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise ConfigError("upstream_base_url must be an http(s) URL with a host")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ConfigError(
                "upstream_base_url must not contain credentials, a query or a fragment"
            )
        if parts.scheme == "http" and not _is_loopback(parts.hostname):
            raise ConfigError(
                "upstream_base_url must use https unless it points at a loopback address "
                "(the real key must never travel in clear text over a network)"
            )

    # ----------------------------------------------------------------------- derived paths

    @property
    def run_dir(self) -> Path:
        """Directory for the instance lock, the token, the request log and the status file."""
        if self.state_dir is not None:
            return self.state_dir
        return self.ledger.parent / "gateway" / self.experiment

    @property
    def lock_path(self) -> Path:
        """The single-instance lock of this (ledger, experiment).

        It lives next to the *real* ledger file (symbolic links resolved), not in ``run_dir``: two
        gateways for one experiment must exclude each other whatever their ``state_dir`` and
        however they spell the ledger path, because the second would otherwise book the first
        one's requests in flight as spent (a dead session's reservations).
        """
        real = self.ledger.resolve()
        return real.with_name(f".{real.name}.gateway-{self.experiment}.lock")

    @property
    def status_path(self) -> Path:
        """Where the running gateway records its pid, session, address and start time."""
        return self.run_dir / "gateway.json"

    @property
    def token_path(self) -> Path:
        """Where the per-run client token is written (mode 0600)."""
        return self.token_file if self.token_file is not None else self.run_dir / "token"

    @property
    def request_log_path(self) -> Path:
        """The JSON-lines request log."""
        return self.log_path if self.log_path is not None else self.run_dir / "requests.jsonl"

    def with_overrides(self, **changes: Any) -> GatewayConfig:
        """Return a copy with some fields replaced (validation runs again)."""
        return replace(self, **changes)

    def public_summary(self) -> dict[str, Any]:
        """A JSON-ready description without anything secret (the key is only ever named)."""
        return {
            "experiment": self.experiment,
            "ledger": str(self.ledger),
            "ceiling_usd": str(self.ceiling_usd),
            "per_request_cap_usd": str(self.per_request_cap_usd),
            "per_session_cap_usd": (
                None if self.per_session_cap_usd is None else str(self.per_session_cap_usd)
            ),
            "max_uncertain_spend_usd": (
                None if self.max_uncertain_spend_usd is None else str(self.max_uncertain_spend_usd)
            ),
            "models": list(self.models),
            "api_key_source": (
                {"file": str(self.api_key_file)}
                if self.api_key_file is not None
                else {"env": self.api_key_env}
            ),
            "upstream_base_url": self.upstream_base_url,
            "max_output_tokens": self.max_output_tokens,
            "max_concurrent": self.max_concurrent,
            "max_requests_per_minute": self.max_requests_per_minute,
            "max_requests_total": self.max_requests_total,
            "count_tokens": self.count_tokens,
            "worst_case_multiplier": str(self.worst_case_multiplier),
            "allow_stale_prices": self.allow_stale_prices,
            "max_price_age_days": self.max_price_age_days,
            "unbilled_error_statuses": list(self.unbilled_error_statuses),
            "allowed_betas": list(self.allowed_betas),
            "allowed_content_types": list(self.allowed_content_types),
            "image_allowance_tokens": self.image_allowance_tokens,
            "allowed_anthropic_versions": list(self.allowed_anthropic_versions),
            "halt_on_anomaly": self.halt_on_anomaly,
            "halt_on_account_error": self.halt_on_account_error,
            "log_content_hashes": self.log_content_hashes,
            "run_dir": str(self.run_dir),
        }

    def enforced_limits(self) -> dict[str, Any]:
        """The :data:`ENFORCED_LIMITS` of this configuration as JSON-ready values (money as text)."""
        summary = self.public_summary()
        return {name: summary[name] for name in ENFORCED_LIMITS}

    # --------------------------------------------------------------------------- parsing

    @classmethod
    def from_mapping(cls, table: Mapping[str, Any], *, base_dir: Path) -> GatewayConfig:
        """Build a configuration from the parsed ``[gateway]`` table (strict: no unknown keys)."""
        data = dict(table)

        def take(key: str, default: Any = ...) -> Any:
            if key in data:
                return data.pop(key)
            if default is ...:
                raise ConfigError(f"[gateway] is missing the required key {key!r}")
            return default

        built: dict[str, Any] = {
            "experiment": _text(take("experiment"), "experiment"),
            "ledger": _path(take("ledger"), "ledger", base_dir),
            "ceiling_usd": _money(take("ceiling_usd"), "ceiling_usd"),
            "per_request_cap_usd": _money(take("per_request_cap_usd"), "per_request_cap_usd"),
        }
        session_cap = take("per_session_cap_usd", None)
        built["per_session_cap_usd"] = (
            None if session_cap is None else _money(session_cap, "per_session_cap_usd")
        )
        uncertain_cap = take("max_uncertain_spend_usd", None)
        built["max_uncertain_spend_usd"] = (
            None if uncertain_cap is None else _money(uncertain_cap, "max_uncertain_spend_usd")
        )
        raw_models = take("models")
        if not isinstance(raw_models, list) or not all(isinstance(m, str) for m in raw_models):
            raise ConfigError("models must be a list of model id strings")
        built["models"] = tuple(raw_models)

        for key in ("api_key_file", "state_dir", "token_file", "log_path", "pricing_path"):
            value = take(key, None)
            built[key] = None if value is None else _path(value, key, base_dir)
        key_env = take("api_key_env", None)
        built["api_key_env"] = None if key_env is None else _text(key_env, "api_key_env")
        built["upstream_base_url"] = _text(
            take("upstream_base_url", cls.upstream_base_url), "upstream_base_url"
        ).rstrip("/")
        built["host"] = _text(take("host", cls.host), "host")
        built["port"] = _int(take("port", cls.port), "port", minimum=0, maximum=65535)
        built["max_price_age_days"] = _int(
            take("max_price_age_days", cls.max_price_age_days), "max_price_age_days", minimum=0
        )
        for key in (
            "allow_stale_prices",
            "log_content_hashes",
            "halt_on_anomaly",
            "halt_on_account_error",
        ):
            built[key] = _bool(take(key, getattr(cls, key)), key)
        built["max_output_tokens"] = _int(
            take("max_output_tokens", cls.max_output_tokens),
            "max_output_tokens",
            minimum=1,
            maximum=1_000_000,
        )
        built["max_request_bytes"] = _int(
            take("max_request_bytes", cls.max_request_bytes), "max_request_bytes", minimum=1024
        )
        built["count_tokens"] = _text(take("count_tokens", cls.count_tokens), "count_tokens")
        built["count_margin_factor"] = _factor(
            take("count_margin_factor", cls.count_margin_factor), "count_margin_factor"
        )
        built["count_margin_tokens"] = _int(
            take("count_margin_tokens", cls.count_margin_tokens), "count_margin_tokens", minimum=0
        )
        built["fallback_overhead_tokens"] = _int(
            take("fallback_overhead_tokens", cls.fallback_overhead_tokens),
            "fallback_overhead_tokens",
            minimum=0,
        )
        # No lower bound here: the one that counts, and its explanation, is in __post_init__.
        built["worst_case_multiplier"] = _money(
            take("worst_case_multiplier", cls.worst_case_multiplier),
            "worst_case_multiplier",
            positive=False,
        )
        for key in (
            "max_concurrent",
            "max_requests_per_minute",
            "max_consecutive_upstream_failures",
            "ledger_lock_timeout_s",
        ):
            built[key] = _int(take(key, getattr(cls, key)), key, minimum=1)
        total = take("max_requests_total", None)
        built["max_requests_total"] = (
            None if total is None else _int(total, "max_requests_total", minimum=1)
        )
        for key in (
            "connect_timeout_s",
            "request_timeout_s",
            "count_timeout_s",
            "shutdown_grace_s",
        ):
            built[key] = _seconds(take(key, getattr(cls, key)), key)
        statuses = take("unbilled_error_statuses", list(DEFAULT_UNBILLED_STATUSES))
        if not isinstance(statuses, list):
            raise ConfigError("unbilled_error_statuses must be a list of HTTP statuses")
        built["unbilled_error_statuses"] = tuple(
            _int(status, "unbilled_error_statuses entry", minimum=100, maximum=599)
            for status in statuses
        )
        betas = take("allowed_betas", list(DEFAULT_ALLOWED_BETAS))
        if not isinstance(betas, list) or not all(isinstance(b, str) and b for b in betas):
            raise ConfigError("allowed_betas must be a list of strings")
        built["allowed_betas"] = tuple(betas)
        content_types = take("allowed_content_types", list(DEFAULT_CONTENT_TYPES))
        if not isinstance(content_types, list) or not all(
            isinstance(item, str) and item for item in content_types
        ):
            raise ConfigError("allowed_content_types must be a list of strings")
        built["allowed_content_types"] = tuple(content_types)
        # No lower bound here either: the one that counts, and its explanation, is in __post_init__.
        built["image_allowance_tokens"] = _int(
            take("image_allowance_tokens", cls.image_allowance_tokens),
            "image_allowance_tokens",
            minimum=0,
        )
        versions = take("allowed_anthropic_versions", list(DEFAULT_ANTHROPIC_VERSIONS))
        if not isinstance(versions, list) or not all(isinstance(v, str) and v for v in versions):
            raise ConfigError("allowed_anthropic_versions must be a list of strings")
        built["allowed_anthropic_versions"] = tuple(versions)
        if data:
            raise ConfigError(f"[gateway] has unknown key(s): {sorted(data)}")
        return cls(**built)

    @classmethod
    def from_toml(cls, text: str, *, base_dir: Path) -> GatewayConfig:
        """Parse the text of a configuration file."""
        try:
            parsed = tomllib.loads(text, parse_float=Decimal)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"the gateway configuration is not valid TOML: {exc}") from exc
        table = parsed.pop("gateway", None)
        if not isinstance(table, dict) or parsed:
            raise ConfigError("the configuration must consist of one [gateway] table")
        return cls.from_mapping(table, base_dir=base_dir)


def limits_differences(
    live: Mapping[str, Any], file: Mapping[str, Any]
) -> dict[str, tuple[Any, Any]]:
    """The :data:`ENFORCED_LIMITS` whose value differs: ``{name: (live value, file value)}``.

    Money is compared as numbers (``"4"`` and ``"4.00"`` are one value); anything that is absent
    from ``live`` counts as different, because a limit that the running gateway does not report is
    a limit that cannot be vouched for.
    """
    different: dict[str, tuple[Any, Any]] = {}
    for name in ENFORCED_LIMITS:
        seen, wanted = live.get(name, "(not reported)"), file.get(name)
        if seen == wanted:
            continue
        try:
            if (
                seen is not None
                and wanted is not None
                and Decimal(str(seen)) == Decimal(str(wanted))
            ):
                continue
        except ArithmeticError:
            pass
        different[name] = (seen, wanted)
    return different


def load_config(path: str | Path) -> GatewayConfig:
    """Read and validate a gateway configuration file."""
    location = Path(path).expanduser().resolve()
    try:
        text = location.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read the gateway configuration {location}: {exc}") from exc
    config = GatewayConfig.from_toml(text, base_dir=location.parent)
    return replace(config, source=location)
