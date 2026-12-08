"""The small durable records the gateway keeps in its run directory, and the request-log summary.

Two records exist so that the status stays true after the gateway has died:

``halted.json``
    written the moment the gateway halts (the reason, the time, the gateway session); removed by
    the next start, which is the person's decision to continue;
``sessions.json``
    the sessions (trials) that were refused for their own cost cap, with the numbers at the time
    of the refusal; kept across restarts, because the trial it names is over.

Both are written atomically (temporary file, then rename) and *best effort*: a failure to write
them must never hide the event they describe, so errors are swallowed here and the event itself is
always also in the request log and in the process's own state.  Neither holds a credential.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from cascadebench.budget.money import ZERO, exact_add
from cascadebench.gateway.config import GatewayConfig
from cascadebench.gateway.reqlog import utc_stamp

__all__ = [
    "HALT_FILE",
    "SCHEMA_VERSION",
    "SESSIONS_FILE",
    "clear_halt",
    "log_summary",
    "read_halt",
    "read_sessions_record",
    "record_halt",
    "write_sessions_record",
]

SCHEMA_VERSION: Final = 1
HALT_FILE: Final = "halted.json"
SESSIONS_FILE: Final = "sessions.json"


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def record_halt(config: GatewayConfig, *, reason: str, session: str) -> None:
    """Write ``halted.json``."""
    with contextlib.suppress(OSError):
        _write_json(
            config.run_dir / HALT_FILE,
            {
                "schema_version": SCHEMA_VERSION,
                "halted_at": utc_stamp(),
                "reason": reason,
                "session": session,
            },
        )


def read_halt(config: GatewayConfig) -> dict[str, Any] | None:
    """Return the content of ``halted.json`` or ``None`` when the gateway is not halted."""
    return _read_json(config.run_dir / HALT_FILE)


def clear_halt(config: GatewayConfig) -> None:
    """Remove ``halted.json`` (a start does this: restarting is the decision to continue)."""
    with contextlib.suppress(OSError):
        (config.run_dir / HALT_FILE).unlink()


def read_sessions_record(config: GatewayConfig) -> dict[str, dict[str, Any]]:
    """Return the sessions refused for their own cap, by session key (empty when none)."""
    data = _read_json(config.run_dir / SESSIONS_FILE) or {}
    refused = data.get("refused_for_cap")
    if not isinstance(refused, dict):
        return {}
    return {str(key): dict(value) for key, value in refused.items() if isinstance(value, dict)}


def write_sessions_record(
    config: GatewayConfig, refused: dict[str, dict[str, Any]], *, session: str
) -> None:
    """Write ``sessions.json``."""
    with contextlib.suppress(OSError):
        _write_json(
            config.run_dir / SESSIONS_FILE,
            {
                "schema_version": SCHEMA_VERSION,
                "experiment": config.experiment,
                "per_session_cap_usd": (
                    None if config.per_session_cap_usd is None else str(config.per_session_cap_usd)
                ),
                "gateway_session": session,
                "updated": utc_stamp(),
                "refused_for_cap": refused,
            },
        )


def _rows(path: Path) -> list[dict[str, Any]]:
    """The well-formed lines of the request log (a torn or foreign line is skipped)."""
    rows: list[dict[str, Any]] = []
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _tally(rows: list[dict[str, Any]]) -> tuple[int, Counter[str], Counter[str], Decimal]:
    outcomes: Counter[str] = Counter()
    refusals: Counter[str] = Counter()
    booked = ZERO
    for row in rows:
        outcomes[str(row.get("outcome"))] += 1
        if row.get("refusal"):
            refusals[str(row["refusal"])] += 1
        if isinstance(row.get("booked_usd"), str):
            booked = exact_add(booked, Decimal(row["booked_usd"]))
    return len(rows), outcomes, refusals, booked


def log_summary(path: Path, *, session: str | None = None) -> dict[str, Any]:
    """Count the lines of the request log by outcome and refusal, and find the last request.

    The request log is appended across restarts, so ``lines``, ``outcomes``, ``refusals`` and
    ``booked_usd`` are *cumulative* over every gateway session of the experiment: after a restart
    they still hold what the previous sessions did.  The ``*_this_session`` fields count the lines
    of one gateway session only (its ``session`` field in the log): ``session`` is the one given
    (the running gateway's), else the session of the last line of the log, else ``None`` (an empty
    log: every ``*_this_session`` count is then empty).  A rule such as "stop when a budget refusal
    appears" belongs on ``refusals_this_session``; on ``refusals`` it would fire on the counts of
    a session that is long over.
    """
    rows = _rows(path)
    lines, outcomes, refusals, booked = _tally(rows)
    last: str | None = None
    for row in rows:
        if isinstance(row.get("ts"), str):
            last = row["ts"]
    if session is None:
        for row in reversed(rows):
            if isinstance(row.get("session"), str) and row["session"]:
                session = row["session"]
                break
    mine = [row for row in rows if session is not None and row.get("session") == session]
    mine_lines, mine_outcomes, mine_refusals, mine_booked = _tally(mine)
    return {
        "lines": lines,
        "outcomes": dict(outcomes),
        "refusals": dict(refusals),
        "booked_usd": str(booked),
        "last_request_at": last,
        "session": session,
        "lines_this_session": mine_lines,
        "outcomes_this_session": dict(mine_outcomes),
        "refusals_this_session": dict(mine_refusals),
        "booked_usd_this_session": str(mine_booked),
    }
