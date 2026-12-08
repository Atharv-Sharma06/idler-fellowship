"""Errors of the gateway and the refusals it returns to clients.

A :class:`Refusal` is a decision, not a failure: the gateway looked at a request and did not
forward it.  Every refusal has a stable machine-readable ``code`` (also sent in the
``x-cascadebench-refusal`` response header and written to the request log) and a message that
never contains a credential or any part of a prompt.

How a refusal looks to the client matters, because Harbor's Terminus-2 retries nearly every
exception.  Measured against Harbor 0.28.0 and LiteLLM 1.112.2 (docs/GATEWAY.md, section 4):

* ``final`` refusals use HTTP 401 with the Anthropic error type ``authentication_error``.
  LiteLLM raises ``AuthenticationError`` for it, which Harbor's LiteLLM wrapper does not retry
  (only Terminus-2's own three quick attempts remain, and each one is refused without being
  forwarded).  Nothing else Harbor classifies as "do not retry" is a plausible status for a
  budget refusal: a 400 may be taken for a context-length error, and every other status is
  retried with waits.
* ``transient`` refusals (rate cap, contention with requests in flight, ledger lock busy) use
  HTTP 429 with a ``retry-after`` header, so the client backs off and tries again.  They never
  leave a reservation behind.

Neither kind is ever worded with phrases LiteLLM maps to another exception (for example
"prompt is too long" or "overloaded"): :func:`final_text` and :func:`transient_text` build the
message and the tests check it against LiteLLM's classifier.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

__all__ = [
    "REFUSAL_HEADER",
    "ConfigError",
    "GatewayError",
    "Refusal",
    "StartupError",
    "error_envelope",
    "final_text",
    "transient_text",
]

REFUSAL_HEADER: Final = "x-cascadebench-refusal"


class GatewayError(Exception):
    """Base class for gateway errors."""


class ConfigError(GatewayError, ValueError):
    """The gateway configuration is missing, malformed or unsafe."""


class StartupError(GatewayError):
    """A precondition of serving is not met (ledger unverifiable, no authorization, ...)."""


def final_text(code: str, message: str) -> str:
    """Return the client-visible text of a refusal that retrying cannot fix."""
    return (
        f"cascadebench-gateway refused this request [{code}]: {message} "
        "The refusal is final and nothing was sent to the model provider."
    )


def transient_text(code: str, message: str) -> str:
    """Return the client-visible text of a refusal that may clear if the client waits."""
    return (
        f"cascadebench-gateway paused this request [{code}]: {message} "
        "Nothing was sent to the model provider; try again shortly."
    )


@dataclass(frozen=True)
class Refusal(GatewayError):
    """A request the gateway declines to forward.

    ``halt`` marks refusals after which the gateway itself stops admitting requests (its
    assumptions no longer hold: the ledger cannot be verified, pricing was exceeded, ...).
    """

    code: str
    message: str
    retryable: bool = False
    halt: bool = False
    status: int | None = None
    retry_after_s: int | None = None
    #: Machine-readable numbers behind the refusal (strings), for the log and the status record.
    details: dict[str, str] | None = field(default=None, compare=False)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"

    @property
    def http_status(self) -> int:
        """The HTTP status sent to the client."""
        if self.status is not None:
            return self.status
        return 429 if self.retryable else 401

    @property
    def client_text(self) -> str:
        """The message sent to the client."""
        if self.status in (404, 405):
            return f"cascadebench-gateway: {self.message}"
        build = transient_text if self.retryable else final_text
        return build(self.code, self.message)


def _error_type(status: int) -> str:
    return {
        400: "invalid_request_error",
        401: "authentication_error",
        403: "permission_error",
        404: "not_found_error",
        405: "invalid_request_error",
        413: "request_too_large",
        429: "rate_limit_error",
        502: "api_error",
        504: "timeout_error",
    }.get(status, "api_error")


def error_envelope(status: int, message: str, request_id: str) -> dict[str, object]:
    """Return an Anthropic-style error body."""
    return {
        "type": "error",
        "error": {"type": _error_type(status), "message": message},
        "request_id": request_id,
    }
