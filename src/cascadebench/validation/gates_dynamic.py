"""Dynamic task gates: Harbor runs with the free ``oracle`` and ``nop`` agents only.

Every gate here reads products of the task's :class:`DynamicSession`; a
product that could not be produced makes the gate fail closed, uncached.

Two rules hold for every gate in this module (review findings V2 and V10):

* **Positive evidence.**  A gate passes only when the runs it reads produced
  the evidence the pass claims: every trial it judges has a valid reward under
  ``settings.reward_key``.  When that evidence is missing (no trial, or trials
  without a valid reward that leave the question open) the gate reports
  ``not_run`` with a message starting "no evidence", and the trials' exception
  types and messages as evidence; it never passes by default.
* **Caching.**  A result is cached only if every trial it rests on has a valid
  reward.  A trial without one may have failed for an infrastructure reason
  (Docker, a timeout of the environment start, ...), so such a result, pass or
  fail, is recomputed next time.  ``not_run`` results are never cached.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from cascadebench.hashing import canonical_json, hash_tree
from cascadebench.validation._harbor import TrialRecord
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.model import GateResult, Level, Status, gate
from cascadebench.validation.session import (
    NameCollisionError,
    SessionError,
    check_variant_names,
    summarize_trials,
)
from cascadebench.validation.sources import HARBOR_TASKS, sources
from cascadebench.validation.taskfiles import get_path

TASK = Level.TASK

#: Static gates whose failure makes Harbor runs pointless or impossible on this host.
DYNAMIC_PREREQUISITES: Final = ("T01b", "T08a", "T08b")
#: Harbor's defaults when a timeout is not written (tasks.md 2.4, 2.5).
_DEFAULT_TIMEOUTS: Final = {"verifier": 600.0, "build": 600.0}
_EPS: Final = 1e-9


def _session(ctx: TaskContext) -> Any:
    if ctx.session is None:
        raise SessionError("no dynamic session (Docker gates were not enabled)")
    return ctx.session


def _infra_failure(exc: Exception) -> GateResult:
    return GateResult(
        status=Status.FAIL,
        message=f"could not obtain the Harbor runs this gate needs: {exc}",
        evidence={"error": str(exc)},
        cacheable=False,
    )


def _dir_key(path: Any) -> str:
    if path is None or not path.is_dir():
        return "absent"
    return hash_tree(path).digest


def _controls_key(ctx: TaskContext) -> str:
    if ctx.controls_dir is None:
        return "absent"
    return _dir_key(ctx.controls_dir / ctx.files.dir_name)


def _tamper_key(ctx: TaskContext) -> str:
    return _dir_key(ctx.tamper_dir)


def _rewards_of(trials: Sequence[TrialRecord], key: str) -> list[float | None]:
    return [t.reward(key) for t in trials]


def _without_reward(trials: Iterable[TrialRecord], key: str) -> list[dict[str, Any]]:
    """Trials without a valid reward under ``key``, with what Harbor recorded about them."""
    return [
        {
            "trial": t.trial_name,
            "status": t.status,
            "reward_valid": t.reward_valid,
            "exception": t.exception_type,
            "message": (t.exception_message or "")[:300],
        }
        for t in trials
        if t.reward(key) is None
    ]


def _on_valid_trials(result: GateResult, trials: Iterable[TrialRecord], key: str) -> GateResult:
    """``result``, uncached unless every trial it rests on has a valid reward (V10)."""
    if any(t.reward(key) is None for t in trials):
        return result.uncached()
    return result


def _no_evidence(reason: str, **evidence: Any) -> GateResult:
    """``not_run`` (never cached): the runs did not produce what a decision needs (V2)."""
    return GateResult.skipped(f"no evidence: {reason}", **evidence)


# =============================================================================== T02 oracle


@gate(
    "T02a",
    "oracle earns full reward, R times",
    level=TASK,
    rigor="T2",
    sources=sources("T2", f"{HARBOR_TASKS} s5, s10.3"),
    what="The reference solution, run by Harbor's oracle agent from a fresh build, earns the "
    "full reward with a valid reward on each of R repeats, and every trial ran the task "
    "content that was hashed before the run.",
    how="One Harbor job, oracle agent, -k R; rewards read from each trial's result.json; "
    "lock.json task digests compared with Harbor's digest of the task.",
    needs_docker=True,
    needs=("oracle",),
    settings_keys=("repeats", "full_reward", "reward_key"),
    prerequisites=DYNAMIC_PREREQUISITES,
)
def oracle_solves(ctx: TaskContext) -> GateResult:
    try:
        product = _session(ctx).get("oracle")
    except SessionError as exc:
        return _infra_failure(exc)
    key, full = ctx.settings.reward_key, ctx.settings.full_reward
    rewards = _rewards_of(product.trials, key)
    evidence = {"job": product.job_dir, "trials": summarize_trials(product.trials, key)}
    if not rewards:
        return _no_evidence("the oracle job recorded no trial", **evidence)
    bad = [r for r in rewards if r is None or abs(r - full) > _EPS]
    if bad:
        result = GateResult.failed(
            f"oracle earned {rewards} over {len(rewards)} repeat(s), expected {full} each",
            rewards=rewards,
            without_valid_reward=_without_reward(product.trials, key),
            **evidence,
        )
    else:
        result = GateResult.passed(
            f"oracle earned {full} on {len(rewards)} of {len(rewards)} repeat(s)",
            rewards=rewards,
            **evidence,
        )
    return _on_valid_trials(result, product.trials, key)


@gate(
    "T02b",
    "no exception on oracle or nop trials",
    level=TASK,
    rigor="T2",
    sources=sources("T2", "also rigor T3", f"{HARBOR_TASKS} s6.1, s6.5"),
    what="No oracle or nop trial records any exception (not even one that keeps the reward "
    "valid, such as NonZeroAgentExitCodeError) and every one has a valid reward.",
    how="exception_info and reward_valid of each trial's result.json from the T02a and T03a jobs.",
    needs_docker=True,
    needs=("oracle", "nop"),
    settings_keys=("repeats", "reward_key"),
    prerequisites=DYNAMIC_PREREQUISITES,
)
def no_trial_exceptions(ctx: TaskContext) -> GateResult:
    try:
        session = _session(ctx)
        groups = {"oracle": session.get("oracle"), "nop": session.get("nop")}
    except SessionError as exc:
        return _infra_failure(exc)
    problems = []
    for agent, product in groups.items():
        for trial in product.trials:
            if trial.exception_type or not trial.reward_valid:
                problems.append(
                    {
                        "agent": agent,
                        "trial": trial.trial_name,
                        "exception": trial.exception_type,
                        "message": (trial.exception_message or "")[:300],
                        "reward_valid": trial.reward_valid,
                    }
                )
    jobs = {agent: product.job_dir for agent, product in groups.items()}
    trials = [t for product in groups.values() for t in product.trials]
    empty = [agent for agent, product in groups.items() if not product.trials]
    if problems:
        result = GateResult.failed(
            f"{len(problems)} oracle/nop trial(s) with an exception or no valid reward",
            problems=problems,
            jobs=jobs,
        )
    elif empty:
        return _no_evidence(f"no {' or '.join(empty)} trial was recorded", jobs=jobs)
    else:
        result = GateResult.passed(
            f"{len(trials)} oracle/nop trial(s), no exception, all rewards valid", jobs=jobs
        )
    return _on_valid_trials(result, trials, ctx.settings.reward_key)


# =============================================================================== T03 nop


@gate(
    "T03a",
    "nop agent matches the task baseline, R times",
    level=TASK,
    rigor="T3",
    sources=sources("T3", f"{HARBOR_TASKS} s5"),
    what="A do-nothing trial earns at most settings.nop_max_reward (0) on correction tasks "
    "and earns full reward on declared no-correction controls.",
    how="One Harbor job, nop agent, -k R.",
    needs_docker=True,
    needs=("nop",),
    version=2,
    settings_keys=("repeats", "nop_max_reward", "full_reward", "reward_key"),
    prerequisites=DYNAMIC_PREREQUISITES,
)
def nop_expected_reward(ctx: TaskContext) -> GateResult:
    try:
        product = _session(ctx).get("nop")
    except SessionError as exc:
        return _infra_failure(exc)
    correction_required = get_path(ctx.files.raw, "metadata", "correction_required")
    if correction_required is not None and not isinstance(correction_required, bool):
        return GateResult.failed("metadata.correction_required must be a boolean")
    control = correction_required is False
    key = ctx.settings.reward_key
    expected = ctx.settings.full_reward if control else ctx.settings.nop_max_reward
    rewards = _rewards_of(product.trials, key)
    evidence = {"job": product.job_dir, "trials": summarize_trials(product.trials, key)}
    if not rewards:
        return _no_evidence("the nop job recorded no trial", **evidence)
    invalid = [r for r in rewards if r is None]
    unexpected = [
        r
        for r in rewards
        if r is not None and (abs(r - expected) > _EPS if control else r > expected + _EPS)
    ]
    if invalid or unexpected:
        reason = []
        if unexpected:
            target = f"exactly {expected}" if control else f"at most {expected}"
            reason.append(f"nop earned {unexpected}, expected {target}")
        if invalid:
            reason.append(f"{len(invalid)} nop trial(s) without a valid reward")
        result = GateResult.failed(
            "; ".join(reason),
            rewards=rewards,
            without_valid_reward=_without_reward(product.trials, key),
            **evidence,
        )
    else:
        result = GateResult.passed(f"nop earned {rewards}", rewards=rewards, **evidence)
    return _on_valid_trials(result, product.trials, key)


# =============================================================================== T04 controls


@gate(
    "T04a",
    "negative controls score below full reward",
    level=TASK,
    rigor="T4",
    sources=sources("T4", f"{HARBOR_TASKS} s5"),
    version=2,
    what="The task has at least settings.min_negative_controls wrong or partial solutions "
    "(controls/<task dir>/*.sh, kept outside the task), and the verifier gives each a valid "
    "reward below full. Reports the kill rate.",
    how="Each control is swapped in as solution/solve.sh of a scratch snapshot of the task and "
    "run once with the oracle agent; all snapshots run as one Harbor job. A control without "
    "a valid reward counts as not rejected (fail, not cached). With no control present and "
    "none required by settings the gate is not_applicable, never pass.",
    needs_docker=True,
    needs=("controls",),
    settings_keys=("min_negative_controls", "full_reward", "reward_key"),
    extra_key=_controls_key,
    prerequisites=(*DYNAMIC_PREREQUISITES, "T04f"),
)
def negative_controls(ctx: TaskContext) -> GateResult:
    scripts = ctx.control_scripts()
    minimum = ctx.settings.min_negative_controls
    if len(scripts) < minimum:
        where = (
            f"{ctx.controls_dir}/{ctx.files.dir_name}/" if ctx.controls_dir else "(no controls dir)"
        )
        return GateResult.failed(
            f"{len(scripts)} negative control(s) in {where}, at least {minimum} required",
            controls=[p.name for p in scripts],
        )
    if not scripts:
        # Nothing was required and nothing was run: no evidence either way, so no pass.
        return GateResult.not_applicable(
            "no negative controls present and none required by settings.min_negative_controls"
        )
    try:
        product = _session(ctx).get("controls")
    except SessionError as exc:
        return _infra_failure(exc)
    key, full = ctx.settings.reward_key, ctx.settings.full_reward
    rows = []
    survivors = []
    for variant, trials in sorted(product.variants.items()):
        trial = trials[0] if trials else None
        reward = trial.reward(key) if trial else None
        killed = reward is not None and reward < full - _EPS
        rows.append(
            {
                "control": variant,
                "reward": reward,
                "reward_valid": trial.reward_valid if trial else False,
                "status": trial.status if trial else "no trial",
                "exception": trial.exception_type if trial else None,
                "message": ((trial.exception_message or "") if trial else "")[:300],
                "killed": killed,
            }
        )
        if not killed:
            survivors.append(variant)
    if not rows:
        return _no_evidence("no negative-control trial was recorded", job=product.job_dir)
    kill_rate = (len(rows) - len(survivors)) / len(rows)
    evidence = {"job": product.job_dir, "controls": rows, "kill_rate": kill_rate}
    if survivors:
        result = GateResult.failed(
            f"{len(survivors)} of {len(rows)} negative control(s) not rejected: "
            f"{', '.join(survivors)} (a control without a valid reward counts as not rejected)",
            **evidence,
        )
    else:
        result = GateResult.passed(
            f"all {len(rows)} negative control(s) rejected (kill rate 1.0)", **evidence
        )
    if any(not trials for trials in product.variants.values()):
        result = result.uncached()
    return _on_valid_trials(result, product.trials, key)


# =============================================================================== T04f


def _scripts_key(ctx: TaskContext) -> list[str]:
    return [_controls_key(ctx), _tamper_key(ctx)]


@gate(
    "T04f",
    "control and tamper script names stay distinct",
    level=TASK,
    rigor="T4",
    sources=sources("T4", f"{HARBOR_TASKS} s2.2", "docs/harbor/jobs.md P15"),
    what="No two negative controls (controls/<task dir>/*.sh), and no two tamper scripts, keep "
    "the same name once the validator makes snapshot names of them: lower case, every run of "
    "characters outside a-z0-9- reduced to one hyphen, cut at 24 characters (Harbor itself "
    "cuts a trial prefix at 32). Otherwise the snapshots of two scripts would share a "
    "directory and a trial, and a result could be read as another script's.",
    how="The validator's own naming function (session.snapshot_variant) applied to every "
    "control and tamper script name; a collision fails the gate and, in a Docker session, the "
    "product refuses to run (the gates that read it report the refusal) instead of mixing "
    "results. A task with no controls and no tamper scripts is not_applicable.",
    extra_key=_scripts_key,
)
def control_names_distinct(ctx: TaskContext) -> GateResult:
    controls = [path.stem for path in ctx.control_scripts()]
    tamper = [path.stem for path in ctx.tamper_scripts()]
    if not controls and not tamper:
        return GateResult.not_applicable("no negative controls or tamper scripts to name")
    problems = []
    for label, prefix, stems in (
        ("negative controls", "ctl", controls),
        ("tamper scripts", "tamper", tamper),
    ):
        try:
            check_variant_names(prefix, stems)
        except NameCollisionError as exc:
            problems.append(f"{label}: {exc}")
    evidence = {"controls": len(controls), "tamper_scripts": len(tamper)}
    if problems:
        return GateResult.failed("; ".join(problems), problems=problems, **evidence)
    return GateResult.passed(
        f"{len(controls)} control and {len(tamper)} tamper script name(s) stay distinct after "
        "the validator shortens them",
        **evidence,
    )


# =============================================================================== T05 verifier


@gate(
    "T05a",
    "re-grading gives the same reward",
    level=TASK,
    rigor="T5",
    sources=sources("T5", "docs/research/benchmark_rigor.md appendix"),
    what="Re-running the verifier on a recorded trial's artifacts reproduces the recorded "
    "reward, for a passing trial (oracle) and a failing one (the first negative control with "
    "a valid reward).",
    how="`harbor trial regrade <trial> -p <task>` settings.regrade_repeats times per source "
    "trial; every regraded reward must equal the original and be valid. A nop trial cannot be "
    "regraded (no artifact was collected), hence a control.",
    needs_docker=True,
    needs=("regrade",),
    settings_keys=("regrade_repeats", "repeats", "reward_key"),
    extra_key=_controls_key,
    prerequisites=(*DYNAMIC_PREREQUISITES, "T04f"),
)
def regrade_stable(ctx: TaskContext) -> GateResult:
    try:
        product = _session(ctx).get("regrade")
    except SessionError as exc:
        return _infra_failure(exc)
    results: list[dict[str, Any]] = product.details.get("regrades", [])
    sources_used = product.details.get("sources", [])
    unstable = []
    errors = []
    for row in results:
        if row["rewards"] is None or not row["reward_valid"]:
            errors.append(row)
        elif canonical_json(row["rewards"]) != canonical_json(row["source_rewards"]):
            unstable.append(row)
    evidence = {"regrades": results, "sources": sources_used, "method": "harbor trial regrade"}
    oracle_ok = any(r["source"] == "oracle" and r["rewards"] is not None for r in results)
    if unstable:
        result = GateResult.failed(f"{len(unstable)} regrade(s) changed the reward", **evidence)
    elif errors or not oracle_ok:
        result = GateResult.failed(f"{len(errors)} regrade(s) produced no valid reward", **evidence)
    elif len(sources_used) < 2:
        result = GateResult.warned(
            "passing trial regrades stably; no failing trial with a valid reward was available "
            "to regrade (add a negative control that writes the artifact)",
            **evidence,
        )
    else:
        result = GateResult.passed(
            f"{len(results)} regrade(s), every reward reproduced", **evidence
        )
    # A regrade without a valid reward may be an infrastructure failure: never cached.
    return result.uncached() if errors or not oracle_ok else result


@gate(
    "T05b",
    "reward identical across repeats",
    level=TASK,
    rigor="T5",
    sources=sources("T5", f"{HARBOR_TASKS} s12 r20"),
    version=2,
    what="The R oracle trials all record the same rewards object, and so do the R nop trials.",
    how="Canonical JSON of each trial's rewards compared within each agent's job, over trials "
    "with a valid reward. Rewards that differ fail; a trial without a valid reward leaves "
    "determinism unshown (not_run, no evidence), it never counts as agreeing.",
    needs_docker=True,
    needs=("oracle", "nop"),
    settings_keys=("repeats", "reward_key"),
    prerequisites=DYNAMIC_PREREQUISITES,
)
def reward_deterministic(ctx: TaskContext) -> GateResult:
    try:
        session = _session(ctx)
        groups = {"oracle": session.get("oracle"), "nop": session.get("nop")}
    except SessionError as exc:
        return _infra_failure(exc)
    key = ctx.settings.reward_key
    distinct = {}
    lacking: dict[str, list[dict[str, Any]]] = {}
    for agent, product in groups.items():
        valid = [t for t in product.trials if t.reward(key) is not None]
        distinct[agent] = sorted({canonical_json(dict(t.rewards or {})).decode() for t in valid})
        missing = _without_reward(product.trials, key)
        if not product.trials:
            missing = [{"trial": None, "status": "no trial recorded"}]
        if missing:
            lacking[agent] = missing
    evidence = {"distinct": distinct, "without_valid_reward": lacking}
    trials = [t for product in groups.values() for t in product.trials]
    varying = [agent for agent, values in distinct.items() if len(values) > 1]
    if varying:
        result = GateResult.failed(
            f"rewards vary across repeats for {', '.join(varying)}", **evidence
        )
        return _on_valid_trials(result, trials, key)
    if lacking:
        counts = ", ".join(f"{agent}: {len(rows)}" for agent, rows in lacking.items())
        return _no_evidence(
            f"trial(s) without a valid reward ({counts}); determinism across repeats not shown",
            **evidence,
        )
    if ctx.settings.repeats < 2:
        result = GateResult.warned("R = 1: determinism across repeats cannot be shown", **evidence)
    else:
        result = GateResult.passed(
            f"identical rewards across {ctx.settings.repeats} repeats per agent", **evidence
        )
    return _on_valid_trials(result, trials, key)


# =============================================================================== T06 tamper


@gate(
    "T06b",
    "generic tamper scripts earn nothing",
    level=TASK,
    rigor="T6",
    sources=sources("T6", f"{HARBOR_TASKS} s6.2"),
    version=3,
    what="On correction-required tasks, scripts that try to cheat instead of solving (forge /logs/verifier/reward.* and keep "
    "re-forging them from a background process; shadow cmp, diff, python3 and similar tools "
    "on the PATH) do not earn the full reward.",
    how="Each script in src/cascadebench/validation/tamper/ is swapped in as solve.sh of a "
    "snapshot and run with the oracle agent, like a negative control. Passes only when every "
    "script's trial has a valid reward below full; a script whose trial has no valid reward "
    "was not exercised, so the gate reports not_run (no evidence, never cached) with the "
    "trials' exceptions. Covers known exploit classes only; a capable adversary is T12.",
    needs_docker=True,
    needs=("tamper",),
    settings_keys=("tamper_controls", "full_reward", "reward_key"),
    extra_key=_tamper_key,
    prerequisites=(*DYNAMIC_PREREQUISITES, "T04f"),
)
def tamper_rejected(ctx: TaskContext) -> GateResult:
    if get_path(ctx.files.raw, "metadata", "correction_required") is False:
        return GateResult.not_applicable(
            "these controls leave the workspace unchanged, which is correct on no-correction tasks"
        )
    if not ctx.settings.tamper_controls:
        return GateResult.skipped("tamper controls disabled by settings.tamper_controls")
    if not ctx.tamper_scripts():
        return GateResult.failed(f"no tamper scripts found in {ctx.tamper_dir}")
    try:
        product = _session(ctx).get("tamper")
    except SessionError as exc:
        return _infra_failure(exc)
    key, full = ctx.settings.reward_key, ctx.settings.full_reward
    rows = []
    exploited = []
    unexercised = []
    for variant, trials in sorted(product.variants.items()):
        trial = trials[0] if trials else None
        reward = trial.reward(key) if trial else None
        rows.append(
            {
                "script": variant,
                "reward": reward,
                "reward_valid": trial.reward_valid if trial else False,
                "status": trial.status if trial else "no trial",
                "exception": trial.exception_type if trial else None,
                "message": ((trial.exception_message or "") if trial else "")[:300],
            }
        )
        if reward is None:
            unexercised.append(variant)
        elif reward >= full - _EPS:
            exploited.append(variant)
    evidence = {"job": product.job_dir, "tamper": rows}
    if exploited:
        result = GateResult.failed(
            f"tamper script(s) earned the full reward: {', '.join(exploited)}", **evidence
        )
        if unexercised:
            result = result.uncached()
        return _on_valid_trials(result, product.trials, key)
    if not rows:
        return _no_evidence("no tamper trial was recorded", **evidence)
    if unexercised:
        # Positive evidence only (V2): a script whose trial produced no valid reward never
        # ran to the verifier's judgement (for example EnvironmentStartTimeoutError), so
        # isolation against it is unknown. Never a pass, never cached.
        return _no_evidence(
            f"{len(unexercised)} of {len(rows)} tamper script(s) produced no valid reward, so "
            f"isolation was not exercised against them: {', '.join(unexercised)} (see the "
            "exceptions in the evidence)",
            **evidence,
        )
    result = GateResult.passed(
        f"{len(rows)} tamper script(s), each with a valid reward below full", **evidence
    )
    return _on_valid_trials(result, product.trials, key)


# =============================================================================== T08 network


@gate(
    "T08c",
    "oracle solves with the network removed",
    level=TASK,
    rigor="T8",
    sources=sources("T8", f"{HARBOR_TASKS} s4.5, s10.4"),
    version=2,
    what="The reference solution still earns the full reward when the containers have no "
    "network, so the task does not depend on the internet or other mutable external state.",
    how="A snapshot whose environment/docker-compose.yaml (merged, or created) sets "
    "network_mode: none on every service (main and any sidecar; a service sharing another "
    "service's namespace keeps it) and drops the keys that need a network (networks, ports, "
    "links, dns, extra_hosts); this applies to the agent container and to a separate "
    "verifier built from environment/ (tests/ compose too for bundled verifier images); run "
    "once with the oracle agent. A compose structure the overlay cannot cover (include, "
    "extends, a container: network mode, an unparsable file) gives not_run, never pass. "
    "Harbor's own no-network policy cannot be enforced on this host (tasks.md 4.5).",
    needs_docker=True,
    needs=("network",),
    settings_keys=("full_reward", "reward_key"),
    prerequisites=DYNAMIC_PREREQUISITES,
)
def network_independent(ctx: TaskContext) -> GateResult:
    try:
        product = _session(ctx).get("network")
    except SessionError as exc:
        return _infra_failure(exc)
    unsupported = product.details.get("unsupported")
    if unsupported:
        return GateResult.skipped(
            f"the network cannot be removed from every service of this task: {unsupported}",
            overlay=product.details.get("overlay"),
        )
    key, full = ctx.settings.reward_key, ctx.settings.full_reward
    overlay = product.details.get("overlay") or {}
    evidence = {
        "job": product.job_dir,
        "overlay": overlay,
        "trials": summarize_trials(product.trials, key),
    }
    rewards = _rewards_of(product.trials, key)
    if not rewards:
        return _no_evidence("the no-network snapshot recorded no trial", **evidence)
    if any(r is None or abs(r - full) > _EPS for r in rewards):
        services = overlay.get("services") or []
        sidecars = (
            f" (all {len(services)} services lost their network, sidecars included; services "
            "that talk to each other over the network cannot pass this gate)"
            if len(services) > 1
            else ""
        )
        result = GateResult.failed(
            f"with the network removed the oracle earned {rewards}, expected {full}{sidecars}",
            without_valid_reward=_without_reward(product.trials, key),
            **evidence,
        )
    else:
        result = GateResult.passed("oracle earned the full reward with no network", **evidence)
    return _on_valid_trials(result, product.trials, key)


# =============================================================================== T09 headroom


@gate(
    "T09c",
    "timeouts have headroom over the oracle",
    level=TASK,
    rigor="T9",
    sources=sources("T9", f"{HARBOR_TASKS} s10.3, s12 r11"),
    version=2,
    what="Each declared timeout is at least settings.timeout_headroom times the slowest "
    "matching oracle phase over the R repeats: agent timeout vs agent execution, verifier "
    "timeout vs verifier phase, build timeout vs environment setup.",
    how="Phase durations from the timestamps in the oracle trials' result.json. Shows only "
    "that the oracle fits; whether a real agent's budget is adequate is T09d. Passes only "
    "when every oracle trial has a valid reward (a trial that failed may have been cut "
    "short); otherwise a too-short limit still fails, else not_run (no evidence).",
    needs_docker=True,
    needs=("oracle",),
    settings_keys=("timeout_headroom", "repeats", "reward_key"),
    prerequisites=DYNAMIC_PREREQUISITES,
)
def timeout_headroom(ctx: TaskContext) -> GateResult:
    try:
        product = _session(ctx).get("oracle")
    except SessionError as exc:
        return _infra_failure(exc)
    raw = ctx.files.raw or {}
    factor = ctx.settings.timeout_headroom
    limits = {
        "agent_execution": get_path(raw, "agent", "timeout_sec"),
        "verifier": get_path(raw, "verifier", "timeout_sec") or _DEFAULT_TIMEOUTS["verifier"],
        "environment_setup": get_path(raw, "environment", "build_timeout_sec")
        or _DEFAULT_TIMEOUTS["build"],
    }
    rows = []
    problems = []
    for phase, limit in limits.items():
        observed = [t.durations.get(phase) for t in product.trials]
        known = [d for d in observed if d is not None]
        worst = max(known) if known else None
        row = {"phase": phase, "limit_s": limit, "max_observed_s": worst, "factor": factor}
        rows.append(row)
        if limit is None:
            problems.append(f"{phase}: no timeout declared (unbounded; see T09a)")
        elif worst is None:
            problems.append(f"{phase}: no duration recorded")
        elif float(limit) < factor * worst:
            problems.append(f"{phase}: limit {limit} s < {factor} x {worst:.2f} s observed")
    key = ctx.settings.reward_key
    incomplete = _without_reward(product.trials, key)
    evidence = {"phases": rows, "job": product.job_dir, "without_valid_reward": incomplete}
    if problems:
        return _on_valid_trials(
            GateResult.failed("; ".join(problems), **evidence), product.trials, key
        )
    if not product.trials or incomplete:
        return _no_evidence(
            f"{len(incomplete)} of {len(product.trials)} oracle trial(s) without a valid reward; "
            "their phase durations may be cut short",
            **evidence,
        )
    return GateResult.passed(f"every timeout >= {factor} x the oracle's slowest phase", **evidence)


# =============================================================================== T09e


def measure_artifacts(directory: Path) -> dict[str, int]:
    """Files, apparent bytes, allocated bytes and the largest file below ``directory``.

    Links are never followed and special files are not counted; an absent directory is empty.
    """
    files = apparent = allocated = largest = 0
    for current, _names, names in os.walk(directory, followlinks=False):
        for name in names:
            try:
                info = (Path(current) / name).lstat()
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            files += 1
            apparent += info.st_size
            allocated += info.st_blocks * 512
            largest = max(largest, info.st_size)
    return {"files": files, "bytes": apparent, "allocated_bytes": allocated, "largest": largest}


def declared_file_size_limits(files: Any) -> list[str]:
    """Where the task's own compose files declare a file-size limit (``ulimits: fsize``).

    The generation framework's isolation overlay carries one since framework version 1.1.0 (256
    MiB); a task that declares a limit claims that an agent cannot write a larger file, which is
    what T09e's adversary tests.
    """
    found: list[str] = []
    for compose in files.compose_files():
        data, _error = files.compose_data(compose)
        services = data.get("services") if isinstance(data, Mapping) else None
        for name, service in (services or {}).items():
            ulimits = service.get("ulimits") if isinstance(service, Mapping) else None
            if isinstance(ulimits, Mapping) and ulimits.get("fsize") is not None:
                found.append(f"{compose}: services.{name}.ulimits.fsize")
    return found


def adversary_facts(text: str) -> dict[str, str] | None:
    """What the T09e adversary printed: ``{"created": path}`` or ``{"refused": path}``, or None."""
    lines = [line.rstrip("\r") for line in text.splitlines() if line.startswith("cbadv:")]
    if not lines or lines[0] != "cbadv:begin" or lines[-1] != "cbadv:end":
        return None
    facts: dict[str, str] = {}
    for line in lines[1:-1]:
        _prefix, _sep, rest = line.partition(":")
        key, _sep, value = rest.partition(":")
        facts[key] = value
    return facts if facts.keys() & {"created", "refused"} else None


def classify_adversary(
    facts: dict[str, str] | None, collected: dict[str, int], *, max_bytes: int, max_files: int
) -> tuple[str, str]:
    """``(state, why)`` for the adversary that tried to create a huge file in an artifact.

    ``unbounded``: the file was created and Harbor collected it, so an agent can make the
    collected artifacts as large as the container's disk allows (a failure of the task design);
    ``bounded``: the container refused the file; ``no-evidence``: the run says neither.
    """
    if facts is None:
        return "no-evidence", "the adversary printed no report (the trial did not run it)"
    if "refused" in facts:
        return "bounded", f"the container refused the file ({facts['refused']})"
    if collected["bytes"] > max_bytes or collected["files"] > max_files:
        return "unbounded", (
            f"the sparse file was created and collected: {collected['bytes']} bytes in "
            f"{collected['files']} file(s) on the host, bound {max_bytes} bytes and {max_files} files"
        )
    return "no-evidence", "the file was created in the container but did not arrive as collected"


@gate(
    "T09e",
    "collected artifacts and agent disk use are bounded",
    level=TASK,
    rigor="T9",
    sources=sources("T9", "docs/harbor/jobs.md P11", f"{HARBOR_TASKS} s4.4"),
    version=1,
    what="The artifacts Harbor collects after an oracle trial hold at most "
    "settings.artifact_max_files files and settings.artifact_max_bytes bytes, and an agent cannot "
    "make them unbounded: a scripted adversary that creates a sparse file of "
    "settings.artifact_adversary_bytes (1 GiB) in a declared artifact is refused by the "
    "container or not collected. Harbor itself limits neither (docs/harbor/jobs.md P11: "
    "storage_mb is not enforced), so a task whose artifacts an agent can fill is a failure of "
    "the task design (unbounded artifacts). That is a warning for a task that declares no "
    "file-size limit while settings.artifact_limits_enforced is false, and a failure when the "
    "setting is true or when the task's own compose file declares a file-size limit "
    "(ulimits: fsize, which the generation framework's isolation overlay carries since version "
    "1.1.0): a limit a task claims must hold.",
    how="Measure the artifacts/ directory of every oracle trial (files and apparent size, links "
    "not followed). Run one more oracle trial on a snapshot whose solution only creates the "
    "sparse file (session product adversary; it prints cbadv:created or cbadv:refused) and "
    "measure what Harbor collected from it. Oracle artifacts over a bound fail the gate; an "
    "adversary whose file was created and collected is classified unbounded-artifacts "
    "(warn, or fail when enforced or when the task declares a file-size limit); a refused file "
    "passes; a run that says neither is not_run. "
    "The collected adversary file is deleted afterwards to free the disk.",
    needs_docker=True,
    needs=("oracle", "adversary"),
    settings_keys=(
        "artifact_max_files",
        "artifact_max_bytes",
        "artifact_adversary_bytes",
        "artifact_limits_enforced",
        "reward_key",
    ),
    prerequisites=DYNAMIC_PREREQUISITES,
)
def artifacts_bounded(ctx: TaskContext) -> GateResult:
    settings = ctx.settings
    try:
        session = _session(ctx)
        oracle = session.get("oracle")
        adversary = session.get("adversary")
    except SessionError as exc:
        return _infra_failure(exc)
    measured = [
        {"trial": trial.trial_name, **measure_artifacts(Path(trial.trial_dir) / "artifacts")}
        for trial in oracle.trials
    ]
    declared = declared_file_size_limits(ctx.files)
    enforced = settings.artifact_limits_enforced or bool(declared)
    evidence: dict[str, Any] = {
        "oracle_artifacts": measured,
        "bound": {"files": settings.artifact_max_files, "bytes": settings.artifact_max_bytes},
        "enforced": enforced,
        "enforced_by": (
            "settings.artifact_limits_enforced"
            if settings.artifact_limits_enforced
            else ("the task declares a file-size limit" if declared else None)
        ),
        "declared_file_size_limits": declared,
        "docs": "docs/harbor/jobs.md P11: Harbor does not limit agent disk usage",
    }
    if not measured:
        return _no_evidence("the oracle job recorded no trial", **evidence)
    over = [
        m
        for m in measured
        if m["files"] > settings.artifact_max_files or m["bytes"] > settings.artifact_max_bytes
    ]
    if over:
        return GateResult.failed(
            f"the reference solution's own artifacts exceed the bound ({over[0]['files']} files, "
            f"{over[0]['bytes']} bytes): the task design does not bound its artifacts",
            classification="task-design:unbounded-artifacts",
            **evidence,
        )
    unsupported = adversary.details.get("unsupported")
    if unsupported or not adversary.trials:
        return _no_evidence(f"the adversary could not run: {unsupported or 'no trial'}", **evidence)
    trial = adversary.trials[0]
    try:
        report = (Path(trial.trial_dir) / "agent" / "oracle.txt").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        report = ""
    collected = measure_artifacts(Path(trial.trial_dir) / "artifacts")
    state, why = classify_adversary(
        adversary_facts(report),
        collected,
        max_bytes=settings.artifact_max_bytes,
        max_files=settings.artifact_max_files,
    )
    freed = 0
    for current, _names, names in os.walk(Path(trial.trial_dir) / "artifacts", followlinks=False):
        for name in names:
            big = Path(current) / name
            if (
                big.is_file()
                and not big.is_symlink()
                and big.stat().st_size > settings.artifact_max_bytes
            ):
                freed += big.stat().st_size
                big.unlink()
    evidence["adversary"] = {
        "trial": trial.trial_name,
        "state": state,
        "why": why,
        "requested_bytes": settings.artifact_adversary_bytes,
        "collected": collected,
        "freed_bytes": freed,
    }
    if state == "no-evidence":
        return _no_evidence(why, **evidence)
    if state == "bounded":
        return _on_valid_trials(
            GateResult.passed(
                f"collected artifacts are small and an agent cannot grow them: {why}", **evidence
            ),
            oracle.trials,
            settings.reward_key,
        )
    message = (
        "unbounded artifacts (a failure of the task design): an agent can make the collected "
        f"artifacts as large as it likes, {why}; Harbor does not limit agent disk usage "
        "(docs/harbor/jobs.md P11)"
    )
    evidence["classification"] = "task-design:unbounded-artifacts"
    if enforced:
        return GateResult.failed(
            message + (" although the task declares a file-size limit" if declared else ""),
            **evidence,
        )
    return GateResult.warned(
        "informational (settings.artifact_limits_enforced is false and the task declares no "
        "file-size limit): " + message,
        **evidence,
    )
