# Single-machine setup and command reference

Everything in CascadeBench runs on one Windows workstation: research, development,
task generation, Docker validation, Harbor oracle runs, paid evaluations, analysis,
and optional local-model inference. Linux work happens inside WSL2; Docker Desktop
provides the engine. There are no cross-device or macOS steps.

Every command in this file was run on the reference workstation on 2026-12-05
unless it is marked *(not yet run)*.

## 1. The reference workstation

Measured, not assumed (full report: `docs/HARDWARE.md`, regenerate with
`bash scripts/diagnose.sh`):

| Component | Value |
| --- | --- |
| CPU | Intel Core Ultra 9 285K, 24 cores, 24 threads |
| Host RAM | 64 GiB installed (63.46 GiB usable by Windows) |
| GPU | NVIDIA GeForce RTX 5090, 32,607 MiB, driver 621.24 |
| Disk | 2 TB NVMe; the WSL and Docker virtual disks grow on `C:` |
| OS | Windows 11 Home build 26300; WSL 2.5.9.0, kernel 6.6.87.2; Ubuntu 26.04 |
| WSL VM | 24 CPUs, **40 GiB memory cap**, 39 GiB visible to Ubuntu, 10 GiB swap |
| Docker | Docker Desktop, Engine 29.9.2, Compose v5.6.1, WSL2 backend, `nvidia` runtime present |

On 2026-12-07 the WSL memory cap was raised from the default of about 31 GiB.
The workstation sets the cap in `%USERPROFILE%\.wslconfig`.

```ini
[wsl2]
memory=40GB
```

After restarting WSL, Ubuntu and Docker both reported about 39 GiB usable.
The concurrency sweep below was measured with the earlier cap. The default is
four trials.

## 2. One-time setup

### 2.1 Start Docker Desktop

Docker Desktop does not start automatically on this machine. Start it from the
Start menu (or `"C:\Program Files\Docker\Docker\Docker Desktop.exe"`), then check
from Ubuntu:

```bash
docker info --format '{{.ServerVersion}} {{.NCPU}} CPUs {{.MemTotal}} bytes'
```

WSL integration with the default distro (`Ubuntu`) is already enabled.

### 2.2 Project location

The repository lives on the WSL ext4 filesystem, not under `/mnt/c`:

```bash
cd ~/projects/CascadeBench
```

From Windows tools the same files are at `\\wsl.localhost\Ubuntu\home\atharv\projects\CascadeBench`.
Do not clone a second copy under `C:\`; drvfs is slow, loses executable bits and
invites CRLF line endings.

### 2.3 Python toolchain (user-level, no sudo)

```bash
curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 INSTALLER_NO_MODIFY_PATH=1 sh
source scripts/env.sh        # puts ~/.local/bin and .venv/bin on PATH
uv sync                      # creates .venv with CPython 3.13 and the locked dependencies
harbor --version             # 0.28.0
```

`uv sync` installs exactly what `uv.lock` pins. Harbor is pinned to `==0.28.0`
because its trial and result semantics are part of the experimental record.

### 2.4 The project shell environment

Source this in every shell before working:

```bash
source scripts/env.sh
```

It changes nothing outside the current shell. It:

- puts `uv` and the project virtualenv first on `PATH`;
- sets `HARBOR_TELEMETRY=0` (otherwise Harbor reports agent names, model names,
  token totals, cost and mean reward to PostHog);
- sets `LITELLM_LOCAL_MODEL_COST_MAP=True` (otherwise naming any model makes
  LiteLLM download its price table from GitHub at import time).

## 3. Hardware and software diagnostics

```bash
bash scripts/diagnose.sh                                   # print the report
bash scripts/diagnose.sh --markdown docs/HARDWARE.md --json .scratch/hardware.json
bash scripts/diagnose.sh --per-trial-memory-gib 4 --memory-headroom-gib 8
```

Exit status is non-zero if any expectation check fails. The report includes a
memory-derived upper bound on concurrent trials. `--io-test` (1 GiB write/read
with fsync) is off by default.

## 4. Local tests

```bash
pytest -q -n 6                      # whole suite
pytest -q -n 6 -m "not docker"      # skip tests that start containers
pytest -q -m docker                 # only the Docker integration tests
ruff check src tests
```

Test markers: `docker` (needs the engine), `slow`, `paid` (would spend API
credit; never selected unless explicitly authorised).

## 5. Docker and Harbor validation with the smoke task

`tasks/smoke/hello-smoke` is the smallest task that exercises every trial stage
(image build, agent phase, artifact hand-off, separate verifier, reward). The
oracle must score 1 and the do-nothing agent 0.

```bash
source scripts/env.sh
mkdir -p .scratch/jobs .scratch/tmp
export TMPDIR="$PWD/.scratch/tmp"     # keep Harbor and Compose off the shared 16 GB /tmp tmpfs
harbor lint tasks/smoke/hello-smoke
harbor run -p tasks/smoke/hello-smoke -a oracle -o .scratch/jobs -n 1 -y --quiet < /dev/null
harbor run -p tasks/smoke/hello-smoke -a nop    -o .scratch/jobs -n 1 -y --quiet < /dev/null
```

Observed on 2026-12-05: oracle reward 1.0 (twice), nop reward 0.0 (twice),
13 to 16 s per trial, no containers left behind.

Never judge a Harbor run by its exit code: `harbor run` exits 0 even when trials
error. Read each trial's `result.json` (the runner does this for you).

## 6. Things that behave differently on this machine

- **Network isolation.** Harbor cannot enforce `network_mode = "no-network"` or
  `"allowlist"` on the Docker Desktop WSL2 kernel (it lacks `CONFIG_NFT_FIB_INET`),
  and a task that declares either aborts the *whole job*. Tasks declare
  `network_mode = "public"`; network independence is verified with a Compose
  overlay that sets `network_mode: none`.
- **`/tmp` is a 16 GB RAM-backed tmpfs** shared by every process. Give Harbor its
  own `TMPDIR` on disk.
- **Stale Docker build context.** Two generated tasks with a same-named,
  same-sized file written within 4 ms can get each other's file baked into the
  image. Task snapshots get content-derived modification times to prevent this.
- **Every Harbor process prints `fatal: bad revision 'HEAD'`** until the
  repository has its first commit. It is harmless.

## 7. Credentials and paid runs

The runner enforces the following rules for paid runs:

- The experiment key lives in `.env.experiment` (git-ignored, mode 0600) under
  the non-standard name `CASCADEBENCH_ANTHROPIC_API_KEY`, never `ANTHROPIC_API_KEY`
  and never `.env.local` (Harbor loads that automatically).
- Harbor is started from a scrubbed environment, so the developer's own Claude
  Code login, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_*` tuning variables and any other
  key never reach an experiment.
- No paid trial launches unless the budget ledger holds an explicit authorisation
  for that experiment, recorded on the user's instruction.

See `docs/harbor/agents.md` section 11 for the evidence behind each rule.

## 8. The `cb` command line

Every workflow below goes through one command, `cb` (installed into the
virtualenv by `uv sync`; full reference: `docs/CLI.md`). Start every session with:

```bash
cd ~/projects/CascadeBench && source scripts/env.sh
cb doctor          # Docker, pinned Harbor, telemetry off, free space, leftovers, stray credentials
```

`cb doctor` takes about a second and exits non-zero on a hard problem.

## 9. Task acceptance gates

A task is not used in an experiment until it passes the gates (`docs/VALIDATION.md`):

```bash
cb validate tasks/smoke/hello-smoke                      # static + Docker gates (oracle/nop only, free)
cb validate --static-only generated/<family>/*           # quick static pass over many tasks
cb validate --benchmark --report-dir docs/validation tasks/smoke/hello-smoke
```

Exit codes: 0 every gate the framework can evaluate passed (`pass-auto0`),
1 a gate failed, 2 incomplete (a required gate did not run or produced no
evidence), 64 usage error. Paid and human-review gates are listed as outstanding,
never passed silently; `--require-accepted` makes them count. Results are cached
by task digest, gate code and settings, so an unchanged task is not rebuilt.

Observed: the smoke task passes all 27 implemented zero-cost gates (9 outstanding by
design).

## 10. Benchmark generation

Tasks are generated deterministically from (family, family version, master seed,
index) into immutable, content-addressed directories (`docs/GENERATION.md`):

```bash
cb generate families
cb generate generate --family example-only --seed-name toy --seed 20261205 --public --indices 0-2 --out generated/toy
cb generate verify generated/toy/manifest.json --out-root generated/toy     # regenerate and compare digests
cb generate crosscheck --family example-only --seed 20261205 --indices 0-2  # same bytes under Python 3.11 and 3.14
```

`cb generate families` lists the registered families: the toy marked `EXAMPLE ONLY - NOT A
BENCHMARK TASK`, the anchor `fertilizer` (`fertilizer-measurements`, a calibration row),
`pipeline` (`fertilizer-pipeline`, frozen) and `c1d1` (`cascade-c1d1`, the first engine cell,
under construction). The research design is in `docs/ENGINE_DESIGN.md` and `docs/EXPANSION_PLAN.md`.
A family must pass `cb validate` and an independent review before more are generated from its
design; see `docs/VALIDATION.md`.

## 11. Experiments, checkpoints and recovery

An experiment is a TOML spec: tasks, conditions (agent, model, settings), attempts
per task K, retry policy (`docs/RUNNER.md`). The zero-cost example:

```bash
cb run configs/experiments/smoke-free.toml --dry-run     # plan, Harbor commands, cost; writes nothing
cb run configs/experiments/smoke-free.toml               # 16 trials, about 2 minutes
cb status jobs/smoke-free
cb analyze jobs/smoke-free --pair oracle:nop
```

Concurrency comes from `--concurrency N`, else the spec, else
`settings.concurrency.trials` (default 4 in `configs/default.toml`; override per
machine in `configs/local.toml` or with `CASCADEBENCH__CONCURRENCY__TRIALS`). It may
change between invocations, never inside a running batch.

**Checkpoint recovery.** Every unit (task, condition, attempt) is journalled. After
Ctrl-C, `cb stop`, a crash, a reboot or a `kill -9`:

```bash
cb status jobs/<experiment>       # what is done, open batches, damaged trials, blocked batches
cb resume jobs/<experiment>       # recovers open batches, sweeps orphaned containers, runs the rest
cb cleanup --dry-run              # orphaned Compose projects / temp dirs of this project, if any
```

Each unit ends with exactly one accepted result. Verified on this machine by killing
the runner mid-batch and resuming (all 16 units, one result each, no leftovers). A
batch the runner cannot reconcile automatically is marked `blocked` and the runner
refuses to continue until a human decides (`cascadebench.runner.resolve_blocked`).

## 12. Statistical analysis

```bash
cb analyze jobs/<experiment> --pair A:B --pair A:C --invalid-policy exclude --out analysis.json
```

Task-clustered intervals, paired comparisons with Holm-adjusted p-values, and the
counts a paper must report (`docs/STATISTICS.md`). The random seed is derived from
the experiment's spec hash and recorded. Trials without a valid reward are never
dropped silently: choose `exclude` (primary) or `count_as_zero` (sensitivity), and
report both. Declare the `--pair` list before looking at results.

## 13. Concurrency profiling

```bash
scripts/profile_concurrency.sh                    # levels 1,2,4,6,8,12; refuses to start on a busy machine
cb profile recommend --results-dir .scratch/prof/sweeps/<id>   # recommendation with explicit criteria
cb profile rate-limit --rpm R --itpm I --otpm O \
  --requests-per-min r --input-tokens-per-min i --output-tokens-per-min o  # bound from provider limits
```

Measured on 2026-12-05 (quiet machine, 432 oracle trials, no errors): throughput rose
from 2.97 trials/min at 1 to 10.6 at 4 and 23.8 at 12 (8.0x), with CPU about 51% and 5.8 GiB
of memory at level 12; levels above 12 were not tested (`docs/profiling/sweep-20261206-main.md`).
The default stays at 4 until the real tasks are profiled.

The sweep uses synthetic CPU, memory and I/O tasks (`tasks/profiling/`). It measures
Harbor and Docker overhead on this machine, not the cost of real agent tasks, so it
is repeated once the real tasks exist. Use the smallest of: the sweep's
recommendation, the memory bound from `bash scripts/diagnose.sh`, and (for paid runs)
the rate-limit bound. Results: `docs/PROFILING.md`.

## 14. Budget and paid runs

Read-only commands:

```bash
cb budget estimate configs/experiments/<spec>.toml     # labelled ASSUMPTION until pilot data exists
cb budget status --ledger <path>
cb budget verify --ledger <path>
```

A paid run needs, in this order, all done by the budget owner (never by an agent):

1. A dedicated Console workspace and API key with a spend limit, auto-reload off.
2. `.env.experiment` (mode 0600) containing `CASCADEBENCH_ANTHROPIC_API_KEY=...`; only
   that variable, plus any the spec allow-lists, reaches Harbor.
3. `cb budget grant` (records the credit) and `cb budget authorize` (records the
   experiment and its dollar limit, in the owner's own words), both confirmed at a terminal.
4. A spec with a pinned Claude Code version and explicit effort
   (`configs/experiments/pilot-template.toml` shows every field to fill).
5. `cb run SPEC --dry-run --ledger <path>`, then the real run, then the first-paid-run
   checklist in `docs/harbor/agents.md` section 11.3.

The runner re-checks the authorisation and reserves the worst-case cost before every
paid batch, caps each trial's spend, books actual cost from each trial (conservatively
for killed trials), and halts if spend runs ahead of the estimate.

## 15. Optional local models

The installed Qwen3.6 Q4_K_M model ran on the RTX 5090 at a configured
65,536-token context on 2026-12-07. Harbor's Terminus-2 configuration passed a
dry run. The measured resource use and prompt-size checks are in
[Local model smoke check](LOCAL_MODELS.md#smoke-check-results). Report the
quantization and runtime with any local results.

## 16. Document map

| Document | What |
| --- | --- |
| `docs/HARDWARE.md` | measured workstation report |
| `docs/CLI.md` | every `cb` command and exit code |
| `docs/RUNNER.md` | experiment runner, batches, resume, retries, paid path |
| `docs/VALIDATION.md` | acceptance-gate catalogue and open thresholds |
| `docs/GENERATION.md` | deterministic task generation |
| `docs/STATISTICS.md` | analysis guide (derivations: `docs/research/eval_statistics.md`) |
| `docs/PROFILING.md` | concurrency profiling method and results |
| `docs/E2E_FREE_PILOT.md` | the recorded zero-cost end-to-end run |
| `docs/LOCAL_MODELS.md` | optional local inference assessment |
| `docs/harbor/` | Harbor 0.28.0 ground truth: tasks, jobs, agents |
| `docs/research/` | benchmark rigor, evaluation statistics, API costs |
| `docs/reviews/` | independent adversarial reviews and their resolutions |
| `docs/INDEX.md` | one line for every file in `docs/`: what it is, who it is for, its status |
| `docs/METHODOLOGY.md` | the benchmark's method, with what is built, reviewed and planned |
| `docs/THREATS_TO_VALIDITY.md` | threats to validity and limitations, and what each result type can support |
| `docs/REPRODUCIBILITY.md` | how to reproduce the work, and what is deterministic, secret or hardware-dependent |
