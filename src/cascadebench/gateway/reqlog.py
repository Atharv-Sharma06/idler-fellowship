"""The request log: one JSON object per line, never a key, never prompt or response text.

Fields of every line (``null`` when not applicable):

========================  ====================================================================
``ts``                    UTC time the request finished, ISO 8601 with microseconds
``request_id``            ``gw-<session>-<n>``, the same id appears in the ledger as ``source_ref``
``session``               the gateway session (changes on every start)
``client_session``        the ``X-Session-ID`` / ``session_id`` the client sent (a trial id)
``session_key``           the trial the request is charged to (``(no-session)`` without an id);
                          ``<id>-cont-<n>`` and ``<id>-summarization-...`` map to ``<id>``
``endpoint``              ``messages`` or the refused path
``model``                 canonical model id
``stream``                whether the client asked for a stream
``outcome``               ``ok``, ``refused``, ``unbilled_error``, ``uncertain``, ``anomaly``
``status``                HTTP status sent to the client
``refusal``               refusal code, or ``null``
``reason``                short scrubbed explanation (never content)
``reserved_usd``          worst case reserved for this request
``actual_usd``            cost of the reported usage, when it could be priced
``booked_usd``            what was recorded as spent
``billing``               ``exact``, ``assumed_worst_case``, ``none``
``tokens``                ``{input, cache_read, cache_write_5m, cache_write_1h, output}``
``input_bound_tokens``    the prompt-token upper bound used for the reservation
``input_bound_source``    ``count_tokens`` or ``bytes``
``max_tokens``            ``max_tokens`` of the request
``upstream_status``       HTTP status of the provider's answer
``latency_ms``            wall time inside the gateway
``ledger_unit``           the ledger unit of this request
``ledger_seq``            sequence number of the reservation entry
``body_sha256``           hash of the forwarded body (only with ``log_content_hashes``)
``response_sha256``       hash of the response body (only with ``log_content_hashes``)
========================  ====================================================================
"""

from __future__ import annotations

import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from cascadebench.gateway.credentials import Scrubber

__all__ = ["LOG_FIELDS", "RequestLog", "utc_stamp"]

LOG_FIELDS: Final = (
    "ts",
    "request_id",
    "session",
    "client_session",
    "session_key",
    "endpoint",
    "model",
    "stream",
    "outcome",
    "status",
    "refusal",
    "reason",
    "reserved_usd",
    "actual_usd",
    "booked_usd",
    "billing",
    "tokens",
    "input_bound_tokens",
    "input_bound_source",
    "max_tokens",
    "upstream_status",
    "latency_ms",
    "ledger_unit",
    "ledger_seq",
    "body_sha256",
    "response_sha256",
)


def utc_stamp(moment: datetime | None = None) -> str:
    """Return ``moment`` (default now) as ``YYYY-MM-DDTHH:MM:SS.ffffffZ``."""
    value = moment if moment is not None else datetime.now(tz=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class RequestLog:
    """Append-only JSON-lines log, one ``os.write`` per line, owner-readable only."""

    def __init__(self, path: Path, scrubber: Scrubber) -> None:
        self.path = path
        self._scrubber = scrubber
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_CLOEXEC", 0)
        self._fd: int | None = os.open(path, flags, 0o600)

    def write(self, record: dict[str, Any]) -> None:
        """Append one record (unknown keys are dropped, secrets are scrubbed)."""
        clean = {key: record.get(key) for key in LOG_FIELDS}
        clean["ts"] = clean["ts"] or utc_stamp()
        line = json.dumps(clean, sort_keys=True, separators=(",", ":"), default=str)
        payload = self._scrubber.data(line.encode("utf-8")) + b"\n"
        with self._lock:
            if self._fd is None:
                return
            view = memoryview(payload)
            while view:
                view = view[os.write(self._fd, view) :]

    def close(self) -> None:
        """Close the file (further writes are ignored)."""
        with self._lock:
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None
