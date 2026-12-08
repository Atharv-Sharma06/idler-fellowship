"""What the runner checks about a route before it launches anything on it.

A ``local`` condition runs only if its model server answers (a call to ``/api/version`` through
the condition's base URL and ``/api/show`` for its alias); a ``gateway`` condition only if the
spend-bounding gateway is up, not halted and tied to this ledger and experiment.  Both checks
fail closed: a refusal is a :class:`RoutePreflightError` and nothing is launched, reserved or
written for the batch.

The HTTP helper here talks to loopback addresses only (it re-checks every URL with
:func:`~cascadebench.harbor.routes.parse_loopback_url`), so even the preflight cannot be pointed
at a remote host by a bad spec.  Everything the preflight touches from outside can be replaced
through :class:`RouteChecks`, which is how the tests run it without a model server or a gateway.
"""

from __future__ import annotations

import json
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from cascadebench.harbor.routes import RouteError, parse_loopback_url

__all__ = [
    "GpuFn",
    "HttpFn",
    "RouteChecks",
    "RoutePreflightError",
    "default_http",
    "http_json",
    "read_gpu",
]

#: ``(method, url, body, timeout_s) -> (status, response body)``; raises ``OSError`` when the
#: server cannot be reached.  Replaceable in tests.
HttpFn = Callable[[str, str, bytes | None, float, dict[str, str] | None], tuple[int, bytes]]
#: ``() -> {"name", "driver", "memory_used_mib", "memory_total_mib"}`` or ``None``.
GpuFn = Callable[[], "dict[str, Any] | None"]

_NO_PROXY: Final = urllib.request.ProxyHandler({})


class RoutePreflightError(RuntimeError):
    """A route cannot be used right now (its server or gateway is not ready); nothing was launched."""


def default_http(
    method: str,
    url: str,
    body: bytes | None,
    timeout_s: float,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    """One loopback HTTP request with the standard library (no proxy, no redirects).

    Raises:
        RoutePreflightError: ``url`` is not an ``http`` URL on a loopback host.
        OSError: The server did not answer.
    """
    scheme, _, rest = url.partition("://")
    origin = rest.partition("/")[0]
    path = "/" + rest.partition("/")[2]
    try:
        parse_loopback_url(f"{scheme}://{origin}", what="preflight", paths=("",))
    except RouteError as exc:
        raise RoutePreflightError(str(exc)) from exc
    request = urllib.request.Request(
        url, data=body, method=method, headers={"Accept": "application/json", **(headers or {})}
    )
    if body is not None:
        request.add_header("Content-Type", "application/json")
    opener = urllib.request.build_opener(_NO_PROXY, _NoRedirect)
    try:
        with opener.open(request, timeout=timeout_s) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except urllib.error.URLError as exc:
        raise OSError(f"{path}: {exc.reason}") from exc


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_NoRedirect = _NoRedirectHandler()


def http_json(
    http: HttpFn,
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout_s: float = 10.0,
    headers: dict[str, str] | None = None,
    what: str,
) -> Any:
    """Call ``url`` and parse the JSON answer; any failure is a :class:`RoutePreflightError`."""
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    try:
        status, data = http(method, url, body, timeout_s, headers)
    except (OSError, ValueError) as exc:
        raise RoutePreflightError(f"{what}: no answer from {url} ({exc})") from exc
    if status != 200:
        raise RoutePreflightError(f"{what}: {url} answered HTTP {status}")
    try:
        return json.loads(data)
    except ValueError as exc:
        raise RoutePreflightError(f"{what}: {url} did not answer JSON ({exc})") from exc


def read_gpu() -> dict[str, Any] | None:
    """The GPU's name, driver and memory in use, from ``nvidia-smi`` (``None`` if it cannot run)."""
    try:
        done = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0 or not done.stdout.strip():
        return None
    first = done.stdout.strip().splitlines()[0]
    parts = [part.strip() for part in first.split(",")]
    if len(parts) != 4:
        return None
    try:
        return {
            "name": parts[0],
            "driver": parts[1],
            "memory_used_mib": int(parts[2]),
            "memory_total_mib": int(parts[3]),
            "source": "nvidia-smi",
        }
    except ValueError:
        return None


@dataclass
class RouteChecks:
    """The outside world of the route preflight, replaceable in tests.

    Attributes:
        http: Loopback HTTP (default: :func:`default_http`).
        gpu: The GPU reading (default: :func:`read_gpu`).
        warm_up: Load the local model with one tiny request before recording its state (so the
            reproducibility record shows the loaded context and the VRAM in use).
        gateway: The gateway client (default: ``None``, which means the package client of
            :mod:`cascadebench.runner.gateway_client`, built on first use).
    """

    http: HttpFn = default_http
    gpu: GpuFn = read_gpu
    warm_up: bool = True
    gateway: Any = field(default=None)
