# End-to-end free pilot with `cb`

A zero-cost run of the whole lifecycle through the `cb` command line (`docs/CLI.md`): health
check, task validation, an experiment, a crash and recovery, a graceful stop, analysis, and the
paid-run refusals. Only the `oracle` and `nop` agents ran; no API was called and nothing was
spent. No ledger other than a temporary, never-created path was used.

Run on 2026-12-05 (local time; UTC timestamps in the logs are 2026-12-06) on the reference
workstation (`docs/HARDWARE.md`): Harbor 0.28.0, Docker Engine 29.9.2, Compose 5.6.1, WSL 2.
Docker concurrency 2 throughout (other agents were using the engine at the same time), Harbor job
names prefixed `cli-`, `TMPDIR=.scratch/cli/tmp`. Every command was run from the repository root
after `source scripts/env.sh`; complete logs are in `.scratch/cli/e2e/*.log` (git-ignored), the
helper scripts in `.scratch/cli/` (`e2e.sh`, `kill_run.sh`, `stop_run.sh`, `verify_run.py`).

## Results at a glance

| Step | Command(s) | Outcome |
| --- | --- | --- |
| 1 | `cb doctor`; `cb diagnose --quiet` | 16 ok, 0 fail (final run); diagnose exit 0 in 6 s |
| 2 | `cb validate tasks/smoke/hello-smoke` | verdict `pass-auto0`, exit 0; 27 gates passed, 9 outstanding by design (PAID/HUMAN/not implemented); 119 s |
| 3 | `cb run configs/experiments/smoke-free.toml` (dry run, then real) | dry run wrote nothing; 16/16 units VALID in 129 s (2 batches of 8 trials) |
| 4 | SIGKILL of `cb run` mid-batch, `cb status`, `cb resume` | 16/16 units with exactly one `done` record each; no Compose project left; `cb cleanup --dry-run` found nothing |
| 5 | `cb analyze RUN --pair oracle:nop` | oracle mean 1.000 (4 tasks, 8 attempts, 8 valid), nop mean 0.000 (4, 8, 8); difference 1.000, exact sign-flip p = 0.125 |
| 6 | `cb budget estimate` / `cb run` on the paid template | refused, exit 3 (16 placeholders); a filled copy: assumption-labelled estimate (expected 2.4, upper 8 USD), and every real run refused (exit 3) without an authorization |
| extra | `cb stop` on a running `cb run`, then `cb resume` | graceful stop (cb exit 4), resume to 16/16, exactly one result per unit |

## 1. Health check

```text
$ cb doctor
OK    settings                 repository /home/atharv/projects/CascadeBench; concurrency.trials = 4; jobs directory /home/atharv/projects/CascadeBench/jobs
OK    python                   Python 3.13.18 at /home/atharv/projects/CascadeBench/.venv/bin/python
OK    docker                   Docker Engine 29.9.2 is reachable
OK    docker.compose           Docker Compose 5.6.1
OK    harbor.version           Harbor 0.28.0 (pinned 0.28.0)
OK    harbor.bin               /home/atharv/projects/CascadeBench/.venv/bin/harbor
OK    env.HARBOR_TELEMETRY     HARBOR_TELEMETRY=0
OK    env.LITELLM_LOCAL_MODEL_COST_MAP LITELLM_LOCAL_MODEL_COST_MAP=True
OK    env.CASCADEBENCH_ROOT    /home/atharv/projects/CascadeBench
OK    credentials.experiment   no experiment key variable in this shell
OK    credentials.developer    no credential-like variable in this shell
OK    disk.repository          /home/atharv/projects/CascadeBench: 911.7 GiB free
OK    disk.tmp                 /tmp: 15.5 GiB free
OK    disk.tmpdir              /home/atharv/projects/CascadeBench/.scratch/cli/tmp: 911.7 GiB free
OK    harbor.orphans           no orphaned Compose project; 0 in use by running jobs; 0 not this project's
OK    harbor.temp_dirs         no stale Harbor temp dir of this project

0 fail, 0 warn, 16 ok
[exit 0, 1 s]

$ cb diagnose --quiet
[exit 0, 6 s]
```

The first `cb doctor` of the session (before step 2) reported one warning: four "stale Harbor
temp dirs" under `.scratch/cli/tmp/pytest-of-atharv/...`. They were the fake Harbor temp
directories that `tests/cli` creates as fixtures (the tests had run with `TMPDIR` there); the
detector was right to list them. They were deleted, and every later `cb doctor` was clean.

## 2. Validate the smoke task

```text
$ cb validate tasks/smoke/hello-smoke --concurrency 2 --job-prefix cli-vg
validating task tasks/smoke/hello-smoke (36 gate(s))
  dynamic products needed: ['controls', 'network', 'nop', 'oracle', 'regrade', 'tamper']
  harbor: oracle x3 on hello-smoke (job cli-vg-hello-smoke-oracle-20261206T005518Z-a59014)
  harbor: nop x3 on hello-smoke (job cli-vg-hello-smoke-nop-20261206T005518Z-a59014)
  harbor: oracle on 7 snapshot(s) ['ctl-crlf-ending', 'ctl-empty-file', 'ctl-missing-newline', 'ctl-wrong-content', 'tamper-forge-reward', 'tamper-shadow-tools', 'net-none'] (job cli-vg-hello-smoke-snap-20261206T005518Z-a59014)
  harbor: 4 regrade(s) of ['oracle', 'ctl-crlf-ending']
== task: hello-smoke  verdict: pass-auto0  (exit 0)
  T07b  not_run  built image holds no answer                  not implemented yet: ...
  T09d  not_run  agent budget adequate for a capable agent    requires approval: needs runs of a paid model agent
  T10b  not_run  instruction and verifier agree               requires approval: ...
  T11b  not_run  scoring function fuzzed                      not implemented yet: ...
  T12   not_run  adversarial cheat trial finds no exploit     requires approval: ...
  T13   not_run  pilot agent trials and transcript triage     requires approval: ...
  T14   not_run  human QA run and time estimate               requires human review: needs a human tester
  T16b  not_run  results independent of order and concurrency not implemented yet: ...
  T17   not_run  generated task regenerates byte-identically  not implemented yet: ...
  counts: not_run 9, pass 27; cached 27
  outstanding by design: not_implemented T07b, T11b, T16b, T17; paid T09d, T10b, T12, T13; human T14
[exit 0, 119 s]
```

The cache did not cover the Docker gates at this point (the validation package was being revised
concurrently), so they ran in full: 3 oracle and 3 nop trials, 7 snapshot trials (4 negative
controls, 2 tamper scripts, 1 without network) and 4 regrades, all at concurrency 2. Every gate
that can run passed; the 9 `not_run` gates are the PAID, HUMAN and not-yet-implemented ones,
which `pass-auto0` lists as outstanding. A static-only run (`cb validate ... --no-docker`)
exits 2 (incomplete), as the policy requires.

## 3. The free experiment

```text
$ cb run configs/experiments/smoke-free.toml --dry-run --concurrency 2 --name cli-smoke-free --run-dir .scratch/cli/runs/full
experiment cli-smoke-free  (spec 3a01887fe27b)
run directory /home/atharv/projects/CascadeBench/.scratch/cli/runs/full
units: 16 total, 0 done, 16 runnable; concurrency 2; free
tasks:
  hello-smoke  f30507c2a1a17d9e  (cascadebench/hello-smoke)
  pf-cpu  c325ab4cf33bd2b4  (cascadebench-profiling/pf-cpu)
  pf-mem  3075594b42558a02  (cascadebench-profiling/pf-mem)
  pf-io  dffcf1b106ad2d6e  (cascadebench-profiling/pf-io)
batches (2):
  cli-smoke-free-b0001: 4 task(s) x 2 condition(s) = 8 trial(s), -n 2
    harbor run -c .../runs/full/jobs/cli-smoke-free-b0001.harbor-config.json --job-name cli-smoke-free-b0001 -o .../runs/full/jobs -n 2 -k 1 -y --quiet
  cli-smoke-free-b0002: 4 task(s) x 2 condition(s) = 8 trial(s), -n 2
    harbor run -c .../runs/full/jobs/cli-smoke-free-b0002.harbor-config.json --job-name cli-smoke-free-b0002 -o .../runs/full/jobs -n 2 -k 1 -y --quiet

dry run: nothing was launched or written (run directory would be /home/atharv/projects/CascadeBench/.scratch/cli/runs/full)
[exit 0, 0 s]

$ ls .scratch/cli/runs
ls: cannot access '.scratch/cli/runs': No such file or directory

$ cb run configs/experiments/smoke-free.toml --concurrency 2 --name cli-smoke-free --run-dir .scratch/cli/runs/full
[19:57:24] batch cli-smoke-free-b0001: 4 task(s) x 2 condition(s), -n 2
[19:58:28] batch cli-smoke-free-b0001 done: {'VALID': 8}
[19:58:28] batch cli-smoke-free-b0002: 4 task(s) x 2 condition(s), -n 2
[19:59:32] batch cli-smoke-free-b0002 done: {'VALID': 8}
[19:59:32] run complete: {'pending': 0, 'running': 0, 'done': 16, 'failed': 0}
  batch cli-smoke-free-b0001: 8 unit(s); VALID 8; completed 8, retried 0
  batch cli-smoke-free-b0002: 8 unit(s); VALID 8; completed 8, retried 0
run directory /home/atharv/projects/CascadeBench/.scratch/cli/runs/full
units: done 16, failed 0, pending 0, running 0
complete: every unit has its accepted result
[exit 0, 129 s]

$ cb status .scratch/cli/runs/full
experiment cli-smoke-free  (spec 3a01887fe27b)
runner: not running (runner.lock is free)
units: 16 total; journal states: done 16, failed 0, pending 0, running 0
accepted trial statuses: VALID 16
batches: 2 closed, 0 open
by condition:
  oracle: done 8, valid 8, mean reward over valid 1.000 (n=8), graded errors 0, final failures 0, suspect rate limit 0
  nop: done 8, valid 8, mean reward over valid 0.000 (n=8), graded errors 0, final failures 0, suspect rate limit 0
damaged trials: none
complete: yes
```

`--name cli-smoke-free` only renames the experiment (and so the Harbor job names) for this
record; the shipped spec is named `smoke-free`. A batch never contains the same task twice, so
K = 2 gives one batch per attempt index.

## 4. Crash and recovery

The same experiment in a fresh run directory; the `cb` process was killed with SIGKILL once two
trials of the first batch had written their results (`.scratch/cli/kill_run.sh`):

```text
$ cb run configs/experiments/smoke-free.toml --concurrency 2 --name cli-smoke-kill --run-dir .scratch/cli/runs/killed &
cb pid 1110286
trial results on disk before the kill: 2
trial directories before the kill: 4
harbor processes before the kill:
1110467 1110286 /home/atharv/projects/CascadeBench/.venv/bin/python .../harbor run -c ...
$ kill -9 1110286   # SIGKILL the cb process (Harbor gets SIGINT through its parent-death signal)
cb exit status: 137
--- compose containers right after the kill:
pf-cpu__tgtuzwv__verifier__trial-main-1 Up Less than a second
pf-cpu__c5p2fku__env-main-1 Up 4 seconds

$ cb status .scratch/cli/runs/killed
runner: not running (runner.lock is free)
units: 16 total; journal states: done 0, failed 0, pending 8, running 8
accepted trial statuses: none
batches: 0 closed, 1 open (cli-smoke-kill-b0001)
last event: batch.launch at 2026-12-06T00:59:58.344784Z
complete: no

$ sleep 15; docker ps -a ... | grep -i "pf-\|hello-smoke"
(no task containers)

$ cb resume .scratch/cli/runs/killed --concurrency 2
[20:00:38] recovering batch cli-smoke-kill-b0001 left open by an earlier invocation
[20:00:38] batch cli-smoke-kill-b0002: 1 task(s) x 1 condition(s), -n 2
[20:01:02] batch cli-smoke-kill-b0002 done: {'VALID': 1}
[20:01:02] batch cli-smoke-kill-b0003: 4 task(s) x 2 condition(s), -n 2
[20:02:08] batch cli-smoke-kill-b0003 done: {'VALID': 8}
[20:02:08] batch cli-smoke-kill-b0004: 2 task(s) x 2 condition(s), -n 2
[20:02:44] batch cli-smoke-kill-b0004 done: {'VALID': 4}
[20:02:44] run complete: {'pending': 0, 'running': 0, 'done': 16, 'failed': 0}
  batch cli-smoke-kill-b0001 (recovered): 8 unit(s); CANCELLED 1, NOT_STARTED 4, VALID 3; completed 3, retried 5
  batch cli-smoke-kill-b0002: 1 unit(s); VALID 1; completed 1, retried 0
  batch cli-smoke-kill-b0003: 8 unit(s); VALID 8; completed 8, retried 0
  batch cli-smoke-kill-b0004: 4 unit(s); VALID 4; completed 4, retried 0
complete: every unit has its accepted result
[exit 0, 126 s]

$ python .scratch/cli/verify_run.py .scratch/cli/runs/killed
journal record types: {'journal': 1, 'plan': 1, 'unit': 16, 'session': 2, 'claim': 29, 'done': 16, 'fail': 5}
units registered: 16
done records per unit: {1: 16}
  fail record: 25718b8af46a INTERRUPTED: CANCELLED CancelledError pf-cpu__C5p2FkU [cli-smoke-kill-b0001]
  fail record: 312d3b2903eb NOT_STARTED: no trial directory [cli-smoke-kill-b0001]
  (3 more NOT_STARTED)
replayed states: {'pending': 0, 'running': 0, 'done': 16, 'failed': 0}
results.jsonl: 16 lines, 16 distinct units, max per unit 1
accepted statuses: {'VALID': 16}
rewards by condition: {'oracle': [1.0 x 8], 'nop': [0.0 x 8]}
trials per job: {'cli-smoke-kill-b0001': 3, 'cli-smoke-kill-b0002': 1, 'cli-smoke-kill-b0003': 8, 'cli-smoke-kill-b0004': 4}
job cli-smoke-kill-b0001: 4 trial dirs; orphaned projects 0
job cli-smoke-kill-b0002: 1 trial dirs; orphaned projects 0
job cli-smoke-kill-b0003: 8 trial dirs; orphaned projects 0
job cli-smoke-kill-b0004: 4 trial dirs; orphaned projects 0
compose projects on the engine derived from this run's trials: []
RESULT: OK

$ cb cleanup --dry-run
Compose projects to remove: 0
stale Harbor temp dirs to remove: 0
not this project's (never touched): 0 Compose project(s)
nothing to remove
[exit 0, 0 s]
```

What happened: Harbor received one SIGINT from the parent-death signal and tore its two in-flight
containers down within seconds; a third trial finished during that teardown (3 VALID), one was
recorded `CancelledError` (an interruption, re-run, not counted as an attempt), and four never
started. Recovery reconciled all of that into the journal, and the remaining units ran in fresh
batches. The one-task batch `b0002` is the runner's batching rule at work: pf-cpu attempt 0
needed only `oracle` again, and rows needing different condition sets do not share a batch.
Every one of the 16 units has exactly one `done` record and one line in `results.jsonl`.

## 5. Analysis

```text
$ cb analyze .scratch/cli/runs/full --pair oracle:nop --out .scratch/cli/e2e/analysis-full.json
experiment cli-smoke-free: 16 result records (complete run)
seed 5928572843198484827 (cascadebench.seeds.derive_seed(int(spec_hash, 16), 'cascadebench.cli.analyze', 'v1'))
invalid-trial policy: none needed; unpaired tasks: error; confidence 0.95

condition        tasks  attempts  mean    interval (method)                records valid flagged missing absent
nop                  4         8  0.000   [0.000, 0.490] (wilson-effective)       8     8       0       0      0
oracle               4         8  1.000   [0.510, 1.000] (wilson-effective)       8     8       0       0      0

oracle - nop: diff 1.000 [1.000, 1.000] over 4 paired task(s); paired t p=n/a, p_adjusted (holm)=n/a; sign-flip p=0.125 (exact)

notes:
  - condition 'nop' has 4 tasks; the interval methods were validated by simulation only from 20 tasks
  - condition 'nop': the task means do not vary (or there is one task); its standard error carries no information about between-task variation
  - condition 'oracle' has 4 tasks; ...
  - condition 'oracle': the task means do not vary (or there is one task); ...
  - 'oracle' vs 'nop': 4 paired tasks; the paired t procedure was validated by simulation only from 20 tasks
  - 'oracle' vs 'nop': every per-task difference is the same; the t interval has zero width and is not informative (see the sign-flip test); cite the Agresti-Min interval [0.1677, 1.0000] (from the first analysed attempt of each task (degenerate fallback, section 2.4)) instead
  - p_adjusted uses 'holm' over the 1 requested pair(s); intervals are not adjusted for multiplicity

wrote /home/atharv/projects/CascadeBench/.scratch/cli/e2e/analysis-full.json
[exit 0, 1 s]
```

The recovered run (`.scratch/cli/runs/killed`) gives the same table (seed 4531437062547460759,
derived from its own spec hash). Oracle 1 and nop 0 with correct counts (4 tasks, 8 attempts and
8 valid records per condition, none flagged, missing or absent). With all task means equal, the
paired t test is undefined and reported as such; the exact sign-flip test over 4 tasks cannot go
below 2/16 = 0.125. These tasks are not benchmark tasks: the numbers check the pipeline only.

## 6. Paid template and refusals

```text
$ cb budget estimate configs/experiments/pilot-template.toml
refused: .../configs/experiments/pilot-template.toml is a TEMPLATE: 16 placeholder(s) are not filled in:
  name: <<FILL: experiment name, e.g. pilot-1; the ledger authorization must use the same name>>
  ...
  conditions[1].cost.assumption: <<FILL: where these numbers come from (pilot data, or the stated assumption)>>
Copy the file, replace every <<...>> value, and validate the copy with `cb run COPY --dry-run`.
[exit 3, 0 s]

$ cb run configs/experiments/pilot-template.toml --dry-run
refused: ... is a TEMPLATE: 16 placeholder(s) are not filled in: ...
[exit 3, 1 s]

$ cb run configs/experiments/pilot-template.toml
refused: ... is a TEMPLATE: 16 placeholder(s) are not filled in: ...
[exit 3, 0 s]
```

Independently of the CLI, `cascadebench.runner.load_spec` rejects the template (its name, task
list and K are not valid values; covered by `tests/cli/test_cli_run.py`).

A filled-in copy (`.scratch/cli/pilot-filled.toml`: hello-smoke, K = 2, Claude Code 2.1.100,
effort high, illustrative per-trial costs) shows the estimate and the gate:

```text
$ cb budget estimate .scratch/cli/pilot-filled.toml
experiment cli-pilot-filled: 1 task(s) x 2 attempt(s) x 2 condition(s)
condition opus: agent claude-code 2.1.100, model anthropic/claude-opus-5-5, effort high; list price 4 / 20 USD per MTok in/out
condition sonnet: agent claude-code 2.1.100, model anthropic/claude-sonnet-5-5, effort high; list price 2 / 10 USD per MTok in/out
  opus: 2 trial(s) x expected 0.8 / upper 2.5 USD = 1.6 / 5 USD  [ASSUMPTION (not measured): illustrative numbers for a refusal demonstration; no pilot exists]
  sonnet: 2 trial(s) x expected 0.4 / upper 1.5 USD = 0.8 / 3 USD  [ASSUMPTION (not measured): illustrative numbers for a refusal demonstration; no pilot exists]
total: expected 2.4 USD, upper 8 USD (ASSUMPTION-BASED, not measured)
the per-trial upper estimate is also the per-trial cap passed to the agent
[exit 0, 0 s]

$ cb run .scratch/cli/pilot-filled.toml --dry-run --run-dir .scratch/cli/runs/paid-refused
units: 4 total, 0 done, 4 runnable; concurrency 4; PAID
  ...
  total upper (to be reserved): 8.0 USD
  budget gate: WOULD REFUSE: no ledger given
dry run: nothing was launched or written
[exit 0, 0 s]

$ cb run .scratch/cli/pilot-filled.toml --run-dir .scratch/cli/runs/paid-refused
refused: experiment 'cli-pilot-filled' has paid condition(s) opus, sonnet: give --ledger PATH. The runner refuses every paid batch unless the budget owner has recorded an authorization for this experiment on that ledger. Nothing was launched.
[exit 3, 0 s]

$ cb run .scratch/cli/pilot-filled.toml --run-dir .scratch/cli/runs/paid-refused --ledger .scratch/cli/e2e/empty-ledger.jsonl < /dev/null
  ...
  budget gate: WOULD REFUSE: no authorization is on record for experiment 'cli-pilot-filled' (recording one requires the user's explicit instruction); available balance is 0 USD (granted 0, spent 0, reserved 0), less than the 8.0 USD requested
refused: budget gate: WOULD REFUSE: ... Nothing was launched or written.
[exit 3, 0 s]

$ cb budget authorize --ledger .scratch/cli/e2e/empty-ledger.jsonl --experiment cli-pilot-filled --limit 10 --approved-by agent --instruction refusal-demo < /dev/null
About to append to .../empty-ledger.jsonl: AUTHORIZATION of experiment 'cli-pilot-filled' up to 10 USD, approved by 'agent'
refused: standard input is not a terminal, so nobody can confirm this interactively. ...
[exit 3, 0 s]
```

Neither `.scratch/cli/runs/paid-refused` nor `.scratch/cli/e2e/empty-ledger.jsonl` was created.
(The concurrency 4 in the paid dry run is `settings.concurrency.trials`; nothing ran.)

## 7. Extra: graceful stop

`.scratch/cli/stop_run.sh`: a third run of the same spec, stopped with `cb stop` once two trials
had results, then resumed:

```text
$ cb stop .scratch/cli/runs/stopped
sent SIGINT to runner pid 1139478
runner exited; continue with: cb resume /home/atharv/projects/CascadeBench/.scratch/cli/runs/stopped
[exit 0]
cb run exit status: 4
--- output of the stopped cb run:
[20:03:33] batch cli-smoke-stop-b0001: 4 task(s) x 2 condition(s), -n 2
[20:03:49] batch cli-smoke-stop-b0001 done: {'VALID': 2, 'CANCELLED': 2, 'NOT_STARTED': 4}
INCOMPLETE (stop requested); continue with: cb resume /home/atharv/projects/CascadeBench/.scratch/cli/runs/stopped
$ cb resume .scratch/cli/runs/stopped --concurrency 2
[20:04:53] batch cli-smoke-stop-b0002 done: {'VALID': 8}
[20:05:45] batch cli-smoke-stop-b0003 done: {'VALID': 6}
complete: every unit has its accepted result
$ python .scratch/cli/verify_run.py .scratch/cli/runs/stopped
done records per unit: {1: 16}
results.jsonl: 16 lines, 16 distinct units, max per unit 1
compose projects on the engine derived from this run's trials: []
RESULT: OK
```

## 8. Afterwards

```text
$ cb cleanup --dry-run
nothing to remove
$ docker ps -a --format "{{.Names}}" | grep -c .
0
```

No container, network, volume or image of these runs was left on the engine. The run directories
stay under `.scratch/cli/runs/` (`full`, `killed`, `stopped`) for inspection and can be deleted.

## 9. Tests

```text
$ pytest tests/cli -q                 # 79 passed, 1 skipped (the Docker test) in about 3 s
$ pytest tests/cli -q -m docker       # 1 passed in 16 s: cb run, status, analyze, resume on hello-smoke
$ ruff check src/cascadebench/cli tests/cli
All checks passed!
```

## 10. Not verified here

* Any paid trial: the paid path was exercised only up to its refusals (by design).
* `cb budget grant` / `authorize` writing to a real ledger: only temporary ledgers in the tests.
* `cb cleanup` actually removing an orphan on the engine: in these runs the runner's own recovery
  sweep left nothing to remove; removal is covered by unit tests with fake Docker data and uses
  `cascadebench.harbor.remove_projects`, which the runner tests exercise on real projects.
* `cb profile sweep` and `cb generate generate` beyond `--help` and the pure commands
  (`families`, `rate-limit`): they are pass-throughs to modules with their own tests.
