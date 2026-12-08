"""``cb budget``: read the spend ledger, estimate an experiment, and (budget owner only) record
grants, authorizations and reconciliations.

``status``, ``verify``, ``head``, ``estimate`` and ``reconcile --compare`` never write to a ledger.
``grant``, ``authorize`` and ``reconcile`` write to the ledger named by ``--ledger`` and require all
of: the explicit ledger path, the amount, the budget owner's own words (``--instruction``), and a
confirmation typed at a terminal.  When standard input is not a terminal they refuse, unless
``--yes-i-am-the-user`` is given; the confirmation line is then still read from standard input.
Agents must never pass that flag.

``revoke`` also writes, but it can only STOP spending (it sets an experiment's authorized limit to
zero), so it needs no confirmation and may be run by anybody, an agent included, at once.  Every
write goes through the ledger API (``Ledger.grant``, ``record_authorization``,
``revoke_authorization``, ``Ledger.reconcile_total``): an appended, hash-chained entry.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Final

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
    warn,
)

__all__ = ["app"]

app = typer.Typer(
    help="Budget ledger: status, verify, head and estimate are read-only; grant, authorize and"
    " reconcile are for the budget owner only and need --ledger, the figures, --instruction and a"
    " typed confirmation at a terminal; revoke can only stop spending and needs no confirmation.",
    no_args_is_help=True,
    rich_markup_mode=None,
)

#: What ``--expected-head`` takes: the line ``cb budget head`` prints.
_HEAD_FORM: Final = (
    "SEQ:HASH, SEQ a whole number and HASH 64 lowercase hex digits (the line `cb budget head`"
    " prints)"
)
_HEAD_TEXT: Final = re.compile(r"([0-9]+):([0-9a-f]{64})")

LedgerOption = Annotated[
    Path, typer.Option("--ledger", help="The ledger file (explicit; no default).")
]
_YES_HELP = (
    "Allow a non-terminal stdin; the confirmation line is still read from stdin and must"
    f" match. {AGENT_WARNING}"
)


def _money(text: str, what: str, *, allow_zero: bool = False) -> Decimal:
    from cascadebench.budget import MoneyError, to_money

    try:
        value = to_money(text, what=what)
    except (MoneyError, ValueError, TypeError) as exc:
        raise CliError(f"{what}: {exc}", EXIT_USAGE) from exc
    if value < 0 or (value == 0 and not allow_zero):
        raise CliError(
            f"{what} must be {'not negative' if allow_zero else 'positive'}, got {text}",
            EXIT_USAGE,
        )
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


@contextlib.contextmanager
def _ledger_errors(what: str) -> Iterator[None]:
    """Turn a budget-package error (a corrupt ledger, a lock held too long, a refused entry) into
    one message and exit status 1, never a traceback."""
    from cascadebench.budget import BudgetError

    try:
        yield
    except BudgetError as exc:
        raise CliError(f"{what}: {type(exc).__name__}: {exc}") from exc


def _parse_head(text: str) -> Any:
    """``SEQ:HASH`` as a :class:`~cascadebench.budget.Head`, or a usage error (exit 2).

    Whatever was typed is checked before it reaches the constructor: a wrong form, a hash of the
    wrong length or case, ``0`` with a hash that is not the empty chain's, a number too large to
    read.  The message is one line and names the expected form.
    """
    from cascadebench.budget import Head

    shown = text if len(text) <= 80 else text[:77] + "..."
    match = _HEAD_TEXT.fullmatch(text.strip())
    if match is None:
        raise CliError(f"--expected-head must be {_HEAD_FORM}; got {shown!r}", EXIT_USAGE)
    try:
        return Head(int(match.group(1)), match.group(2))
    except ValueError as exc:  # seq 0 with a hash that is not the empty chain's; a huge number
        raise CliError(
            f"--expected-head must be {_HEAD_FORM}; got {shown!r} ({exc})", EXIT_USAGE
        ) from exc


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
    """Check the ledger's hash chain, head anchor and accounting rules. Exit 1 on a problem,
    2 when --expected-head is not SEQ:HASH."""
    head = _parse_head(expected_head) if expected_head is not None else None
    book = _existing_ledger(ledger)
    with _ledger_errors(f"cannot verify the ledger {book.path}"):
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
    concurrency: Annotated[
        int | None,
        typer.Option(
            min=1,
            help="Harbor -n of the run this estimates (default: spec, else settings"
            " concurrency.trials), as for `cb run`; the gateway's in-flight reservation is made"
            " for it.",
        ),
    ] = None,
    run_dir: Annotated[
        Path | None,
        typer.Option(
            help="Run directory whose journal says which trials are left, as for `cb run`"
            " (default: <settings jobs>/<experiment name>)."
        ),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(help="Override the experiment name, as for `cb run` (ledger experiment)."),
    ] = None,
) -> None:
    """Estimated cost of an experiment from its conditions' stated per-trial costs (labelled
    ASSUMPTION until pilot data exists), for the trials still to run: exactly the numbers
    `cb run --dry-run` uses (same trials, same concurrency, same gateway estimate). Refuses a
    template with placeholders."""
    from cascadebench import runner
    from cascadebench.budget import (
        BudgetError,
        CostModel,
        Ledger,
        check_spend,
        default_pricing_path,
        estimate_plan,
        load_price_table,
    )
    from cascadebench.cli._common import rename_experiment
    from cascadebench.harbor import EnvFileError

    settings = load_cli_settings()
    spec = load_experiment(input_path(spec_file, settings))
    if name is not None:
        spec = rename_experiment(spec, name)
    n_tasks = len(spec.tasks)
    echo(
        f"experiment {spec.name}: {n_tasks} task(s) x {spec.attempts} attempt(s) x"
        f" {len(spec.conditions)} condition(s)"
    )
    paid = [c for c in spec.conditions if c.paid]
    if not paid:
        echo("free conditions only (oracle/nop): this experiment costs nothing")
        return
    # The one input of every estimate (the trials still to run, the concurrency that will be
    # used): the same call as `cb run --dry-run` and the preflight of a real run make.
    try:
        inputs = runner.estimate_inputs(
            spec,
            settings=settings,
            run_dir=output_path(run_dir) if run_dir is not None else None,
            concurrency=concurrency,
        )
    except (
        runner.RunnerError,
        runner.SnapshotError,
        runner.TaskSetError,
        runner.SpecError,
        EnvFileError,
        BudgetError,
    ) as exc:
        raise CliError(f"{type(exc).__name__}: {exc}") from exc
    echo(
        f"run directory {inputs.run_dir}: {inputs.n_units} unit(s), {inputs.n_done} done;"
        f" trials still to run: "
        + (", ".join(f"{cid} {count}" for cid, count in inputs.trials.items()) or "none")
        + f"; concurrency {inputs.concurrency} ({inputs.concurrency_source})"
    )
    table = load_price_table(default_pricing_path())
    estimates = {}
    missing = []
    gateway_failed = False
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
        plan = estimate_plan({cid: inputs.trials[cid] for cid in estimates}, CostModel(estimates))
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
        if any(c.reserved for c in paid):
            echo("the per-trial upper estimate is also the per-trial cap passed to the agent")
        if any(c.effective_route == "gateway" for c in paid):
            echo(
                "gateway conditions: no per-trial cap or reservation; the gateway reserves every"
                " request itself and the upper estimate is only the batch check against the"
                " authorization and the gateway's ceiling; the gateway's own estimate of the plan"
                " (request by request, against its per-trial cap) follows"
            )
            held = Ledger(output_path(ledger)) if ledger is not None else None
            setup = runner.estimate_gateway(spec, inputs, ledger=held)
            for line in setup.lines:
                echo(line)
            gateway_failed = bool(setup.problems)
        for warning in plan.warnings:
            echo(f"warning: {warning}")
        if ledger is not None and not missing:
            if plan.upper_total <= 0:
                echo("budget gate: nothing paid is left to run")
            else:
                with _ledger_errors("the budget gate cannot read the ledger"):
                    decision = check_spend(
                        Ledger(output_path(ledger)), experiment=spec.name, amount=plan.upper_total
                    )
                verdict = (
                    "would pass"
                    if decision.allowed
                    else "WOULD REFUSE: " + "; ".join(decision.reasons)
                )
                echo(f"budget gate for {plan.upper_total} USD: {verdict}")
    if missing:
        echo(f"NO ESTIMATE for {', '.join(missing)}: the runner refuses these conditions")
        raise typer.Exit(EXIT_FAILED)
    if gateway_failed:
        echo("the gateway setup would refuse a real run (see WOULD REFUSE above)")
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


@app.command("head")
@handle_errors
def head_command(
    ledger: LedgerOption,
    json_out: Annotated[
        bool, typer.Option("--json", help="Print JSON: seq, hash, head (SEQ:HASH), entries.")
    ] = False,
) -> None:
    """Print the ledger's current head as SEQ:HASH, the line `cb budget verify --expected-head`
    takes (record it outside the repository: it proves later that nothing was cut from the end).
    Read-only. A ledger that does not verify has no head worth recording: exit 1, nothing printed."""
    book = _existing_ledger(ledger)
    with _ledger_errors(f"cannot read the ledger {book.path}"):
        report = book.verify()
    if not report.ok:
        for problem in report.problems:
            warn(f"PROBLEM: {problem}")
        raise CliError(
            f"the ledger {book.path} does not verify, so its head is not printed (see PROBLEM"
            " above; `cb budget verify` shows the same)"
        )
    text = f"{report.head.seq}:{report.head.hash}"
    if json_out:
        record = {
            "seq": report.head.seq,
            "hash": report.head.hash,
            "head": text,
            "entries": report.entries,
        }
        echo(json.dumps(record))
    else:
        echo(text)


@app.command()
@handle_errors
def revoke(
    ledger: LedgerOption,
    experiment: Annotated[
        str, typer.Option(help="Experiment whose authorization is withdrawn (its limit becomes 0).")
    ],
    reason: Annotated[
        str, typer.Option(help="Why (stored in the entry).")
    ] = "revoked with `cb budget revoke`",
    revoked_by: Annotated[
        str, typer.Option(help="Who revoked it (stored in the entry).")
    ] = "cb budget revoke",
) -> None:
    """Withdraw the authorization of an experiment: its limit becomes 0 USD, so the gateway and the
    runner's gate refuse every further reservation. It can only STOP spending, so it asks for no
    confirmation and anybody (an agent included) may run it at once. Open reservations stay on the
    books until they are settled or released. Appends one hash-chained entry."""
    from cascadebench.budget import revoke_authorization

    if not reason.strip() or not revoked_by.strip():
        raise CliError("--reason and --revoked-by must not be empty", EXIT_USAGE)
    book = _existing_ledger(ledger)
    with _ledger_errors(f"cannot read the ledger {book.path}"):
        state = book.state()
    before = state.experiment(experiment)
    if before.authorized_limit is None:
        known = sorted(
            name for name, held in state.experiments.items() if held.authorized_limit is not None
        )
        raise CliError(
            f"no authorization is recorded for experiment {experiment!r} on {book.path}, so"
            f" nothing was revoked or written (experiments with an authorization:"
            f" {', '.join(known) or 'none'}); check the name"
        )
    if before.authorized_limit == 0:
        echo(
            f"experiment {experiment}: the authorization is already revoked (limit 0 USD); nothing"
            " was written"
        )
        return
    with _ledger_errors("the authorization was not revoked"):
        entry = revoke_authorization(
            book, experiment=experiment, revoked_by=revoked_by, reason=reason
        )
    with _ledger_errors(f"cannot read the ledger {book.path}"):
        after = book.state().experiment(experiment)
    echo(
        f"recorded entry {entry.seq} {entry.hash[:16]}: the authorization of experiment"
        f" {experiment!r} is revoked (was {before.authorized_limit} USD, now 0)"
    )
    echo(
        f"spent {after.spent}, reserved {after.reserved}; open reservations stay on the books"
        " until they are settled or released; no new reservation of this experiment will pass"
        " the gate"
    )


@app.command()
@handle_errors
def reconcile(
    ledger: LedgerOption,
    console_cost: Annotated[
        str,
        typer.Option(
            "--console-cost",
            help="The Console's Cost page total, USD, for the workspace and the period of the"
            " ledger (e.g. 0.64756).",
        ),
    ],
    console_input_tokens: Annotated[
        int,
        typer.Option(
            "--console-input-tokens",
            min=0,
            help="The Console's Usage page uncached INPUT tokens (cache reads and writes are"
            " separate columns and are not part of it), for --model or all models.",
        ),
    ],
    console_output_tokens: Annotated[
        int,
        typer.Option(
            "--console-output-tokens",
            min=0,
            help="The Console's Usage page OUTPUT tokens, for --model or all models.",
        ),
    ],
    model: Annotated[
        str | None,
        typer.Option(help="Model the two token figures are for (default: all models together)."),
    ] = None,
    compare_only: Annotated[
        bool,
        typer.Option(
            "--compare",
            help="Read-only: print the difference and the verdict; write nothing, ask nothing."
            " Exit 0 only for OK.",
        ),
    ] = False,
    experiment: Annotated[
        str | None,
        typer.Option(help="Reconcile one experiment's recorded spend instead of the whole ledger."),
    ] = None,
    tolerance: Annotated[
        str, typer.Option(help="Cents of rounding allowed between the two figures (USD).")
    ] = "0.02",
    request_log: Annotated[
        Path | None,
        typer.Option(
            help="The gateway's request log: also check, request by request, that every spend"
            " the gateway booked on the ledger is in it with the same amount, and the reverse."
        ),
    ] = None,
    evidence: Annotated[
        str | None,
        typer.Option(
            help="Where the Console figure was read (page, workspace, dates, CSV hash). Required"
            " to book."
        ),
    ] = None,
    reason: Annotated[
        str | None,
        typer.Option(help="Why the ledger and the Console differ. Required to book."),
    ] = None,
    instruction: Annotated[
        str | None,
        typer.Option(
            help="The budget owner's own words authorizing the booking. Required to book."
        ),
    ] = None,
    note: Annotated[str, typer.Option(help="Free text.")] = "",
    yes_i_am_the_user: Annotated[bool, typer.Option("--yes-i-am-the-user", help=_YES_HELP)] = False,
) -> None:
    """BUDGET OWNER ONLY (except --compare, which is read-only). Compare the ledger with the
    Console's cost and token figures and book the difference as one reconciliation entry
    (`Ledger.reconcile_total`; both figures are stored). Confirm by typing the --console-cost value."""
    from cascadebench.budget import money_str
    from cascadebench.budget.money import canonical
    from cascadebench.cli.reconcile import compare, read_request_log, render

    cost = _money(console_cost, "--console-cost", allow_zero=True)
    margin = _money(tolerance, "--tolerance", allow_zero=True)
    rows = None
    if request_log is not None:
        log_path = input_path(request_log, load_cli_settings())
        try:
            rows = read_request_log(log_path)
        except (OSError, UnicodeDecodeError) as exc:
            raise CliError(f"cannot read the request log {log_path}: {exc}") from exc
    if not compare_only:
        for label, value in (
            ("--evidence", evidence),
            ("--reason", reason),
            ("--instruction", instruction),
        ):
            if value is None or not value.strip():
                raise CliError(
                    f"{label} is required to book (or use --compare to only compare)", EXIT_USAGE
                )
    book = _existing_ledger(ledger)
    view = _read(book)
    if experiment is not None and experiment not in view.state.experiments:
        raise CliError(
            f"experiment {experiment!r} has no entry on {book.path}; nothing was written"
            f" (experiments: {', '.join(sorted(view.state.experiments)) or 'none'})"
        )
    result = compare(
        view.entries,
        view.state,
        console_cost=cost,
        console_input_tokens=console_input_tokens,
        console_output_tokens=console_output_tokens,
        model=model,
        experiment=experiment,
        tolerance=margin,
        request_log=rows,
    )
    echo(
        f"ledger {book.path}: {len(view.entries)} entries, head {view.state.head.seq}"
        f" {view.state.head.hash[:16]}"
    )
    for line in render(result):
        echo(line)
    if compare_only:
        raise typer.Exit(0 if result.ok else EXIT_FAILED)
    assert reason is not None and evidence is not None and instruction is not None
    echo(
        f"About to append to {book.path}: RECONCILIATION of {result.scope}: adjustment"
        f" {canonical(result.difference):+f} USD (the Console says {money_str(cost)}, the ledger records"
        f" {result.recorded})"
    )
    echo(f"instruction: {instruction}")
    echo(f"evidence: {evidence}")
    echo(f"reason: {reason}")
    if result.verdict != "OK":
        echo(
            f"NOTE: the verdict is {result.verdict}; booking records the Console's figure as it is"
            " and does not make the difference go away"
        )
    confirm_typed(console_cost, what="the Console cost", yes_i_am_the_user=yes_i_am_the_user)
    full_note = f"instruction: {instruction}; verdict {result.verdict}; Console tokens (uncached"
    full_note += f" input / output, {model or 'all models'}) {console_input_tokens} /"
    full_note += f" {console_output_tokens}, ledger {result.tokens[0].ledger} /"
    full_note += f" {result.tokens[1].ledger}" + (f"; {note}" if note else "")
    with _ledger_errors("the reconciliation was not booked"):
        entry = book.reconcile_total(
            provider_total=cost,
            reason=reason,
            evidence=evidence,
            experiment=experiment,
            note=full_note,
        )
    body = entry.body
    echo(
        f"recorded entry {entry.seq} {entry.hash[:16]}: adjustment {body.amount:+f} USD (Console"
        f" {body.provider_figure}, ledger {body.ledger_figure})"
    )
    if body.ledger_figure != result.recorded:
        warn(
            f"warning: the ledger changed between the comparison ({result.recorded} USD) and the"
            f" booking ({body.ledger_figure} USD); the adjustment is against the second figure."
            " Run `cb budget reconcile --compare` again."
        )
