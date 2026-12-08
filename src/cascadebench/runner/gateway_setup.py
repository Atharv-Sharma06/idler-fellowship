"""What the gateway's own files say about an experiment: read-only, before anything runs.

A ``gateway`` condition spends real money through the spend-bounding gateway.  The gateway
refuses what it cannot afford, but a few mistakes make a pilot useless or unsafe long before the
gateway has to refuse anything.  This module finds them from the files alone (no network, no
running gateway, nothing written):

* **The gateway configuration** the experiment references (``[routes] gateway_config``, read
  through :func:`cascadebench.gateway.config.load_config`) must set ``per_session_cap_usd`` (without
  it one trial can use the whole ceiling, docs/GATEWAY.md 5.8, 13.13), must not switch off
  ``halt_on_account_error`` (the provider's spend limit or an empty balance would not stop the
  run), must allow every model of the experiment (canonically, as the gateway does), and must
  accept the ``max_tokens`` of every condition (``max_output_tokens``).  The two other things a
  pilot needs, ``session_id_headers`` and ``llm_call_kwargs.max_tokens``, are properties of the
  condition, not of the gateway: the route check requires both.
* **The estimate** (``[routes] gateway_plan``, docs/GATEWAY.md 9, 13.8): the gateway's own
  ``estimate`` is run on the plan against the configured per-trial cap and the ledger, so
  ``cb run --dry-run`` shows the verdict and its flags (``TRIAL_CAP_BELOW_RESERVATION``,
  ``TRIAL_CAP_BELOW_EXPECTED``, ``TRIAL_CAP_TOO_TIGHT``, ``TRIAL_CAP_BELOW_UPPER``, ...).  A run is
  refused for ``NOT_FEASIBLE``, and for ``AT_RISK`` unless the owner has listed every flag in
  ``accepted_estimate_flags`` (in writing, in the spec).
* **Session ids** (docs/GATEWAY.md 5.8): the gateway charges ``<id>-cont-<n>`` and
  ``<id>-summarization-<n>-<kind>`` to ``<id>``.  A task whose name contains ``-cont-`` or
  ``-summarization-`` would make its trials' ids look like those and be merged into the wrong
  trial, so such a task is refused on this route.

Everything is imported lazily from ``cascadebench.gateway``: a free or local run never loads it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final

from cascadebench.runner.gateway_client import trial_session_key

if TYPE_CHECKING:
    from cascadebench.budget import Ledger
    from cascadebench.runner.spec import ExperimentSpec

__all__ = [
    "GatewaySetup",
    "config_problems",
    "flag_name",
    "gateway_setup",
    "session_id_problems",
]

_PROVIDER_PREFIX: Final = "anthropic/"
#: What Harbor makes of a trial's name for Terminus-2's session id: ``<task[:32]>__<7>__agent``
#: (Harbor 0.28.0, ``trial/trial.py``: ``agent.session_id = f"{trial_name}__agent"``).
_SAMPLE_SESSION: Final = "{name}__AbCdEfG__agent"


@dataclass(frozen=True)
class GatewaySetup:
    """What the files say (``problems`` refuse a run, ``warnings`` do not).

    Attributes:
        problems: Why a real run must be refused (empty: nothing found).
        warnings: What the owner should know and may accept.
        lines: The gateway part of the plan / dry-run output.
        per_session_cap_usd: The per-trial cap the gateway will enforce (``None``: none).
        verdict: The estimate's verdict (``OK``, ``AT_RISK``, ``NOT_FEASIBLE``), or ``None``
            when no plan was evaluated.
        flags: The estimate's flags.
        estimate: The estimate as the gateway's ``estimate --json`` prints it.
    """

    problems: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    lines: tuple[str, ...] = ()
    per_session_cap_usd: Decimal | None = None
    verdict: str | None = None
    flags: tuple[str, ...] = ()
    estimate: Mapping[str, Any] | None = None

    @property
    def flag_names(self) -> tuple[str, ...]:
        """The names of :attr:`flags` (``TRIAL_CAP_TOO_TIGHT``, ...)."""
        return tuple(flag_name(flag) for flag in self.flags)


def _load(path: str | None) -> tuple[Any, str | None]:
    """The gateway configuration of ``path`` (or why it cannot be had)."""
    if path is None:
        return None, "the experiment names no [routes] gateway_config"
    try:
        from cascadebench.gateway.config import load_config
    except Exception as exc:
        return (
            None,
            f"the package cascadebench.gateway cannot be used ({type(exc).__name__}: {exc})",
        )
    try:
        return load_config(path), None
    except Exception as exc:
        return (
            None,
            f"the gateway configuration {path} cannot be used ({type(exc).__name__}: {exc})",
        )


def _prices(config: Any) -> tuple[Any, str | None]:
    try:
        from cascadebench.budget import default_pricing_path, load_price_table

        return load_price_table(
            config.pricing_path if config.pricing_path is not None else default_pricing_path()
        ), None
    except Exception as exc:
        return None, f"the gateway's price table cannot be read ({type(exc).__name__}: {exc})"


def _max_tokens(condition: Any) -> int | None:
    call = condition.agent_json_kwargs().get("llm_call_kwargs")
    value = call.get("max_tokens") if isinstance(call, Mapping) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def config_problems(spec: ExperimentSpec) -> tuple[list[str], list[str], Any]:
    """Check ``spec``'s gateway conditions against the gateway configuration it references.

    Returns ``(problems, warnings, config)``; ``config`` is ``None`` when it could not be read.
    """
    problems: list[str] = []
    warnings: list[str] = []
    config, why = _load(spec.routes.gateway_config)
    if config is None:
        return [str(why)], warnings, None
    if config.per_session_cap_usd is None:
        problems.append(
            "the gateway configuration sets no per_session_cap_usd: without it one trial can use"
            " the whole ceiling, and a trial that overruns cannot be told from a run that is out"
            " of money (docs/GATEWAY.md 5.8)"
        )
    if not config.halt_on_account_error:
        problems.append(
            "the gateway configuration sets halt_on_account_error = false: a provider account"
            " error (spend limit reached, empty balance, rejected key) would not stop the run"
            " (docs/GATEWAY.md 13.12)"
        )
    if config.max_uncertain_spend_usd is None:
        warnings.append(
            "the gateway configuration sets no max_uncertain_spend_usd: spend booked for requests"
            " whose billing could not be established is not bounded separately (docs/GATEWAY.md"
            " 14.13)"
        )
    prices, why = _prices(config)
    for condition in spec.gateway_conditions:
        limit = _max_tokens(condition)
        if limit is None:
            problems.append(f"condition {condition.id!r} sends no llm_call_kwargs.max_tokens")
        elif limit > config.max_output_tokens:
            problems.append(
                f"condition {condition.id!r}: max_tokens {limit} is above the gateway's"
                f" max_output_tokens {config.max_output_tokens}; the gateway would refuse every"
                " request"
            )
        model = str(condition.model).removeprefix(_PROVIDER_PREFIX)
        if prices is None:
            continue
        try:
            canonical = prices.price(model).model_id
        except Exception:
            problems.append(
                f"condition {condition.id!r}: model {model!r} has no price in the gateway's price"
                " table; the gateway would refuse every request"
            )
            continue
        if canonical not in config.models:
            problems.append(
                f"condition {condition.id!r}: model {canonical!r} is not on the gateway's"
                f" allow-list {list(config.models)}; the gateway would refuse every request"
            )
    if prices is None:
        problems.append(str(why))
    return problems, warnings, config


def session_id_problems(names: Sequence[str]) -> list[str]:
    """Task names whose trials' session ids the gateway would merge into other trials'."""
    problems = []
    for name in sorted(set(names)):
        sample = _SAMPLE_SESSION.format(name=name[:32])
        if trial_session_key(sample) != sample:
            problems.append(
                f"task name {name!r} contains '-cont-' or '-summarization-': the gateway would"
                f" charge its trials' session ids ({sample!r}) to a shorter key and merge them"
                " with other trials; rename the task"
            )
    return problems


def flag_name(flag: str) -> str:
    """``TRIAL_CAP_TOO_TIGHT`` from ``TRIAL_CAP_TOO_TIGHT: condition ... pass the per-session cap``.

    The estimate's flags are sentences that start with the flag's name and a colon.
    """
    return flag.partition(":")[0].strip()


def _inputs_line(
    plan: Any,
    drafted: Mapping[str, int],
    drafted_concurrency: int,
    source: str,
    trials: Mapping[str, int] | None,
) -> str:
    """The numbers the estimate was made from, and which of the plan file's own were replaced."""
    counts = ", ".join(f"{c.id} {c.trials}" for c in plan.conditions)
    where = f" ({source})" if source else ""
    text = f"made for the trials still to run ({counts}) at concurrency {plan.concurrency}{where}"
    replaced = []
    if trials is not None:
        changed = [
            f"{c.id} {drafted[c.id]}" for c in plan.conditions if drafted.get(c.id) != c.trials
        ]
        if changed:
            replaced.append("trials " + ", ".join(changed))
    if plan.concurrency != drafted_concurrency:
        replaced.append(f"concurrency {drafted_concurrency}")
    if replaced:
        text += f"; the plan file's own {' and '.join(replaced)} {'is' if len(replaced) == 1 else 'are'} not used"
    return text


def _estimate(
    spec: ExperimentSpec,
    config: Any,
    *,
    trials: Mapping[str, int] | None,
    ledger: Ledger | None,
    concurrency: int | None = None,
    concurrency_source: str = "",
) -> tuple[list[str], list[str], list[str], dict[str, Any] | None]:
    """Run the gateway's ``estimate`` on the referenced plan: ``(problems, warnings, lines, doc)``.

    The plan file is a draft of the experiment: its ``trials`` per condition and its
    ``concurrency`` are replaced by the trials still to run and the concurrency this invocation
    will use (when given), and the first line of the output says which numbers were used.
    """
    problems: list[str] = []
    warnings: list[str] = []
    path = spec.routes.gateway_plan
    if path is None:
        return (
            [
                "no [routes] gateway_plan: the gateway's estimate (docs/GATEWAY.md 9) must say OK"
                " before a paid run (docs/GATEWAY.md 13.8); name the plan used for it"
            ],
            warnings,
            [],
            None,
        )
    try:
        from cascadebench.gateway.estimate import evaluate_plan, load_plan

        plan = load_plan(path)
    except Exception as exc:
        return (
            [f"the gateway plan {path} cannot be used ({type(exc).__name__}: {exc})"],
            warnings,
            [],
            None,
        )
    prices, why = _prices(config)
    if prices is None:
        return [str(why)], warnings, [], None
    by_id = {condition.id: condition for condition in plan.conditions}
    chosen = []
    for condition in spec.gateway_conditions:
        entry = by_id.get(condition.id)
        if entry is None:
            problems.append(
                f"the gateway plan {path} has no condition {condition.id!r}: it does not describe"
                " this experiment"
            )
            continue
        model = str(condition.model).removeprefix(_PROVIDER_PREFIX)
        try:
            same_model = prices.price(model).model_id == prices.price(entry.model).model_id
        except Exception:
            same_model = False
        if not same_model:
            problems.append(
                f"the gateway plan's condition {condition.id!r} prices model {entry.model!r}, the"
                f" experiment's condition uses {model!r}"
            )
        limit = _max_tokens(condition)
        if limit is not None and entry.max_tokens != limit:
            problems.append(
                f"the gateway plan's condition {condition.id!r} assumes max_tokens"
                f" {entry.max_tokens}, the experiment's condition sends {limit}"
            )
        count = None if trials is None else trials.get(condition.id)
        chosen.append(entry if count is None else replace(entry, trials=count))
    extra = sorted(set(by_id) - {c.id for c in spec.gateway_conditions})
    if extra:
        warnings.append(f"the gateway plan also lists {extra}; they are left out of this estimate")
    if problems or not chosen:
        return problems, warnings, [], None
    drafted = {entry.id: entry.trials for entry in plan.conditions}
    drafted_concurrency = plan.concurrency
    plan = replace(plan, conditions=tuple(chosen))
    if concurrency is not None:
        plan = replace(plan, concurrency=concurrency)
    used = _inputs_line(plan, drafted, drafted_concurrency, concurrency_source, trials)
    if config.per_session_cap_usd is not None:
        plan = replace(plan, per_session_cap_usd=config.per_session_cap_usd)
    # The estimate must reserve what the gateway will reserve: never less than the margins of the
    # configuration that will run, whatever the draft plan assumed (cb budget estimate,
    # cb run --dry-run and the preflight of a real run all come through here).
    plan = replace(
        plan,
        worst_case_multiplier=max(plan.worst_case_multiplier, config.worst_case_multiplier),
        count_margin_factor=max(plan.count_margin_factor, config.count_margin_factor),
        count_margin_tokens=max(plan.count_margin_tokens, config.count_margin_tokens),
    )
    if ledger is not None:
        try:
            total = ledger.state().total
            plan = replace(plan, spent_usd=total.spent + total.reserved)
        except Exception as exc:
            warnings.append(
                f"the ledger could not be read for the estimate ({type(exc).__name__}); the"
                " estimate assumes nothing is spent yet"
            )
    try:
        report = evaluate_plan(plan, prices)
    except Exception as exc:
        return (
            [f"the gateway's estimate of {path} failed ({type(exc).__name__}: {exc})"],
            warnings,
            [],
            None,
        )
    document = report.to_dict()
    lines = [used, *report.render().splitlines()]
    verdict = str(report.verdict)
    flags = tuple(report.flags)
    names = [flag_name(flag) for flag in flags]
    accepted = set(spec.routes.accepted_estimate_flags)
    if verdict == "NOT_FEASIBLE":
        problems.append(
            f"the gateway's estimate says NOT_FEASIBLE ({', '.join(names) or 'no flag'}); it is"
            " never accepted: change the plan, the caps or the experiment"
        )
    elif verdict == "AT_RISK":
        unaccepted = [name for name in names if name not in accepted]
        if unaccepted:
            problems.append(
                f"the gateway's estimate says AT_RISK with flags {unaccepted} that the spec has"
                " not accepted; to accept them knowingly, list them in [routes]"
                " accepted_estimate_flags (docs/GATEWAY.md 13.8)"
            )
        else:
            warnings.append(
                f"the gateway's estimate is AT_RISK; accepted in the spec: {', '.join(names)}"
            )
    return problems, warnings, lines, document


def gateway_setup(
    spec: ExperimentSpec,
    *,
    trials: Mapping[str, int] | None = None,
    concurrency: int | None = None,
    concurrency_source: str = "",
    ledger: Ledger | None = None,
    task_names: Sequence[str] = (),
    plan_required: bool = True,
) -> GatewaySetup:
    """Everything the gateway's files say about ``spec`` (see the module).

    Args:
        spec: The experiment; nothing happens unless it has ``gateway`` conditions.
        trials: Trials still to run, by condition id (default: the plan's own numbers).
        concurrency: The concurrency of the invocation (default: the plan file's own).  The
            estimate's "in flight" reservation is made for this number.
        concurrency_source: Where that number comes from, for the first line of the estimate.
        ledger: Read (never written) for what is already spent or reserved.
        task_names: The names the tasks' trials will carry (checked for the session-id rule).
        plan_required: Whether a missing ``gateway_plan`` is a problem (a real run and its
            dry run) or only a note.

    Callers that know the experiment's run directory take ``trials`` and ``concurrency`` from
    :func:`cascadebench.runner.estimate_inputs`, never from the plan file.
    """
    if not spec.gateway_conditions:
        return GatewaySetup()
    problems, warnings, config = config_problems(spec)
    problems += session_id_problems(task_names)
    lines: list[str] = []
    verdict: str | None = None
    flags: tuple[str, ...] = ()
    document: dict[str, Any] | None = None
    if config is not None:
        cap = config.per_session_cap_usd
        lines.append(
            f"gateway configuration {config.source or spec.routes.gateway_config}: experiment"
            f" {config.experiment!r}, ceiling {config.ceiling_usd} USD, per-trial cap"
            f" {'NONE' if cap is None else f'{cap} USD'}, max_output_tokens"
            f" {config.max_output_tokens}, models {', '.join(config.models)}"
        )
        if spec.routes.gateway_plan is None and not plan_required:
            warnings.append("no [routes] gateway_plan: the estimate verdict was not computed")
        else:
            more_problems, more_warnings, more_lines, document = _estimate(
                spec,
                config,
                trials=trials,
                ledger=ledger,
                concurrency=concurrency,
                concurrency_source=concurrency_source,
            )
            problems += more_problems
            warnings += more_warnings
            lines += [f"gateway estimate ({spec.routes.gateway_plan}):", *more_lines]
            if document is not None:
                verdict = str(document["verdict"])
                flags = tuple(document["flags"])
    for text in problems:
        lines.append(f"WOULD REFUSE: {text}")
    for text in warnings:
        lines.append(f"warning: {text}")
    return GatewaySetup(
        problems=tuple(problems),
        warnings=tuple(warnings),
        lines=tuple(lines),
        per_session_cap_usd=None if config is None else config.per_session_cap_usd,
        verdict=verdict,
        flags=flags,
        estimate=document,
    )
