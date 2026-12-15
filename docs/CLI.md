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
| 5 | `cb run` / `cb resume` stopped because free disk space fell below `limits.min_free_disk_gib` (free space, then `cb resume`; `docs/RUNNER.md` 5.6) |
| 64 | `cb validate` only: usage error (because 2 means incomplete there) |
| 130 | interrupted outside a run (Ctrl-C) |

Pass-through commands (`cb diagnose`, `cb generate ...`, `cb profile ...`, `cb gateway ...`) return
the wrapped module's own exit code.

**Settings.** Every command loads `cascadebench.config.load_settings()`: `configs/default.toml`,
then `configs/local.toml`, then `CASCADEBENCH__SECTION__KEY` variables. Default directories
(`paths.jobs`, `paths.cache`) and the default concurrency (`concurrency.trials`) come from there;
`cb` hard-codes none of them. An invalid setting is reported as exit 1.

**Paths.** A relative path you give for something that must exist (a spec, a task, a run
directory, a settings file) is resolved against the current directory, and if nothing is there,
against the repository root, so `cb` works the same from any directory. Paths for things to be
written (`--run-dir`, `--out`, `--report-dir`, `--ledger`) are resolved against the current
directory.

**Routes, free versus paid.** Every condition has a route (`docs/RUNNER.md` section 7): `free`
(`oracle`, `nop`), `direct` (an in-container agent such as `claude-code`, paid), `local` (Terminus-2
against the local model server, **zero cost**) and `gateway` (Terminus-2 through the spend-bounding
gateway, paid). A spec with only free and local conditions needs no ledger and no confirmation, and
a local condition runs only if its model server answers (the relay must be up:
`scripts/local_llm/relay.sh start`). Nothing in `cb` starts a paid agent (route `direct` or
`gateway`) unless (1) the spec names one, (2) `--ledger` points at a ledger on which the budget owner
recorded an authorization for that experiment name with enough headroom, and (3) the person at the
terminal types the experiment name to confirm. The runner's own budget gate then checks again (a
`direct` batch reserves the upper estimate; a `gateway` batch checks the authorization and the running
gateway, the gateway reserving per request itself; see `docs/RUNNER.md` section 7).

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
| `harbor.uninspected` | (warn) the leftover scan could not look at some paths: `N paths could not be inspected (path: reason; ...)`, a directory nested past the operating system's path limit or one that is not searchable. The scan skips and counts such a path (it never crashes and never hides it); while any path was skipped `harbor.orphans` and `harbor.temp_dirs` are `warn` too, ending `INCOMPLETE: N paths could not be inspected`, never a plain "no orphaned ..." (leftovers below a skipped path were not looked for). A path that merely vanished between the listing and the look is not counted |

Exit 1 when any check fails (a skipped path is a warning, not a failure).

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
| `--card PATH` | the benchmark card that gates B06 to B09 compare with the repository (default `configs/benchmark/cascadebench.toml`; a missing or invalid card fails those gates) |
| `--secrets FILE` | the generation framework's secret store (`*.key`): B06 then recomputes the held-out commitment and searches for the secret master seed; never recorded in a report |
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

### `cb gateway SUBCOMMAND [OPTIONS]`

Pass-through to `python -m cascadebench.gateway` (`docs/GATEWAY.md`, the spend-bounding gateway for
the `gateway` route): `serve`, `verify`, `status`, `recover`, `estimate`, with the gateway's own
options and exit codes (`cb gateway SUBCOMMAND --help` shows them; `--config` is required except for
`estimate`, which takes `--plan`). Nothing is added on top: `cb` does not hold, read or print the
provider key, and none of these commands records a grant or an authorization (that stays with
`cb budget grant|authorize`, budget owner only). `serve` and `verify` read the provider key, `serve`
is the only one that contacts the provider (when requests arrive), `recover` books the reservations
of a dead gateway session as spent. `cb run` talks to a running gateway only through its status
(`docs/RUNNER.md` section 7.5); it never starts one. `serve` stops gracefully on SIGTERM and on SIGINT
(Ctrl-C): the requests in flight are settled or booked at their worst case, `gateway.json` is removed,
`gateway: stopped` is printed and the exit status is **0** (2: refused to start; a SIGKILL is a crash,
not a stop: `recover` or the next start books what was open; `docs/GATEWAY.md` 10.2).

## 4. Experiments

An experiment is a TOML spec (`docs/RUNNER.md` section 2). Examples: `configs/experiments/`.

### `cb run SPEC.toml [--dry-run] [--concurrency N] [--run-dir DIR] [--name NAME] [--ledger PATH] [--max-batches N]`

Runs (or continues, in the same run directory) every unit of the spec through
`cascadebench.runner.run`, with Ctrl-C and SIGTERM turned into a graceful stop.

* `--dry-run`: prints the plan (tasks with digests, batches, the exact Harbor commands, the cost
  lines and the budget gate's read-only answer for paid specs) and writes nothing.
* `--concurrency N`: Harbor `-n` for the batches this invocation launches (default: the spec's
  `concurrency`, else `settings.concurrency.trials`). It may differ between invocations. It is also the
  concurrency of the gateway's estimate (its "in flight" reservation is `N` requests at the worst case):
  the dry run, `cb budget estimate` and the gateway preflight of a real run all use the concurrency
  that will actually be used, never the plan file's own, and the first line of the estimate says which
  number was used and where it came from (`at concurrency 3 (--concurrency)`).
* `--run-dir DIR`: default `<settings paths.jobs>/<experiment name>`.
* `--name NAME`: run the spec under another experiment name (prefix of every Harbor job name,
  and the experiment name on the budget ledger); recorded in the frozen `spec.json`.
* `--max-batches N`: launch at most N batches, then stop (exit 4).
* A template with `<<FILL: ...>>` placeholders is refused (exit 3) with the list of placeholders.
* `--dry-run` names the route of every condition and contacts nothing (no model server, no gateway
  process). For a `gateway` spec it also reads the gateway's own files and prints, under `gateway:`,
  the configuration (experiment, ceiling, per-trial cap, models), the **verdict and every flag of the
  gateway's `estimate`** on `[routes] gateway_plan` for the trials still to run (`OK`, `AT_RISK`,
  `NOT_FEASIBLE`, with `TRIAL_CAP_BELOW_RESERVATION`, `TRIAL_CAP_BELOW_EXPECTED`,
  `TRIAL_CAP_TOO_TIGHT`, `TRIAL_CAP_BELOW_UPPER`, `TAIL_STARVATION`, ...; `--ledger` adds what the
  ledger already holds), and a `WOULD REFUSE: ...` line for everything a real run would be refused for.
  The estimate is made for **the trials still to run** (the units of the spec without an accepted result:
  tasks x attempts for a spec that has not started, what the journal has not finished for an existing run
  directory; a condition with nothing left is priced at 0 trials) and says so: `made for the trials still
  to run (opus-gw 2) at concurrency 3 (--concurrency); the plan file's own trials opus-gw 200 is not
  used`. The plan file's `trials` and `concurrency` are only a draft.
* A gateway spec is **invalid** (exit 1, with the reason) when the gateway configuration it names sets
  no `per_session_cap_usd`, sets `halt_on_account_error = false`, or does not allow a condition's model
  or `max_tokens`; a real run is **refused** (exit 3, before the confirmation is asked, nothing written)
  when `gateway_plan` is missing or does not describe the experiment, the verdict is `NOT_FEASIBLE`, or
  it is `AT_RISK` with a flag that `[routes] accepted_estimate_flags` does not list (the budget owner's
  written acceptance, `docs/GATEWAY.md` 13.8). `docs/RUNNER.md` 7.5.
* Free and local specs check that Docker answers before anything is written. A local condition also
  needs its model server: if it does not answer at the start (or between batches) nothing is launched,
  the message says how to start it (exit 1 at the start, exit 4 between batches; `cb resume` continues).
  `cb resume` refuses a run whose local model is not the one it started with (digest, quantization or
  context changed: start a new run directory).
* A budget stop (the gateway refused a request) ends the run with exit 4 and a message that names the
  refusal codes; the units stay pending (`docs/ERROR_POLICY.md`).
* **Free disk space.** Before every batch the run directory's file system and, when it exists, the
  Windows drive at `/mnt/c` must have at least `[limits] min_free_disk_gib` free (default 20 GiB, a
  proposal); a watch reads them every 5 s while a batch runs. Below the floor no batch starts, or the
  running one is stopped exactly as by `cb stop` (its finished trials are kept, the cancelled ones run
  again on resume): the run ends with **exit 5**, `STOPPED, DISK SPACE LOW (disk space low: ...)`, and
  the event `run.disk_stop`. Free space, then `cb resume` (`docs/RUNNER.md` 5.6).
* **Used instances.** A paid run, and a run whose spec says `preregistered = true`, marks every
  generated instance it runs as used (`used/<instance>.json` in the instance's output root, the same
  as `cb generate mark-used`) before its first batch is launched, after that batch passed the budget
  gates; a free run that is not preregistered and `--dry-run` mark nothing. If an instance cannot be
  marked (outside an output root, changed since the run's snapshot, refused by the writer) the run is
  **refused (exit 3)** before anything is claimed, launched or spent (`docs/RUNNER.md` 7.6).
* Paid specs (any agent but oracle and nop): refused (exit 3, nothing written) without
  `--ledger`, or when the gate preview on that ledger is not `would pass`; otherwise the plan and
  cost are shown and the experiment name must be typed at a terminal (`--yes-i-am-the-user`
  allows a non-terminal stdin, the confirmation line is still read; **agents must never pass
  it**). The runner's gate then checks and reserves again before each paid batch. The sentence before
  the confirmation says what the figure is: on the `direct` route `reserved upper estimate X USD`
  (the gate reserves it per trial); on the `gateway` route `upper estimate X USD, checked against the
  authorization only: the runner reserves nothing, the gateway reserves every request itself against
  its ceiling` (a spec with both says which part is which). What must be typed is the same on both.

Exit 0 when every unit has its accepted result, 4 when stopped earlier, 5 when stopped for low disk
space, 3 when refused, 1 on an error (another runner holds the run directory, a different spec in
it, a modified snapshot, an aborted Harbor job).

### `cb resume RUN_DIR [--concurrency N] [--ledger PATH] [--max-batches N]`

Continues with the frozen `spec.json`: recovers open batches (waits for a Harbor process left by a
dead invocation, sweeps its orphaned Compose projects, reconciles its trials), then runs every
unit still without an accepted result in fresh batches. Same rails and exit codes as `cb run`.

### `cb status RUN_DIR [--json]`

Read-only (takes no lock): units by journal state (`pending`, `running`, `done`, `failed` and
`not_started`: a unit whose batch never started a trial for it, for example after a run stopped right
after the launch, is `not_started`, **not** `failed`; `failed` holds only units that really failed,
and `cb resume` runs a `not_started` unit again without counting anything against it), accepted trial statuses, per-condition counts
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

### `cb analyze RUN_DIR [--pair A:B ...] [--invalid-policy exclude|count_as_zero] [--sensitivity|--no-sensitivity] [--allow-mixed-model-kinds] [--unpaired error|drop] [--adjustment holm|bh|by] [--confidence C] [--seed N] [--out FILE] [--allow-incomplete] [--prereg FILE] [--min-valid-attempts N] [--tier T]`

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
* **Model kinds.** Conditions are grouped by `model_kind` (`local`, `api`; `oracle` and `nop` belong to
  every group), each group is analysed on its own with its own p-value family, and the output says
  so. A `--pair` that compares a local condition with an API condition is **refused (exit 3)** with the
  reason (a quantized local model and an API model are different experimental conditions and are kept
  apart, spec section 9) unless `--allow-mixed-model-kinds` is given; the pair then forms a group
  labelled `mixed`.
* **Infrastructure failures.** The output always has a per-condition table of units that ended as
  `unresolved-infra`: the unresolved rate (unresolved units over planned units), the attempt failure
  rate (attempts that ended in an infrastructure failure over trial attempts launched) and the
  reasons. When a unit is unresolved (or with `--sensitivity`) the **sensitivity report** puts the
  primary analysis (`exclude`: the unresolved trials are left out, the sample size effect stated) beside
  the sensitivity analysis (`count_as_zero`: they count as failures) on the same data and seed, with the
  effect on every mean and every paired difference. Without `--invalid-policy` the primary policy is
  then `exclude`, stated in the output; `--no-sensitivity` restores the old rule (a policy is required
  when any trial is unusable).
* **Scientific diagnostics** (`docs/METRICS.md` section 8): per condition, per role (correction,
  control) and, for correction tasks, per recorded difficulty factor (`dependency_depth`,
  `correction_form`, `branches`, `conclusion_changes`, `invalid_records`): strict success on its own
  line, then CPC, DAC, SAR, UMR, PUI (both forms; the artifact-weighted `PUI_art` is the headline
  preservation figure, the fact-weighted PUI a diagnostic), SCC and E2E as task-clustered means with
  intervals.
  The denominators are printed (tasks and trials with the metric defined); a metric that is `null` (CPC
  and SAR on a control) is excluded and counted, **never zero-filled**; trials whose
  `science_metrics.json` was missing or unusable are listed and left out. Also **API cost per task**
  (the sum of a task's recorded costs, averaged over tasks; 0 by definition on the `free` and `local`
  routes, a paid trial without a recorded cost is unknown, not zero) and **execution time** (agent
  phase and whole trial, mean with interval and median). All of it is in `analysis.json` under
  `science`, `infrastructure` and `groups[*].sensitivity`.
* **Pair-level report** (`docs/METRICS.md` section 11; printed after everything above, which is
  unchanged except for one header line after the seed line, `preregistration: FILE sha256 HASH` or
  `preregistration: NONE (exploratory analysis; claim checks are not evaluated)`; written under
  `pair_report`). It exists only when the run's tasks carry matched
  pairs (`task_metadata.matched_pair`) or with `--prereg`; any other run prints and writes exactly
  what it always did. Sections, in the order of P18: preregistration (hash, deviations),
  configuration, trial accounting (planned, valid, retried, relaunched, unresolved, absent,
  budget-stopped, human-stopped, rows by errored-trial class), results per (condition, arm) (pairs, K,
  valid trials, successes, mean over pairs of the per-pair success rate with the Wilson interval on
  the effective sample size, and per condition the joint "both arms right" success and the
  Youden-type index J with its t interval and exact sign-flip test, flagged degenerate when all
  per-pair values are equal), the 2 x 2 pair profile (pass means more than half of a pair-arm's
  counted attempts; ties are counted apart), **failure classes** (every failed valid trial gets one
  class by a fixed priority order; trial ids per class for the human reading step; a deterministic
  tenth of the successes for the integrity read), diagnostics by arm (`PUI_art`, the headline
  preservation figure, beside the arm's strict success, the artifacts disturbed "k of n" and the
  counts of the raw-data integrity flag), the trivial-policy ladder
  (`oracle` must score 1 and 1, `nop` 0 and 1), cost and time, **both denominator policies** side by
  side, the claim checks (only with `--prereg`), the limitations and what is not claimed. The
  arms are never pooled or differenced, and local and API conditions are never compared. A pair is the
  correction task and its control: rows of the **clean arm** (`task_metadata.arm = "clean"`) never
  enter a pair, every section above is exactly what the same results without them give, and they get
  one last section of their own, `[14] clean arm` (JSON `clean_arm`): per condition the instances,
  attempts, valid attempts and passes, **descriptive only** (no rate, interval or test). A cell
  (condition, pair, arm) with fewer than `min_valid_attempts` valid attempts is unresolved: the
  primary policy (`exclude`) leaves it out, the sensitivity policy (`count_as_zero`) counts it as a
  failed cell.
* `--min-valid-attempts N`: analysable cells need at least N valid attempts (default 2, lowered to
  the planned attempts per cell when that is 1; with `--prereg` the file's number, and a different N
  is refused).
* `--tier T`: analyse only the tasks whose task metadata `tier` is `T` (for example `T1`): their
  rows, their planned units (`plan.json`) and the stops of those units, so that every figure,
  infrastructure count and claim check is that tier's, exactly as for a run that held only those
  tasks (`tests/cli/test_cli_analyze_tier.py`). The JSON gets a `subset` block (`tier`, `tasks`,
  `n_tasks`, `tiers_in_run`) and the text a `subset:` line. A tier that no task of the run has, or a
  task of the run that records no tier or two tiers, is refused. It exists because a preregistration
  can state its claims per tier while one condition runs the tasks of several tiers (pilot-1,
  `docs/PREREGISTRATION.md`); without it the claim checks pool the tiers.
* `--prereg FILE`: a preregistration (TOML, strict schema; template
  `configs/prereg/pilot-v1.toml`; keys and ranges in `docs/METRICS.md` section 11.5). Its numbers
  replace the defaults (`confidence`, the primary invalid-trial policy and `min_valid_attempts` of the
  whole analysis); a contradicting `--confidence`, `--invalid-policy` or `--min-valid-attempts` is
  refused (exit 2); an invalid file is refused (exit 2) with every problem listed. The SHA-256 of
  the file is printed near the top of the report and in the pair-level report, deviations of the run
  from it (for example another K) are listed, and the claim rules are evaluated per (condition,
  arm): INTERPRETABLE or not (P5), then (a) applied the correction, (b) left the workflow
  unchanged, (c) does not discriminate between two conditions named with `--pair`, (f) saturation,
  each `SUPPORTED`, `NOT SUPPORTED` or `NOT EVALUABLE` under both policies and **`NOT ROBUST`** if
  they differ; (d) a failure mode exists is printed as a human step and (e) a difference between
  models as not claimable. A pilot may claim only (a) and (b) (owner decision H; the report says
  so in the claim checks and in what is not claimed): (c) is a statement about the design's
  resolution and (f) is printed, never claimed. Without `--prereg` the report says in its header
  that the analysis is **not preregistered (exploratory)** and prints no claim check.
* **`analysis.json` additions.** `format` stays `cascadebench.cli.analyze/1`: no existing key changed
  or moved. Two keys are added, only for runs with matched pairs or `--prereg`: `preregistration`
  and `pair_report` (its own `format` is `cascadebench.cli.pair-report/1`; keys and sections in
  `docs/METRICS.md` section 11.6).

## 5. Budget

`cb budget status|verify|head` read a ledger; `cb budget estimate` reads a spec; `cb budget reconcile
--compare` reads a ledger and the Console's figures; none writes anything. `--ledger` never has a
default: there is no implicit "real" ledger.

* `cb budget status --ledger PATH [--experiment NAME]`: granted, spent, reserved, available;
  per experiment the authorized limit, headroom and open reservations. A missing file is an error
  (exit 1), so a typo is not mistaken for an empty ledger.
* `cb budget verify --ledger PATH [--expected-head SEQ:HASH]`: hash chain, head anchor and
  accounting rules; exit 1 on any problem. `--expected-head` must be exactly what `cb budget head`
  prints (`SEQ:HASH`, SEQ a whole number, HASH 64 lowercase hex digits); anything else (a short
  hash, upper case, `0:` with a hash that is not the empty chain's, a number too large to read) is a
  **usage error: exit 2 and one line** naming the expected form, before the ledger is touched. A
  well-formed head the ledger does not contain is a `PROBLEM` (exit 1: the ledger was cut or rewritten).
* `cb budget head --ledger PATH [--json]`: the ledger's current head, one line `SEQ:HASH`, the line
  `verify --expected-head` takes (record it outside the repository: it later proves that nothing was
  cut from the end). `--json` prints `{"seq", "hash", "head", "entries"}`. Read-only. A ledger that
  does not verify prints no head (the problems go to standard error, exit 1): a recorded head is
  always one of a sound ledger.
* `cb budget estimate SPEC.toml [--ledger PATH] [--concurrency N] [--run-dir DIR] [--name NAME]`:
  per paid condition the model's list price from `configs/pricing.toml`, **the trials still to run**
  (tasks x K for a spec that has not started; what the journal of `--run-dir`, default
  `<settings jobs>/<name>`, has not finished for an existing run: the same number `cb run --dry-run`
  uses), expected and upper totals from the condition's `[conditions.cost]`, labelled
  `ASSUMPTION (not measured)` until pilot data exists; with `--ledger`, the gate's read-only answer
  (a corrupt ledger is exit 1, never a traceback). Refuses a template (exit 3). A paid condition without
  an estimate: exit 1. For a `gateway` spec it also prints the gateway's own estimate of
  `[routes] gateway_plan` (verdict and every flag) and exits 1 when a real run would be refused for
  the gateway's files (`docs/RUNNER.md` 7.5). **It is the same estimate as `cb run --dry-run`,
  made from one input** (`cascadebench.runner.estimate_inputs`): the same trials still to run and
  the concurrency that will be used (`--concurrency`, else the spec's, else `settings
  concurrency.trials`; the gateway plan file's own `trials` and `concurrency` are only a draft), and
  the first line of the gateway's estimate says which numbers it was made for. Give `cb budget
  estimate` the options you will give `cb run` (`--concurrency`, `--run-dir`, `--name`) and the two
  verdicts are the same.

**Writes, for the budget owner only:**

* `cb budget grant --ledger PATH --amount USD --source TEXT --ref ID --instruction "own words" [--note]`:
  records credit; confirm by typing the `--ref` value (a grant belongs to no experiment).
* `cb budget authorize --ledger PATH --experiment NAME --limit USD --approved-by NAME --instruction "own words" [--note]`:
  records an authorization (`budget.record_authorization`); the limit replaces any earlier one;
  confirm by typing the experiment name.
* `cb budget reconcile --ledger PATH --console-cost USD --console-input-tokens N --console-output-tokens N [--model M] [--experiment NAME] [--request-log FILE] [--tolerance USD] --evidence TEXT --reason TEXT --instruction "own words" [--note]`:
  books the difference between the ledger and the **Console** as one adjustment entry
  (`Ledger.reconcile_total`: `amount = Console - ledger`, both figures stored in the hash chain);
  confirm by typing the `--console-cost` value. The Console figures are what the owner reads:
  `--console-cost` the Cost page total for the workspace and the period, `--console-input-tokens` the
  Usage page's **uncached input** tokens and `--console-output-tokens` its **output** tokens (cache reads
  and writes are separate columns and not part of either), for `--model` or all models together.
  `--experiment` reconciles one experiment's recorded spend instead of the whole ledger (typo: exit 1).
* `cb budget reconcile ... --compare` is the **read-only** form (no `--evidence`, `--reason` or
  `--instruction`, no terminal, writes and asks nothing): it prints what the ledger records (spends plus
  adjustments, and how much of it is *phantom*: booked at a worst case because billing could not be
  established), the Console's figure, the difference, the tokens of the requests the ledger booked from
  the provider's own usage against the Console's, and a **verdict**; exit 0 only for `OK`.
  `OK`: `ledger - phantom - tolerance <= Console <= ledger + tolerance` (tolerance 0.02 USD) and the
  tokens agree. `OVER`: the Console is above the ledger by more than the tolerance (the provider charged
  more than the ledger records: stop, the premise of the ceiling is broken). `UNDER`: the Console is below
  even the exact spends (the price table is too high, a credit applies, or the Console is not final
  yet: wait). `TOKENS_DIFFER`: the cost agrees but the tokens do not (the Console may have *more* tokens
  only up to the requests booked at a worst case, whose tokens the ledger does not know; never fewer).
  `--request-log FILE` (the gateway's `requests.jsonl`) also checks, request by request, that every spend
  the gateway booked (`source_ref` `gw-...`) is in the log with the same amount and the reverse
  (`LOG_DIFFERS` otherwise; a recovered dead session's spend has no log line and is left out).

`grant`, `authorize` and the booking form of `reconcile` require the explicit ledger path, the figures,
the owner's words (`--instruction`), and a confirmation typed at a terminal. When stdin is not a
terminal they refuse (exit 3, nothing written) unless `--yes-i-am-the-user` is given, in which case the
confirmation line is still read from stdin and must match. **Agents, and scripts written by agents,
must never pass `--yes-i-am-the-user`, and must never run `grant`, `authorize` or the booking form of
`reconcile` against a real ledger.** The tests use temporary ledgers only.

**Stopping spending, for anybody:**

* `cb budget revoke --ledger PATH --experiment NAME [--reason TEXT] [--revoked-by NAME]`: appends one
  hash-chained authorization entry with limit 0 (`budget.revoke_authorization`): the gateway and the
  runner's gate refuse every further reservation of the experiment. It can only **stop** spending, so it
  asks for no confirmation and an agent may run it at once; open reservations stay on the books until they
  are settled or released, and what was spent stays spent. An experiment the ledger holds no
  authorization for is exit 1 with the names that have one (a typo must not look like a revocation), a
  missing ledger is exit 1 and creates nothing, and revoking twice writes one entry.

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

A path the scan cannot look at (a directory nested past the operating system's path limit, one that
is not searchable) is skipped and counted, never a crash: both `cb cleanup` and `cb doctor` say `N paths
could not be inspected`, and `cb cleanup` then says `nothing to remove among the paths that could be
inspected`, not a bare `nothing to remove` (leftovers below a skipped path were not looked for).

Projects whose labels point elsewhere are never touched; projects that point into the
repository but whose trial directory is gone are listed as `unmatched` and removed only with
`--include-unmatched`. Without `--dry-run`: a terminal prompt, or `--yes`; a non-terminal stdin
without `--yes` is refused (exit 3). Never prunes, never runs `harbor cache clean`.

## 7. Example configurations

| File | What |
| --- | --- |
| `configs/experiments/smoke-free.toml` | oracle vs nop on `tasks/smoke/hello-smoke` and `tasks/profiling/pf-{cpu,mem,io}`, K = 2: 16 trials in 2 batches, zero cost |
| `configs/experiments/local-pilot-smoke.toml` | oracle, nop and the local Qwen alias (route `local`) on the two generated fertilizer development tasks (a correction and its matched control), K = 2, zero cost; run with the relay up: `cb run ... --concurrency 2`. A plumbing check, not a measurement |
| `configs/experiments/local-pilot-template.toml` | TEMPLATE of the real local-model pilot (zero cost): placeholders for the task set, K, the turn limit and the temperature; the errored-trial policy and the sampling are spelled out |
| `configs/experiments/gateway-pilot-template.toml` | TEMPLATE of a paid Terminus-2 pilot through the gateway (route `gateway`; sends no temperature: `temperature = "provider-default"`, because the Claude 5.5 models reject any other value, `docs/RUNNER.md` 7.5): refused while placeholders remain, and a filled copy is refused without a sound gateway configuration and plan (the dry run prints the estimate's verdict and flags), without `--ledger` and without an authorization (`cb run COPY --dry-run` says `WOULD REFUSE: no ledger given`) |
| `configs/experiments/pilot-template.toml` | TEMPLATE of a paid Claude Code pilot (route `direct`): two conditions with models from `configs/pricing.toml` (`anthropic/claude-opus-5-5`, `anthropic/claude-sonnet-5-5`), placeholders for the pinned Claude Code version, the explicit effort, the turn limit, K, the task set and the per-trial expected cost and cap (`upper_usd`, reserved per trial and sent as `--max-budget-usd`). `cb run`/`cb budget estimate` refuse it while any `<<FILL: ...>>` remains, and `cascadebench.runner.load_spec` rejects it on its own (name, tasks and K are not valid values). The models, effort, tasks and K are research-design decisions; fill them from the design. |
| `configs/prereg/pilot-v1.toml` | TEMPLATE preregistration for `cb analyze --prereg`: the numbers the review's P3, P5, P9 and P11 call [owner] (`confidence`, `attempts_per_cell`, `min_valid_attempts`, the interpretability fractions, the support bound, floors and saturation threshold, the two invalid-trial policies, the interval). Every number is a proposal that the project owner may change before the freeze; the SHA-256 of the file is what is recorded. Strict schema: `docs/METRICS.md` section 11.5 |

## 8. Limits

* `cb stop` and `cb status` find the runner from the pid recorded in `runner.lock`, then
  `/proc/locks` (Linux), then the pid of the last `run.start` event.
* `cb cleanup` recognises this project's leftovers by Harbor 0.28.0's naming and Compose labels
  and by trial directories under `settings.paths.jobs` and `.scratch/`; leftovers of tasks run
  from outside the repository (for example pytest temporary directories under `/tmp`) are
  treated as foreign and left alone. Its liveness test (job lock, process command lines, minimum
  age) is a heuristic; use `--dry-run` first on a busy machine.
* `cb analyze` analyses what the runner recorded; it does not re-read Harbor's trial files.
* The paid path of `cb run` has only been exercised up to its refusals; no paid trial has run. The
  gateway route has been tested with the gateway's real configuration, plan, estimate and status
  document on temporary files and a fake client for the control loop, never against a running gateway
  or a provider; the local route with the real model (`.scratch/rt3/e2e_local.py`, `docs/RUNNER.md`
  7.4).
