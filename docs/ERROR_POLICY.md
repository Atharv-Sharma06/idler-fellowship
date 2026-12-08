# The errored-trial policy

Implements `docs/RESEARCH_SPECIFICATION.md` section 7:

> Separate infrastructure failures from genuine model failures. Infrastructure failures, provider
> outages, rate limits, and unrelated container failures must be recorded separately and retried
> under a predefined, bounded retry policy. A genuine agent failure under otherwise valid
> experimental conditions must count as a failed trial. Agent-caused timeouts within the predefined
> execution budget count as failures. Unresolved infrastructure failures must be reported
> explicitly, including their effect on sample size and sensitivity analyses. Never silently
> discard trials.

Code: `src/cascadebench/harbor/outcomes.py` (the table), `harbor/trials.py` (reading a trial),
`runner/reconcile.py` (retry, backoff, results), `runner/spec.py` (`RetryPolicy`),
`cli/sensitivity.py` (the report). Tests: `tests/harbor/test_harbor_outcomes.py` (one test per row of
the table, every named exception, this document), `tests/runner/test_runner_infra_policy.py` (every
class through the control loop), `tests/runner/test_runner_artifact_collection.py` and
`tests/runner/test_runner_artifacts_docker.py` (the agent's own damage to its artifacts, section 7),
`tests/cli/test_cli_sensitivity.py`.

## 1. The five classes

Every way a trial can end is exactly one of:

| Class | Meaning | What happens |
| --- | --- | --- |
| `agent` | A genuine outcome of the agent under valid conditions. | The verifier's reward stands. A failure is a failed trial. Never retried (re-running a graded failure would bias the estimate). |
| `infra` | The trial says nothing about the agent: the container, the verifier, the model server or the provider failed. | Retried under the experiment's **bounded** retry policy (section 3), recorded separately (`infra_failures`), reported. A unit that runs out of attempts is `unresolved-infra`: it stays in `results.jsonl`, is counted in the infrastructure failure rate, and is analysed under both policies (section 5). |
| `budget` | A spending bound stopped the trial: the gateway refused a request, or the provider has no credit. | **Never retried and never an agent failure.** The run stops with the refusal code; the unit stays pending (no row, not counted as failed) for a later, authorized run. |
| `human` | The error cannot be classified safely (an unrecognised error while the agent's artifacts were collected, section 7): it is not known whether the agent's files or the machine caused it. | **Never retried, never excluded, never counted.** The run stops with a message; the unit stays pending until a person adds a row for that error to the table or fixes the task. Fail closed means "stop and ask", never "exclude". |
| `cancelled` | Somebody stopped or killed it (`cb stop`, Ctrl-C, the batch timeout, SIGKILL). | Not the unit's fault: re-run, up to `retry.max_interruptions` for free units. A paid unit's interruption is a paid failure (`max_paid_reruns`). |

Harbor's own table (`harbor/models/trial/error_policy.py`) is **not** what decides: it names a few
dozen exceptions and treats every other one as a valid, graded result. Here an exception type that is
not in the table is infrastructure, because a re-run costs time and a wrongly accepted crash biases
the result. One exception to that: an exception recorded *after* the verifier finished, with a valid
reward (teardown noise), leaves the reward standing (`agent.late_exception`).

## 2. The table

Generated from `OUTCOME_TABLE` (`cascadebench.harbor.outcomes.outcome_table_markdown()`); a test
checks that this document contains exactly that table, every named exception and every refusal code.

| Row | Class | Trial status | Detected by | Retry | Wait | What lands here | Why this class |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `agent.verified` | agent | `VALID` | no exception, and the verifier wrote a valid reward | - | no | a correct or wrong answer; malformed JSON from the model (Terminus-2 hands the parse error back and goes on); a step limit (`max_turns`) reached; the agent broke or deleted workspace files (the verifier then scores 0) | The verifier ran on whatever the agent left, so the reward is the genuine result. Everything the agent can do wrong ends here, with a reward of 0 or less than 1. |
| `agent.timeout` | agent | `GRADED_ERROR` | `AgentTimeoutError` with a valid verifier reward (`AgentTimeoutError`) | - | no | the agent used its whole wall-clock allowance (`[agent] timeout_sec`) | Spec section 7: an agent-caused timeout inside the predefined budget is a failed trial. Harbor grades the workspace as it was left. A slow model server can cause a timeout too; `suspect_outage` flags timeouts whose logs show connection trouble. |
| `agent.exit_code` | agent | `GRADED_ERROR` | `NonZeroAgentExitCodeError` with a valid verifier reward (`NonZeroAgentExitCodeError`) | - | no | an in-container agent process exited non-zero (crash of the agent itself) | The agent ran in the container and ended badly; the verifier graded what it left. (Terminus-2 runs on the host and does not produce this.) |
| `agent.context_overflow` | agent | `GRADED_ERROR` | one of these exceptions, with a valid verifier reward (`ContextWindowExceededError`, `ContextLengthExceededError`, `OutputLengthExceededError`, `OutputTokenExceededError`) | - | no | the conversation outgrew the model's context although summarisation was on, or the model's reply never ended within `max_tokens` | A consequence of what the agent did (long histories, endless output). The context bound of a local model is checked before the run (`max_input_tokens` plus `max_output_tokens` within the configured context), so an overflow is not a configuration error. |
| `agent.refusal` | agent | `GRADED_ERROR` | one of these exceptions, with a valid verifier reward (`AgentSafetyRefusalError`, `ContentPolicyViolationError`) | - | no | the model refused to continue | The model's own behaviour on the task: a genuine failure to do it. |
| `agent.late_exception` | agent | `GRADED_ERROR` | any other exception that was recorded after the verifier had finished, with a valid verifier reward | - | no | a failure while copying logs or tearing the container down, after grading | The reward was produced by a verifier that completed; what went wrong afterwards cannot change it. Re-running would only add a second trial of the same unit. |
| `agent.trial_cap` | agent | `TRIAL_CAP_EXCEEDED` | the gateway's final refusal for the trial's session key is the per-trial cost cap (session_cap_exceeded): in the exception message, in the gateway's log, or in its per-session record (`sessions_refused_for_cap`); believed only if the gateway's own records for that key do not contradict it, and never when any other final refusal of the same trial is on record | - | no | the trial's requests together reached its per-trial cost cap | The trial used its whole allowance: an agent-caused budget overrun, treated like a timeout. Harbor reports no verifier reward for it (the agent died on a refused request), so the runner records reward 0 for it, flags it (`trial_cap_exceeded`) and counts it as a failure in the primary analysis. |
| `agent.artifact_collection` | agent | `ARTIFACT_COLLECTION_FAILED` | no verifier reward, and an exception raised while the host packed its copy of the artifacts for the verifier (the traceback has `artifact_handler.py` and `copy_via_tar`) that is `[Errno 13]` (a file or directory left unreadable) or `[Errno 36]` (a path too long for the host) **on a path inside this trial's own `artifacts/` directory** | - | no | `chmod 000` on a file or directory of the declared artifact; a directory chain whose host path passes PATH_MAX | The agent left a tree that Docker copied but the host cannot read back, so Harbor never started the verifier. That is damage done by the agent to its own output, not a fault of the machine: a re-run would do the same, and excluding the trial would let the agent's own damage take it out of the denominator. The runner records **reward 0**, flags it (`artifact_collection_failed`), never retries it and counts it as a failed trial in the primary analysis. |
| `infra.environment` | infra | `INFRA_ERROR` | one of these exceptions (`EnvironmentStartTimeoutError`, `SandboxBuildFailedError`, `AgentSetupTimeoutError`, `HealthcheckError`, `SandboxLikelyOutOfMemoryError`, `MemoryLimitExceededError`, `SSHAccessError`, `GKEExecStreamClosedError`, `GKEPodNotFoundError`, `RuntimeRequestError`, `AddTestsDirError`, `DownloadVerifierDirError`) | bounded | no | environment build or start timeout, failed health check, agent setup timeout | The task container never became usable: nothing the agent did. |
| `infra.docker` | infra | `INFRA_ERROR` | `RuntimeError` whose message says a Docker (compose) command failed (`RuntimeError`) | bounded | no | `docker compose build` failed, no space left, a network could not be created | The container engine failed; the agent may not even have started. |
| `infra.artifact_host` | infra | `INFRA_ERROR` | the same place (the host packing its copy of the artifacts) with an `[Errno N]` that is the host's: no space or quota left (28, 122), an I/O error (5), a read-only file system (30), out of memory or file descriptors (12, 23, 24), a missing device (6, 19); a Docker failure while the artifacts are uploaded is `infra.docker` | bounded | no | the host disk is full while the copy of the artifacts is written | The host failed, not the agent's files: nothing the agent left in the artifact tree explains it (a workspace that is merely large has already been copied by Docker; this is the host running out of room to hold it). Retried within the bounded policy; a unit that stays unresolved is reported with its type. |
| `infra.verifier` | infra | `INFRA_ERROR` | one of these exceptions, or an exception that Harbor grades but with no valid reward, or no exception and no valid reward (`RewardFileNotFoundError`, `RewardFileEmptyError`, `VerifierOutputParseError`, `VerifierTimeoutError`) | bounded | no | the verifier crashed or timed out, wrote no reward file or an unparsable one | The verifiers are written to always write a reward (a broken workspace scores 0), so a missing reward means the verifier itself did not complete. A workspace broken so badly that it crashes the verifier cannot be told apart from that, which is why the sensitivity analysis counts unresolved infrastructure failures as failures. |
| `infra.rate_limit` | infra | `INFRA_ERROR` | `RateLimitError` / `ApiRateLimitError` (also the gateway's transient 429) (`RateLimitError`, `ApiRateLimitError`) | bounded | yes | the provider answered 429; the gateway paused a request (rate cap, budget held) | Throttling says nothing about the agent. Terminus-2 gives up after about 24 s of it, so the unit is retried after a wait. |
| `infra.provider_outage` | infra | `INFRA_ERROR` | one of these exceptions (host-side route: the model call itself failed) (`InternalServerError`, `ServiceUnavailableError`, `APIConnectionError`, `ApiConnectionError`, `ApiConnectionClosedError`, `ApiResponseStalledError`, `ApiInternalServerError`, `ApiOverloadedError`, `ApiError`, `APIError`, `UnknownApiError`, `NetworkConnectionError`, `Timeout`) | bounded | yes | provider 5xx or overload; connection refused, reset or timed out (a local relay or model server that died, a provider outage) | The model could not be reached or failed: not a statement about the agent. |
| `infra.bad_request` | infra | `INFRA_ERROR` | one of these exceptions (a context-length complaint is mapped to `ContextLengthExceededError` by Harbor before it gets here) (`BadRequestError`, `UnprocessableEntityError`, `UnsupportedParamsError`, `UnsupportedModelParametersError`, `APIResponseValidationError`) | no (unresolved at once) | no | the server or provider rejected the request as malformed or unsupported | A harness or configuration fault: the same configuration would be rejected again, so the unit is reported as unresolved at once instead of being retried. |
| `infra.credentials` | infra | `INFRA_ERROR` | one of these exceptions that is not a recognised gateway refusal (see `budget.gateway_refused`) (`AuthenticationError`, `PermissionDeniedError`, `AgentAuthenticationError`) | no (unresolved at once) | no | a rejected key or token, a missing permission | A person has to fix the credential; a retry cannot. (On the gateway route the same exception is a refusal by the gateway and is a budget stop; the gateway log or the message tells the two apart.) |
| `infra.model_not_found` | infra | `INFRA_ERROR` | one of these exceptions (`NotFoundError`, `ModelNotFoundError`, `ApiProviderResourceNotFoundError`) | no (unresolved at once) | no | the model alias is not served any more (a local model was removed) | The configured model does not exist where the endpoint is: a configuration fault. |
| `infra.damaged_result` | infra | `DAMAGED` | `result.json` exists but cannot be parsed or is not a trial result | bounded | no | Harbor was killed while writing the file (its writes are not atomic) | The record of the trial is unusable; the trial's outcome is unknown. |
| `infra.unexpected` | infra | `INFRA_ERROR` | any exception type that is not in this table (and was not recorded after a completed verifier) | bounded | no | a bug in Harbor or the harness, an unforeseen error of a library | Unknown means not known to be the agent's doing. Treating it as a genuine failure would bias the result against the agent; treating it as infrastructure costs a bounded re-run, and the unresolved ones are reported with their type. |
| `budget.gateway_refused` | budget | `BUDGET_STOP` | the exception message carries the gateway's refusal text (`cascadebench-gateway refused this request [code]`), or the gateway's request log shows a final refusal for the trial's session key, and the code is not the per-trial cap; a refusal without a code, or with a code this table does not know, is read the same way (fail closed) | never; stops the run | no | ceiling or authorization exhausted, ledger problem, gateway halted, unknown model, missing `max_tokens`, request too costly | The gateway said no, and says it to every request: nothing the agent did, nothing a retry fixes. Never retried and never an agent failure: the run stops with the refusal code, the unit stays pending for a later, authorized run. (Every final refusal reaches Harbor as an `AuthenticationError`; the gateway, not the exception name, is asked.) |
| `budget.provider_account` | budget | `BUDGET_STOP` | the gateway's request log shows `provider_account_error` for the trial's session key; the trial's own exception is the provider's `AuthenticationError` or `BadRequestError`, not a gateway refusal text | never; stops the run | no | the provider rejected the gateway's key (revoked, no permission), the Console spend limit of the workspace was reached, or the prepaid balance is empty | The owner's own backstop (or a broken credential) stopped the money: every later request would fail the same way, the gateway halts, and a person must act. A stop, not a result and never an agent failure. |
| `budget.provider_credit` | budget | `BUDGET_STOP` | `ApiUsageLimitError` (the provider reports the account's credit is used up) (`ApiUsageLimitError`) | never; stops the run | no | "Your credit balance is too low" | The account cannot pay for more requests: every later paid trial would fail the same way. A stop, not a result. |
| `human.artifact_unclassified` | human | `NEEDS_HUMAN` | no verifier reward, the traceback shows the collection of the artifacts (`artifact_handler.py`), and the error is none of the rows above: an OS error with an `[Errno N]` that is neither the agent's nor the host's, an `[Errno 13]` or `[Errno 36]` on a path outside this trial's `artifacts/` directory, an OS error without an errno, or an exception type this table does not know | never; stops the run | no | `FileNotFoundError` or `IsADirectoryError` while packing, a `tarfile.TarError`, a bug in the collection code | It cannot be told whether the agent's files or the machine caused it, and both wrong answers hurt: excluding it lets damage by the agent leave the denominator, counting it blames the agent for a machine fault. So nothing is retried, excluded or counted: the run stops, the unit stays pending, and a person decides (add a row for this error to the table, or fix the task) before `cb resume`. |
| `cancelled.signal` | cancelled | `CANCELLED` | `CancelledError` (`CancelledError`) | interruption limit | no | `cb stop` or Ctrl-C (one SIGINT), the batch timeout, the runner was killed | Somebody stopped the trial; it says nothing about the agent. Re-run, bounded. |
| `cancelled.killed` | cancelled | `KILLED` | a trial directory without `result.json` | interruption limit | no | SIGKILL of Harbor, a power cut, a trial whose construction failed | The trial never finished writing anything: an interruption. |

"Retry: bounded" means the unit is re-run while it has fewer than `retry.max_attempts` attempts that
ended this way (and, for a paid unit, within `retry.max_paid_reruns`). "Wait: yes" means the retry
first waits for the backoff (section 3). Which exception *names* each row holds is in the "Detected
by" column; a name that is not in any row is `infra.unexpected`.

### How the trial's phase is told apart

* **Agent failure with a reward:** Harbor still ran the verifier (the agent timed out, exited, ran
  out of context or refused) and the reward is valid. Terminus-2 hands malformed JSON from the model
  back to the model and carries on; a step limit just ends the loop; an agent that deletes or breaks
  workspace files gets a verifier reward of 0 (the verifiers always write a reward). All of these have
  no exception at all, or one of the graded names, and end as `agent.*`.
* **No reward when there should be one:** an agent-class exception without a valid reward, or no
  exception and no reward, means the verifier did not complete: `infra.verifier`.
* **Host-side models:** a local model server that dies shows up as `APIConnectionError`
  (`infra.provider_outage`), a rate limit as `RateLimitError` (`infra.rate_limit`), a context overflow
  as Harbor's `ContextLengthExceededError` (`agent.context_overflow`: the bound
  `max_input_tokens + max_output_tokens <= configured context` is checked before the run, so an
  overflow is the agent's doing).

## 3. The retry policy (part of the experiment spec)

The policy is a section of the spec, so it is frozen in `spec.json`, part of `spec_hash`, and can be
preregistered. Defaults (the values of `RetryPolicy()`):

```toml
[retry]
max_attempts = 3                       # attempts per unit that may end in an infrastructure failure
statuses = ["INFRA_ERROR", "DAMAGED"]  # which trial statuses are retried at all
# exception_types = ["RateLimitError"] # optional: retry only these INFRA_ERROR exception types
max_interruptions = 10                 # free units: re-runs after CANCELLED / KILLED
max_paid_reruns = 1                    # paid units: re-runs after any paid failure
backoff = "exponential"                # "constant" or "exponential"
backoff_initial_s = 30                 # wait before the first retry
backoff_factor = 2                     # exponential only: 30 s, 60 s, 120 s ...
backoff_max_s = 300                    # no single wait is longer than this
```

* **Bounded.** `max_attempts` is at most 20 (a validation error above that); every wait is at most
  `backoff_max_s` (at most 3,600 s). Nothing in the policy is unbounded. With the defaults one unit
  costs at most 3 attempts and 90 s of waiting (30 s + 60 s).
* **Which retries wait.** Only outage-class failures (`infra.rate_limit`, `infra.provider_outage`: the
  cause is load or an outage elsewhere, and an immediate repeat would meet it again). A Docker, build
  or verifier failure is retried at once (a fresh container is the remedy, not time). A failure that a
  retry cannot fix (`infra.bad_request`, `infra.credentials`, `infra.model_not_found`: a harness or
  configuration fault) is **not retried**: the unit is reported as unresolved at once.
* **How the wait is kept.** The runner writes `until=<UTC time>` into the journal record of the failed
  attempt, so the wait survives a crash, a stop and `cb resume`; the other units run meanwhile, and
  when only waiting units are left the runner sleeps (a stop request wakes it).
* **Paid units** keep their extra rule: a retry is a new reservation and counts against
  `max_paid_reruns` (default 1: one re-run in total), so a paid unit is never run more than twice by
  the retry policy. Harbor's own trial retries stay off (`max_retries = 0`).
* **A systemic outage is not a retry storm.** After `limits.max_infra_batches` (default 3) consecutive
  batches in which every trial that produced a result ended in an infrastructure failure, the run
  stops (resumable) instead of filling the results with unresolved units. A local model server that
  stops answering between batches stops the run too ("run only if the relay answers"), without
  touching the units.

## 4. What `results.jsonl` records

Besides the existing columns (`docs/RUNNER.md` section 6):

| Field | Meaning |
| --- | --- |
| `status` | `VALID`, `GRADED_ERROR`, `TRIAL_CAP_EXCEEDED`, `ARTIFACT_COLLECTION_FAILED`, **`unresolved-infra`** (the unit ran out of infrastructure attempts or hit a failure a retry cannot fix), `CANCELLED`, `KILLED` (an interruption limit was reached) |
| `trial_status` | the status of the trial itself (`INFRA_ERROR`, `DAMAGED`, ...) |
| `outcome_class`, `outcome_key` | the class and the row of the table that decided it |
| `final_failure` | the policy stopped retrying a failure |
| `infra_failures`, `trial_attempts` | how many of the unit's attempts ended in an infrastructure failure (retried or not), and how many trials were launched |
| `suspect_outage` | a graded timeout whose logs show connection trouble (counted as an agent failure, flagged for the reader) |
| `trial_cap_exceeded`, `reward_source` | a trial that reached the gateway's per-trial cost cap: reward 0, `reward_source = "runner"` |
| `artifact_collection_failed`, `artifact_collection_error` | a trial whose own artifact tree the host could not read (section 7): reward 0, `reward_source = "runner"`, `valid = true` (a failed trial in the denominator), the errno and path that decided it |

A unit that is `unresolved-infra` has `valid = false` and `reward = null`; it is never dropped. A
budget stop produces **no row** (the unit is not done): it is pending, with `BUDGET:` in its journal
record and the refusal code in the batch manifest and the event `run.budget_stop`. So does a stop for a
person (`HUMAN:` in the journal, the errno and path in the batch manifest, the event `run.human_stop`).

## 5. Reporting: rates, sample size, sensitivity

`cb analyze` prints and writes (`analysis.json`):

* **Per condition**, the unresolved units, the **unresolved rate** (unresolved units over planned
  units) and the **attempt failure rate** (attempts that ended in an infrastructure failure, retried or
  not, over the trial attempts launched): the "infrastructure failure rate" of the specification, with
  both definitions stated. Reasons are listed by table row.
* **The sensitivity report**, automatically whenever a unit is unresolved (or with `--sensitivity`): the
  primary analysis (`exclude`: the unresolved trials are left out, so each condition's sample shrinks
  by exactly its unresolved count, which is printed with the number of trials analysed) beside the
  sensitivity analysis (`count_as_zero`: they count as failures), the same data and seed, with the
  effect on every condition's mean and every paired difference. If the two disagree on a conclusion,
  the conclusion is not robust to the infrastructure failures.
* Agent-caused timeouts and non-zero exits are **not** infrastructure failures: they are graded
  results and count as failed trials in both analyses.

## 6. The gateway: budget stops and the per-trial cap

Every final refusal of the spend-bounding gateway reaches Harbor as HTTP 401, which LiteLLM raises as
`AuthenticationError`, which a real credential problem also produces; the gateway's own refusal text
carries a machine-readable code (`cascadebench-gateway refused this request [code]: ...`, also the
response header `x-cascadebench-refusal` and the `refusal` field of its request log). The provider's
own account errors reach the trial as the *provider's* error, with no refusal text at all. So the
runner does not go by the exception name alone: it reads the message **and asks the gateway**.

1. **Attribution by session key.** The trial's `agent/trajectory.json` holds its session id (Harbor
   0.28.0: `<trial name>__agent`, unique per trial; the condition may not set `session_id`, and sets
   `session_id_headers = ["X-Session-ID"]`). The gateway charges `<id>`, `<id>-cont-<n>` and
   `<id>-summarization-<n>-<kind>` to one **session key** (`<id>`), logged as `session_key`. The runner
   attributes request-log lines and per-session records (`sessions` of the status document, docs/GATEWAY.md
   10.1) to a trial by `session_key`, never by `client_session`: a trial's summarisation calls carry
   other client sessions. Two trials of one batch with the same key cannot be told apart and get no
   attribution (event `gateway.session_collision`); a task whose name contains `-cont-` or
   `-summarization-` is refused on this route because the gateway would merge its trials' ids. A trial
   that made model calls (tokens recorded) and is **not in the log under its key** makes the run
   stop after its batch (`gateway attribution stop`): its cost and cap cannot be told apart, and the
   next batch would spend without a per-trial bound.
2. **What stops the run (`budget.gateway_refused`, `budget.provider_account`).** Any final refusal
   except the per-trial cap, whether the message says so or the log does, makes the trial a *budget
   stop*: never retried, never an agent failure, the run stops with a message naming the code, the
   unit stays pending. **Fail closed:** a refusal whose message carries no readable code, or a code
   this table does not know (a newer gateway), stops the run too; nothing but the per-trial cap is
   ever scored as the agent's failure. A refusal in the log wins over a cap refusal of the same trial.
   The log-only code `provider_account_error` (the provider rejected the gateway's key, or said the
   workspace's spend limit is reached or the balance is empty; the trial's own exception is then the
   provider's `AuthenticationError` or `BadRequestError`) is a budget stop (`budget.provider_account`)
   found only through the log, and the gateway halts at once.
3. **The one exception: the per-trial cost cap** (`per_session_cap_usd` of the gateway, refusal code
   `session_cap_exceeded`): the trial used up its own allowance, an agent-caused overrun, so it is
   `agent.trial_cap` (status `TRIAL_CAP_EXCEEDED`): the runner records **reward 0** (Harbor reports no
   verifier reward for it), counts it as a failure in the primary analysis, never retries it, carries
   on with the other trials, and flags it (`trial_cap_exceeded`, a column of the diagnostics table) so
   it is reported apart. A trial whose exception says "cap" is believed only if the gateway's own
   records agree: a log line or the per-session record (`sessions_refused_for_cap`) for *its* key; when
   those exist and do not show it, the refusal may have been charged to another session and the trial
   is a budget stop instead.
4. An `AuthenticationError` with no refusal in the message or the log is a rejected credential
   (`infra.credentials`): infrastructure, not retried, reported as unresolved.
5. A transient pause of the gateway (rate cap, budget held by requests in flight, ledger busy) is HTTP
   429 (`cascadebench-gateway paused this request [code]`), a `RateLimitError`: `infra.rate_limit`,
   retried after the backoff.
6. The cost of a gateway trial is what the gateway booked for its session key (`cost_source =
   "gateway_log"`; LiteLLM's own estimate is kept as `harbor_cost_usd`); the ledger's own total for
   the session (`gateway_ledger_spent_usd`) and the cap (`gateway_cap_usd`) are recorded beside it. A
   trial that spent tokens but has no line in the log is `gateway_attributed = false` (and stops
   the run, item 1).

**Before every batch** the runner reads the gateway's status document (`cascadebench.gateway.status.
collect_status`, schema version 1, docs/GATEWAY.md 10.1): the single readiness check. It starts the
batch only when `ready`, never when `halted`, and **refuses any other schema version, a missing key or
a value of the wrong type**. It also requires a `per_session_cap_usd`, a gateway of this experiment and
ledger on the condition's port, and room under the ceiling for the batch's upper estimate.

Final refusal codes that stop the run, from `docs/GATEWAY.md` and the gateway's code:
`ceiling_exhausted`, `authorization_exhausted`, `grant_exhausted`, `no_authorization`,
`authorization_revoked`, `request_limit`, `request_too_costly`, `halted`, `shutting_down`,
`ledger_unverifiable`, `ledger_unavailable`, `internal_error`, `stale_prices`, the log-only
`provider_account_error`; any other final refusal (`bad_request`, `model_not_allowed`, `bad_token`,
`missing_max_tokens`, ...) is a harness configuration fault that the gateway repeats for every
request, so it stops the run as well, and so does a refusal with a code nobody knows. The per-trial
cap is `session_cap_exceeded`. (`tests/harbor/test_harbor_outcomes.py` reads every code from the
gateway package's source and checks that the text the gateway builds for it lands on a stop, or on
the cap.)

## 7. The artifacts the agent leaves (review finding H1)

A task declares the files its verifier needs as `artifacts` (`task.toml`, for example `/app/workspace`).
After the agent phase Harbor 0.28.0 copies them out of the agent's container to the trial's
`artifacts/` directory **on the host** and then packs that copy (`tarfile`, in `copy_via_tar`) to hand
it to the separate verifier container. Docker copies anything; reading the copy back on the host is
what can fail, and when it does the verifier never starts, so the trial has **no reward** and an
exception. Whether that is the agent's doing or the machine's decides the class.

**Reproduced with the oracle agent** (free; scratch tasks whose reference solution leaves the damage,
`tests/runner/test_runner_artifacts_docker.py`; Harbor 0.28.0, this workstation):

| What the agent leaves in the declared artifact directory | What Harbor records (`exception_info`) | Row |
| --- | --- | --- |
| a file with mode 000 | `PermissionError`, `[Errno 13] Permission denied: '<job>/<trial>/artifacts/app/ws/secret.txt'`; traceback `single_step._run_verifier` -> `trial._run_separate_verifier` -> `artifact_handler.upload_artifacts` -> `tar_transfer.copy_via_tar` -> `tarfile.add` | `agent.artifact_collection` |
| a directory with mode 000 | the same on `.../artifacts/app/ws/locked` | `agent.artifact_collection` |
| 120 nested directories of 40 characters (a path far beyond PATH_MAX once prefixed with the host path) | `OSError`, `[Errno 36] File name too long: '<job>/<trial>/artifacts/app/ws/dddd.../dddd...'`, the same frames | `agent.artifact_collection` |
| a symbolic link to itself, a dangling link, a named pipe | no error: the verifier ran and graded the tree | `agent.verified` |
| (not run; inferred) a file of gigabytes | if the host disk filled while it wrote its copy it would raise `OSError [Errno 28]` | `infra.artifact_host` |

The three failing trials were `infra.unexpected` before this row existed: retried up to three times,
then `unresolved-infra`, excluded from the primary analysis and counted as failures only by the
sensitivity analysis. That let an agent's own damage take a trial out of the denominator, against
section 7 of the specification.

**How the rows are told apart** (`classify_outcome`; only for a trial with no verifier reward):

1. *Is it the collection?* The traceback names `artifact_handler.py` (Harbor's collection code). The
   same exception type raised anywhere else keeps the row it always had (`infra.unexpected`).
2. *Did the host's packing of the agent's tree fail?* The traceback also names `copy_via_tar`, the
   exception is an OS error with an `[Errno N]`, then:
   * `N` is 13 (a file or directory left unreadable) or 36 (a path too long for the host) **and the
     failing path is inside this trial's own `artifacts/` directory** (`.../<trial name>/artifacts/...`):
     `agent.artifact_collection`. Reward 0 is recorded by the runner (`reward_source = "runner"`),
     `artifact_collection_failed = true`, never retried, a failed trial in both analyses.
   * `N` is the host's: 28 (no space), 122 (quota), 5 (I/O error), 30 (read-only file system), 12, 23,
     24 (out of memory or descriptors), 6, 19 (no device): `infra.artifact_host`, retried within the
     bounded policy.
   * any other errno, or 13 or 36 on a path outside this trial's `artifacts/`: `human.artifact_unclassified`.
3. *Docker or Harbor failed while the artifacts were uploaded* (no `copy_via_tar` frame): a Docker
   command that failed is `infra.docker`, a named Harbor error keeps its row (`infra.environment`, ...).
4. *Anything else in the collection* (an unknown exception type, an OS error with no errno, a
   `tarfile.TarError`, a bug in the collection code): `human.artifact_unclassified`.

**Fail closed means stop and ask, not exclude.** An error that cannot be told is neither the agent's nor
the machine's until somebody decides. The run stops after the batch (stop reason `stop for a person`, the
event `run.human_stop`, the errno and path in `batches/<job>.json`), nothing is retried, excluded or
counted, and the unit stays pending. A person reads the trial's `result.json`, adds a row for the error
to `harbor/outcomes.py` (and a case to its test) or fixes the task (for example a path that is too deep
for the host), and continues with `cb resume`.

**A trial that was graded is never reclassified**: with a verifier reward the exception cannot have
prevented the grading (`agent.late_exception` when it came after the verifier finished).

**The scorer's side.** If the verifier ran and its scorer reports an artifact it could not read (reward 0
with an `error` component in `science_metrics.json`, for example `unreadable: not valid UTF-8`), that is a
valid reward: `agent.verified`, a failed trial, counted in the denominator, the error kept on the row
(`science_components`). Only a verifier that *crashed* without writing any reward is `infra.verifier`
(section 9); the fertilizer scorers are designed to report an unreadable artifact instead of
crashing (`docs/METRICS.md`).

## 8. Worked examples

**Real trial results** (Harbor 0.28.0, this workstation; `tests/harbor/fixtures/sample-job` and the
gateway's Docker test), with the row each lands on:

| What Harbor wrote | Row |
| --- | --- |
| `exception_type: AgentTimeoutError`, message "Agent execution timed out after 3.0 seconds", `verifier_result {"rewards": {"reward": 0.0}}`, `reward_valid: true` | `agent.timeout`: a failed trial, reward 0 |
| `NonZeroAgentExitCodeError`, "Oracle solution exited with code 3", reward 0.0, valid | `agent.exit_code` |
| `RuntimeError`, "Docker compose command failed for environment h2-broken-build ... Return code: 1", `verifier_result: null`, `reward_valid: false` | `infra.docker`: retried at once, unresolved after `max_attempts` |
| `RewardFileNotFoundError`, "No reward file found at .../verifier/reward.txt or .../reward.json", no reward | `infra.verifier` |
| `VerifierTimeoutError`, "Verifier execution timed out after 5.0 seconds" | `infra.verifier` |
| `HealthcheckError`, "Healthcheck failed after 2 consecutive retries" | `infra.environment` |
| `PermissionError`, `[Errno 13] Permission denied: '<job>/<trial>/artifacts/app/ws/secret.txt'`, traceback through `artifact_handler.upload_artifacts` and `copy_via_tar`, `verifier_result: null` (the oracle solution left `chmod 000 secret.txt`) | `agent.artifact_collection`: reward 0, flagged, never retried (section 7) |
| `OSError`, `[Errno 36] File name too long: '<job>/<trial>/artifacts/app/ws/ddd.../ddd...'`, the same frames, `verifier_result: null` (120 nested directories of 40 characters) | `agent.artifact_collection` |
| `CancelledError`, empty message, `verifier_result: null` (one SIGINT) | `cancelled.signal`: re-run, not counted |
| a trial directory with `config.json`, `lock.json`, `trial.log` and no `result.json` (SIGKILL) | `cancelled.killed` |
| `AuthenticationError`, message `litellm.AuthenticationError: AnthropicException - {"type": "error", "error": {"type": "authentication_error", "message": "cascadebench-gateway refused this request [request_too_costly]: the worst-case cost of this request is 0.0882816 USD ... above the per-request cap of 0.05 USD The refusal is final and nothing was sent to the model provider."}, "request_id": "gw-6ddaec8e-00000003"}`, policy `should_retry: false, should_grade: false`, no reward | `budget.gateway_refused` (code `request_too_costly`): the run stops, the unit stays pending |

**Synthetic cases** (one per remaining row; the same shapes the tests use):

* `RateLimitError` after 9 gateway/provider requests in 24 s: `infra.rate_limit`; with the defaults
  the retry runs 30 s later, a second failure 60 s after that, a third makes the unit
  `unresolved-infra` (3 attempts, 90 s of waiting at most).
* `APIConnectionError: Connection refused` (the relay container is gone): `infra.provider_outage`.
  The runner also stops before the next batch because the model server does not answer.
* `BadRequestError` (the server rejects the request as unsupported): `infra.bad_request`, not retried,
  `unresolved-infra` after one attempt, reported with its type.
* `ContextLengthExceededError` with a verifier reward of 0.0: `agent.context_overflow`, a failed trial.
* `RuntimeError: log download failed` recorded 5 s after the verifier finished, reward 1.0:
  `agent.late_exception`, the reward stands.
* `ZeroDivisionError` with no verifier reward: `infra.unexpected`, retried, then unresolved.
* `ApiUsageLimitError: Your credit balance is too low`: `budget.provider_credit`, the run stops.

## 9. Judgement calls and limits (read before relying on the numbers)

* **A verifier crash caused by the agent's workspace** cannot be told apart from a verifier crash
  caused by the machine. The verifiers are written to always write a reward (a broken workspace scores
  0; 68,239 structured and 24,000 byte-level mutants never crashed the fertilizer scorer), so a missing
  reward is treated as infrastructure. That choice can only exclude failures, never add successes;
  the sensitivity analysis counts them as failures, which bounds the effect.
* **A slow or overloaded local model server can cause an agent timeout**, which is then counted as an
  agent failure (the policy says timeouts within the budget count). `suspect_outage` flags such trials
  when the logs show connection errors; check the count before reading timeouts as the model's.
  Local timings also depend on the GPU being free.
* **Unknown exception types are infrastructure.** That is conservative for the agent's score and costs
  re-runs; the unresolved rows list their type, so a type that keeps appearing should get a row.
* **The gateway attribution needs the trial's session id**; a trial killed before it wrote its
  trajectory has none, and then only the exception message identifies a refusal. If the gateway log
  or status cannot be read, the exception message alone decides (a provider account error is then
  seen as `infra.credentials` or `infra.bad_request`, but the gateway has halted and the next batch's
  status check stops the run).
* **Nothing here was observed with a real paid provider.** The gateway classes were exercised with a
  fake gateway client and synthetic request logs, and against the real shapes of the gateway's own
  Docker test (an `AuthenticationError` carrying its refusal text).

