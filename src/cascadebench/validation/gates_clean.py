"""Clean execution: fresh containers (T16c) and recovery after the runner is killed (T16d).

T16c runs two trials of one task one after the other with a probe (``probes.py``) as the agent.
Each trial must find none of the markers the other one wrote in six places, must run in a
container of its own (different host name, different start of process 1, different random id),
must see the workspace exactly as the build context defines it, and no container or network of
either trial may be left once the job ends.

T16d starts the project's experiment runner on the task with the free ``oracle`` and ``nop``
agents, kills the runner and Harbor with SIGKILL while a trial's containers are running, resumes
the run with the project's own ``resume`` and requires exactly one accepted result per unit, all
of them with the expected reward, at least one recorded interruption (so the kill did land on a
running trial), no Compose project left behind and no job lock held.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from cascadebench.validation import _harbor
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.gates_image import _snapshot_with_probe, _workspace_mapping
from cascadebench.validation.model import GateResult, Level, gate
from cascadebench.validation.probes import ProbeError, fresh_probe, parse_probe
from cascadebench.validation.sources import sources
from cascadebench.validation.taskfiles import get_path

_MIN_MARKERS = 3


# =============================================================================== T16c


def _read_probe(trial_dir: str) -> dict[str, list[str]] | None:
    try:
        text = (Path(trial_dir) / "agent" / "oracle.txt").read_text(
            encoding="utf-8", errors="replace"
        )
        return parse_probe(text)
    except (OSError, ProbeError):
        return None


def judge_fresh(
    first: dict[str, list[str]],
    second: dict[str, list[str]],
    expected: dict[str, str] | None,
    container_dir: str | None,
) -> tuple[list[str], list[str]]:
    """``(problems, gaps)`` of two probe reports of consecutive trials of one task.

    A *problem* is a property that is violated; a *gap* is a fact the verdict needs and the
    probes did not provide (no evidence).
    """
    problems: list[str] = []
    gaps: list[str] = []
    for label, facts in (("first", first), ("second", second)):
        for item in facts.get("marker-found", []):
            problems.append(f"{label} trial found a marker from another trial: {item}")
        if len(facts.get("marker-written", [])) < _MIN_MARKERS:
            gaps.append(
                f"the {label} trial could write a marker in fewer than {_MIN_MARKERS} places"
            )
        for key in ("hostname", "pid1start", "uuid"):
            if not facts.get(key) or not facts[key][0]:
                gaps.append(f"the {label} trial reported no {key}")
    if not gaps:
        for key in ("hostname", "pid1start", "uuid"):
            if first[key][0] == second[key][0]:
                problems.append(
                    f"both trials report the same {key} ({first[key][0]}): same container"
                )
    if container_dir and expected is not None:
        for label, facts in (("first", first), ("second", second)):
            if container_dir not in facts.get("workspace-dir", []):
                gaps.append(f"the {label} trial did not list the workspace")
                continue
            seen = {}
            for item in facts.get("file", []):
                digest, _sep, path = item.partition(":")
                seen[path.removeprefix(container_dir).lstrip("/")] = digest
            if seen != expected or facts.get("special"):
                extra = sorted(set(seen) - set(expected))
                missing = sorted(set(expected) - set(seen))
                changed = sorted(p for p in set(seen) & set(expected) if seen[p] != expected[p])
                problems.append(
                    f"{label} trial did not start from the build context's workspace: extra "
                    f"{extra}, missing {missing}, changed {changed}, special {facts.get('special')}"
                )
    return problems, gaps


@gate(
    "T16c",
    "trials start in fresh containers",
    level=Level.TASK,
    rigor="T16",
    sources=sources("T16"),
    what="Two consecutive trials of the task run in different containers, neither finds anything "
    "the other wrote (in /tmp, /var/tmp, the home directory and its .cache, .config and .local, "
    "/app, /usr/local, /opt, /srv, /mnt, /var, / and the workspace, and at the root of every "
    "mount of the container that is not its own), each starts from exactly the workspace of the "
    "build context, and no container or network of either is left after the job.",
    how="One Harbor job, oracle agent, two samples at concurrency one, with a probe "
    "(src/cascadebench/validation/probes.py) as the solution of a scratch snapshot; the probe's "
    "output is read from each trial's agent/oracle.txt. A probe that did not finish, wrote fewer "
    "than three markers, or reported no identity gives not_run. State that persists between"
    " containers must live in a mount, so the probe writes and looks for a marker at the root of"
    " every mount that is not the container own (read from /proc/self/mountinfo), whatever its"
    " path. Compose projects of the trials "
    "that remain are removed and fail the gate. Never cached.",
    version=2,
    needs_docker=True,
    prerequisites=("T01b", "T08a", "T08b"),
)
def fresh_containers(ctx: TaskContext) -> GateResult:
    session = ctx.session
    if session is None:
        raise RuntimeError("probe gates require a Docker validation session")
    container_dir, expected = _workspace_mapping(ctx)
    snapshot = _snapshot_with_probe(
        ctx, "probe-fresh", fresh_probe(workspace_dirs=[container_dir] if container_dir else [])
    )
    request = _harbor.JobRequest(
        (snapshot,), "oracle", f"{ctx.settings.job_prefix}-fresh-{session.run_id}",
        session.jobs_dir, 1, n_samples=2,
    )  # fmt: skip
    job = _harbor.run_job(
        request,
        tmp_dir=session.tmp_dir,
        cwd=session.cwd,
        timeout_s=ctx.settings.job_timeout_sec,
        backend=ctx.settings.harbor_backend,
    )
    trials = sorted(job.trials, key=lambda trial: trial.trial_name)
    names = [t.trial_name for t in trials]
    leftover = _harbor.find_trial_projects(names)
    swept = _harbor.sweep_trial_projects(names) if leftover else []
    if not job.ok or len(trials) != 2:
        return GateResult.skipped(
            f"no evidence: the job did not complete (exit {job.returncode}, {len(trials)} trial(s))",
            leftover=leftover,
        )
    facts = [_read_probe(trial.trial_dir) for trial in trials]
    if facts[0] is None or facts[1] is None:
        return GateResult.skipped("no evidence: a probe did not finish or printed no report")
    problems, gaps = judge_fresh(facts[0], facts[1], expected or None, container_dir)
    if leftover:
        problems.append(f"containers or networks of the trials were left behind: {leftover}")
    evidence = {
        "trials": [t.trial_name for t in trials],
        "hostnames": [f["hostname"][0] for f in facts if f.get("hostname")],
        "markers_written": [len(f.get("marker-written", [])) for f in facts],
        "workspace_files": len(expected) if expected else None,
        "leftover_projects": leftover,
        "removed_projects": swept,
    }
    if problems:
        return GateResult.failed(
            f"{len(problems)} way(s) in which trials do not start clean", problems=problems,
            **evidence,
        ).uncached()  # fmt: skip
    if gaps:
        return GateResult.skipped("no evidence: " + "; ".join(gaps), **evidence)
    return GateResult.passed(
        "two consecutive trials ran in different containers, found no persisted marker, started "
        "from the build context's workspace and left nothing behind",
        **evidence,
    ).uncached()


# =============================================================================== T16d


def assess_recovery(run_dir: Path, expected: dict[str, float]) -> tuple[list[str], dict[str, Any]]:
    """Problems with the results of a resumed run, and the facts they rest on.

    ``expected`` maps each condition id to the reward it must have earned.  The journal must hold
    exactly one ``done`` record per unit, ``results.jsonl`` exactly one valid row per unit with the
    expected reward, and at least one ``fail`` record that names an interruption.
    """
    from cascadebench.checkpoint import read_journal

    problems: list[str] = []
    try:
        rows = [
            json.loads(line)
            for line in (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
        ]
    except (OSError, ValueError):
        rows = []
        problems.append("results.jsonl is missing or unreadable")
    records = list(read_journal(run_dir / "journal.jsonl"))  # an iterator: read it once
    done = Counter(r["unit_id"] for r in records if r["type"] == "done")
    fails = [str(r.get("error", "")) for r in records if r["type"] == "fail"]
    interruptions = [error for error in fails if error.startswith("INTERRUPTED")]
    ids = [row.get("unit_id") for row in rows]
    if len(rows) != len(expected) or len(set(ids)) != len(ids):
        problems.append(f"{len(rows)} result row(s) for {len(expected)} unit(s), ids {ids}")
    for row in rows:
        want = expected.get(row.get("condition"))
        if row.get("status") != "VALID" or row.get("valid") is not True:
            problems.append(f"unit {row.get('unit_id')} has status {row.get('status')}")
        elif want is None or abs(float(row.get("reward", -1)) - want) > 1e-9:
            problems.append(
                f"unit {row.get('unit_id')} ({row.get('condition')}) earned {row.get('reward')}, "
                f"expected {want}"
            )
    if len(done) != len(expected) or set(done.values()) != {1}:
        problems.append(f"accepted results per unit: {dict(done)} (expected one each)")
    facts = {
        "units": len(rows),
        "done_per_unit": dict(done),
        "interruptions": interruptions,
        "other_failures": [e for e in fails if e not in interruptions],
    }
    return problems, facts


def _projects_of(run_dir: Path) -> list[str]:
    from cascadebench.harbor import find_orphan_projects, list_compose_projects

    found = set()
    for project in list_compose_projects().values():
        if any(workdir.startswith(str(run_dir)) for workdir in project.working_dirs):
            found.add(project.name)
    jobs = run_dir / "jobs"
    if jobs.is_dir():
        for job_dir in (p for p in jobs.iterdir() if p.is_dir()):
            orphans, _ = find_orphan_projects(job_dir)
            found.update(project.name for project in orphans)
    return sorted(found)


def _wait_for_containers(run_dir: Path, deadline_s: float) -> Path | None:
    from cascadebench.harbor import find_orphan_projects

    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        jobs = run_dir / "jobs"
        if jobs.is_dir():
            for job_dir in (p for p in jobs.iterdir() if p.is_dir()):
                orphans, _ = find_orphan_projects(job_dir)
                if any(project.containers for project in orphans):
                    return job_dir
        time.sleep(0.5)
    return None


@gate(
    "T16d",
    "an interrupted run recovers with one accepted result per unit",
    level=Level.TASK,
    rigor="T16",
    sources=sources("T16"),
    what="After the project's runner and Harbor are killed with SIGKILL while a trial's "
    "containers run, `resume` finishes the run: exactly one accepted result per unit, all "
    "valid with the expected reward (oracle: full; nop: zero on a correction task, full on a "
    "no-correction control), an interruption on record, no Compose project left behind and no "
    "job lock held.",
    how="cascadebench.runner on this task with the oracle and nop conditions, one attempt, one "
    "batch, concurrency min(2, settings.n_concurrent); a child process runs resume() and is "
    "killed together with Harbor's process group once containers exist; resume() then runs in "
    "this process. Not run when the kill did not land on a running trial or Docker or the runner "
    "fails. Never cached.",
    version=1,
    needs_docker=True,
    settings_keys=("full_reward", "nop_max_reward", "job_timeout_sec"),
    prerequisites=("T01b", "T08a", "T08b"),
)
def checkpoint_recovery(ctx: TaskContext) -> GateResult:
    session = ctx.session
    if session is None:
        raise RuntimeError("the recovery check requires a Docker validation session")
    from cascadebench.harbor import sweep_job_orphans, wait_job_unlocked
    from cascadebench.runner import ConditionSpec, ExperimentSpec, resume, run

    settings = ctx.settings
    concurrency = max(1, min(2, settings.n_concurrent))
    required = get_path(ctx.files.raw, "metadata", "correction_required")
    expected = {
        "oracle": settings.full_reward,
        "nop": settings.full_reward if required is False else settings.nop_max_reward,
    }
    run_dir = session.base / "checkpoint"
    spec = ExperimentSpec(
        name=f"{settings.job_prefix}-ckpt-{session.run_id[-6:]}",
        tasks=(ctx.root,),
        conditions=(
            ConditionSpec(id="oracle", agent="oracle"),
            ConditionSpec(id="nop", agent="nop"),
        ),
        attempts=1,
        batch_size=1,
    )
    driver: subprocess.Popen[bytes] | None = None
    try:
        run(spec, run_dir=run_dir, concurrency=concurrency, max_batches=0)
        driver = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; from cascadebench.runner import resume; "
                "resume(sys.argv[1], concurrency=int(sys.argv[2]))",
                str(run_dir),
                str(concurrency),
            ],
            stdin=subprocess.DEVNULL,
            env={**os.environ, "TMPDIR": str(session.tmp_dir)},
            cwd=session.cwd,
        )
        job_dir = _wait_for_containers(run_dir, min(300.0, settings.job_timeout_sec))
        if job_dir is None:
            return GateResult.skipped(
                "no evidence: no trial container appeared, so the kill could not be exercised"
            )
        pid_file = job_dir.parent / f"{job_dir.name}.harbor.pid.json"
        try:
            pgid = int(json.loads(pid_file.read_text())["pgid"])
            os.killpg(pgid, signal.SIGKILL)  # Harbor and its children: nothing cleans up
        except (OSError, ValueError, KeyError):
            pass  # the runner's death below still gives Harbor its parent-death SIGINT
        driver.kill()
        driver.wait(60)
        report = resume(run_dir, concurrency=concurrency)
        problems, facts = assess_recovery(run_dir, expected)
        if not report.complete:
            problems.append("resume() did not complete the run")
        leftover = _projects_of(run_dir)
        if leftover:
            problems.append(f"Compose projects of the run were left behind: {leftover}")
    except Exception as exc:  # Docker, Harbor or the runner failed: not a verdict on the task
        return GateResult.skipped(
            f"no evidence: the recovery run failed: {type(exc).__name__}: {exc}"
        )
    finally:
        if driver is not None and driver.poll() is None:
            driver.kill()
            driver.wait(60)
        jobs = run_dir / "jobs"
        if jobs.is_dir():
            for job in (p for p in jobs.iterdir() if p.is_dir()):
                wait_job_unlocked(jobs, job.name, timeout_s=300)
                sweep_job_orphans(job)
    if not facts["interruptions"]:
        return GateResult.skipped(
            "no evidence: the run finished without recording an interruption, so the kill "
            "did not land on a running trial",
            **facts,
        )
    if problems:
        return GateResult.failed(
            f"{len(problems)} problem(s) after killing and resuming the runner",
            problems=problems,
            **facts,
        ).uncached()
    return GateResult.passed(
        f"after SIGKILL the run resumed to {facts['units']} valid result(s), one accepted "
        "result per unit, nothing left behind",
        **facts,
    ).uncached()
