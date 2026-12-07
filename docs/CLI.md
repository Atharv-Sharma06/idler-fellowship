# The `cb` command line

One command for the whole lifecycle: health checks, task validation, generation, profiling,
experiments, analysis, budget, and cleanup. It wraps the packages documented in
`docs/RUNNER.md`, `docs/VALIDATION.md`, `docs/GENERATION.md`, `docs/PROFILING.md`,
`docs/STATISTICS.md` and `docs/HARDWARE.md`; it adds no experimental logic of its own.

Code: `src/cascadebench/cli/` (`cb = "cascadebench.cli:app"` in `pyproject.toml`; also
`python -m cascadebench.cli`). Tests: `tests/cli/`. A worked zero-cost run of every step is in
`docs/E2E_FREE_PILOT.md`.

```bash
source scripts/env.sh        # puts .venv/bin (and so `cb`) on PATH, sets HARBOR_TELEMETRY=0 etc.
cb --help
cb COMMAND --help
```

## 1. Conventions

**Exit codes** (every command):

| Code | Meaning |
| --- | --- |
| 0 | success |
| 1 | a check failed, or an operation failed (the message says what) |
| 2 | usage error (unknown option, missing argument, invalid value); for `cb validate` only: incomplete |
| 3 | refused by a safety rail: paid run without ledger or authorization, template placeholders, budget write without terminal or confirmation, cleanup without confirmation |
| 4 | `cb run` / `cb resume` stopped before every unit had its outcome (continue with `cb resume`) |
| 64 | `cb validate` only: usage error (because 2 means incomplete there) |
| 130 | interrupted outside a run (Ctrl-C) |

Pass-through commands (`cb diagnose`, `cb generate ...`, `cb profile ...`) return the wrapped
module's own exit code.

**Settings.** Every command loads `cascadebench.config.load_settings()`: `configs/default.toml`,
then `configs/local.toml`, then `CASCADEBENCH__SECTION__KEY` variables. Default directories
(`paths.jobs`, `paths.cache`) and the default concurrency (`concurrency.trials`) come from there;
`cb` hard-codes none of them. An invalid setting is reported as exit 1.

**Paths.** A relative path you give for something that must exist (a spec, a task, a run
directory, a settings file) is resolved against the current directory, and if nothing is there,
against the repository root, so `cb` works the same from any directory. Paths for things to be
written (`--run-dir`, `--out`, `--report-dir`, `--ledger`) are resolved against the current
directory.

**Free versus paid.** Only the `oracle` and `nop` agents are free. Nothing in `cb` starts a paid
agent unless (1) the spec names one, (2) `--ledger` points at a ledger on which the budget owner
recorded an authorization for that experiment name with enough headroom, and (3) the person at
the terminal types the experiment name to confirm. The runner's own budget gate then checks again
and reserves the upper estimate (see `docs/RUNNER.md` section 7).

## 2. Health and diagnostics

### `cb doctor [--json] [--no-leftovers] [--min-free-repo-gib G] [--min-free-tmp-gib G]`

Runs in about a second. Checks, each `ok`, `warn` or `fail`:

| Check | Fails when |
| --- | --- |
| `docker`, `docker.compose` | the engine does not answer `docker info` within 15 s, or `docker compose` is unusable |
| `harbor.version`, `harbor.bin` | the installed Harbor is not the pinned 0.28.0, or the venv has no `harbor` |
| `env.HARBOR_TELEMETRY`, `env.LITELLM_LOCAL_MODEL_COST_MAP` | not `0` / `True` as `scripts/env.sh` sets them (cb gives Harbor a clean environment anyway, but manual `harbor` commands in this shell would not be covered) |
| `credentials.experiment` | a variable named in `.env.experiment`, or a `CASCADEBENCH_*_KEY`/`_TOKEN`-style name, is set in this shell |
| `credentials.developer` | (warn) credential-like or agent-tuning variables are set (`ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `*_API_KEY`, `*_TOKEN`, ...). **Names only; values are never read into the report.** |
| `credentials.env_file`, `credentials.env_local` | (warn) `.env.experiment` not mode 0600; a `.env.local` in the root (Harbor loads it from its working directory) |
| `disk.repository`, `disk.tmp`, `disk.tmpdir` | free space below the minimum (default 5 GiB on the repository filesystem, 1 GiB in `/tmp`; warnings below 50 and 4 GiB) |
| `harbor.orphans`, `harbor.temp_dirs` | (warn) orphaned Compose projects or stale Harbor temp dirs of this project exist (see `cb cleanup`) |

Exit 1 when any check fails.

### `cb diagnose [OPTIONS]`

Pass-through to `python -m cascadebench.hardware` (`scripts/diagnose.sh`): the hardware and
software report with expectation checks. Every option is passed on (`--quiet`, `--json PATH`,
`--markdown PATH`, `--io-test`, `--per-trial-memory-gib`, ...; `cb diagnose --help` lists them).
Exit 1 when an expectation fails.

## 3. Tasks

### `cb validate TASK_DIR... [options]`

The acceptance gates of `docs/VALIDATION.md`, through the `cascadebench.validation.Validator`
API. By default the Docker gates run too (oracle and nop agents only, so free); results are
cached per gate, so an unchanged task is not re-run.

| Option | Effect |
| --- | --- |
| `--no-docker` / `--static-only` | static gates only (no container starts) |
| `--repeats R` | oracle and nop trials per task (default 3; an outcome setting, so it is part of the cache key) |
| `--gate ID` (repeatable) | evaluate only these gates (the verdict is then `incomplete` by design); with `--benchmark` it selects benchmark gates |
| `--report-dir DIR`, `--report-stem STEM` | write `STEM.json` and `STEM.md` per task (default stem: the directory name) |
| `--benchmark` | also evaluate the benchmark gates over the given tasks |
| `--concurrency N` | Docker trials at once; default `settings.concurrency.trials` |
| `--job-prefix P` | Harbor job-name prefix (default `vg`) |
| `--no-cache`, `--cache-dir`, `--work-dir`, `--controls-dir` | defaults: `<settings paths.cache>/validation`, `.scratch/validation`, `controls/` |
| `--settings-file F`, `--set KEY=VALUE` | other validation settings (JSON values) |
| `--require-accepted` | exit 0 only for the verdict `accepted` (then `pass-auto0` exits 2) |
| `-v` | list passing gates too (by default only gates that did not pass are listed) |

Exit codes, derived from each report's verdict (the same policy as
`python -m cascadebench.validation`, `cascadebench.validation.report.exit_status`):

| Code | Meaning |
| --- | --- |
| 0 | every gate the framework can evaluate ran and passed (`pass-auto0` or `accepted`); PAID, HUMAN and not-yet-implemented gates are outstanding by design and listed |
| 1 | at least one gate failed |
| 2 | incomplete: nothing failed, but a required gate was not run or not evaluated (Docker gates not requested, blocked, a gate whose runs produced no evidence, a `--gate` selection, an unknown verdict); also `pass-auto0` under `--require-accepted` |
| 64 | usage error: unknown gate id or a gate of the wrong level, invalid settings, missing `TASK_DIR`, unknown option |

With several tasks: 1 if any report failed, else 2 if any is incomplete, else 0.

### `cb generate SUBCOMMAND [OPTIONS]`

Pass-through to `python -m cascadebench.generate` (`docs/GENERATION.md`): `families`,
`generate`, `verify`, `crosscheck`, `mark-used`, `public`, `mtimes`. For example
`cb generate generate --family example-only --seed-name toy --seed 20261205 --public --indices 0-2 --out generated/toy`.
`cb generate SUBCOMMAND --help` shows the module's own help.

### `cb profile SUBCOMMAND [OPTIONS]`

Pass-through to `python -m cascadebench.profiling` (`docs/PROFILING.md`): `sweep`, `recommend`,
`rate-limit`, `sample`, `tasks`. `scripts/profile_concurrency.sh` remains the recommended way
to start the full sweep (it sets the defaults and `TMPDIR`). The profiler only recommends a
concurrency; it never changes the settings.

## 4. Experiments

An experiment is a TOML spec (`docs/RUNNER.md` section 2). Examples: `configs/experiments/`.

### `cb run SPEC.toml [--dry-run] [--concurrency N] [--run-dir DIR] [--name NAME] [--ledger PATH] [--max-batches N]`

Runs (or continues, in the same run directory) every unit of the spec through
`cascadebench.runner.run`, with Ctrl-C and SIGTERM turned into a graceful stop.

* `--dry-run`: prints the plan (tasks with digests, batches, the exact Harbor commands, the cost
  lines and the budget gate's read-only answer for paid specs) and writes nothing.
* `--concurrency N`: Harbor `-n` for the batches this invocation launches (default: the spec's
  `concurrency`, else `settings.concurrency.trials`). It may differ between invocations.
* `--run-dir DIR`: default `<settings paths.jobs>/<experiment name>`.
* `--name NAME`: run the spec under another experiment name (prefix of every Harbor job name,
  and the experiment name on the budget ledger); recorded in the frozen `spec.json`.
* `--max-batches N`: launch at most N batches, then stop (exit 4).
* A template with `<<FILL: ...>>` placeholders is refused (exit 3) with the list of placeholders.
* Free specs check that Docker answers before anything is written.
* Paid specs (any agent but oracle and nop): refused (exit 3, nothing written) without
  `--ledger`, or when the gate preview on that ledger is not `would pass`; otherwise the plan and
  cost are shown and the experiment name must be typed at a terminal (`--yes-i-am-the-user`
  allows a non-terminal stdin, the confirmation line is still read; **agents must never pass
  it**). The runner's gate then checks and reserves again before each paid batch.

Exit 0 when every unit has its accepted result, 4 when stopped earlier, 3 when refused, 1 on an
error (another runner holds the run directory, a different spec in it, a modified snapshot, an
aborted Harbor job).

### `cb resume RUN_DIR [--concurrency N] [--ledger PATH] [--max-batches N]`

Continues with the frozen `spec.json`: recovers open batches (waits for a Harbor process left by a
dead invocation, sweeps its orphaned Compose projects, reconciles its trials), then runs every
unit still without an accepted result in fresh batches. Same rails and exit codes as `cb run`.

### `cb status RUN_DIR [--json]`

Read-only (takes no lock): units by journal state, accepted trial statuses, per-condition counts
and mean reward over valid rewards with their `n`, open and closed batches (and, for an open
batch, whether its Harbor job lock is still held), damaged trials, the last event, and whether a
runner works on the directory (found through `/proc/locks`, without touching `runner.lock`).

### `cb stop RUN_DIR [--no-wait] [--timeout S]`

Finds the runner working on `RUN_DIR` (the pid recorded in `runner.lock`; fallbacks:
`/proc/locks`, then the pid of the last `run.start` event) and writes its stop request through
`cascadebench.runner.request_stop` (`RUN_DIR/stop.request`). The runner polls for it during and
between batches and then behaves exactly as on Ctrl-C: the running batch gets one SIGINT, Harbor
marks in-flight trials `CancelledError` and tears its containers down, the batch is reconciled,
no further batch starts. `cb stop` itself sends no signal to anything, so it can never become a
second SIGINT during Harbor's teardown (which orphans containers), and it works for runners
started from Python as well as from `cb`. By default it waits (up to 600 s) for the runner to
exit. Nothing running: exit 0, and no request is left behind for a later runner (a request older
than the runner's lock is discarded unread). To stop a runner by hand: Ctrl-C in its terminal, or
`kill -INT <pid>` of the `cb run`/`cb resume` process; never `kill -9`.

### `cb analyze RUN_DIR [--pair A:B ...] [--invalid-policy exclude|count_as_zero] [--unpaired error|drop] [--adjustment holm|bh|by] [--confidence C] [--seed N] [--out FILE] [--allow-incomplete]`

Reads `RUN_DIR/results.jsonl` and calls `cascadebench.stats.evaluation_report` with
`expected_attempts` = the spec's K and an explicit `numpy.random.default_rng(seed)`. The seed is
`cascadebench.seeds.derive_seed(int(spec_hash, 16), "cascadebench.cli.analyze", "v1")` unless
`--seed` is given; seed and derivation are recorded. Prints a summary (per condition: tasks,
attempts, mean, primary interval and method, record counts; per pair: difference, interval, paired
t p, adjusted p, sign-flip p; every note) and writes JSON (default `RUN_DIR/analysis.json`) with
the run's spec hash, the SHA-256 of `results.jsonl`, the record count, the RNG and the full report.

* `--pair` defines the comparison family over which p-values are adjusted; declare it before
  looking at the data.
* `--invalid-policy` is required when any trial is unusable (flagged invalid, no reward, or
  absent); there is no silent default. Use `exclude` as the primary analysis and `count_as_zero`
  as the sensitivity analysis (`docs/STATISTICS.md`).
* An incomplete run is refused unless `--allow-incomplete`.

## 5. Budget

`cb budget status|verify` read a ledger; `cb budget estimate` reads a spec; none writes anything.
`--ledger` never has a default: there is no implicit "real" ledger.

* `cb budget status --ledger PATH [--experiment NAME]`: granted, spent, reserved, available;
  per experiment the authorized limit, headroom and open reservations. A missing file is an error
  (exit 1), so a typo is not mistaken for an empty ledger.
* `cb budget verify --ledger PATH [--expected-head SEQ:HASH]`: hash chain, head anchor and
  accounting rules; exit 1 on any problem.
* `cb budget estimate SPEC.toml [--ledger PATH]`: per paid condition the model's list price from
  `configs/pricing.toml`, trials = tasks x K, expected and upper totals from the condition's
  `[conditions.cost]`, labelled `ASSUMPTION (not measured)` until pilot data exists; with
  `--ledger`, the gate's read-only answer. Refuses a template (exit 3). A paid condition without
  an estimate: exit 1.

**Writes, for the budget owner only:**

* `cb budget grant --ledger PATH --amount USD --source TEXT --ref ID --instruction "own words" [--note]`:
  records credit; confirm by typing the `--ref` value (a grant belongs to no experiment).
* `cb budget authorize --ledger PATH --experiment NAME --limit USD --approved-by NAME --instruction "own words" [--note]`:
  records an authorization (`budget.record_authorization`); the limit replaces any earlier one;
  confirm by typing the experiment name.

Both require the explicit ledger path, a positive amount, the owner's words, and a confirmation
typed at a terminal. When stdin is not a terminal they refuse (exit 3, nothing written) unless
`--yes-i-am-the-user` is given, in which case the confirmation line is still read from stdin and
must match. **Agents, and scripts written by agents, must never pass `--yes-i-am-the-user`, and
must never run `grant` or `authorize` against a real ledger.** The tests use temporary ledgers
only.

## 6. Cleanup

### `cb cleanup [--dry-run] [--yes] [--min-age-minutes M] [--include-unmatched]`

Lists, and after confirmation removes, Harbor leftovers that belong to this project only:

* **Orphaned Compose projects**: names derived from a trial directory under `settings.paths.jobs`
  or `.scratch/` (or, for containers, Compose labels pointing into the repository), whose job lock
  is free (checked without creating the lock file), whose job, job directory or trial directory no
  running process mentions on its command line, and whose trial is at least `M` minutes old
  (default 5). Removal: `docker compose -p NAME down --rmi local --volumes --remove-orphans`, then
  labelled networks and images (`cascadebench.harbor.remove_projects`).
* **Stale Harbor temp dirs**: `tmpXXXXXXXX` directories holding only Harbor's Compose override
  files, in `/tmp`, `$TMPDIR` and the `tmp/` directories under the repository, that belong to
  this project (under the repository, a mounts file naming a repository path, or a resources file
  named after one of its trials), that no container's Compose labels reference, older than `M`.

Projects whose labels point elsewhere are never touched; projects that point into the
repository but whose trial directory is gone are listed as `unmatched` and removed only with
`--include-unmatched`. Without `--dry-run`: a terminal prompt, or `--yes`; a non-terminal stdin
without `--yes` is refused (exit 3). Never prunes, never runs `harbor cache clean`.

## 7. Example configurations

| File | What |
| --- | --- |
| `configs/experiments/smoke-free.toml` | oracle vs nop on `tasks/smoke/hello-smoke` and `tasks/profiling/pf-{cpu,mem,io}`, K = 2: 16 trials in 2 batches, zero cost |
| `configs/experiments/pilot-template.toml` | TEMPLATE of a paid Claude Code pilot: two conditions with models from `configs/pricing.toml` (`anthropic/claude-opus-5-5`, `anthropic/claude-sonnet-5-5`), placeholders for the pinned Claude Code version, the explicit effort, the turn limit, K, the task set and the per-trial expected cost and cap (`upper_usd`, reserved per trial and sent as `--max-budget-usd`). `cb run`/`cb budget estimate` refuse it while any `<<FILL: ...>>` remains, and `cascadebench.runner.load_spec` rejects it on its own (name, tasks and K are not valid values). The models, effort, tasks and K are research-design decisions; fill them from the design. |

## 8. Limits

* `cb stop` and `cb status` find the runner from the pid recorded in `runner.lock`, then
  `/proc/locks` (Linux), then the pid of the last `run.start` event.
* `cb cleanup` recognises this project's leftovers by Harbor 0.28.0's naming and Compose labels
  and by trial directories under `settings.paths.jobs` and `.scratch/`; leftovers of tasks run
  from outside the repository (for example pytest temporary directories under `/tmp`) are
  treated as foreign and left alone. Its liveness test (job lock, process command lines, minimum
  age) is a heuristic; use `--dry-run` first on a busy machine.
* `cb analyze` analyses what the runner recorded; it does not re-read Harbor's trial files.
* The paid path of `cb run` has only been exercised up to its refusals; no paid trial has run.
