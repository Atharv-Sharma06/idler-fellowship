"""The ``cb`` command line: one interface over the harness packages.

Every command loads the project settings through :mod:`cascadebench.config`,
so default directories and concurrency come from ``configs/default.toml``,
``configs/local.toml`` and ``CASCADEBENCH__SECTION__KEY`` variables, never from
constants here.  Exit codes are listed in :mod:`cascadebench.cli._common`
and in ``docs/CLI.md``.
"""

from __future__ import annotations

import json
import os
import time
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated, Any

import click
import typer
from typer.core import TyperCommand

from cascadebench.cli import budget as budget_cli
from cascadebench.cli._common import (
    AGENT_WARNING,
    EXIT_DISK_LOW,
    EXIT_FAILED,
    EXIT_INCOMPLETE,
    EXIT_OK,
    EXIT_USAGE,
    CliError,
    Refused,
    confirm_typed,
    echo,
    handle_errors,
    input_path,
    load_cli_settings,
    load_experiment,
    output_path,
    rename_experiment,
    stdin_is_tty,
    warn,
)

__all__ = ["app", "validation_exit_code"]

app = typer.Typer(
    name="cb",
    help=(
        "CascadeBench: generate, validate, run and analyse agentic benchmark tasks on this"
        " workstation. Every command is free unless it says otherwise; paid runs need a budget"
        " authorization recorded by the budget owner. Exit codes: 0 ok, 1 failed, 2 usage"
        " (cb validate: incomplete), 3 refused by a safety rail, 4 run incomplete."
    ),
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
app.add_typer(budget_cli.app, name="budget")

_PASSTHROUGH: dict[str, Any] = {"allow_extra_args": True, "ignore_unknown_options": True}


# --------------------------------------------------------------------------- pass-through helpers


def _call_main(main: Callable[[Sequence[str]], int], argv: Sequence[str]) -> int:
    """Run an argparse ``main(argv)`` and return its exit status (``--help`` included)."""
    try:
        code: Any = main(list(argv))
    except SystemExit as exc:
        code = exc.code
    if code is None:
        return EXIT_OK
    if isinstance(code, int):
        return code
    warn(str(code))
    return EXIT_FAILED


def _passthrough(
    target: typer.Typer,
    name: str,
    module: str,
    loader: Callable[[], Callable[..., int]],
    prefix: Sequence[str],
    summary: str,
) -> None:
    """Register ``name`` on ``target`` as a pass-through to ``module``'s argparse ``main``."""
    shown = " ".join(["python -m", module, *prefix])
    help_text = f"{summary} Takes every option of `{shown}`; --help shows them."

    @target.command(name=name, help=help_text, context_settings=_PASSTHROUGH, add_help_option=False)
    def command(ctx: typer.Context) -> None:
        raise typer.Exit(_call_main(loader(), [*prefix, *ctx.args]))


def _hardware_main() -> Callable[..., int]:
    from cascadebench.hardware import main

    return main


def _generate_main() -> Callable[..., int]:
    from cascadebench.generate.__main__ import main

    return main


def _profiling_main() -> Callable[..., int]:
    from cascadebench.profiling.cli import main

    return main


def _gateway_main() -> Callable[..., int]:
    from cascadebench.gateway.cli import main

    return main


_passthrough(
    app,
    "diagnose",
    "cascadebench.hardware",
    _hardware_main,
    (),
    "Hardware and software report (exit 1 when an expectation fails).",
)

generate_app = typer.Typer(
    help="Task generation (cascadebench.generate): families, generate, verify, crosscheck,"
    " mark-used, public, mtimes. Each subcommand passes its options through; use"
    " `cb generate SUBCOMMAND --help`.",
    no_args_is_help=True,
    rich_markup_mode=None,
)
for _name, _summary in (
    ("families", "List the known task families."),
    ("generate", "Generate instances of a family into an output root."),
    ("verify", "Regenerate and check every instance of a manifest."),
    ("crosscheck", "Check byte-identical output across Python interpreters."),
    ("mark-used", "Mark an instance as used (it can then never change)."),
    ("public", "Write the publishable view of a manifest."),
    ("mtimes", "Re-apply content-derived modification times to a directory."),
):
    _passthrough(generate_app, _name, "cascadebench.generate", _generate_main, (_name,), _summary)
app.add_typer(generate_app, name="generate")

profile_app = typer.Typer(
    help="Concurrency profiling (cascadebench.profiling): sweep, recommend, rate-limit, sample,"
    " tasks. Each subcommand passes its options through; use `cb profile SUBCOMMAND --help`."
    " scripts/profile_concurrency.sh remains the recommended wrapper for the full sweep.",
    no_args_is_help=True,
    rich_markup_mode=None,
)
for _name, _summary in (
    ("sweep", "Run or resume a concurrency sweep (oracle/nop only; free)."),
    ("recommend", "Recompute a finished sweep's recommendation with other criteria."),
    ("rate-limit", "Concurrency allowed by provider rate limits (pure arithmetic)."),
    ("sample", "Record resource samples for a while (no Harbor)."),
    ("tasks", "Generate or check the synthetic profiling tasks."),
):
    _passthrough(profile_app, _name, "cascadebench.profiling", _profiling_main, (_name,), _summary)
app.add_typer(profile_app, name="profile")

gateway_app = typer.Typer(
    help="The spend-bounding gateway (cascadebench.gateway, docs/GATEWAY.md): serve, verify,"
    " status, recover, estimate. Each subcommand passes its options through unchanged; use"
    " `cb gateway SUBCOMMAND --help`. Only `serve` and `verify` read the provider key, only `serve`"
    " contacts the provider, and none of them records a grant or an authorization.",
    no_args_is_help=True,
    rich_markup_mode=None,
)
for _name, _summary in (
    ("serve", "Run the gateway for a paid Terminus-2 pilot (blocks until stopped)."),
    ("verify", "Preflight: can the gateway start safely? (no network)"),
    ("status", "Budget, gateway liveness and request-log summary (read-only)."),
    ("recover", "Book the reservations a dead gateway session left open as spent."),
    ("estimate", "Price a pilot plan and say whether it fits the ceiling (read-only)."),
):
    _passthrough(gateway_app, _name, "cascadebench.gateway", _gateway_main, (_name,), _summary)
app.add_typer(gateway_app, name="gateway")


# --------------------------------------------------------------------------- doctor


@app.command()
@handle_errors
def doctor(
    json_out: Annotated[bool, typer.Option("--json", help="Print the checks as JSON.")] = False,
    leftovers: Annotated[
        bool,
        typer.Option(
            "--leftovers/--no-leftovers",
            help="Look for orphaned Compose projects and stale Harbor temp dirs.",
        ),
    ] = True,
    min_free_repo_gib: Annotated[
        float, typer.Option(help="Fail below this much free space on the repository filesystem.")
    ] = 5.0,
    min_free_tmp_gib: Annotated[
        float, typer.Option(help="Fail below this much free space in /tmp.")
    ] = 1.0,
) -> None:
    """Quick health check: Docker, the pinned Harbor, the shell environment, free space,
    leftovers, and credentials visible in this shell (names only). Exit 1 on a hard problem."""
    from dataclasses import asdict

    from cascadebench.cli.doctor import run_checks

    settings = load_cli_settings()
    checks = run_checks(
        settings,
        check_leftovers=leftovers,
        min_free_repo_gib=min_free_repo_gib,
        min_free_tmp_gib=min_free_tmp_gib,
    )
    failed = [c for c in checks if c.status == "fail"]
    if json_out:
        echo(json.dumps({"ok": not failed, "checks": [asdict(c) for c in checks]}, indent=2))
    else:
        for check in checks:
            echo(f"{check.status.upper():5} {check.name:24} {check.message}")
        warned = sum(1 for c in checks if c.status == "warn")
        echo(f"\n{len(failed)} fail, {warned} warn, {len(checks) - len(failed) - warned} ok")
    if failed:
        raise typer.Exit(EXIT_FAILED)


# --------------------------------------------------------------------------- validate


#: ``cb validate`` exits 64 on a usage error, like ``python -m cascadebench.validation``,
#: because 2 means "incomplete" there.
VALIDATE_EXIT_USAGE = 64


def _usage_error_types() -> tuple[type[Exception], ...]:
    # Typer 0.2x ships its own copy of click (typer._click); older versions use click itself.
    types: list[type[Exception]] = [click.UsageError]
    try:
        from typer._click.exceptions import UsageError as VendoredUsageError
    except ImportError:
        pass
    else:
        types.append(VendoredUsageError)
    return tuple(types)


_USAGE_ERRORS = _usage_error_types()


class _ValidateCommand(TyperCommand):
    """Usage errors of ``cb validate`` exit 64 instead of 2 (2 means incomplete there)."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        try:
            return super().parse_args(ctx, args)
        except _USAGE_ERRORS as exc:
            exc.exit_code = VALIDATE_EXIT_USAGE  # type: ignore[attr-defined]
            raise


def validation_exit_code(verdict: dict[str, Any], *, require_accepted: bool = False) -> int:
    """0 = every gate the framework can evaluate passed; 1 = a gate failed; 2 = incomplete.

    The same policy as ``python -m cascadebench.validation``
    (``cascadebench.validation.report.exit_status``), derived from the
    verdict.  Incomplete: an automatic gate was skipped or did not run
    (``skipped``, including gates that produced no evidence), a gate of the
    level was not evaluated (``not_evaluated``, e.g. a ``--gate`` selection),
    the verdict says ``incomplete``, or the verdict is unknown.  PAID, HUMAN and
    not-implemented gates are outstanding by design: ``pass-auto0`` gives 0,
    unless ``require_accepted``, which makes it 2.
    """
    if verdict.get("verdict") == "fail" or verdict.get("failed"):
        return 1
    if (
        verdict.get("verdict") == "incomplete"
        or verdict.get("skipped")
        or verdict.get("not_evaluated")
    ):
        return 2
    if verdict.get("verdict") == "accepted":
        return 0
    if verdict.get("verdict") == "pass-auto0":
        return 2 if require_accepted else 0
    return 2


def _print_validation(report: Any, *, verbose: bool, require_accepted: bool) -> int:
    verdict = report.verdict()
    code = validation_exit_code(verdict, require_accepted=require_accepted)
    echo(
        f"== {report.kind}: {report.subject.get('title')}  verdict: {verdict['verdict']}  (exit {code})"
    )
    for outcome in report.outcomes:
        status = outcome.result.status.value
        if not verbose and status in ("pass", "not_applicable"):
            continue
        cached = " (cached)" if outcome.cached else ""
        echo(
            f"  {outcome.gate.id:5} {status:15} {outcome.gate.title[:44]:44}"
            f" {outcome.result.message[:110]}{cached}"
        )
    counts: dict[str, int] = {}
    for outcome in report.outcomes:
        counts[outcome.result.status.value] = counts.get(outcome.result.status.value, 0) + 1
    cached = sum(1 for o in report.outcomes if o.cached)
    echo(
        "  counts: "
        + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
        + f"; cached {cached}"
    )
    outstanding = verdict.get("outstanding", {})
    if any(outstanding.values()):
        echo(
            "  outstanding by design: "
            + "; ".join(f"{k} {', '.join(v)}" for k, v in outstanding.items() if v)
        )
    if verdict.get("not_evaluated"):
        echo(f"  not evaluated: {', '.join(verdict['not_evaluated'])}")
    return code


@app.command(cls=_ValidateCommand)
@handle_errors
def validate(
    task_dirs: Annotated[
        list[Path], typer.Argument(metavar="TASK_DIR...", help="Task directories to validate.")
    ],
    docker: Annotated[
        bool,
        typer.Option(
            "--docker/--no-docker",
            help="Run the Docker gates (oracle and nop agents only, free). --no-docker runs the"
            " static gates only.",
        ),
    ] = True,
    static_only: Annotated[
        bool, typer.Option("--static-only", help="Same as --no-docker.")
    ] = False,
    repeats: Annotated[
        int | None, typer.Option(min=1, help="R: oracle and nop trials per task (default 3).")
    ] = None,
    gate: Annotated[
        list[str] | None, typer.Option("--gate", help="Evaluate only this gate (repeatable).")
    ] = None,
    report_dir: Annotated[
        Path | None, typer.Option(help="Write <stem>.json and <stem>.md reports here.")
    ] = None,
    report_stem: Annotated[
        str | None, typer.Option(help="Report file stem (default: the task directory name).")
    ] = None,
    benchmark: Annotated[
        bool, typer.Option("--benchmark", help="Also evaluate the benchmark gates over the tasks.")
    ] = False,
    card: Annotated[
        Path | None,
        typer.Option(
            help="Benchmark card that gates B06 to B09 compare with the repository "
            "(default: configs/benchmark/cascadebench.toml)."
        ),
    ] = None,
    secrets: Annotated[
        Path | None,
        typer.Option(
            help="The generation framework's secret store (*.key): B06 then recomputes the "
            "held-out commitment and searches for the secret master seed. Never recorded."
        ),
    ] = None,
    concurrency: Annotated[
        int | None,
        typer.Option(min=1, help="Docker trials at once (default: settings concurrency.trials)."),
    ] = None,
    job_prefix: Annotated[str | None, typer.Option(help="Prefix of Harbor job names.")] = None,
    no_cache: Annotated[
        bool, typer.Option("--no-cache", help="Neither read nor write the cache.")
    ] = False,
    cache_dir: Annotated[
        Path | None, typer.Option(help="Gate cache (default: <settings cache>/validation).")
    ] = None,
    work_dir: Annotated[
        Path | None,
        typer.Option(help="Harbor jobs, snapshots, TMPDIR (default: .scratch/validation)."),
    ] = None,
    controls_dir: Annotated[
        Path | None, typer.Option(help="Negative controls root (default: controls/).")
    ] = None,
    settings_file: Annotated[
        Path | None, typer.Option(help="TOML file of validation settings.")
    ] = None,
    set_: Annotated[
        list[str] | None,
        typer.Option("--set", help="KEY=VALUE validation setting, JSON value (repeatable)."),
    ] = None,
    require_accepted: Annotated[
        bool,
        typer.Option(
            "--require-accepted",
            help="Exit 0 only for the verdict accepted (nothing outstanding); pass-auto0 gives 2.",
        ),
    ] = False,
    verbose: Annotated[
        bool, typer.Option("-v", "--verbose", help="List passing gates too.")
    ] = False,
) -> None:
    """Run the acceptance gates on task directories. Exit 0 when every gate the framework can
    evaluate passed (PAID/HUMAN gates stay outstanding), 1 when a gate failed, 2 when the
    result is incomplete (a gate skipped, not run or not evaluated), 64 on a usage error."""
    from pydantic import ValidationError

    from cascadebench.validation import ValidationSettings, Validator

    settings = load_cli_settings()
    root = settings.root
    data: dict[str, Any] = {}
    if settings_file is not None:
        try:
            data.update(
                tomllib.loads(input_path(settings_file, settings).read_text(encoding="utf-8"))
            )
        except tomllib.TOMLDecodeError as exc:
            raise CliError(f"{settings_file}: not TOML: {exc}", VALIDATE_EXIT_USAGE) from exc
    for assignment in set_ or []:
        key, sep, value = assignment.partition("=")
        if not sep:
            raise CliError(f"--set expects KEY=VALUE, got {assignment!r}", VALIDATE_EXIT_USAGE)
        try:
            data[key.strip()] = json.loads(value)
        except ValueError:
            data[key.strip()] = value
    if repeats is not None:
        data["repeats"] = repeats
    data["n_concurrent"] = concurrency if concurrency is not None else settings.concurrency.trials
    if job_prefix is not None:
        data["job_prefix"] = job_prefix
    try:
        vsettings = ValidationSettings.model_validate(data)
    except ValidationError as exc:
        raise CliError(f"invalid validation settings: {exc}", VALIDATE_EXIT_USAGE) from exc
    from cascadebench.validation import REGISTRY, Level

    level = Level.BENCHMARK if benchmark else Level.TASK
    for gate_id in gate or []:
        if gate_id not in REGISTRY:
            raise CliError(f"unknown gate id {gate_id!r}", VALIDATE_EXIT_USAGE)
        if REGISTRY.get(gate_id).level is not level:
            raise CliError(f"--gate {gate_id} is not a {level.value} gate", VALIDATE_EXIT_USAGE)
    paths = [input_path(p, settings) for p in task_dirs]
    validator = Validator(
        vsettings,
        root=root,
        work_dir=output_path(work_dir) if work_dir else root / ".scratch" / "validation",
        cache_dir=None
        if no_cache
        else (output_path(cache_dir) if cache_dir else settings.paths.cache / "validation"),
        controls_dir=input_path(controls_dir, settings) if controls_dir else root / "controls",
        docker=docker and not static_only,
        log=warn,
        card=input_path(card, settings) if card else None,
        secrets=input_path(secrets, settings) if secrets else None,
    )
    codes: list[int] = []
    task_reports = []
    for path in paths:
        # With --benchmark, --gate selects benchmark gates and every task gate runs.
        report = validator.validate_task(path, None if benchmark else (gate or None))
        task_reports.append(report)
        codes.append(_print_validation(report, verbose=verbose, require_accepted=require_accepted))
        if report_dir is not None:
            stem = report_stem if report_stem and len(paths) == 1 else path.name
            json_path, md_path = report.write(output_path(report_dir), stem)
            echo(f"  wrote {md_path} and {json_path}")
    if benchmark:
        report = validator.validate_benchmark(paths, gate or None, task_reports)
        codes.append(_print_validation(report, verbose=verbose, require_accepted=require_accepted))
        if report_dir is not None:
            json_path, md_path = report.write(output_path(report_dir), report_stem or "benchmark")
            echo(f"  wrote {md_path} and {json_path}")
    code = 1 if 1 in codes else (2 if 2 in codes else 0)
    raise typer.Exit(code)


# --------------------------------------------------------------------------- run / resume


def _say(line: str) -> None:
    echo(f"[{time.strftime('%H:%M:%S')}] {line}")


def _docker_reachable() -> str | None:
    """None if Docker answers, else why not."""
    from cascadebench.cli.doctor import _run

    code, out, err = _run(["docker", "info", "--format", "{{.ServerVersion}}"], 20.0)
    if code == 0 and out.strip():
        return None
    return (err or out).strip()[-300:] or f"docker info exited {code}"


def _ledger(path: Path | None) -> Any:
    if path is None:
        return None
    from cascadebench.budget import Ledger

    return Ledger(output_path(path))


def _paid_rails(
    spec: Any,
    *,
    settings: Any,
    run_dir: Path | None,
    concurrency: int | None,
    ledger: Any,
    yes_i_am_the_user: bool,
) -> None:
    """Refuse a paid run unless a ledger with a passing gate and a typed confirmation exist."""
    from cascadebench import runner

    paid = [c.id for c in spec.conditions if c.paid]
    if ledger is None:
        raise Refused(
            f"experiment {spec.name!r} has paid condition(s) {', '.join(paid)}: give --ledger PATH."
            " The runner refuses every paid batch unless the budget owner has recorded an"
            " authorization for this experiment on that ledger. Nothing was launched."
        )
    planned = runner.plan(
        spec, settings=settings, run_dir=run_dir, concurrency=concurrency, ledger=ledger
    )
    echo(planned.render())
    if planned.gateway_problems:
        raise Refused(
            "gateway setup: "
            + "; ".join(planned.gateway_problems)
            + ". Nothing was launched or written."
        )
    if not planned.gate.startswith("would pass"):
        raise Refused(f"budget gate: {planned.gate}. Nothing was launched or written.")
    # The wording depends on the route (only a `direct` condition reserves its upper estimate; the
    # runner reserves nothing on the gateway route); what must be typed does not.
    echo(f"\n{planned.paid_notice()}")
    confirm_typed(spec.name, what="the experiment name", yes_i_am_the_user=yes_i_am_the_user)


def _report_run(report: Any) -> int:
    for batch in report.batches:
        statuses = ", ".join(f"{k} {v}" for k, v in sorted(batch.statuses.items())) or "none"
        extra = " (recovered)" if batch.recovered else ""
        orphans = f"; orphans removed {len(batch.orphans_removed)}" if batch.orphans_removed else ""
        echo(
            f"  batch {batch.job_name}{extra}: {batch.n_units} unit(s); {statuses};"
            f" completed {batch.completed}, retried {batch.retried}{orphans}"
        )
    states = ", ".join(f"{k} {v}" for k, v in sorted(report.states.items()))
    echo(f"run directory {report.run_dir}")
    echo(f"units: {states}")
    if report.complete:
        echo("complete: every unit has its accepted result")
        echo(f"next: cb analyze {report.run_dir} --pair A:B")
        return EXIT_OK
    if report.disk_stop:
        # Its own exit code: a person must free space before `cb resume` can do anything.
        echo(
            f"STOPPED, DISK SPACE LOW ({report.stop_reason}); continue with: cb resume {report.run_dir}"
        )
        return EXIT_DISK_LOW
    echo(
        f"INCOMPLETE ({report.stop_reason or 'not finished'}); continue with: cb resume {report.run_dir}"
    )
    return EXIT_INCOMPLETE


def _run_errors(func: Callable[[], Any]) -> Any:
    from cascadebench.budget import BudgetError, SpendNotAuthorized
    from cascadebench.harbor import EnvFileError
    from cascadebench.runner import (
        GatewaySetupError,
        InstanceMarkError,
        RoutePreflightError,
        RunLockedError,
        RunnerError,
        SnapshotError,
        SpecError,
        TaskSetError,
    )

    try:
        return func()
    except SpendNotAuthorized as exc:
        raise Refused(f"budget gate: {exc}") from exc
    except InstanceMarkError as exc:
        raise Refused(f"used-markers: {exc}") from exc
    except GatewaySetupError as exc:
        raise Refused(f"gateway setup: {exc}") from exc
    except RunLockedError as exc:
        raise CliError(f"{exc}; see `cb status` and `cb stop`") from exc
    except RoutePreflightError as exc:
        raise CliError(f"{exc}. Nothing was launched.") from exc
    except (RunnerError, SnapshotError, TaskSetError, SpecError, EnvFileError, BudgetError) as exc:
        raise CliError(f"{type(exc).__name__}: {exc}") from exc


_LEDGER_HELP = "Budget ledger file; required for paid conditions (never needed for free ones)."
_YES_HELP = "Allow the typed confirmation of a PAID run from a non-terminal stdin. " + AGENT_WARNING


@app.command()
@handle_errors
def run(
    spec_file: Annotated[Path, typer.Argument(metavar="SPEC.toml", help="Experiment spec (TOML).")],
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run", help="Print the plan, Harbor commands and cost; launch and write nothing."
        ),
    ] = False,
    concurrency: Annotated[
        int | None,
        typer.Option(
            min=1,
            help="Harbor -n for this invocation (default: spec, else settings concurrency.trials).",
        ),
    ] = None,
    run_dir: Annotated[
        Path | None,
        typer.Option(help="Run directory (default: <settings jobs>/<experiment name>)."),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(help="Override the experiment name (job-name prefix and ledger experiment)."),
    ] = None,
    ledger: Annotated[Path | None, typer.Option(help=_LEDGER_HELP)] = None,
    max_batches: Annotated[
        int | None, typer.Option(min=1, help="Launch at most this many batches, then stop.")
    ] = None,
    yes_i_am_the_user: Annotated[bool, typer.Option("--yes-i-am-the-user", help=_YES_HELP)] = False,
) -> None:
    """Run an experiment (or continue it in the same run directory). Ctrl-C or `cb stop` stops
    gracefully; `cb resume` continues. Exit 0 complete, 4 stopped early, 5 stopped for low disk
    space, 3 refused."""
    from cascadebench import runner

    settings = load_cli_settings()
    spec = load_experiment(input_path(spec_file, settings))
    if name is not None:
        spec = rename_experiment(spec, name)
    directory = output_path(run_dir) if run_dir is not None else None
    ledger_obj = _ledger(ledger)
    if dry_run:
        report = _run_errors(
            lambda: runner.run(
                spec,
                run_dir=directory,
                settings=settings,
                concurrency=concurrency,
                dry_run=True,
                ledger=ledger_obj,
                echo=echo,
            )
        )
        echo(
            f"\ndry run: nothing was launched or written (run directory would be {report.run_dir})"
        )
        raise typer.Exit(EXIT_OK)
    if spec.paid:
        _run_errors(
            lambda: _paid_rails(
                spec,
                settings=settings,
                run_dir=directory,
                concurrency=concurrency,
                ledger=ledger_obj,
                yes_i_am_the_user=yes_i_am_the_user,
            )
        )
    problem = _docker_reachable()
    if problem is not None:
        raise CliError(
            f"Docker is not reachable ({problem}); start Docker Desktop. Nothing was launched."
        )
    report = _run_errors(
        lambda: runner.run(
            spec,
            run_dir=directory,
            settings=settings,
            concurrency=concurrency,
            ledger=ledger_obj,
            max_batches=max_batches,
            install_signal_handlers=True,
            echo=_say,
        )
    )
    raise typer.Exit(_report_run(report))


def _run_dir(path: Path, settings: Any) -> Path:
    directory = input_path(path, settings)
    if not (directory / "spec.json").is_file():
        raise CliError(f"{directory} is not a run directory (no spec.json)")
    return directory


@app.command()
@handle_errors
def resume(
    run_dir: Annotated[Path, typer.Argument(help="Run directory to continue.")],
    concurrency: Annotated[
        int | None,
        typer.Option(
            min=1,
            help="Harbor -n for this invocation (default: spec, else settings concurrency.trials).",
        ),
    ] = None,
    ledger: Annotated[Path | None, typer.Option(help=_LEDGER_HELP)] = None,
    max_batches: Annotated[
        int | None, typer.Option(min=1, help="Launch at most this many batches, then stop.")
    ] = None,
    yes_i_am_the_user: Annotated[bool, typer.Option("--yes-i-am-the-user", help=_YES_HELP)] = False,
) -> None:
    """Continue a run directory with its frozen spec: recover open batches (orphan sweep,
    reconciliation), then run every unit still without an accepted result."""
    from cascadebench import runner
    from cascadebench.runner.layout import read_json

    settings = load_cli_settings()
    directory = _run_dir(run_dir, settings)
    spec = runner.ExperimentSpec.model_validate(read_json(directory / "spec.json"))
    ledger_obj = _ledger(ledger)
    if spec.paid:
        _run_errors(
            lambda: _paid_rails(
                spec,
                settings=settings,
                run_dir=directory,
                concurrency=concurrency,
                ledger=ledger_obj,
                yes_i_am_the_user=yes_i_am_the_user,
            )
        )
    problem = _docker_reachable()
    if problem is not None:
        raise CliError(
            f"Docker is not reachable ({problem}); start Docker Desktop. Nothing was launched."
        )
    report = _run_errors(
        lambda: runner.resume(
            directory,
            settings=settings,
            concurrency=concurrency,
            ledger=ledger_obj,
            max_batches=max_batches,
            install_signal_handlers=True,
            echo=_say,
        )
    )
    raise typer.Exit(_report_run(report))


@app.command()
@handle_errors
def status(
    run_dir: Annotated[Path, typer.Argument(help="Run directory.")],
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Read-only summary of a run directory (no lock taken): journal states, accepted
    statuses, per-condition means over valid rewards, batches, and whether a runner is live."""
    from dataclasses import asdict

    from cascadebench import runner
    from cascadebench.cli.runs import find_runner, format_status

    settings = load_cli_settings()
    directory = _run_dir(run_dir, settings)
    current = runner.status(directory)
    live = find_runner(directory)
    if json_out:
        data = asdict(current)
        data["runner"] = asdict(live)
        echo(json.dumps(data, indent=2, default=str))
    else:
        echo(format_status(current, live))


@app.command()
@handle_errors
def stop(
    run_dir: Annotated[Path, typer.Argument(help="Run directory whose runner should stop.")],
    wait: Annotated[
        bool, typer.Option("--wait/--no-wait", help="Wait until the runner has exited.")
    ] = True,
    timeout: Annotated[
        float, typer.Option(min=1, help="Seconds to wait (Harbor's teardown can take minutes).")
    ] = 600.0,
) -> None:
    """Stop a running `cb run`/`cb resume` gracefully. Writes the runner's stop request
    (cascadebench.runner.request_stop); the runner notices it within seconds, gives the
    running batch one SIGINT, Harbor tears its containers down, the batch is reconciled and
    no further batch starts. Continue later with `cb resume`. No signal is sent from here, so
    a stop can never become a second Ctrl-C during Harbor's teardown."""
    from cascadebench.cli.runs import find_runner
    from cascadebench.runner import request_stop

    settings = load_cli_settings()
    directory = _run_dir(run_dir, settings)
    found = find_runner(directory)
    if not found.running or found.pid is None:
        echo(f"no runner is working on {directory} ({found.how}); nothing to stop")
        raise typer.Exit(EXIT_OK)
    request_stop(directory, reason="cb stop")
    echo(f"stop requested for runner pid {found.pid}")
    if not wait:
        raise typer.Exit(EXIT_OK)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not find_runner(directory).running:
            echo("runner exited; continue with: cb resume " + str(directory))
            raise typer.Exit(EXIT_OK)
        time.sleep(1.0)
    raise CliError(
        f"runner pid {found.pid} still running after {timeout:g} s; Harbor's teardown may still be"
        " in progress. Check `cb status`; do not send a second signal to Harbor."
    )


# --------------------------------------------------------------------------- analyze


@app.command()
@handle_errors
def analyze(
    run_dir: Annotated[Path, typer.Argument(help="Run directory (reads results.jsonl).")],
    pair: Annotated[
        list[str] | None,
        typer.Option(
            "--pair", help="Paired comparison FIRST:SECOND (repeatable; the adjusted family)."
        ),
    ] = None,
    invalid_policy: Annotated[
        str | None,
        typer.Option(
            help="exclude or count_as_zero for unusable trials; required when there are any"
            " (unless the sensitivity report is on, which then uses exclude as the primary)."
        ),
    ] = None,
    unpaired: Annotated[
        str, typer.Option(help="error or drop tasks missing from one condition.")
    ] = "error",
    adjustment: Annotated[
        str, typer.Option(help="holm, bh or by (p-value adjustment over the pairs).")
    ] = "holm",
    confidence: Annotated[
        float | None,
        typer.Option(
            min=0.5,
            max=0.9999,
            help="Interval confidence level (default 0.95; with --prereg, the preregistration's).",
        ),
    ] = None,
    seed: Annotated[
        int | None,
        typer.Option(
            help="Override the seed (default: derived from the run's spec hash; recorded)."
        ),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option(help="Write the JSON report here (default: <run_dir>/analysis.json)."),
    ] = None,
    allow_incomplete: Annotated[
        bool, typer.Option("--allow-incomplete", help="Analyse a run that is not complete.")
    ] = False,
    sensitivity: Annotated[
        bool | None,
        typer.Option(
            "--sensitivity/--no-sensitivity",
            help="Also analyse the same data with unresolved infrastructure failures counted as"
            " failures, side by side with the primary analysis (unusable trials left out). On by"
            " default whenever a unit ended as unresolved-infra.",
        ),
    ] = None,
    allow_mixed_model_kinds: Annotated[
        bool,
        typer.Option(
            "--allow-mixed-model-kinds",
            help="Allow a pair that compares a local-model condition with an API condition (they"
            " are different experimental conditions and are otherwise kept apart).",
        ),
    ] = False,
    prereg_file: Annotated[
        Path | None,
        typer.Option(
            "--prereg",
            help="Preregistration file (TOML, strict schema, see configs/prereg/pilot-v1.toml):"
            " its numbers replace the defaults of the pair-level analysis, its SHA-256 is printed"
            " and the claim rules of docs/METRICS.md section 11.5 are evaluated. Without it the"
            " report says it is exploratory and prints no claim check.",
        ),
    ] = None,
    min_valid_attempts: Annotated[
        int | None,
        typer.Option(
            "--min-valid-attempts",
            min=1,
            help="A (pair, arm) cell is analysable with at least this many valid attempts"
            " (default 2; with --prereg, the preregistration's number).",
        ),
    ] = None,
    tier: Annotated[
        str | None,
        typer.Option(
            "--tier",
            help="Analyse only the tasks of this tier (the task metadata `tier`, for example T1):"
            " every figure, interval, infrastructure count and claim check is then that tier's."
            " Use it when the preregistered claims are per tier. The subset is recorded in the"
            " report (`subset`).",
        ),
    ] = None,
) -> None:
    """Analyse a run with cascadebench.stats.evaluation_report: per-condition means with
    task-clustered intervals and paired comparisons, using a seeded numpy Generator. Results
    are grouped by model kind (local and API are never compared in one pair unless asked), and
    unresolved infrastructure failures get their own table and a sensitivity analysis. When the
    tasks carry matched pairs (or with --prereg) it also prints the pair-level report: results
    per arm, the 2 x 2 pair profile, the failure classes and, with a preregistration, the
    claim checks."""
    import numpy as np

    from cascadebench import runner
    from cascadebench.cli.metrics import aggregate_science
    from cascadebench.cli.pairreport import build_pair_report
    from cascadebench.cli.pairs import is_clean_arm
    from cascadebench.cli.runs import (
        ANALYSIS_FORMAT,
        SEED_NAMESPACE,
        analysis_seed,
        journal_stops,
        parse_pairs,
        plan_unit_list,
        planned_units,
        read_results,
        render_analysis,
        task_tiers,
        utc_now_text,
    )
    from cascadebench.cli.sensitivity import (
        ModelKindError,
        group_by_model_kind,
        infrastructure_summary,
        sensitivity_report,
    )
    from cascadebench.harbor import harbor_version
    from cascadebench.runner.layout import read_json
    from cascadebench.stats import evaluation_report

    settings = load_cli_settings()
    directory = _run_dir(run_dir, settings)
    if invalid_policy not in (None, "exclude", "count_as_zero"):
        raise CliError("--invalid-policy must be exclude or count_as_zero", EXIT_USAGE)
    if unpaired not in ("error", "drop"):
        raise CliError("--unpaired must be error or drop", EXIT_USAGE)
    if adjustment not in ("holm", "bh", "by"):
        raise CliError("--adjustment must be holm, bh or by", EXIT_USAGE)
    pairs = parse_pairs(pair or [])
    prereg = None
    if prereg_file is not None:
        import dataclasses

        from cascadebench.cli.prereg import PreregError, load_prereg

        try:
            prereg = load_prereg(input_path(prereg_file, settings))
        except PreregError as exc:
            raise CliError(str(exc), EXIT_USAGE) from exc
        prereg = dataclasses.replace(prereg, source=str(prereg_file))
        # The preregistration's numbers are the numbers of the whole analysis: a different value
        # given on the command line is a conflict, never a silent override either way.
        for flag, given, frozen in (
            ("--confidence", confidence, prereg.confidence),
            ("--invalid-policy", invalid_policy, prereg.primary_invalid_policy),
            ("--min-valid-attempts", min_valid_attempts, prereg.min_valid_attempts),
        ):
            if given is not None and given != frozen:
                raise CliError(
                    f"{flag} {given} contradicts the preregistration ({frozen}); change neither"
                    " the file after the freeze nor the flag, or drop the flag",
                    EXIT_USAGE,
                )
        confidence = prereg.confidence
        invalid_policy = prereg.primary_invalid_policy
    if confidence is None:
        confidence = 0.95
    spec = runner.ExperimentSpec.model_validate(read_json(directory / "spec.json"))
    current = runner.status(directory)
    if not current.complete and not allow_incomplete:
        raise CliError(
            f"the run is not complete ({dict(current.states)}); finish it with `cb resume` or pass"
            " --allow-incomplete (missing attempts are then reported as absent)"
        )
    records, digest = read_results(directory)
    if not records:
        raise CliError(f"{directory / 'results.jsonl'} holds no results yet")
    units = plan_unit_list(directory)
    planned = planned_units(directory)
    stops = journal_stops(directory)
    subset: dict[str, Any] | None = None
    if tier is not None:
        tiers = task_tiers([str(t) for t in spec.tasks], records)
        seen = {str(r.get("task_id")) for r in records} | {
            str(u.get("task_id")) for u in units or ()
        }
        in_run = sorted({tiers[task] for task in seen if task in tiers})
        keep = {task for task, value in tiers.items() if value == tier}
        unknown = sorted(seen - set(tiers))
        if unknown:
            raise CliError(
                f"--tier {tier}: {len(unknown)} task(s) of the run record no tier"
                f" ({', '.join(unknown[:3])}{' ...' if len(unknown) > 3 else ''}), so the subset"
                " cannot be formed",
                EXIT_USAGE,
            )
        if not keep & seen:
            raise CliError(
                f"--tier {tier}: no task of this run has that tier (tiers in the run:"
                f" {', '.join(in_run) or 'none'})",
                EXIT_USAGE,
            )
        records = [r for r in records if r.get("task_id") in keep]
        if not records:
            raise CliError(f"--tier {tier}: no result of a task of that tier yet")
        if units is not None:
            units = [u for u in units if u.get("task_id") in keep]
            planned = {}
            for unit in units:
                planned[str(unit.get("condition"))] = planned.get(str(unit.get("condition")), 0) + 1
            if stops is not None:
                kept_units = {str(u.get("unit_id")) for u in units}
                stops = {k: v for k, v in stops.items() if k in kept_units}
        else:
            stops = None  # without plan.json no stop can be placed in a tier: unknown, not zero
        subset = {
            "tier": tier,
            "tasks": sorted(keep & seen),
            "n_tasks": len(keep & seen),
            "tiers_in_run": in_run,
        }
    kinds = {c.id: c.model_kind for c in spec.conditions}
    try:
        groups = group_by_model_kind(kinds, pairs, allow_mixed=allow_mixed_model_kinds)
    except ModelKindError as exc:
        raise Refused(str(exc)) from exc
    infra = infrastructure_summary(records, planned)
    has_unresolved = any(row["unresolved_infra"] for row in infra.values())
    want_sensitivity = has_unresolved if sensitivity is None else sensitivity
    policy = invalid_policy
    if policy is None and want_sensitivity:
        policy = "exclude"  # the primary analysis; stated in the output, shown beside count_as_zero
    if seed is None:
        used_seed = analysis_seed(current.spec_hash)
        derivation = f"cascadebench.seeds.derive_seed(int(spec_hash, 16), {', '.join(repr(s) for s in SEED_NAMESPACE)})"
    else:
        used_seed = seed
        derivation = "given with --seed"

    def analyse(
        group_records: list[dict[str, Any]], group_pairs: list[Any], pol: str | None
    ) -> Any:
        return evaluation_report(
            group_records,
            group_pairs,
            rng=np.random.default_rng(used_seed),
            invalid_policy=pol,  # type: ignore[arg-type]
            unpaired=unpaired,  # type: ignore[arg-type]
            expected_attempts=spec.attempts,
            confidence=confidence,
            adjustment=adjustment,  # type: ignore[arg-type]
        )

    group_documents: list[dict[str, Any]] = []
    try:
        for group in groups:
            members = set(group["conditions"])
            group_records = [r for r in records if r.get("condition") in members]
            own = {c for c in members if kinds.get(c) is not None}
            if not group_records or (
                own and not any(r.get("condition") in own for r in group_records)
            ):
                continue  # no result of this model kind (only baselines): nothing to analyse
            report = analyse(group_records, group["pairs"], policy)
            entry: dict[str, Any] = {
                "model_kind": group["model_kind"],
                "conditions": list(group["conditions"]),
                "pairs": [list(p) for p in group["pairs"]],
                "report": report.to_dict(),
            }
            if want_sensitivity:
                entry["sensitivity"] = sensitivity_report(
                    lambda pol, rows=group_records, ps=group["pairs"]: analyse(
                        rows, ps, pol
                    ).to_dict(),
                    {k: v for k, v in infra.items() if k in members},
                )
            group_documents.append(entry)
    except (ValueError, TypeError) as exc:
        raise CliError(f"{type(exc).__name__}: {exc}") from exc
    if not group_documents:
        raise CliError(
            "no model condition has a result yet (only baseline conditions such as oracle and nop"
            f" have rows in {directory / 'results.jsonl'}): nothing to analyse; wait for the run"
            " (`cb status`) or pass --allow-incomplete when it has produced model rows"
        )
    document = {
        "format": ANALYSIS_FORMAT,
        "generated_at": utc_now_text(),
        "experiment": spec.name,
        "run_dir": str(directory),
        "spec_hash": current.spec_hash,
        "complete": current.complete,
        "results_file": str(directory / "results.jsonl"),
        "results_sha256": digest,
        "n_records": len(records),
        "attempts_planned": spec.attempts,
        "pairs": [list(p) for p in pairs],
        "model_kinds": kinds,
        "rng": {
            "generator": "numpy.random.default_rng (PCG64)",
            "seed": used_seed,
            "derivation": derivation,
        },
        "harbor_version": harbor_version(),
        "invalid_policy": policy,
        **({"subset": subset} if subset is not None else {}),
        "report": group_documents[0]["report"],
        "groups": group_documents,
        "infrastructure": infra,
        "science": aggregate_science(
            records,
            {
                c.id: {"route": c.effective_route, "model_kind": c.model_kind}
                for c in spec.conditions
            },
            confidence=confidence,
        ),
    }
    # The pair-level report (docs/METRICS.md section 11): only for runs whose tasks carry matched
    # pairs, or with --prereg; every other run keeps exactly the document it always had.  Its
    # cost and time come from the rows that can be paired: the clean arm has a block of its own
    # and must not change any figure of the pairs (docs/DECISIONS.md R-2).
    pair_science = document["science"]
    if any(is_clean_arm(r) for r in records):
        pair_science = aggregate_science(
            [r for r in records if not is_clean_arm(r)],
            {
                c.id: {"route": c.effective_route, "model_kind": c.model_kind}
                for c in spec.conditions
            },
            confidence=confidence,
        )
    preregistration, pair_report = build_pair_report(
        records,
        conditions={
            c.id: {"route": c.effective_route, "model_kind": c.model_kind, "agent": c.agent}
            for c in spec.conditions
        },
        attempts_planned=spec.attempts,
        plan_units=units,
        unit_stops=stops,
        prereg=prereg,
        min_valid_attempts=min_valid_attempts,
        confidence=confidence,
        named_pairs=pairs,
        seed=used_seed,
        science=pair_science,
    )
    if pair_report is not None:
        document["preregistration"] = preregistration
        document["pair_report"] = pair_report
    target = output_path(out) if out is not None else directory / "analysis.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(document, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(target)
    echo(render_analysis(document, show_infrastructure=True))
    echo(f"\nwrote {target}")


# --------------------------------------------------------------------------- cleanup


@app.command()
@handle_errors
def cleanup(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="List what would be removed; remove nothing.")
    ] = False,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes", help="Do not ask for confirmation (required when stdin is not a terminal)."
        ),
    ] = False,
    min_age_minutes: Annotated[
        float, typer.Option(min=0, help="Never remove leftovers younger than this.")
    ] = 5.0,
    include_unmatched: Annotated[
        bool,
        typer.Option(
            "--include-unmatched",
            help="Also remove projects whose labels point into the repository but whose trial"
            " directory no longer exists.",
        ),
    ] = False,
) -> None:
    """List and remove orphaned Harbor Compose projects and stale Harbor temp dirs that belong
    to this project only (never other projects' resources, never prune)."""
    from cascadebench.cli.cleanup import remove_leftovers, scan_leftovers

    settings = load_cli_settings()
    root = settings.root
    scan = scan_leftovers(
        root, [settings.paths.jobs, root / ".scratch"], min_age_s=min_age_minutes * 60
    )
    if scan.docker_error is not None:
        raise CliError(f"Docker is not reachable: {scan.docker_error}")
    projects = scan.removable_projects(include_unmatched=include_unmatched)
    temp_dirs = scan.stale_temp_dirs
    echo(f"Compose projects to remove: {len(projects)}")
    for item in projects:
        p = item.project
        echo(
            f"  {p.name}: {len(p.containers)} container(s), {len(p.networks)} network(s),"
            f" {len(p.images)} image(s); {item.reason}; trial {item.trial_dir}"
        )
    echo(f"stale Harbor temp dirs to remove: {len(temp_dirs)}")
    for item in temp_dirs:
        echo(f"  {item.path} ({', '.join(item.files)})")
    kept = [p for p in scan.projects if p.verdict in ("in-use", "too-young")]
    kept += [p for p in scan.projects if p.verdict == "unmatched" and not include_unmatched]
    if kept:
        echo(f"kept (in use, too young or unmatched): {len(kept)}")
        for item in kept:
            echo(f"  {item.project.name}: {item.verdict}: {item.reason}")
    kept_dirs = [d for d in scan.temp_dirs if d.verdict in ("in-use", "too-young")]
    if kept_dirs:
        echo(f"temp dirs kept (in use or too young): {len(kept_dirs)}")
    foreign = sum(1 for p in scan.projects if p.verdict == "foreign")
    echo(f"not this project's (never touched): {foreign} Compose project(s)")
    if scan.uninspected:
        from cascadebench.cli.cleanup import uninspected_text

        echo(
            f"{uninspected_text(scan.uninspected, scan.uninspected_examples)}: leftovers below"
            " them, if any, were not looked for"
        )
    if dry_run or (not projects and not temp_dirs):
        if not projects and not temp_dirs:
            echo(
                "nothing to remove among the paths that could be inspected"
                if scan.uninspected
                else "nothing to remove"
            )
        raise typer.Exit(EXIT_OK)
    if not yes:
        if not stdin_is_tty():
            raise Refused("stdin is not a terminal: pass --yes to remove, or --dry-run to list")
        answer = typer.prompt("Remove the listed projects and directories? Type yes", default="no")
        if answer.strip() != "yes":
            raise Refused("not confirmed; nothing was removed")
    removed, errors = remove_leftovers(projects, temp_dirs)
    for item in removed:
        echo(f"removed {item}")
    for error in errors:
        warn(f"error: {error}")
    if errors:
        raise typer.Exit(EXIT_FAILED)
