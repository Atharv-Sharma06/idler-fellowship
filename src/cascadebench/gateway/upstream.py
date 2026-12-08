"""The only code that holds the real provider key and talks to the provider.

The key is revealed in exactly one place, :meth:`Upstream._headers`.  Redirects are never
followed (a redirect could carry the key to another host), environment proxies are ignored
(``trust_env=False``), and responses are requested without compression so that the bytes the
gateway scrubs and forwards are the bytes the provider sent.

``count_tokens`` calls the provider's free token-counting endpoint.  Any failure (an error
status, a timeout, a malformed answer, an unsupported upstream) returns ``None``: the caller
then uses the conservative byte bound.  After three failures in a row counting is skipped for
a minute so that a dead endpoint does not add its timeout to every request.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any, Final

import httpx

from cascadebench.gateway.config import GatewayConfig
from cascadebench.gateway.credentials import Secret
from cascadebench.gateway.request import AnalyzedRequest

__all__ = ["FORWARDED_RESPONSE_HEADERS", "Upstream"]

USER_AGENT: Final = "cascadebench-gateway/1"
#: Response headers passed to the client (everything else, cookies and organization ids
#: included, stays inside the gateway).
FORWARDED_RESPONSE_HEADERS: Final = (
    "content-type",
    "request-id",
    "retry-after",
    "x-should-retry",
)
_COUNT_FAILURES_BEFORE_PAUSE: Final = 3
_COUNT_PAUSE_S: Final = 60.0


class Upstream:
    """Asynchronous client for the provider's Messages API."""

    def __init__(
        self,
        config: GatewayConfig,
        key: Secret,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._cfg = config
        self._key = key
        self._client = httpx.AsyncClient(
            base_url=config.upstream_base_url,
            timeout=httpx.Timeout(
                connect=config.connect_timeout_s,
                read=config.request_timeout_s,
                write=60.0,
                pool=60.0,
            ),
            limits=httpx.Limits(max_connections=max(8, config.max_concurrent * 2 + 4)),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
        self._count_failures = 0
        self._count_paused_until = 0.0

    def _headers(self, request: AnalyzedRequest, *, stream: bool) -> dict[str, str]:
        headers = {
            "x-api-key": self._key.reveal(),
            "anthropic-version": request.anthropic_version,
            "content-type": "application/json",
            "accept": "text/event-stream" if stream else "application/json",
            "accept-encoding": "identity",
            "user-agent": USER_AGENT,
        }
        if request.anthropic_beta:
            headers["anthropic-beta"] = ",".join(request.anthropic_beta)
        return headers

    def build(self, request: AnalyzedRequest, *, stream: bool) -> httpx.Request:
        """Build the upstream ``POST /v1/messages`` request."""
        return self._client.build_request(
            "POST",
            "/v1/messages",
            content=request.forward_body,
            headers=self._headers(request, stream=stream),
        )

    async def post(self, request: AnalyzedRequest) -> httpx.Response:
        """Send a non-streaming request and read the whole answer."""
        return await self._client.send(self.build(request, stream=False))

    async def open_stream(self, request: AnalyzedRequest) -> httpx.Response:
        """Send a streaming request and return as soon as the headers arrive."""
        return await self._client.send(self.build(request, stream=True), stream=True)

    async def count_tokens(self, request: AnalyzedRequest) -> int | None:
        """Ask the provider how many input tokens ``request`` has, or return ``None``."""
        if self._cfg.count_tokens == "off" or time.monotonic() < self._count_paused_until:
            return None
        try:
            response = await self._client.post(
                "/v1/messages/count_tokens",
                content=request.count_body,
                headers=self._headers(request, stream=False),
                timeout=httpx.Timeout(
                    self._cfg.count_timeout_s, connect=self._cfg.connect_timeout_s
                ),
            )
            if response.status_code != 200:
                raise ValueError("count_tokens status")
            payload: Any = json.loads(response.content)
            count = payload["input_tokens"] if isinstance(payload, Mapping) else None
            if type(count) is not int or count < 0:
                raise ValueError("count_tokens body")
        except Exception:  # any failure means: use the byte bound
            self._count_failures += 1
            if self._count_failures >= _COUNT_FAILURES_BEFORE_PAUSE:
                self._count_paused_until = time.monotonic() + _COUNT_PAUSE_S
                self._count_failures = 0
            return None
        self._count_failures = 0
        return int(count)

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    def __repr__(self) -> str:
        return f"Upstream(base_url={self._cfg.upstream_base_url!r}, key=<redacted>)"
