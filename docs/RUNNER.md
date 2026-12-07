# The experiment runner

The runner executes every benchmark experiment, free and paid, on top of Harbor 0.28.0. It is
checkpointed (a crash or a stop loses at most the trials that were in flight), resumable (a new
invocation continues where the last one ended), and concurrency-configurable (between batches,
never inside one). Everything it relies on about Harbor is documented, with evidence, in
`docs/harbor/jobs.md`, `docs/harbor/agents.md` and `docs/harbor/tasks.md`; section references
below point there.

## 1. Two layers

| Package | Job | Main entry points |
| --- | --- | --- |
| `cascadebench.harbor` | One Harbor job, run safely and read back honestly. Knows nothing about experiments. | `JobSpec`, `AgentSpec`, `run_job`, `JobOutcome`, `load_trials`, `TrialRecord`, `TrialStatus`, `find_orphan_projects`, `sweep_job_orphans`, `build_child_env`, `find_host_interpolation` |
| `cascadebench.runner` | An experiment: tasks x conditions x attempts, as a sequence of Harbor jobs, with a journal, a budget gate and tidy outputs. | `load_spec`, `ExperimentSpec`, `plan`, `run`, `resume`, `status`, `resolve_blocked` (4.1), `request_stop`, `lock_owner` (5.4) |

The runner builds on `cascadebench.checkpoint` (`RunJournal`), `cascadebench.eventlog`
(`EventLog`), `cascadebench.hashing` (`hash_tree`, `canonical_json`), `cascadebench.config`
(settings, fingerprint) and `cascadebench.budget` (gate, ledger, estimates).

### 1.1 `run_job`: what one Harbor job gets

* **A clean environment built from scratch**: only `HOME`, `PATH`, `LANG`, `TERM`, the `DOCKER_*`
  variables that are set (except credential-like names: any `DOCKER_*` name containing `KEY`,
  `SECRET`, `TOKEN`, `PASSWORD`, `PASSPHRASE`, `CREDENTIAL` or `AUTH`, such as `DOCKER_TOKEN` or
  `DOCKER_PASSWORD`; the Docker CLI reads none of them), `TMPDIR` (the caller's directory, never
  the shared `/tmp`, P25), `HARBOR_TELEMETRY=0`, `LITELLM_LOCAL_MODEL_COST_MAP=True`, and for paid
  runs the **allow-listed** variables of the experiment's env file (7.1): each paid agent's
  `api_key_name` plus the names listed in the spec's `env_allow`. Every other variable of the
  file is ignored, with a warning that names it (never its value). A developer's
  `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`,
  `HARBOR_API_KEY`, Claude Code tuning variables, `PYTHONPATH` or `LD_PRELOAD` never reach Harbor
  (agents.md 1, 4.7, 5.4).
* **A config file, not agent flags**: `harbor run -c <job>.harbor-config.json --job-name -o -n -k
  -y --quiet`. Each agent entry carries its own kwargs (strings; Harbor's option models coerce
  them, so `version = "2.10"` stays `"2.10"`, agents.md 4.1). Paid entries also get
  `model_api_key_name` (fail-closed key selection) and `env` forcing `CLAUDE_CODE_OAUTH_TOKEN` and
  `ANTHROPIC_AUTH_TOKEN` to `""` (agents.md 11.2).
* **Own session and process group**, `stdin` from `/dev/null`, working directory an empty
  `tmp_dir/harbor-cwd` (Harbor silently loads `./.env.local`, agents.md 6.5).
* **A lock per job directory** (`<jobs>/<job>.lock`, `flock`). Harbor inherits the descriptor, so
  the job stays locked while *either* the runner *or* Harbor lives. A second `run_job` on the same
  job raises `JobLockedError`.
* **Harbor dies with its runner**: it is started under `setpriv --pdeathsig INT` (or the same
  `prctl` call), so if the runner is killed, Harbor receives one SIGINT and tears down. Verified:
  after `SIGKILL` of the runner alone, Harbor recorded two `CancelledError` trials, removed its
  containers and released the lock 4.6 s later.
* **Stop = exactly one SIGINT to the process group**, then up to `stop_grace_s` (180 s) for
  Harbor's teardown, then SIGKILL as a last resort. The same on `timeout_s`, and if the calling
  thread is interrupted. Never a second SIGINT (that orphans containers, jobs.md 3.8).
* **An orphan sweep after every job**, by Compose project name and labels (section 1.2).
* **The exit code is recorded, never trusted** (P1): `JobOutcome.trials` are read from disk.
* **Paid jobs need a reservation, not a flag.** A job with any agent other than `oracle`/`nop` is
  refused (`PaidJobRefusedError`) unless the caller passes `allow_paid=True` **and** the budget
  `permit` and `ledger` of an open reservation for exactly this job's paid trials:
  `budget.require_job_reservation` checks, right before anything is created, that the permit's
  reservation entry is in that ledger (sequence number and hash, same amounts), that it reserves
  one ledger unit per paid trial of the job (`JobSpec.n_paid_trials`), every one still open, that
  the reservation's note names the job (the runner's notes do: `... batch <job>`), and that the
  authorization was not lowered or revoked. `allow_paid=True` alone launches nothing. Before that,
  a paid job is also refused when its env file does not define a paid agent's `api_key_name` or a
  name of `env_allow` (`EnvFileError`), and when a task or the overlay interpolates variables of
  Harbor's environment (`find_host_interpolation`, 7.2). Settling the reservation is the caller's
  job. Free jobs are launched exactly as before (the profiling and validation callers are
  unaffected).

Config, log, lock and pid files live *next to* the job directory (`<job>.harbor-config.json`,
`<job>.harbor.log`, `<job>.lock`, `<job>.harbor.pid.json`); nothing is ever written inside it
(resume deletes foreign subdirectories, jobs.md 5.2).

### 1.2 Orphaned Compose projects

Harbor names a trial's projects `<trial>__env` and `<trial>__verifier__<key>` (lower-cased,
sanitised; long verifier names get a hash suffix but keep the `<trial>__verifier` prefix). A
project belongs to a job when its name derives from one of the job's trial directories **and**,
for containers, its `com.docker.compose.project.working_dir` lies in one of the job's task
directories or its `config_files` label points into the job's `TMPDIR`. A name match whose labels
point elsewhere is reported as a collision and left alone. Removal is `docker compose -p NAME
down --rmi local --volumes --remove-orphans`, then `docker network rm` / `docker rmi` for
anything still labelled. `harbor cache clean` is never used (unsafe on a shared engine, P9).

### 1.3 Trial classification (`load_trials`)

Raw JSON is parsed with `cascadebench.budget.loads_exact` (dollar amounts are `Decimal`, never
float) and the stored `reward_valid` flag is used (Harbor's models recompute it, P23).

| `TrialStatus` | Condition | Accepted as the unit's outcome? |
| --- | --- | --- |
| `VALID` | no exception, valid reward | yes |
| `GRADED_ERROR` | exception whose policy keeps the reward valid (`AgentTimeoutError`, `NonZeroAgentExitCodeError`, ...) | yes: a genuine result |
| `INFRA_ERROR` | no valid reward (exception or no reward file) | retried per policy, else final |
| `CANCELLED` | `CancelledError` (SIGINT/SIGTERM) | re-run (interruption) |
| `KILLED` | trial directory without `result.json` | re-run (interruption) |
| `DAMAGED` | `result.json` that does not parse or is not a trial result | reported; retried per policy, else final |

`suspect_rate_limit` is set for a throttling exception type, or for a graded timeout / non-zero
exit whose agent logs (`agent/*.txt|log`, `exception.txt`) mention 429, 529, rate limits or
overload (agents.md 10.4). It is a flag for analysis, not a status. `load_trials` never raises on a
damaged directory; only call it after Harbor has exited (a running trial also lacks `result.json`).

## 2. Running a free validation experiment

```toml
# configs/experiments/smoke-free.toml  (paths are relative to this file)
name = "smoke-free"
tasks = ["../../tasks/smoke/hello-smoke"]
attempts = 2          # K: attempts per (task, condition)
batch_size = 8        # blocks (one task at one attempt index, all conditions) per Harbor job
# concurrency = 4     # default: settings.concurrency.trials (configs/default.toml)

[retry]
max_attempts = 3                       # attempts that may end in a retryable status
statuses = ["INFRA_ERROR", "DAMAGED"]  # which statuses are retried
# exception_types = ["RuntimeError"]   # optional: only these INFRA_ERROR types
max_interruptions = 10                 # free units: re-runs after CANCELLED / KILLED
# max_paid_reruns = 1                  # paid units: re-runs after any paid failure (5.2)

# [limits]                             # operational; not part of the spec hash (see below)
# halt_factor = "2"                    # budget halting rule (7.2)
# halt_min_completed = 3
# max_no_progress_batches = 2          # 5.4

[[conditions]]
id = "oracle"
agent = "oracle"

[[conditions]]
id = "nop"
agent = "nop"
```

```bash
source scripts/env.sh
python - <<'EOF'
from cascadebench.runner import load_spec, plan, run, resume, status
spec = load_spec("configs/experiments/smoke-free.toml")
print(plan(spec).render())                     # what would run; writes nothing
run(spec, dry_run=True)                        # same, printed
report = run(spec, echo=print)                 # run (default run dir: settings.paths.jobs/<name>)
print(status(report.run_dir))
EOF
```

`run(spec, run_dir=..., concurrency=N)` chooses the directory and the concurrency of the batches
this invocation launches. `resume(run_dir)` continues a run with its frozen `spec.json`.

`[limits]` (`RunLimits`) holds operational safety limits, which are not part of the experiment's
identity (`spec_hash` leaves them out): to change them for an existing run directory, call
`run()` with the changed spec; `spec.json` is updated and the event `spec.limits_changed` records
old and new values (`resume()` uses what `spec.json` holds). Any other change of the spec is
refused (`SpecMismatchError`). `spec_hash` also leaves out `env_allow` and
`retry.max_paid_reruns` while they hold their defaults, so specs written before these fields
existed keep their hash.

| Setting | Default | Meaning |
| --- | --- | --- |
| `retry.max_paid_reruns` | 1 | re-runs of a paid unit after paid failures (5.2) |
| `limits.halt_factor` | `"2"` | halting rule: stop paid batches when actual spend of finished paid trials > factor x their expected cost (7.2) |
| `limits.halt_min_completed` | 3 | the halting rule applies once this many paid trials have a booked cost |
| `limits.max_no_progress_batches` | 2 | stop after this many consecutive batches without a trial result (5.4) |
| `env_allow` | `[]` | env-file names that reach Harbor besides each paid condition's `api_key_name` (7.1) |
`install_signal_handlers=True` turns Ctrl-C/SIGTERM into a graceful stop (main thread only);
`stop_event` does the same programmatically. `max_batches` bounds one invocation.

Before a new task family is used for real, run it once with `oracle` (and `nop`): construction
errors abort a whole Harbor job and `--dry-run` does not predict them (P7).

## 3. Run directory

```
<run_dir>/
  spec.json              frozen spec (canonical JSON); a different spec is refused
  manifest.json          written once: spec hash, settings fingerprint and payload, Harbor and
                         Python versions, task digests (ours and Harbor's), snapshot paths,
                         Compose overlay digest, git state, hardware summary
  journal.jsonl          RunJournal of the units (+ .lock)
  events.jsonl           EventLog (+ .lock)
  results.jsonl          one line per finished unit, rewritten after every batch
  plan.json              the design and its state (6): planned tasks, conditions, attempts, every
                         unit with its journal state, unbalanced blocks; rewritten with results
  runner.lock            one runner invocation per run directory (RunLockedError otherwise); while
                         held it records its owner: pid, process start time, session, purpose
  stop.request           written by request_stop(); the running invocation stops gracefully (5.4)
  tasks/<digest>/<name>/ immutable task snapshots
  overlays/<sha>.yaml    immutable copy of extra_compose, if any
  batches/<job>.json     batch manifest: units, conditions, agent entries, concurrency, budget
                         reservation (with each unit's reserved and expected cost), state
                         planned -> launched -> closed, or refused (nothing reserved or launched),
                         or blocked (4.1); outcome (statuses, duplicates, extra_spends, resolution)
  jobs/<job>/            Harbor job directories, never modified by the runner
  jobs/<job>.lock | .harbor-config.json | .harbor.log | .harbor.pid.json
  tmp/<job>/             TMPDIR of that batch's Harbor process; removed afterwards
```

### 3.1 Task snapshots

Before first use every task is copied to `tasks/<hash_tree digest[:20]>/<directory name>` (junk
such as `__pycache__`, `*.pyc`, editor backups and `.git` excluded), every file gets a
modification time derived from the SHA-256 of its content (`BASE + first 48 bits`), and every
directory one fixed time. This is the BuildKit defence of tasks.md 4.3: different bytes always
mean a different mtime, so BuildKit can never reuse another task's same-named, same-sized file.
Snapshots are never edited; on every later invocation their content digest and file times are
verified, and Harbor runs only snapshots, so editing a task in the repository can neither change
nor break a running experiment (an event `snapshot.source_changed` records that it happened).
Refused: a task directory without `task.toml`, a directory name containing `__` (P24), and
duplicate directory names, `[task].name` values or contents.

## 4. Units, blocks, batches

* **Unit** = (task digest, condition id, attempt index); its journal id is the SHA-256 of that
  payload (plus the experiment name), identical in every invocation.
* **Block** = all conditions of one task at one attempt index. A block is never split across
  batches, and a budget refusal refuses whole blocks, so paired comparisons stay balanced.
* **Batch** = one Harbor job: a set of tasks x a set of conditions, `-k 1`, a fixed concurrency.
  Batches are cut from the runnable units in priority order (attempt index, then task order, then
  condition order): consecutive rows (task, attempt) that need the same conditions and do not
  repeat a task, at most `batch_size` rows.

**Attempt indices and Harbor trials.** A batch contains each (task, condition) pair at most once,
always with `-k 1`; attempt `a` is simply the trial of that pair in the batch the unit was
planned into. A trial is attributed to its unit by the task path recorded in its `lock.json`
(the snapshot) and its agent entry (name, model and the runner's kwargs). Harbor's own samples
(`-k K`) are deliberately not used: a `TrialConfig` carries no sample index (jobs.md 4.4), so the
mapping would be arbitrary, and a partly failed set of samples could not be re-run as a
rectangle. Attempts are exchangeable, so nothing is lost; the priority order also keeps attempt
counts balanced if a budget runs out. A trial that cannot be attributed stops the run (nothing is
re-run or paid twice on a guess): its batch becomes `blocked` (4.1).

If two trials are attributed to one unit (not expected with `-k 1` and Harbor's `max_retries =
0`), the best one (valid first, then the latest) is the unit's result and settles its reservation;
every other one is a *duplicate*: event `reconcile.duplicate`, and its cost is booked on the
ledger under a ledger unit of its own, `<key>~duplicate~<trial>` (its recorded cost, else the
unit's reserved worst case; note "duplicate trial ... not the unit's accepted result"). It never
becomes a unit's result and never consumes a reservation.

### 4.1 Blocked batches and their resolution

A batch with at least one trial that cannot be attributed to a unit (its recorded task path or
agent entry matches no unit, or several; a trial directory killed during Harbor's trial
construction, without a readable `lock.json` or `config.json`; a hand-edited lock file) is
reconciled as far as it is certain: units with an attributed trial get their outcome, and every
unit *without* one is left exactly as it is (claim kept, reservation open), because the
unattributed trial may be its own and may have spent money. The batch manifest gets the open
state `blocked` with the trial names in `outcome.unattributed`, the run stops with
`RunnerError`, and every later invocation reconciles the batch again and stops again. Nothing is
re-run, released or paid twice on a guess.

`status(run_dir)` shows it: `blocked_batches`, a note per blocked batch, and
`unattributed_trials`, one entry per trial with its evidence: job, trial directory, status, task
directory name, task path and Harbor digest as recorded, agent, model, kwargs, exception, cost and
cost source, start and end times, and `candidates`, the units of that batch still without a
trial.

**Only a human resolves a blocked batch.** Whether an unattributed trial is a unit's trial, and
whose, is a judgement about evidence; a wrong answer accepts a result for the wrong condition, or
re-runs and pays a unit twice. No code path calls the resolution on its own, and an agent must not
call it without the person's explicit decision for every trial. The person's decisions are
applied with

```python
from cascadebench.runner import TrialDecision, resolve_blocked
resolve_blocked(
    run_dir,
    [TrialDecision(job="exp-b0003", trial="alpha__x1Y2z3A", action="attribute",
                   unit="alpha/opus/a0", reason="lock.json edited by hand; config.json says opus"),
     TrialDecision(job="exp-b0003", trial="beta__Q9w8E7r", action="discard",
                   reason="construction failed before the agent ran")],
    decided_by="<the person's name>",
    ledger=ledger,            # required when the batch is paid
)
```

* `attribute`: the trial is treated as the trial of `unit` (a unit of the same batch, by label or
  unit id) and reconciled like any attributed trial (accepted, retried or final; its cost settles
  the unit's reservation).
* `discard`: the trial is no unit's trial. Its cost is still booked: its recorded cost, else the
  batch's largest reservation, under the ledger unit `<job>~discarded~<trial>` (a free agent's
  trial without a cost books nothing).
* Refused, with nothing changed (`RunnerError`): an empty `decided_by` or `reason`; a batch that
  is not blocked; a trial that is not an unattributed trial of its batch; a blocked batch named by
  a decision some of whose unattributed trials have no decision (every one must be decided
  explicitly); a unit that already has a trial or is named twice; a paid batch without `ledger`.
  Blocked batches no decision names stay blocked. The run lock is held throughout.
* Afterwards units still without a trial are treated as never started (reservation released,
  re-run by the next invocation); the batch is closed with `outcome.resolution` (decisions,
  `decided_by`, time, statuses, settled, released, extra spends) and the event `batch.resolved`.
  `ResolveReport` lists what was attributed, discarded (with the amount booked), settled,
  released and will re-run.

## 5. Resume and retry semantics

### 5.1 Strategy: fresh batches, never `harbor job resume`

An interrupted batch is never resumed in place. Its job directory stays exactly as Harbor left
it, its trials are reconciled into the journal, and every unit still without an accepted result
goes into a **new** batch (a new Harbor job). Reasons, from jobs.md section 5:

1. **Resume pins everything** (5.3): concurrency, `quiet`, timeout multiplier and every task byte
   must be unchanged, so a resumed batch cannot run at a different concurrency, which is often
   exactly why one stopped (rate limits, a busy machine). A fresh batch takes the concurrency of
   the invocation that launches it.
2. **Resume's filter is per exception type for the whole job and replaces its default** (5.1,
   5.2, P4): `-f RuntimeError` re-runs every `RuntimeError` trial, including units that have
   exhausted their retry limit, and forgetting `-f CancelledError` silently keeps cancelled
   trials. Per-unit retry limits could only be enforced by deleting trial directories by hand.
   The runner decides per unit which units go into the next batch.
3. **Resume destroys evidence and has crash modes** (5.1, 5.4, P20): it deletes result-less and
   filtered trial directories, leaves damaged directories behind for ever, and crashes on a trial
   directory without `config.json`. With fresh batches job directories are append-only evidence:
   a damaged or killed trial stays where it was, is reported, and its unit runs elsewhere.
4. Resume does not clean orphaned containers either (3.8); the runner sweeps them itself before
   reconciling.

### 5.2 What happens to each unit

| Trial status | Journal | Re-run? |
| --- | --- | --- |
| `VALID`, `GRADED_ERROR` | `complete` with the tidy record | never |
| `INFRA_ERROR` in `retry.statuses` (and in `retry.exception_types`, if set) | `fail(retryable)` as `RETRY:` | while the unit has fewer than `max_attempts` such outcomes (paid units: also within `max_paid_reruns`, below); the last one is `complete` with `final_failure = true` |
| `DAMAGED` in `retry.statuses` | same as above (reported in events and `status()`) | same |
| `CANCELLED`, `KILLED`, free unit | `fail(retryable)` as `INTERRUPTED:` | yes, up to `max_interruptions` (not counted as attempts) |
| `CANCELLED`, `KILLED`, paid unit | `fail(retryable)` as `INTERRUPTED:`, a **paid failure** | only within `max_paid_reruns` (below); then `complete` with `final_failure = true` |
| no trial at all (stopped before it started) | `fail(retryable)` as `NOT_STARTED:` | yes, never counted |

**Paid units.** A paid trial cancelled by `batch_timeout_s`, by a stop, or killed (any trial
directory exists, so its agent phase may have started) has consumed an attempt: its cost is
settled conservatively (the recorded `cost_usd` if any, else the full reservation as
`assumed_worst_case`), and it counts as a *paid failure*, like a retried paid `INFRA_ERROR` or
`DAMAGED`. A paid unit is re-run only while it has had fewer than `retry.max_paid_reruns` paid
failures (default 1: one re-run in total), so a paid task that always outlasts the batch timeout
is paid at most twice, not eleven times (review finding R6). `NOT_STARTED` is never counted: no
trial directory, nothing ran, the reservation is released. Free units keep `max_interruptions`.

Failure counts are read back from the journal file, so they survive any number of crashes. Every
unit ends with exactly one `done` record: the journal refuses a second, different completion,
completed units are never planned again, and reconciliation skips a unit whose outcome for that
batch is already recorded. Harbor's own trial retries are not used (`max_retries` stays 0), so a
trial directory is the only record of an attempt and per-trial cost files are complete
(agents.md 10.3).

### 5.3 Crash points and what recovery does

| The runner died ... | On the next invocation |
| --- | --- |
| before the batch manifest was written | nothing to recover; the units are still pending |
| after the manifest, before claiming | batch closed; pending units stay pending; any reservation is released |
| after claiming, before Harbor started | units are claimed by the dead session; recovery claims them again and records `NOT_STARTED` |
| while Harbor ran | Harbor got SIGINT from the parent-death signal and tore down; recovery waits for the job lock (up to `orphan_wait_s`, then kills a Harbor process that is still alive, identified by its pid file and command line), sweeps orphans, reconciles every trial on disk |
| after Harbor exited, before reconciliation | the trials are on disk; recovery reconciles them exactly as the live path would |

Verified with real Harbor: runner and Harbor's whole process group SIGKILLed together mid-batch;
two orphaned `__env` projects were removed by the recovery sweep, both units re-ran, every unit
ended with exactly one accepted result and no Compose project was left (`tests/runner/test_runner_docker.py`).

### 5.4 Stopping

* `stop_event.set()` (or Ctrl-C/SIGTERM with `install_signal_handlers=True`): the running batch
  gets one SIGINT, Harbor marks in-flight trials `CancelledError` and tears down (exit 130), the
  batch is reconciled and closed, no further batch starts. `resume()` continues.
* `request_stop(run_dir, reason="")` from any process: writes `<run_dir>/stop.request`; the
  running invocation polls for it every `STOP_POLL_S` (0.25 s), during a batch and between
  batches, and then does exactly what `stop_event.set()` does (`stop_reason = "stop requested"`,
  event `run.stop_requested`). The runner deletes the file when it ends. A request written before
  an invocation took the run lock is stale and is deleted unread, so a request made while no
  runner runs never stops a later one. `StopRequest.owner` says which runner held the lock.
* `lock_owner(run_dir)`: the pid, process start time, session id and purpose (`run`,
  `resolve_blocked`) of whoever holds `runner.lock`, from the lock file itself (written on
  acquisition, emptied on release; a record left by a killed process is recognised by its pid and
  start time and ignored). It never touches the lock. `RunLockedError` names the holder's pid and
  session.
* `batch_timeout_s`: the same for one batch; the run then continues with the next batch (its
  cancelled units are free interruptions, or paid failures within `max_paid_reruns`, 5.2).
* A batch in which Harbor exits non-zero on its own (an aborted job, P7) or runs nothing stops the
  run with `HarborJobAbortedError` after reconciliation, instead of relaunching it in a loop.
* **No progress.** A batch in which no trial produced a result (no trial `VALID`, `GRADED_ERROR`,
  `INFRA_ERROR` or `DAMAGED`: everything cancelled, killed or never started, for example a batch
  timeout shorter than the environment build) is a no-progress batch. After
  `limits.max_no_progress_batches` (default 2) consecutive ones in one invocation the run stops
  with `NoProgressError` (a `HarborJobAbortedError`) and the event `run.aborted` (reason
  `no progress`) instead of relaunching (review finding R8; before, a timeout before any trial
  started relaunched for ever). A free unit that is cancelled alone in two consecutive retry
  batches therefore also stops the run; raise the limit if that is expected.

### 5.5 Concurrency

`-n` of a batch is `run(..., concurrency=)`, else `spec.concurrency`, else
`settings.concurrency.trials` (4 by default; `CASCADEBENCH__CONCURRENCY__TRIALS` overrides). It is
recorded in each batch manifest and can differ between invocations. A condition's
`n_concurrent_agents` caps only the agent phase (the relevant knob for API rate limits,
agents.md 10.4) and is clamped to the batch's `-n` (Harbor refuses a larger value). Two runners on
different run directories share no concurrency budget: Harbor has no cross-process coordination.

## 6. Outputs

`results.jsonl`, one canonical-JSON line per finished unit, in priority order:

| Field | Meaning |
| --- | --- |
| `experiment`, `unit_id` | experiment name, journal unit id |
| `task_id`, `task_name`, `task_digest`, `harbor_task_digest` | directory name, `[task].name`, our snapshot digest, Harbor's `lock.json` digest |
| `condition`, `attempt` | condition id, attempt index |
| `status`, `valid`, `final_failure` | `TrialStatus` of the accepted trial, its `reward_valid`, whether it is a failure the policy stopped retrying |
| `reward`, `rewards` | headline reward (`reward` key, or the single key), all keys |
| `exception_type`, `suspect_rate_limit` | first exception; throttling heuristic |
| `n_input_tokens`, `n_cache_tokens`, `n_output_tokens` | from `agent_result` (input includes cache) |
| `cost_usd`, `cost_source` | exact decimal **string**, and where it came from |
| `agent_version`, `duration_s`, `agent_execution_s`, `started_at`, `finished_at` | provenance and timing (UTC) |
| `job`, `trial` | where the raw files are |

Analysis must use explicit denominators: units with `valid = false` are not zero-reward trials
(P2), and planned units without a row are absent, not missing at random. `results.jsonl` holds
finished units only, so the run directory also carries the plan, `plan.json` (rewritten with
`results.jsonl` after every batch, and when an invocation ends for any reason):

| Field | Meaning |
| --- | --- |
| `experiment`, `spec_hash` | as in the manifest |
| `tasks` | every planned task: `task_id`, `task_name`, `task_digest` |
| `conditions`, `attempts` | the planned conditions (in order) and K |
| `n_units`, `n_results`, `complete` | planned units, rows in `results.jsonl`, whether every unit is done |
| `units` | every planned unit: `unit_id`, `task_id`, `task_digest`, `condition`, `attempt`, `block` (`<task>/a<attempt>`), journal `state`, `final_failure`, `in_results` |
| `unbalanced_blocks` | see below |

A block (one task at one attempt, all conditions) is **unbalanced** when some conditions have an
accepted result (`done`) and others a final failure (`final_failure`) or no result at all
(`missing`, with the journal state: `pending`, `running`, `failed`), for example after a budget
refusal of a retry or a stop. Unbalanced blocks are listed in `plan.json`, in
`RunReport.unbalanced_blocks`, in `status().unbalanced_blocks` with one note each
(`unbalanced block alpha/a0: result for oracle; no result for opus (failed)`), in the run's echo
and in the event `run.unbalanced`, so a paired analysis never pairs over an incomplete block
silently. While a run is still going, a block awaiting a retry is listed too (`missing`).

`status(run_dir)` gives counts per journal state and status, per-condition means over valid
rewards with their `n`, open and closed batches, damaged trials, unbalanced blocks, and blocked
batches with the evidence of their unattributed trials (4.1); it reads without locking and writes
nothing.

Events (`events.jsonl`): `run.start`, `spec.limits_changed`, `snapshot.ready`,
`snapshot.source_changed`, `journal.registered`, `task.host_interpolation`, `env.ignored`,
`batch.launch`, `unit.done`, `unit.retry`, `reconcile.damaged`, `reconcile.duplicate`,
`reconcile.unattributed`, `reconcile.attributed_by_decision`, `reconcile.discarded`,
`batch.refused`, `budget.refused`, `budget.reserved`, `budget.settled`, `budget.released`,
`budget.duplicate_booked`, `budget.discard_booked`, `budget.halted`, `batch.end`,
`batch.timeout`, `recover.harbor_still_running`, `recover.sweep`, `batch.recovered`,
`batch.resolved`, `run.aborted`, `run.unbalanced`, `run.stop_requested`, `run.end`.

## 7. Paid runs

The paid path is implemented and **fail-closed**; no test or development run has ever exercised
it with a real paid agent.

### 7.1 What makes a condition paid, and what it must declare

Any agent other than `oracle` and `nop` is paid. A paid condition must set `model` (full id),
`agent_version` (pinned; sent as kwarg `version`), `api_key_name` (the variable in the secrets
file), and either a `[conditions.cost]` estimate or an entry in the `cost_model` passed to `run`.
The experiment must set `secrets_env_file`. Agent kwargs whose names look like credentials are
refused (Harbor never redacts kwargs, agents.md 7.2). `budget_kwarg` (default `max_budget_usd`)
receives the per-trial cap; a paid condition without one needs `allow_uncapped = true`.

**The `api_key_name` rule.** The key is selected by name only (Harbor's `model_api_key_name`), and
that name must be defined *in the secrets file*: a paid batch whose file lacks it is refused
before the gate (`PaidBatchRefusedError`, nothing reserved), and `run_job` refuses such a job
(`EnvFileError`). Otherwise Harbor would send whatever the child environment holds under that
name (`HOME`, `PATH`, `DOCKER_HOST`, ...) to the provider as the key. The spec also refuses an
`api_key_name` (or an `env_allow` name) that the env file may not define (below) or that starts
with `DOCKER_`.

**The secrets file is an allow-list.** It holds only literal `NAME=value` lines (optional
`export`, `#` comments, plain, `'single'` or `"double"` quoted values without `$`, backquotes or
backslashes); the whole file is validated, but only each paid condition's `api_key_name` and the
names listed in the spec's `env_allow` reach Harbor. Every other variable in the file is ignored:
the runner names them (never their values) in a warning and the event `env.ignored`, and
`build_child_env` logs the same warning. A name of `env_allow` that the file does not define
refuses the batch.

Names the file may not define at all (`FORBIDDEN_ENV_FILE_NAMES`, kept identical in
`scripts/with_experiment_env.sh`): what the launcher sets itself (`HOME`, `PATH`, `LANG`, `TERM`,
`TMPDIR`, `HARBOR_TELEMETRY`, `LITELLM_LOCAL_MODEL_COST_MAP`); credentials and endpoints agents
pick up implicitly (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`,
`ANTHROPIC_API_BASE`, `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_FORCE_OAUTH`, `OPENAI_API_KEY`,
`OPENAI_BASE_URL`, `OPENAI_API_BASE`, `HARBOR_API_KEY`); **the Bedrock and Vertex routes**, which
move billing to an AWS or Google Cloud account the ledger knows nothing about:
`CLAUDE_CODE_USE_BEDROCK` and `AWS_BEARER_TOKEN_BEDROCK` (either one switches Harbor's
`claude-code` to Bedrock, harbor `agents/installed/claude_code.py:274-280`) and the AWS
credentials and regions that route reads (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
`AWS_SESSION_TOKEN`, `AWS_PROFILE`, `AWS_REGION`, `ANTHROPIC_SMALL_FAST_MODEL_AWS_REGION`), and
the Vertex / Google Cloud names (`CLAUDE_CODE_USE_VERTEX`, `ANTHROPIC_VERTEX_PROJECT_ID`,
`CLOUD_ML_REGION`, `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_CLOUD_PROJECT`,
`GOOGLE_CLOUD_LOCATION`, `GOOGLE_GENAI_USE_VERTEXAI`, `VERTEXAI_PROJECT`, `VERTEXAI_LOCATION`;
Harbor 0.28.0's `claude-code` has no Vertex switch, but Claude Code, Harbor's
`agent_auth_resolution.py` and LiteLLM read these); the parent's AWS and Google variables are
never copied either; Claude Code tuning that Harbor turns into flags
(`CLAUDE_CODE_EFFORT_LEVEL`, `CLAUDE_CODE_MAX_TURNS`, `MAX_THINKING_TOKENS`,
`CLAUDE_CODE_MAX_OUTPUT_TOKENS`, `CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING`); code injection
(`PYTHONPATH`, `PYTHONSTARTUP`, `PYTHONHOME`, `LD_PRELOAD`, `LD_LIBRARY_PATH`); the names Harbor
exports to its Compose process (`MAIN_IMAGE_NAME`, `CONTEXT_DIR`, `PREBUILT_IMAGE_NAME`, `CPUS`,
`MEMORY`, `EGRESS_CONTROL_*`), which task compose files may interpolate; and any `DOCKER_*` name.
Use e.g. `CASCADEBENCH_ANTHROPIC_API_KEY` in `.env.experiment` (ignored by `.gitignore`, mode
0600).

### 7.2 What happens before, during and after a paid batch

0. **Halting rule** (`budget.HaltingRule`, wired in): before each batch that contains a paid
   condition, the runner adds up this run's booked paid spend (every spend on the ledger under
   the ledger units of its batch manifests, duplicates and discarded trials included) and the
   expected cost of the paid trials that have a booked spend (each batch manifest records every
   unit's expected per-trial cost). Once at least `limits.halt_min_completed` (default 3) such
   trials exist and actual spend > `limits.halt_factor` (default `"2"`) x expected, no further
   paid batch starts: the invocation stops with `stop_reason` "budget halting rule: actual spend
   ... exceeds 2 x the expected ...", the event `budget.halted` (actual, expected, threshold) and
   the same line in the echo; nothing is written for the batch. `resume()` halts again. To
   continue after checking the estimate, a human raises `[limits]` and calls `run()` with that
   spec (2). Trials released as never started count in neither figure.
1. The batch manifest is written. A paid batch is refused before the gate (state `refused`,
   `PaidBatchRefusedError`, event `batch.refused`; nothing reserved, claimed or launched) when a
   task snapshot or the Compose overlay interpolates variables of Harbor's environment
   (`find_host_interpolation`: any `${NAME}` in `task.toml`; any `${NAME}` or `$NAME` outside
   comments in a compose file of the task or the overlay, except Harbor's own Compose variables
   and, in a task's compose files, its `[environment.env]` keys; review finding R11), or when the
   secrets file is unreadable or malformed, lacks a paid condition's `api_key_name` or an
   `env_allow` name. Free runs on such a task only warn (`task.host_interpolation` event and an
   echo line at the start of every invocation). The manifest then records the ledger unit keys
   (`<task>/<condition>/a<attempt>#<claim>`, one reservation per attempt), each unit's reserved
   (upper) and expected cost, and the reservation's owner note.
2. `budget.require_authorization(ledger, experiment=<spec name>, estimates={key: upper})` reserves
   the upper estimate of every paid unit. Without a ledger, without an estimate, or without an
   authorization with enough headroom on the ledger, it raises `SpendNotAuthorized`: the batch is
   closed as `refused`, no unit is claimed, nothing is launched. Blocks stay whole: the free
   conditions of a refused block do not run alone.
3. `permit.cap_for(unit)` becomes the condition's `max_budget_usd` kwarg (Claude Code's own
   client-side cap; the vendor says spend can pass it, agents.md 4.5).
4. Units are claimed; `require_reservation` is checked for every paid unit right before launch, so
   a revocation takes effect at the next batch.
5. `run_job(..., allow_paid=True, permit=permit, ledger=ledger)`: `run_job` itself checks the
   permit against the ledger for exactly this job's paid trials (1.1) and passes only the
   allow-listed variables of the secrets file to Harbor.
6. Settlement per paid unit: `agent_result.cost_usd` (exact `Decimal`) with its `cost_source`
   (`claude_code_estimate`, `litellm_estimate`, else `other` with a note) via `ledger.settle`,
   which releases the rest of the reservation; a trial that started but recorded no cost
   (killed, cancelled, timed out) is booked at the full reservation as `assumed_worst_case`; a
   trial that never started has its reservation released. A duplicate trial of a unit is booked
   under its own ledger unit (4). Settlement is idempotent across crashes. A cancelled or killed
   paid trial is a consumed attempt (5.2).

`run(spec, dry_run=True, ledger=...)` prints the batches, their Harbor commands, the cost lines
(expected and upper per trial and in total, labelled ASSUMPTION when they are) and the gate's
read-only answer; it writes and launches nothing.

### 7.3 Checklist for the first authorised paid run

From agents.md 11.3, adapted to the runner:

1. The user has recorded an authorization for this experiment name on the ledger
   (`budget.record_authorization`, only on the user's explicit instruction).
2. `run(spec, dry_run=True, ledger=ledger)`: the gate line must say `would pass`, the cost lines
   must be the intended estimates, and the plan must show the pinned `version`.
3. Inspect the generated config without running anything: `plan(spec).batches[0].harbor_config`
   must contain `model_api_key_name`, the pinned `kwargs.version`, the empty `env` overrides, and
   no key material.
4. Optionally check Harbor's own view through the clean launcher (no trial runs):
   `scripts/with_experiment_env.sh --tmpdir .scratch/tmp --env-file .env.experiment --allow CASCADEBENCH_ANTHROPIC_API_KEY harbor run -c <config> --dry-run`;
   the auth table must show the `--api-key-name` variable selected and every ambient row "not set".
5. Run a single trial (`attempts = 1`, one task, one paid condition, `max_batches=1`). Then, in its
   trial directory: search for the last 8, 12 and 20 characters of the key; confirm
   `agent_result.metadata.cost_source` is `claude_code_estimate`; compare `n_output_tokens` with the
   last `result` line of `agent/claude-code.txt` (`modelUsage[*].outputTokens`) and `cost_usd` with
   its `total_cost_usd`; compare `agent_info.version` with `trajectory.json` `agent.version`; list
   which models appear in `modelUsage`; check the ledger's spend entry against the trial.
6. Confirm `~/.config/harbor/telemetry_id` still does not exist.
7. After each paid batch, read `suspect_rate_limit` and the timeout rate before raising
   concurrency (agents.md 10.4).

`scripts/with_experiment_env.sh --tmpdir DIR (--env-file FILE [--allow NAME]... | --no-secrets) COMMAND...`
builds the same environment as `run_job` for manual `harbor` commands (use it for `harbor job
resume` too, which has no `--env-file`). The env file is an allow-list there as well: only the
names given with `--allow` are passed (normally the `api_key_name`), every other variable of the
file is ignored with a warning on stderr that names it, and an `--allow` name the file does not
define is an error (exit 2).

## 8. Tests

```bash
source scripts/env.sh
pytest tests/harbor tests/runner -q              # unit tests; no Docker, nothing paid
pytest tests/harbor tests/runner -q -m docker    # real Harbor + Docker, oracle and nop only (about 2 min)
ruff check src/cascadebench/harbor src/cascadebench/runner tests/harbor tests/runner
```

* `tests/harbor/fixtures/sample-job/` holds real Harbor 0.28.0 trial directories (valid, graded,
  infrastructure error, cancelled, damaged `result.json`, missing `result.json`).
* The launcher tests run a fake `harbor` executable as a real subprocess: clean environment,
  process group, `/dev/null` stdin, one SIGINT, SIGKILL escalation, lock inheritance,
  parent-death SIGINT.
* The runner tests use `FakeHarbor`, which writes Harbor-shaped trial directories; a crash test
  kills a runner process with `os._exit` after its trials were written and checks recovery.
* Budget tests use temporary ledgers only and never launch a paid agent.
* Docker tests: 2 conditions x 1 task x 2 attempts end to end; runner and Harbor SIGKILLed
  mid-batch then resumed; graceful stop via `stop_event` then resumed. Each checks that every unit
  has exactly one accepted result and that no Compose project of the run is left. Their run
  directories stay under `.scratch/runner/pytest/` for inspection and can be deleted.
  `CASCADEBENCH_TEST_JOB_PREFIX` (default `rt-`, `r1-` for the review's Docker test),
  `CASCADEBENCH_TEST_SCRATCH` (the directory of their run directories) and, for the review test,
  `CASCADEBENCH_TEST_TMPDIR` let concurrent sessions keep their jobs and files apart.
* `tests/runner/test_runner_fix3.py`: paid retry limits, no-progress stop, duplicate booking,
  unbalanced blocks and `plan.json`, host-interpolation refusal, the env allow-list, blocked-batch
  resolution, the halting rule, the spec hash, `request_stop` and `lock_owner`.

## 9. Known limitations

* **The paid path has never run against a real paid agent** (project rule). Unverified: that
  Claude Code honours `--max-budget-usd` from a string kwarg in a real container (Harbor's option
  model accepts it, tested in-process), and every Claude Code behaviour listed in agents.md 12.
* Costs are what `result.json` says: Claude Code's client-side estimate, not billing data; cache
  writes are not in `result.json`. Killed or cancelled paid trials are booked at the reserved
  worst case until someone reconciles the ledger against the provider console.
* The halting rule (7.2) compares booked spend with the *expected* per-trial cost; trials booked
  at the reserved worst case (cancelled, killed, no cost recorded) push it towards halting, which
  is intended. It is checked between batches only: one batch can overshoot by up to its reserved
  total (still bounded by the authorization and the per-trial caps).
* A stop request is recognised as stale by comparing its file time with the time the invocation
  took the lock; a request written within a few milliseconds of a runner's start can be taken as
  stale (the filesystem's clock granularity). Request again if `lock_owner()` shows a runner.
* `resolve_blocked` trusts the human's decision; it does not check that an attributed trial's
  recorded task or agent matches the unit (that mismatch is why it was unattributed).
* A batch is a synchronisation point: the next batch starts when the slowest trial of the current
  one ends, so small `batch_size` values waste concurrency.
* A spec cannot be changed for an existing run directory (no "extend"); start a new run directory.
* The orphan sweep relies on Harbor 0.28.0's project naming and Compose labels; re-verify on any
  Harbor upgrade. If Docker is unreachable during recovery, the sweep is skipped and reported in
  the events.
* `suspect_rate_limit` is a text heuristic and can be wrong in both directions.
* Multi-step tasks are classified by their trial-level fields only (`step_results` are ignored).
* `status()` also scans the job directory of a batch that is still executing; a `result.json` that
  Harbor is writing at that instant (its writes are not atomic, jobs.md 4.1) can show up in
  `damaged_trials`. Its journal counts are always correct.

## 10. Harbor behaviour observed while building this

* `JobConfig` validation refuses an agent `n_concurrent` larger than `n_concurrent_trials`
  ("Agent n_concurrent (3) cannot exceed n_concurrent_trials (2)"); not in jobs.md. `JobSpec`
  checks it before launch.
* When a trial is cancelled before `/logs/agent` exists, Harbor logs a `RuntimeError: Engine cp
  failed ... Could not find the file /logs/agent/.` traceback, while the trial's `result.json`
  correctly says `CancelledError`.
* On a shared engine an image can disappear between `docker image ls` and `docker image inspect`
  (another job's teardown); the orphan listing tolerates it.
* During this work another agent edited `tasks/smoke/hello-smoke` (its Harbor digest changed from
  `sha256:a4773e58...` to `sha256:8125c8e1...`); runs already started kept using their snapshots.
* Everything else matched the documentation: exit 130 after one SIGINT to the process group with
  no leftovers, `KILLED` directories holding `config.json`, `lock.json` and `trial.log`, orphaned
  `__env` projects after SIGKILL, trial and project naming, and `--print-config` resolving a `-c`
  JSON file plus flags without Docker.
