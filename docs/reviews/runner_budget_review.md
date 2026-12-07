# Review: experiment runner, Harbor layer and budget package (rev1)

Independent adversarial review, 2026-12-05, of `src/cascadebench/harbor/`,
`src/cascadebench/runner/`, `src/cascadebench/budget/`, `src/cascadebench/checkpoint.py`,
`scripts/with_experiment_env.sh` and `configs/pricing.toml`, against the contracts in
`docs/RUNNER.md`, `docs/harbor/jobs.md` section 10 and `docs/harbor/agents.md` sections 1, 7
and 11.

Method: read the code paths, then try to break each property with a test under
`tests/review/` (`test_review_runner_*.py`, `test_review_budget_*.py`, shared fixtures in
`tests/review/conftest.py`). A finding marked **fixed** has a test that failed before the fix
and passes after it (for fixes made after their test was written, the "before" run used a copy
of `src/` with only that fix reverted, `.scratch/rev1/revert_one.py`). A finding marked
**reported** needs a design decision and has a `pytest.mark.xfail(strict=True)` test that
demonstrates it.

Rules kept: no paid API call; no Harbor run with any agent but `oracle` (one Docker test, job
names `r1-*`, concurrency 1); every paid path was exercised with fake launchers or a fake
`harbor` executable; ledgers were temporary files whose authorizations are test fixtures;
`TMPDIR` for every test run was `.scratch/rev1/tmp`.

Severity: **critical** = money can be spent or left unbooked without authorization, a
credential can leak, or a wrong result can enter the paper; **major** = breaks a stated
invariant on a realistic path, or wastes budget; **minor** = a gap with limited consequence
or an unusual trigger.

## Summary

| Id | Severity | Property | Location | Status | One line |
|---|---|---|---|---|---|
| R1 | critical | 3, 5 | `runner/reconcile.py:141` | fixed | Condition B's trial unattributable when A's kwargs are a subset of B's; its spend released as "never started" |
| R2 | critical | 1, 3, 5 | `runner/reconcile.py:378`, `runner/engine.py:112,1124,1203` | fixed | An unattributed trial released its unit's reservation and the unit was re-run (and paid again) on resume |
| R3 | critical | 1, 5 | `runner/reconcile.py:265-298`, `runner/engine.py:989` | fixed | A runner on another run directory of the same experiment released the first runner's open reservation; the first runner's spend was never booked |
| R4 | major | 1 | `runner/engine.py:1006` | fixed | A gate failure other than `SpendNotAuthorized` left the batch open with its ledger keys (the entry point of R3) |
| R5 | major | 1 | `harbor/launcher.py:322` | reported | `run_job(allow_paid=True)` launches a paid job with no permit, ledger or reservation |
| R6 | major | 1, 5 | `runner/engine.py:862`, `runner/reconcile.py:204`, `runner/spec.py:250` | reported | A paid trial cancelled by the runner's own `batch_timeout_s` is re-run (and paid) up to 10 more times |
| R7 | major | 6 | `harbor/launcher.py:260,418,438` | fixed | Interrupted during Harbor's teardown, `run_job` sent a second SIGINT |
| R8 | minor | 3 | `runner/engine.py:862,875` | reported | A batch that times out before any trial starts is relaunched for ever |
| R9 | minor | 5 | `runner/reconcile.py:368` | reported | When two trials map to one paid unit, the non-chosen trial's cost is never booked |
| R10 | minor | 4 | `runner/engine.py:1233` (`status`) | reported | A half-done block (one condition left without a result) is not reported as unbalanced |
| R11 | minor | 2 | runner (no check); `validation/gates_static.py:696` exists | reported | A task's compose file (or `extra_compose`) can interpolate the experiment key from Harbor's environment |
| R12 | minor | 2 | `harbor/env.py:95,202`, `scripts/with_experiment_env.sh:69` | fixed | `DOCKER_TOKEN`, `DOCKER_PASSWORD`, ... were copied into Harbor's environment |
| R13 | minor | 2 | `harbor/env.py:74`, `scripts/with_experiment_env.sh:57` | fixed | The env file could set `CLAUDE_CODE_USE_BEDROCK` / `AWS_BEARER_TOKEN_BEDROCK` (billing moves to AWS) |
| R14 | minor | 2 | `scripts/with_experiment_env.sh:107-119` | fixed | The shell launcher passed the key as an argument of `env` (`/proc/<pid>/cmdline`, exec audit logs) |
| R15 | minor | 2, 1 | `harbor/launcher.py:353` | fixed | `api_key_name` was not required to come from the env file (`HOME`, `PATH`, `DOCKER_HOST` would be sent as the key) |
| R16 | minor | 5 | `harbor/trials.py:260,561` | fixed | A negative `cost_usd` made the ledger refuse the spend and every later reconciliation die |

## Findings

### R1 (critical, fixed): kwargs-subset conditions were unattributable, and their spend released

`attribute_trials` matched a trial to a condition by agent and model, and among several such
conditions kept those "every one of whose kwargs is recorded with the same value". For two
conditions of one model, A = `{version, max_budget_usd}` and B = A + `{reasoning_effort: high}`
(the typical "default effort vs. high effort" pair, or any kwarg set in one condition only),
B's trial passes the test for A as well, so it had two candidates and was left unattributed.
Reconciliation then treated B's unit as "no trial", recorded `NOT_STARTED` and **released its
reservation as "trial never started"** although the trial had run and recorded its cost; the
run stopped with `RunnerError`, and every `resume()` re-ran B, paid again and released again.
Demonstrated: `test_effort_vs_default_design_runs_and_books_every_dollar` (2 tasks x 2
conditions at 0.5 USD each: the ledger booked 1.0 of 2.0 USD) and
`test_kwargs_superset_condition_is_attributed_to_itself`.
Fix: a condition whose kwargs equal the recorded kwargs exactly wins; the subset rule remains
the fallback, so anything still ambiguous stays unattributed.

### R2 (critical, fixed): an unattributed trial was released and re-run

`docs/RUNNER.md` 4: "A trial that cannot be attributed stops the run (nothing is re-run or paid
twice on a guess)". The run did stop, but reconciliation had already recorded `NOT_STARTED`
for every unit without an attributed trial and released its reservation, and the batch was
closed; the next `resume()` therefore re-ran those units. Any cause of an unattributable trial
(R1, a model string Harbor records differently after an upgrade, a hand-edited lock file)
became unbooked spend plus a second payment.
Demonstrated: `test_unattributed_trial_is_neither_released_nor_rerun`,
`test_unattributed_batch_manifest_is_not_closed`.
Fix: when a batch has unattributed trials, units without an attributed trial are left exactly
as they are (claim kept, reservation open), the batch manifest gets the new open state
`blocked` (with the trial names in `outcome.unattributed`), and every later invocation
reconciles it again and stops. Units with an attributed trial are reconciled normally.
**Follow-up decision needed:** there is no tool to resolve a blocked batch; today a human must
inspect it, settle or release its open reservations with the ledger API, and set the manifest
state to `closed`. `docs/RUNNER.md` (not in this review's write scope) should document the
`blocked` state. Side effect to know: a trial directory killed during Harbor's trial
construction (unreadable `lock.json`, no `config.json`) is unattributable and now blocks the
batch instead of being re-run.

### R3 (critical, fixed): one runner could release another runner's reservation

Ledger unit keys are `<task>/<condition>/a<attempt>#<claim>`; they do not name the run
directory, so two run directories of the same experiment (the only way to share one
authorization) use identical keys. Settlement decided "already done" from `outstanding(key) <= 0`
alone and released *whatever* reservation was open under the key. Sequence demonstrated in
`test_second_runner_cannot_release_the_first_runners_reservation`: runner A reserves
`alpha/opus/a0#1` and launches; runner B on another run directory hits the held key at its gate
(R4 left B's batch open with that key), B is resumed, its recovery "releases" the key, i.e. A's
1.25 USD reservation; A's trial then costs 0.9 USD, A's settlement finds nothing outstanding
and books nothing. Net: 0.9 USD spent, 0 booked, headroom overstated.
Fix: every reservation the runner makes carries a note naming its run directory and batch
(`reservation_owner`, also stored in the batch manifest as `paid.owner`); `_settle` only
settles or releases a key whose latest reservation carries this batch's note. (Manifests
without an owner keep the old behaviour; no paid run has ever happened, so none exist.)

### R4 (major, fixed): a failing gate left the batch open

`_gate` closed the batch as `refused` only for `SpendNotAuthorized`. A corrupt ledger, a key
already held by another runner (`LedgerInvariantError`), a zero estimate from a pilot cost model
(`LedgerEntryError`) or a lock timeout left the manifest in `planned` with its paid keys
recorded, and the next invocation's recovery then tried to settle those keys (R3). Nothing was
launched in any of these cases.
Demonstrated: `test_corrupted_ledger_refuses_the_batch`, `test_zero_estimate_refuses_the_batch_cleanly`
(both fail with the fix reverted: state `planned`).
Fix: any exception from the reservation append closes the batch as `refused` (a failed ledger
append writes nothing) and is re-raised.

### R5 (major, reported): `run_job` trusts a bare `allow_paid=True`

The only thing between a caller and a paid Harbor job is a boolean. `run_job` takes no permit
and checks no ledger, so a script (or a future code path) that passes `allow_paid=True` spends
money with no authorization, reservation or settlement.
Demonstrated: `test_run_job_does_not_launch_a_paid_job_without_a_reservation` (xfail; a fake
`harbor` executable is launched).
Options: make `run_job` take the `SpendPermit` and the `Ledger` and call `require_reservation`
for every paid unit itself (the runner already has both); or make `run_job` private to the
runner and expose a refusing wrapper.

### R6 (major, reported): batch timeouts re-run paid trials up to `max_interruptions` times

A trial cancelled because the runner's own `batch_timeout_s` expired is classified as an
interruption ("not the unit's fault") and re-run up to `retry.max_interruptions` = 10 times,
each time with a new reservation booked at the worst case if no cost was recorded. A paid task
that simply takes longer than the batch timeout is therefore paid 11 times. Demonstrated:
`test_paid_unit_cancelled_by_batch_timeout_is_not_paid_more_than_max_attempts` (xfail; 11 paid
launches, 13.75 USD booked for one unit with a 1.25 USD estimate). The ledger stays correct and
the authorization still bounds the total; the budget is wasted.
Options: count a timeout cancellation against `max_attempts` (or a separate, small limit); or
make `batch_timeout_s` mandatory-larger than the agent timeout times the multiplier.

### R7 (major, fixed): a second SIGINT on interruption during teardown

After the one SIGINT of a requested stop or timeout, `run_job` waits `stop_grace_s` for Harbor's
teardown. If the supervising thread was interrupted during that wait (Ctrl-C with the default
`install_signal_handlers=False`, or any exception), the `except BaseException` branch called
`_stop` again, i.e. sent a second SIGINT, which makes Harbor abandon its teardown and orphan
containers (jobs.md 3.8) and turns in-flight trials into `KILLED` (booked at the worst case).
Demonstrated: `test_interrupt_during_teardown_sends_no_second_sigint` (fake `harbor` recorded
`[SIGINT, SIGINT]`).
Fix: `run_job` remembers that the SIGINT went out; the exception path then only waits and
escalates to SIGKILL (`_stop(..., interrupt=False)`).

### R8 (minor, reported): timeout before any trial starts loops for ever

When `batch_timeout_s` expires before Harbor created any trial directory (image build longer
than the timeout), every unit is `NOT_STARTED` (never counted) and the run loop `continue`s on
the timeout before reaching its "no trial started" check, so it relaunches indefinitely.
Demonstrated: `test_batch_timeout_before_any_trial_does_not_loop` (xfail; the test's guard
stops it after 20 relaunches). No money is spent (reservations are released each time).
Option: apply the no-trial check before the timeout `continue`, or bound consecutive
no-progress batches.

### R9 (minor, reported): a duplicate trial's cost is dropped

If two trials are attributed to one unit (not expected with `-k 1` and Harbor's
`max_retries = 0`), `_choose` keeps one and only that one is settled; the other trial's recorded
cost never reaches the ledger. Demonstrated: `test_cost_of_a_duplicate_trial_is_booked`
(xfail; 0.5 of 1.0 USD booked). Option: record a spend for every duplicate (idempotently by
`source_ref`), worst case when it has no cost.

### R10 (minor, reported): half-done blocks are not reported

A block can end with one condition `DONE` and its partner `FAILED` (retry refused by the
budget, or the run stopped). `results.jsonl` then holds the lone row and `status()` shows only
aggregate counts; nothing names the unbalanced block. Demonstrated:
`test_a_half_done_block_is_reported` (xfail). Option: a `status().unbalanced_blocks` list (and
a line in the run report), so analysis never pairs over an incomplete block silently.

### R11 (minor, reported): tasks can read the experiment key from Harbor's environment

Harbor's Compose process inherits the whole Harbor environment (tasks.md 4.2), which for a paid
batch includes the experiment key. A task compose file (or the spec's `extra_compose`) with
`${CASCADEBENCH_ANTHROPIC_API_KEY}` puts the key into the container configuration, the verifier
and Harbor's TMPDIR. The validation package has the gate ("no host-environment templates",
`validation/gates_static.py:696`), but the runner neither runs it nor requires its report
before a paid batch. Demonstrated: `test_paid_run_refuses_a_task_that_reads_the_key_from_the_host`
(xfail). Severity is minor because the agent's own exec environment already holds the key.
Option: refuse snapshots (or paid batches) whose task env tables or compose files contain host
templates other than Harbor's reserved names, and check `extra_compose` the same way.

### R12 to R16 (minor, fixed)

* **R12** `build_child_env` and the shell launcher copied every `DOCKER_*` variable, including
  `DOCKER_TOKEN`, `DOCKER_PASSWORD`, `DOCKER_HUB_API_KEY`. Credential-like `DOCKER_*` names
  (KEY, SECRET, TOKEN, PASSWORD, PASSPHRASE, CREDENTIAL, AUTH) are no longer copied; the Docker
  CLI reads none of them. Tests: `test_parent_credentials_never_reach_the_child`,
  `test_launcher_script_does_not_copy_docker_credentials`.
* **R13** Harbor's `claude-code` switches to the Bedrock route when `CLAUDE_CODE_USE_BEDROCK` or
  `AWS_BEARER_TOKEN_BEDROCK` is set in its environment (`agents/installed/claude_code.py:274-280`);
  the env file could set either. Both are now forbidden in the env file (Python list and shell
  list, kept identical). Test: `test_env_file_cannot_select_the_bedrock_route`.
* **R14** `with_experiment_env.sh` ended in `exec env -i NAME=value ...`, so the key was an
  argument of the `env` process. It now drops the export flag of every inherited variable and
  function, exports the assignments with the builtin and runs `exec env -u SHLVL COMMAND`; the
  resulting environment is unchanged (the existing equality test passes). Tests:
  `test_launcher_script_keeps_the_key_off_command_lines` (a fake `env` recorded the key before),
  `test_launcher_script_passes_no_exported_shell_functions` (guards the new mechanism; a probe
  showed exported functions would otherwise pass).
* **R15** `api_key_name` was never checked against the env file; with `HOME`, `PATH` or
  `DOCKER_HOST` Harbor would have sent that value as the API key (and scrubbed it from every
  trial file). `run_job` now refuses a paid agent whose `api_key_name` the env file does not
  define. Test: `test_selected_key_must_come_from_the_env_file`.
* **R16** A negative `agent_result.cost_usd` reached `ledger.settle`, which refuses negative
  spends, so reconciliation raised on every invocation and the batch stayed stuck. A negative
  cost is now read as "no cost" and booked at the reservation. Test:
  `test_negative_recorded_cost_is_booked_conservatively`.

## Design notes (no defect demonstrated; for a decision)

* The env file is a deny-list. An allow-list (only the variables named by the spec's
  `api_key_name`s) would close the whole class that R13 is one instance of.
* `budget_kwarg` defaults to `max_budget_usd` for every paid agent. Agents whose options model
  does not know it ignore leftover kwargs, so such a condition would run uncapped without
  `allow_uncapped`. Fine for `claude-code`; check before adding another paid agent.
  (Not verified with a real non-Claude agent.)
* A cancelled trial that recorded a cost (Harbor's LiteLLM estimate) is booked at that cost,
  which excludes the request in flight at cancellation; RUNNER.md 7.2 books the worst case only
  when no cost was recorded.
* The head anchor is written after the ledger entry; a crash in between leaves the newest entry
  outside the anchor's protection (documented in `budget/ledger.py`). Restoring ledger and
  anchor together is undetectable without an external head (`test_restoring_ledger_and_anchor_together_needs_an_external_head`).
* `docs/RUNNER.md` 1.1, 3 and 7.1 should mention: the `blocked` batch state (R2), the
  `DOCKER_*` credential filter (R12), the Bedrock names (R13), and that `api_key_name` must be
  defined in the env file (R15).

## Checked and found sound

Property 1 (authorization): refusal without ledger, authorization, estimate or headroom
(existing `tests/runner/test_runner_budget.py`); corrupted ledger, deleted ledger with its anchor
left, zero estimate, revocation between gate and launch (`require_reservation` stops it and the
reservation is released), every retry batch re-gated (`test_retry_batch_goes_through_the_gate_again`);
`Oracle`, `NOP`, `oracle `, ` nop`, `oracle\t`, `nop:Agent` all classified paid and refused
without model, version and key (`test_near_free_names_are_paid_...`); a free agent with model
and kwargs gets no secrets (`test_free_agent_with_model_and_kwargs_gets_no_secrets`); a paid
`extra_agents` entry makes the job paid (`test_a_paid_extra_agent_makes_the_whole_job_paid`);
floats refused in `CostAssumption`, TOML specs, `GroupEstimate` and gate estimates; zero and
negative estimates refused; reservations are atomic under the ledger lock (existing
multi-process tests in `tests/budget/test_budget_ledger_concurrency.py`).

Property 2 (credentials): Harbor's environment is built from scratch also with the default
`parent_env` (`test_environment_is_not_inherited_by_default`); developer `ANTHROPIC_*`,
`CLAUDE_CODE_*`, `OPENAI_*`, `HARBOR_API_KEY`, `GITHUB_TOKEN`, `HF_TOKEN`, AWS variables do not
pass; env-file parser handles comments, `export`, quotes, CRLF and refuses expansions, inline
comments, `export<TAB>`, bad names (same verdict from the shell launcher); a full paid run through
the real `run_job` with a fake `harbor`: Harbor received only the selected key, and no fragment
of the key (full, last 20/12/8 characters) appears anywhere in the run directory (spec, run and
batch manifests, Harbor config, pid file, Harbor log, journal, events, results) or the ledger
(`test_paid_run_passes_only_the_selected_key_and_writes_it_nowhere`).

Property 3 (exactly once): crash between reconciliation and closing the batch books the spend
once and completes each unit once (`test_crash_between_reconcile_and_close_...`); the retry
limit holds with a crash after every failure (`test_retry_limit_survives_a_crash_...`); a second
invocation on the same run directory gets `RunLockedError` and the lock is released afterwards
(`test_second_invocation_on_the_same_run_directory_is_refused`); journal transitions, torn-line
repair and corruption detection (read; covered by `tests/core`).

Property 4 (balance): `plan_batches` never splits a block at any batch size, and a partially
done row is batched with its own condition set only; `admit_blocks` admits whole blocks under
both policies; a refused paid batch refuses its free conditions too (existing test).

Property 5 (accounting): exact `Decimal` from `result.json` to the ledger and `results.jsonl`;
overrun booked in full and closes the gate; truncation, a line cut in half (not mistaken for a
torn append), an edited amount and a lost anchor are all detected and block reservations
(`tests/review/test_review_budget_ledger.py`); `Usage` never receives Harbor's
cache-inclusive `n_input_tokens` (no double counting in the code); tier `cost_bounds` take the
per-rate min/max, a valid bound; `KILLED` and cost-less trials are booked at the reservation.

Property 6 (process hygiene), real Harbor and Docker, oracle only
(`test_sigkill_of_the_runner_alone_then_immediate_resume`, about 22 s): the runner alone was
SIGKILLed while a trial's containers ran; Harbor got its parent-death SIGINT and wrote a
`CANCELLED` result; the immediate `resume()` waited for the job lock, reconciled, re-ran and
completed with exactly one accepted result; afterwards no Compose project of the run, no job
lock held, Harbor's pid gone, the batch TMPDIR removed, and nothing named after the run or its
trials in `/tmp`.

## Test results

* Review tests: `pytest tests/review/test_review_runner_*.py tests/review/test_review_budget_*.py`
  -> 60 passed, 6 xfailed (R5, R6, R8, R9, R10, R11), 1 Docker test skipped unless `-m docker`;
  with `-m docker`: the Docker test passed.
* `pytest tests/harbor tests/runner tests/budget tests/core -q -n 6 -m "not docker"` -> 1295
  passed (1293 before; the two new parametrised cases come from the two names added to
  `FORBIDDEN_ENV_FILE_NAMES`). The existing Docker tests of those directories were not run:
  they use job names `rt-*`, and this review was limited to `r1-*` jobs.
* `ruff check` and `ruff format --check` on every touched source file and every review test file:
  clean.

## Resolution (fix3, 2026-12-05)

Every finding reported above is resolved with the fail-closed policies the orchestrator chose; the
six strict-xfail tests now pass and their markers are removed. **No assertion of those six tests
was changed.** (R6's test asserts at most `max_attempts` = 3 paid launches; the chosen policy is
stricter, 2 launches with the default of one paid re-run, which the assertion admits; the exact
count is asserted in `tests/runner/test_runner_fix3.py`.) Thresholds are configurable; defaults
and semantics are documented in `docs/RUNNER.md` (2, 4.1, 5.2, 5.4, 6, 7).

| Id | What was done | Tests |
| --- | --- | --- |
| R5 | `run_job` refuses a paid job unless it gets `allow_paid=True` **and** `permit` + `ledger`; the new `budget.require_job_reservation` checks right before launch that the permit's reservation entry is in that ledger (seq, hash, same amounts), reserves exactly one ledger unit per paid trial (`JobSpec.n_paid_trials`), all still open, that its note names the job, and that the authorization still covers it. `allow_paid=True` alone launches nothing. The runner passes its permit and ledger. Free jobs unchanged (profiling and validation callers pass unchanged). | `test_run_job_does_not_launch_a_paid_job_without_a_reservation`; `tests/harbor/test_harbor_launcher.py` (paid-job tests); `tests/budget/test_budget_job_reservation.py` |
| R6 | A paid unit's `CANCELLED`/`KILLED` trial (batch timeout, stop, crash: its agent phase may have started) is a consumed attempt: settled at its recorded cost, else the full reservation, and counted with retried paid `INFRA_ERROR`/`DAMAGED` against `retry.max_paid_reruns` (default 1 re-run). Free units keep `max_interruptions`. `decide(..., paid=)`. | `test_paid_unit_cancelled_by_batch_timeout_is_not_paid_more_than_max_attempts`; `test_paid_trial_cancelled_by_batch_timeout_is_a_consumed_attempt` (0, 1, 2 re-runs), `test_paid_infra_errors_are_limited_by_max_paid_reruns`, `test_decide_counts_paid_failures_against_max_paid_reruns`, `test_free_cancellations_keep_max_interruptions` |
| R8 | A batch in which no trial produced a result (nothing `VALID`, `GRADED_ERROR`, `INFRA_ERROR` or `DAMAGED`) is a no-progress batch; after `limits.max_no_progress_batches` (default 2) consecutive ones the run stops with `NoProgressError` (a `HarborJobAbortedError`), also on the timeout path. | `test_batch_timeout_before_any_trial_does_not_loop`; `test_no_progress_limit_is_configurable`, `test_batches_whose_trials_are_all_cancelled_make_no_progress` |
| R9 | Every non-chosen trial of a paid unit is booked (recorded cost, else the unit's reserved worst case) under its own ledger unit `<key>~duplicate~<trial>`, idempotently by `source_ref`, noted as a duplicate and never the unit's result; listed in the batch manifest (`outcome.extra_spends`). | `test_cost_of_a_duplicate_trial_is_booked`; `test_duplicate_without_a_cost_is_booked_at_the_worst_case_once` |
| R10 | Unbalanced blocks (some conditions with an accepted result, others with a final failure or none) are reported in `status().unbalanced_blocks` with one note each, `RunReport.unbalanced_blocks`, the echo and the event `run.unbalanced`. The new `plan.json` (rewritten with `results.jsonl`) carries planned tasks, conditions, attempts and every unit's state and `in_results`, so analysis can count missing units as absent. `results.jsonl` rows are unchanged. | `test_a_half_done_block_is_reported`; `test_unbalanced_block_in_report_status_and_plan`, `test_plan_lists_units_without_a_result` |
| R11 | `harbor.find_host_interpolation`: `${NAME}` in `task.toml`, `${NAME}`/`$NAME` outside comments in any compose file of a task and in `extra_compose`. Before any batch with a paid condition the runner refuses (manifest `refused`, `PaidBatchRefusedError`, nothing reserved); free runs only warn (`task.host_interpolation`). `run_job` refuses such paid jobs too. Exempt (as in validation gate T08b): Harbor's own Compose variables (now forbidden in env files, so they never carry a secret) and, in a task's compose files, its `[environment.env]` keys. | `test_paid_run_refuses_a_task_that_reads_the_key_from_the_host`; `tests/harbor/test_harbor_hostenv.py`; `test_paid_batch_on_a_leaky_task_is_refused_before_the_gate`, `test_free_run_on_a_leaky_task_warns_and_runs` |

Design notes and follow-ups above, also resolved:

* **Env file allow-list.** Only each paid condition's `api_key_name` plus the spec's `env_allow`
  names reach Harbor (`JobSpec.env_allow`, `build_child_env(env_allow=...)`, default none); other
  variables are ignored with a warning naming them (`env.ignored`). The shell launcher has
  `--allow NAME`. The Bedrock and Vertex/Google names (AWS credentials and regions,
  `CLAUDE_CODE_USE_VERTEX`, `GOOGLE_*`, `VERTEXAI_*`, ...) and Harbor's Compose variables were
  added to `FORBIDDEN_ENV_FILE_NAMES` (shell list kept identical). A paid batch whose env file
  lacks the `api_key_name` is now refused before the gate. Tests: `test_env_file_is_an_allow_list`,
  `test_launcher_script_builds_the_same_environment[...]`,
  `test_only_allow_listed_env_file_variables_reach_harbor`.
* **Blocked batches** (R2 follow-up): `status()` lists `blocked_batches` and
  `unattributed_trials` with their evidence and candidate units; `resolve_blocked(run_dir,
  decisions, decided_by=..., ledger=...)` applies explicit human decisions (attribute to a unit,
  or discard with the cost booked under `<job>~discarded~<trial>`) and refuses anything not
  explicitly decided. Only a human makes these decisions. Tests: `test_status_shows_...`,
  `test_resolve_blocked_*`.
* **Halting rule** wired in: before each paid batch, stop when booked spend of the run's finished
  paid trials > `limits.halt_factor` (default 2) x their expected cost, once
  `limits.halt_min_completed` (default 3) have finished. `[limits]` is outside `spec_hash` and
  changeable through `run()`. Tests: `test_halting_rule_*`.
* `spec_hash` is unchanged for specs without the new fields (`test_spec_hash_is_unchanged_...`).
* At the orchestrator's request (for the CLI): `runner.lock` records its owner (pid, process start
  time, session, purpose; `lock_owner(run_dir)`), and `request_stop(run_dir)` writes
  `stop.request`, which the runner polls and treats exactly like `stop_event`. Tests:
  `test_lock_records_its_owner_and_request_stop_stops_gracefully`,
  `test_a_stale_stop_request_does_not_stop_a_later_run`, `test_lock_owner_ignores_...`.

Test changes outside the six markers: `test_env_file_variables_are_added_and_nothing_else` now
passes `env_allow` (the default passes nothing); the shell-equality test is parametrized over
`--allow` sets; `test_launcher_script_keeps_the_key_off_command_lines` passes `--allow` so the key
is still exported and the check stays meaningful; the Docker tests take the job prefix and
scratch locations from `CASCADEBENCH_TEST_JOB_PREFIX`, `CASCADEBENCH_TEST_SCRATCH` and
`CASCADEBENCH_TEST_TMPDIR` (defaults unchanged).

Results: `pytest tests/harbor tests/runner tests/budget tests/core
tests/review/test_review_runner_*.py tests/review/test_review_budget_*.py -q -n 6 -m "not docker"`
-> 1450 passed, no xfail. Docker tests of `tests/runner` and `tests/review` (oracle/nop only, job
prefix `f3-`, concurrency 2 and 1, run directories and TMPDIR under `.scratch/fix3/`) -> 4 passed;
no container, Compose project, network or image of theirs left. `tests/profiling` -> 158 passed;
`tests/validation -k harbor` -> 3 passed; `tests/cli` -> 79 passed. `ruff check` and `ruff format
--check` clean on every touched file.
