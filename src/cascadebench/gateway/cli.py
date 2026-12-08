"""Command line: ``python -m cascadebench.gateway {serve,verify,status,recover,estimate}``.

None of these commands prints a credential.  ``serve`` prints the base URL and the *path* of the
token file.  Only ``serve`` and ``verify`` read the provider key (``verify`` reads it to prove it
is readable and then drops it); ``status``, ``recover`` and ``estimate`` never do.  Only ``serve``
and ``recover`` write to the ledger (``recover`` books reservations of dead sessions as spent).
No command contacts the provider except ``serve`` when requests arrive.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from cascadebench.budget import (
    BudgetError,
    Ledger,
    MoneyError,
    load_price_table,
    to_money,
)
from cascadebench.budget.money import exact_add
from cascadebench.budget.pricing import default_pricing_path
from cascadebench.gateway.admission import BudgetController
from cascadebench.gateway.config import GatewayConfig, load_config
from cascadebench.gateway.credentials import load_api_key
from cascadebench.gateway.errors import ConfigError, GatewayError, StartupError
from cascadebench.gateway.estimate import (
    attach_measurements,
    evaluate_plan,
    load_plan,
    measured_costs_from_results,
    reservations_from_gateway_log,
)
from cascadebench.gateway.server import (
    GatewayServer,
    StopSignals,
    acquire_instance_lock,
    gateway_is_running,
)
from cascadebench.gateway.status import collect_status

__all__ = ["build_parser", "main"]

#: The options that name something: a file, a directory, an experiment, an amount.  Given with an
#: empty value (typically an unset shell variable: ``--experiment "$EXPERIMENT"``) such an option
#: must never read as "not given", or the configuration's own value is silently used instead of
#: the one the operator meant.  ``--port`` is not here: 0 is a value.
_NAMING_OPTIONS: Final = (
    ("config", "--config"),
    ("ledger", "--ledger"),
    ("experiment", "--experiment"),
    ("token_file", "--token-file"),
    ("plan", "--plan"),
    ("pricing", "--pricing"),
    ("results_dir", "--results-dir"),
    ("gateway_log", "--gateway-log"),
    ("session_cap", "--session-cap"),
)


def _empty_option(args: argparse.Namespace) -> str | None:
    """The first option that was given an empty (or blank) value, or ``None``."""
    for name, flag in _NAMING_OPTIONS:
        value = getattr(args, name, None)
        if value is not None and not str(value).strip():
            return flag
    return None


def _config(args: argparse.Namespace) -> GatewayConfig:
    config = load_config(args.config)
    changes: dict[str, Any] = {}
    # ``is not None``, never truthiness: an option that was given is applied, whatever its value
    # (an empty one is refused by ``main`` before it gets here).
    if getattr(args, "ledger", None) is not None:
        changes["ledger"] = Path(args.ledger).expanduser().resolve()
    if getattr(args, "experiment", None) is not None:
        changes["experiment"] = args.experiment
    if getattr(args, "port", None) is not None:
        changes["port"] = args.port
    if getattr(args, "token_file", None) is not None:
        changes["token_file"] = Path(args.token_file).expanduser().resolve()
    return replace(config, **changes) if changes else config


def _prices(config: GatewayConfig):  # type: ignore[no-untyped-def]
    return load_price_table(
        config.pricing_path if config.pricing_path is not None else default_pricing_path()
    )


def _controller(config: GatewayConfig) -> BudgetController:
    return BudgetController(
        config=config,
        ledger=Ledger(config.ledger, lock_timeout_s=config.ledger_lock_timeout_s),
        prices=_prices(config),
    )


# ------------------------------------------------------------------------------- serve


def _serve(args: argparse.Namespace) -> int:
    """Run the gateway until SIGINT or SIGTERM, then stop gracefully and exit 0.

    A signal is a request to stop, never a way to die: the requests in flight are finished or
    booked at their worst case (docs/GATEWAY.md 5.4), the socket is closed, the single-instance
    lock released and ``gateway.json`` removed; then ``gateway: stopped`` is printed and the exit
    status is 0 (docs/GATEWAY.md 10.2).  Exit 2: the gateway refused to start.  Exit 1: the start
    was abandoned by a second signal.  A SIGKILL is not a stop: it leaves the reservations open
    for ``recover`` or the next start (section 5.7).
    """
    config = _config(args)
    server = GatewayServer(config)
    with StopSignals() as signals:
        try:
            server.prepare()
        except StartupError as exc:
            print(f"gateway: refusing to start: {exc}", file=sys.stderr)
            return 2
        except KeyboardInterrupt:  # a second signal during the start: prepare() cleaned up
            print("gateway: start abandoned (a second signal); nothing was served", file=sys.stderr)
            return 1
        if signals.requested:
            print(f"gateway: {', '.join(signals.names)} received during the start; serving nothing")
        else:
            print(
                f"gateway: experiment {config.experiment!r}, session {server.app.controller.session}"
            )
            if server.recovered:
                total = sum((unit.amount for unit in server.recovered), Decimal(0))
                print(
                    f"gateway: booked {len(server.recovered)} reservation(s) of a dead session as"
                    f" spent ({total} USD)"
                )
            for warning in server.inspected.warnings if server.inspected else ():
                print(f"gateway: warning: {warning}")
            print(f"gateway: listening on {server.base_url}")
            print(f"gateway: client token file {config.token_path} (mode 0600; select it by name)")
            print(f"gateway: request log {config.request_log_path}", flush=True)
        server.run_forever(signals)
    if signals.requested:
        print(
            f"gateway: {', '.join(signals.names)} received; the requests in flight were settled"
            " or booked at their worst case"
        )
    print("gateway: stopped")
    return 0


# ------------------------------------------------------------------------------ verify


def _verify(args: argparse.Namespace) -> int:
    results: list[tuple[str, str]] = []

    def record(level: str, text: str) -> None:
        results.append((level, text))

    try:
        config = _config(args)
    except GatewayError as exc:
        print(f"[FAIL] configuration: {exc}")
        return 1
    record("ok", f"configuration valid ({config.source})")
    record("ok", f"upstream {config.upstream_base_url}; serves only loopback {config.host}")
    try:
        load_api_key(file=config.api_key_file, env=config.api_key_env)
        source = config.api_key_file or f"${config.api_key_env}"
        record("ok", f"the provider key is readable from {source} (not shown)")
    except ConfigError as exc:
        record("fail", f"provider key: {exc}")
    try:
        prices = _prices(config)
        controller = BudgetController(
            config=config,
            ledger=Ledger(config.ledger, lock_timeout_s=config.ledger_lock_timeout_s),
            prices=prices,
        )
    except BudgetError as exc:
        print(f"[FAIL] price table: {exc}")
        return 1
    record("ok", f"price table dated {prices.as_of}; models {', '.join(config.models)} priced")
    try:
        report = controller.inspect()
    except StartupError as exc:
        record("fail", str(exc))
    else:
        snap = report.snapshot
        record(
            "ok",
            f"ledger verifies ({report.entries} entries, head {snap.ledger_head_seq}); "
            f"authorization of {config.experiment!r}: {snap.experiment_limit} USD",
        )
        record(
            "ok",
            f"ceiling {snap.ceiling} USD: spent {snap.spent}, reserved {snap.reserved}, "
            f"{snap.under_ceiling} USD left",
        )
        for warning in report.warnings:
            record("warn", warning)
        if config.per_session_cap_usd is not None:
            record("ok", f"per-session (per-trial) cost cap {config.per_session_cap_usd} USD")
    if gateway_is_running(config):
        record("warn", "a gateway is already running for this experiment")
    try:
        config.run_dir.mkdir(parents=True, exist_ok=True)
        probe = config.run_dir / ".write-test"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        record("ok", f"run directory {config.run_dir} is writable")
    except OSError as exc:
        record("fail", f"run directory {config.run_dir} is not writable ({type(exc).__name__})")
    failed = any(level == "fail" for level, _ in results)
    if args.json:
        print(
            json.dumps(
                {"ready": not failed, "checks": [{"level": a, "text": b} for a, b in results]}
            )
        )
    else:
        for level, text in results:
            print(f"[{level.upper():<4}] {text}")
        print("READY" if not failed else "NOT READY: the paid pilot must not run")
    return 1 if failed else 0


# ------------------------------------------------------------------------------ status


def _status(args: argparse.Namespace) -> int:
    config = _config(args)
    status = collect_status(config)
    ledger_ok = status["ledger"]["ok"]
    if args.json:
        print(json.dumps(status, indent=2))
        return 0 if ledger_ok else 1
    if not ledger_ok:
        problems = "; ".join(status["ledger"]["problems"])
        print(f"the ledger cannot be read: {problems}", file=sys.stderr)
        return 1
    running = status["running"]
    print(f"experiment {config.experiment!r}: gateway {'RUNNING' if running else 'not running'}")
    info = status["gateway"]
    if info:
        print(f"  pid {info.get('pid')}, session {info.get('session')}, port {info.get('port')}")
    print(
        f"  ceiling {status['ceiling_usd']} USD | spent {status['spent_usd']} | reserved "
        f"{status['reserved_usd']} | left under ceiling {status['available_under_ceiling_usd']}"
    )
    print(f"  authorization for this experiment: {status['authorization_usd']} USD")
    print(f"  ready: {'yes' if status['ready'] else 'NO'}")
    for reason in status["not_ready_reasons"]:
        print(f"    - {reason}")
    if status["halted"]:
        print(f"  HALTED at {status['halted_at']}: {status['halt_reason']}")
    cap = status["per_session_cap_usd"]
    if cap is not None:
        refused = status["sessions_refused_for_cap"]
        print(
            f"  per-session cap {cap} USD: {len(status['sessions'])} session(s) seen, "
            f"{len(refused)} stopped by their own cap"
        )
        for key in refused:
            row = status["sessions"][key]
            print(f"    session {key}: {row['committed_usd']} USD of {cap} (refused for cap)")
    for warning in status["warnings"]:
        print(f"  WARNING: {warning}")
    log = status["log"]
    print(
        f"  request log (all sessions of the experiment): {log['lines']} lines, outcomes "
        f"{log['outcomes']}, refusals {log['refusals']}, last request {status['last_request_at']}"
    )
    print(
        f"  this session ({log['session'] or 'none yet'}): {log['lines_this_session']} lines, "
        f"outcomes {log['outcomes_this_session']}, refusals {log['refusals_this_session']}"
    )
    return 0


# ----------------------------------------------------------------------------- recover


def _recover(args: argparse.Namespace) -> int:
    config = _config(args)
    controller = _controller(config)
    try:
        lock = acquire_instance_lock(config)
    except StartupError as exc:
        print(f"gateway: {exc}", file=sys.stderr)
        return 2
    try:
        recovered = controller.recover_dead_sessions()
    finally:
        lock.release()
    total = sum((unit.amount for unit in recovered), Decimal(0))
    print(f"booked {len(recovered)} open reservation(s) as spent: {total} USD")
    for unit in recovered:
        print(f"  {unit.unit}: {unit.amount} USD")
    return 0


# ---------------------------------------------------------------------------- estimate


def _estimate(args: argparse.Namespace) -> int:
    plan = load_plan(args.plan)
    if args.session_cap is not None:
        try:
            plan = replace(
                plan, per_session_cap_usd=to_money(args.session_cap, what="--session-cap")
            )
        except MoneyError as exc:
            raise ConfigError(str(exc)) from None
    prices = load_price_table(
        Path(args.pricing) if args.pricing is not None else default_pricing_path()
    )
    if args.ledger is not None:
        ledger = Ledger(Path(args.ledger))
        total = ledger.state().total
        plan = replace(plan, spent_usd=exact_add(total.spent, total.reserved))
    costs = (
        measured_costs_from_results(Path(args.results_dir))
        if args.results_dir is not None
        else None
    )
    reservations = (
        reservations_from_gateway_log(Path(args.gateway_log))
        if args.gateway_log is not None
        else None
    )
    if costs or reservations:
        plan = attach_measurements(plan, costs=costs, reservations=reservations)
    report = evaluate_plan(plan, prices)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(report.render())
    return 0 if report.can_respect_ceiling else 1


# ------------------------------------------------------------------------------ parser


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m cascadebench.gateway",
        description="Host-side spend-bounding gateway for paid model requests.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def common(command: argparse.ArgumentParser) -> None:
        command.add_argument("--config", required=True, help="gateway configuration (TOML)")
        command.add_argument("--ledger", help="override the ledger path of the configuration")
        command.add_argument("--experiment", help="override the experiment name")

    serve = commands.add_parser("serve", help="run the gateway (blocks until SIGINT/SIGTERM)")
    common(serve)
    serve.add_argument("--port", type=int, help="loopback port (default: configuration, 0 = any)")
    serve.add_argument("--token-file", help="where to write the per-run client token (mode 0600)")
    serve.set_defaults(handler=_serve)

    verify = commands.add_parser(
        "verify", help="preflight: can the gateway start safely? (no network)"
    )
    common(verify)
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(handler=_verify)

    status = commands.add_parser("status", help="budget, gateway liveness and request-log summary")
    common(status)
    status.add_argument("--json", action="store_true")
    status.set_defaults(handler=_status)

    recover = commands.add_parser(
        "recover", help="book reservations left open by a dead gateway session as spent"
    )
    common(recover)
    recover.set_defaults(handler=_recover)

    estimate = commands.add_parser(
        "estimate", help="price a pilot plan and say whether it fits the ceiling"
    )
    estimate.add_argument("--plan", required=True, help="the plan (TOML)")
    estimate.add_argument("--pricing", help="price table (default: configs/pricing.toml)")
    estimate.add_argument("--ledger", help="read the amount already spent or reserved from it")
    estimate.add_argument("--results-dir", help="runner run directory with measured trial costs")
    estimate.add_argument("--gateway-log", help="gateway request log with measured reservations")
    estimate.add_argument(
        "--session-cap",
        help="per-session (per-trial) cost cap in USD; overrides per_session_cap_usd of the plan",
    )
    estimate.add_argument("--json", action="store_true")
    estimate.set_defaults(handler=_estimate)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point.  Returns the process exit code."""
    args = build_parser().parse_args(argv)
    empty = _empty_option(args)
    if empty is not None:  # a usage error, like the ones argparse itself reports: status 2
        print(f"gateway: {empty} is empty; give it a value or leave it out", file=sys.stderr)
        return 2
    try:
        return int(args.handler(args))
    except (GatewayError, BudgetError) as exc:
        print(f"gateway: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
