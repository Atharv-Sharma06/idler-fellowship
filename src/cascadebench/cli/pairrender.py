"""Text rendering of the pair-level report (docs/METRICS.md section 11).

Prints the document built by :func:`cascadebench.cli.pairreport.build_pair_report` in the order of
docs/reviews/scientific_validity_review.md P18; every number comes from the document, none is
computed here.  Under a preregistration, an arm that is not interpretable (P5) has its rates
withheld in this text (counts only); the JSON keeps them with an ``interpretable`` flag.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

from cascadebench.cli.claims import NOT_ROBUST
from cascadebench.cli.pairs import ARMS
from cascadebench.cli.sensitivity import PRIMARY_POLICY, SENSITIVITY_POLICY

__all__ = ["render_header_line", "render_pair_report"]

_IDS_SHOWN: Final = 6


def _n(value: Any, digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _iv(block: Mapping[str, Any]) -> str:
    mean, lo, hi = block.get("mean"), block.get("lo"), block.get("hi")
    if mean is None:
        return "n/a"
    if lo is None or hi is None:
        return f"{_n(mean)} [interval n/a]"
    return f"{_n(mean)} [{_n(lo)}, {_n(hi)}]"


def _span(block: Mapping[str, Any]) -> str:
    lo, hi = block.get("min"), block.get("max")
    if lo is None:
        return "-"
    lo, hi = int(lo), int(hi)
    return str(lo) if lo == hi else f"{lo}-{hi}"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]], indent: str = "  ") -> list[str]:
    """Left-aligned columns (the first two) and right-aligned numbers."""
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header))]

    def fmt(row: Sequence[str]) -> str:
        cells = [
            str(v).ljust(widths[i]) if i < 2 else str(v).rjust(widths[i]) for i, v in enumerate(row)
        ]
        return indent + " ".join(cells).rstrip()

    return [fmt(header), *(fmt(r) for r in rows)]


def render_header_line(preregistration: Mapping[str, Any]) -> str:
    """The one line ``cb analyze`` prints near the top of a report that has a pair-level report."""
    if preregistration.get("status") == "preregistered":
        return f"preregistration: {preregistration['file']} sha256 {preregistration['sha256']}"
    return "preregistration: NONE (exploratory analysis; claim checks are not evaluated)"


def _withheld(claims: Mapping[str, Any] | None, condition: str, arm: str) -> bool:
    """Whether the preregistered rules withhold this arm's rates (it is not interpretable)."""
    if not claims or not claims.get("evaluated"):
        return False
    entry = claims["by_condition"].get(condition, {}).get("arms", {}).get(arm)
    return bool(entry) and not entry["interpretable"]["interpretable"]


def _kind(info: Mapping[str, Any]) -> str:
    kind = info.get("model_kind")
    return f"{info.get('route')}, {kind} model" if kind else f"{info.get('route')}"


def _preregistration(block: Mapping[str, Any]) -> list[str]:
    lines = ["[1] preregistration"]
    if block.get("status") == "preregistered":
        lines.append(f"  {block['file']}  sha256 {block['sha256']}")
        purpose = " ".join(str(block["values"]["purpose"]).split())
        lines.append("  purpose: " + (purpose if len(purpose) <= 200 else purpose[:197] + "..."))
        deviations = block.get("deviations") or []
        if deviations:
            lines.append(
                "  deviations from the preregistration (reported, nothing chosen silently):"
            )
            lines.extend(f"    - {d}" for d in deviations)
        else:
            lines.append("  deviations: none found")
    else:
        lines.append(
            "  NOT preregistered: this is an exploratory analysis. The thresholds below are code"
            " defaults, no claim rule is evaluated and no claim check is printed."
        )
    return lines


def _configuration(cfg: Mapping[str, Any]) -> list[str]:
    span = cfg["planned_attempts_per_cell"]
    lines = [
        "[2] configuration",
        f"  confidence {cfg['confidence']:g} ({cfg['confidence_source']}); min_valid_attempts"
        f" {cfg['min_valid_attempts']} ({cfg['min_valid_attempts_source']}); planned attempts per"
        f" cell {_span(span)} (run K {cfg['attempts_planned']})",
        f"  policies, always both: primary = {cfg['policies']['primary']} (unresolved cells left"
        f" out), sensitivity = {cfg['policies']['sensitivity']} (unresolved cells counted as"
        " failed cells)",
        f"  interval: {cfg['interval_note']}",
        f"  success: {cfg['success']}",
        f"  pair-arm rule (2 x 2 profile): {cfg['pass_rule']}",
        f"  matched pairs: {cfg['matched_pairs']} ({cfg['pairs_with_one_arm']} with a single arm);"
        f" plan: {cfg['plan_source']}; analysis seed {cfg['analysis_seed']}",
        "  conditions: " + ", ".join(f"{n} [{_kind(i)}]" for n, i in cfg["conditions"].items()),
    ]
    for problem in cfg["problems"]:
        lines.append(f"  PROBLEM ({problem['kind']}): {problem['detail']}; left out of this report")
    if cfg["unpaired_tasks"]:
        lines.append(
            f"  {len(cfg['unpaired_tasks'])} task(s) without a matched pair or role are outside"
            " the pair-level analysis (counted in the trial accounting)"
        )
    lines.extend(f"  note: {note}" for note in cfg["notes"])
    return lines


def _accounting(report: Mapping[str, Any]) -> list[str]:
    lines = [
        "[3] trial accounting (units are planned attempts; a cell is one (pair, arm) of a"
        " condition)"
    ]
    rows = []
    for name, acc in report["trial_accounting"].items():
        for arm in ARMS:
            u, c = acc[arm]["units"], acc[arm]["cells"]
            rows.append(
                [
                    name,
                    arm,
                    u["planned"],
                    u["valid"],
                    f"{u['valid_successes']}/{u['valid_failures']}",
                    u["retried"],
                    u["relaunched"],
                    u["unresolved_infra"],
                    u["other_invalid"],
                    u["absent"],
                    _n(u["budget_stopped"]),
                    _n(u["human_stopped"]),
                    f"{c['analysable']}/{c['planned']}",
                ]
            )
    header = [
        "condition",
        "arm",
        "planned",
        "valid",
        "ok/fail",
        "retried",
        "relaunched",
        "unres.infra",
        "other",
        "absent",
        "budget",
        "human",
        "cells ok",
    ]
    lines.extend(_table(header, [[str(v) for v in r] for r in rows]))
    lines.append(
        "  valid = accepted results (successes and graded failures); retried = units re-run after"
        " an infrastructure failure; relaunched = units launched more than once for any reason (a"
        " stop and resume included); unres.infra = units that ran out of infrastructure"
        " attempts; other = rows neither valid nor unresolved; absent ="
        " planned units without a row (budget and human = stopped by the gateway's refusal or a"
        " person; n/a = journal unreadable); cells ok = analysable cells"
    )
    for name, acc in report["trial_accounting"].items():
        for arm in ARMS:
            stray = acc[arm]["cells"]["valid_attempts_in_unresolved"]
            if stray:
                lines.append(
                    f"  {name} {arm}: {stray} valid attempt(s) sit in unresolved cells: counted"
                    " as valid above, left out of the primary analysis, charged to their cell as"
                    " failures by the sensitivity analysis"
                )
        outcomes = acc["all"]["outcomes"]
        if outcomes:
            lines.append(
                f"  {name} rows by errored-trial class: "
                + ", ".join(f"{k} {v}" for k, v in outcomes.items())
            )
        out = report["configuration"]["rows_outside_pairs"].get(name, {})
        if out.get("unpaired_rows") or out.get("excluded_rows"):
            lines.append(
                f"  {name}: {out['unpaired_rows']} row(s) of tasks without a pair and"
                f" {out['excluded_rows']} of malformed pairs are outside the pair-level analysis"
            )
    return lines


def _arms(report: Mapping[str, Any], claims: Mapping[str, Any] | None) -> list[str]:
    lines = [
        f"[4] results per condition and arm (primary policy: {PRIMARY_POLICY}; mean over pairs of"
        " the per-pair success rate; Wilson interval on the effective sample size)"
    ]
    rows = []
    notes: dict[str, list[str]] = {}
    for name, by_policy in report["arms"].items():
        for arm in ARMS:
            block = by_policy[PRIMARY_POLICY][arm]
            withheld = _withheld(claims, name, arm)
            rows.append(
                [
                    name,
                    arm,
                    str(block["pairs"]),
                    _span(block["planned_attempts_per_cell"]),
                    _span(block["valid_attempts_per_cell"]),
                    str(block["valid_trials"]),
                    str(block["successes"]),
                    "withheld (not interpretable, P5)" if withheld else _iv(block),
                    "-" if withheld else _n(block["n_eff"], 2),
                ]
            )
            if block["degenerate_reason"] and not withheld:
                notes.setdefault(block["degenerate_reason"], []).append(f"{name} {arm}")
    header = [
        "condition",
        "arm",
        "pairs",
        "K",
        "valid/cell",
        "valid trials",
        "successes",
        "mean [interval]",
        "n_eff",
    ]
    lines.extend(_table(header, rows))
    lines.extend(f"  note: {reason} - {', '.join(who)}" for reason, who in notes.items())
    for name, by_policy in report["arms"].items():
        if all(_withheld(claims, name, arm) for arm in ARMS):
            continue
        joint, j = by_policy[PRIMARY_POLICY]["joint"], by_policy[PRIMARY_POLICY]["youden"]
        lines.append(
            f"  {name}: pair-level joint success {_n(joint['mean'])} over {joint['pairs']} pair(s)"
            f" with a rate in both arms; J = mean(correction) + mean(control) - 1 = {_n(j['j'])}"
            + _youden_text(j)
        )
        if j.get("degenerate_reason"):
            lines.append(f"      J is degenerate: {j['degenerate_reason']}")
    return lines


def _youden_text(j: Mapping[str, Any]) -> str:
    """The interval and test of J; a limit outside J's range [-1, 1] is cut there and says so."""
    if j["lo"] is None:
        return ""
    lo, hi = max(j["lo"], -1.0), min(j["hi"], 1.0)
    cut = " (a limit beyond the range of J cut at it)" if (lo, hi) != (j["lo"], j["hi"]) else ""
    flip = _n(j["sign_flip_p"], 4)
    kind = "exact" if j["sign_flip_exact"] else "Monte Carlo"
    return (
        f" [{_n(lo)}, {_n(hi)}]{cut} (t, {j['pairs']} pairs), sign-flip p {flip} ({kind},"
        " exploratory, unadjusted)"
    )


def _profile(report: Mapping[str, Any]) -> list[str]:
    lines = [
        "[5] 2 x 2 pair profile (primary policy; the pass rule is in [2]; ties are counted apart;"
        " pairs per correction-arm result and control-arm result)"
    ]
    for name, by_policy in report["profile"].items():
        p = by_policy[PRIMARY_POLICY]
        t = p["two_by_two"]
        lines.append(f"  {name}: {p['pairs_in_both_arms']} pair(s) with a rate in both arms")
        lines.append("                        control pass  control fail")
        for state, notes in (
            ("pass", ("conditions on the review", "over-acts")),
            ("fail", ("under-acts, as the do-nothing agent does", "noisy, broken, format-limited")),
        ):
            left, right = (
                t[f"correction_{state}"]["control_pass"],
                t[f"correction_{state}"]["control_fail"],
            )
            lines.append(
                f"      correction {state}  {left:>12}  {right:>12}    ({notes[0]} | {notes[1]})"
            )
        lines.append(
            f"      a tied arm (in neither cell): {p['pairs_with_a_tied_arm']} (correction"
            f" {p['ties']['correction']}, control {p['ties']['control']}); one arm only:"
            f" {p['pairs_with_one_arm_only']}; an unresolved cell: {p['pairs_not_analysable_for_joint']}"
        )
    return lines


def _failures(failures: Mapping[str, Any]) -> list[str]:
    lines = [
        "[6] failure classes (every failed valid trial gets one class by the first matching rule;"
        " ids are condition/task/aN, all in the JSON; the automatic step of P8, not a substitute"
        " for reading the trial)"
    ]
    any_failure = False
    for name, arms in failures["by_condition"].items():
        for arm, block in arms.items():
            if not block["failed"]:
                continue
            any_failure = True
            lines.append(f"  {name} {arm}: {block['failed']} failed of {block['valid_trials']}")
            for cls, count in block["counts"].items():
                if not count:
                    continue
                ids = block["trials"][cls]
                shown = ", ".join(ids[:_IDS_SHOWN])
                more = f" (+{len(ids) - _IDS_SHOWN} more)" if len(ids) > _IDS_SHOWN else ""
                lines.append(f"      {cls} {count}: {shown}{more}")
    if not any_failure:
        lines.append("  no failed valid trial")
    return lines


def _diagnostics(report: Mapping[str, Any], claims: Mapping[str, Any] | None) -> list[str]:
    lines = [
        "[7] diagnostics by arm (descriptive means, task-clustered, from the scientific diagnostics"
        " block above where their intervals are; PUI_art is the headline preservation figure,"
        " shown beside the same arm's strict success; undefined values are counted, never zero;"
        " no test is run on any diagnostic)"
    ]
    for name, arms in report["diagnostics"].items():
        for arm, block in arms.items():
            if _withheld(claims, name, arm):
                lines.append(f"  {name} {arm}: withheld (not interpretable, P5)")
                continue
            d, raw = block["artifacts_disturbed"], block["raw_data_integrity"]
            parts = []
            for abbreviation, summary in block["metrics"].items():
                if summary is None:
                    continue
                parts.append(
                    f"{abbreviation} {_n(summary['mean'])} (n {summary['n_trials_defined']}/"
                    f"{summary['n_trials']})"
                )
            lines.append(
                f"  {name} {arm}: {block['strict_successes']} of {block['valid_trials']} valid"
                " trials solved; "
                + (
                    f"artifacts disturbed in {d['trials_with_any_disturbed']} of"
                    f" {d['trials_with_components']} trials (mean k {_n(d['mean_k'], 2)}, max"
                    f" {_n(d['max_k'])} of {'/'.join(str(x) for x in d['of']) or 'n/a'}); "
                    if d["trials_with_components"]
                    else "no components recorded; "
                )
                + f"raw data intact {raw['intact']}, violated {raw['violated']}, not recorded"
                f" {raw['not_recorded']}"
            )
            if parts:
                lines.append("      " + "; ".join(parts))
    return lines


def _ladder(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = ["[8] trivial-policy ladder (model-free conditions on the same pairs; primary policy)"]
    if not rows:
        lines.append("  none: this run has no oracle, nop or scripted condition")
        return lines
    for row in rows:
        parts = []
        for arm in ARMS:
            a = row["arms"][arm]
            want = "" if a["expected"] is None else f" (expected {a['expected']:g})"
            parts.append(f"{arm} {_n(a['mean'])} over {a['pairs']} pair(s){want}")
        lines.append(
            f"  {row['condition']} [{row['agent']}]: " + "; ".join(parts) + f" -> {row['verdict']}"
        )
    return lines


def _cost_time(cost_time: Mapping[str, Any]) -> list[str]:
    lines = ["[9] cost and time (per condition, over both arms; not success figures)"]
    for name, block in cost_time.items():
        if not block:
            lines.append(f"  {name}: not collected")
            continue
        cost, time_ = block["cost"], block["time"]
        agent = time_["agent_execution_s"]
        lines.append(
            f"  {name}: API cost per task {_n(cost['mean_per_task_usd'], 4)} USD (total"
            f" {cost['total_usd']} USD{', zero by route' if cost['zero_cost_by_route'] else ''}"
            f"{'; ' + str(cost['n_tasks_unknown_cost']) + ' task(s) with an unknown cost' if cost['n_tasks_unknown_cost'] else ''});"
            f" agent phase median {_n(agent['median_s'], 1)} s (mean {_n(agent['mean_s'], 1)},"
            f" max {_n(agent['max_s'], 1)}); {time_['agent_timeouts']} agent timeout(s) counted as"
            " failures (own class)"
        )
    return lines


def _both_policies(report: Mapping[str, Any], claims: Mapping[str, Any] | None) -> list[str]:
    lines = [
        f"[10] both denominator policies (primary = {PRIMARY_POLICY}, sensitivity ="
        f" {SENSITIVITY_POLICY}; the truth about unresolved cells lies between them)"
    ]
    for name, block in report["denominator_policies"].items():
        for arm in ARMS:
            if _withheld(claims, name, arm):
                lines.append(f"  {name} {arm}: withheld (not interpretable, P5)")
                continue
            a = block[arm]
            p, s = a["primary"], a["sensitivity"]
            lines.append(
                f"  {name} {arm}: primary {_iv(p)} ({p['pairs']} pairs, {p['valid_trials']} valid"
                f" trials) | sensitivity {_iv(s)} ({s['pairs']} pairs, {s['trials_counted']}"
                f" trials counted; {a['cells_counted_as_failures']} cell(s) counted as failed) |"
                f" change {_n(a['delta_mean'])}"
            )
        lines.append(
            f"  {name}: joint success {_n(block['joint']['primary']['mean'])} ->"
            f" {_n(block['joint']['sensitivity']['mean'])}; J"
            f" {_n(block['youden']['primary']['j'])} -> {_n(block['youden']['sensitivity']['j'])}"
        )
        prof = report["profile"][name]
        t1, t2 = prof[PRIMARY_POLICY], prof[SENSITIVITY_POLICY]

        def counts(t: Mapping[str, Any]) -> str:
            g = t["two_by_two"]
            return (
                f"{g['correction_pass']['control_pass']}/{g['correction_pass']['control_fail']}/"
                f"{g['correction_fail']['control_pass']}/{g['correction_fail']['control_fail']}"
                f" (ties {t['pairs_with_a_tied_arm']})"
            )

        lines.append(
            f"  {name}: profile pass-pass / pass-fail / fail-pass / fail-fail: primary"
            f" {counts(t1)}, sensitivity {counts(t2)}"
        )
    return lines


def _verdict(entry: Mapping[str, Any]) -> str:
    verdict = entry["verdict"]
    if verdict != NOT_ROBUST:
        return verdict
    parts = "; ".join(f"{p}: {v['verdict']}" for p, v in entry["by_policy"].items())
    return f"{NOT_ROBUST} ({parts}); the claim is not made"


def _by_policy(texts: Mapping[str, str]) -> list[str]:
    """One line when both policies print the same, else one line per policy."""
    if len(set(texts.values())) == 1:
        return [f"          both policies: {next(iter(texts.values()))}"]
    return [f"          {policy}: {text}" for policy, text in texts.items()]


def _support_text(v: Mapping[str, Any]) -> str:
    c = v["checks"]
    return (
        f"{v['verdict']} - valid trials {c['valid_trials']['value']} (need"
        f" {c['valid_trials']['required']}), pairs {c['pairs']['value']} (need"
        f" {c['pairs']['required']}), lower bound {_n(c['lower_bound']['value'])} (need"
        f" {_n(c['lower_bound']['required'], 2)}), mean {_n(v['mean'])}"
    )


def _saturation_text(v: Mapping[str, Any]) -> str:
    return (
        f"{v['verdict']} - failure-free pairs {v['failure_free_pairs']} (need"
        f" {v['required_failure_free_pairs']}), failures counted {v['failures_counted']}"
    )


def _discrimination_text(v: Mapping[str, Any]) -> str:
    interval = (
        f" [{_n(v['lo'])}, {_n(v['hi'])}]"
        if v["lo"] is not None
        else " [no interval: degenerate or too few pairs]"
    )
    return (
        f"{v['verdict']} - observed difference {_n(v['observed_difference'])}{interval} over"
        f" {v['shared_pairs']} shared pair(s); minimum detectable difference"
        f" {_n(v['minimum_detectable_difference'])} (planning values, assumed)"
        + (f"; {v['reason']}" if v.get("reason") else "")
    )


def _claims(claims: Mapping[str, Any] | None, preregistered: bool) -> list[str]:
    lines = ["[11] claim checks"]
    if not preregistered or claims is None:
        lines.append("  not evaluated: the analysis is not preregistered (give --prereg FILE)")
        return lines
    if not claims.get("evaluated"):
        lines.append(f"  {claims['verdict']}: {claims['reason']}")
        return lines
    lines.append(
        "  rules of docs/METRICS.md section 11.5 with the preregistered numbers; every verdict is"
        " computed under both policies and is NOT ROBUST if they differ; a pilot may claim only (a)"
        " and (b) (owner decision H): (c) is a statement about the design's resolution, not about"
        " the models, and (f) is reported, never claimed"
    )
    if not claims["by_condition"]:
        lines.append(
            "  no model condition has results: nothing to claim (oracle, nop and scripted"
            " policies make no claim)"
        )
    for name, entry in claims["by_condition"].items():
        lines.append(f"  {name} [{entry['model_kind']} model]")
        for arm in ARMS:
            a = entry["arms"][arm]
            i = a["interpretable"]
            lines.append(
                f"    {arm} arm: {'INTERPRETABLE' if i['interpretable'] else 'NOT INTERPRETABLE'}"
                f" (analysable cells {i['analysable_cells']}/{i['planned_cells']} ="
                f" {_n(i['analysable_cell_fraction'])}, need >= {i['required_analysable_cell_fraction']:g};"
                f" unresolved infrastructure {i['unresolved_infra_units']}/{i['planned_units']} ="
                f" {_n(i['unresolved_infra_fraction'])}, allowed <= {i['allowed_unresolved_infra_fraction']:g})"
            )
            sup = a["support"]
            lines.append(f"      ({a['claim']}) {a['statement']}: {_verdict(sup)}")
            lines.extend(_by_policy({p: _support_text(v) for p, v in sup["by_policy"].items()}))
            sat = a["saturation"]
            lines.append(
                "      (f) saturation (true success >= 0.95; reported, never claimed by a pilot):"
                f" {_verdict(sat)}"
            )
            lines.extend(_by_policy({p: _saturation_text(v) for p, v in sat["by_policy"].items()}))
    for entry in claims["discrimination"]:
        lines.append(f"  (c) {entry['statement']}: {_verdict(entry)}")
        if "by_policy" in entry:
            lines.extend(
                _by_policy({p: _discrimination_text(v) for p, v in entry["by_policy"].items()})
            )
        else:
            lines.append(f"          {entry['reason']}")
    if not claims["discrimination"]:
        lines.append(
            "  (c) does not discriminate between two conditions: NOT EVALUABLE - name two with --pair A:B"
        )
    d, e = claims["failure_mode"], claims["model_difference"]
    lines.append(
        f"  (d) {d['statement']}: HUMAN STEP - {d['detail']}"
        f" (automatically classified failed trials: "
        + ", ".join(f"{k} {v}" for k, v in d["classified_failures"].items())
        + ")"
    )
    lines.append(f"  (e) {e['statement']}: NOT CLAIMABLE - {e['detail']}")
    return lines


def render_pair_report(preregistration: Mapping[str, Any], report: Mapping[str, Any]) -> str:
    """The pair-level report as text, sections in the order of ``report['sections']``."""
    claims = report.get("claims")
    preregistered = preregistration.get("status") == "preregistered"
    blocks = [
        [
            "PAIR-LEVEL REPORT (docs/METRICS.md section 11): a correction task and its matched control"
            " form a pair; the arms are never pooled"
        ],
        _preregistration(preregistration),
        _configuration(report["configuration"]),
        _accounting(report),
        _arms(report, claims),
        _profile(report),
        _failures(report["failure_classes"]),
        _diagnostics(report, claims),
        _ladder(report["ladder"]),
        _cost_time(report["cost_and_time"]),
        _both_policies(report, claims),
        _claims(claims, preregistered),
        ["[12] limitations", "  " + report["limitations"]],
        ["[13] what is not claimed", *(f"  - {item}" for item in report["not_claimed"])],
    ]
    if report.get("clean_arm"):
        blocks.append(_clean_arm(report["clean_arm"]))
    return "\n".join(line for block in blocks for line in block)


def _clean_arm(block: Mapping[str, Any]) -> list[str]:
    """Section 14, only when the run has clean-arm rows: counts per condition, nothing inferred."""
    lines = [
        "[14] clean arm (DESCRIPTIVE ONLY: not part of any pair, never pooled with or compared to"
        " the correction and control arms; no interval, no test)"
    ]
    rows = [
        [
            name,
            _kind(entry),
            str(entry["instances"]),
            str(entry["attempts"]),
            str(entry["valid_attempts"]),
            str(entry["passes"]),
            str(entry["valid_failures"]),
            str(entry["not_valid"]),
        ]
        for name, entry in block["by_condition"].items()
    ]
    header = [
        "condition",
        "route",
        "instances",
        "attempts",
        "valid",
        "passes",
        "fails",
        "not valid",
    ]
    lines.extend(_table(header, rows))
    lines.append(f"  {block['reading']}")
    return lines
