# Profiling: how many concurrent trials should this workstation run?

This document describes the concurrency profiler in `src/cascadebench/profiling/`, the
synthetic load tasks in `tasks/profiling/`, and `scripts/profile_concurrency.sh`. It covers
the method, the metrics, the recommendation rule, how to run a sweep, how to read the result,
and what a sweep on synthetic tasks can and cannot tell you.

## 1. The policy and where the number lives

The project owner's rule: **start at 4 concurrent trials, and raise to 6, 8 or more only when
profiling shows higher throughput without hurting reliability.** Concurrency is a setting and
is never hard-coded: `settings.concurrency.trials` in `src/cascadebench/config.py` (default
4), overridden by `configs/local.toml` or `CASCADEBENCH__CONCURRENCY__TRIALS=<n>`. The
profiler only recommends a number. It never changes the configuration.

For a real benchmark run, use the smallest of three bounds:

1. the level the sweep recommends (section 5);
2. the static bound of the declared per-trial limits: `floor((VM memory - headroom) /
   limits.memory_mb)` and `floor(VM CPUs / limits.cpus)`. With today's settings (2 CPUs, 4096
   MiB per trial) and 31.07 GiB VM memory with 8 GiB headroom that is **5 by memory** and 12 by
   CPU (the report prints it; it matches `docs/HARDWARE.md`);
3. for paid runs, the provider rate-limit bound (section 5.3).

## 2. Quick start

All commands run from the repository root inside WSL after `source scripts/env.sh`.

```bash
# The real sweep (quiet window only; refuses to start if containers run or load1 > 2):
scripts/profile_concurrency.sh

# Show the plan without running anything:
scripts/profile_concurrency.sh --dry-plan

# Resume an interrupted sweep: same id, same command.
PROFILE_SWEEP_ID=20261206T020000Z scripts/profile_concurrency.sh

# Recompute the recommendation of a finished sweep with other thresholds (no Docker):
python -m cascadebench.profiling recommend --results-dir .scratch/prof/sweeps/<id> --tolerance 0.05 --write

# Rate-limit bound for a paid run (pure arithmetic):
python -m cascadebench.profiling rate-limit --rpm 4000 --itpm 500000 --otpm 100000 \
    --requests-per-min 4 --input-tokens-per-min 8200 --output-tokens-per-min 2400 --utilization 0.8

# Regenerate or verify the synthetic tasks:
python -m cascadebench.profiling.taskgen --out tasks/profiling [--check]
```

Defaults of the script: tasks `tasks/profiling` (3 tasks), agent `oracle`, levels
`1,2,4,6,8,12`, 24 trials per job (8 samples of each task), 3 repeats, results in
`.scratch/prof/sweeps/<UTC timestamp>/`. Every default can be changed with an environment
variable (`PROFILE_TASKS`, `PROFILE_LEVELS`, `PROFILE_TRIALS`, `PROFILE_REPEATS`,
`PROFILE_RESULTS_ROOT`, `PROFILE_SWEEP_ID`) or by appending any option of
`python -m cascadebench.profiling sweep --help`; a later option wins.

## 3. Method

### 3.1 One job per level and repeat

A sweep is `repeats` rounds. Each round runs every level once, each as its own Harbor job of
`trials_per_level` trials (`n_samples = trials_per_level / n_tasks`, so every job has the same
task mix, interleaved by Harbor's sample-major plan order). Rounds alternate between ascending
and descending level order (`--order alternating`; also `ascending` or a seeded `shuffled`),
so a slow drift in background load does not line up with the level. Jobs are separated by a
cooldown (default 10 s). Job names are `pf-sweep-<sweep id>-c<level>-r<round>`.

Only the `oracle` and `nop` agents are accepted (`ALLOWED_AGENTS`); anything else raises before
a process starts. The oracle's expected reward is 1, the nop's 0.

Before the first job the driver records the machine state (`sweep.json`), checks for a quiet
window (running containers, load average; `--require-quiet` refuses to start, otherwise a
warning goes into the report), and validates the job config with `harbor run -c ... --dry-run`.

### 3.2 Running Harbor

`harbor_adapter.run_harbor_job` has two backends:

* `api` (used when available, as today): `cascadebench.harbor.run_job(JobSpec(...), tmp_dir=...,
  stop_event=..., log_path=..., timeout_s=...)`, the project's job runner. It starts Harbor in its
  own session with a clean environment, stops it with one SIGINT, and sweeps orphaned Compose
  projects of the job.
* `cli` (fallback, or `--backend cli`): `harbor run -c <config.json> -y --quiet`, stdin from
  `/dev/null`, a clean environment (`PATH`, `HOME`, user, Docker client variables only; no API
  keys), `TMPDIR` under the results directory, its own session; on timeout or stop exactly one
  SIGINT, SIGKILL only after a 180 s grace period; afterwards Compose projects left by the
  job's trials are removed (`docker compose -p P down --rmi local --volumes --remove-orphans`,
  matched by trial name).

Either way the results are read from each trial's `result.json` (`docs/harbor/jobs.md` 4.3),
never from Harbor's exit code or job-level counters, and every trial's `agent_info.name` is
checked against the requested agent.

### 3.3 The synthetic load tasks

`tasks/profiling/` is generated by `cascadebench.profiling.taskgen` with fixed parameters (the
table is in `tasks/profiling/README.md`; `--check` proves the committed files match):

| Task | Oracle load | Limits |
| --- | --- | --- |
| `pf-cpu` | 360,000,000 steps of `x <- (48271 x + 12345) mod 67108859` in `awk`: about 10 s on an idle core (calibrated with mawk, 36.8 M steps/s) | 1 CPU, 512 MiB, agent timeout 120 s |
| `pf-mem` | allocate 1024 MiB in one `perl` process, write every byte, checksum, hold 5 s, checksum again | 1 CPU, 1536 MiB, agent timeout 125 s |
| `pf-io` | write 1024 MiB as 8 files with `dd conv=fsync`, hash them back, delete | 1 CPU, 512 MiB, agent timeout 300 s |

Design choices:

* **Fixed work, not fixed time.** Under contention the same work takes longer, so contention
  shows up in the agent phase instead of being hidden by a timer.
* **A real output check.** Each oracle writes `/app/result.txt`; a separate verifier (a fresh
  container, `tests/` uploaded only at verification time) compares it byte for byte with the
  value the generator computed (closed-form LCG jump, closed-form checksum, SHA-256 of the
  generated data). The nop agent scores 0.
* **Same pinned base image as the smoke task**
  (`ubuntu:24.04@sha256:168a88cc...7c391`), nothing installed, and the Dockerfile is the only
  file in the build context, so BuildKit cannot serve a stale per-task file
  (`docs/harbor/tasks.md` 4.3). `network_mode = "public"` because this kernel cannot enforce
  `no-network`; the tasks never use the network.
* Verified on 2026-12-05: `harbor lint` clean (also with `unpinned-image`), and one oracle and
  one nop trial per task gave rewards 1 and 0. Agent-phase times: pf-cpu 11.0 s, pf-mem 9.6 s,
  pf-io 2.9 s; whole trials 15 to 25 s.

### 3.4 Sampling

`ResourceSampler` runs each reader in its own daemon thread, on its own interval, and appends
one JSON line per sample to `samples/<job>.jsonl` (plus `mark` lines for job start and end).
A reader that fails writes an `error` line; a missing program or three failures in a row
disable it. Readers:

| Source | Interval | Fields |
| --- | --- | --- |
| `host` | 1 s | `cpu_percent` (whole VM; busy = everything but idle and iowait), `cpu_core_percent[i]`, `cpu_core_percent_max`, `load1/5/15`, `mem_used_bytes` (= total - available), `mem_available_bytes`, `swap_used_bytes`, swap in/out totals, disk read/write bytes per s and IOPS (whole disks only) |
| `proctree` | 1 s | RSS sum and process count of the Harbor process tree (API backend: this Python process and its children, which adds the profiler's own ~80 MB) |
| `docker` | 5 s | `docker stats --no-stream`: containers, CPU % (100 = one CPU), memory and PIDs of this job's containers (matched by trial name); `*_all` for every container |
| `docker_vm` | 30 s | `docker info`: CPUs and memory the daemon sees, running containers, images |
| `gpu` | 10 s | `nvidia-smi`: utilisation and memory per GPU (optional; disabled if absent) |

**The Docker Desktop VM view.** Under WSL 2 every distribution, including `docker-desktop`,
runs in one VM with one kernel, so `/proc/stat`, `/proc/meminfo` and `/proc/diskstats` read
from Ubuntu are VM-wide and include the Docker daemon, BuildKit and all containers. The
`host` reader is therefore the VM view; `docker_vm` adds the daemon's own figures (it reports
the same 24 CPUs and 31.07 GiB).

## 4. Metrics

Per job (`runs.jsonl`, one line per job):

| Metric | Definition |
| --- | --- |
| Wall time | From launching Harbor to its exit (includes Harbor start-up and the last teardown). |
| Throughput | **Correct** trials per minute of wall time: no exception and the expected reward. |
| Completed per minute | Trials with any `result.json` per minute (for comparison). |
| Trial span | First trial start to last trial end (from trial timestamps). |
| Infrastructure errors | Exceptions without a valid reward (Compose failures, `CancelledError`, missing reward file, ...) plus planned trials without a `result.json`. |
| Timeouts | `AgentTimeoutError`, `AgentSetupTimeoutError`, `EnvironmentStartTimeoutError`, `VerifierTimeoutError`. |
| Agent errors | Exceptions that still have a valid reward (for the oracle: its script exited non-zero, e.g. killed at its memory limit). |
| Wrong rewards | Valid rewards different from the expected one. |
| Phase timings | Per trial: environment setup, agent setup, agent execution, verifier, total, and overhead = total minus the four phases (log copies and the `docker compose down` teardown, which Harbor does not attribute to a phase). |
| Resources | mean, p50, p95, min, max of every sampled field; memory at start; swap growth = max swap used minus the first sample. |

Per level (`summary.json` and `summary.md`): throughput mean with a Student-t 95 % interval
across repeats (`cascadebench.stats.means.mean_ci`; no interval with one repeat), standard
deviation, speed-up over level 1 and efficiency (speed-up / level), summed counts, pooled
per-trial phase timings, and the worst repeat's resource figures (largest p95 and largest
maximum). Percentiles use linear interpolation between ranks (numpy's default).

## 5. The recommendation

### 5.1 Rule

`recommend_concurrency(evidence, criteria)` is a pure function:

1. **Gates.** A level is eligible only if, summed over its repeats, it had at most
   `max_infra_errors` infrastructure errors, `max_timeouts` timeouts and `max_wrong_rewards`
   wrong rewards; its peak VM memory use stayed at or below `vm_memory - headroom`; swap use
   grew by at most `max_swap_growth`; and, if set, its p95 CPU stayed at or below
   `max_cpu_p95`. Unmeasured memory or swap makes a level ineligible.
2. **Best.** The eligible level with the highest mean throughput (ties go to the smaller level).
3. **Candidate.** The smallest eligible level whose mean throughput is at least
   `(1 - tolerance)` times the best.
4. **Baseline.** If the baseline (4) was measured and is eligible: a candidate at or below it
   gives the baseline. A candidate above it is recommended only if its throughput interval lies
   entirely above the baseline's (`require_significant_gain`); otherwise the smallest eligible
   level within tolerance whose interval does; otherwise the baseline. With fewer than two
   repeats no interval exists, so the result stays at the baseline and is flagged.
5. **Fallbacks.** Baseline not measured: the candidate. Baseline ineligible: the largest
   eligible level below it, flagged; none: no recommendation.

Every result carries the rule that fired (`baseline`, `raised`, `baseline-no-significant-gain`,
`baseline-insufficient-evidence`, `below-baseline`, `baseline-ineligible`, `no-baseline`,
`none-eligible`), an explanation, a `needs_attention` flag and per-level verdicts with reasons.

### 5.2 Thresholds (all parameters)

| Parameter | Default | CLI flag |
| --- | --- | --- |
| VM memory | `MemTotal` of the VM (31.07 GiB) | `--vm-memory-gib` |
| Memory headroom | 8 GiB (same as `docs/HARDWARE.md`) | `--headroom-gib` |
| Throughput tolerance | 0.10 | `--tolerance` |
| Infrastructure errors, timeouts, wrong rewards | 0 each | `--max-infra-errors`, `--max-timeouts`, `--max-wrong-rewards` |
| Swap growth | 64 MiB (absorbs the kernel's background swapping; use 0 for a strict "no growth") | `--max-swap-growth-mib` |
| p95 CPU cap | none | `--max-cpu-p95` |
| Baseline | 4 | `--baseline` |
| Significant gain required | yes | `--no-significance` |

### 5.3 Rate limits for paid runs

`rate_limit_concurrency(rpm, itpm, otpm, requests_per_min_per_trial,
uncached_input_tokens_per_min_per_trial, output_tokens_per_min_per_trial, utilization)` returns
`floor(min over limits of utilization * limit / per-trial rate)` and names the binding limit.
ITPM counts uncached input **including cache writes**; cache reads do not count
(`docs/research/api_costs.md` 2.1). Example, Fable 5.2 at the Start tier with the central
per-trial load of `api_costs.md` 2.4 (4 requests, 8,200 input and 2,400 output tokens per
minute): allowances 1000 (RPM), 60.98 (ITPM), 41.67 (OTPM), so 41 trials, bound by OTPM; 33 at
80 % utilisation. Measure the per-trial rates from a pilot run's token counts; read the limits
from the Console, since the account's tier is unverified.

## 6. Running the real sweep (for the orchestrator)

Prerequisites: a quiet window (no other agent running Docker work, no benchmark jobs), Docker
Desktop running, free disk (each pf-io trial writes 1 GiB and deletes it).

```bash
cd /home/atharv/projects/CascadeBench && source scripts/env.sh
scripts/profile_concurrency.sh
```

Expected duration (estimated from single-trial times measured on 2026-12-05, not from a
sweep): level 1 about 8 minutes per job (24 trials of 15 to 25 s), level 2 about 4, level 4
about 2.5, levels 6 to 12 one to two minutes each, so about 20 minutes per round and about an
hour for 3 rounds. Stop with a single Ctrl-C: the running job gets one SIGINT, Harbor tears its
containers down, no further job starts, and the report covers the finished jobs. Re-run with
`PROFILE_SWEEP_ID=<id>` to resume; finished jobs are skipped.

Output: `.scratch/prof/sweeps/<id>/summary.md` (read this), `summary.json`, `runs.jsonl`,
`sweep.json`, `samples/`, `logs/`, `jobs/` (Harbor job directories).

## 7. Reading the result

* **Gates first.** Any level with infrastructure errors, timeouts or wrong rewards needs
  investigating before its throughput means anything; read its `exception_types` and the trial
  logs under `jobs/`. A wrong reward from the oracle under load (for example pf-mem killed at
  its memory limit) is a reliability failure, not noise.
* **Speed-up curve.** Near-linear speed-up means the machine is not the bottleneck; a flat
  curve means something saturates. The phase timings say what: growing *agent execution* is CPU
  or memory-bandwidth contention (pf-cpu is fixed work); growing *environment setup* is the
  Docker daemon and BuildKit (Harbor also serializes trial starts with a blocking 0.2 s
  `docker info`, `docs/harbor/jobs.md` 2.2); growing *overhead* is teardown (`docker compose
  down`, 3.6 s for one trial).
* **Resources.** Peak memory and memory increase against the 23 GiB ceiling; swap growth
  should be zero on a quiet machine; p95 CPU near 100 % means the VM's 24 CPUs are saturated;
  disk p95 shows whether pf-io jobs compete for the virtual disk.
* **Intervals.** With 3 repeats the t quantile is 4.30, so intervals are wide unless jobs are
  very repeatable. Overlapping intervals keep the baseline: the rule prefers 4 unless a raise is
  clearly better. More repeats narrow the intervals.
* `needs_attention` or a rule other than `baseline`/`raised` means: read the explanation
  before using the number.

## 8. What synthetic profiling can and cannot tell you

It **can** measure, before any benchmark task exists:

* Harbor and Docker orchestration cost and how it scales: image build from cache, container
  start, the serialized trial start, separate-verifier containers, teardown;
* whether the infrastructure stays reliable at a level (no Compose failures, no timeouts, no
  wrong grades under load);
* how loads of known size (1 CPU of compute, 1 GiB of memory, 1 GiB of fsync'd writes per
  trial) share the VM's CPUs, memory and virtual disk.

It **cannot** tell you:

* **How real agents behave.** A real trial mostly waits on a model API for minutes; the oracle
  finishes in seconds. Fixed per-trial overhead is a much larger share of a synthetic trial, so
  the synthetic speed-up curve understates what concurrency gains when trials are long and
  mostly idle, and says nothing about API latency.
* **Rate limits.** They usually bind before the machine for paid runs; use section 5.3.
* **Real resource profiles.** Real task images are larger, may build `RUN` layers, install
  packages, use the network, and an agent may run test suites or compilers in the container.
  Each trial's declared `cpus` and `memory_mb` are hard caps, so the static bound in section 1
  holds whatever the task does, but actual use can be far from the synthetic loads.
* **Long-run effects:** disk filling (storage is not enforced), BuildKit cache growth, memory
  leaks in long sessions, thermal throttling over hours.
* **Effects of other work on the machine.** Measurements are only meaningful in a quiet window;
  the report records running containers and load at the start.

Re-run the sweep with the real tasks once they exist (`--tasks <dir>` with the oracle, which
exercises their images and verifiers), and confirm the chosen level with a small paid pilot
whose token rates feed the rate-limit bound.

## 9. Functional check of the driver (non-representative)

On 2026-12-05 the driver ran once end to end to prove it works:
`scripts/profile_concurrency.sh` with `PROFILE_TASKS=tasks/smoke/hello-smoke`,
`PROFILE_LEVELS=1,2`, `PROFILE_TRIALS=2`, `PROFILE_REPEATS=2`, `--non-representative
--no-require-quiet` (results in `.scratch/prof/functional/func-20261206/`). Backend: `api`
(`cascadebench.harbor`). 4 jobs, 8 trials, all with reward 1, no errors, no leftover
containers, no sampler errors. **These numbers are not representative**: another agent's 4
containers were running, the smoke task is trivial, and two trials per job is far too few.
For the record only: 4.42 and 7.93 correct trials per minute at levels 1 and 2.

## 9a. The measured sweep (2026-12-05)

Full report: `docs/profiling/sweep-20261206-main.md` (and `.json`). Quiet machine
(0 containers running, load average 0.00), oracle agent only (no cost), the three synthetic
load tasks `pf-cpu`, `pf-io`, `pf-mem`, levels 1, 2, 4, 6, 8, 12, 3 repeats each, 24 trials per
job: 18 jobs, 432 trials. **Every trial produced the expected reward: 0 infrastructure
errors, 0 timeouts, 0 wrong rewards, 0 swap growth, 0 leftover Compose projects.**

| Level | Throughput, trials/min (95% CI) | Speed-up vs 1 | CPU % p95 | Peak VM memory used | Mean trial time |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | 2.97 [2.88, 3.05] | 1.00 | 6.8 | 2.5 GiB | 20.2 s |
| 2 | 5.67 [5.63, 5.71] | 1.91 | 11.4 | 2.5 GiB | 20.4 s |
| 4 | 10.64 [10.49, 10.80] | 3.59 | 19.4 | 3.6 GiB | 21.0 s |
| 6 | 14.65 [14.06, 15.25] | 4.94 | 27.0 | 3.6 GiB | 22.2 s |
| 8 | 18.05 [17.62, 18.48] | 6.08 | 34.5 | 4.7 GiB | 23.4 s |
| 12 | 23.82 [23.57, 24.07] | 8.03 | 51.2 | 5.8 GiB | 26.1 s |

Reading it:

* The driver's rule recommends **12** (its intervals do not overlap level 4's). Throughput is
  still rising at 12 and the machine is far from saturated (CPU about half, memory 5.8 GiB of
  31). Levels above 12 were not tested, so this sweep does not locate the knee.
* Speed-up is sub-linear (8.0x at 12) mainly because Harbor serializes trial starts and every
  trial pays about 4 to 5 s of teardown; per-trial time grows from 20 to 26 s.
* **Do not adopt 12 as the default for real tasks.** The default in `configs/default.toml`
  stays at 4. The declared limits of the real benchmark (2 CPUs, 4096 MiB per trial) allow
  at most 5 concurrent trials by memory in this 31 GiB VM; real agent trials are long and
  mostly idle, so the binding constraints will be the declared limits and provider rate
  limits, not these synthetic numbers. Raise it per experiment with `--concurrency`, and
  re-run this sweep on the real tasks once they exist.
* One interrupted job (level 1, repeat 3) was killed by a server restart; its half-finished
  directory was kept as evidence (`...-c01-r3`) and the driver re-ran it under the name
  `...-c01-r3-a2`. (Resume matches finished jobs by level and repeat, so a re-run under an
  `-aN` name counts as done.)

## 10. Module reference

| Module | Contents |
| --- | --- |
| `profiling.summary` | `MetricSummary`, `percentile`, `summarize`, `summarize_records` |
| `profiling.readers` | `HostReader`, `ProcessTreeReader`, `DockerStatsReader`, `DockerInfoReader`, `GpuReader`, `default_readers` (all with injectable data sources) |
| `profiling.sampler` | `ResourceSampler` (context manager, `mark`, `records`, `samples`, `summary`) |
| `profiling.harbor_adapter` | `HarborJobSpec`, `run_harbor_job`, `JobRun`, `TrialObservation`, `load_job_trials`, `classify_trial`, `preflight_dry_run` |
| `profiling.sweep` | `SweepConfig`, `plan_runs`, `run_sweep`, `measure_run`, `aggregate_level`, `summarize_sweep`, `LevelRun`, `LevelResult` |
| `profiling.recommend` | `RecommendationCriteria`, `LevelEvidence`, `recommend_concurrency`, `rate_limit_concurrency`, `static_capacity`, `combine_bounds` |
| `profiling.report` | `write_sweep_report`, `render_markdown` |
| `profiling.taskgen` | `ProfilingTaskParams`, `render_tasks`, `write_tasks`, `check_tasks`, `expected_results` |
| `profiling.cli` | `python -m cascadebench.profiling {sweep,recommend,rate-limit,sample,tasks}` |

Tests: `tests/profiling/` (`pytest tests/profiling -q`; the one Docker test is marked
`docker` and `slow` and runs a single oracle trial of the smoke task).
