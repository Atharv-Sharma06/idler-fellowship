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

Two modules of the harbor layer are the single place for two rules: `cascadebench.harbor.routes`
(which agent may run on which route, and what a route's endpoint, model and key must look like;
section 7) and `cascadebench.harbor.outcomes` (the table that classifies every way a trial can end;
`docs/ERROR_POLICY.md`).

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
* **Paid jobs need a reservation (or a gateway attestation), not a flag.** A job with a paid agent
  (route `direct` or `gateway`, section 7) is refused (`PaidJobRefusedError`) unless the caller passes
  `allow_paid=True` **and** the proof its route needs. A `gateway` agent needs a `GatewayAttestation`
  (7.5) and a `local` agent needs nothing (it is not paid). For `direct` agents it is the budget
  `permit` and `ledger` of an open reservation for exactly this job's `direct` trials:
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
float) and the stored `reward_valid` flag is used (Harbor's models recompute it, P23). Every trial
is classified by **the table of `docs/ERROR_POLICY.md`**
(`cascadebench.harbor.outcomes.OUTCOME_TABLE`), not by Harbor's own error policy: each way a trial can
end is exactly one of four classes, `agent` (a genuine outcome; the verifier's reward stands),
`infra` (retried under the experiment's bounded policy, recorded separately, reported), `budget`
(a spending bound stopped it: never retried, stops the run) and `cancelled`.

| `TrialStatus` | Class | Condition | Accepted as the unit's outcome? |
| --- | --- | --- | --- |
| `VALID` | agent | no exception, valid reward | yes |
| `GRADED_ERROR` | agent | an agent-caused exception with a valid reward (`AgentTimeoutError`, `NonZeroAgentExitCodeError`, context or output length, a refusal), or any exception recorded after the verifier finished | yes: a genuine result |
| `TRIAL_CAP_EXCEEDED` | agent | the gateway refused because this trial reached its per-trial cost cap | yes: reward 0 recorded by the runner, flagged |
| `INFRA_ERROR` | infra | no valid reward, an infrastructure exception, or an exception type the table does not know | retried per policy (waiting first for outage-class failures), else `unresolved-infra` |
| `DAMAGED` | infra | `result.json` that does not parse or is not a trial result | retried per policy, else `unresolved-infra` |
| `BUDGET_STOP` | budget | the gateway's final refusal (or the provider has no credit) | no: never retried, the run stops, the unit stays pending |
| `CANCELLED` | cancelled | `CancelledError` (SIGINT/SIGTERM) | re-run (interruption) |
| `KILLED` | cancelled | trial directory without `result.json` | re-run (interruption) |

`TrialRecord` also carries `outcome_key` (the row of the table), `outcome_class`, `retryable`,
`wait`, `gateway_code` and `suspect_outage`. `suspect_rate_limit` is set for a throttling exception
type, or for a graded timeout / non-zero exit whose agent logs (`agent/*.txt|log`, `trial.log`,
`exception.txt`) mention 429, 529, rate limits or overload (agents.md 10.4); `suspect_outage` for a
graded timeout whose logs show connection trouble. They are flags for analysis, not statuses.
`load_trials` never raises on a damaged directory; only call it after Harbor has exited (a running
trial also lacks `result.json`).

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
| `limits.min_free_disk_gib` | 20 (a proposal) | no batch starts, and a running one is stopped, while the run directory's file system or the Windows drive at `/mnt/c` has less free space (5.6) |
| `env_allow` | `[]` | env-file names that reach Harbor besides each paid condition's `api_key_name` (7.1) |
| `preregistered` | `false` | the run's results are reported under a preregistration: it marks its instances used like a paid run (7.6); part of `spec_hash` when true |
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
| `INFRA_ERROR` in `retry.statuses` (and in `retry.exception_types`, if set) | `fail(retryable)` as `RETRY:` | while the unit has fewer than `max_attempts` such outcomes (paid units: also within `max_paid_reruns`, below), after the backoff for outage-class failures (below); the last one is `complete` with `final_failure = true` and the row status **`unresolved-infra`**. A failure that a retry cannot fix (a rejected credential, a malformed request, a missing model) is final at once |
| `DAMAGED` in `retry.statuses` | same as above (reported in events and `status()`) | same |
| `TRIAL_CAP_EXCEEDED` | `complete` (reward 0, flagged) | never |
| `BUDGET_STOP` | `fail(retryable)` as `BUDGET:` (never counted) | not by the policy: the run stops (5.4), the unit stays pending and is run by the next authorized invocation |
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

**Backoff** (`[retry]`, `docs/ERROR_POLICY.md` section 3): before the n-th retry of a rate-limit or
provider/model-server failure the unit waits `backoff_initial_s` (constant) or
`backoff_initial_s * backoff_factor ** (n - 1)` (exponential), never more than `backoff_max_s`; the
time is written into the journal record (`until=`), so the wait survives crashes and `cb resume`, the
other units run meanwhile, and a stop request wakes the sleeping runner. Other infrastructure failures
are retried at once. Defaults: `max_attempts = 3`, exponential, 30 s, factor 2, at most 300 s.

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
* **Budget stop.** A trial the gateway refused (or whose provider has no credit, or whose account
  the provider rejected: `provider_account_error`) stops the run after its batch is reconciled:
  `RunReport.stopped`, `stop_reason` starting `budget stop:` with the refusal codes, the event
  `run.budget_stop`, the refusing trials in `batches/<job>.json` under `outcome.budget_stops`. A
  refusal without a readable code, or with a code nobody knows, stops the run as well (fail closed).
  Nothing is retried and no unit is counted as failed; the units stay pending and `cb resume` runs
  them once the authorization or the gateway is fixed (`docs/ERROR_POLICY.md` section 6). The one
  refusal that is not a stop is the trial's own cost cap (`session_cap_exceeded`, 7.5).
* **Stop for a person.** An error of the artifact collection that the errored-trial table cannot
  classify safely (an OS error whose errno is neither the agent's nor the host's, an unknown exception
  type in Harbor's collection code) is neither an agent failure nor an infrastructure failure until
  somebody decides: the run stops after the batch (`stop_reason` starting `stop for a person:`, the
  event `run.human_stop`, the errno and path in `outcome.budget_stops`), nothing is retried, excluded
  or counted, and the unit stays pending (`HUMAN:` in its journal record). A person adds a row to
  `harbor/outcomes.py` or fixes the task and runs `cb resume` (`docs/ERROR_POLICY.md` section 7).
* **Route unavailable.** Before every batch the runner asks whether the routes of its conditions are
  usable: a local condition needs its model server to answer, a gateway condition a running,
  not-halted gateway for this ledger and experiment. If not, the run stops (`stop_reason` names
  the problem, event `route.unavailable`) before anything is reserved, claimed or launched.
* **Disk space low** (5.6). Free space below `limits.min_free_disk_gib` before a batch (nothing is
  reserved, claimed or launched) or while one runs (the watch sets the stop event: the batch gets one
  SIGINT and is reconciled exactly as on `request_stop`) ends the invocation with `stop_reason`
  starting `disk space low:`, `RunReport.disk_stop` naming the file systems, and the event
  `run.disk_stop`; `cb run` exits 5. `resume()` continues once there is room.
* **Infrastructure streak.** After `limits.max_infra_batches` (default 3) consecutive batches in
  which every trial that produced a result ended in an infrastructure failure, the run stops
  (event `run.infra_halt`): something systemic is down.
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

### 5.6 Free disk space (`cascadebench.runner.diskwatch`)

The isolation overlay bounds processes, open files, file size (256 MiB) and swap, but not disk: many
256 MiB files can fill the disk until the agent timeout (`docs/ISOLATION.md`, `docs/DECISIONS.md`
R-1). Every real invocation (never a dry run, a plan or an estimate) therefore reads the free space
of two file systems:

* the one that holds the run directory (Harbor's job directories, logs, collected artifacts), and
* the Windows drive mounted at `/mnt/c`, when it exists. Both WSL virtual disks, this distribution's
  and Docker Desktop's (which holds the containers' writable layers, where a runaway agent writes),
  grow on that drive, while `df` inside WSL keeps showing the virtual disk's own, much larger, free
  space. On this workstation the run directory's file system reported 908 GiB free and `/mnt/c`
  651 GiB on 2026-12-08.

**Before every batch** (the first included), after the backoff and before the route checks, the
budget gates and the batch manifest: if a file system has less than `limits.min_free_disk_gib` free,
or it cannot be inspected or its free space cannot be read (fail closed), the run stops; nothing is
reserved, claimed or launched. The Windows drive is left out only when it is absent (`stat` says it
does not exist: not WSL); a drive that is there but cannot be inspected (a denied `stat`) is a
shortage with its error, never silently skipped (review M4-09). **Every** stop the watch causes goes
through the same report, wherever it trips (review M4-08): at the start of the invocation, during a
backoff wait (which it wakes), during the route and gateway checks, the budget gates or the marking
of the instances (the batch is closed as `refused`, a reservation just made is released, and no unit
is claimed: the runner checks the watch once more right before it claims), or during the batch. **While a batch runs**, a watch thread reads both every 5 s (`DiskSpace.poll_s`); below the
floor it sets the run's stop event, so the batch is stopped exactly as `request_stop` stops it: one
SIGINT to Harbor, the in-flight trials end `CancelledError`, the batch is reconciled and closed, and
every trial that finished keeps its result (free cancelled units are re-run as interruptions, paid
ones within `retry.max_paid_reruns`, 5.2). Either way the invocation ends as a stop, not an exception:
`stop_reason` starts `disk space low:` and names each file system with its free space, the floor and
whether a batch was running; `RunReport.disk_stop` lists them; the event `run.disk_stop` records them;
`cb run` / `cb resume` exit **5** (`docs/CLI.md`). After space is freed, `resume()` continues. The
floor is a `[limits]` field: not part of `spec_hash`, changeable for an existing run directory like
the other limits (event `spec.limits_changed`).

**The default, 20 GiB, is a proposal** for the owner to confirm or replace before an unattended run.
The reasoning: (1) the watch reacts only at its next reading, and Harbor's teardown after the SIGINT
takes up to a few seconds per trial, so the floor must absorb what the running trials write in that
window; a container writing at about 1 GiB/s (a fast NVMe disk) can add about 5 GiB per trial in one
5 s interval, so 2 to 4 trials (the pilot's concurrency) can add 10 to 20 GiB in the worst case; (2)
a task's image build and Docker's build cache need a few GiB of their own; (3) Windows itself
misbehaves on a nearly full system drive (updates, the page file, the WSL disks' own growth).
`cb doctor` fails below 5 GiB and warns below 50 GiB on the repository's file system; 20 GiB sits
between them. The number has not been measured against a real runaway trial; the tests use a fake
reader and never fill a disk.

What it does not do: it does not bound the disk of a single trial or give space back (a WSL virtual
disk does not shrink by itself when files are deleted; reclaiming it is a manual step); it watches
`/mnt/c` only, so a Docker disk image moved to another Windows drive is not watched; a burst that
writes more than the margin within one reading interval can still fill the disk.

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
| `route`, `model`, `model_kind` | the condition's route (`free`, `direct`, `local`, `gateway`), its model id, and `local`, `api` or `null` (no model): local and API results are never pooled by accident (`cb analyze` groups by kind) |
| `reproducibility` | local conditions only: the record of the model that ran (7.4) |
| `trial_status`, `outcome_class`, `outcome_key` | the trial's own status and the class and row of the errored-trial table that decided it (`status` is `unresolved-infra` for a unit that ran out of infrastructure attempts) |
| `infra_failures`, `trial_attempts`, `suspect_outage` | how many attempts of the unit ended in an infrastructure failure and how many trials were launched; a graded timeout with connection trouble in its logs |
| `trial_cap_exceeded`, `reward_source` | a trial that reached the gateway's per-trial cost cap: reward 0, `reward_source = "runner"` |
| `artifact_collection_failed`, `artifact_collection_error` | a trial whose own artifact tree the host could not read back (the agent left a file with mode 000, a path too long): reward 0 recorded by the runner, `valid = true` (a failed trial, never excluded), never retried; the errno and path that decided it (`docs/ERROR_POLICY.md` section 7) |
| `cost_usd`, `cost_source`, `harbor_cost_usd`, `gateway_requests`, `gateway_refusals` | gateway trials: what the gateway booked for the trial's session key (`cost_source = "gateway_log"`), LiteLLM's own estimate beside it |
| `gateway_session_key`, `gateway_attributed`, `gateway_ledger_spent_usd`, `gateway_cap_usd`, `gateway_committed_usd` | gateway trials: the key the trial's log lines were found under (7.5), whether they were found (false: the trial spent tokens but the log has no line for its key), and the ledger's own figures for that session from the status document (spent, cap, spent plus reserved) |
| `environment_setup_s`, `agent_setup_s`, `verifier_s` | phase timings (with `duration_s`, `agent_execution_s`) |
| `science_file`, `science_problem`, `science_metrics`, `science_components`, `science_reward` | the verifier's `science_metrics.json` (docs/METRICS.md): the metrics object with `null` kept as `null`, the per-artifact components, and a recorded problem (`missing`, `unparsable`, `invalid`, a reward that differs from `reward.txt`) when a file that should be there is not usable; `not-applicable` for a task whose verifier writes none, `not-run` for a trial cap, `not-read` for a trial that is not an accepted result |
| `task_metadata`, `role` | the task's difficulty factors from `[metadata]` (`correction_required`, `dependency_depth`, `correction_form`, `branches`, `conclusion_changes`, `invalid_records`, `difficulty`, `category`, `matched_pair`, `arm`, ...; the whitelist is `FACTORS` in `runner/science.py`, nothing else is copied) and the role: `correction`, `control`, or `clean` for a task with `arm = "clean"` (the third arm of a pair: it records `correction_required = false` but is never a control, review M4-10), else `null` |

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
(`missing`, with the journal state: `pending`, `running`, `failed`, or `not_started` for a unit whose batch never started a trial for it), for example after a budget
refusal of a retry or a stop. Unbalanced blocks are listed in `plan.json`, in
`RunReport.unbalanced_blocks`, in `status().unbalanced_blocks` with one note each
(`unbalanced block alpha/a0: result for oracle; no result for opus (failed)`), in the run's echo
and in the event `run.unbalanced`, so a paired analysis never pairs over an incomplete block
silently. While a run is still going, a block awaiting a retry is listed too (`missing`).

`status(run_dir)` gives counts per journal state (`pending`, `running`, `done`, `failed` and
`not_started`: a unit the journal records as `failed` with a `NOT_STARTED:` error, because its batch
never started a trial for it, is counted apart so that `failed` holds only units that really failed;
`plan.json` keeps the raw journal state) and status, per-condition means over valid
rewards with their `n`, open and closed batches, damaged trials, unbalanced blocks, and blocked
batches with the evidence of their unattributed trials (4.1); it reads without locking and writes
nothing.

Events (`events.jsonl`): `run.start`, `spec.limits_changed`, `snapshot.ready`,
`snapshot.source_changed`, `journal.registered`, `task.host_interpolation`, `env.ignored`,
`batch.launch`, `unit.done`, `unit.retry`, `run.backoff`, `route.unavailable`, `run.budget_stop`,
`run.infra_halt`, `local.record`, `local.record_changed`, `task.not_isolated`,
`reconcile.gateway_refusal`, `reconcile.science_problem`, `gateway.log_unreadable`,
`gateway.status_unreadable`, `gateway.session_collision`, `gateway.unattributed_trial`,
`run.attribution_stop`, `run.human_stop`, `gateway.setup_warning`, `reconcile.damaged`, `reconcile.duplicate`,
`reconcile.unattributed`, `reconcile.attributed_by_decision`, `reconcile.discarded`,
`batch.refused`, `budget.refused`, `budget.reserved`, `budget.settled`, `budget.released`,
`budget.duplicate_booked`, `budget.discard_booked`, `budget.halted`, `batch.end`,
`batch.timeout`, `recover.harbor_still_running`, `recover.sweep`, `batch.recovered`,
`batch.resolved`, `run.aborted`, `run.unbalanced`, `run.stop_requested`, `run.disk_stop` (5.6),
`instances.marked_used`, `instances.mark_failed` (7.6), `run.end`.

## 7. Routes and paid runs

Every condition declares **where its model calls go**: its *route* (`route = "..."`; the default is
`free` for `oracle` and `nop`, `direct` for everything else). The route decides who can spend money
and which endpoint the calls may reach, and the rules of a route are enforced twice, with the same
function (`cascadebench.harbor.routes.check_route`): when the spec is loaded and again when a Harbor
job is built and launched (`AgentSpec`, `JobSpec`, `harbor_config`, `run_job`), which also checks the
finished Harbor document against the declared routes.

| Route | What it is | Agents | Costs | Needs |
| --- | --- | --- | --- | --- |
| `free` | no model is called | `oracle`, `nop` | nothing | nothing |
| `direct` | an in-container agent talks to the provider itself | any other agent that is not host-side, in practice `claude-code` | money | secrets file, ledger, authorization, permit, per-trial cap (7.1 to 7.3) |
| `local` | the host-side Terminus-2 against an OpenAI-compatible model server on the WSL loopback | `terminus-2` | nothing | the server answering (7.4) |
| `gateway` | the host-side Terminus-2 through the local spend-bounding gateway | `terminus-2` | money | ledger, authorization, a running gateway (7.5) |

The allow-list of agents per route lives in one place (`ROUTE_AGENTS`, `HOST_SIDE_AGENTS` in
`cascadebench.harbor.routes`). A condition whose agent cannot run on its route is refused with a
message that says why (`claude-code` on `local`: it runs inside the container and would call a
provider itself; `terminus-2` on `direct`: it makes its model calls from the host and has no
per-trial spend cap, so use `gateway` or `local`). **There is no way to put a base URL on a
`direct` or `free` condition** (a loopback address would send a provider key to a local service,
anything else is never allowed), and no agent option (`api_base`, `base_url`, `llm_kwargs`) can move
an endpoint. `[routes]` in the spec is the configured allow-list (defaults: the local alias and
port of this workstation, gateway port 18435, which can never be a local port).

**A provider key never shares a Harbor process with a host-side agent.** The key of a `direct`
condition is put in the environment of the Harbor process, and the Terminus-2 of a `local` or
`gateway` condition runs inside that process. So one experiment (and one Harbor job) cannot hold a
`direct` condition together with a `local` or `gateway` condition: the spec is refused at load and
`JobSpec` again at launch ("must not share a process"). `free` conditions mix with anything, and
`local` with `gateway` may share a run (neither has a provider key). For a job without a `direct`
agent the secrets file is never read at all, so a provider key left in it cannot reach Harbor; for
`gateway` the only secret is the gateway's per-run token, read from its token file (mode 0600) and
added under the agent's `api_key_name`.

### 7.1 What makes a condition paid, and what it must declare

A condition is paid when its route is `direct` or `gateway` (`ConditionSpec.paid`); a `direct`
condition is the one that needs a per-trial reservation (`ConditionSpec.reserved`). A `direct`
condition must set `model` (full id),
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

Everything in 7.2 describes `direct` conditions. A `gateway` condition has no per-trial
reservation, cap or secrets file (7.5), and a `local` condition is not paid at all.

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

### 7.4 Local conditions (zero cost)

```toml
[[conditions]]
id = "local-qwen"
agent = "terminus-2"
route = "local"
model = "openai/cb-qwen36-35b-a3b-q4km-c64k"   # openai/<alias>; the alias must be in [routes] local_aliases
base_url = "http://127.0.0.1:11435/v1"           # http, host exactly 127.0.0.1, localhost or [::1], an allowed port
api_key_name = "CB_LOCAL_DUMMY"                  # CB_LOCAL_<NAME>; selected by name, never a real key variable
api_key_value = "dummy"                          # a literal dummy held in the spec (nothing secret)
[conditions.sampling]                            # explicit: nothing is left to a default
temperature = 1.0
max_tokens = 8192
seed = "unseeded"                                # or an integer
[conditions.model_info]                          # without it Terminus-2 assumes a 1,000,000-token context
max_input_tokens = 57344
max_output_tokens = 8192
```

Refused at load and again at launch, each with a test (`tests/harbor/test_harbor_routes.py`,
`tests/runner/test_runner_routes.py`): a host that is not loopback (including `127.0.0.2`, `0.0.0.0`,
`LOCALHOST`, a name that merely starts with `localhost`), a scheme other than `http`, user info, a query,
a missing port, a port outside `[routes] local_ports`, an alias outside `local_aliases`, a model id that
is not `openai/<alias>`, an agent that is not host-side, a missing `model_info` or `sampling`, costs in
`model_info` other than 0, `max_input_tokens + max_output_tokens` above the alias's configured context
(the server silently drops the start of a longer prompt), a value that looks like a credential
anywhere (a dummy must be a few lower-case words), a key variable that is not `CB_LOCAL_*`,
`record_terminal_session = true` (the recorder needs network in the isolated container), `cost`,
`agent_version`, a secrets file. The condition has no ledger, no permit, no cost estimate, no
`env_allow`; Harbor's environment gets only the dummy key.

**It runs only if the model server answers.** At the start of every invocation, before anything is
written, the runner asks the server through the condition's own base URL: `/api/version`,
`/api/show` for the alias (its configured `num_ctx` must be at least the alias's allowed context),
`/api/tags` (digest), one tiny generation that loads the model, `/api/ps` (the context of the loaded
instance and the share on the GPU), and `nvidia-smi`. Before **every batch** it asks `/api/version`
again; if the server is gone the run stops (resumable) without touching the units. The answers are the
**reproducibility record** (`cascadebench.runner.localmodel`): alias, Ollama version, model digest,
weights file digest, quantization, parameter size, native context, `num_ctx` configured and loaded,
the model's default parameters, GPU name, driver and VRAM in use, warm-up timing. It is written into
the run manifest (`manifest.json`, `local_models`), into every batch manifest and into every
`results.jsonl` row of a local condition. On `cb resume` a model that is not the one the run started
with (digest, weights, quantization, size or configured context changed) is **refused** (start a new
run directory: the two parts must not be pooled); a different Ollama version (the app updates itself)
is reported and the run goes on.

`cb analyze` groups conditions by `model_kind` (`local`, `api`; `oracle` and `nop` belong to every
group) and analyses each group on its own; a pair that compares a local with an API condition is
refused (exit 3) unless `--allow-mixed-model-kinds` is given (`docs/CLI.md`).

### 7.5 Gateway conditions (paid, bounded by the gateway)

```toml
[routes]
gateway_port = 18435                       # the one loopback port a gateway condition may use
gateway_config = "../gateway/pilot-1.toml" # the gateway's own TOML (its token file, status file, request log)
gateway_plan = "../gateway/pilot-1-plan.toml"  # the plan of the gateway's `estimate` (docs/GATEWAY.md 9)
# accepted_estimate_flags = ["TRIAL_CAP_TOO_TIGHT"]  # the owner's written acceptance of an AT_RISK, flag by flag
[[conditions]]
id = "opus-gw"
agent = "terminus-2"
route = "gateway"
model = "anthropic/claude-opus-5-5"
base_url = "http://127.0.0.1:18435"        # no path: LiteLLM adds /v1/messages
api_key_name = "CB_GATEWAY_TOKEN"          # Harbor selects this variable; the launcher fills it with the gateway's per-run token
[conditions.sampling]
temperature = "provider-default"           # no temperature is sent: Opus 5.5 rejects any value (see "Sampling" below)
max_tokens = 4096                          # LiteLLM would ask for 128,000 and the gateway would refuse
seed = "unseeded"                          # the provider API has no seed
[conditions.cost]                          # per-trial estimate: the plan, the authorization check, the halting rule
expected_usd = "0.40"
upper_usd = "1.25"
assumption = "..."
```

The runner sets `session_id_headers = ["X-Session-ID"]` and `llm_call_kwargs.max_tokens` itself (the
gateway attributes every request, its cost and any refusal to a trial through the first, and refuses a
request without the second), sends no per-trial cap flag (Terminus-2 has none; the spend bound is the
gateway), forces `record_terminal_session = false`, and refuses a `gateway` condition whose port is not
`[routes] gateway_port`, whose model is not `anthropic/<model>`, that sets a seed or a `session_id` (one
fixed id would make every trial of the condition one session, with one shared cap), or that has no
`gateway_config`. It also refuses a task whose name contains `-cont-` or `-summarization-` (the
gateway would read its trials' session ids as continuations of another trial's).

* **Sampling (`sampling.temperature`).** The value is a number or the word `"provider-default"`. The word
  means that **no temperature is sent**: the option is left out of the agent options (Terminus-2 then
  sends no `temperature`, and neither `top_p` nor `top_k`, which no condition can set), and the word
  itself is part of the spec hash and of the manifest's `conditions`, so the preregistration can state
  it and a later change of it is a different experiment. The route rule (`harbor/routes.py`, one table
  `PAID_SAMPLING` with its source and its date) accepts a number on a gateway condition only for a model
  that takes one:

  | Model | A number |
  | --- | --- |
  | Fable 5.x, Mythos 5.x, Opus 5.5, Opus 5, Opus 4.8, Opus 4.7, Sonnet 5 | never: the provider answers any value with HTTP 400 |
  | Sonnet 5.5, Haiku 5.5 | only the default, 1.0 (any other value is HTTP 400) |
  | Opus 4.6, Opus 4.5, Sonnet 4.6, Haiku 4.5 | any value of the API's own range, 0 to 1 (the spec's 0 to 2 is the local, OpenAI-style range) |
  | any model that is not in the table | never: the answer for a model nobody checked is the one that cannot be wrong |

  The table is the documented behaviour of the API as read on 2026-12-08, not a measurement: the canary
  (docs/PILOT_RUNBOOK.md) is the first real test, and `tests/harbor/test_harbor_paid_sampling.py` fails
  when a model of `configs/pricing.toml` has no row. The rule is checked at load, again at launch, and a
  last time on the Harbor document itself. The local route is the opposite: an explicit number is
  required and the word is refused there (a local server's default is not a recorded setting).
  `llm_call_kwargs` takes `max_tokens` (and, locally, `seed`) only, so `top_p` and `top_k` cannot be
  sent on any route.
* **Agent options (`kwargs`, `effort`) are an allow-list on the paid route.** A gateway condition may
  carry only `max_turns`, `enable_summarize`, `proactive_summarization_threshold`, `parser_name` and
  `reasoning_effort` (the condition's `effort`), besides the options the runner writes itself
  (`temperature`, `llm_call_kwargs`, `model_info`, `record_terminal_session`, `session_id_headers`); the
  list is `GATEWAY_AGENT_OPTIONS` in `harbor/routes.py`. Every other option is refused with its reason,
  at load, at launch and on the Harbor document. Named in the tests because they are real Terminus-2
  options: `extra_env` (it becomes the shell environment of the task container, a channel from the
  specification into the container), `llm_backend`, `use_responses_api` (a path the gateway does not
  serve), `max_thinking_tokens` (a fixed thinking budget, which the Claude 5.5 models reject) and
  `interleaved_thinking`. An allow-list was chosen over a deny-list because a Harbor update that adds an
  option must not be able to widen what a paid condition sends without a decision here.

* **What the gateway's files must say (read when the spec is loaded, through the gateway package).** The
  configuration named by `gateway_config` must set `per_session_cap_usd` (the per-trial cost cap:
  without it one trial can use the whole ceiling and a runaway cannot be told from a run that is out
  of money; docs/GATEWAY.md 5.8 and 13.13), must not set `halt_on_account_error = false` (the provider's
  spend limit or an empty balance would not stop the run), must allow every condition's model
  (canonically, by the price table, as the gateway itself decides) and accept its `max_tokens`
  (`max_output_tokens`). A spec that does not fit is an invalid spec (`cb run`: exit 1, with the reason).
  The optional `max_uncertain_spend_usd` only gives a warning when it is missing. Of the three things
  a pilot needs (`per_session_cap_usd`, `session_id_headers`, `llm_call_kwargs.max_tokens`) the first is
  a property of the gateway and the other two of the condition; the route check requires both of those,
  and none of them can be switched off from the spec.
* **The estimate (`gateway_plan`).** `cb run --dry-run` runs the gateway's own `estimate`
  (`cascadebench.gateway.estimate.evaluate_plan`) on the plan, against the gateway's per-trial cap, the
  trials still to run and, when `--ledger` is given, what the ledger already holds, and prints its
  verdict and every flag (`TRIAL_CAP_BELOW_RESERVATION`, `TRIAL_CAP_BELOW_EXPECTED`,
  `TRIAL_CAP_TOO_TIGHT`, `TRIAL_CAP_BELOW_UPPER`, `TAIL_STARVATION`, ...) under `gateway:`. A plan must
  describe the experiment (a condition with the same id, the same model, the same `max_tokens`). The
  plan file's own `trials` and `concurrency` are a draft: the estimate is made for the trials still to
  run (`cascadebench.runner.estimate_inputs`: the journal's unfinished units, tasks x attempts for a
  spec that has not started) at the concurrency of the invocation (`--concurrency`, else the spec's,
  else the settings'), and `cb budget estimate` and the preflight of a real run make it from the same
  inputs, so the three verdicts are one. On this route the runner reserves nothing: the plan's upper
  estimate is only the authorization-headroom check, and the confirmation sentence says so. A real
  run is **refused** (`GatewaySetupError`, `cb run`: exit 3, before anything is written, reserved or
  launched, and before the owner is asked to confirm) when the plan is missing, does not match, the
  verdict is `NOT_FEASIBLE` (never accepted), or the verdict is `AT_RISK` with a flag that is not listed
  in `[routes] accepted_estimate_flags`: the owner accepts a risk knowingly, in writing, in the spec
  (docs/GATEWAY.md 13.8).
* **The ledger and the authorization**, exactly like a `direct` condition's gate but **without
  per-trial reservations**: the gateway reserves every request itself on the same ledger
  (`Ledger.reserve_under_ceiling`), and a second reservation would count the money twice. Before every
  batch with gateway units the runner checks, read-only, that a ledger was given, that it holds an
  authorization for this experiment with headroom for the batch's upper estimate
  (`budget.check_spend`), and that the gateway has that much room under its own ceiling. Without a
  ledger or an authorization the batch is refused (`SpendNotAuthorized`, exit 3), nothing launched.
  `plan` and `cb run --dry-run` show the same answer (`WOULD REFUSE: no ledger given`, `WOULD REFUSE: no
  authorization is on record ...`).
* **The gateway preflight is the gateway's own status document** (`cascadebench.runner.gateway_client`;
  `cascadebench.gateway.status.collect_status`, schema version 1, docs/GATEWAY.md 10.1; the same
  document as `cb gateway status --json`). It is the single readiness check, before the first batch and
  before every later one: no network call, no token, no second readiness logic of the runner's own. A
  batch starts only if the document says `ready`, is not `halted`, is about this experiment, the
  condition's port and (when given) this ledger, sets a `per_session_cap_usd`, and has room under the
  ceiling; the token file must be readable by its owner only. **Any other schema version, a missing key
  or a value of the wrong type is refused** (`gateway not available: its status document has schema
  version 2 ...`): a status the runner cannot read exactly is a status it cannot trust. The same
  function is read again after a batch for the per-session records.
* **The token**: the launcher reads the gateway's per-run token from its token file (which must be
  readable by the owner only) when it starts Harbor and hands it over under `api_key_name`; the token
  is never in a spec, a manifest, an event or a log, and no secrets file is involved (a provider key
  cannot be named: `ANTHROPIC_API_KEY` and friends are forbidden names). A gateway job never reads the
  secrets file at all, and an experiment cannot hold a `direct` condition together with it (7).
* **Attribution by session key.** A trial's log lines and its per-session record are found by the
  gateway's **`session_key`**, never by `client_session`: the key of `<id>`, `<id>-cont-<n>` and
  `<id>-summarization-<n>-<kind>` is `<id>`, so a trial's summarisation calls are charged to it (its
  cost, its refusals, its cap). The key of a trial is computed with the gateway's own `session_key`
  function from the session id Harbor recorded in its `trajectory.json` (`<trial name>__agent`, unique
  per trial; the spec cannot set `session_id`). Two trials of one batch that recorded the same key cannot
  be told apart and get no attribution (event `gateway.session_collision`). A trial that spent tokens
  (it made model calls, and every call goes through the gateway) but has no line in the gateway's log
  under its key is flagged (`gateway_attributed = false`, Harbor's own cost estimate stays) **and the
  run stops after that batch** (`gateway attribution stop`, events `gateway.unattributed_trial` and
  `run.attribution_stop`): the session id did not arrive or is shared, so the trials' costs and caps
  cannot be told apart and the next batch would spend with no per-trial bound. The results stand and
  the other units stay pending; `cb resume` continues once the cause is fixed. An unreadable log
  proves nothing and stops nothing (event `gateway.log_unreadable`).
* **Refusals are budget stops, the cap is a failure, the cost is the gateway's**:
  `docs/ERROR_POLICY.md` section 6. In short, with the real texts of the gateway's own code:
  `session_cap_exceeded` (HTTP 401, the trial hit **its own** cap) is the agent's: reward 0 recorded by
  the runner, flagged `trial_cap_exceeded`, never retried, the run goes on; `provider_account_error`
  (the Console spend limit, an empty balance or a rejected key: the trial sees the provider's own
  error, only the gateway's log says so) and **every other** final refusal stop the run and leave the
  unit pending; a refusal with no readable code, or with a code nobody knows, stops the run too (fail
  closed), and never counts as an agent failure. A cap the gateway's own records do not show is not
  believed. The halting rule (`limits.halt_factor`) applies to the finished gateway trials, comparing
  the gateway's booking with the conditions' expected cost.
* Nothing here has been run against a real provider: the gateway route is tested with the gateway's
  real status document, configuration and estimate on temporary files, a fake gateway client for the
  control loop, and the refusal texts that the gateway's own code builds.

### 7.6 Used instances (`cascadebench.runner.marking`)

The generation framework makes an instance immutable once it is marked used (`used/<instance>.json`
in its output root, and `used` in the root's manifest; `cb generate mark-used`): the writer then
refuses to regenerate it with different bytes, even with `regenerate=True`, and recreates a deleted
one only byte-identical. A result is only reportable if the task it belongs to can never silently
change, and gate B07 (versioning and change control) fails for an instance a results file names that
is not marked. So the runner marks:

* **Which runs.** A run that is **paid** (any `direct` or `gateway` condition) or whose spec says
  **`preregistered = true`**. A free run that is not preregistered (a local-model rehearsal, an oracle
  check), `run(dry_run=True)`, `plan`, `estimate_inputs` and `cb budget estimate` mark nothing.
* **What.** Every task of the run, not only the next batch's: each *generated* instance (the
  `task.toml` of the run's **snapshot**, the bytes it executes, has `[metadata.generator]`; the
  source is never asked, since it may have changed after the snapshot, review M4-06) is marked in
  its output root (`<root>/tasks/<instance>`)
  with the note `used by experiment <name> (<paid|preregistered>); marked by the runner when the run
  started` (no path: markers may be published). A hand-written task (no generator metadata: a smoke,
  profiling or calibration task) has nothing to mark and is listed as such in the event.
* **When.** Once per invocation, inside the launch of the invocation's first batch: after the batch
  passed the budget gates (the gateway route's read-only authorization and ceiling check; the direct
  route's authorization and reservation) and before any unit is claimed or any trial launched. The
  event `instances.marked_used` (reason, the marked instances with their output root and marker, the
  tasks that are not generated) precedes `batch.launch`. Marking is idempotent: a resumed run marks
  again and nothing changes.
* **One locked digest.** The runner passes the snapshot's digest to the writer
  (`mark_used(..., expected_digest=...)`), which computes the source's tree digest once under the
  output root's lock (the lock every writer holds), compares it with that digest, with an existing
  marker and with the manifest's record, and only then publishes the marker and the manifest's
  `used` flag in the same locked section. A refused mark writes nothing (review M4-07): no marker
  with the wrong digest is left behind for a later run to trip over.
* **Fail closed.** The run stops with `InstanceMarkError` (`cb run`: refused, exit 3) before anything
  is claimed, launched or spent when a generated instance is outside an output root, its directory is
  gone, its bytes differ from the snapshot the run executes (it changed after the run started, its
  generator table removed included), or the writer refuses (it is marked with other bytes, or differs
  from its manifest). The batch is closed as
  `refused`, a reservation the direct route's gate had just made is released, and the event
  `instances.mark_failed` holds the reasons.

On the direct route the authorization check and the reservation are one step, so a run that cannot
mark has reserved and released (both on the ledger, no spend). The tests are
`tests/runner/test_runner_marking.py` (with real generated instances of a test family; the writer's
own refusals are `tests/generate/test_generate_writer.py`).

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
* Routes and the errored-trial policy (all fast, none contacts a model server, provider or gateway):
  `tests/harbor/test_harbor_routes.py` (every refusal path of every route, the launcher),
  `tests/harbor/test_harbor_outcomes.py` (one test per row of the table, every named exception, the
  documentation), `tests/runner/test_runner_routes.py` (spec refusals at load time, the local route
  end to end with a fake model server and the reproducibility record, the gateway gate with a fake
  gateway), `tests/runner/test_runner_infra_policy.py` (every class through the control loop, retry
  exhaustion, backoff, budget stops, the trial cap, gateway cost),
  `tests/runner/test_runner_gateway_client.py` (the real status document: attestation, every refusal,
  schema mismatches, attribution by session key), `tests/runner/test_runner_gateway_setup.py` (the
  gateway's configuration, plan and estimate: every trial-cap flag, acceptance, session ids),
  `tests/runner/test_runner_gateway_attribution.py` (provider account error, unknown or missing codes,
  the cap confirmed or not, collisions), `tests/runner/test_runner_gateway_real_refusals.py` (a real
  `GatewayServer` on loopback with a stub provider that never leaves the process, called by the real
  LiteLLM client: the exceptions Harbor would record, the real log and status, the provider's spend
  limit seen only in the log, the attestation; no key, no network, no money),
  `tests/runner/test_runner_artifact_collection.py` (an agent that leaves unreadable or too-deep
  artifacts, a full host disk, an error nobody can classify: the control loop),
  `tests/runner/test_runner_artifacts_docker.py` (marked `docker`: the same with real Harbor, oracle
  only, scratch tasks whose reference solution damages the artifact tree), `tests/cli/test_cli_gateway_run.py` (the dry run's verdict and
  the refusals through `cb run`), `tests/runner/test_runner_science.py`
  (the verifier's metrics file), `tests/cli/test_cli_sensitivity.py` (model kinds, the sensitivity
  report, the diagnostics). `tests/runner/test_runner_routes_docker.py` (marked `docker`) runs the new
  row fields end to end with the real Harbor. The local-model run is not a test (it needs the GPU): it
  is the on-demand script `.scratch/rt3/e2e_local.py` (7.4).
* `tests/runner/test_runner_fix3.py`: paid retry limits, no-progress stop, duplicate booking,
  unbalanced blocks and `plan.json`, host-interpolation refusal, the env allow-list, blocked-batch
  resolution, the halting rule, the spec hash, `request_stop` and `lock_owner`.
* `tests/runner/test_runner_diskwatch.py`: the free-space floor (5.6) with a fake reader: the spec
  field, both file systems, an unreadable one, the check before a batch, the watch stopping a running
  batch with no result lost and resume afterwards, the CLI's exit code 5. `tests/conftest.py` gives
  every other test an ample fake free space (a test must not depend on how full the machine is;
  `/tmp` here is a 20 GiB tmpfs), and a test that runs the runner in a subprocess passes its own
  reader. `tests/runner/test_runner_marking.py`: used instances (7.6).

## 9. Known limitations

* **The gateway route has never run against a real provider** and the `direct` path never against a
  real paid agent (project rule). The local route has run with the real model (7.4).
* A host-side agent on a task whose container has network access is not an isolated run: the runner
  records `network_isolated` per task in the manifest and warns (`task.not_isolated`); it does not
  refuse.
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
* The free-space floor (5.6) is a proposal that no real runaway trial has tested; the watch reads
  every 5 s, so a faster burst can still pass the floor, and it does not watch a Docker disk image
  on a Windows drive other than `/mnt/c`.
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
