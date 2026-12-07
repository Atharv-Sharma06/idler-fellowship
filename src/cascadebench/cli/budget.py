"""``cb budget``: read the spend ledger, estimate an experiment, and (budget owner only) record
grants and authorizations.

``status``, ``verify`` and ``estimate`` never write to a ledger.  ``grant`` and
``authorize`` write to the ledger named by ``--ledger`` and require all of:
the explicit ledger path, the amount, the budget owner's own words
(``--instruction``), and a confirmation typed at a terminal.  When standard
input is not a terminal they refuse, unless ``--yes-i-am-the-user`` is given;
the confirmation line is then still read from standard input.  Agents must
never pass that flag.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

import typer

from cascadebench.cli._common import (
    AGENT_WARNING,
    EXIT_FAILED,
    EXIT_USAGE,
    CliError,
    confirm_typed,
    echo,
    handle_errors,
    input_path,
    load_cli_settings,
    load_experiment,
    output_path,
)

__all__ = ["app"]

app = typer.Typer(
    help="Budget ledger: status, verify and estimate are read-only; grant and authorize are for"
    " the budget owner only and need --ledger, the amount, --instruction and a typed"
    " confirmation at a terminal.",
    no_args_is_help=True,
    rich_markup_mode=None,
)

LedgerOption = Annotated[
    Path, typer.Option("--ledger", help="The ledger file (explicit; no default).")
]
_YES_HELP = (
    "Allow a non-terminal stdin; the confirmation line is still read from stdin and must"
    f" match. {AGENT_WARNING}"
)


def _money(text: str, what: str) -> Decimal:
    from cascadebench.budget import MoneyError, to_money

    try:
        value = to_money(text, what=what)
    except (MoneyError, ValueError, TypeError) as exc:
        raise CliError(f"{what}: {exc}", EXIT_USAGE) from exc
    if value <= 0:
        raise CliError(f"{what} must be positive, got {text}", EXIT_USAGE)
    return value


def _existing_ledger(path: Path) -> Any:
    from cascadebench.budget import Ledger

    resolved = output_path(path)
    if not resolved.is_file():
        raise CliError(f"no ledger at {resolved} (check the path; nothing was created)")
    return Ledger(resolved)


def _read(ledger: Any) -> Any:
    from cascadebench.budget import BudgetError

    try:
        return ledger.read()
    except BudgetError as exc:
        raise CliError(f"cannot read the ledger {ledger.path}: {exc}") from exc


@app.command()
@handle_errors
def status(
    ledger: LedgerOption,
    experiment: Annotated[
        str | None, typer.Option(help="Show only this experiment's balance.")
    ] = None,
) -> None:
    """Balances of a ledger: granted, spent, reserved, available; per experiment the
    authorized limit, headroom and open reservations. Read-only."""
    book = _existing_ledger(ledger)
    view = _read(book)
    state = view.state
    total = state.total
    echo(f"ledger {book.path}: {len(view.entries)} entries, head {state.head.seq}"
         f" {state.head.hash[:16]}, anchored {'yes' if view.anchored else 'NO'}")  # fmt: skip
    echo(
        f"total: granted {total.granted} USD, spent {total.spent}, reserved {total.reserved},"
        f" available {total.available}"
    )
    names = [experiment] if experiment else sorted(state.experiments)
    for name in names:
        bal = state.experiment(name)
        limit = (
            "none (no authorization)" if bal.authorized_limit is None else f"{bal.authorized_limit}"
        )
        echo(
            f"experiment {name}: authorized limit {limit}, spent {bal.spent}, reserved"
            f" {bal.reserved}, headroom {bal.headroom}, available {bal.available}, overrun"
            f" {bal.overrun}"
        )
        for unit, amount in sorted(state.outstanding_units(name).items()):
            echo(f"  open reservation {unit}: {amount}")
    if not names:
        echo("no experiment has entries yet")


@app.command()
@handle_errors
def verify(
    ledger: LedgerOption,
    expected_head: Annotated[
        str | None,
        typer.Option(help="SEQ:HASH recorded earlier; the ledger must still contain it."),
    ] = None,
) -> None:
    """Check the ledger's hash chain, head anchor and accounting rules. Exit 1 on a problem."""
    from cascadebench.budget import Head

    book = _existing_ledger(ledger)
    head = None
    if expected_head is not None:
        seq, sep, digest = expected_head.partition(":")
        if not sep or not seq.isdigit() or not digest:
            raise CliError("--expected-head must be SEQ:HASH", EXIT_USAGE)
        head = Head(int(seq), digest)
    report = book.verify(expected_head=head)
    echo(
        f"ledger {book.path}: {report.entries} entries, head {report.head.seq}"
        f" {report.head.hash[:16]}, anchored {'yes' if report.anchored else 'no'},"
        f" torn tail {report.torn_tail_bytes} bytes"
    )
    if report.ok:
        echo("ok")
        return
    for problem in report.problems:
        echo(f"PROBLEM: {problem}")
    raise typer.Exit(EXIT_FAILED)


@app.command()
@handle_errors
def estimate(
    spec_file: Annotated[Path, typer.Argument(metavar="SPEC.toml", help="Experiment spec.")],
    ledger: Annotated[
        Path | None,
        typer.Option("--ledger", help="Also show what the budget gate would say (read-only)."),
    ] = None,
) -> None:
    """Estimated cost of a whole experiment from its conditions' stated per-trial costs
    (labelled ASSUMPTION until pilot data exists). Refuses a template with placeholders."""
    from cascadebench.budget import (
        CostModel,
        Ledger,
        check_spend,
        default_pricing_path,
        estimate_plan,
        load_price_table,
    )

    settings = load_cli_settings()
    spec = load_experiment(input_path(spec_file, settings))
    n_tasks = len(spec.tasks)
    echo(
        f"experiment {spec.name}: {n_tasks} task(s) x {spec.attempts} attempt(s) x"
        f" {len(spec.conditions)} condition(s)"
    )
    paid = [c for c in spec.conditions if c.paid]
    if not paid:
        echo("free conditions only (oracle/nop): this experiment costs nothing")
        return
    table = load_price_table(default_pricing_path())
    estimates = {}
    missing = []
    for condition in paid:
        known = condition.model is not None and table.has_model(condition.model)
        if known and condition.model is not None:
            rates = table.price(condition.model).rates
            price = f"list price {rates.input.usd_per_mtok} / {rates.output.usd_per_mtok} USD per MTok in/out"
        else:
            price = "MODEL NOT IN configs/pricing.toml"
        echo(
            f"condition {condition.id}: agent {condition.agent} {condition.agent_version},"
            f" model {condition.model}, effort {condition.effort}; {price}"
        )
        if condition.cost is None:
            missing.append(condition.id)
        else:
            estimates[condition.id] = condition.cost.group_estimate(condition.id)
    if estimates:
        plan = estimate_plan(
            {cid: n_tasks * spec.attempts for cid in estimates}, CostModel(estimates)
        )
        for line in plan.lines:
            echo(
                f"  {line.group}: {line.units} trial(s) x expected {line.expected_per_unit} /"
                f" upper {line.upper_per_unit} USD = {line.expected_total} / {line.upper_total} USD"
                f"  [{line.label}]"
            )
        echo(
            f"total: expected {plan.expected_total} USD, upper {plan.upper_total} USD"
            f" ({'ASSUMPTION-BASED, not measured' if plan.contains_assumptions else plan.label})"
        )
        echo("the per-trial upper estimate is also the per-trial cap passed to the agent")
        for warning in plan.warnings:
            echo(f"warning: {warning}")
        if ledger is not None and not missing:
            decision = check_spend(
                Ledger(output_path(ledger)), experiment=spec.name, amount=plan.upper_total
            )
            verdict = (
                "would pass" if decision.allowed else "WOULD REFUSE: " + "; ".join(decision.reasons)
            )
            echo(f"budget gate for {plan.upper_total} USD: {verdict}")
    if missing:
        echo(f"NO ESTIMATE for {', '.join(missing)}: the runner refuses these conditions")
        raise typer.Exit(EXIT_FAILED)


@app.command()
@handle_errors
def grant(
    ledger: LedgerOption,
    amount: Annotated[str, typer.Option(help="USD credit made available, e.g. 200.")],
    source: Annotated[str, typer.Option(help="Where the credit comes from.")],
    ref: Annotated[
        str, typer.Option(help="Identifier of this credit; a second grant with it is refused.")
    ],
    instruction: Annotated[
        str, typer.Option(help="The budget owner's own words authorizing this entry.")
    ],
    note: Annotated[str, typer.Option(help="Free text.")] = "",
    yes_i_am_the_user: Annotated[bool, typer.Option("--yes-i-am-the-user", help=_YES_HELP)] = False,
) -> None:
    """BUDGET OWNER ONLY. Record credit on the ledger. Confirm by typing the --ref value."""
    from cascadebench.budget import BudgetError, Ledger

    value = _money(amount, "--amount")
    if not instruction.strip():
        raise CliError("--instruction must quote the budget owner's words", EXIT_USAGE)
    book = Ledger(output_path(ledger))
    echo(f"About to append to {book.path}: GRANT {value} USD, source {source!r}, ref {ref!r}")
    echo(f"instruction: {instruction}")
    confirm_typed(ref, what="the grant reference", yes_i_am_the_user=yes_i_am_the_user)
    full_note = f"instruction: {instruction}" + (f"; {note}" if note else "")
    try:
        entry = book.grant(amount=value, source=source, ref=ref, note=full_note)
    except BudgetError as exc:
        raise CliError(f"{type(exc).__name__}: {exc}") from exc
    echo(f"recorded entry {entry.seq} {entry.hash[:16]}")


@app.command()
@handle_errors
def authorize(
    ledger: LedgerOption,
    experiment: Annotated[str, typer.Option(help="Experiment name (the spec's name).")],
    limit: Annotated[
        str,
        typer.Option(help="Total USD approved for the experiment (replaces any earlier limit)."),
    ],
    approved_by: Annotated[str, typer.Option(help="Who approved it.")],
    instruction: Annotated[
        str, typer.Option(help="The budget owner's own words, or exactly where they are recorded.")
    ],
    note: Annotated[str, typer.Option(help="Free text.")] = "",
    yes_i_am_the_user: Annotated[bool, typer.Option("--yes-i-am-the-user", help=_YES_HELP)] = False,
) -> None:
    """BUDGET OWNER ONLY. Authorize spending up to --limit USD on an experiment. Confirm by
    typing the experiment name."""
    from cascadebench.budget import BudgetError, Ledger, record_authorization

    value = _money(limit, "--limit")
    if not instruction.strip() or not approved_by.strip():
        raise CliError("--instruction and --approved-by must not be empty", EXIT_USAGE)
    book = Ledger(output_path(ledger))
    echo(
        f"About to append to {book.path}: AUTHORIZATION of experiment {experiment!r} up to"
        f" {value} USD, approved by {approved_by!r}"
    )
    echo(f"instruction: {instruction}")
    confirm_typed(experiment, what="the experiment name", yes_i_am_the_user=yes_i_am_the_user)
    try:
        entry = record_authorization(
            book,
            experiment=experiment,
            limit=value,
            approved_by=approved_by,
            instruction=instruction,
            note=note,
        )
    except BudgetError as exc:
        raise CliError(f"{type(exc).__name__}: {exc}") from exc
    echo(f"recorded entry {entry.seq} {entry.hash[:16]}")
