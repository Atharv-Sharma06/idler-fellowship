"""The gateway's machine-readable status: ``python -m cascadebench.gateway status --json``.

One function, :func:`collect_status`, reads what is durable (the verified ledger, the request log,
the halt record and the per-session record in the run directory, the single-instance lock) and
returns a JSON-ready dictionary.  The runner consumes it; docs/GATEWAY.md section 10 documents the
schema.  It never reads the provider key or the client token and makes no network call.

The small records that keep the status true after the gateway has died (``halted.json``,
``sessions.json``) are described in :mod:`cascadebench.gateway.records`.

The per-session totals are not stored anywhere else: they are the sums of the ledger's own units
(the ``spent`` and the open reservation of every ``gw/.../<session>`` unit), so they cannot drift
from the money that the ceiling counts.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from cascadebench.budget import (
    BudgetError,
    Ledger,
    LedgerLockTimeout,
    LedgerState,
    PriceTable,
    StalePriceTableError,
    load_price_table,
)
from cascadebench.budget.money import ZERO, canonical, exact_add, exact_sub
from cascadebench.budget.pricing import default_pricing_path
from cascadebench.gateway.admission import UNIT_PREFIX, unit_model, unit_session_key
from cascadebench.gateway.config import GatewayConfig, limits_differences
from cascadebench.gateway.records import (
    SCHEMA_VERSION,
    log_summary,
    read_halt,
    read_sessions_record,
)
from cascadebench.gateway.reqlog import utc_stamp
from cascadebench.gateway.server import gateway_is_running, read_status_file

__all__ = ["collect_status"]


def _pid_alive(pid: object) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _decimal_or(value: object, fallback: Decimal | None) -> Decimal | None:
    """``value`` as a finite Decimal, else ``fallback``."""
    if value is None:
        return fallback
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return fallback
    return number if number.is_finite() else fallback


def _session_rows(
    state: LedgerState,
    config: GatewayConfig,
    refused: dict[str, dict[str, Any]],
    cap: Decimal | None,
) -> dict[str, dict[str, Any]]:
    """Per-session totals from the ledger's units, merged with the cap-refusal record.

    ``cap`` is the per-session cap in force (the running gateway's own, see ``collect_status``).
    """
    sums: dict[str, dict[str, Any]] = {}
    for (experiment, unit), balance in state.units.items():
        if experiment != config.experiment or not unit.startswith(UNIT_PREFIX):
            continue
        key = unit_session_key(unit)
        if key is None:
            continue
        row = sums.setdefault(key, {"spent": ZERO, "reserved": ZERO, "requests": 0})
        row["spent"] = exact_add(row["spent"], balance.spent)
        row["reserved"] = exact_add(row["reserved"], balance.outstanding)
        row["requests"] += 1
    for key in refused:
        sums.setdefault(key, {"spent": ZERO, "reserved": ZERO, "requests": 0})
    rows: dict[str, dict[str, Any]] = {}
    for key in sorted(sums):
        values = sums[key]
        committed = exact_add(values["spent"], values["reserved"])
        record = refused.get(key)
        rows[key] = {
            "spent_usd": str(canonical(values["spent"])),
            "reserved_usd": str(canonical(values["reserved"])),
            "committed_usd": str(canonical(committed)),
            "cap_usd": None if cap is None else str(cap),
            "cap_remaining_usd": (
                None if cap is None else str(canonical(exact_sub(cap, committed)))
            ),
            "requests": values["requests"],
            "refused_for_cap": record is not None,
            "cap_refusals": int(record.get("refusals", 0)) if record else 0,
            "first_cap_refusal_at": record.get("first_refused_at") if record else None,
            "last_cap_refusal_at": record.get("last_refused_at") if record else None,
        }
    return rows


def collect_status(
    config: GatewayConfig,
    *,
    ledger: Ledger | None = None,
    prices: PriceTable | None = None,
    today: date | None = None,
    lock_timeout_s: int = 10,
) -> dict[str, Any]:
    """Return the gateway's status as a JSON-ready dictionary (schema: docs/GATEWAY.md).

    ``ready`` is true only when a gateway of this experiment is running, is not halted, and
    everything it needs is in order: the ledger verifies, the experiment is authorized, money is
    left under the ceiling and the price table is fresh.  ``not_ready_reasons`` says what is not.
    Reading is side-effect free.  A ledger that another process keeps locked for longer than
    ``lock_timeout_s`` seconds is reported as ``ledger.busy`` (and not ready), not waited for: the
    runner that polls this must not hang for as long as the ledger's own lock timeout.

    **Limits.**  ``ceiling_usd`` and ``per_session_cap_usd`` (and ``limits.enforced``) are what the
    *running* gateway enforces, as it recorded them in ``gateway.json`` when it started: the
    configuration file can be edited afterwards and only a restart makes the gateway read it again.
    ``limits.configuration_file`` is what the file says now and ``limits.source`` says where the
    shown values come from.  When the two differ the gateway is not ready, and the reason names
    each limit; when no gateway is running, or one that did not record its limits, the file's
    values are shown (and the second case is not ready either).
    """
    reasons: list[str] = []
    warnings: list[str] = []
    store = (
        ledger
        if ledger is not None
        else Ledger(config.ledger, lock_timeout_s=min(config.ledger_lock_timeout_s, lock_timeout_s))
    )

    # --- the process
    running = gateway_is_running(config)
    info = read_status_file(config) if running else None
    if running and info is not None and not _pid_alive(info.get("pid")):
        running = False  # the kernel drops a dead process's lock; do not trust a leftover file
    if not running:
        reasons.append("no gateway is running for this experiment")

    # --- the limits: the running gateway's own, then what the file says now
    file_limits = config.enforced_limits()
    live_limits: dict[str, Any] | None = None
    if running:
        recorded = info.get("limits") if info is not None else None
        if isinstance(recorded, dict):
            live_limits = dict(recorded)
            for name, (seen, wanted) in limits_differences(live_limits, file_limits).items():
                reasons.append(
                    f"the running gateway enforces {name} = {seen} but the configuration file "
                    f"says {wanted}: the file was edited after the gateway started (restart the "
                    "gateway so that it enforces what the file says, or restore the file)"
                )
        else:
            reasons.append(
                "the running gateway has not recorded the limits it enforces (gateway.json has "
                "no `limits`): what it enforces cannot be told from the configuration file; "
                "restart it"
            )
    shown = live_limits if live_limits is not None else file_limits
    ceiling = _decimal_or(shown.get("ceiling_usd"), config.ceiling_usd) or config.ceiling_usd
    cap = _decimal_or(shown.get("per_session_cap_usd"), None)
    out: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": utc_stamp(),
        "experiment": config.experiment,
        "ceiling_usd": str(ceiling),
        "per_session_cap_usd": None if cap is None else str(cap),
        "limits": {
            "source": "running gateway" if live_limits is not None else "configuration file",
            "enforced": shown,
            "configuration_file": file_limits,
        },
        "running": running,
        "gateway": info,
    }

    # --- halt
    halt = read_halt(config)
    out["halted"] = halt is not None
    out["halt_reason"] = None if halt is None else str(halt.get("reason"))
    out["halted_at"] = None if halt is None else halt.get("halted_at")
    if halt is not None:
        reasons.append(f"the gateway halted: {halt.get('reason')}")

    # --- the ledger
    state: LedgerState | None = None
    ledger_info: dict[str, Any] = {
        "ok": False,
        "busy": False,
        "entries": 0,
        "head_seq": None,
        "anchor_lag": None,
        "problems": [],
    }
    try:
        report = store.verify()
        ledger_info.update(ok=report.ok, entries=report.entries, problems=list(report.problems[:3]))
        if report.ok:
            view = store.read()
            state = view.state
            ledger_info["head_seq"] = state.head.seq
            # Entries the head anchor does not cover yet: 0 while the ledger is healthy (an append
            # writes the anchor before it lets go of the lock that this reading takes too).
            ledger_info["anchor_lag"] = view.anchor_lag
    except LedgerLockTimeout:
        ledger_info.update(busy=True, problems=["the ledger is locked by another process"])
    except (BudgetError, OSError) as exc:
        ledger_info["problems"] = [type(exc).__name__]
    out["ledger"] = ledger_info
    lag = ledger_info["anchor_lag"]
    if isinstance(lag, int) and lag > 0:
        # Not a reason for "not ready": a running gateway repairs the anchor by itself as soon as
        # it can be written, and until then it refuses new requests (the live status says so).
        warnings.append(
            f"the ledger's head anchor lags the ledger by {lag} entries (writing it failed: a full "
            "disk or a read-only file system), so the newest entries are not protected against "
            "being cut off unnoticed; a running gateway refuses new requests with "
            "`ledger_anchor_unwritable` until it can write the anchor, then writes it by itself; "
            "starting a gateway repairs it too (docs/GATEWAY.md 5.3)"
        )
    if state is None:
        if ledger_info["busy"]:
            reasons.append(
                f"the ledger could not be read within {lock_timeout_s} s: another process holds it"
            )
        else:
            reasons.append("the ledger cannot be verified: " + "; ".join(ledger_info["problems"]))
        out.update(
            spent_usd=None,
            reserved_usd=None,
            available_usd=None,
            available_under_ceiling_usd=None,
            authorization_usd=None,
            open_reservations=[],
            open_gateway_reservations={},
            sessions={},
            sessions_refused_for_cap=[],
        )
    else:
        spent, reserved = state.total.spent, state.total.reserved
        available = exact_sub(exact_sub(ceiling, spent), reserved)
        mine = state.experiment(config.experiment)
        out.update(
            spent_usd=str(spent),
            reserved_usd=str(reserved),
            available_usd=str(canonical(available)),
            available_under_ceiling_usd=str(canonical(available)),
            authorization_usd=None if mine.authorized_limit is None else str(mine.authorized_limit),
            experiment_spent_usd=str(mine.spent),
            experiment_reserved_usd=str(mine.reserved),
            experiment_headroom_usd=None if mine.headroom is None else str(mine.headroom),
        )
        if mine.authorized_limit is None:
            reasons.append(f"no authorization is recorded for experiment {config.experiment!r}")
        elif mine.authorized_limit == 0:
            reasons.append(f"the authorization of experiment {config.experiment!r} is revoked")
        elif mine.headroom is not None and mine.headroom <= 0:
            reasons.append("the experiment's authorization is used up")
        if available <= 0:
            reasons.append(
                f"the ceiling of {ceiling} USD is reached ({spent} spent, {reserved} reserved)"
            )
        open_rows: list[dict[str, Any]] = []
        gateway_open: dict[str, str] = {}
        for unit, amount in sorted(state.outstanding_units(config.experiment).items()):
            is_gateway = unit.startswith(UNIT_PREFIX)
            open_rows.append(
                {
                    "unit": unit,
                    "amount_usd": str(amount),
                    "kind": "gateway" if is_gateway else "other",
                    "model": unit_model(unit) if is_gateway else None,
                    "session_key": unit_session_key(unit) if is_gateway else None,
                }
            )
            if is_gateway:
                gateway_open[unit] = str(amount)
        out["open_reservations"] = open_rows
        out["open_gateway_reservations"] = gateway_open
        if gateway_open and not running:
            warnings.append(
                f"{len(gateway_open)} reservation(s) of an ended gateway session are open; the "
                "next start (or `recover`) books them as spent"
            )
        sessions = _session_rows(state, config, read_sessions_record(config), cap)
        out["sessions"] = sessions
        out["sessions_refused_for_cap"] = sorted(
            key for key, row in sessions.items() if row["refused_for_cap"]
        )

    # --- prices
    try:
        table = (
            prices
            if prices is not None
            else load_price_table(
                config.pricing_path if config.pricing_path is not None else default_pricing_path()
            )
        )
        out["prices_as_of"] = str(table.as_of)
        if not config.allow_stale_prices:
            table.ensure_fresh(
                today=today if today is not None else datetime.now(tz=UTC).date(),
                max_age_days=config.max_price_age_days,
            )
    except StalePriceTableError as exc:
        reasons.append(f"the price table is stale: {exc}")
    except BudgetError as exc:
        reasons.append(f"the price table cannot be read: {exc}")

    if cap is None:
        warnings.append("no per_session_cap_usd is configured: one trial can use the whole ceiling")

    # The running gateway's session, so that "this session" is what has happened since its start;
    # without a running gateway it is the session of the last request-log line (records.py).
    running_session = info.get("session") if running and info is not None else None
    log = log_summary(
        config.request_log_path,
        session=running_session if isinstance(running_session, str) else None,
    )
    out["log"] = log
    out["last_request_at"] = log["last_request_at"]
    out["not_ready_reasons"] = reasons
    out["warnings"] = warnings
    out["ready"] = not reasons
    return out
