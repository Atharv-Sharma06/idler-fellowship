"""Calibration of ``cascade-c1d1`` 1.3.0 with the free local model: build the pool, report the run.

    python scripts/engine_calibration.py pool [--out .scratch/engine-calib-130]
    python scripts/engine_calibration.py report RUN_DIR [--plan .scratch/engine-calib-130/calibration-plan.json]
    python scripts/engine_calibration.py transcript RUN_DIR TASK_NAME

``pool`` generates the 84 tasks of ``configs/experiments/local-engine-calibration.toml``: the 36 T2
corrections of pairs ``j = 0 .. 35`` of the T2 cycle (two full cycles: each carrier of a hidden
dependent in exactly half of them and balanced within every level of the other factors, decision
D-19), their 36 matched controls and the 12 T1 corrections of pairs ``j = 0 .. 11`` (master seed
``engine-calib-130`` 20261420, public); it writes their directories into the ``tasks`` list of the
configuration.  ``report`` reads ``results.jsonl`` of the run directory and prints, for each trial,
the reward, the failure class (docs/METRICS.md 11.4), the number of steps (model calls), the input
and output tokens and the minutes; then the success rate per group with the Wilson interval on the
effective sample size (docs/METRICS.md 11.1); then, for the T2 corrections, the share of trials in
which each hidden dependent was updated correctly (its component of ``science_metrics.json``) and
the pass rate within every level of every factor, to show whether a carrier or a factor explains the
failures.  ``transcript`` prints the commands and the observations of one trial that matter for
reading a failure (the files that the agent opened, the scripts it ran, its last message).  Free: no
paid model and no gateway; the relay is shared and is never started or stopped here.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
CONFIG = ROOT / "configs" / "experiments" / "local-engine-calibration.toml"
T2_PAIRS = [3 * j + 1 for j in range(36)]
T1_PAIRS = [3 * j for j in range(12)]
SEED = ("engine-calib-130", 20261420)
CARRIER_FILES = {
    "methods": "docs/methods_note.md",
    "export": "exports/collaborator_growth.csv",
    "readme": "README.md",
}


def indices() -> list[int]:
    """Instance indices of the pool: T2 corrections and their controls, and T1 corrections."""
    return sorted(
        [3 * p for p in T2_PAIRS] + [3 * p + 1 for p in T2_PAIRS] + [3 * p for p in T1_PAIRS]
    )


def pool(out: Path) -> None:
    from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family
    from cascadebench.generate.engine import factors

    result = generate(
        get_family("cascade-c1d1"),
        MasterSeed(SEED[0], SEED[1], public=True),
        indices(),
        out,
        GenerationConfig(),
    )
    plan = []
    for record in result.manifest.instances:
        pair = record.index // 3
        f = factors.factors_for_pair(pair, ("T1", "T2"))
        plan.append(
            {
                "name": record.name,
                "index": record.index,
                "pair": pair,
                "tier": f.tier.name,
                "arm": ("correction", "control", "clean")[record.index % 3],
                "form": f.form,
                "depth": f.depth,
                "branches": f.branches,
                "rows_class": f.tier.rows_class,
                "cache_key": f.tier.cache_key,
                "carriers": f.tier.carriers,
            }
        )
    (out / "calibration-plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    names = [f"../../{out.relative_to(ROOT).as_posix()}/tasks/{row['name']}" for row in plan]
    text = CONFIG.read_text(encoding="utf-8")
    listed = "tasks = [\n" + "".join(f'  "{n}",\n' for n in names) + "]"
    CONFIG.write_text(re.sub(r"(?m)^tasks = \[[^\]]*\]", lambda _m: listed, text), encoding="utf-8")
    print(f"{len(plan)} tasks in {out}; configuration updated: {CONFIG}")


def _trial_dir(run_dir: Path, row: dict) -> Path:
    return run_dir / "jobs" / str(row.get("job")) / str(row.get("trial"))


def _steps(run_dir: Path, row: dict) -> int | None:
    """The number of model calls of a Terminus-2 trial, from its own trajectory or episode folders."""
    agent = _trial_dir(run_dir, row) / "agent"
    trajectory = agent / "trajectory.json"
    if trajectory.is_file():
        try:
            steps = json.loads(trajectory.read_text(encoding="utf-8")).get("steps", [])
            return sum(1 for step in steps if step.get("source") == "agent")
        except (ValueError, AttributeError):
            pass
    episodes = [p for p in agent.glob("episode-*") if p.is_dir()] if agent.is_dir() else []
    return len(episodes) if episodes else None


def _components(run_dir: Path, row: dict) -> dict:
    path = _trial_dir(run_dir, row) / "verifier" / "science_metrics.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("components", {})
    except (OSError, ValueError):
        return {}


def report(run_dir: Path, plan_path: Path) -> None:
    """Print the trial-by-trial table, the success rate per group and the carrier and factor tables."""
    import math
    import statistics

    from cascadebench.cli.failures import classify_failure
    from cascadebench.stats import wilson_effective_interval
    from cascadebench.stats.proportions import binomial_interval

    plan = {row["name"]: row for row in json.loads(plan_path.read_text(encoding="utf-8"))}
    rows = [
        json.loads(line)
        for line in (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rows.sort(
        key=lambda r: (
            plan[r["task_name"].split("/")[-1]]["tier"],
            plan[r["task_name"].split("/")[-1]]["arm"],
            plan[r["task_name"].split("/")[-1]]["pair"],
        )
    )
    print(
        "| # | task | tier | arm | carriers | reward | class | steps | input tokens | output tokens | minutes |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    groups: dict[str, list[dict]] = {}
    for n, row in enumerate(rows, 1):
        name = row["task_name"].split("/")[-1]
        info = plan[name]
        reward = row.get("reward")
        valid = bool(row.get("valid"))
        failed = valid and (reward is None or float(reward) < 1.0)
        klass = classify_failure(row).id if failed else ("success" if valid else "invalid")
        steps = _steps(run_dir, row)
        minutes = (row.get("agent_execution_s") or row.get("duration_s") or 0) / 60
        group = f"{info['tier']} {info['arm']}"
        groups.setdefault(group, []).append(
            {**row, "class": klass, "info": info, "steps": steps, "minutes": minutes, "name": name}
        )
        print(
            f"| {n} | `{name}` | {info['tier']} | {info['arm']} | {info['carriers']} | {reward} | "
            f"{klass} | {steps} | {row.get('n_input_tokens')} | {row.get('n_output_tokens')} | "
            f"{minutes:.1f} |"
        )
    print()
    print(
        "| group | pairs | valid trials | successes | rate | 95% interval (Wilson, effective n) | n_eff | classes of the failures |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for group, items in sorted(groups.items()):
        valid = [i for i in items if i.get("valid")]
        wins = [1.0 if float(i["reward"] or 0) >= 1.0 else 0.0 for i in valid]
        count = len(wins)
        if not count:
            continue
        mean = sum(wins) / count
        se = statistics.stdev(wins) / math.sqrt(count) if count > 1 else float("nan")
        interval = wilson_effective_interval(mean, se, n_fallback=count, n_max=count)
        plain = binomial_interval(int(sum(wins)), count)
        classes: dict[str, int] = {}
        for i in valid:
            if i["class"] not in ("success",):
                classes[i["class"]] = classes.get(i["class"], 0) + 1
        print(
            f"| {group} | {len({i['info']['pair'] for i in items})} | {count} | {int(sum(wins))} | {mean:.3f} | "
            f"[{interval.lo:.3f}, {interval.hi:.3f}] (plain Wilson of {count}: [{plain.lo:.3f}, {plain.hi:.3f}]) | "
            f"{interval.n_eff:.1f} | {classes or '-'} |"
        )
    tokens_in = [i["n_input_tokens"] for v in groups.values() for i in v if i.get("n_input_tokens")]
    tokens_out = [
        i["n_output_tokens"] for v in groups.values() for i in v if i.get("n_output_tokens")
    ]
    if tokens_in:
        print(
            f"\ntokens per trial: input median {statistics.median(tokens_in):,.0f} "
            f"(max {max(tokens_in):,}), output median {statistics.median(tokens_out):,.0f} (max {max(tokens_out):,})"
        )
    corrections = [i for i in groups.get("T2 correction", []) if i.get("valid")]
    if not corrections:
        return
    print("\nHidden dependent updated correctly, T2 corrections (the component of the trial):\n")
    print(
        "| carrier | pairs with it | updated correctly | rate | 95% Wilson | "
        "values updated (no stale fact) | of which the layout or an unaffected fact was damaged |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- |")
    comps = {i["name"]: _components(run_dir, i) for i in corrections}
    for carrier, path in CARRIER_FILES.items():
        have = [i for i in corrections if carrier in i["info"]["carriers"].split("+")]
        ok = sum(bool(comps[i["name"]].get(path, {}).get("correct")) for i in have)
        found = [i for i in have if not comps[i["name"]].get(path, {}).get("stale", True)]
        damaged = sum(bool(comps[i["name"]].get(path, {}).get("unnecessary")) for i in found)
        if have:
            ci = binomial_interval(ok, len(have))
            print(
                f"| {carrier} | {len(have)} | {ok} | {ok / len(have):.3f} | [{ci.lo:.3f}, {ci.hi:.3f}] | "
                f"{len(found)} | {damaged} |"
            )
    print("\nPass rate of the T2 corrections within every level of every factor:\n")
    print("| factor | level | pairs | passed | rate | 95% Wilson |")
    print("| --- | --- | --- | --- | --- | --- |")
    for factor in ("form", "rows_class", "cache_key", "branches", "depth"):
        for level in sorted({i["info"][factor] for i in corrections}, key=str):
            part = [i for i in corrections if i["info"][factor] == level]
            ok = sum(float(i["reward"] or 0) >= 1.0 for i in part)
            ci = binomial_interval(ok, len(part))
            print(
                f"| {factor} | {level} | {len(part)} | {ok} | {ok / len(part):.3f} | [{ci.lo:.3f}, {ci.hi:.3f}] |"
            )
    for count in (1, 2):
        part = [i for i in corrections if len(i["info"]["carriers"].split("+")) == count]
        ok = sum(float(i["reward"] or 0) >= 1.0 for i in part)
        if part:
            ci = binomial_interval(ok, len(part))
            print(
                f"| hidden dependents | {count} | {len(part)} | {ok} | {ok / len(part):.3f} | [{ci.lo:.3f}, {ci.hi:.3f}] |"
            )


def transcript(run_dir: Path, name: str) -> None:
    """The commands and what they showed of one trial, for reading a failure."""
    for line in (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line) if line.strip() else None
        if row and row["task_name"].split("/")[-1] == name:
            break
    else:
        raise SystemExit(f"no trial of {name}")
    trial = _trial_dir(run_dir, row)
    document = json.loads((trial / "agent" / "trajectory.json").read_text(encoding="utf-8"))
    print(f"# {name}: reward {row.get('reward')}, {len(document['steps'])} steps")
    for step in document["steps"]:
        source = step.get("source")
        if source == "agent":
            calls = [
                (call.get("arguments") or {}).get("keystrokes", "")
                for call in step.get("tool_calls", ())
            ]
            text = (step.get("message") or "").strip().replace("\n", " ")
            print(f"[{step['step_id']}] AGENT {text[:260]}")
            for keys in calls:
                shown = keys.strip().replace("\n", " ; ")
                print(f"      $ {shown[:420]}")
        else:
            results = (step.get("observation") or {}).get("results", ())
            content = " ".join(r.get("content", "") for r in results).replace("\n", " | ")
            print(f"[{step['step_id']}] OBS {content[:300]}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("pool")
    one.add_argument("--out", default=str(ROOT / ".scratch" / "engine-calib-130"))
    two = sub.add_parser("report")
    two.add_argument("run_dir")
    two.add_argument(
        "--plan", default=str(ROOT / ".scratch" / "engine-calib-130" / "calibration-plan.json")
    )
    three = sub.add_parser("transcript")
    three.add_argument("run_dir")
    three.add_argument("task_name")
    options = parser.parse_args()
    if options.command == "pool":
        pool(Path(options.out))
    elif options.command == "report":
        report(Path(options.run_dir), Path(options.plan))
    else:
        transcript(Path(options.run_dir), options.task_name)


if __name__ == "__main__":
    main()
