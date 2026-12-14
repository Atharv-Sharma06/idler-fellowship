"""Gates that run the trusted solution and the trusted scorer against each other.

All of them need the artifact-scorer contract (``artifacts.py``) and run on the host, uncached:

``T04b``  leaving the artifacts the solution changes in their stale (original) state is detected;
``T04c``  modifying something the solution leaves alone is detected;
``T04e``  updating an artifact with a wrong value (one changed token edited) is detected;
``T04d``  the negative controls of the task are rejected, and the metrics explain why;
``T11c``  the expected values agree with an independent recomputation (``independent.py``).

A scorer is judged on what it *says* as well as on the reward: the research specification
(section 4) defines metrics such as the stale artifact rate and the unnecessary modification
rate, and a defective submission must move the metric that names its defect, so that a failure
can be explained.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from cascadebench.validation import independent
from cascadebench.validation.artifacts import (
    STALE_SIGNALS,
    UNNECESSARY_SIGNALS,
    WRONG_UPDATE_SIGNALS,
    Contract,
    Prepared,
    Score,
    detect_contract,
    diff_workspaces,
    moved_signals,
    names_workspace_variable,
    prepare_workspaces,
    relative_files,
    run_script,
    scan_workspace,
    score_directory,
    scratch_dir,
)
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.edits import changed_token_edits, plan_all_edits, preserved_lines
from cascadebench.validation.free_text import LinePolicy, Replace, Skip, policy_for
from cascadebench.validation.model import GateResult, Level, gate
from cascadebench.validation.scratch import Scratch
from cascadebench.validation.scratch import resolve as resolve_scratch
from cascadebench.validation.sources import sources
from cascadebench.validation.taskfiles import get_path

_EPS = 1e-9
#: T04c edits every eligible line, at most this many per artifact (evenly thinned out beyond
#: that, always keeping the first and the last) and this many in all.  Version 1 edited the first
#: and the last numeric line of each artifact (at most 24 edits in all), so a scorer that was
#: blind to any other line passed.
_EDITS_PER_ARTIFACT = 80
_MAX_EDIT_CASES = 800


_NONE: tuple[None, None, None, Scratch] = (None, None, None, Scratch())


def _prepare(
    ctx: TaskContext, work: Path
) -> tuple[Contract | None, Prepared | None, Score | None, Scratch, GateResult | None]:
    """The contract, the prepared workspaces, the perfect score and the verified scratch paths.

    Or the gate result to return instead.  The scratch paths (``scratch.py``) are what the task
    declares in ``tests/scratch.json`` once the declaration has passed its checks; they are no
    artifacts of the gates below.  A task without the declaration has none.
    """
    contract = detect_contract(ctx.root)
    if not contract.applicable:
        return (
            *_NONE,
            GateResult.not_applicable("task does not use the artifact-scorer contract"),
        )
    if contract.problem:
        return *_NONE, GateResult.failed(contract.problem).uncached()
    settings = ctx.settings
    prepared = prepare_workspaces(contract, work, timeout_s=settings.scorer_timeout_sec)
    if prepared.error:
        return *_NONE, GateResult.skipped(f"no evidence: {prepared.error}")
    if prepared.problem or prepared.solved is None or prepared.baseline is None:
        return (
            *_NONE,
            GateResult.failed(prepared.problem or "no solved workspace").uncached(),
        )
    perfect = score_directory(
        contract.scorer,
        prepared.solved,
        work=work,
        reward_key=settings.reward_key,
        timeout_s=settings.scorer_timeout_sec,
    )
    if perfect.error or perfect.reward is None or abs(perfect.reward - settings.full_reward) > _EPS:
        return (
            *_NONE,
            GateResult.failed(
                "the trusted scorer did not award full reward to the trusted solution",
                scorer_error=perfect.error,
                reward=perfect.reward,
            ).uncached(),
        )
    scratch, refused = resolve_scratch(
        ctx, contract.scorer, prepared.baseline, prepared.solved, work
    )
    if refused is not None:
        return *_NONE, refused
    return contract, prepared, perfect, scratch, None


def _with_scratch(evidence: dict[str, Any], scratch: Scratch) -> dict[str, Any]:
    """``evidence`` plus the verified scratch declaration, when the task has one."""
    return {**evidence, "scratch": scratch.evidence} if scratch.evidence is not None else evidence


def _candidate(solved: Path, work: Path, label: str, name: str, content: bytes) -> Path:
    """A copy of ``solved`` with one artifact replaced."""
    directory = work / f"candidate-{label}"
    shutil.copytree(solved, directory, symlinks=True)
    (directory / name).write_bytes(content)
    return directory


def _judge(
    ctx: TaskContext,
    score: Score,
    perfect: Score,
    signals: dict[str, int],
) -> tuple[list[str], str | None]:
    """``(moved metrics, problem)`` for one defective candidate."""
    if score.error or score.reward is None:
        return [], f"the scorer failed on it: {score.error}"
    ceiling = ctx.settings.nop_max_reward
    if score.reward > ceiling + _EPS:
        return [], f"earned reward {score.reward}, more than the {ceiling} allowed for a defect"
    if score.metrics is None:
        return [], "reward withheld but the scorer reports no metrics that could explain why"
    moved = moved_signals(perfect.metrics, score.metrics, signals)
    if not moved:
        return moved, "reward withheld but no documented " + "/".join(signals) + " metric moved"
    return moved, None


def _named_metric(perfect: Score, moved: list[str], name: str, when: str) -> str | None:
    """A scorer that publishes the metric ``name`` must move it for the defect that names it.

    Any one of several documented metrics falling explains a failure (``_judge``), but a scorer
    that reports ``stale_artifact_rate`` and never raises it for a stale artifact is wrong in
    the one place that metric exists for.  A scorer that does not publish the metric is not
    asked for it (the other documented metrics must explain the failure).
    """
    published = (perfect.metrics or {}).get(name)
    if isinstance(published, bool) or not isinstance(published, (int, float)):
        return None
    if name in moved:
        return None
    return f"the scorer publishes {name}, but it did not move {when}"


# =============================================================================== T04b


@gate(
    "T04b",
    "stale downstream artifacts are detected",
    level=Level.TASK,
    rigor="T4",
    sources=sources("T4"),
    what="Leaving the artifacts that the reference solution changes in their stale (original) "
    "state, all together or exactly one at a time, earns no credit (at most "
    "settings.nop_max_reward) and moves a documented staleness metric (stale artifact rate, "
    "correction propagation completeness or end-to-end consistency).",
    how="Run the trusted solution on a copy of environment/workspace. Score the solved "
    "workspace (it must earn full reward), the untouched baseline, and the solved workspace with "
    "one changed artifact reverted to its baseline bytes, for each changed artifact. A scorer "
    "that publishes stale_artifact_rate must raise it for the submission that leaves every artifact "
    "stale, whatever other metric also moves. A correction task whose solution changes nothing fails; a task with no "
    "correction is not_applicable. Artifacts are named by relative path (nested workspaces). "
    "Never cached. "
    "Files the task declares scratch in tests/scratch.json "
    "(src/cascadebench/validation/scratch.py) are no artifacts once the declaration is "
    "verified (only cache/ may be declared; no declared path may be a program or named in the "
    "instruction or task.toml; every perturbation of a declared path, in the solved workspace "
    "and the baseline, must leave the scorer's reward and metrics unchanged); a declaration "
    "that fails a check fails the gate.",
    version=3,
    settings_keys=("reward_key", "full_reward", "nop_max_reward", "scorer_timeout_sec"),
)
def stale_artifacts_detected(ctx: TaskContext) -> GateResult:
    settings = ctx.settings
    with scratch_dir(ctx.work_dir, "stale-check-") as temp:
        work = Path(temp)
        contract, prepared, perfect, scratch, early = _prepare(ctx, work)
        if early is not None:
            return early
        assert contract is not None and prepared is not None and perfect is not None
        assert prepared.baseline is not None and prepared.solved is not None
        changed, _unchanged = diff_workspaces(prepared.baseline, prepared.solved)
        changed = scratch.artifacts(changed)
        required = get_path(ctx.files.raw, "metadata", "correction_required")
        if not changed:
            if required is True:
                return GateResult.failed(
                    "the task declares a required correction but the reference solution "
                    "changes no artifact"
                ).uncached()
            return GateResult.not_applicable(
                "the reference solution changes no artifact: nothing can go stale"
            )
        candidates: list[tuple[str, Path]] = [("all-artifacts-stale", prepared.baseline)]
        for index, name in enumerate(changed):
            candidates.append(
                (
                    f"{name}:stale",
                    _candidate(
                        prepared.solved,
                        work,
                        f"stale{index}",
                        name,
                        (prepared.baseline / name).read_bytes(),
                    ),
                )
            )
        rows: list[dict[str, Any]] = []
        problems: list[str] = []
        for label, path in candidates:
            score = score_directory(
                contract.scorer,
                path,
                work=work,
                reward_key=settings.reward_key,
                timeout_s=settings.scorer_timeout_sec,
            )
            moved, problem = _judge(ctx, score, perfect, STALE_SIGNALS)
            if problem is None and label == "all-artifacts-stale":
                # Only the submission that leaves every artifact stale: the register, the source
                # of the correction, is not a downstream artifact, so reverting it alone need not
                # raise a rate that counts downstream artifacts.
                problem = _named_metric(
                    perfect, moved, "stale_artifact_rate", "when every artifact was left stale"
                )
            rows.append({"case": label, "reward": score.reward, "moved_metrics": moved})
            if problem:
                problems.append(f"{label}: {problem}")
    evidence = _with_scratch(
        {"changed_artifacts": changed, "cases": rows, "perfect_metrics": perfect.metrics}, scratch
    )
    if problems:
        return GateResult.failed(
            f"{len(problems)} of {len(rows)} stale submissions were not detected and explained",
            problems=problems,
            **evidence,
        ).uncached()
    return GateResult.passed(
        f"{len(rows)} stale submissions earned no credit and moved a staleness metric", **evidence
    ).uncached()


# =============================================================================== T04c


def _modifications(
    prepared: Prepared,
    changed: list[str],
    unchanged: list[str],
    policy: LinePolicy | None = None,
    free: list[dict[str, Any]] | None = None,
) -> tuple[list[tuple[str, str, bytes, dict[str, Any]]], list[dict[str, str]]]:
    """``(artifact, kind, new content, detail)`` for every planned edit, and what was skipped.

    ``policy`` is the family's reading of its published free text (``free_text.py``): a line it
    leaves free is not edited and is listed in ``free``; a line it judges by another property
    gets that property's edit.  Without a policy every preserved line is judged.
    """
    assert prepared.baseline is not None and prepared.solved is not None
    plans: list[tuple[str, str, bytes, dict[str, Any]]] = []
    skipped: list[dict[str, str]] = []
    # Share the overall cap among the artifacts, so that a task with many artifacts is thinned out
    # evenly instead of losing the last ones to the cut at the end.
    per_artifact = max(
        8, min(_EDITS_PER_ARTIFACT, _MAX_EDIT_CASES // max(1, len(changed) + len(unchanged)))
    )
    for name in [*unchanged, *changed]:
        kind = "unaffected-artifact" if name in unchanged else "unchanged-line-of-affected-artifact"
        try:
            solved = (prepared.solved / name).read_bytes().decode("utf-8")
            baseline = (prepared.baseline / name).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            skipped.append({"artifact": name, "reason": "not UTF-8 text"})
            continue
        # an unchanged artifact: every line is preserved; a changed one: only the lines that the
        # alignment with the baseline keeps in place (version 5; version 4 kept any line whose text
        # occurred anywhere in the baseline, so a changed line equal to another, unchanged one of
        # the baseline was edited as if it were preserved)
        preserved = None if name in unchanged else preserved_lines(baseline, solved)
        edits = plan_all_edits(solved, preserved=preserved, limit=per_artifact)
        if not edits:
            skipped.append({"artifact": name, "reason": "no line with a number or a long word"})
            continue
        for number, edit in enumerate(edits):
            lines = solved.split("\n")
            after, rule = edit.after, None
            verdict = policy(name, lines, edit.index) if policy is not None else None
            if isinstance(verdict, Skip):
                if free is not None:
                    free.append(
                        {
                            "artifact": name,
                            "line": edit.index + 1,
                            "text": edit.before[:80],
                            "rule": verdict.reason,
                        }
                    )
                continue
            if isinstance(verdict, Replace):
                after, rule = verdict.after, verdict.reason
            lines[edit.index] = after
            detail: dict[str, Any] = {
                "line": edit.index + 1,
                "edit": number,
                "before": edit.before[:80],
                "after": after[:80],
            }
            if rule:
                detail["rule"] = rule
            plans.append((name, kind, "\n".join(lines).encode("utf-8"), detail))
    return plans[:_MAX_EDIT_CASES], skipped


@gate(
    "T04c",
    "unnecessary modifications are detected",
    level=Level.TASK,
    rigor="T4",
    sources=sources("T4"),
    what="Changing the meaning of a line that the reference solution leaves alone, in an "
    "artifact it does not change or in one it does, earns no credit (at most "
    "settings.nop_max_reward) and moves a documented preservation metric (unnecessary "
    "modification rate or preservation of unaffected information).",
    how="Run the trusted solution on a copy of environment/workspace, confirm full reward, then "
    "score the solved workspace with one preserved line edited (the last number tripled and "
    "increased by seven, or the first letter of a long word changed; src/cascadebench/"
    "validation/edits.py). A line of an artifact that the solution changes is preserved when "
    "the line-by-line alignment of the solution with the baseline (difflib, no junk heuristic) "
    "keeps it in place, not merely when its text occurs somewhere in the baseline: every such "
    "line of every artifact, at most 80 per artifact (evenly "
    "thinned out beyond that, always with the first and the last) and 800 in all. A family whose "
    "published rules leave some text free (src/cascadebench/validation/free_text.py: the "
    "fertilizer-pipeline workspace's comments, headings and digit-free prose) has those lines "
    "listed in the evidence and not edited, or edited by the property its rules judge (a digit "
    "in digit-free prose); every other family is strict. Nested workspaces are walked by relative "
    "path. Passes only when at least one edit was scored and every one is detected and "
    "explained. Never cached. "
    "Files the task declares scratch in tests/scratch.json "
    "(src/cascadebench/validation/scratch.py) are no artifacts once the declaration is "
    "verified (only cache/ may be declared; no declared path may be a program or named in the "
    "instruction or task.toml; every perturbation of a declared path, in the solved workspace "
    "and the baseline, must leave the scorer's reward and metrics unchanged); a declaration "
    "that fails a check fails the gate.",
    version=5,
    settings_keys=("reward_key", "full_reward", "nop_max_reward", "scorer_timeout_sec"),
)
def unnecessary_modifications_detected(ctx: TaskContext) -> GateResult:
    settings = ctx.settings
    with scratch_dir(ctx.work_dir, "modification-check-") as temp:
        work = Path(temp)
        contract, prepared, perfect, scratch, early = _prepare(ctx, work)
        if early is not None:
            return early
        assert contract is not None and prepared is not None and perfect is not None
        assert prepared.baseline is not None and prepared.solved is not None
        changed, unchanged = diff_workspaces(prepared.baseline, prepared.solved)
        changed, unchanged = scratch.artifacts(changed), scratch.artifacts(unchanged)
        policy = policy_for(
            get_path(ctx.files.raw, "metadata", "generator", "family"), prepared.baseline
        )
        free: list[dict[str, Any]] = []
        plans, skipped = _modifications(prepared, changed, unchanged, policy, free)
        rows: list[dict[str, Any]] = []
        problems: list[str] = []
        for index, (name, kind, content, detail) in enumerate(plans):
            path = _candidate(prepared.solved, work, f"edit{index}", name, content)
            score = score_directory(
                contract.scorer,
                path,
                work=work,
                reward_key=settings.reward_key,
                timeout_s=settings.scorer_timeout_sec,
            )
            moved, problem = _judge(ctx, score, perfect, UNNECESSARY_SIGNALS)
            label = f"{name}:line{detail['line']}#{detail['edit']}"
            rows.append({"case": label, "kind": kind, "reward": score.reward,
                         "moved_metrics": moved, **detail})  # fmt: skip
            if problem:
                problems.append(f"{label}: {problem}")
    evidence = _with_scratch(
        {"cases": rows, "skipped": skipped, "free_text": free, "perfect_metrics": perfect.metrics},
        scratch,
    )
    if not rows:
        return GateResult.skipped(
            "no evidence: no artifact had a line that could be edited", **evidence
        )
    if problems:
        return GateResult.failed(
            f"{len(problems)} of {len(rows)} unnecessary modifications were not detected "
            "and explained",
            problems=problems,
            **evidence,
        ).uncached()
    note = f" ({len(free)} line(s) the family's published rules leave free were not edited)"
    return GateResult.passed(
        f"{len(rows)} unnecessary modifications earned no credit and moved a preservation metric"
        + (note if free else ""),
        **evidence,
    ).uncached()


# =============================================================================== T04e

#: T04e edits every value the correction changed, at most this many per artifact (evenly thinned
#: out beyond that, first and last kept) and this many in all.
_WRONG_PER_ARTIFACT = 40
#: Artifacts whose text states interpretations: a flipped direction there is a wrong conclusion.
PROSE_SUFFIXES = (".md", ".txt", ".rst")
_MAX_WRONG_CASES = 400


@gate(
    "T04e",
    "wrong updates are detected",
    level=Level.TASK,
    rigor="T4",
    sources=sources("T4"),
    what="Updating an artifact with a wrong value, one value at a time, earns no credit (at most "
    "settings.nop_max_reward) and moves a documented correctness metric (correction propagation "
    "completeness, downstream artifact correctness, scientific conclusion correctness or "
    "end-to-end consistency): every number and word that the reference solution changed, "
    "edited on its own in the corrected artifact, is rejected and explained.",
    how="Run the trusted solution on a copy of environment/workspace, confirm full reward, then "
    "compare each artifact it changed with its baseline line by line and token by token "
    "(src/cascadebench/validation/edits.py, changed_token_edits) and score the corrected "
    "workspace with one changed token edited (a number tripled and increased by seven, or the "
    "first letter of a word changed): at most 40 per artifact (evenly thinned out beyond that) "
    "and 400 in all. Only values the correction produced are edited, so the gate never reaches "
    "text a family leaves free. A task whose solution changes nothing is not_applicable; one "
    "with no changed token it can edit is not_run (no evidence). Passes only when at least one "
    "edit was scored and every one is rejected and explained. Never cached. "
    "Files the task declares scratch in tests/scratch.json "
    "(src/cascadebench/validation/scratch.py) are no artifacts once the declaration is "
    "verified (only cache/ may be declared; no declared path may be a program or named in the "
    "instruction or task.toml; every perturbation of a declared path, in the solved workspace "
    "and the baseline, must leave the scorer's reward and metrics unchanged); a declaration "
    "that fails a check fails the gate.",
    version=2,
    settings_keys=("reward_key", "full_reward", "nop_max_reward", "scorer_timeout_sec"),
)
def wrong_updates_detected(ctx: TaskContext) -> GateResult:
    settings = ctx.settings
    with scratch_dir(ctx.work_dir, "wrong-update-check-") as temp:
        work = Path(temp)
        contract, prepared, perfect, scratch, early = _prepare(ctx, work)
        if early is not None:
            return early
        assert contract is not None and prepared is not None and perfect is not None
        assert prepared.baseline is not None and prepared.solved is not None
        changed, _unchanged = diff_workspaces(prepared.baseline, prepared.solved)
        changed = scratch.artifacts(changed)
        if not changed:
            return GateResult.not_applicable(
                "the reference solution changes no artifact: no update can be wrong"
            )
        per_artifact = max(4, min(_WRONG_PER_ARTIFACT, _MAX_WRONG_CASES // len(changed)))
        plans: list[tuple[str, bytes, dict[str, Any]]] = []
        skipped: list[dict[str, str]] = []
        for name in changed:
            try:
                solved = (prepared.solved / name).read_bytes().decode("utf-8")
                baseline = (prepared.baseline / name).read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                skipped.append({"artifact": name, "reason": "not UTF-8 text"})
                continue
            edits = changed_token_edits(baseline, solved, limit=per_artifact)
            if not edits:
                skipped.append({"artifact": name, "reason": "no changed number or word"})
                continue
            lines = solved.split("\n")
            for number, edit in enumerate(edits):
                edited = lines.copy()
                edited[edit.index] = edit.edited_line
                plans.append(
                    (
                        name,
                        "\n".join(edited).encode("utf-8"),
                        {
                            "line": edit.index + 1,
                            "edit": number,
                            "kind": edit.kind,
                            "before": edit.before,
                            "after": edit.after,
                            "text": edit.line.strip()[:80],
                        },
                    )
                )
        rows: list[dict[str, Any]] = []
        problems: list[str] = []
        for index, (name, content, detail) in enumerate(plans[:_MAX_WRONG_CASES]):
            path = _candidate(prepared.solved, work, f"wrong{index}", name, content)
            score = score_directory(
                contract.scorer,
                path,
                work=work,
                reward_key=settings.reward_key,
                timeout_s=settings.scorer_timeout_sec,
            )
            moved, problem = _judge(ctx, score, perfect, WRONG_UPDATE_SIGNALS)
            if problem is None and detail["kind"] == "flip" and name.endswith(PROSE_SUFFIXES):
                # A direction word swapped for its opposite in a document is a wrong
                # conclusion in a well-formed artifact: a scorer that publishes the conclusion
                # metric must lower it.  Only prose is asked: the direction field of a
                # statistics file is a computed value, not an interpretation, and a scorer
                # may rightly leave it to the correctness metrics.
                problem = _named_metric(
                    perfect,
                    moved,
                    "scientific_conclusion_correctness",
                    "for a conclusion turned into its opposite",
                )
            label = f"{name}:line{detail['line']}#{detail['edit']}"
            rows.append({"case": label, "reward": score.reward, "moved_metrics": moved, **detail})
            if problem:
                problems.append(f"{label} ({detail['before']} -> {detail['after']}): {problem}")
    evidence = _with_scratch(
        {
            "changed_artifacts": changed,
            "cases": rows,
            "skipped": skipped,
            "perfect_metrics": perfect.metrics,
        },
        scratch,
    )
    if not rows:
        return GateResult.skipped(
            "no evidence: no artifact the solution changes had a number or word that could be edited",
            **evidence,
        )
    if problems:
        return GateResult.failed(
            f"{len(problems)} of {len(rows)} wrong updates were not detected and explained",
            problems=problems,
            **evidence,
        ).uncached()
    return GateResult.passed(
        f"{len(rows)} wrong updates earned no credit and moved a correctness metric", **evidence
    ).uncached()


# =============================================================================== T04d

#: Metrics any wrong submission may move: the staleness and preservation metrics, and the
#: correctness of what was produced.
_GENERAL_SIGNALS = {
    **STALE_SIGNALS,
    **UNNECESSARY_SIGNALS,
    "downstream_artifact_correctness": -1,
    "scientific_conclusion_correctness": -1,
}


def _control_states(
    baseline: Path, solved: Path, candidate: Path, scratch: Scratch | None = None
) -> dict[str, list[str]]:
    """The artifacts of a negative control's output by their state relative to the solution.

    ``stale``: still the baseline bytes although the solution changes it; ``unnecessary``: an
    artifact the solution leaves alone that is now missing or different; ``wrong-update``: an
    artifact the solution changes that is now missing or neither the solution's bytes nor the
    baseline's; ``added``: a file that is no artifact; ``correct``: the solution's bytes.  The
    verified scratch paths of the task, and entries added below its scratch directories, are no
    artifacts and are left out.
    """
    scratch = scratch or Scratch()
    states: dict[str, list[str]] = {
        key: [] for key in ("stale", "unnecessary", "wrong-update", "added", "correct")
    }
    names = scratch.artifacts(relative_files(solved))
    for name in names:
        base = (baseline / name).read_bytes()
        expected = (solved / name).read_bytes()
        affected = base != expected
        path = candidate / name
        data = path.read_bytes() if path.is_file() and not path.is_symlink() else None
        if data == expected:
            states["correct"].append(name)
        elif data is not None and data == base:
            states["stale"].append(name)
        else:
            states["wrong-update" if affected else "unnecessary"].append(name)
    directories = set(scan_workspace(solved).directories)
    states["added"] = [
        entry
        for entry in _added_entries(candidate, set(names), directories)
        if entry.rstrip("/") not in scratch.paths and not scratch.covers_entry(entry)
    ]
    return states


def _added_entries(candidate: Path, expected: set[str], directories: set[str]) -> list[str]:
    """Entries of a control's output that are no artifact of the solution, by relative path.

    Files, links and directories the solution does not have (a new directory is shown with a
    trailing slash); links are never followed.
    """
    added: list[str] = []
    for current, dirnames, filenames in os.walk(candidate, followlinks=False):
        base = Path(current)
        shown = base.relative_to(candidate).as_posix()
        prefix = "" if shown == "." else f"{shown}/"
        kept = []
        for name in sorted(dirnames):
            relative = f"{prefix}{name}"
            if (base / name).is_symlink():
                if relative not in expected and relative not in directories:
                    added.append(relative)
                continue
            kept.append(name)
            if relative not in directories:
                added.append(f"{relative}/")
        dirnames[:] = kept
        added += [f"{prefix}{n}" for n in sorted(filenames) if f"{prefix}{n}" not in expected]
    return sorted(added)


def _signals_for(states: dict[str, list[str]]) -> dict[str, int]:
    stale = bool(states["stale"])
    unnecessary = bool(states["unnecessary"] or states["added"])
    if stale and not unnecessary and not states["wrong-update"]:
        return STALE_SIGNALS
    if unnecessary and not stale and not states["wrong-update"]:
        return UNNECESSARY_SIGNALS
    return _GENERAL_SIGNALS


@gate(
    "T04d",
    "negative controls are rejected and explained",
    level=Level.TASK,
    rigor="T4",
    sources=sources("T4"),
    what="Every negative control of the task that can be redirected to a scratch workspace "
    "(controls/<task>/*.sh that read CASCADEBENCH_WORKSPACE) earns at most "
    "settings.nop_max_reward and moves a documented metric that matches what it does: "
    "staleness metrics for a control that leaves an artifact stale, preservation metrics for "
    "one that changes or removes something the solution leaves alone or adds a file, any "
    "documented metric for a wrong update; a control whose output equals the solution's fails.",
    how="Run each control on a copy of environment/workspace, classify every artifact of its "
    "output against the baseline and the solution (stale, unnecessary, wrong update, added, "
    "correct), and score it. Controls that cannot be redirected, or that fail on this host, are "
    "listed and do not count; fewer than settings.min_negative_controls evaluated controls is "
    "not_run. Complements T04a, which only requires a reward below full in Docker. Entries are "
    "named by relative path (nested workspaces; a new directory counts as an added entry). "
    "Never cached. "
    "Files the task declares scratch in tests/scratch.json "
    "(src/cascadebench/validation/scratch.py) are no artifacts once the declaration is "
    "verified (only cache/ may be declared; no declared path may be a program or named in the "
    "instruction or task.toml; every perturbation of a declared path, in the solved workspace "
    "and the baseline, must leave the scorer's reward and metrics unchanged); a declaration "
    "that fails a check fails the gate.",
    version=3,
    settings_keys=(
        "reward_key",
        "full_reward",
        "nop_max_reward",
        "scorer_timeout_sec",
        "min_negative_controls",
    ),
)
def negative_controls_explained(ctx: TaskContext) -> GateResult:
    settings = ctx.settings
    with scratch_dir(ctx.work_dir, "controls-check-") as temp:
        work = Path(temp)
        contract, prepared, perfect, scratch, early = _prepare(ctx, work)
        if early is not None:
            return early
        assert contract is not None and prepared is not None and perfect is not None
        assert prepared.baseline is not None and prepared.solved is not None
        rows: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        problems: list[str] = []
        for script in ctx.control_scripts():
            if not names_workspace_variable(script):
                skipped.append({"control": script.stem, "reason": "does not read the variable"})
                continue
            candidate = work / f"control-{script.stem}"
            shutil.copytree(prepared.baseline, candidate, symlinks=True)
            done = run_script(script, candidate, work=work, timeout_s=settings.scorer_timeout_sec)
            if done.timed_out or done.returncode != 0:
                reason = "timed out" if done.timed_out else f"exited {done.returncode}"
                skipped.append({"control": script.stem, "reason": f"{reason} on this host"})
                continue
            states = _control_states(prepared.baseline, prepared.solved, candidate, scratch)
            score = score_directory(
                contract.scorer,
                candidate,
                work=work,
                reward_key=settings.reward_key,
                timeout_s=settings.scorer_timeout_sec,
            )
            if not any(states[key] for key in ("stale", "unnecessary", "wrong-update", "added")):
                problem: str | None = "its output equals the reference solution's"
                moved: list[str] = []
            else:
                moved, problem = _judge(ctx, score, perfect, _signals_for(states))
            rows.append(
                {
                    "control": script.stem,
                    "states": {key: value for key, value in states.items() if value},
                    "reward": score.reward,
                    "moved_metrics": moved,
                }
            )
            if problem:
                problems.append(f"{script.stem}: {problem}")
    evidence = _with_scratch(
        {"controls": rows, "skipped": skipped, "perfect_metrics": perfect.metrics}, scratch
    )
    if problems:
        return GateResult.failed(
            f"{len(problems)} of {len(rows)} negative controls were not rejected and explained",
            problems=problems,
            **evidence,
        ).uncached()
    if not rows or len(rows) < settings.min_negative_controls:
        return GateResult.skipped(
            f"no evidence: {len(rows)} negative control(s) could be run on this host, "
            f"{settings.min_negative_controls} required",
            **evidence,
        )
    return GateResult.passed(
        f"{len(rows)} negative controls earned no credit and moved the metric that matches them",
        **evidence,
    ).uncached()


# =============================================================================== T11c


@gate(
    "T11c",
    "expected values agree with an independent recomputation",
    level=Level.TASK,
    rigor="T11",
    sources=sources("T11"),
    what="An implementation that shares no code with the verifier, written from the public task "
    "interface only (the instruction, the baseline workspace and the analysis protocol), "
    "recomputes the corrected statistics from the raw records; the published baseline and the "
    "reference solution's artifacts agree with it, the solution excludes exactly what the "
    "instruction names, and the trusted scorer accepts the independently derived outcome and "
    "rejects its near misses (one exclusion missing, one extra, one wrong).",
    how="Dispatch on [metadata.generator].family to a registered independent checker "
    "(src/cascadebench/validation/independent.py, standard library only; it must not import the "
    "family or verifier code). Checkers exist for fertilizer-measurements and, since version 2, "
    "fertilizer-pipeline (a workspace with sub-directories: it resolves the review's rule from "
    "the instruction, the register and the tray map, recomputes every table, figure, metadata "
    "field and claim line from FORMATS.md's published sentences, and builds the outcome and "
    "its near misses itself). A task with the artifact-scorer contract and no registered "
    "checker is not_run. Never cached.",
    version=2,
    settings_keys=("reward_key", "full_reward", "scorer_timeout_sec"),
)
def independent_ground_truth(ctx: TaskContext) -> GateResult:
    settings = ctx.settings
    family = get_path(ctx.files.raw, "metadata", "generator", "family")
    with scratch_dir(ctx.work_dir, "independent-check-") as temp:
        work = Path(temp)
        contract = detect_contract(ctx.root)
        if not contract.applicable:
            return GateResult.not_applicable("task does not use the artifact-scorer contract")
        if contract.problem:
            return GateResult.failed(contract.problem).uncached()
        checker = independent.CHECKERS.get(family) if isinstance(family, str) else None
        if checker is None:
            return GateResult.skipped(
                f"no evidence: no independent checker is registered for family {family!r}"
            )
        prepared = prepare_workspaces(contract, work, timeout_s=settings.scorer_timeout_sec)
        if prepared.error:
            return GateResult.skipped(f"no evidence: {prepared.error}")
        if prepared.problem or prepared.solved is None or prepared.baseline is None:
            return GateResult.failed(prepared.problem or "no solved workspace").uncached()
        required = get_path(ctx.files.raw, "metadata", "correction_required")

        def score(directory: Path) -> tuple[float | None, str | None]:
            result = score_directory(
                contract.scorer,
                directory,
                work=work,
                reward_key=settings.reward_key,
                timeout_s=settings.scorer_timeout_sec,
            )
            return result.reward, result.error

        report = checker(
            independent.Inputs(
                baseline=prepared.baseline,
                solved=prepared.solved,
                instruction=ctx.files.read_text("instruction.md") or "",
                correction_required=required if isinstance(required, bool) else None,
                work=work,
                score=score,
                full_reward=settings.full_reward,
                timeout_s=settings.scorer_timeout_sec,
            )
        )
    evidence = {"family": family, "checks": report.checks, "scenarios": report.scenarios}
    if report.problems:
        return GateResult.failed(
            f"{len(report.problems)} disagreement(s) with the independent recomputation",
            problems=report.problems,
            **evidence,
        ).uncached()
    if report.unchecked:
        return GateResult.skipped("no evidence: " + "; ".join(report.unchecked), **evidence)
    if not report.checks or not report.scenarios:
        return GateResult.skipped(
            "no evidence: the independent checker compared no workspace or scored no scenario",
            **evidence,
        )
    return GateResult.passed(
        f"{len(report.checks)} recomputed facts and {len(report.scenarios)} scenarios agree with "
        "the verifier's ground truth",
        **evidence,
    ).uncached()
