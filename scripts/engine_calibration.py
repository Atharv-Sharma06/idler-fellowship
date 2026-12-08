"""Calibration of ``cascade-c1d1`` 1.1.0 with the free local model: build the pool, report the run.

    python scripts/engine_calibration.py pool [--out .scratch/engine-calib]
    python scripts/engine_calibration.py report RUN_DIR [--plan .scratch/engine-calib/calibration-plan.json]

``pool`` generates the 48 tasks of ``configs/experiments/local-engine-calibration.toml`` (24 T2
corrections of distinct pairs, the matched controls of the first 12 of those pairs and 12 T1
corrections, master seed ``engine-calib`` 20261213, public) and writes their directories into the
``tasks`` list of the configuration.  ``report`` reads ``results.jsonl`` of the run directory and
prints, for each trial, the reward, the failure class (docs/METRICS.md 11.4), the number of steps
(model calls), the input and output tokens and the minutes, then the success rate per group with the
Wilson interval on the effective sample size (docs/METRICS.md 11.1).  Free: no paid model and no
gateway; the relay is shared and is never started or stopped here.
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
T2_PAIRS = [3 * j + 1 for j in range(24)]
T1_PAIRS = [3 * j for j in range(12)]
SEED = ("engine-calib", 20261213)


def indices() -> list[int]:
    """Instance indices of the pool: T2 corrections, controls of the first 12 T2 pairs, T1 corrections."""
    return sorted(
        [3 * p for p in T2_PAIRS] + [3 * p + 1 for p in T2_PAIRS[:12]] + [3 * p for p in T1_PAIRS]
    )


def pool(out: Path) -> None:
    from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family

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
        plan.append(
            {
                "name": record.name,
                "index": record.index,
                "pair": pair,
                "tier": "T2" if pair % 3 == 1 else "T1",
                "arm": ("correction", "control", "clean")[record.index % 3],
            }
        )
    (out / "calibration-plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    names = [f"../../{out.relative_to(ROOT).as_posix()}/tasks/{row['name']}" for row in plan]
    text = CONFIG.read_text(encoding="utf-8")
    listed = "tasks = [\n" + "".join(f'  "{n}",\n' for n in names) + "]"
    CONFIG.write_text(re.sub(r"(?m)^tasks = \[[^\]]*\]", lambda _m: listed, text), encoding="utf-8")
    print(f"{len(plan)} tasks in {out}; configuration updated: {CONFIG}")


def _steps(run_dir: Path, row: dict) -> int | None:
    """The number of model calls of a Terminus-2 trial, from its own trajectory or episode folders."""
    trial = run_dir / "jobs" / str(row.get("job")) / str(row.get("trial"))
    agent = trial / "agent"
    trajectory = agent / "trajectory.json"
    if trajectory.is_file():
        try:
            steps = json.loads(trajectory.read_text(encoding="utf-8")).get("steps", [])
            return sum(1 for step in steps if step.get("source") == "agent")
        except (ValueError, AttributeError):
            pass
    episodes = [p for p in agent.glob("episode-*") if p.is_dir()] if agent.is_dir() else []
    return len(episodes) if episodes else None


def report(run_dir: Path, plan_path: Path) -> None:
    """Print the trial-by-trial table and the success rate per group (the Wilson-effective interval)."""
    import math
    import statistics

    from cascadebench.cli.failures import classify_failure
    from cascadebench.stats import wilson_effective_interval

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
        "| # | task | tier | arm | reward | class | steps | input tokens | output tokens | minutes |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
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
            {**row, "class": klass, "info": info, "steps": steps, "minutes": minutes}
        )
        print(
            f"| {n} | `{name}` | {info['tier']} | {info['arm']} | {reward} | {klass} | {steps} | "
            f"{row.get('n_input_tokens')} | {row.get('n_output_tokens')} | {minutes:.1f} |"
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
        classes: dict[str, int] = {}
        for i in valid:
            if i["class"] not in ("success",):
                classes[i["class"]] = classes.get(i["class"], 0) + 1
        print(
            f"| {group} | {len({i['info']['pair'] for i in items})} | {count} | {int(sum(wins))} | {mean:.3f} | "
            f"[{interval.lo:.3f}, {interval.hi:.3f}] | {interval.n_eff:.1f} | {classes or '-'} |"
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("pool")
    one.add_argument("--out", default=str(ROOT / ".scratch" / "engine-calib"))
    two = sub.add_parser("report")
    two.add_argument("run_dir")
    two.add_argument(
        "--plan", default=str(ROOT / ".scratch" / "engine-calib" / "calibration-plan.json")
    )
    options = parser.parse_args()
    if options.command == "pool":
        pool(Path(options.out))
    else:
        report(Path(options.run_dir), Path(options.plan))


if __name__ == "__main__":
    main()
