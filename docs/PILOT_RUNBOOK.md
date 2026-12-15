# Paid pilot runbook: how to run the USD 17 pilot without losing control of the money

Status: written 2026-12-08. **The real provider has never been contacted by anything in this repository, no real key
exists in this environment, and nothing in this document has been run with money.** Every command below was run in a
dry or fake form (`--dry-run`, the test-suite's fake provider, temporary ledgers, a throw-away git repository); the real
text it printed is quoted. What could not be run without money, a key, the Console or a person is marked **UNTESTED**.
The pilot may not start unless every STOP condition of phases 0 to 3 is cleared (section 9 lists them all).

Read together with: `docs/GATEWAY.md` (the spending bound, section 13 "when the pilot must not run"),
`docs/RUNNER.md` section 7.5, `docs/ERROR_POLICY.md` section 6, `docs/CLI.md`, `docs/HUMAN_REVIEW_CHECKLIST.md`.
The owner's own one-page guide is `docs/OWNER_SETUP.md`.

## 0. How to use this document

Every step names **who** does it: **OWNER** (the project owner) or **ASSISTANT** (the orchestrating assistant), then
gives the **Do** (exact command or action), what to **Expect** (real text where it was run), **If it differs**, and a
**STOP** condition. Steps are numbered `phase.step` and are done in order.

**Rules that never bend**

1. **The ceiling is 17 USD in total**: canary, retries, everything. Nobody raises it. The other 183 USD of the
   research credits are not authorized (`docs/RESEARCH_SPECIFICATION.md` section 10).
2. **Only the OWNER types a budget confirmation.** `cb budget grant`, `cb budget authorize` and the paid `cb run` /
   `cb resume` ask for a typed confirmation on a terminal. The ASSISTANT never passes `--yes-i-am-the-user`, never types
   the confirmation, never sends keystrokes into the OWNER's terminal. (Verified for `grant`, `authorize` and `run`: without a
   terminal each refuses with exit 3 and writes or launches nothing; a wrong typed word does the same.) **This is a
   safeguard against accidents, not an identity check** (the independent review, `docs/reviews/gateway_independent_review.md`):
   the commands cannot tell the OWNER from another process of the same operating-system user that has a
   pseudo-terminal or passes `--yes-i-am-the-user`, and the word to type is printed in the prompt. The hard limits are
   the Console workspace limit, auto-reload off, and deleting the key (`docs/OWNER_SETUP.md` step 4).
3. **The key** lives only in a mode-0600 file on the Linux filesystem and is read only by the gateway. It is never on a
   command line, in an environment variable of another process, in a log, in chat, in a repository file. No command in
   this document prints it. If any output ever shows it: stop, the OWNER deletes the key in the Console (phase 8).
4. **All paid traffic goes through the gateway.** No `curl`, no SDK call, no other tool talks to the provider.
5. **Fail closed.** When something is unclear, stop and ask. The OWNER's word "STOP" overrides every step.
6. **Write it down.** Every phase ends with a dated line in the pilot report: what was done, the ledger head
   (`SEQ:HASH`), the spent amount. Never write a secret in it.
7. **One ledger.** `ledger/ledger.jsonl` holds all of the pilot's money (canary too); the canary is a separate
   *experiment name* on the same ledger, not a second ledger (`docs/GATEWAY.md` 13.15: two ledgers are two ceilings).

**The whole thing at a glance**

| Phase | Who | What it settles | Takes | Real money |
| --- | --- | --- | --- | --- |
| 0 | ASSISTANT; the OWNER signs the checklist | every precondition, proven by `scripts/pilot_preflight.sh`; the design frozen with a hash | hours (the OWNER's review: about 100 minutes) | none |
| 1 | OWNER | the Console workspace, the 17 USD limit, auto-reload off, one key, the key handed over | about 30 minutes | none |
| 2 | OWNER types | the credit grant (exactly 17) and the canary's authorization (2) | 10 minutes | none |
| 3 | ASSISTANT, OWNER present | the canary: tiny requests and one trial against the real provider, then the Console comparison | an hour, then **4 to 24 hours of waiting** | a few cents to about 0.4 USD |
| 4 | ASSISTANT; OWNER types | the pilot's authorization, the gateway, the first batch, then the rest | hours | all of it counts inside the 17 USD |
| 5 | as needed | stopping, in the right order | minutes | none |
| 6 | OWNER reads the Console; ASSISTANT compares | ledger against Console; the pilot is reported only if they agree | **4 to 24 hours of waiting** | none |
| 7 | ASSISTANT; OWNER decides publication | analysis with the frozen options; what may be published; the audit commit | an hour | none |
| 8 | ASSISTANT, then OWNER | search for the key without printing it, revoke it, delete the files | 15 minutes | none |

Calendar: the Console limit resets on the 1st, and `calendar.month` FAILs in the last two days of a month. For pilot-1 the Console record is the
tighter limit: `console.record` FAILs when `ledger/console-record.txt` is more than 14 days old, and that record is dated 2026-12-13, so the
canary-stage and launch-stage preflights (3.2, 4.1, 4.3) FAIL from 2026-12-28 on. **The launch must be on 2026-12-27 at the latest**, and the canary,
which must be at least one day older than the launch (`canary.record`, 3.11), on 2026-12-26 at the latest. A later start needs a new Console record (1.7),
and after the 1st also the limit set again for January.

**The facts every step uses** (names the preflight script and the commands assume; change them only everywhere):

| What | Value |
| --- | --- |
| repository (WSL) | `~/projects/CascadeBench`; always `source scripts/env.sh` first |
| experiment names | `pilot-1` (the pilot), `pilot-1-canary` (the canary) |
| spec / plan / gateway configuration | `configs/experiments/pilot-1.toml`, `configs/gateway/pilot-1-plan.toml`, `configs/gateway/pilot-1.toml` |
| canary spec / plan / configuration | `configs/experiments/pilot-1-canary.toml`, `configs/gateway/pilot-1-canary-plan.toml`, `configs/gateway/pilot-1-canary.toml` |
| the one real ledger | `ledger/ledger.jsonl` (+ `.head` anchor, `.lock`); **the whole of `ledger/` is git-ignored** (`/ledger/*`, line 28 of `.gitignore`), so its files never show as untracked; 7.4 commits the audit record with `git add -f` and each file by name |
| gateway run directory | `ledger/gateway/pilot-1/` (`gateway.json`, `token`, `requests.jsonl`, `halted.json`, `sessions.json`); the canary's is `ledger/gateway/pilot-1-canary/` |
| pilot run directory | `jobs/pilot-1/` (git-ignored) |
| the key file | `~/.config/cascadebench/pilot-anthropic.key` (mode 600, directory 700, outside the repository) |
| records (no secret in them) | `ledger/console-record.txt`, `ledger/canary-record.txt`; owner answers `docs/HUMAN_REVIEW_SIGNOFF.md`; preregistration `configs/prereg/pilot-v1.toml` (strict TOML, read by `cb analyze --prereg`; an optional prose design `docs/PREREGISTRATION.md`), freeze tag `prereg-pilot-1`, budget-only amendments `prereg-pilot-1-a1`, `-a2` ... (0.11; the latest is the tag in force) |
| the assistant's scratch (git-ignored) | `.scratch/pilot/` (helper programs of Appendix A, logs, watch state) |
| the gateway's loopback port | `18435` (`[routes] gateway_port` of the spec; the canary gateway uses the same port, and the two never run at once) |
| numbers | ceiling 17 USD; canary ceiling 2 USD; reconciliation tolerance 0.02 USD; canary Console wait 4 to 24 hours |
| spending plan | the OWNER's checklist answer I (2026-12-13, a delegated acceptance of the assistant's recommendation, `docs/HUMAN_REVIEW_SIGNOFF.md`): first the free local run (0.6); then the cheap model on the whole design (`cascade-c1d1`, T1 and T2, all three arms, K = 3); a reserve for retries. Answer I also gave the dearer model a small subset; on 2026-12-15 the dearer model was dropped before the freeze (descope step (2), `docs/PREREGISTRATION.md` 2.4 and 12; decided by the assistant under the OWNER's delegation), so the pilot has **one paid model** |
| paid model and settings | Claude Haiku 5.5 (`claude-haiku-5-5`), condition `haiku-gw`, on all 36 tasks: 108 paid trials, with `oracle` and `nop` on the same tasks (108 each); `max_turns` 30, `enable_summarize` false, `max_tokens` 8192, effort not set (the provider's default, medium), `temperature = "provider-default"`; concurrency 4, constant for the whole run (4.7; `docs/PREREGISTRATION.md` 2.2). Commands and expected texts below that name `claude-opus-5-5` or `opus-gw` come from the rehearsal (`rb-sim`); for pilot-1 use `claude-haiku-5-5` and `haiku-gw` |
| tasks | public seeds only (checklist answer J, the same day and in the same way): no held-out seed, and no run folder that holds a held-out answer file, is published before the held-out set is revealed (7.2). Pilot-1's 36 tasks are `generated/pilot-1` (public master seed `pilot-1`, 20261215; the first 6 pairs of T1 and of T2, three arms each; `docs/PREREGISTRATION.md` 2.2); the spec `configs/experiments/pilot-1.toml` is the planned run |

**What the preflight script does.** `scripts/pilot_preflight.sh` runs every mechanical check of phase 0 and prints one
line per check: `PASS`, `FAIL` (it exits 1 if there is any), or `MANUAL` (a person must look). It needs no key and no
ledger (without them it reports the right FAILs), spends nothing and never prints a secret. `--stage design|canary|launch`
selects how much of the list applies. `scripts/pilot_preflight.sh --help` lists its options. Its output in this
repository's current state, and in a simulated ready state, is in section 12. Two more modes belong to it:
`--make-freeze-message` (0.11) and `--scan-key KEYFILE [PATH...]` (7.3 and 8.1).

## Phase 0. Preconditions (nothing here costs money; normally no key exists yet, for pilot-1 one does: see below)

All of phase 0 is **ASSISTANT** unless said otherwise. Every item must be true before the OWNER is asked to create a key.
For pilot-1 that order was not kept: phase 1 (the workspace, the limit, the key, the Console record) was done on 2026-12-13, before phase 0
finished. Phase 0 is still completed in full before phase 2, and the date of the Console record sets the last launch day (the calendar above).

**0.1 The machine is sound.** ASSISTANT
Do: `source scripts/env.sh && cb doctor` (Docker Desktop must be running: `docker info`).
Expect: `0 fail, 0 warn, 14 ok` (the last line; 13 or 14 checks depending on the leftover scan).
If it differs: a `FAIL` line names the cause (Docker down, Harbor not 0.28.0, a credential variable set in this shell:
unset it). **Fixed (section 11 item 1):** `cb doctor` used to crash with a Python traceback (`OSError: [Errno 36]
File name too long`) when some directory under `.scratch/` was nested very deeply. It now skips such a path, counts it
and warns: `WARN harbor.uninspected  N paths could not be inspected (...)`, with `harbor.orphans` and `harbor.temp_dirs`
`warn` as well (`INCOMPLETE`: leftovers below a skipped path were not looked for). A warning is not a failure; look at
the listed path, and at `docker ps -a` for leftovers, before calling the machine clean.
STOP if: any `FAIL`, or `credentials.*` shows a variable set.

**0.2 The code is a recorded commit.** ASSISTANT
Do: `git status --short | head` and `git rev-parse --short HEAD`.
Expect: no modified tracked file; write the commit in the report. (`repo.clean` of the preflight.) In today's state this
FAILs: other work is uncommitted. Every result row of the run records the commit and a "dirty" flag
(`manifest.json`: `git: {commit, dirty, changed_paths}`); a dirty tree cannot be reproduced.
STOP if: tracked files are modified.

**0.3 The gateway's tests are green on the installed Harbor, LiteLLM, Python and Docker** (GATEWAY.md 13.1). ASSISTANT
Do (fake provider only, no network):
```bash
pytest tests/gateway tests/budget tests/review/test_review_gateway_*.py -q -n 4 -m "not docker" -p no:cacheprovider
pytest tests/runner/test_runner_gateway_*.py tests/runner/test_runner_routes.py tests/runner/test_runner_infra_policy.py \
       tests/harbor/test_harbor_outcomes.py tests/harbor/test_harbor_routes.py tests/cli/test_cli_gateway_run.py \
       -q -n 2 -m "not docker" -p no:cacheprovider
CASCADEBENCH_TEST_JOB_PREFIX=pilotpf- CASCADEBENCH_TEST_SCRATCH=$PWD/.scratch/pilot/gwit pytest tests/gateway -m docker -q -p no:cacheprovider
```
Expect (2026-12-08; Harbor 0.28.0, LiteLLM 1.112.2, Python 3.13.18, Docker engine 29.9.2): `1051 passed in 51.89s`,
`398 passed in 8.87s`, and `2 passed, 336 deselected in 41.87s` for the Docker test, which runs one real Harbor
Terminus-2 trial against the fake provider and leaves no container or network (checked).
If it differs: any failure is a stop. Re-run after **any** upgrade of Harbor, LiteLLM, Python or Docker.
STOP if: a test fails, or the versions printed by `scripts/pilot_preflight.sh` (`env.versions`) differ from the ones above and the
suites were not re-run on them.

**0.4 Prices were read on the provider's live pricing page today** (GATEWAY.md 12.7 and 13.7). ASSISTANT
Do: open `https://platform.claude.com/docs/en/about-claude/pricing` (a web page, not the API); compare, for every model of
the pilot, input, output, 5-minute and 1-hour cache write and cache read, and the long-prompt rates with their threshold, with
`configs/pricing.toml`; if all equal, set `as_of` in that file to today's date (it is another owner's file: the change goes
through the orchestrator) and keep every `verified_live = true`.
Expect: identical numbers. Pilot-1 has one model, Haiku 5.5 (`claude-haiku-5-5`): input 0.10, output 0.50, 5-minute cache write
0.125, 1-hour cache write 0.20, cache read 0.01 USD per million tokens; and its long-prompt rates, for a request whose prompt is over
100,000 tokens (the gateway reserves at these): input 0.50, output 2.50, 5-minute cache write 0.625, 1-hour cache write 1, cache
read 0.05.
If it differs: a price changed: do not proceed; update the table, re-run 0.7 and 0.8 and tell the OWNER the new estimate.
STOP if: any rate differs, or `prices.fresh` of the preflight FAILs (the gateway itself refuses after 30 days).

**0.5 The gateway configuration, plan and spec exist** (a filled copy of the templates). ASSISTANT
Do: `configs/gateway/pilot-1.toml` from `src/cascadebench/gateway/examples/gateway.example.toml`, with (these are what
the preflight enforces): `experiment = "pilot-1"`, `ledger = "../../ledger/ledger.jsonl"`, `ceiling_usd = "17"`,
`per_request_cap_usd` and `per_session_cap_usd` set (cap per trial: expected trial cost plus the largest reservation of one
request), `max_uncertain_spend_usd = "2.00"`, `models = [...]` exactly the pilot's models, `api_key_file =
"~/.config/cascadebench/pilot-anthropic.key"`, `upstream_base_url = "https://api.anthropic.com"`, `host = "127.0.0.1"`,
`port = 18435`, `max_output_tokens` at least the conditions' `max_tokens`, `max_concurrent` = the launch concurrency,
`halt_on_anomaly` and `halt_on_account_error` true, `allow_stale_prices = false`, the other options at their defaults.
The spec `configs/experiments/pilot-1.toml` is a filled `configs/experiments/gateway-pilot-template.toml` whose `[routes]` name
that configuration and `configs/gateway/pilot-1-plan.toml`. The canary files are described in 3.1; they are ready before the freeze (0.11). Every task of the spec
is a public-seed instance of `cascade-c1d1`, generated with `--public` (checklist answer J; `docs/PREREGISTRATION.md` 9).
**Keep `temperature = "provider-default"` under each paid condition's `[conditions.sampling]`** (the template has it): no temperature is
sent. The Claude 5.5 models reject a non-default value (Opus 5.5 any value, `top_p` and `top_k` included) with HTTP 400, so a number
there would fail every trial at no cost and no result; the route rule refuses a number for a model that does not take one
(`PAID_SAMPLING`, `docs/RUNNER.md` 7.5). The word is in the spec hash, and the preregistration must state it, together with the other
settings the provider chooses when the spec does not (3.6, "First contact"; `docs/GATEWAY.md` 7.1).
Expect: `cb run configs/experiments/pilot-1.toml --dry-run` (0.8) runs without `invalid experiment spec`.
STOP if: any `<<FILL` is left, a setting deviates from the above (only the OWNER may decide otherwise, GATEWAY.md 13.12), or a
task comes from a held-out split or a secret master seed.

**0.6 The local dress rehearsal is complete, and its token profile is the plan's.** ASSISTANT
Do: a zero-cost run of the **same tasks, K, `max_turns` and agent timeout** on the local route
(`docs/RUNNER.md` 7.4; `cb run configs/experiments/local-pilot-1.toml --dry-run` then `--concurrency 2`, with the relay
up; pilot-1 ran it on 2026-12-15 at `--concurrency 3`, `jobs/local-pilot-1`), containing the `oracle` and `nop` conditions. Pilot-1's rehearsal
finished with **324 of 324 units `VALID`**: `oracle` 1.000 on every arm; `nop` 0 of 18 on the corrections and 18 of 18 on the controls and on the clean
instances, at each tier; the local model (`local-qwen`) 17 of 18 corrections at T1 and 12 of 18 at T2, and 18 of 18 on every control and clean arm. The sampling and
the summarisation differ by necessity: the local model runs at temperature 1.0 with summarisation at the agent's default, because its
context is 64k tokens (`configs/experiments/local-pilot-1.toml`; `docs/PREREGISTRATION.md` 2.2). Then build
the plan's condition block from its trajectories, with the program of Appendix A.3 (tested on the real local run
`.scratch/rt3/runs/local-smoke-20261207-205009`):
```bash
python -I .scratch/pilot/profile_from_run.py jobs/local-pilot-1 --id haiku-gw --model claude-haiku-5-5 --trials 108 --max-tokens 8192 --effort medium --max-turns 30
```
(`--max-turns` is the paid condition's `max_turns`, 30 for pilot-1: the bound of the pessimistic shape, under "Remember" below.)
Expect: a table of requests, prefix, output, tool result and largest prompt per trial, then the `# profile-source:` line and the plan block, with a
`# pessimistic bound:` line for each limit that cut the pessimistic shape. Real text, pilot-1, 2026-12-15 (the block is the one in
`configs/gateway/pilot-1-plan.toml`):
```
trials profiled: 108 of 108 valid row(s) (0 without a trajectory)
                    min   median      p90      max
requests              5       10       20       30
prefix             1375     1484     1594     1605
output              489      811     1188     1770
tool_result          89      997     1622     2530
max_prompt         9029    18852    29804    41776

# profile-source: jobs/local-pilot-1/results.jsonl sha256:f3b0b25d7d85d85b9ba4d957a09056aee2179f04d3389c01146cb62090f2e920
[[conditions]]
id = "haiku-gw"  ...  trials = 108, max_tokens = 8192, max_prompt_tokens = 62664   # the largest prompt seen in the rehearsal x 1.5
# pessimistic bound: requests 31 -> 30 (the step limit)
# pessimistic bound: last prompt 124129 -> at most 62664: tool result 2433 -> 313, output 1782 -> 1782 per request
[conditions.typical]      requests = 10, prefix_tokens = 1484, tool_result_tokens = 998, output_tokens = 811, uncached_input_tokens = 150
[conditions.pessimistic]  requests = 30, prefix_tokens = 1594, tool_result_tokens = 313, output_tokens = 1782, uncached_input_tokens = 300
```
Put the `# profile-source:` line and the `[[conditions]]` block (one per paid model; pilot-1 has one) under a `[plan]` table into
`configs/gateway/pilot-1-plan.toml`. The line is how the preflight proves the plan came from this rehearsal
(`rehearsal.profile`).
If it differs: no trajectory found means the rehearsal did not run Terminus-2 locally.
Remember: a **local model's steps and tokens are not an API model's**. The profile is a first estimate. The typical shape takes each
quantity at its median over the rehearsal's trials. The pessimistic shape takes each quantity at its own 90th percentile, and multiplies `requests`,
`tool_result_tokens` and `output_tokens` by 1.5; `prefix_tokens` is the 90th percentile without the 1.5 (a judgement the
preregistration must state). `uncached_input_tokens` is an assumption: 150 in the typical shape, 300 in the pessimistic one.
**The pessimistic trial is then bounded** (the OWNER's decision of 2026-12-15, `docs/PREREGISTRATION.md` section 12). Taken quantity by quantity, the
pessimistic shape can describe a trial the paid condition cannot run: for pilot-1 it had 31 requests, one more than the step limit allows, and even at
30 requests its last prompt would be 124,129 tokens, about three times the largest prompt of the rehearsal (41,776) and above Haiku 5.5's
100,000-token long-prompt threshold (0.4), so the later requests of that trial would be priced at the long-prompt rates. Its estimate was `AT_RISK`,
upper total 18.96 USD (0.7). So the program keeps two limits: with `--max-turns`, the pessimistic `requests` never exceed the step limit; and the
pessimistic trial's last prompt, `prefix_tokens + (requests - 1) x (tool_result_tokens + output_tokens) + uncached_input_tokens`, never exceeds
`max_prompt_tokens` (the largest prompt of the rehearsal x 1.5: 62,664 for pilot-1). To fit, the tool result per request is cut first, and the output
per request only if that is not enough; the `# pessimistic bound:` comment lines of the block say what was cut. For pilot-1: `requests` 31 to 30,
`tool_result_tokens` 2,433 to 313, `output_tokens` unchanged at 1,782.
The canary does not replace it: it is one trial, and the estimate takes from its log only the largest reservation of one request (3.11).
The first batch of the paid run gives the first measured per-trial costs (4.9).
STOP if: the rehearsal is incomplete or has unresolved units, or covers other tasks than the pilot.

**0.7 The estimate says OK.** ASSISTANT
Do: `cb gateway estimate --plan configs/gateway/pilot-1-plan.toml --ledger ledger/ledger.jsonl` (omit `--ledger` before it exists).
Expect (rehearsal against the simulated plan; exit 0 only for `OK`):
```
Plan 'rb-sim': ASSUMPTION (not measured): 1 of 1 group(s) are costed from stated assumptions (opus-gw); 0 from pilot data
  ceiling 17 USD; already spent or reserved 0 USD; remaining 17 USD
  condition               model                  trials    expected       upper   reservation/request
  opus-gw                 claude-opus-5-5             6      1.1916     6.59412             0.7349496
  expected total, with 0.10 re-runs : 1.31076 USD
  upper total, with 0.30 re-runs    : 8.572356 USD
  worst-case reservation per request : 0.7349496 USD
  in flight at concurrency 2         : 1.4698992 USD (largest safe concurrency: 23)
  per-session (per-trial) cost cap    : 4 USD
  VERDICT: OK: the plan fits inside the ceiling, also at the pessimistic assumptions, and the reservations of the requests in flight fit too
```
Pilot-1 (real text, 2026-12-15, `configs/gateway/pilot-1-plan.toml`, no ledger yet):
```
  haiku-gw                claude-haiku-5-5          108   0.7787259  4.79429118            0.01978306
  expected total, with 0.10 re-runs : 0.85659849 USD
  upper total, with 0.30 re-runs    : 6.232578534 USD
  worst-case reservation per request : 0.01978306 USD
  in flight at concurrency 4         : 0.07913224 USD (largest safe concurrency: 859)
  per-session (per-trial) cost cap    : 1 USD
  VERDICT: OK: the plan fits inside the ceiling, also at the pessimistic assumptions, and the reservations of the requests in flight fit too
```
Per trial (`--json`): `expected_per_trial_usd` 0.007210425, `upper_per_trial_usd` 0.044391585; the pilot spec's cost lines are `expected_usd = "0.0073"`
and `upper_usd = "0.045"` (rounded up). The first estimate, on the unbounded pessimistic shape (0.6), was `AT_RISK` (`UPPER_COST_ABOVE_CEILING`) with an
upper total of 18.96 USD, above the ceiling and above the sizing rule below. With the bound of 0.6 (the OWNER's decision of 2026-12-15,
`docs/PREREGISTRATION.md` section 12) the upper total is 6.23 USD: `OK`, and under the 15-dollar rule.
If it differs: `AT_RISK` or `NOT_FEASIBLE` lists flags (`EXPECTED_COST_ABOVE_CEILING`, `RESERVATION_ABOVE_REMAINING`,
`REQUEST_OVER_CAP`, `CONCURRENCY_TOO_HIGH`, `TAIL_STARVATION`, `UPPER_COST_ABOVE_CEILING`, `TRIAL_CAP_*`): change the plan
(fewer trials, a cheaper model, a lower `max_tokens`, another cap), never the ceiling. An `AT_RISK` may only be accepted by the
OWNER, flag by flag, in writing, in the spec's `[routes] accepted_estimate_flags`; `NOT_FEASIBLE` is never accepted.
**The sizing rule of pilot-1** (`docs/PREREGISTRATION.md` section 12): the `upper total` printed for the plan that is frozen must be at
most **15 USD**. The verdict is judged against the ceiling of 17, so an upper total above 15 and at most 17 still says `OK`. No program
enforces the 15: the ASSISTANT checks it, and the freeze message records the expected and upper totals (0.11). An upper total above 15
is handled exactly like an `AT_RISK`: for pilot-1 the descope order of section 12 decides, not an accepted flag. Step (2) of that order is
already applied (the second model was dropped: the plan with the Sonnet 5.5 subset, `docs/validation/pilot-1-sonnet-subset-plan.toml`, estimated and
never run, is `AT_RISK` with an upper total of 24.91 USD, 0.11), so only step (3) is left (it was taken once already, before the first
freeze: the OWNER's re-plan of 2026-12-15 is the bound of 0.6): the pilot is not run in this form, and the OWNER decides
whether to re-plan, which is a new preregistration.
STOP if: the verdict is not `OK`, the upper total is above 15 USD, or the expected total is above the ceiling.

**0.8 The spec dry run is clean.** ASSISTANT
Do: `cb run configs/experiments/pilot-1.toml --dry-run --ledger ledger/ledger.jsonl --concurrency 4` (writes nothing: checked, no
run directory appears).
Expect (rehearsal, run with `--concurrency 1`; the first line carries the **spec hash**, first 12 characters):
```
experiment rb-sim  (spec 75b1b057b323)
units: 12 total, 0 done, 12 runnable; concurrency 1; PAID
routes:
  oracle: route free; no model is called, zero cost
  opus-gw: route gateway; model kind api; anthropic/claude-opus-5-5; http://127.0.0.1:18435; PAID through the gateway; needs a ledger and an authorization
gateway:
  gateway configuration .../rb-sim.toml: experiment 'rb-sim', ceiling 17 USD, per-trial cap 4.00 USD, max_output_tokens 4096, models claude-opus-5-5
  gateway estimate (...): ... VERDICT: OK ...
  budget gate: would pass: headroom 17 USD, available 17 USD
```
The budget gate line depends on the phase. Before phase 2 there is no ledger: leave `--ledger` out, and the last line reads
`budget gate: WOULD REFUSE: no ledger given` (exit 0). From phase 2 until 4.2 the ledger holds the grant and the canary's
authorization but not the pilot's, so the line reads `budget gate: WOULD REFUSE: no authorization is on record for experiment 'pilot-1'
(recording one requires the user's explicit instruction)`. That one reason, alone, is expected and is **not** a STOP (the canary-stage
preflight accepts it for the same reason, 3.2). After 4.2 the line reads `would pass`.
If it differs: `invalid experiment spec ...` (exit 1) names a missing `per_session_cap_usd`, a `halt_on_account_error = false`, a model not on
the gateway's list, or a `max_tokens` above `max_output_tokens`: fix the configuration. `WOULD REFUSE: the authorization ... has a
limit of 0 USD (revoked)` means a revoked authorization.
STOP if: any other refusal: before phase 2, a `WOULD REFUSE` other than "no ledger given"; from phase 2 until 4.2, a `WOULD REFUSE` for any
reason other than the missing authorization of `pilot-1`, or a second reason beside it; after 4.2, anything but `would pass`.

**0.9 The oracle and nop health rows are right** (preregistration P14). ASSISTANT
Do: read them from the rehearsal's `results.jsonl` (the preflight does: `rehearsal.health`), or `cb status jobs/local-pilot-1`.
Expect: oracle reward 1.000 on every unit; nop 0.000 on every correction unit and 1.000 on every control unit; no `unresolved-infra`.
(Real run: `oracle ... mean reward over valid 1.000 (n=4)`, `nop ... 0.000` on corrections and 1.0 on controls. Pilot-1's rehearsal, 2026-12-15:
`oracle` 1.000 on every arm, `nop` 0 of 18 on the corrections and 18 of 18 on the controls and the clean instances at each tier, 324 of 324 `VALID`; 0.6.)
STOP if: any oracle row is below 1 or any nop row deviates: the benchmark or the harness is broken; nothing is paid.

**0.10 The OWNER's checklist is answered and signed.** OWNER (the ASSISTANT only records)
Do: the OWNER works through `docs/HUMAN_REVIEW_CHECKLIST.md` (about 100 minutes) and answers A to K; the ASSISTANT writes
them into `docs/HUMAN_REVIEW_SIGNOFF.md`, one line each, exactly as the OWNER said them:
```
A: yes
...
G: yes          (the thresholds are approved and will be frozen: nothing is paid until they are)
K: yes (initials, 2026-12-09)
```
Expect: `scripts/pilot_preflight.sh` line `owner.checklist` is `PASS` (a `no` anywhere makes it `MANUAL`: the rework it asks for
must be done first; a missing letter, `G` not yes, or `K` without initials and date is a FAIL).
STOP if: G or K is not a signed yes.

**0.11 Freeze the preregistration with its hash.** ASSISTANT, after the OWNER approved the numbers (checklist item G)
The preregistration is written by someone else. It is the strict-schema TOML `configs/prereg/pilot-v1.toml` (K, the least valid attempts, the
interpretability fractions, the "supports X" bound, the denominator policies: every key required, an unknown or misspelt key is an error), which
`cb analyze RUN --prereg configs/prereg/pilot-v1.toml` reads and whose **SHA-256 it prints**; a prose design document (comparison pairs, models,
tasks) may sit beside it. The OWNER decides every number marked `[owner]` in the file and removes its `THIS IS A TEMPLATE` header; for pilot-1 this was
done on 2026-12-13 (checklist answer G, delegated) and the file's header says `DECIDED, NOT YET FROZEN` until the tag exists. Freezing means: it, the spec, the gateway
configuration, the plan, the price table, the sign-off, the family code, every task's scorer, every task's tree and the documents named with `--extra`
(for pilot-1: the prose design, the ladder file and its script, and the three canary files of 3.1) have a hash in an **annotated git tag**, made after a
commit that contains them. Before the freeze: the canary plan is written and the canary spec's cost lines are filled (3.1); the pilot spec's cost
lines are filled from the estimate of 0.7 (per trial: `cb gateway estimate --json` gives `expected_per_trial_usd` and `upper_per_trial_usd`); every `TBD-ESTIMATE` of `docs/PREREGISTRATION.md` is filled from the gateway's estimates on the rehearsal
profile (its 2.4 and 12): the Haiku 5.5 figures from the estimate of `configs/gateway/pilot-1-plan.toml` (0.7), and the Sonnet 5.5 subset figures of its 2.4
from the estimate of `docs/validation/pilot-1-sonnet-subset-plan.toml`, a plan that is estimated and never run (Haiku 5.5 on 108 trials and Sonnet 5.5
on 18, at the same bounded shapes; on 2026-12-15 `AT_RISK`, expected total 3.55653639 USD, upper total 24.909337674 USD; the `sonnet-gw` row alone
2.454489 expected, 14.3667378 upper); and the estimate's upper total is at most 15 USD (0.7). The Sonnet-subset plan file is the evidence of the
descope and is committed by name with the other new files below. Do:
```bash
git status --porcelain --untracked-files=no        # every pending change of a tracked file: each is committed now, by name
git add <each path the line above lists>
git add configs/prereg/pilot-v1.toml docs/PREREGISTRATION.md docs/HUMAN_REVIEW_SIGNOFF.md configs/pricing.toml \
        configs/experiments/pilot-1.toml configs/experiments/pilot-1-canary.toml \
        configs/gateway/pilot-1.toml configs/gateway/pilot-1-plan.toml configs/gateway/pilot-1-canary.toml configs/gateway/pilot-1-canary-plan.toml \
        docs/validation/ladder-pilot-1.json scripts/engine_ladder.py docs/validation/pilot-1-sonnet-subset-plan.toml \
        tests/cli/test_cli_analyze_tier.py
git commit -m "Freeze the pilot-1 design"
git status --porcelain --untracked-files=no        # expect no output
scripts/pilot_preflight.sh --make-freeze-message --experiment pilot-1 --family cascade-c1d1 --extra design=docs/PREREGISTRATION.md \
  --extra ladder=docs/validation/ladder-pilot-1.json --extra ladder-script=scripts/engine_ladder.py \
  --extra canary-spec=configs/experiments/pilot-1-canary.toml --extra canary-gateway=configs/gateway/pilot-1-canary.toml \
  --extra canary-plan=configs/gateway/pilot-1-canary-plan.toml > .scratch/pilot/freeze-message.txt; echo "exit=$?"
cb gateway estimate --plan configs/gateway/pilot-1-plan.toml        # 0.7: its two totals go into the message; the lines below hold those of 2026-12-15, check them against this output
cat >> .scratch/pilot/freeze-message.txt <<'EOF'
note estimate of configs/gateway/pilot-1-plan.toml: VERDICT OK, expected total 0.85659849 USD, upper total 6.232578534 USD; sizing rule: upper total at most 15 USD
note estimate of configs/gateway/pilot-1-canary-plan.toml: VERDICT OK, expected total 0.004094225 USD, upper total 0.012252105 USD
note descope step (2) of docs/PREREGISTRATION.md section 12, applied on 2026-12-15: the second model dropped before the freeze (its 2.4); with it, docs/validation/pilot-1-sonnet-subset-plan.toml (never run) is AT_RISK, upper total 24.91 USD
note descope step (3), the owner's re-plan of 2026-12-15 before the first freeze (docs/PREREGISTRATION.md section 12): the first estimate, on the unbounded pessimistic shape, was AT_RISK with an upper total of 18.96 USD; the pessimistic trial is bounded at 30 requests (max_turns) and a last prompt of at most 62664 tokens (the largest rehearsal prompt x 1.5)
note halting rule: configs/experiments/pilot-1.toml [limits] halt_factor = "6", about the plan's pessimistic trial (6 x 0.0073 against 0.045)
EOF
git tag -a prereg-pilot-1 -F .scratch/pilot/freeze-message.txt
git show prereg-pilot-1 --stat | head -30
python -I -c 'from cascadebench.cli.prereg import load_prereg; print(load_prereg("configs/prereg/pilot-v1.toml").sha256)'     # the hash cb analyze will print
```
Never `git add -A`, `git add .` or `git add ledger`: `ledger/console-record.txt` exists since phase 1, is git-ignored (`/ledger/*`) and stays out of
every commit until 7.4 adds it with `git add -f`.
The freeze-message command must print `exit=0`. It refuses with exit 2 while the preregistration, the spec or any `--extra` file still holds
`TBD-ESTIMATE` or `<<FILL` (`freeze: <file> still holds TBD-ESTIMATE or <<FILL: fill it before the freeze`); it prints no message then, so the
redirection leaves `.scratch/pilot/freeze-message.txt` **empty**. A missing file (`freeze: missing file <path> (role <role>)`) gives exit 1 and a
**partial** message. Either way: fill or restore the file, commit it, and run the lines from the first `git status` again, which rewrites the message
file. Do not tag after a non-zero exit. The `note` lines are for people: the preflight reads only the `file` and `tree` lines and the `value spec_hash`
line of the tag and ignores every other line (`value family` and `value commit` are not checked either). It verifies every `file` line, the extras included, so after the
freeze a canary file can change no more than the spec can. (`--extra ROLE=PATH` freezes one more document under a role name.) Expect (rehearsal
in a throw-away repository, with a copy of the real template as the preregistration and one extra; the message is the record):
```
CASCADEBENCH-FREEZE 1
experiment: rb-sim
frozen: 2026-12-08T06:28:07Z
file preregistration .scratch/rb/sim/docs/prereg-pilot.toml sha256:8331d5a78bcb10e078c457a052ecaf5257bf9447de241bef8cd4472f8e02a20a
file spec ... file gateway-config ... file plan ... file pricing ... file signoff ...
file design .scratch/rb/sim/docs/PREREGISTRATION.md sha256:483f167a...
file family src/cascadebench/generate/families/fertilizer.py sha256:8455a5bb...
file family src/cascadebench/generate/families/fertilizer_core.py sha256:84cdd15a...
value family fertilizer 1.2.0
file scorer .scratch/fertilizer-dev/tasks/fertilizer-0-d66a8cec/tests/score.py sha256:97594adc...
tree task .scratch/fertilizer-dev/tasks/fertilizer-0-d66a8cec digest:54ac8e888485cf945f8e855b6ee72767fd8de9b2767652dc76be14624406769c
value spec_hash 75b1b057b3234e4508bf79808d97d61a672c2e37ef3265c4ba6ba37aa878e5ad
value commit 2b5d6315983ca35e40c539ced24135ed570f55ff
```
That rehearsal used the anchor family. Since the pilot cell became `cascade-c1d1`, the freeze takes the family's own list of source files
(the list its manifest hashes): `--family cascade-c1d1`, the default, gives `value family cascade-c1d1 1.4.0` and one `file family` line for each of
its 23 modules (the cell, the engine, the scenario, the correction and the shared kit); a name or slug that no family has is an error.
Pilot-1's message also has six extra `file` lines (`design`, `ladder`, `ladder-script`, `canary-spec`, `canary-gateway`, `canary-plan`) and, at its end,
the `note` lines. The command exits non-zero (and says which file) if anything is missing. The **verification command** is the preflight itself:
`scripts/pilot_preflight.sh --stage design ...` must show `prereg.schema` (the strict schema loads; its hash, K and thresholds are printed),
`prereg.file`, `prereg.freeze` and `prereg.hashes` as `PASS` (rehearsal: `14 recorded hash(es) match the working tree and the spec hash`; a malformed
file gives `FAIL ... unknown key(s) ['intervall'] ... missing key(s) ['interval']`, rehearsed; `attempts_per_cell` that differs from the spec's `attempts` FAILs).
The hash printed by `cb analyze --prereg` must equal the `file preregistration ... sha256:` of the tag. Changing any listed file afterwards (rehearsed: one appended
line in the plan) turns `prereg.hashes` into `FAIL ... changed since the freeze`. The same `spec hash` appears in `cb run --dry-run`
(first 12 characters) and in every run's `manifest.json` (`spec_hash`): quote it in the report. Whether to push the tag
(`git push origin prereg-pilot-1`, which puts a public timestamp on the freeze) is the OWNER's decision: recommended.
If it differs: a lightweight tag is refused by the check (`use an annotated tag`); a tag on a commit that is not an ancestor of HEAD
FAILs. A change after the freeze (preregistration, spec, tasks, scorers, family code, sign-off, the prose design, the ladder file or its script, the canary
spec) is a **new preregistration** (new tag name), never an edit, with the one exception below.
**Amendment of the budget files only.** The gateway configurations, the plans and the price table are hashed too, but they are budget files, not the design.
A budget-only amendment is allowed **before the launch** and **with the OWNER's approval** in three cases: the prices were re-read (0.4) on a later day than the
freeze, a cap is lowered, or trials are dropped (never below the floors of `docs/PREREGISTRATION.md` section 12). Any other change is a new preregistration.
The canary is not a reason for one: it measures no profile, and the plan's cost assumptions stay those of the rehearsal (3.11). The one exception is
3.11: when the estimate re-run with the canary's gateway log refuses because of the canary's largest reservation of one request, that refusal may be
answered by this amendment, and only by lowering a cap or dropping trials; otherwise the pilot is not launched. The canary-stage and
launch-stage preflights need the price table dated that day (`prices.fresh`) and FAIL `prereg.hashes` when it changed since the tag, so a canary or a
launch on a later day than the freeze needs the amendment first (3.2, 4.1). Record it as the freeze was recorded: commit the changed files by name
(`git status --porcelain --untracked-files=no` prints nothing afterwards), run the same `--make-freeze-message` command with the same `--extra` options into
`.scratch/pilot/freeze-a1.txt` (it must print `exit=0`), append the `note` lines of the estimate re-run that day and one `note` line with the reason, then
`git tag -a prereg-pilot-1-a1 -F .scratch/pilot/freeze-a1.txt`. The next amendment is `prereg-pilot-1-a2`, and so on. The latest tag is the **tag in
force**: every later preflight runs with `--freeze-tag <the tag in force>`, and the pilot's authorization names it (4.2). Put every tag and its reason in
the report. Check that only budget lines differ between the tag in force before the amendment and the new one, for example
`diff <(git for-each-ref refs/tags/prereg-pilot-1 --format='%(contents)') <(git for-each-ref refs/tags/prereg-pilot-1-a1 --format='%(contents)')`:
it may show `frozen:`, `value commit` and `note` lines and the `file` lines of the budget files (`gateway-config`, `plan`, `pricing`, `canary-gateway`,
`canary-plan`), and nothing else (not `preregistration`, `signoff`, `design`, `ladder`, `ladder-script`, `canary-spec`, `family`). When the prices were
re-read and every rate was equal, only `as_of` changed, and the `pricing` line is the only `file` line that differs. Dropped trials also change the `spec`
and `value spec_hash` lines and remove the `scorer` and `tree` lines of the dropped tasks; no other `scorer` or `tree` line may differ.
STOP if: the freeze is missing or any hash differs; the freeze-message command did not print `exit=0`; the upper total is above 15 USD (0.7).

**0.12 Run the design-stage preflight.** ASSISTANT
Do: `scripts/pilot_preflight.sh --stage design --rehearsal-dir jobs/local-pilot-1 --concurrency 4`
Expect: no `FAIL`; read every `MANUAL` line (prices read today, preregistration read by the OWNER); `repo.ledger_policy` is `PASS`, because
`/ledger/*` is git-ignored (7.4).
Quote the table in the report. Only now is the OWNER asked to go to the Console. (For pilot-1 that step was already taken: phase 1 was done on
2026-12-13, before phase 0 finished, so after this step pilot-1 goes on with phase 2, and the launch must be on 2026-12-27 at the latest: the calendar at the top.)
STOP if: any `FAIL`.

## Phase 1. Owner setup: the workspace, the limit, the key (OWNER; the ASSISTANT guides with `docs/OWNER_SETUP.md`)

Nothing in this phase can be tested here (no Console, no key): everything is **UNTESTED**; the Console menu names come from
`docs/research/api_costs.md` 2.3 and 4.3 and may differ on the day.

**1.1 A dedicated workspace.** OWNER. Do: Console, create a workspace used for nothing else (GATEWAY.md 12.1: a limit on the default workspace
"might not count or stop some usage"). Expect: an empty workspace. STOP if: it already holds keys or usage.

**1.2 A workspace spend limit equal to the ceiling.** OWNER. Do: Spend limits page, workspace row, monthly limit **17 USD**, save,
reload. Expect: the page shows 17. (Limits are monthly and reset on the 1st: the pilot must end before; `calendar.month` of the
preflight FAILs in the last two days of a month.) STOP if: it does not read 17 after reload.

**1.3 Auto-reload off, balance noted.** OWNER. Do: Billing page: auto-reload **off**; write the credit balance down (number only);
do not top up. Expect: the balance is itself a lifetime ceiling only with auto-reload off (api_costs.md 2.3). STOP if: auto-reload cannot be turned off.

**1.4 Region and tier.** OWNER. Do: workspace default inference region **global** (a US default multiplies every price by 1.1: the
gateway's margin covers it but do not rely on it); read the tier on the Rate limits page and tell the ASSISTANT (an **Evaluation**
tier has unpublished, lower limits and an unpublished monthly cap: start at concurrency 1 or 2). STOP if: the tier is unknown.

**1.5 One key in that workspace.** OWNER. Do: create the API key inside the workspace, named `pilot-1`; the Console shows it once. Expect: a
string `sk-ant-...`. STOP if: the key was created outside the workspace.

**1.6 Hand the key over without chat.** OWNER + ASSISTANT (**UNTESTED**: it needs a real key and the host's secret facility)
*Option A, the secret card.* The ASSISTANT calls its secret-request facility: label "Anthropic API key for pilot-1", reason "dedicated
pilot key; the gateway reads it from a private file", `delivery: "file"` (not a reference: a reference is for tools that
accept it, the gateway reads a file). The OWNER sees a **private card** in the thread with one single-line input; pastes the key
into the input and presses submit; nothing appears in the chat. The ASSISTANT gets a **file path that can be read only inside the
one command that uses it**. That one command installs it (no key on any command line; the only arguments are paths):
```bash
umask 077; mkdir -p ~/.config/cascadebench && chmod 700 ~/.config/cascadebench
cat "<the delivered file path>" > ~/.config/cascadebench/pilot-anthropic.key
chmod 600 ~/.config/cascadebench/pilot-anthropic.key
stat -c '%a %U %s bytes' ~/.config/cascadebench/pilot-anthropic.key        # expect: 600 <user> <n> bytes, never its content
```
Check, without printing: the delivered file is gone or unreadable afterwards (`ls -l` the path; if it still exists and is not
under a private directory, delete it with `shred -u` then `rm -f`); the key is ASCII, 8 to 1,024 printable characters
(the gateway checks and refuses otherwise).
*Option B, the OWNER installs it alone* (the ASSISTANT never sees it; recommended if the owner is at ease with a terminal):
```bash
mkdir -p ~/.config/cascadebench && chmod 700 ~/.config/cascadebench
install -m 600 /dev/null ~/.config/cascadebench/pilot-anthropic.key
nano ~/.config/cascadebench/pilot-anthropic.key        # paste, Ctrl+O, Enter, Ctrl+X
```
Either way: the OWNER clears the Windows clipboard history afterwards (Win+V, "Clear all"). The file must be on the Linux
filesystem, never under `/mnt/c` (modes mean nothing there); `scripts/pilot_preflight.sh` (`key.file`) checks mode, owner,
filesystem and location by `stat` alone.
If it differs: mode other than 600 -> `chmod 600`; an error "accessible to other users" from the gateway means the same.
STOP if: the key was ever shown in the chat, in a command line or in a screenshot (revoke it, phase 8, and start again).

**1.7 The Console record.** OWNER dictates, ASSISTANT writes `ledger/console-record.txt` (an attestation, not a proof; no secret):
```
date: 2026-12-09
workspace_spend_limit_usd: 17
auto_reload: off
inference_geo_default: global
key_used_by: this pilot only
read_by: <initials>
```
Expect: `console.record` `PASS` in `scripts/pilot_preflight.sh --stage canary` (a limit other than 17, auto-reload on, a record older than
14 days all FAIL: rehearsed). Pilot-1's record is dated 2026-12-13, so `console.record` FAILs from 2026-12-28 on, in the canary-stage and the
launch-stage preflights: the launch is on 2026-12-27 at the latest (the calendar at the top).
STOP if: any line cannot be written truthfully.

**1.8 How the OWNER knows the limit works.** OWNER. There is no safe way to prove it by spending 17 USD. Three things stand in for it: the
Spend limits page shows the limit after a reload (1.2); after the canary (3.10) the workspace's usage on that page has moved by the canary's
few cents (the limit counts this key's traffic); and if the limit is ever reached the provider answers HTTP 400 "You have reached your
specified workspace API usage limits", which the gateway recognises and halts on (rehearsed with the fake provider: `provider_account_error`,
phase 5.6). Record the date and the value read.

**1.9 How the key is revoked** (so that the OWNER knows before the first request). OWNER. Console, the workspace's API keys, the pilot key,
delete (or disable). It takes effect at once; the provider then answers 401/403, the gateway halts (`provider_account_error`). This is the
emergency stop of `docs/OWNER_SETUP.md`. STOP if: the OWNER cannot find the control: find it before phase 3.

## Phase 2. The ledger and the authorization (the OWNER types; the ASSISTANT prepares and checks)

The real ledger is `ledger/ledger.jsonl` in the repository: an append-only, hash-chained file with a head anchor
`ledger/ledger.jsonl.head` and a lock file. `cb budget grant` creates the directory if it is missing (checked: mode 755,
files 644). The gateway's own run directory is `ledger/gateway/<experiment>/`. The whole of `ledger/` is git-ignored (`/ledger/*`, line 28 of
`.gitignore`; `git check-ignore -v ledger/console-record.txt` names that line), the ledger files and the gateway's directory alike, so they never show
as untracked files and `git add -A` cannot commit them. They are committed only in 7.4, with `git add -f` and each file by name; never `git add -f` on
the directory (it would take `ledger/gateway/` with its token), and no `git add -A` or `git add ledger` from now on.
No command of the ASSISTANT writes a grant or an authorization; every rehearsal in this document used a temporary ledger.

**2.1 The OWNER opens a terminal.** OWNER. Do: open the Ubuntu (WSL) window; `cd ~/projects/CascadeBench && source scripts/env.sh`.
Expect: the prompt in the repository. STOP if: the OWNER cannot open it (the commands below need a real terminal).

**2.2 The credit grant: exactly the ceiling.** OWNER types, ASSISTANT supplies the line
```bash
cb budget grant --ledger ledger/ledger.jsonl --amount 17 \
  --source "research credits: pilot allocation of the 200 USD total" --ref pilot-credit-2026-12 \
  --instruction "<the owner's own words: I set aside exactly 17 US dollars for the CascadeBench paid pilot; nothing more>" \
  --note "Console workspace spend limit 17 USD set on <date>; Billing balance before the pilot: <number>"
```
Expect (real text, temporary ledger):
```
About to append to .../ledger/ledger.jsonl: GRANT 17 USD, source 'research credits: ...', ref 'pilot-credit-2026-12'
instruction: ...
To confirm, type the grant reference exactly (pilot-credit-2026-12) and press Enter: pilot-credit-2026-12
recorded entry 1 94162bb7c6d16008
```
If it differs: `refused: standard input is not a terminal ...` (exit 3; verified; nothing written) means this is not a terminal;
`refused: the confirmation did not match the grant reference; nothing was written` (exit 3) is a typo, run it again;
`error: LedgerInvariantError: grant ref 'pilot-credit-2026-12' is already recorded; the same credit cannot be granted twice` (exit 1) means it
was done: look at `cb budget status`, do not grant again. The `--instruction` and `--note` texts are stored in the ledger forever and
become public if the ledger is published (7.4): the OWNER writes nothing they would not put on a website.
STOP if: the amount is not exactly 17 (`ledger.grant` of the preflight FAILs for any other grant).

**2.3 The canary's authorization (2 USD).** OWNER types
```bash
cb budget authorize --ledger ledger/ledger.jsonl --experiment pilot-1-canary --limit 2 --approved-by "<owner name or initials>" \
  --instruction "<own words: the supervised canary may spend at most 2 US dollars, part of the 17>" \
  --note "preregistration tag <the tag in force: prereg-pilot-1 or the latest prereg-pilot-1-aN, 0.11>, freeze message sha256 <hash of that tag's message file>"
```
Expect: `About to append ...: AUTHORIZATION of experiment 'pilot-1-canary' up to 2 USD, approved by '...'`, the prompt
`type the experiment name exactly (pilot-1-canary)`, then `recorded entry 2 d99c823fd2f809f1`.
If it differs: as in 2.2. A second authorization for the same name *replaces* the limit; it does not add to it.
STOP if: the limit is not 2.

**2.4 Check and record the head.** ASSISTANT. Do:
```bash
cb budget status --ledger ledger/ledger.jsonl
cb budget verify --ledger ledger/ledger.jsonl
cb budget head --ledger ledger/ledger.jsonl            # the line SEQ:HASH to record (--json for a machine)
mkdir -p ~/pilot-ledger-backup && cp -p ledger/ledger.jsonl ledger/ledger.jsonl.head ~/pilot-ledger-backup/    # a recovery copy outside the repository
```
Expect (the first lines are real text of the rehearsal; `cb budget head` was added afterwards and is covered by `tests/cli/test_cli_budget_ledger_commands.py`):
```
ledger .../ledger.jsonl: 2 entries, head 2 d99c823fd2f809f1, anchored yes
total: granted 17 USD, spent 0, reserved 0, available 17
experiment pilot-1-canary: authorized limit 2, spent 0, reserved 0, headroom 2, available 2, overrun 0
ok
2:d99c823fd2f809f1...                  (`cb budget head`: SEQ:HASH, the full 64-hex hash; write it in the report)
```
Later, `cb budget verify --ledger ledger/ledger.jsonl --expected-head 2:<64 hex>` proves nothing was cut from the end (a head the
ledger does not contain gives `PROBLEM: the expected head records 99999 entries but the ledger holds 373: entries were removed from the end
(truncation)`, exit 1). `--expected-head` takes exactly what `cb budget head` prints: a malformed one (a short hash, upper case) is a
usage error, exit 2, one line `error: --expected-head must be SEQ:HASH, SEQ a whole number and HASH 64 lowercase hex digits ...`
(it used to end in a Python traceback; section 11 item 2). `cb budget head` prints nothing for a ledger that does not verify (exit 1).
Repeat 2.4 at the end of every phase.
STOP if: `verify` does not end in `ok`, or granted is not 17.

**2.5** The pilot's own authorization is recorded only after the canary has passed and been compared with the Console (step 4.2).

## Phase 3. The canary: a supervised, tiny paid test (`docs/GATEWAY.md` section 7 step 9 and section 13 item 14)

Why: the gateway was verified against a fake provider only (GATEWAY.md 14.1). The canary shows, with the **real** provider, that
(a) the free token-count endpoint accepts what the gateway sends and its count is a valid bound, (b) the `usage` object holds only
documented fields (an unknown field halts the gateway: rule G2), (c) the answering model is the requested one, (d) a provider error
body is the shape the gateway books as zero, (e) the spend-limit sentence is recognised, (f) a real LiteLLM/Harbor request is accepted
(its `anthropic-beta` headers are on the allow-list) and the cost of a trial is attributed from the gateway log, (g) the ledger agrees
with the Console. It costs a few cents to about 0.4 USD. Its own ceiling is 2 USD, **counted over the whole ledger** (so repeating the
canary cannot exceed 2 USD in total). Part 1 is the single-request canary; Part 2 is the one-trial smoke test GATEWAY.md 13.14 asks for.

**3.1 The canary files: ready before the freeze (0.11), checked here.** ASSISTANT. There are three files (tested as `rb-sim-canary*` in the rehearsal).
Two of them **already exist and are not overwritten** (the freeze hashes them as `canary-spec` and `canary-gateway`):
* `configs/experiments/pilot-1-canary.toml`: name `pilot-1-canary`; **one** task of the pilot, `c1d1-3-5bcfa099` (one T2 correction); `attempts = 1`,
  `batch_size = 1`; `[retry] max_attempts = 1`, `max_paid_reruns = 0`; `[routes] gateway_port = 18435`, `gateway_config = "../gateway/pilot-1-canary.toml"`,
  `gateway_plan = "../gateway/pilot-1-canary-plan.toml"`; one condition, `haiku-gw` (`anthropic/claude-haiku-5-5` through the gateway, `max_turns = "6"`,
  `enable_summarize = "false"`, `temperature = "provider-default"`, `max_tokens = 8192`).
* `configs/gateway/pilot-1-canary.toml`: `experiment = "pilot-1-canary"`; `ledger = "../../ledger/ledger.jsonl"` (the SAME ledger as the pilot);
  `ceiling_usd = "2"`; `per_request_cap_usd = "0.50"`; `per_session_cap_usd = "1.00"`; `max_uncertain_spend_usd = "0.50"`; `models = ["claude-haiku-5-5"]`
  (pilot-1's one model); `port = 18435` (the pilot's gateway uses it too, never at the same time); `max_output_tokens = 8192` (as the pilot's);
  `max_concurrent = 1`; `max_consecutive_upstream_failures = 3`.

The third file, `configs/gateway/pilot-1-canary-plan.toml`, is **written before the freeze** (0.11) and only **checked here**: at phase 3 it is frozen
(`canary-plan`) and changes only by the amendment of 0.11. For pilot-1 it was written on 2026-12-15. Its token sizes per request are those of the
rehearsal profile (0.6), except `requests` (6 typical, 8 pessimistic: the canary's step limit of 6 and a margin of 2); at 8 requests the pessimistic last prompt
is 31,399 tokens, under the 62,664 of `max_prompt_tokens`, so the sizes are not bounded. `retry_fraction` and `max_retry_fraction` are `"0"`, because the canary spec has
`max_paid_reruns = 0` (no re-run). The file:
```toml
[plan]
name = "pilot-1-canary"
ceiling_usd = "2"
concurrency = 1
retry_fraction = "0"
max_retry_fraction = "0"
per_session_cap_usd = "1"
per_request_cap_usd = "0.50"

[[conditions]]
id = "haiku-gw"
model = "claude-haiku-5-5"
effort = "medium"
trials = 1
max_tokens = 8192
max_prompt_tokens = <the profile's max_prompt_tokens>    # without it the estimate bounds the reservation by the pessimistic shape's largest prompt

[conditions.typical]
requests = 6
# prefix_tokens, tool_result_tokens, output_tokens, uncached_input_tokens: the profile's typical shape (pilot-1: 1484, 998, 811, 150)

[conditions.pessimistic]
requests = 8
# prefix_tokens, tool_result_tokens, output_tokens, uncached_input_tokens: the profile's pessimistic sizes before the bound of 0.6 (pilot-1: 1594, 2433, 1782, 300)
```
Before the freeze (0.11), run `cb gateway estimate --plan configs/gateway/pilot-1-canary-plan.toml` and fill the three `[conditions.cost]` lines of the canary spec from it,
as quoted decimals: `expected_usd` and `upper_usd` from the `haiku-gw` row (with `trials = 1` its `expected` and `upper` are per trial), and `assumption`
naming the plan and the rehearsal profile. Nothing else of the canary spec changes. Pilot-1 (2026-12-15): `VERDICT: OK`, `expected total, with 0 re-runs :
0.004094225 USD`, `upper total, with 0 re-runs : 0.012252105 USD`, `worst-case reservation per request : 0.01978306 USD`; the canary spec's cost lines are
`expected_usd = "0.0041"` and `upper_usd = "0.0123"` (rounded up). At phase 3 only check that this estimate still says `OK`; the canary spec is not
edited after the freeze (0.11). The canary is one short trial and a test of the paid route; it is
**not** a token profile (3.11).
Expect: before phase 2 (no ledger), `cb run configs/experiments/pilot-1-canary.toml --dry-run --concurrency 1` shows the estimate `VERDICT: OK` and
`budget gate: WOULD REFUSE: no ledger given` (exit 0). At phase 3, after 2.3, the same command with `--ledger ledger/ledger.jsonl` ends with
`budget gate: would pass: headroom 2 USD, available <what the ledger has left> USD` and the estimate `VERDICT: OK` (real text, rehearsal:
`ceiling 2 USD; already spent or reserved 0.2477728 USD; remaining 1.7522272 USD` (the rehearsal ledger already held earlier fake spend; on the
real ledger this is 0 and 2) ... `worst-case reservation per request : 0.3104816 USD` ... `largest safe concurrency: 5`). Note that the canary
gateway's ceiling of 2 USD counts **everything on the ledger**: after the pilot has spent money a canary can no longer be run, so the canary comes first.
STOP if: the dry run says `WOULD REFUSE` (before phase 2: for any reason but "no ledger given"), the estimate is not `OK`, or a canary file changed
since the tag in force (`prereg.hashes`, 3.2).

**3.2 Preflight for the canary.** ASSISTANT. Do: `scripts/pilot_preflight.sh --stage canary --rehearsal-dir jobs/local-pilot-1 --concurrency 4 --freeze-tag <the tag in force>`.
**The tag in force.** From the canary stage on, `prices.fresh` FAILs unless `configs/pricing.toml` is dated today, and `prereg.hashes` FAILs if that file
changed since the tag. So when the canary is on a later day than the freeze: re-read the prices that day (0.4) and set `as_of`; make the budget-only
amendment of 0.11 first (commit, freeze message, tag `prereg-pilot-1-a1`; on a further day `prereg-pilot-1-a2`, and so on); then run this preflight
with `--freeze-tag <the tag in force>`, the latest of those tags. On the day of the freeze itself the tag in force is `prereg-pilot-1`.
Expect: no `FAIL` (rehearsal: `no FAIL`), and `spec.dry_run` `MANUAL` because the pilot's own authorization is recorded only at 4.2 (the dry run of the pilot spec
refuses for that one reason, which this stage accepts and no other): `console.record`, `key.file`, `gateway.verify` (canary) `READY`, `ledger.authorization`
`experiment pilot-1-canary is authorized up to 2 USD`, and `isolation.probe`: the probe runs one trial of the first task of the spec, and its verdict holds for the
others because every task has the same image recipe (the Dockerfile without its per-file SHA-256 pins, one line per workspace file, which every instance has of its own, and
`docker-compose.yaml`). `scripts/pilot_preflight.sh --image-recipes <task dir>...` prints the recipe of each task and exits 1 if they are not all the same; `cascade-c1d1` and
`fertilizer-pipeline` share one recipe, and `fertilizer-measurements` has its own (its last RUN differs), so a pool that mixes it with another family has two (probe each). Before 1.4.0 the gate compared whole Dockerfiles, which a pool of several instances does not pass, since each pins its
own files (the check of 1.4.0, ISO-1). STOP if: any `FAIL`.

**3.3 Note the "before" figures.** OWNER tells the ASSISTANT the Billing balance and the workspace's Cost-page total (should be 0) now. Both go in the report.

**3.4 Start the canary gateway.** ASSISTANT. Do (a tmux session outlives the assistant's shell; the gateway reads the key and drops it):
```bash
tmux new-session -d -s cb-canary 'cd ~/projects/CascadeBench && source scripts/env.sh && cb gateway serve --config configs/gateway/pilot-1-canary.toml'
cb gateway status --config configs/gateway/pilot-1-canary.toml        # repeat until it says RUNNING
tmux capture-pane -p -t cb-canary
```
Expect (real text, fake provider):
```
gateway: experiment 'pilot-1-canary', session ea06b47a
gateway: listening on http://127.0.0.1:<port>
gateway: client token file .../ledger/gateway/pilot-1-canary/token (mode 0600; select it by name)
gateway: request log .../requests.jsonl
```
and `ready: yes`. If it differs: `gateway: refusing to start: ...` (exit 2) names the reason (no authorization, ceiling reached, stale prices, key
unreadable or mode not 600); `another gateway already serves experiment ...` means one is already up (`cb gateway status`).
STOP if: it does not start.

**3.5 Part 1: the requests.** ASSISTANT, the OWNER watching. Save the programs of Appendix A.1 and A.2 to `.scratch/pilot/`, then
```bash
RUN=ledger/gateway/pilot-1-canary
python -I .scratch/pilot/canary_request.py --gateway-json $RUN/gateway.json --model claude-haiku-5-5 --max-tokens 32 --session-id canary-a
python -I .scratch/pilot/canary_request.py --gateway-json $RUN/gateway.json --model claude-haiku-5-5 --max-tokens 32 --repeat 400 --session-id canary-b
python -I .scratch/pilot/canary_request.py --gateway-json $RUN/gateway.json --model claude-haiku-5-5 --max-tokens 32 --repeat 400 --session-id canary-b2
python -I .scratch/pilot/canary_request.py --gateway-json $RUN/gateway.json --model claude-haiku-5-5 --max-tokens 16 --temperature 5 --session-id canary-c
```
(`--model claude-haiku-5-5`: the canary gateway's `models` list holds that model only.)
A is the minimum request (a few tokens); B is a realistic prompt size (about 7,000 tokens, with `cache_control`, so a cache write is exercised);
B2 repeats B within five minutes (a cache **read**); C asks for a temperature the provider must reject (the gateway lets it through, because it only
checks that it is a number), which reveals the real error body. **Whether a temperature is rejected depends on the model**: Opus 5.5 rejects any value,
Sonnet 5.5 and Haiku 5.5 any value but their default 1.0, the older models any value outside 0 to 1. C needs a value the model rejects, and `--temperature 5`
is one for all of them; do not change it to 1 for Sonnet 5.5 or Haiku 5.5 (they accept that: `HTTP 200`, tokens spent, no error body to see, and C then fails
its expectation). The pilot itself sends no temperature (`provider-default`, step 0.5), so C is the only request of the canary that carries one. Pilot-1 has one
model, so A, B, B2 and C are made once. Expect (real text of the rehearsal, A, fake provider, whose model was `claude-opus-5-5`; pilot-1's lines name
`claude-haiku-5-5`, and the real `usage` will carry the provider's numbers):
```
POST http://127.0.0.1:18435/v1/messages model=claude-opus-5-5 max_tokens=32 prompt_chars=32 session=canary-a
HTTP 200
  header x-cascadebench-request-id: gw-7a6b4c4c-00000001
{ "content": [{"text": "ok", "type": "text"}], "model": "claude-opus-5-5", "stop_reason": "end_turn", ...
  "usage": {"cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0}, "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0, "input_tokens": 300, "output_tokens": 2, "service_tier": "standard"} }
```
C prints `HTTP 400` and the provider's error JSON (`"type": "error"`, `"error": {"type": "invalid_request_error", ...}`) and exits **1: that is expected**.
The program never prints the gateway's token or the provider key, and sends one request, no retry.
STOP if: A does not answer HTTP 200 with a `usage` object, or any request leaves the gateway in `ready: NO`.

**3.6 Judge Part 1 from the gateway's own log.** ASSISTANT. Do:
`python -I .scratch/pilot/canary_check.py --config configs/gateway/pilot-1-canary.toml --from-line 1 --expect ok,ok,ok,unbilled_error`
Expect (real text, rehearsal, whose model was `claude-opus-5-5`; nothing printed is secret):
```
line 1: gw-7a6b4c4c-00000001 model claude-opus-5-5 outcome ok status 200 refusal None billing exact bound 866 (count_tokens) prompt 300 output 2 reserved 0.0083248 booked 0.00124
  [PASS] HTTP 200 and no refusal
  [PASS] billing is exact (the usage object was complete and modelled)
  [PASS] input bound came from the provider's count endpoint (not the byte fallback)
  [PASS] real prompt tokens 300 are not above the bound 866
         bound / real prompt = 2.89 (the margin is 10 percent + 512 tokens)
  [PASS] booked 0.00124 = actual 0.00124 and within the reservation 0.0083248
line 3: ... outcome unbilled_error status 400 ... booked 0
  [PASS] the provider's error body was recognised and booked as zero
  [PASS] gateway not halted (None)   [PASS] ledger verifies   [PASS] nothing left reserved (reserved 0)
CANARY CHECK: PASS
```
**Pass criteria** (all of them, for every request): HTTP 200 with a `usage` object; `billing = exact`; `input_bound_source = count_tokens` (a `bytes` fallback means the
count endpoint did not accept the request: the bound is then three to four times larger and the gateway will refuse realistic requests as too costly);
the real prompt tokens (input + cache read + cache write) are **not above** `input_bound_tokens` (and for B the ratio bound/real is a modest number, not 1.00: the
margin is 10 percent plus 512 tokens); booked equals the usage priced at the table; the response model is the requested one (or a dated snapshot of it); C is
`unbilled_error` booked at zero; the gateway is not halted; `service_tier` is `standard`. **Fail criteria**: anything else; each has a cause and an action:

| What the check shows | Meaning | Do |
| --- | --- | --- |
| outcome `anomaly`, `reason` says `usage fields ['x']` (rule **G2**) | the provider's `usage` has a field that is not in `KNOWN_USAGE_KEYS` (`bounds.py`); it may be a new billable category. The request was booked at the **full reservation** (phantom money) and the gateway **halted** (`halted.json`; rehearsed: `the response reports unmodelled usage: ["usage fields ['brand_new_billable_thing']"]`, `booked_usd 0.0079728` for an actual `0.00124`) | do **not** restart and carry on. Stop; give the field name to the OWNER and the orchestrator. The fix is a reviewed code change (add the key to `KNOWN_USAGE_KEYS` after reading the provider's documentation and the Console for what the field costs, with a test), then the **canary is repeated**; never set `halt_on_anomaly = false` (GATEWAY.md 13.12). Reconcile the phantom amount later (6.4) |
| `input_bound_source` is `bytes` | the count endpoint refused or failed | STOP: find why (permission, model, field); the pilot must not run on the byte bound |
| real prompt tokens above `input_bound_tokens` | the count undercounted: the premise of the guarantee is broken (GATEWAY.md 14.16) | STOP; do not launch |
| C is `uncertain` or `refused`, not `unbilled_error` | the real error body is not the shape the gateway books as zero | STOP: errors would be booked at the worst case; orchestrator + OWNER decide |
| outcome `refused` with `unsupported_beta` / `unsupported_option` | LiteLLM/Harbor sent something the allow-list refuses | the message names it; adding it to `allowed_betas` is the OWNER's decision, only after checking it does not change prices |
| outcome `refused` with `unsupported_version` | LiteLLM/Harbor sent an `anthropic-version` other than 2023-06-01 (a newer LiteLLM) | STOP: every bound of the gateway was checked against 2023-06-01 only; listing another version in `allowed_anthropic_versions` is the OWNER's decision, after the orchestrator has read what that version changes (GATEWAY.md 5.1) and the canary is repeated |
| outcome `provider_account_error` | the key, the workspace limit or the balance | OWNER checks the Console; the gateway halted |
| a different model in the response | an alias or a different model answered | anomaly: halts; STOP |

**First contact: record these too (they are not pass/fail, `docs/GATEWAY.md` 7.1).** ASSISTANT writes them in the canary report beside the spent amount (3.8), for every model:
(1) whether answers carry `thinking` blocks and how much of `usage.output_tokens` is not visible text (adaptive thinking is on by default with the Claude 5.5 models;
its tokens are billed as output and count against `max_tokens`), and every `stop_reason` seen: a `max_tokens` among them means the pilot's `max_tokens` is too small;
(2) the effort in force (the provider's default differs: Haiku 5.5 medium, Sonnet 5.5 high, Opus 5.5 medium, which confounds a comparison of models) and whether the
condition sets one; (3) the exact keys of `usage` as the provider sent them (an unknown key halts the gateway: the first row of the table above);
(4) the settings the spec leaves to the provider (temperature `provider-default`, effort, `max_tokens`, `max_turns`, summarisation). The preregistration must state the
settings the pilot uses, and a value that the canary contradicts is a STOP for the OWNER and the orchestrator, not a silent edit.

**3.7 Part 2: one real Terminus-2 trial.** OWNER types the launch; ASSISTANT prepares and checks
Do: dry run first (`cb run configs/experiments/pilot-1-canary.toml --dry-run --ledger ledger/ledger.jsonl --concurrency 1`), then the OWNER, in their terminal:
```bash
cb run configs/experiments/pilot-1-canary.toml --ledger ledger/ledger.jsonl --concurrency 1
```
The program prints the plan and the cost, then `This launches PAID trials of 'pilot-1-canary'; reserved upper estimate ... USD.` and
`To confirm, type the experiment name exactly (pilot-1-canary) and press Enter:`. The OWNER types `pilot-1-canary`.
Expect (rehearsal against the fake provider, 1 trial): `[..] batch pilot-1-canary-b0001: 1 task(s) x 1 condition(s), -n 1`, then
`complete: every unit has its accepted result`, exit 0. The row in `jobs/pilot-1-canary/results.jsonl` has `"cost_source": "gateway_log"`,
`"gateway_attributed": true`, `"gateway_requests": N`, `cost_usd` equal to the ledger's spend for that trial and `harbor_cost_usd` beside it.
If it differs: `refused: gateway setup: ...` / `gateway not available: ...` (exit 3 / 4) name the file or the missing gateway; a refusal code in
the trial's exception (`[unsupported_beta]`, `[max_tokens_over_limit]`, `[request_too_costly]` ...) is in `canary_check.py`'s FAIL list (3.6): run it again
with `--from-line` at the trial's first log line. The trial's *reward* does not matter here (this tests plumbing); a trial that ends
`AuthenticationError` or `BadRequestError` does.
STOP if: the trial's cost is not attributed (`gateway_attributed false`), a refusal or an anomaly appears, or the trial cost more than the canary's plan said by a factor of 2.

**3.8 Stop the canary gateway and record the figures.** ASSISTANT. Do:
```bash
kill -TERM "$(python -I -c 'import json; print(json.load(open("ledger/gateway/pilot-1-canary/gateway.json"))["pid"])')"
cb gateway status --config configs/gateway/pilot-1-canary.toml        # until: gateway not running
cb budget status --ledger ledger/ledger.jsonl
cb budget head --ledger ledger/ledger.jsonl
```
Expect: the process ends; the tmux session ends with it; the gateway prints `gateway: SIGTERM received; the requests in flight were settled or booked at their worst case`
and `gateway: stopped` and exits **0**; `gateway.json` is removed; status says `not running` with `reserved 0`. (Rehearsed on 2026-12-08 *before* the fix of section 11
item 3, when the same stop ended with exit status 143, no `gateway: stopped` line and a stale `gateway.json`: the signal was re-raised after the graceful shutdown. The fixed
behaviour is covered by `tests/gateway/test_graceful_stop.py`, with a real `serve` subprocess and the fake provider; it was not rehearsed against Docker or a provider.)
A SIGKILL is not a stop: the status file stays (stale, the next start rewrites it) and `reserved` stays above 0 until `cb gateway recover`.
Write in the report: the spent amount and the head. STOP if: `reserved` is not 0 after the stop (`cb gateway recover` books it as spent, 5.7).

**3.9 Wait 4 to 24 hours.** Nothing runs. The provider's billing data is complete only after that (api_costs.md 4.4). The OWNER may leave.

**3.10 Compare with the Console.** OWNER reads, ASSISTANT computes. OWNER: on the Console, for the workspace and the canary day: the **Cost** page total in USD; the **Usage** page tokens
per model and kind; the **Billing** balance now (before minus now should equal the Cost total). ASSISTANT (the read-only comparison; it writes nothing and asks nothing):
```bash
cb budget reconcile --ledger ledger/ledger.jsonl --compare --console-cost <Cost page total in USD> \
  --console-input-tokens <Usage page uncached input tokens> --console-output-tokens <Usage page output tokens> \
  --request-log ledger/gateway/pilot-1-canary/requests.jsonl        # [--model claude-haiku-5-5] when the Usage page is read per model
```
Expect (real text, on a temporary ledger with the Console equal to the ledger; the rehearsal of 2026-12-08 used the helper program that this command replaces, with the same rules):
`scope: the whole ledger`, `the ledger records 0.0342 USD spent (spends 0.0342 + adjustments 0), of which PHANTOM (booked at a worst case) 0.03 USD`, `the Console says 0.0342 USD (tolerance 0.02 USD)`,
`difference Console - ledger: +0 USD`, the tokens of the requests the ledger booked from the provider's own usage against the Usage page (`input: ledger 300, Console 300: match (equal)`; they must be equal **exactly**),
`gateway: 4 spend(s) in the ledger (0.0342 USD), 4 booked request(s) in the request log (0.0342 USD); rejected and booked as zero 0; booked as uncertain or anomalous 1`
and `VERDICT OK: the Console is within the ledger's range ...` (exit 0). For the canary the tolerance is 0.02 USD.
If it differs: `VERDICT OVER` (the provider charged more than the ledger holds), `UNDER`, `TOKENS_DIFFER` or `LOG_DIFFERS` (exit 1): see 6.4; the canary has not passed.
STOP if: not `OK`, or the token counts of the exactly-billed requests differ from the Usage page by even one token without an explanation.

**3.11 Write the canary record.** ASSISTANT (the figures come from 3.6 and 3.10), `ledger/canary-record.txt`:
```
canary_date: <the canary's date, YYYY-MM-DD>
canary_check: PASS
console_compared: yes
console_delta_usd: 0.00
models_checked: claude-haiku-5-5
```
Expect: `canary.record` is `PASS` in the launch-stage preflight only if the date is at least one day old (`the canary is less than a day old: the Console comparison needs
4 to 24 hours` otherwise), the delta at most 0.02 USD, and `models_checked` covers every model of the pilot's gateway configuration (for pilot-1, `claude-haiku-5-5`).
Then re-run the estimate with the canary's gateway log: `cb gateway estimate --plan configs/gateway/pilot-1-plan.toml --ledger ledger/ledger.jsonl --gateway-log ledger/gateway/pilot-1-canary/requests.jsonl`.
The log adds only one thing: the largest reservation of one request per model, which the estimate uses only when it is above the reservation of its own formula
(`reservations_from_gateway_log` in `src/cascadebench/gateway/estimate.py`). The canary measures no profile: the plan's cost assumptions stay those of the
rehearsal profile (0.6), and nothing of the plan is changed because of the canary unless that reservation makes the estimate refuse. If it does (the verdict is
not `OK`), STOP: only a budget-only amendment of 0.11 that lowers a cap or drops trials may answer it, with the OWNER's approval; anything else is a new
preregistration, or the pilot is not launched. The first measured
per-trial costs come from the first batch of the paid run (`--results-dir`, 4.9).
Nothing else is sized after the canary. Until 2026-12-15 this step also sized the dearer model's subset (the OWNER's checklist answer I). On 2026-12-15, before the freeze, the
dearer model was dropped instead (descope step (2) of `docs/PREREGISTRATION.md` section 12, decided by the assistant under the OWNER's delegation). The reasons are in its 2.4:
the cost, and that a spec runs every condition on every task, so a subset for one model needed either a change to the runner or a spec of its own, a second experiment, while the
OWNER's authorisation covers one experiment, the preregistered design whose fingerprint is shown (`docs/OWNER_SETUP.md`). The pilot is Haiku 5.5 on the whole design, in the one
spec `configs/experiments/pilot-1.toml`; after the canary only the budget files may change, as the amendment of 0.11.
STOP if: any item of 3.6 or 3.10 failed: after the cause is fixed, repeat from 3.1 (the 2 USD ceiling is cumulative). STOP if: the estimate with the
canary's log is not `OK` because of the canary's largest reservation of one request: answer it only by the amendment of 0.11 (a lower cap or dropped
trials, with the OWNER's approval), or do not launch.

## Phase 4. Launch (the first paid trials of the pilot)

**4.0 What a trial is (the cells of the engine, M4c-06).** Every attempt is a fresh container and a fresh agent conversation, by Harbor's design of a trial: a trial is one (task, condition, attempt), and Harbor (0.28.0) creates a new agent for every trial with the session id `<trial name>__agent` (`harbor/trial/trial.py`, `Trial._init_agent`) and a compose project of its own, whether the job is new or resumed (`docs/ENGINE.md` 17.3). The runner adds fresh Harbor batches, never one resumed in place (`docs/RUNNER.md` section 5.1, for operational reasons), and the isolation overlay with `network_mode: none`. At run time the gateway checks the session keys: two trials of a batch that recorded the same key get no attribution (`gateway.session_collision`), and a trial that spent tokens without attribution stops the run after its batch (`gateway.unattributed_trial`, `run.attribution_stop`). The arms of one matched trio (the correction, its control and the clean instance) are three separate trials; matched CSVs and transcripts never reach an agent, so an agent cannot compare its instance with another arm's. What an agent can read is the tree `environment/workspace/` of its own task (no seed, no `tests/`, no `solution/`); `tests/generate/test_engine_arm_isolation.py` checks that tree for every arm of the trios it renders. The tests of the run itself check text only (the documents and the runner's docstring), so the gateway's events are the evidence of a run: they belong in the report. If a launch ever resumes a job, reuses a container or runs two arms in one conversation, or the gateway logs `gateway.session_collision`, that is a defect of the run: STOP and report it, do not fix it on the spot.

**4.1 The launch-stage preflight, before the authorization.** ASSISTANT. Do (the same day as the launch; `--expected-head` is the head recorded in 3.8):
```bash
scripts/pilot_preflight.sh --stage launch --rehearsal-dir jobs/local-pilot-1 --concurrency 4 --expected-head <SEQ:64-hex> --freeze-tag <the tag in force>
```
The rule of 3.2 holds here too: `prices.fresh` FAILs unless the price table is dated today, and `prereg.hashes` FAILs if it changed since the tag. The
launch is at least one day after the canary (`canary.record`), so it is always on a later day than the freeze: re-read the prices that day (0.4), set
`as_of`, make the budget-only amendment of 0.11 first (the next tag, `prereg-pilot-1-a1` or `-a2` ...), and pass that tag, the tag in force, as `--freeze-tag`.
Expect: **no `FAIL` except the three that need the pilot's own authorization**, which the OWNER has not given yet: `ledger.authorization` (`no authorization is recorded for experiment pilot-1`), `gateway.verify` (`NOT READY`) and
`spec.dry_run` (`budget gate: WOULD REFUSE: no authorization is on record`). Everything else is `PASS` (`isolation.probe` too: the probe of the first task and one image recipe for every task, 3.2); the `MANUAL` lines are the ones only a person can settle: the price table read today (0.4), the preregistration read by the OWNER,
the key that never appeared in chat, the OWNER present for the launch and the first hour. Quote the table in the report.
STOP if: any other `FAIL`: nothing is authorized while the gate has a failure it can name.

**4.2 The pilot's authorization.** OWNER types, only now:
```bash
cb budget authorize --ledger ledger/ledger.jsonl --experiment pilot-1 --limit 17 --approved-by "<owner name or initials>" \
  --instruction "<own words: the preregistered pilot may spend at most 17 US dollars in total, the canary included>" \
  --note "frozen design: tag <the tag in force: prereg-pilot-1 or the latest prereg-pilot-1-aN>, spec hash <64 hex>; canary passed on <date>; Console limit 17 USD"
```
The tag named is the one the preflight of 4.1 ran with (`--freeze-tag`).
Expect: `AUTHORIZATION of experiment 'pilot-1' up to 17 USD`, the typed confirmation `pilot-1`, `recorded entry N ...`. The limit is per experiment; the **ceiling of 17 USD is
the gateway's and covers the whole ledger**, canary included, so the pilot can spend at most 17 USD minus what the canary spent.
STOP if: the limit is not 17.

**4.3 The gate again, then record the head.** ASSISTANT. Re-run the command of 4.1: **no `FAIL` at all** now (rehearsal in the simulated ready state, tests, Docker test and isolation probe included: `PASS` for 33 checks, `MANUAL` for 6, section 12;
the script takes about five minutes). This is the single gate: there is no waiver for a `FAIL`. Then as 2.4 (`cb budget verify`, `cb budget head`, the copy to `~/pilot-ledger-backup/`) and write `SEQ:HASH` in the report.
STOP if: any `FAIL`.

**4.4 Start the pilot's gateway.** ASSISTANT. Do:
```bash
mkdir -p ledger/gateway
tmux new-session -d -s cb-gateway 'cd ~/projects/CascadeBench && source scripts/env.sh && cb gateway serve --config configs/gateway/pilot-1.toml 2>&1 | tee -a ledger/gateway/pilot-1.serve.log'
cb gateway status --config configs/gateway/pilot-1.toml            # until RUNNING and ready
```
Expect (real text, fake provider):
```
experiment 'rb-sim': gateway RUNNING
  pid 32086, session ea06b47a, port 18435
  ceiling 17 USD | spent 0.2477728 | reserved 0 | left under ceiling 16.7522272
  authorization for this experiment: 17 USD
  ready: yes
  per-session cap 4.00 USD: 15 session(s) seen, 0 stopped by their own cap
```
A new token is written at every start (`ledger/gateway/pilot-1/token`, mode 600): a Harbor started earlier must be restarted. The session ends by itself when the gateway exits.
If it differs: `gateway: refusing to start: ...` (exit 2) names why. `GET http://127.0.0.1:18435/_cb/health` answers `{"ok": true, "halted": false}` without a token.
STOP if: `ready: NO`, or a warning that open reservations of an ended session exist (5.7 first).

**4.5 Set the watch baseline.** ASSISTANT. Save Appendix A.4 to `.scratch/pilot/watch_once.py`, then
```bash
python -I .scratch/pilot/watch_once.py --config configs/gateway/pilot-1.toml --run-dir jobs/pilot-1 --state .scratch/pilot/watch.state --expected-per-trial <expected USD of the plan>
```
Expect: `runner: no run directory yet`; any old refusal counts of an earlier gateway session are reported once as "new": this first look only sets the baseline; the
alerts of the next looks are about what changed since. (The look prints no secret; its exit status is 1 if there is any `ALERT`.)

**4.6 Harbor's own view of the credentials** (GATEWAY.md 13.5). ASSISTANT. Save Appendix A.6 to `.scratch/pilot/harbor_config_dump.py`. Do (nothing runs, no container starts; the token goes from its 0600 file into a 0600 env file, never onto a command line):
```bash
umask 077; mkdir -p .scratch/pilot/hd && chmod 700 .scratch/pilot/hd
python -I .scratch/pilot/harbor_config_dump.py configs/experiments/pilot-1.toml .scratch/pilot/hd/batch1.harbor-config.json ledger/ledger.jsonl .scratch/pilot/hd/jobs
printf 'CB_GATEWAY_TOKEN=%s\n' "$(cat ledger/gateway/pilot-1/token)" > .scratch/pilot/hd/token.env
bash scripts/with_experiment_env.sh --tmpdir .scratch/pilot/tmp --env-file .scratch/pilot/hd/token.env --allow CB_GATEWAY_TOKEN \
  harbor run -c .scratch/pilot/hd/batch1.harbor-config.json --dry-run > .scratch/pilot/hd/dry.txt 2>&1; echo "exit=$?"
rm -f .scratch/pilot/hd/token.env; grep -c 'cbgw-' .scratch/pilot/hd/dry.txt        # expect 0: the token is never printed
sed -n '/terminus-2 agent auth resolution/,$p' .scratch/pilot/hd/dry.txt
```
(Use `bash scripts/with_experiment_env.sh`: the file has no execute bit, so the form `scripts/with_experiment_env.sh` in `docs/RUNNER.md` 7.3 gives `Permission denied`.)
Expect (real text, rehearsal): `exit=0`, `0`, and
```
 Endpoint            │ http://127.0.0.1:18435
 API key precedence  │ 1. --api-key-name CB_GATEWAY_TOKEN — selected (********2oLI)
                     │ 2. --ae ANTHROPIC_API_KEY — not set      3. --ae OPENAI_API_KEY — not set
                     │ 4. ambient ANTHROPIC_API_KEY — not set   5. ambient OPENAI_API_KEY — not set
 Base URL precedence │ 1. --base-url — selected (http://127.0.0.1:18435)     2. to 9.: every other source — not set
                     │ 10. Default base URL — not selected (https://api.anthropic.com)
Dry run OK — 6 trial(s); nothing was run.
```
The four characters after the asterisks are the **gateway token's**, never the provider key's. The generated config also shows (`harbor_config_dump.py`): `model_api_key_name` `CB_GATEWAY_TOKEN`,
`base_url` the gateway, kwargs `llm_call_kwargs {"max_tokens": N}`, `session_id_headers ["X-Session-ID"]`, `record_terminal_session false`, and `env` overrides emptying `CLAUDE_CODE_OAUTH_TOKEN` and `ANTHROPIC_AUTH_TOKEN`.
STOP if: the table selects anything but `CB_GATEWAY_TOKEN` and `--base-url`, any ambient row is set, or a token fragment is printed.

**4.7 Choose the concurrency** (the number of trials at once, Harbor `-n`; decided in the plan, the gateway configuration and the launch command, all the same number).
Each Terminus-2 trial has at most one model request in flight, so the money held in flight is at most `concurrency x worst-case reservation per request`. Take the **smallest** of:
(1) the estimate's `largest safe concurrency` (it makes `concurrency x reservation` fit the remaining ceiling; 23 in the rehearsal plan), halved for margin;
(2) the gateway's `max_concurrent` (extra trials would wait for a slot: set `max_concurrent` equal to the launch concurrency; the preflight FAILs a launch above it);
(3) what the account's tier allows (read on the Rate limits page in 1.4; an unknown or **Evaluation** tier: 1 or 2; at the Start tier 4 to 8 trials are comfortably inside the limits, api_costs.md 2.4);
(4) what this workstation was profiled for (`concurrency.trials` in `configs/default.toml`, 4 today; re-verify on real tasks, RESEARCH_SPECIFICATION.md 9).
For a 17 USD pilot **2** was the recommendation of 2026-12-08. **Pilot-1 uses 4** (2026-12-15, the assistant under the OWNER's delegation; `docs/PREREGISTRATION.md` 2.2): the account is at the
Start tier (Haiku 5.5: 4,000 requests, 2,000,000 input tokens and 400,000 output tokens per minute) and the workstation profile is 4; it still has to pass (1) and (2): the estimate's
largest safe concurrency, halved, must be at least 4, and the gateway's `max_concurrent` is 4. It is constant for the whole run (the preregistration says so; changing it between batches changes
the rate-limit exposure of the conditions). The first batch is observed alone by stopping after it (`--max-batches 1`), not by running it slower. The preflight compares the launch number with the plan's, the gateway's and the largest safe one (`spec.concurrency`; rehearsed: 4 against a plan for 2 FAILs).

**4.8 The OWNER starts the first batch.** OWNER types; ASSISTANT watches. Do (in a WSL terminal; `tmux new -s pilot` first so that closing the window does not stop it):
```bash
cd ~/projects/CascadeBench && source scripts/env.sh
cb run configs/experiments/pilot-1.toml --ledger ledger/ledger.jsonl --concurrency 4 --max-batches 1
```
Expect (rehearsal text; the names are the rehearsal's): the plan, the gateway estimate with `VERDICT: OK` (its first line says `made for the trials still to run (...) at concurrency 2 (--concurrency)`), `budget gate: would pass: headroom 17 USD, available ...`, then
```
This launches PAID trials of 'pilot-1' through the gateway; upper estimate ... USD, checked against the authorization only: the runner reserves nothing, the gateway reserves every request itself against its ceiling.
To confirm, type the experiment name exactly (pilot-1) and press Enter: pilot-1
[01:08:41] marked 2 instance(s) used (paid run)
[01:08:41] batch pilot-1-b0001: 2 task(s) x 3 condition(s), -n 2
...
INCOMPLETE (max_batches=1 reached); continue with: cb resume jobs/pilot-1        (exit 4)
```
(The rehearsal printed `reserved upper estimate ... USD.` here, which was wrong for the gateway route: the runner reserves nothing, the gateway reserves per request; the figure is only the authorization-headroom check. Fixed, section 11 item 7: the direct route keeps `reserved upper estimate` because it does reserve, and what must be typed is the same on both.) The run directory is
`jobs/pilot-1/`. If it is refused: `refused: experiment ... give --ledger PATH` (exit 3, no ledger), `refused: standard input is not a terminal` (exit 3: not a terminal), `refused: gateway setup: ...`,
`refused: budget gate: WOULD REFUSE: ...` (exit 3, nothing written) or `INCOMPLETE (gateway not available: ...)` (exit 4): read the text, fix the cause, never lower a rail.
(The `marked ... used` line is not in the rehearsal's text: it was added on 2026-12-08, `docs/RUNNER.md` 7.6. The runner marks **every** generated instance of the pilot used, in its output root, after the first batch passed the
budget gates and before anything is launched or spent; nobody marks instances by hand any more, and B07 then finds them marked. `refused: used-markers: ...` (exit 3, nothing launched or spent) means an instance is outside its
output root, changed since the run's snapshot, or is already marked with other bytes: never regenerate or edit a pilot instance; find out what changed.)
(Free disk space: no batch starts, and a running one is stopped as by `cb stop`, while the run directory's file system or `/mnt/c` has less than `[limits] min_free_disk_gib` free, default 20 GiB (`docs/RUNNER.md` 5.6): the run
ends with exit 5, `STOPPED, DISK SPACE LOW (disk space low: ...)`. Check `df -h . /mnt/c` before 4.8.)
STOP if: any refusal you do not understand; the confirmation is typed by anyone but the OWNER.

**4.9 Review the first batch before more money is spent.** ASSISTANT, with the OWNER told the numbers. Do:
```bash
python -I .scratch/pilot/watch_once.py --config configs/gateway/pilot-1.toml --run-dir jobs/pilot-1 --state .scratch/pilot/watch.state --expected-per-trial <USD>
cb status jobs/pilot-1
cb budget head --ledger ledger/ledger.jsonl
cb gateway estimate --plan configs/gateway/pilot-1-plan.toml --ledger ledger/ledger.jsonl --results-dir jobs/pilot-1 --gateway-log ledger/gateway/pilot-1/requests.jsonl
```
(The check that every spend the gateway booked is in its request log with the same amount, and the reverse, is `cb budget reconcile --compare --request-log ledger/gateway/pilot-1/requests.jsonl ...` with
the Console figures of 6.4; before the Console is read, `watch_once.py` prints the same ledger-vs-log line at every look.)
Expect (rehearsal after a first batch of 6 units): `runner: units 12: done 6 ... accepted statuses {'VALID': 6}`; `finished gateway trials: 2, mean cost 0.0149 USD (expected 0.40, the runner halts at 2x)`;
`gateway: 169 spend(s) in the ledger, 169 booked request(s) in the log (0.20956 vs 0.20956 USD)` (equal); the estimate on **measured** costs
(`pilot-based estimate`, with the note `the 0.9 quantile is the largest of only 4 observation(s)`).
Check, and write down: every gateway row has `cost_source gateway_log` and `gateway_attributed true` (`jobs/pilot-1/results.jsonl`); mean cost per trial against the plan's expected and upper;
the largest `committed` of any trial against the cap; no `uncertain`, `anomaly` or `refused` outcome; the ledger and the log agree; `cb gateway status` shows `reserved 0` between batches;
the projected total (spent so far + remaining trials x measured mean x 1.3) is at most 17 USD.
If it differs: a trial that spent tokens but has no log line stops the run by itself (`gateway attribution stop`, 9 B6); a mean above `halt_factor` times the plan stops it too
(the halting rule, 5.3). The default factor is 2; **pilot-1's spec sets `halt_factor = "6"`**, so its run halts when the finished paid trials cost more than 6 x the expected
0.0073 USD per trial, about the plan's pessimistic 0.045. `watch_once.py` says `the runner halts at 2x` and raises its `ALERT` at twice the `--expected-per-trial` (0.0073 for
pilot-1) whatever the spec sets: for pilot-1 that alert is an early warning to review the costs, not the runner's halt.
STOP if: any item fails, or the projection exceeds the ceiling: the OWNER decides whether to go on (never by raising anything).

**4.10 Continue.** OWNER types (the confirmation is asked again, by design):
```bash
cb resume jobs/pilot-1 --ledger ledger/ledger.jsonl --concurrency 4 --max-batches 2
```
`--max-batches N` ends the invocation between batches (exit 4) so that every pause is cheap; repeat 4.9 after each. Without `--max-batches` the run goes on to the end (exit 0, `complete: every unit has its accepted result`).
Stopping **between** batches costs nothing; stopping **inside** a batch cancels paid trials (5.2).

**4.11 The cadence of checks** (each check is one `watch_once.py` call, about a second; it needs no lock and no network):

| When | How often | Looks at |
| --- | --- | --- |
| the first batch | every 2 to 5 minutes, and at its end the full review of 4.9 | `ready`, new refusals, the largest trial, the ledger-vs-log line, the age of the last request |
| the first hour | every 10 minutes | the same, and the Console is open in front of the OWNER |
| later | every 20 to 30 minutes, and at every batch end | the same; the mean cost per finished trial against the plan |
| any `ALERT` | at once | follow 5 |
| the OWNER | at the end of every batch, the Console's Cost page for the workspace | it must not exceed the ledger's spent (a first, rough reconciliation, 6.3 and 6.4; the Console is complete only hours later, so a figure **below** the ledger proves nothing yet) |

`watch_once.py` prints one line per fact and starts a line with `ALERT` when: the gateway is not ready or is halted; a stop-class refusal code appeared in the running gateway session since the last look (from `log.refusals_this_session`,
never from the cumulative `log.refusals`, which still holds the sessions that are over after a restart; `ceiling_exhausted`, `authorization_exhausted`,
`grant_exhausted`, `authorization_revoked`, `halted`, `provider_account_error`, `request_too_costly`, ...); an `uncertain` or `anomaly` request appeared; the ledger says the experiment spent a different amount than the
request log booked; the open reservations exceed `max_concurrent x per_request_cap`; a trial is at 75 percent of its cap; no model request for more than ten minutes while a batch is open (a stuck trial); the mean cost of
finished trials is above twice the expected (for pilot-1 an early warning: its runner halts at 6 x, 5.3); the ledger or the runner is damaged. The harness has no foreground `sleep`: the ASSISTANT uses its own timer or loop facility between looks, not a `sleep` loop in a command.

## Phase 5. Stopping

**The order, whatever the reason, when money may be leaking:** (1) the OWNER deletes the key in the Console; (2) `cb stop jobs/pilot-1`; (3) SIGTERM the gateway; (4) revoke the authorization; (5) `cb gateway recover`; (6) record the head.
When money is *not* leaking (a planned or a cosmetic stop) only (2), (3) and (6) apply. The commands, all rehearsed against the fake provider:

| Step | Command (ASSISTANT unless said) | Real result |
| --- | --- | --- |
| stop the runner, gently | `cb stop jobs/pilot-1` (`--no-wait` to return at once) | `stop requested for runner pid N` then `runner exited; continue with: cb resume ...`; the run ends with exit 4 and `INCOMPLETE (stop requested)`; Ctrl-C in the OWNER's terminal does the same; never `kill -9` |
| stop the gateway | `kill -TERM "$(python -I -c 'import json; print(json.load(open("ledger/gateway/pilot-1/gateway.json"))["pid"])')"` (Ctrl-C in its own terminal is the same) | settles in-flight requests (up to `shutdown_grace_s`; the rest is booked at its worst case), prints `gateway: SIGTERM received; ...` and `gateway: stopped`, **exits 0** and removes `gateway.json`; `cb gateway status` says `not running` and `reserved 0`. (Rehearsed before the fix of section 11 item 3, when it exited 143 without the `gateway: stopped` line and left `gateway.json`; now covered by `tests/gateway/test_graceful_stop.py`.) A SIGKILL is not a stop: `cb gateway recover` |
| revoke the authorization | `cb budget revoke --ledger ledger/ledger.jsonl --experiment pilot-1 --reason "<why>"` | one appended, hash-chained entry (limit 0): `recorded entry N ...: the authorization of experiment 'pilot-1' is revoked (was 17 USD, now 0)`, then the spent and reserved amounts; the gateway refuses every later request `[authorization_revoked]` at once (it keeps running); `cb status` of the stopped run shows the unit pending; `cb resume` is refused: `budget gate: WOULD REFUSE: the authorization for experiment 'pilot-1' has a limit of 0 USD (revoked)`. It can only stop spending: **no confirmation is asked, no terminal is needed**, and the ASSISTANT may do it on its own initiative and tells the OWNER at once (a name with no authorization on the ledger is refused with the names that have one, and writes nothing; revoking twice writes one entry). Re-authorizing is the OWNER's typed command (`cb budget authorize`) |
| book a dead session's reservations | `cb gateway recover --config configs/gateway/pilot-1.toml` | `booked 1 open reservation(s) as spent: 0.0977328 USD` and a line per unit; a second run books 0 |

**5.1 Normal completion.** The run ends with exit 0, `complete: every unit has its accepted result`, `next: cb analyze ...`. SIGTERM the gateway, record the head and the spent amount, copy the ledger, go to phase 6.

**5.2 A planned stop.** `cb stop jobs/pilot-1`. A stop **inside** a batch cancels the in-flight trials (`CANCELLED`, one SIGINT to Harbor; rehearsed with one request in flight: reserved fell back to 0, the cancelled trial counted as a paid failure); the unit is
re-run once on `cb resume` (`retry.max_paid_reruns = 1`) and costs again. Prefer to end invocations between batches with `--max-batches`. To continue: the OWNER types `cb resume jobs/pilot-1 --ledger ledger/ledger.jsonl --concurrency 4` (the confirmation again).

**5.3 The runner's halting rule.** After at least `halt_min_completed` (3) paid trials with a booked cost, if the actual spend exceeds `halt_factor` (2 by default) times their expected cost, no further paid batch starts (`stop_reason` "budget halting rule: actual spend ... exceeds 2 x the expected ...", event
`budget.halted`; `resume` halts again). **Pilot-1's spec sets `halt_factor = "6"`** (its `[limits]`): its expected cost per trial (`expected_usd = "0.0073"`) comes from a local model's profile, so the run halts when the
finished paid trials cost more than 6 x that, about the plan's pessimistic trial (`upper_usd = "0.045"`), and the `stop_reason` then says `6 x the expected` (on the gateway route, pilot-1's, it begins `budget halting rule (gateway trials):`). It is checked between batches only. Do: run 4.9, tell the OWNER. Continuing needs the OWNER's decision to change `[limits]` in the spec (not part of the spec hash) and run the same run directory again
(`docs/RUNNER.md` 2; **UNTESTED** from the command line): the default answer is to stop and report.

**5.4 A budget stop.** A trial refused by the gateway with a final code ends the run: `budget stop: the gateway refused 1 trial(s) [authorization_revoked]: fertilizer-0-d66a8cec/opus-gw/a0. Nothing was retried and no unit was counted as failed; the units stay pending.`
(real text of the rehearsal, exit 4; pilot-1's condition is `haiku-gw`). The codes that mean "stop the run": `ceiling_exhausted`, `authorization_exhausted`, `grant_exhausted`, `no_authorization`, `authorization_revoked`, `request_limit`, `request_too_costly`, `halted`, `shutting_down`,
`ledger_unverifiable`, `ledger_unavailable`, `internal_error`, `stale_prices`, `provider_account_error`, and any other final refusal or one nobody knows (fail closed). Do: `cb gateway status --config configs/gateway/pilot-1.toml`, read `halted.json`,
tell the OWNER. Nobody raises the ceiling or the authorization to make the run go on; a larger spend is a new decision of the OWNER for the other 183 USD.

**5.5 The per-trial cap (`session_cap_exceeded`).** Not a stop: that trial used its whole allowance (`per_session_cap_usd`), is scored as a **failed** trial with reward 0, flagged `trial_cap_exceeded`, never retried, and the run goes on
(`docs/ERROR_POLICY.md` section 6). Count them at every look (`sessions_refused_for_cap` of `cb gateway status --json`). If more than one trial in ten hits the cap, stop between batches and tell the OWNER: the plan's shape is wrong.

**5.6 A provider account error** (the Console limit was reached, the credit is gone, the tier's monthly spend cap was reached, or the key was rejected, HTTP 400, 429 or 401/403). The gateway **halts at once** and the log line says `provider_account_error`; the trial itself sees the provider's own error.
Rehearsed with the documented sentence: the next request is refused `[halted]: the gateway stopped admitting requests: the provider reports that the account's spend limit is reached or its credit is exhausted (HTTP 400); raise the limit or add credit, then restart the gateway`;
`halted.json` holds `halted_at`, `reason`, `session`; `cb gateway status` prints `HALTED at ...`; `GET /_cb/health` says `"halted": true`; the process keeps running and **keeps refusing**, a start clears the halt (it is the person's decision to continue).
Do: the OWNER reads the Console. If the workspace limit (17 USD) is reached while the ledger shows much less, the Console and the ledger disagree: do not raise the limit; go to 6.3 and 6.4 and treat it as an incident. A rejected key means someone revoked it: ask who.
(The tier's monthly spend cap answers HTTP 429 with `error.details.error_code: "enforced_spend_limit_reached"`, and **is** recognised as an account error now (section 11 item 9): the halt reason says `the account's monthly spend cap (its usage tier) is reached ... resets at 00:00 UTC on the first day of the next month`. It is recognised by that documented code alone; the documentation gives no message for it, and the gateway has never met the provider's real body: section 10 item 9.)

**5.7 The gateway died** (a crash, a reboot, `kill -9`, Windows sleep). The runner finishes the trial that lost its model as an infrastructure error, waits (`retry` backoff) and stops with `gateway not available: no gateway is running for 'pilot-1' (start it with cb gateway serve ...)`
(real text, exit 4). `cb gateway status` shows `WARNING: 1 reservation(s) of an ended gateway session are open; the next start (or recover) books them as spent`. Do: `cb gateway recover --config configs/gateway/pilot-1.toml`
(books the reservation **in full**, the worst case, as `assumed_worst_case`: **phantom** spend that may never have been billed; reconciled at the end, 6.4), restart the gateway (4.4), run 4.9, and let the OWNER type `cb resume`. The unit that lost its trial is re-run within `max_paid_reruns`.

**5.8 Abnormal conditions** (ASSISTANT decides to stop first and asks afterwards; the OWNER decides to go on):
* **A stuck trial**: `watch_once.py` says `last model request N minute(s) ago` above ten with a batch open. Look at `docker ps` (containers named `pilot-1-...`) and the trial's `agent/` logs under `jobs/pilot-1/jobs/pilot-1-bNNNN/`.
  The task's agent timeout ends it by itself (graded as the agent's failure). If it is still there after twice the timeout: `cb stop jobs/pilot-1`, then 5.2.
* **Rising uncertain spend**: `uncertain` outcomes (a reset, a timeout, a 502/503/504, malformed usage) each book the request's whole worst case. The gateway halts after three in a row (`max_consecutive_upstream_failures`) and when `max_uncertain_spend_usd` (2.00) is booked.
  Do not wait for it: at the first `uncertain` outcome stop between batches (`cb stop`), tell the OWNER; restart only when the provider is healthy (its status page, read in a browser) and the OWNER agrees; the phantom money is reconciled at the end.
* **Unexplained spend**: a `watch_once.py` line `the ledger says this experiment spent X but the request log booked Y`, or a Console figure above the ledger at any look. Stop **now** (the order above, from step 2), keep every file as it is, tell the OWNER.
  A difference that is a recovered dead session (5.7) or an adjustment is explained: say which. Otherwise treat as 5.9.
* **Key suspected leaked** (it appeared anywhere it should not, or the Console shows usage nobody made): 5.9.
* **Docker, disk or memory trouble**: the runner stops by itself after `limits.max_infra_batches` (3) batches that ended only in infrastructure failures; `cb doctor`, free space, then resume.
  Low disk space stops it on its own, before or during a batch (exit 5, `disk space low: ...`, event `run.disk_stop`; the in-flight paid trials are cancelled as on `cb stop` and count as paid failures, 5.2): free space
  (`docker system df`, `cb cleanup`), tell the OWNER, and let the OWNER type `cb resume`. Never lower `min_free_disk_gib` to go on.
* **The month ends within two days**: stop between batches; the Console limit resets on the 1st.
* **A blocked batch or `stop for a person`** (a trial that cannot be attributed to a unit; an artifact error nobody classified): only the OWNER resolves it (`docs/RUNNER.md` 4.1 and `docs/ERROR_POLICY.md` 7); the ASSISTANT never decides it.

**5.9 The OWNER says STOP, or the key may be exposed.** In this order, the first one within a minute: (1) **OWNER**: delete (or disable) the key in the Console; (2) ASSISTANT: `cb stop jobs/pilot-1 --no-wait`;
(3) SIGTERM the gateway; (4) revoke the authorization (command above); (5) run the key scan of 8.1 (the key file is still there); (6) `cb gateway recover`, `cb budget status`, record the head; (7) write what happened, with times, in the report. A new key
means phase 1.5 to 1.7 again; the pilot goes on only if the OWNER decides so, and it counts every cent already booked.

## Phase 6. Reconciliation: the ledger against the Console

The Console is the provider's own account of what was billed; the ledger is ours. They must agree before any result is reported. The Console's data is final only some hours after the usage ("typically within 4 hours, up to 24",
api_costs.md 4.4): **wait four to twenty-four hours after the last request**.

**6.1 Close the run.** ASSISTANT. SIGTERM the gateway (the table at the top of phase 5), `cb gateway status` says `not running` and `reserved 0`; `cb budget verify --ledger ledger/ledger.jsonl --expected-head <the head of 4.3>` prints `ok`; record the head
and `cb budget status`; copy the ledger (2.4).
STOP if: `reserved` is not 0 (`cb gateway recover`), or `verify` fails.

**6.2 Wait.** Nothing runs. Do not touch the workspace.

**6.3 The OWNER reads the Console** for the workspace and the date range of the canary and the pilot: the **Cost** page total in USD (and its CSV export, kept privately), the **Usage** page tokens per model and per kind (uncached input, cache writes by
lifetime, cache reads, output) and the number of requests if shown, the **Billing** balance now (before minus now should equal the cost), and whether **anything else** appears under this workspace or key (it must not). The OWNER sends the numbers, never the key or a screenshot of it.

**6.4 Compare.** ASSISTANT (read-only: it writes nothing and asks nothing). Do:
```bash
cb budget reconcile --ledger ledger/ledger.jsonl --compare --console-cost <Cost page total in USD> \
  --console-input-tokens <Usage page uncached input tokens> --console-output-tokens <Usage page output tokens> \
  --request-log ledger/gateway/pilot-1/requests.jsonl        # add --model <id> when the two token figures are for one model
```
(`--console-input-tokens` is the Usage page's **uncached input** column and `--console-output-tokens` its **output** column; cache reads and writes are separate columns and are not part of either.
With several models, run it once without `--model` on the sums, and once per model.)
Expect (real text, on a temporary ledger of the shape of the pilot's, Console equal to the ledger; the rehearsal of 2026-12-08 ran the helper program that this command replaces and printed the same facts):
```
ledger .../ledger.jsonl: 6 entries, head 6 a4807f8dc7b5e92b
scope: the whole ledger
the ledger records 0.0342 USD spent (spends 0.0342 + adjustments 0), of which PHANTOM (booked at a worst case) 0.03 USD
the Console says 0.0342 USD (tolerance 0.02 USD)
difference Console - ledger: +0 USD
tokens of the requests the ledger booked from the provider's own usage, against the Console (all models):
  input: ledger 300, Console 300: match (equal)
  output: ledger 150, Console 150: match (equal)
gateway: 4 spend(s) in the ledger (0.0342 USD), 4 booked request(s) in the request log (0.0342 USD); rejected and booked as zero 0; booked as uncertain or anomalous 1
VERDICT OK: the Console is within the ledger's range (the provider billed what the ledger holds, give or take phantom spend)
```
**The tolerance is 0.02 USD** (two cents: the Console shows cents, and each end rounds once; `--tolerance` changes it, which the report must then say). **The rule:** let L be the recorded spend (spends plus adjustments), P the phantom part (spends booked at a worst case: `assumed_worst_case`), C the Console total.
`OK` when `L - P - 0.02 <= C <= L + 0.02` (and the tokens and the log agree). `OVER` when `C > L + 0.02`. `UNDER` when `C < L - P - 0.02`. The token counts of the exactly-billed requests must equal the Usage page **to the token**: the Console may show *more*
only up to the requests booked at a worst case (`TOKENS_DIFFER` otherwise, also when it shows fewer). The exit status is 0 only for `OK`; the other verdicts (`OVER`, `UNDER`, `TOKENS_DIFFER`, `LOG_DIFFERS`) exit 1.

| Verdict | What it means | Do |
| --- | --- | --- |
| `OK` | the provider billed what the ledger holds, give or take phantom spend | go to 6.5 |
| `OVER` | the provider charged **more** than the ledger records: an unmodelled charge (fast mode, a surcharge, a changed price), a request that did not go through the gateway (a leak, a second user of the key), or a wrong price table. **The premise of the ceiling is broken** | STOP; tell the OWNER at once; the key is deleted (phase 8) if the cause is not found; the pilot is not reported (6.6) |
| `UNDER` by a little (less than the phantom spend) | booked-but-never-billed requests (an outage, a crash, a cancelled trial) | `OK` already covers it; book the adjustment to remove the phantom (6.5) |
| `UNDER` by more | the table's prices are too high, a discount or credit applies, or the Console is not final yet | wait another day and compare again; if it persists the price table is wrong: do not report cost figures from it |
| the request counts or token counts differ (`TOKENS_DIFFER`) | requests outside the gateway, retries not logged, or a different model/region | STOP as for `OVER` |
| the ledger and the log disagree (`LOG_DIFFERS`, `PROBLEM` lines) | a spend with no log line or the reverse | look at `source_ref`; a dead session's recovered spend has no log line and is explained (it is left out of the check); anything else is 5.8 "unexplained spend" |

**6.5 Book the difference.** OWNER decides and TYPES; the ASSISTANT prepares the command and never types the confirmation. It is the same command without `--compare`: it prints the comparison above, then what it is about to append, and refuses unless a person types the Console figure at a terminal
(exactly as `grant` and `authorize` do: a non-terminal standard input is refused with exit 3 and nothing is written; `--yes-i-am-the-user` is for the OWNER typing the command themselves, never for an agent). It books through `Ledger.reconcile_total`:
```bash
cb budget reconcile --ledger ledger/ledger.jsonl --console-cost <Cost page total in USD> \
  --console-input-tokens <N> --console-output-tokens <N> --request-log ledger/gateway/pilot-1/requests.jsonl \
  --evidence "Console cost page, workspace <name>, <first day> to <last day>, CSV export sha256 <hash>" \
  --reason "<why they differ>" --instruction "<the owner's own words authorizing this entry>"
```
Real text (a temporary ledger): `About to append to ./ledger.jsonl: RECONCILIATION of the whole ledger: adjustment -0.03 USD (the Console says 0.0042, the ledger records 0.0342)`, the owner's words, the evidence and the reason, `To confirm, type the Console cost exactly (0.0042) and press Enter:`,
then `recorded entry 7 ea9c3da030be1c84: adjustment -0.03 USD (Console 0.0042, ledger 0.0342)`. Without a terminal: `refused: standard input is not a terminal, so nobody can confirm this interactively. Nothing was written.` (exit 3). A wrong confirmation, a missing `--evidence`, `--reason` or `--instruction`
(exit 2) and a ledger that does not verify write nothing. The entry stores both figures, the evidence, the reason and the owner's words in the hash chain (`provider_figure`, `ledger_figure`, `amount = provider - ledger`; the note also keeps the verdict and the token figures);
a downward adjustment hands phantom money back, an upward one records money the ledger missed; booking the same figure twice adds a zero entry that documents the agreement. An adjustment is whole-ledger (`experiment: null`) unless `--experiment` names one: the total moves, no other experiment's own figure does.
If the ledger changed between the comparison and the booking (a gateway still running) the command says so: compare again. If the verdict is not `OK` it says so before the confirmation (`NOTE: the verdict is OVER`); booking then records the Console's figure as it is and does not make the difference go away.
Afterwards: `cb budget reconcile --compare ...` again says `OK`, `cb budget verify` says `ok`, and **the recorded total including adjustments must be at most 17.00 USD**: if the Console total exceeds 17.00 the ceiling was breached; say so in the report and do not call the pilot "within its ceiling".
Record the head (`cb budget head`) and copy the ledger.

**6.6 When reconciliation fails, the pilot is not reported.** Reconciliation **fails** when: the verdict is `OVER` and unexplained after 24 hours; the Console total (after adjustments) exceeds 17.00; the token counts of exactly-billed requests differ from the Usage page and nobody can say why;
anything other than this pilot's traffic appears in the workspace; the owner cannot read the Console figures. Then the results stay private, a short incident note replaces the report, and the OWNER decides what happens next (a new key, a new pilot design, a bug report on the gateway). A `UNDER` that is explained and booked, or an
`OVER` of at most 0.02 USD, is a pass. If the two people disagree on whether it passed, it did not.

## Phase 7. Analysis and release

**7.1 Analyse with exactly the preregistered options.** ASSISTANT. Do: the frozen preregistration file goes in with `--prereg`; the comparison pairs are the list of the frozen design (the review's P10: each paid model against each other on each arm, descriptive; local rows never against API rows), written before the run; nothing is added after seeing data. Pilot-1 has one paid model (2026-12-15, `docs/PREREGISTRATION.md` 2.4 and 5), so the list has no pair: leave `--pair` out. The ladder rows are not conditions of the run; they are computed offline on the same 36 instances and reported beside the model row (preregistration section 8).
```bash
cb analyze jobs/pilot-1 --prereg configs/prereg/pilot-v1.toml --tier T1 --out jobs/pilot-1/analysis-T1.json
cb analyze jobs/pilot-1 --prereg configs/prereg/pilot-v1.toml --tier T2 --out jobs/pilot-1/analysis-T2.json
```
**One run per tier.** The claims of `docs/PREREGISTRATION.md` section 6 are per (cell, tier), but `cb analyze` without `--tier` pools every task of a
condition. `--tier TIER` keeps only the tasks whose task metadata tier equals TIER (every record carries `task_metadata.tier`, `T1` or `T2`) and records
the subset in the analysis JSON. The preregistered analysis of pilot-1 is these two runs, and each run's claim checks are the claims for that tier
(6 pairs, 18 trials per arm). A pooled run without `--tier` is not a preregistered analysis and is not used for claims; if it is shown at all, it is
labelled exploratory. Comparison (c) of the preregistration's section 5 (the tiers against each other: different pairs, unpaired) is reported as the two
per-tier rates side by side, each with its interval, from these two files; no difference is tested and no minimum detectable difference is given (no
program computes one for an unpaired tier comparison). Comparison (d) is unchanged: descriptive counts side by side, per (tier, arm), the model's
successes with their interval beside each scripted policy's passes from `docs/validation/ladder-pilot-1.json` (deterministic, no interval).
`--prereg` makes the frozen numbers (confidence, K, the least valid attempts per cell, the interpretability fractions, the "supports X" bound, the two denominator policies) replace the code defaults, prints the file's **SHA-256** (it must equal the `file preregistration` hash of the freeze tag, 0.11)
and evaluates the claim rules of `docs/METRICS.md` 11.5 mechanically. Without it the report says `preregistration: NONE (exploratory analysis; claim checks are not evaluated)` (rehearsed). A flag that contradicts the file is refused: `error: --confidence 0.9 contradicts the preregistration (0.95); change neither the file after the freeze nor the flag, or drop the flag` (exit 2, rehearsed).
The primary denominator policy is `exclude`; whenever a unit ended `unresolved-infra` the report puts the `count_as_zero` sensitivity analysis beside it on the same data and seed. `--adjustment holm` is the default and the seed is derived from the spec hash (`derive_seed(int(spec_hash, 16), "cascadebench.cli.analyze", "v1")`, printed);
**never** pass `--seed`, `--allow-incomplete` or `--allow-mixed-model-kinds` unless the frozen design says so (a pair that compares a local-model condition with an API condition is refused with exit 3: local and API rows are never pooled).
Expect (real text, a rehearsal run of 12 units with a copy of the real template as the preregistration, analysed without `--tier`, which came after
the rehearsal; the numbers are meaningless, the shape is the point):
```
experiment rb-sim: 12 result records (complete run)
seed 3372766726409831285 (cascadebench.seeds.derive_seed(int(spec_hash, 16), 'cascadebench.cli.analyze', 'v1'))
preregistration: .scratch/rb/sim/docs/prereg-pilot.toml sha256 8331d5a78bcb10e078c457a052ecaf5257bf9447de241bef8cd4472f8e02a20a
model kinds: opus-gw = api
invalid-trial policy: exclude; unpaired tasks: error; confidence 0.95
condition        tasks  attempts  mean    interval (method)                records valid flagged missing absent
oracle                2         4  1.000   [0.342, 1.000] (wilson-effective)       4     4       0       0      0
...
[11] claim checks   ...   (e) a difference between models: NOT CLAIMABLE - not claimable at pilot size (P11 e) ...
[13] what is not claimed   ...
```
The output also carries the diagnostics (CPC, DAC, SAR, UMR, both PUI forms, SCC, E2E; `PUI_art` is the headline preservation figure, shown in the pair-level report beside the arm's strict success, "k of n" artifacts disturbed and the raw-data flag, checklist answer F), **API cost per task** (the gateway's booking for each trial's session key), the execution times and the infrastructure-failure table with its sensitivity analysis (`docs/CLI.md` 4, `docs/ERROR_POLICY.md` 5). Exit 1 with `an invalid-trial policy is required` means some units are unusable and no policy was given (`--invalid-policy exclude`, the primary one of the file).
STOP if: the run is incomplete and the frozen design does not allow it; the hash printed by either run is not the frozen one; a claim is taken from a run without `--tier`; any figure that is not in the preregistration is reported without the word "exploratory".

**7.2 What may be published, and what must never be committed.**

| Never commit, never publish | Why |
| --- | --- |
| `~/.config/cascadebench/pilot-anthropic.key`, any copy of the key, any file that held the delivered secret | the key |
| `ledger/gateway/**`: `token`, `gateway.json`, `requests.jsonl`, `halted.json`, `sessions.json`, `*.serve.log` (git-ignored) | a live bearer token; per-request usage and trial ids |
| `.scratch/pilot/**`, `~/pilot-ledger-backup/**`, Console CSV exports | working files; identifiers of the account |
| `jobs/pilot-1/jobs/**` (raw trial directories: transcripts, logs, `agent/` outputs) | full model transcripts; publish only after 7.3 and with the OWNER's approval |
| any held-out seed or a run folder that holds a held-out answer file (`tests/reference.json` inside task snapshots) | the pilot uses public seeds only; a held-out run folder holds the answers; neither is published before the held-out set is revealed (P19; checklist answer J, 2026-12-13, delegated) |
| `.env*`, `generated/` | secrets, bulk |

May be published after 7.3: `results.jsonl` and `plan.json` (checked: no local path), the preregistration, the freeze tag and message, the sign-off, the two records, the preflight tables, the report, and `analysis-T1.json`, `analysis-T2.json`, `spec.json`
and `manifest.json` **as path-scrubbed copies** (they contain the local home directory, 2, 4 and 6 times in the rehearsal, and `manifest.json` a hardware summary; say that the copy is scrubbed:
`sed "s#/home/$(id -un)#~#g" jobs/pilot-1/spec.json > spec.scrubbed.json`), and the ledger if the OWNER agrees (7.4).

**7.3 Check what leaves the machine, without printing any secret.** ASSISTANT. Do (before anything is committed; all tested):
```bash
# the provider key and the gateway token must be in no file that is to be published (names of hits only)
scripts/pilot_preflight.sh --scan-key ~/.config/cascadebench/pilot-anthropic.key jobs/pilot-1 ledger docs configs --history
scripts/pilot_preflight.sh --scan-key ledger/gateway/pilot-1/token jobs/pilot-1
# personal paths in what is to be published: counts only
for f in results.jsonl plan.json analysis-T1.json analysis-T2.json spec.json manifest.json; do printf '%s: ' $f; grep -c "/home/$(id -un)" jobs/pilot-1/$f; done
# raw transcripts that mention credentials by name (names of files, never values)
grep -rIl -e CB_GATEWAY_TOKEN -e ANTHROPIC_API_KEY jobs/pilot-1/jobs | head
```
Expect (real text, rehearsal): `scan: 587 file(s) scanned under 2 path(s), 0 hit(s)` and exit 0 for the token and for the (fake) key; `results.jsonl: 0`, `plan.json: 0`, `analysis.json: 2` (the rehearsal's one analysis file), `spec.json: 4`, `manifest.json: 6`;
the variable **name** `CB_GATEWAY_TOKEN` appears in a few `config.json` / `result.json` files (the name, never the value). A `HIT <file> (N fragment size(s))` line names a file that holds the whole key or a fragment of 8, 12 or 20 characters (the last 8, 12 and 20 characters and a middle piece are searched);
the fragments are never printed and are written only to a 0600 temporary file that is removed. `--history` also searches every commit (`git grep -f` reads the patterns from that file).
If it differs: a hit is 5.9: the key is exposed; delete it in the Console, then remove the file (and rewrite history only with the OWNER's decision).
STOP if: any hit, or the OWNER has not approved publishing the raw transcripts.

**7.4 The ledger as an audit record.** OWNER decides, ASSISTANT commits. The ledger is the proof of what was authorized and spent. It also holds `approved_by`, the instruction and note texts, amounts and times, and **cannot be redacted** (a change breaks the hash chain);
the repository is public. The OWNER chooses: (a) publish it whole, or (b) keep the file private and publish only its head `SEQ:HASH` (anyone shown the private file can verify it against the head).
**Mind `.gitignore`**: the whole of `ledger/` is ignored (`/ledger/*`, line 28), so `ledger/ledger.jsonl`, `.head`, `.lock`, the two record files and `ledger/gateway/` never appear in `git status`, and a plain `git add` of one of them is refused as an ignored path. They are committed only here, with `git add -f` and each file by name; never `-f` on the directory (it would take `ledger/gateway/` with its token). Never `git add -A`, `git add .` or `git add ledger` while the pilot is under way. After reconciliation (phase 6) and the scan of 7.3, for (a):
```bash
git ls-files --others --ignored --exclude-standard ledger/                                                    # the ignored ledger files, for a look
git add -f ledger/ledger.jsonl ledger/ledger.jsonl.head ledger/console-record.txt ledger/canary-record.txt     # by name; never the .lock file, never ledger/gateway/
git diff --cached --stat                                                                                       # expect exactly these four files
git diff --cached | grep -c 'sk-ant-'                                                                          # expect 0
git commit -m "Pilot-1 audit record: ledger head <SEQ:HASH>, spent <X> USD of 17, Console agreed within 0.02 USD"
```
Expect: the stat lists the four files, `0`, and a commit. Pushing is the OWNER's decision. After the commit **nothing more is appended to this ledger**; a further spend is a new authorization, and the OWNER decides whether it uses a new ledger.
STOP if: `git diff --cached --stat` lists any other file.

## Phase 8. Key disposal

**8.1 Search for the key, without printing it.** ASSISTANT, **before** the file is deleted (the search needs it to compute the fragments). Do:
```bash
scripts/pilot_preflight.sh --scan-key ~/.config/cascadebench/pilot-anthropic.key configs docs scripts src tests tasks controls ledger jobs .scratch/pilot ~/pilot-ledger-backup ~/.bash_history --history
scripts/pilot_preflight.sh --scan-key ~/.config/cascadebench/pilot-anthropic.key /mnt/c/Users/<windows user>/.claude /mnt/c/Users/<windows user>/.t3
```
(the second line reads the folders where this assistant's own transcripts and attachments are kept; they are on the Windows drive and the scan is slow there). Expect (real text, rehearsal with a fake key):
```
scan: 595 file(s) scanned under 3 path(s), 0 hit(s)
scan: git history: no hit in 2 commit(s)
```
and exit 0. The key file itself is never reported. A rehearsal that planted the fake key in a log and a 12-character fragment in another file printed `HIT .../leak.log (4 fragment size(s))` and `HIT .../fragment.txt (2 fragment size(s))`, exit 1, and no fragment. The output was checked to hold none of the key.
If it differs: any `HIT` is a finding for the report: where it is, and that the key is being revoked now (8.2); files under the repository are removed and, if committed, the history is handled with the OWNER.
STOP if: a hit is in a file that is about to be published.

**8.2 Revoke the key.** OWNER. Do: Console, the workspace's API keys, the pilot key: delete (or disable). Expect: the key no longer listed as active; write the date and time. (**UNTESTED**: the Console.) Leave the workspace limit at 17 or archive the workspace; leave auto-reload off. STOP if: the OWNER cannot find the control.

**8.3 Remove the files.** ASSISTANT. Do:
```bash
shred -u ~/.config/cascadebench/pilot-anthropic.key 2>/dev/null || rm -f ~/.config/cascadebench/pilot-anthropic.key       # best effort on a journaling filesystem
find ledger/gateway -name token -type f -delete                                                                          # gateway tokens are not provider keys, but they go too
rm -f .scratch/pilot/hd/token.env; ls ~/.config/cascadebench
```
Also delete any file the secret facility delivered (1.6) and the Windows clipboard history entry (the OWNER, Win+V). Keep `ledger/gateway/pilot-1/requests.jsonl` privately for the audit.

**8.4 Confirm nothing remains.** ASSISTANT. Do:
```bash
test ! -e ~/.config/cascadebench/pilot-anthropic.key && echo "key file gone"
ps -eo pid,args | grep -E '[c]ascadebench[.]gateway|[c]b gateway serve' || echo "no gateway process"     # not pgrep -f: it matches itself
env | grep -c -E 'ANTHROPIC|CB_GATEWAY' ; docker ps -a --format '{{.Names}}' | grep -E '^pilot-1' || echo "no pilot container"
```
Expect: `key file gone`, `no gateway process`, `0`, `no pilot container`. A second search for fragments is impossible once the key file is gone: **the scan of 8.1 is the proof**; write its result and the deletion time in the report.
If it differs: a gateway process left alive holds the key in memory: SIGTERM it.

## 9. Abort criteria: when the pilot must not start, and when it must stop

"Decides" names who may overrule: **nobody** means there is no waiver; **OWNER** means only the project owner, explicitly, in writing; **ASSISTANT** means the assistant stops without asking and the OWNER decides whether to go on.
Rows A are checked before the launch (`scripts/pilot_preflight.sh` line in brackets); rows B any time after. Section 13 of `docs/GATEWAY.md` is items A1 to A15; the runner's own rules are in B.

| # | Condition | Source | Detected by | Action | Decides |
| --- | --- | --- | --- | --- | --- |
| A1 | `gateway verify` is not `READY`, or the gateway, budget, review, runner-gateway or Docker tests fail on the installed Harbor, LiteLLM, Python or Docker | GATEWAY 13.1 | `gateway.verify`, `tests.gateway`, `tests.docker`, `env.versions` | do not start; re-run after every upgrade | nobody |
| A2 | no authorization of the experiment on the ledger by the OWNER, or the gateway's `ceiling_usd` is not 17 | GATEWAY 13.2 | `ledger.authorization`, `ledger.grant`, `gateway.config` | do not start | nobody |
| A3 | an item of GATEWAY 12 is not done: workspace limit = ceiling, dedicated key, auto-reload off, region global, tier read; or the Console record is more than 14 days old (for pilot-1: from 2026-12-28 on) | GATEWAY 13.3 | `console.record` (an attestation) | do not start | nobody |
| A4 | the key can be reached by anything but the gateway: in Harbor's environment, an env file, a command line, a repository file, a log, or a shell variable | GATEWAY 13.4 | `env.credentials`, `key.file`, `repo.no_key_shape`, `--scan-key` | do not start; delete the key | nobody |
| A5 | the paid conditions do not set `llm_call_kwargs.max_tokens`, do not point at the gateway, or do not select the gateway token by name; or Harbor's dry run does not show exactly that | GATEWAY 13.5 | `spec.dry_run`, step 4.6 | do not start | nobody |
| A6 | the isolation probe has not passed for the task image in use, or the tasks of the spec do not share one image recipe (3.2) | GATEWAY 13.6 | `isolation.probe` | do not start | nobody |
| A7 | the price table is older than the day of the run, or any rate in use is not `verified_live` | GATEWAY 13.7 | `prices.fresh`, `prices.live` | re-read the live page; do not start | nobody |
| A8 | `estimate` is not `OK` (or an `AT_RISK` not accepted by the OWNER in writing), or concurrency x worst-case reservation exceeds the remaining ceiling; for pilot-1 an upper total above 15 USD is also a stop (0.7), and both are handled by the descope order of `docs/PREREGISTRATION.md` 12, not by an accepted flag | GATEWAY 13.8; PREREGISTRATION 12 | `spec.estimate`, `spec.concurrency`; the 15 USD by the ASSISTANT (no program checks it, 0.7) | change the plan, never the ceiling; for pilot-1 the descope order | OWNER accepts an `AT_RISK` (not for pilot-1: the descope order decides); nobody a `NOT_FEASIBLE` |
| A9 | the gateway is halted, a settlement failed, or open gateway reservations are unexplained | GATEWAY 13.9 | `cb gateway status`, `watch_once.py` | do not start; find out why | OWNER (a restart is the person's decision) |
| A10 | the ledger is on a network or Windows filesystem, or something writes it without the budget package | GATEWAY 13.10 | `ledger.filesystem` | do not start | nobody |
| A11 | the runner does not stop on a gateway refusal, or retries a trial stopped by its own cap | GATEWAY 13.11 | `tests.gateway` (the runner's gateway and outcome tests) | do not start | nobody |
| A12 | anyone proposes raising the ceiling, or `allow_stale_prices`, `halt_on_anomaly = false`, `halt_on_account_error = false`, other `allowed_content_types`, `unbilled_error_statuses` or `allowed_betas`, to make a run pass | GATEWAY 13.12 | `gateway.config` (non-default values FAIL) | refuse | OWNER, explicitly |
| A13 | `per_session_cap_usd` unset, or the agent does not send session ids, or a `TRIAL_CAP_*` flag of `estimate` is not accepted | GATEWAY 13.13 | `gateway.config`, `spec.estimate`; the runner sets the headers | do not start | OWNER accepts a flag |
| A14 | the canary was not done and compared with the Console, or showed an anomaly, a `bytes` fallback, or a booked amount that differs from the Console | GATEWAY 13.14 | `canary.record`, 3.6, 3.10 | repeat the canary | nobody |
| A15 | more than one ledger holds the pilot's money | GATEWAY 13.15 | `gateway.config` (ledger path equals `--ledger`) | do not start | nobody |
| A16 | the preregistration is missing, fails its strict schema, is uncommitted, is not frozen with its hash, or any listed file changed since (K of the file differing from the spec's attempts included) | RESEARCH_SPECIFICATION 8, SV review P17 | `prereg.schema`, `prereg.file`, `prereg.freeze`, `prereg.hashes` | do not start; a change is a new freeze (budget files: an amendment, 0.11) | nobody |
| A17 | the local dress rehearsal is incomplete, covers other tasks, or its oracle/nop rows deviate; the plan's profile is not from it | SV review P14 | `rehearsal.complete`, `.health`, `.profile` | do not start | nobody |
| A18 | the OWNER's checklist is not signed (G and K yes) | HUMAN_REVIEW_CHECKLIST | `owner.checklist` | do not start | OWNER |
| A19 | the repository has modified tracked files, so results cannot be tied to a commit | RUNNER 3 (manifest git state) | `repo.clean` | commit first | ASSISTANT |
| A20 | `cb doctor` fails, Docker is down, or the month ends within two days | CLI 2 | `env.doctor`, `calendar.month` | do not start | ASSISTANT |
| A21 | the OWNER is not available for the launch and the first hour | this runbook | `manual.owner_present` | do not start | OWNER |
| A22 | the account tier or its monthly spend cap is unknown or below the pilot's need | api_costs 2.2 | step 1.4 | start at concurrency 1 or 2; if the cap is below 17 USD do not start | OWNER |
| B1 | the gateway is halted (a ledger that fails verification, a failed settlement, an anomaly, `max_consecutive_upstream_failures`, `max_uncertain_spend_usd`, a rejected key or a spend limit, an unexpected exception) | GATEWAY 5.5 | `watch_once.py`, `halted.json` | stop the run; read the reason; restart only with the OWNER | OWNER |
| B2 | a stop-class refusal: `ceiling_exhausted`, `authorization_exhausted`, `grant_exhausted`, `authorization_revoked`, `no_authorization`, `request_limit`, `request_too_costly`, `stale_prices`, `bad_token`, `unsupported_*`, `missing_max_tokens`, `max_tokens_over_limit`, unknown codes | ERROR_POLICY 6; runner `budget stop` | the runner (exit 4, `budget stop:` text) | the units stay pending; nobody raises anything | OWNER |
| B3 | `provider_account_error`: the Console limit, an empty balance or a rejected key | GATEWAY 5.4; ERROR_POLICY 6 | gateway log; the runner stops | OWNER reads the Console; compare ledger and Console | OWNER |
| B4 | the runner's halting rule: actual spend above `halt_factor` x expected after 3 paid trials (2 by default; 6 in pilot-1's spec, 5.3) | RUNNER 7.2 | `stop_reason` "budget halting rule", event `budget.halted` | review 4.9; stop by default | OWNER (any change of `[limits]`) |
| B5 | more than one trial in ten stopped by its own cap | GATEWAY 5.8 | `sessions_refused_for_cap` | stop between batches; the plan is wrong | OWNER |
| B6 | `gateway attribution stop`: a trial spent tokens but has no log line | RUNNER 7.5 | the runner stops itself | no per-trial bound for it; fix the session id path first | ASSISTANT stops; OWNER informed |
| B7 | unexplained spend: the ledger differs from the request log, or the Console is above the ledger at any look | this runbook | `watch_once.py`, `cb budget reconcile --compare` | 5.8 / 5.9 | ASSISTANT stops at once; OWNER decides |
| B8 | any `uncertain` or `anomaly` request, or phantom spend rising | GATEWAY 14.5, 14.13 | `watch_once.py` | stop between batches; wait for the provider | OWNER |
| B9 | the key may be exposed | rule 3 | any `--scan-key` hit, or the OWNER's word | 5.9 | OWNER (delete the key), ASSISTANT |
| B10 | the Console figure exceeds 17 USD at any time | RESEARCH_SPECIFICATION 10 | the OWNER's looks | stop, delete the key, report a breach | OWNER |
| B11 | a stuck trial (no request for ten minutes with a batch open, past twice the agent timeout) | this runbook | `watch_once.py` | `cb stop`, resume | ASSISTANT |
| B12 | a blocked batch (an unattributable trial) or `stop for a person` | RUNNER 4.1; ERROR_POLICY 7 | the runner stops | nothing is retried or counted | OWNER only |
| B13 | the infrastructure streak (3 batches of only infrastructure failures), Docker or disk trouble | RUNNER 5.4 | the runner stops itself | diagnose, resume | ASSISTANT |
| B14 | the month ends | GATEWAY 12.2 | the date | stop between batches | ASSISTANT |
| B15 | the gateway or runner crashed, or the machine slept | GATEWAY 5.7 | `gateway not available` | 5.7 | ASSISTANT; OWNER confirms the resume |
| B16 | reconciliation fails (6.6) | this runbook | `cb budget reconcile --compare` | the pilot is not reported | OWNER and ASSISTANT; if they disagree, it failed |

## 10. What could still go wrong that nothing here can prevent

These are the honest residual risks. Each is bounded by something, and none is removed.

1. **Billing is not real time.** Usage and cost data on the Console arrive within about four hours and can take twenty-four (api_costs 4.4). During the run the **ledger is the only live guard**, and it books from the response's own `usage`. If a response lies, or the provider bills something that does not
   appear in `usage`, nothing here can see it until the reconciliation. The provider's own limit (17 USD on the workspace) is the backstop, but **how quickly the Console enforces it is unverified**: requests already in flight, or lagging usage accounting, could pass 17 USD by an amount no document states.
2. **Prices and surcharges can change inside the 30-day freshness window** (GATEWAY 14.10, 14.15). The table is read once, on the day; the reservation margin is 10 percent (it absorbs the US-region 1.1 multiplier but not much else). A different price, a fast-mode or priority default, or a changed meaning of a known `usage` field is not detected before the reconciliation.
3. **The tokenizer.** The input bound rests on the provider's count endpoint plus 10 percent and 512 tokens; the fallback rests on "a token covers at least one byte", an argument, not a measurement (GATEWAY 5.2). If the count undercounts, the overshoot is at most `max_concurrent x (real - bound) x dearest input price`
   (GATEWAY 14.16: 3.2 USD in its example). The canary tests the count on **one** model and a few prompts; it cannot show that every later prompt is counted within the margin. The first anomaly would halt the gateway, after the first affected request has been billed.
4. **Phantom spend.** Every uncertain outcome books the request's whole worst case. One provider outage can book up to `max_uncertain_spend_usd` (2.00) of money that was never charged before the gateway halts; the pilot then has less room than the Console shows, and a long outage can end the pilot early. Reconciliation corrects the ledger afterwards, not the run.
5. **The gateway has one author.** It, its tests (1,051 in its own suites), its mutation checks and its documentation were written by one AI agent; the "independent adversarial review" (`docs/reviews/gateway_review.md`) was done by a second AI agent, who also implemented three additions
   (the per-trial cap, the budget primitive, the status document). No outside human reviewer is recorded and the provider has never been contacted. Passing tests prove that the code matches what its authors believe the provider does. The canary is the first contact with the real thing; the Console limit
   is what remains if the belief is wrong.
6. **A compromised host, or any process of the same OS user.** The key file is mode 600 but readable by every process of this user (including this assistant's tools, Harbor, every Python dependency). `/proc/<pid>/environ` of the gateway is readable too. A hostile package or an escape from a task container
   could take the key. The task container itself has no network and no key (checked by the Docker test), but Harbor and Terminus-2 run on the host and are trusted. The blast radius of a stolen key is the workspace limit (17 USD) and the prompts it could send; **deleting the key is the only remedy**.
7. **The assistant is part of the trust base.** It runs commands as the same user, its tool outputs are stored in transcripts, and it is told never to print the key; one mistake would write the key into a transcript on the Windows drive. 8.1 searches those folders; it cannot un-write them.
8. **The secret facility and the clipboard are outside this repository.** How the host stores a pasted secret, how long the delivered file lives, and the Windows clipboard history are not under our control and were not tested (1.6).
9. **Provider answers the gateway does not know.** The tier's monthly spend cap (HTTP 429 `enforced_spend_limit_reached`) is recognised by its documented code only (GATEWAY 5.4: if the provider moves the code, a cap answer is passed on like any 429); an `Evaluation` tier has unpublished lower limits; a new `usage` field halts the gateway at the first real response; a new `anthropic-beta` header refuses the request. All of these cost **time, not money**, but any of them can end the pilot early and unbalanced.
10. **The machine.** Windows updates, sleep or hibernation, a Docker Desktop restart, a full disk or a WSL memory kill stop the run mid-batch. The run is resumable and the gateway books an in-flight request at its worst case (phantom spend), but the trial is a paid failure and runs once more.
11. **People.** The OWNER can mistype a confirmation (nothing is written), raise the Console limit, turn auto-reload on, reuse the key, or paste it where it does not belong; none of that is stopped by software. The ceiling is only as hard as the OWNER keeps the Console.
12. **Public record.** The repository is public. A committed ledger shows the OWNER's name and words and the amounts; raw transcripts show prompts and outputs. A mistaken commit cannot be undone for the people who already pulled it.
13. **Statistics.** A pilot of a handful of pairs can show that the pipeline works and how much it costs; it cannot support a ranking (preregistration P11). Money well spent can still produce "no difference detected".

## 11. Where the documented commands did not behave as documented (for the orchestrator)

Found while rehearsing every command of this runbook; none of them blocks the pilot, each has the workaround used above.
Items 1, 2, 3, 5, 6, 7, 9, 10, 11 and 15 were fixed on 2026-12-08, each with the test named at the item (the other items were not part of that round and are open as described:
4, 12, 13, 14 and 16; item 8 is fixed in `.gitignore`, as the item says, except for its last sentence). **What the fixes do not show:** every one of them is tested against temporary ledgers, the suite's fake provider and, for the gateway, real `serve` subprocesses; the Docker
test `tests/gateway/test_gateway_docker.py` (a real Harbor Terminus-2 trial through the gateway to the fake provider) still passes after them but does not cover items 3 or 9 specifically.
Nothing contacted a provider, and no new rehearsal of the whole runbook was made.

1. **`cb doctor` crashes with a traceback** when some directory under `.scratch/` is nested very deeply (`OSError: [Errno 36] File name too long` in `cli/cleanup.py` `build_trial_index` -> `child.is_symlink()`, reached from `scan_leftovers`): another agent's sandbox test left one. `cb doctor --no-leftovers` works. The preflight falls back to it and says so. **FIXED (2026-12-08).** Every directory walk of `cli/cleanup.py` (the trial index, the temp-dir scan, the listing of the temp roots, a trial's `config.json`) now tolerates an `OSError` per path: the path is skipped, counted, and `cb doctor` / `cb cleanup` report `N paths could not be inspected (path: reason)`; `harbor.orphans` and `harbor.temp_dirs` are then `warn` (`INCOMPLETE`), never a plain `no orphaned ...`, and `cb cleanup` says `nothing to remove among the paths that could be inspected`. A path that merely vanished between the listing and the look is not counted. Proof: `tests/cli/test_cli_cleanup_doctor.py::test_a_tree_nested_past_the_path_limit_is_counted_and_the_walk_goes_on` (a real tree 80 levels deep, made with directory file descriptors; it raised `OSError` before), `test_a_directory_the_user_may_not_search_is_counted_not_a_crash`, `test_scan_and_doctor_report_the_skipped_paths_and_never_say_clean`, `test_cb_doctor_survives_a_tree_nested_past_the_path_limit`, `test_cb_cleanup_says_it_could_not_look_everywhere`. The real `cb doctor` on this repository now ends `0 fail, 3 warn` and names the deep directory. `scripts/pilot_preflight.sh` used to fall back to `cb doctor --no-leftovers` when `cb doctor` crashed; the fallback was removed on 2026-12-08 (the rehearsal transcripts further down, sections 12 and the simulated state, show the old output and are kept as the record of what was run).
2. **`cb budget verify --expected-head` with a malformed head** (`99999:deadbeef`) ends in a Python traceback (`ValueError: head hash must be 64 lowercase hex digits`, `cli/budget.py` builds `Head(...)` unguarded) instead of a usage error (exit 2). Pass the full 64-hex hash. **FIXED (2026-12-08).** The head is parsed against `SEQ:HASH` (a whole number, 64 lowercase hex digits) before it reaches `Head(...)`, so a short hash, upper case, a Unicode digit, a number too large to read, `0:` with a hash that is not the empty chain's or a trailing field is a usage error: exit 2, one line `error: --expected-head must be SEQ:HASH, ...`, before the ledger is touched. The other places of `cli/budget.py` where a typed value or a user's ledger reaches the budget package (the gate of `estimate`, `head`, `revoke`, `reconcile`) are guarded the same way (a budget-package error is exit 1 with one line; `grant`, `authorize` were already). The gateway pass-through was probed with malformed ports, experiment names, caps and plans: each ends in one line and exit 1 or 2, never a traceback (`--experiment ''` is silently ignored, as an unset option: reported in the final report). Proof: `tests/cli/test_cli_budget_ledger_commands.py::test_a_malformed_expected_head_is_a_usage_error_not_a_traceback` (16 bad heads), `test_wellformed_heads_still_say_ok_or_name_the_problem`, `test_the_estimate_and_the_writes_report_a_corrupt_ledger_without_a_traceback`, `test_the_gateway_pass_through_reports_typed_values_in_one_line`.
3. **`cb gateway serve` after SIGTERM** ends with exit status **143** and without the `gateway: stopped` line, and leaves `gateway.json` behind: the signal is re-raised by uvicorn after the graceful shutdown, so `finally: self._release()` (closing the socket, unlinking the status file) never runs. The lock is the kernel's and is dropped, so `status` still says `not running`; the stale file is rewritten at the next start. **FIXED (2026-12-08).** `gateway.server.StopSignals` takes SIGINT and SIGTERM for the length of `serve`, so the signal that uvicorn re-raises after its (unchanged) graceful shutdown lands in a handler that only notes it: `run_forever` returns, the `finally` runs (socket closed, lock released, `gateway.json` removed), `gateway: SIGTERM received; the requests in flight were settled or booked at their worst case` and `gateway: stopped` are printed and the exit status is **0** (SIGINT: no traceback). A signal that arrives between the banner and uvicorn's own handlers (a window the first attempt lost: the gateway kept serving) is applied when the server is attached; a second signal during the start abandons it (exit 1). Why 0 and not 143: the process ended because it was told to, after doing everything a stop must do; GATEWAY 10.2. Nothing of the ledger or halting behaviour changed. Proof (a real `serve` subprocess, the fake provider): `tests/gateway/test_graceful_stop.py` (SIGTERM and SIGINT exit 0 with the line and no status file; a signal at the banner is not lost, 3 rounds each; a request finishing within the grace period is settled at its real cost, one still in flight is booked at its worst case; a SIGKILL is still recovered by `recover` and by the next start; the guard itself).
4. **`scripts/with_experiment_env.sh` is not executable** (git mode 100644); the form in `docs/RUNNER.md` 7.3 (`scripts/with_experiment_env.sh ...`) gives `Permission denied`. `bash scripts/with_experiment_env.sh` works.
5. **`cb budget estimate` on a gateway spec** evaluates the plan with the plan's own `trials` (6 in the rehearsal) where `cb run --dry-run` uses the trials still to run from the spec (4): the two verdicts can differ (`docs/CLI.md` says they are the same estimate). **FIXED (2026-12-08).** One input for every estimate: `cascadebench.runner.estimate_inputs` (the trials still to run, taken from the journal of the run directory when there is one, tasks x attempts otherwise; a condition with nothing left is priced at 0, no longer at the plan file's number) and one call of the gateway's estimate (`estimate_gateway`) are used by `cb run --dry-run`, `cb budget estimate` and the gateway preflight of a real run. `cb budget estimate` takes `--run-dir` and `--name` like `cb run`. The first line of the estimate says which numbers it was made for and which of the plan file's were not used. Proof: `tests/cli/test_cli_estimate_agrees_with_dry_run.py` (the same estimate block, line by line, from both commands for three concurrencies; with a journal holding one finished unit and with none left; the gate line; the real-run preflight).
6. **The estimate ignores `--concurrency`.** `cb run --dry-run --concurrency 1` printed `in flight at concurrency 2`: the number comes from the plan's `concurrency`. An estimate made for 2 says nothing about a launch at 4: the preflight compares the two (`spec.concurrency`). **FIXED (2026-12-08).** The concurrency of the estimate (the "in flight" reservation of `concurrency x worst-case reservation`) is the one that will be used: `--concurrency`, else the spec's, else `settings concurrency.trials`; the plan file's own is a draft that is replaced, and the estimate says `at concurrency N (--concurrency)`. Proof: `test_both_commands_make_the_same_estimate_for_the_concurrency_that_will_be_used[1|3|40]`, `test_the_verdict_follows_the_concurrency_of_the_run` (1 in flight: `OK`; 40: `AT_RISK`, `CONCURRENCY_TOO_HIGH`, in both commands), `test_without_the_option_both_use_the_spec_and_then_the_settings`, `test_the_real_run_preflight_uses_the_same_inputs`.
7. **The paid confirmation text** says `reserved upper estimate X USD` for the gateway route, where the runner reserves nothing (`docs/RUNNER.md` 7.5: the gateway reserves per request). It is only the authorization-headroom check. **FIXED (2026-12-08).** On the gateway route the sentence before the confirmation is `This launches PAID trials of 'X' through the gateway; upper estimate Y USD, checked against the authorization only: the runner reserves nothing, the gateway reserves every request itself against its ceiling.`, and the cost lines of the plan say the same (`total upper (checked against the authorization, not reserved)`). The direct route keeps `reserved upper estimate` (it does reserve); a spec with both says which part is which. What must be typed is unchanged (the experiment name, at a terminal, exactly as before). Proof: `tests/cli/test_cli_estimate_agrees_with_dry_run.py::test_the_gateway_route_does_not_claim_a_reservation`, `test_the_direct_route_keeps_its_wording_because_it_does_reserve`, `test_a_spec_with_both_routes_says_which_part_is_reserved`. No existing test asserted the old wording.
8. **`.gitignore` ignored only `/ledger/gateway/`**, not `ledger/` (the comment said the ledger "may be committed after a run"). The task description called `ledger/` git-ignored; it was not: the first grant would have created untracked `ledger/ledger.jsonl*` files that `git add -A` would commit to a public repository. Recommendation: ignore `/ledger/*` and commit the audit record with `git add -f`. **FIXED.** Line 28 of `.gitignore` is now `/ledger/*`: `git check-ignore -v ledger/console-record.txt` prints `.gitignore:28:/ledger/*`, so the ledger files, the two records and `ledger/gateway/` never show as untracked, and 7.4 commits the audit record with `git add -f` and the files by name. Still open: `src/cascadebench/gateway/examples/gateway.example.toml` points the ledger at `../../.scratch/budget/ledger.jsonl`.
9. **The tier spend cap is not recognised.** HTTP 429 with `error.details.error_code: "enforced_spend_limit_reached"` (api_costs 2.3) does not match the gateway's account-error pattern (`you have reached your specified|credit balance is too low`, checked offline on the two documented sentences and on a made-up cap sentence); it is treated as a rate-limit-like answer. **FIXED (2026-12-08).** HTTP 429 with `error.details.error_code` exactly `enforced_spend_limit_reached` in a well-formed provider error envelope is an account error like the two sentences (which keep their patterns): the gateway halts, books nothing (the answer is released as an unbilled error), logs `refusal = provider_account_error` and says why in its status (`the account's monthly spend cap (its usage tier) is reached ... resets at 00:00 UTC on the first day of the next month`). The recognition rests on the documented code only: the documentation gives no message sentence for it, so none is matched. Near misses (`ramp_limit_exceeded`, the code in the message or beside `details`, another case, `details` or `error_code` of the wrong type, not an envelope) do **not** halt. Proof: `tests/gateway/test_account_errors.py` (73 tests). Not shown by any test: that the real provider's body has this shape (the shape is the documented one; the gateway has never met the provider).
10. **`log.refusals` of the status document is cumulative over every gateway session of the experiment** (the request log is appended across restarts), so the rule of GATEWAY 10.1 "stop the run when `log.refusals` has ..." fires on old counts after a restart. `watch_once.py` compares with the previous look. **FIXED (2026-12-08).** The status document's `log` also has `session`, `lines_this_session`, `outcomes_this_session`, `refusals_this_session` and `booked_usd_this_session` (the running gateway's session; the cumulative fields keep their names and meaning; `schema_version` stays 1: a key was added, none removed or changed). GATEWAY 10.1 and 7.8 and the watch rule of 4.11 / A.4 now use `log.refusals_this_session`. Proof: `tests/gateway/test_status_session_counters.py` (a real restart: the old session's refusal stays in `refusals`, is absent from `refusals_this_session`; the old rule fires after the restart, the new one does not).
11. **No `cb` command exists for `Ledger.reconcile_total`, for revoking an authorization, or for recording a head.** The runbook uses small Python programs (A.5) and `python -I -c`. Recommended: `cb budget reconcile` (owner-only, typed confirmation), `cb budget revoke` (no confirmation needed: it can only stop spending), `cb budget head`. **FIXED (2026-12-08).** `cb budget head LEDGER` (`SEQ:HASH`, `--json`), `cb budget revoke --experiment NAME --ledger PATH` (one appended entry through `revoke_authorization`; no confirmation, it can only stop spending; an unknown name writes nothing) and `cb budget reconcile --ledger PATH --console-cost USD --console-input-tokens N --console-output-tokens N [--model M]` (`--compare` read-only; booking through `Ledger.reconcile_total` only after the typed confirmation at a terminal, like `grant` and `authorize`; `--request-log` adds the ledger-versus-log check of the old helper). A.5 is replaced by a note and the phases that called the helpers use the commands. Proof: `tests/cli/test_cli_budget_ledger_commands.py` (63 tests; every ledger a temporary file).
12. **GATEWAY 13.7 versus the 30-day freshness**: 13.7 wants the price table dated the day of the run, the gateway accepts 30 days. The preflight enforces the strict reading from the canary stage on.
13. **GATEWAY 13.14 asks for one smoke-test trial, the task description for one request.** This runbook does both (3.5 and 3.7).
14. **GATEWAY 13.15 forbids a second ledger for the pilot's money**, while the task description asked for a separate throw-away ledger for the canary. This runbook uses the same ledger and a separate experiment name (`pilot-1-canary`), a separate gateway configuration and run directory, and a ceiling of 2 USD that counts the whole ledger (so the canary, repeated, cannot exceed 2 USD, and the pilot's 17 USD includes it).
15. **`cb status` of a run stopped immediately after the launch** reports `NOT_STARTED` units as `failed` in the journal counts (`failed 6, pending 6`); they are re-run by `cb resume` without being counted: only a reading trap. **FIXED (2026-12-08).** The journal counts of `cb status`, `cb status --json` and the end of `cb run` / `cb resume` have a `not_started` key: a unit whose batch never started a trial for it is `not_started`, not `failed` (`failed` holds only units that really failed), and the "unbalanced block" note says `not_started` too. `plan.json` keeps the raw journal state. Proof: `tests/runner/test_runner_status_not_started.py` (a run stopped after its first batch of never-started units: `failed 0, not_started 4, pending 4`; real failures still `failed`; resume finishes them).
16. **`docs/CLI.md` section 4 does not list `cb analyze --prereg` and `--min-valid-attempts`**, which exist (`cb analyze --help`) and which the freeze depends on: the preregistration is `configs/prereg/pilot-v1.toml`, a strict-schema TOML whose SHA-256 `cb analyze` prints. The file in the repository is still a template (`THIS IS A TEMPLATE`, K = 3) and untracked; the preflight reports it as `MANUAL` (`prereg.schema`) and `FAIL` (`prereg.file`: not tracked) until the OWNER has decided its numbers and it is committed.

## 12. Evidence: what was run to write this document

Run on 2026-12-08, WSL2 Ubuntu, Harbor 0.28.0, LiteLLM 1.112.2, Python 3.13.18, Docker engine 29.9.2. **Nothing contacted a provider and no real key or real ledger was used.** One Docker trial at a time, Harbor jobs prefixed `rb-` (the preflight's own default is `pilotpf-`),
scratch under `.scratch/rb/` (git-ignored); afterwards no container, network or image with these prefixes was left (containers before and after the last runs: 1 and 1, the other agents' relay).

**What the rehearsals were made of.** The test-suite's own fake provider (`tests/gateway/mock_upstream.py`) as a loopback server, with special answers added outside the repository: a provider-side 400 for a temperature above 1, the documented spend-limit sentence, a `usage` object with an undocumented field,
a delay per answer; an obviously fake key in a mode-0600 file; a **temporary ledger** on which the OWNER's confirmations were typed on a pseudo-terminal (so `isatty()` was true, exactly as in the OWNER's terminal, and `--yes-i-am-the-user` was never used); a **scratch git repository**
(`GIT_DIR` outside the real one, the same work tree) for the freeze tag, so that the real repository's HEAD, tags and index were not touched (checked before and after); the token profile of the plan came from a **real earlier local-model run** read only
(`.scratch/rt3/runs/local-smoke-20261207-205009`); the paid route ran **real Harbor and Docker trials** (oracle, nop and Terminus-2 through the gateway to the fake provider).

| Step | What was run | Result |
| --- | --- | --- |
| 0.3 | gateway, budget, gateway-review tests (`-n 4`, no Docker) | `1051 passed in 51.89s` |
| 0.3 | runner, harbor, cli gateway-route tests | `398 passed in 8.87s` |
| 0.3 | `pytest tests/gateway -m docker` (prefix `rb-`) | `2 passed, 336 deselected in 41.87s`; no `rb-` container or network left |
| 0.1, 0.7, 0.8 | `cb doctor`, `cb gateway verify`, `estimate`, `cb run --dry-run`, with and without ledger | as quoted; the dry run writes nothing (no run directory appeared) |
| 0.6 | `profile_from_run.py` on a real local run | 4 trials profiled, the plan block quoted in 0.6 |
| 0.11 | `--make-freeze-message` (with `--extra`), `git tag -a`, the preflight's schema and freeze checks, in a scratch repository, with a copy of the real `configs/prereg/pilot-v1.toml` | `strict schema ok`, 14 hashes verified; a misspelt key and a template header are caught (`FAIL` / `MANUAL`); one edited line turned `prereg.hashes` to FAIL; an amendment tag passed and its diff showed only budget lines |
| 7.1 | `cb analyze --prereg` on a finished rehearsal run; a flag that contradicts the file | the file's SHA-256 printed (equal to the freeze's), claim checks printed; `--confidence 0.9` refused (exit 2) |
| 7.3, 8.3, 8.4 | the disposal commands on copies of fake files: `shred -u`, `find -delete`, the process and container checks, the scrub `sed` | as documented |
| 2.2, 2.3 | `cb budget grant` / `authorize`: no terminal; wrong confirmation; right confirmation; a second grant of the same reference | exit 3, nothing written; exit 3; recorded; exit 1 (`already recorded`) |
| 2.4 | `cb budget status`, `verify`, `ledger.head()`, `--expected-head` right, wrong, malformed | `ok`; `PROBLEM: ... truncation` (exit 1); a traceback for a malformed one |
| 3.4 to 3.6 | the canary gateway, requests A, B, B2 and C, `canary_check.py` | `CANARY CHECK: PASS` (4 requests: 3 `ok`, 1 `unbilled_error`) |
| 3.6 | the provider's spend-limit sentence; an undocumented usage field (G2) | the gateway halted both times (`provider_account_error`, `anomaly`), `halted.json`, booked at the full reservation for G2; a restart cleared the halt |
| 3.7 | a canary trial spec dry run | `VERDICT: OK`, `budget gate: would pass: headroom 2 USD` |
| 4.4 | `cb gateway serve` under tmux, status, `/_cb/health` | RUNNING, `ready: yes`; the session ends with the gateway |
| 4.6 | Harbor's dry run on the generated config | `Dry run OK`, `--api-key-name CB_GATEWAY_TOKEN` selected, every ambient row not set, 0 token fragments printed |
| 4.8 to 4.10 | `cb run` without a ledger, without a terminal, with a wrong confirmation (all refused, nothing written); one real paid batch of 3 units (47 s); the first batch alone (`--max-batches 1`, exit 4) then `cb resume` | `3` then `12` units done, `cost_source gateway_log`, ledger equal to log |
| 4.9, 4.11 | `watch_once.py` before the run directory exists, during, between and after the batches | the alerts quoted; two explained ones from earlier drills |
| 5.2 | `cb stop` right after the launch and in the middle of a batch (a request in flight), then `cb resume` | exit 0 / run exit 4; all 12 units finished; reserved 0 after the stop |
| 5.4 | the authorization revoked during a batch | `budget stop ... [authorization_revoked]` (exit 4), `cb resume` refused until the OWNER re-authorized, then complete |
| 5.7 | the gateway killed with `kill -9` with a request in flight; `cb gateway recover` | the runner stopped with `gateway not available`; `recover` booked `0.0977328` USD; a second `recover` booked 0 |
| 6.4, 6.5 | `reconcile.py compare` against Console figures equal to, 0.01 above, 0.50 above and 0.05 below the ledger; `book` dry run and `--apply`, upward, zero and downward, on a copy | `OK`, `OK`, `OVER` (exit 1), `OK` within the phantom allowance; entries stored with both figures |
| 7.3, 8.1 | `--scan-key` on clean and dirty directories, `--history` on a scratch repository and on the real one | hits named by file only; the output holds no fragment; the real history: `no hit in 2 commit(s)` |
| 12 | the preflight: the current state; the simulated ready state; 14 single breakages of the ready state; the `design` and `canary` stages | below, and: every breakage turned the right line to `FAIL` |

**What changed after these rehearsals.** The rows 2.4, 3.8, 5 (stop the gateway, revoke), 5.7 and 6.4 to 6.5 above were run with the helper programs and the one-line Python commands that `cb budget head`,
`cb budget revoke` and `cb budget reconcile` now replace (A.5), and before the fixes of section 11 (items 1, 2, 3, 5, 6, 7, 9, 10, 11 and 15). The fixed behaviours are covered by tests on temporary ledgers, fake providers and real
`serve` subprocesses (the test named at each item of section 11), **not** by a new rehearsal of this whole runbook: the commands were run once by hand on a temporary ledger for the quoted texts of 2.4, 6.4 and 6.5, never against
Docker, a real ledger or a provider. A rehearsal of phases 3, 5 and 6 with the new commands has not been done; the OWNER may want it before the go decision.

**Not tested, and why (everything marked UNTESTED above):** anything with the real provider (the count endpoint, the real `usage`, the real error body, the real spend-limit sentence, a real bill); the Console (workspace, limit, key creation and deletion, the Cost and Usage pages);
the host's secret-request facility and the delivered file; a local-model dress rehearsal run (no local model may be used by this work: the profile tool was tried on an earlier real run); changing `[limits]` of a run from the command line; the OWNER's own terminal and `tmux attach`; a Windows sleep or reboot in the middle of a run; revoking a key and seeing the provider reject it (that needs a request).

### 12.1 The preflight in the repository's current state (no key, no ledger, no gateway configuration)

`scripts/pilot_preflight.sh --job-prefix rb- --tmpdir .scratch/rb/pf-current-full` (tests and the Docker test included; 3 minutes; exit 1):
```
CascadeBench paid-pilot preflight   stage: launch   experiment: pilot-1   2026-12-08T06:32:10Z
repository ~/projects/CascadeBench   HEAD 790d6c2 (modified)   logs .scratch/rb/pf-current-full/preflight/20261208T063024Z

STATUS  ID                       DETAIL
------  --                       ------
PASS    env.doctor               cb doctor crashed in its leftover scan (known bug); cb doctor --no-leftovers: 0 fail, 0 warn, 14 ok ; look for orphans with: docker ps -a
PASS    env.versions             Harbor 0.28.0, LiteLLM 1.112.2, Python 3.13.18, Docker engine 29.9.2: the versions GATEWAY.md was verified with
PASS    env.credentials          no provider or gateway credential variable is set in this shell
PASS    tests.gateway            tests/gateway, tests/budget, the gateway review tests, the runner's gateway tests: 1449 passed, 26 warnings in 60.46s (0:01:00) 
PASS    tests.docker             pytest tests/gateway -m docker: 2 passed, 336 deselected in 38.90s ; no rb- container left
FAIL    repo.clean               HEAD 790d6c2 has 50 modified tracked path(s): commit or stash them; every result row records the commit and a dirty tree cannot be reproduced
PASS    repo.ignores             git ignores the gateway run directory, *.key, *.token, .env.*, jobs/ and .scratch/
MANUAL  repo.ledger_policy       ledger/ledger.jsonl is NOT git-ignored (only ledger/gateway/ is): never run git add -A or git add ledger while a real ledger exists. The repo is public and the ledger holds t...
PASS    repo.no_key_shape        no tracked file outside tests/ holds a string shaped like a full provider key
PASS    prices.live              every rate of every model in the table is verified_live
FAIL    prices.fresh             the price table is dated 2026-12-05, today is 2026-12-08: re-read the live pricing page today (GATEWAY.md 13.7), update configs/pricing.toml, re-run
PASS    calendar.month           23 day(s) left in this month: the pilot must finish before the Console limit resets on the 1st
FAIL    spec.file                the experiment spec configs/experiments/pilot-1.toml does not exist (a filled copy of configs/experiments/gateway-pilot-template.toml)
FAIL    spec.estimate            no spec, so no gateway plan to estimate
FAIL    spec.dry_run             no spec to dry-run
MANUAL  prereg.schema            configs/prereg/pilot-v1.toml: strict schema ok; sha256 9a48e1602c8136aa...; K 3, min valid 2, support lower bound 0.6 on 18 trials over 6 pairs, max unresolved 0.1; the file ...
FAIL    prereg.file              configs/prereg/pilot-v1.toml is not tracked by git: commit it, then freeze it
FAIL    prereg.freeze            no tag prereg-pilot-1: the freeze record (docs/PILOT_RUNBOOK.md 0.11) has not been made
FAIL    prereg.hashes            no freeze record to verify the family, scorer, spec and plan hashes against
FAIL    rehearsal.complete       no --rehearsal-dir: the local dress rehearsal (docs/PILOT_RUNBOOK.md 0.6) has not been named
FAIL    rehearsal.health         no rehearsal run directory: the oracle and nop rows cannot be read
FAIL    rehearsal.profile        no rehearsal: the plan's token profile cannot be traced to it
FAIL    owner.checklist          no docs/HUMAN_REVIEW_SIGNOFF.md: the owner's answers A to K of docs/HUMAN_REVIEW_CHECKLIST.md are not recorded (docs/PILOT_RUNBOOK.md 0.10)
FAIL    console.record           no ledger/console-record.txt: the owner's Console setup (docs/OWNER_SETUP.md) is not recorded
FAIL    key.file                 no gateway configuration configs/gateway/pilot-1.toml, so the key file it names is unknown
FAIL    gateway.config           the pilot gateway configuration configs/gateway/pilot-1.toml does not exist (copy src/cascadebench/gateway/examples/gateway.example.toml)
FAIL    gateway.verify           no configuration to verify
FAIL    ledger.verify            no ledger at ledger/ledger.jsonl (the owner records the grant and the authorization: docs/PILOT_RUNBOOK.md phase 2)
FAIL    ledger.grant             no ledger
FAIL    ledger.authorization     no ledger
FAIL    isolation.probe          no spec, so no task image to probe
FAIL    canary.record            no ledger/canary-record.txt: the supervised canary (docs/PILOT_RUNBOOK.md phase 3) is not recorded as done and compared with the Console (GATEWAY.md 13.14)
MANUAL  manual.prices_live       a person reads the provider's live pricing page today and confirms configs/pricing.toml (as_of, every rate) matches it
MANUAL  manual.prereg_read       the owner has read the frozen preregistration (thresholds, models, K, stopping rule) and agrees: it is the document the report will be judged against
MANUAL  manual.key_never_in_chat the key never appeared in a chat message, a command line, a ticket or a screenshot; if it did, revoke it now and make a new one (docs/PILOT_RUNBOOK.md phase 8)
MANUAL  manual.owner_present     the owner is at the terminal for the launch and for the first hour, with the Console open (revoking the key is the emergency stop)

RESULT: NOT READY: 21 FAIL, 6 MANUAL, 9 PASS. The paid pilot must not start (docs/PILOT_RUNBOOK.md, abort table).
```
The failures are the missing pieces, as intended: no spec, no gateway configuration, a preregistration that exists only as an untracked template (`prereg.schema` is `MANUAL`: it loads, its header still says template; `prereg.file` FAILs: not committed), no freeze, no rehearsal named, no sign-off,
no Console record, no key, no ledger, no canary record, and a repository with many modified tracked paths (other agents' uncommitted work) and a price table dated three days ago. The `PASS` lines are real:
the 1,449 gateway-related tests passed on the installed versions, the Docker test passed and left nothing behind, no credential variable is set in this shell, the ignore rules cover the gateway run directory.
The `repo.ledger_policy` line above is from before line 28 of `.gitignore` became `/ledger/*`; today the preflight prints
`PASS repo.ledger_policy ledger/ledger.jsonl is git-ignored ...` (7.4).

### 12.2 The preflight in a simulated ready state (fakes only)

The fake key, the fake provider, the temporary ledger (granted and authorized by typed confirmations), the freeze tag in a scratch git repository, the plan built from a real local run, a Console record and a canary record written as fixtures.
`--allow-fake-upstream` is on, and the script says so in its header and in its last line; exit 0:
```
CascadeBench paid-pilot preflight   stage: launch   experiment: rb-sim   2026-12-08T06:34:22Z
repository ~/projects/CascadeBench   HEAD 2b5d631 (clean)   logs .scratch/rb/pf-sim/preflight/20261208T063210Z
*** SIMULATION: --allow-fake-upstream is on. This table proves the script works, NOT that the pilot may run. ***

STATUS  ID                       DETAIL
------  --                       ------
PASS    env.doctor               cb doctor crashed in its leftover scan (known bug); cb doctor --no-leftovers: 0 fail, 0 warn, 14 ok ; look for orphans with: docker ps -a
PASS    env.versions             Harbor 0.28.0, LiteLLM 1.112.2, Python 3.13.18, Docker engine 29.9.2: the versions GATEWAY.md was verified with
PASS    env.credentials          no provider or gateway credential variable is set in this shell
PASS    tests.gateway            tests/gateway, tests/budget, the gateway review tests, the runner's gateway tests: 1449 passed, 26 warnings in 59.43s 
PASS    tests.docker             pytest tests/gateway -m docker: 2 passed, 336 deselected in 41.83s ; no rb- container left
PASS    repo.clean               HEAD 2b5d631, no modified tracked file: results can be tied to this commit
PASS    repo.ignores             git ignores the gateway run directory, *.key, *.token, .env.*, jobs/ and .scratch/
MANUAL  repo.ledger_policy       ledger/ledger.jsonl is NOT git-ignored (only ledger/gateway/ is): never run git add -A or git add ledger while a real ledger exists. The repo is public and the ledger holds t...
PASS    repo.no_key_shape        no tracked file outside tests/ holds a string shaped like a full provider key
PASS    prices.live              every rate of claude-opus-5-5 is verified_live
PASS    prices.fresh             the price table is dated today (2026-12-08)
PASS    calendar.month           23 day(s) left in this month: the pilot must finish before the Console limit resets on the 1st
PASS    spec.file                .scratch/rb/sim/experiments/rb-sim.toml: experiment rb-sim, 2 task(s), attempts 2, gateway condition(s) opus-gw
PASS    spec.estimate            cb gateway estimate on ~/projects/CascadeBench/.scratch/rb/sim/gateway/rb-sim-plan.toml: OK (largest safe concurrency 76, plan concurrency 2)
PASS    spec.concurrency         launch concurrency 2 = the plan's, within the gateway's max_concurrent 2 and the largest safe 76
PASS    spec.dry_run             cb run --dry-run: spec 75b1b057b323, 1 gateway condition(s), budget gate: would pass: headroom 16.6927072 USD, available 16.6927072 USD
PASS    prereg.schema            .scratch/rb/sim/docs/prereg-pilot.toml: strict schema ok; sha256 8331d5a78bcb10e0...; K 2, min valid 2, support lower bound 0.6 on 18 trials over 6 pairs, max unresolved 0.1
PASS    prereg.file              .scratch/rb/sim/docs/prereg-pilot.toml is committed and unchanged; sha256 8331d5a78bcb10e0...
PASS    prereg.freeze            tag prereg-rb-sim on commit 2b5d631598, an ancestor of HEAD
PASS    prereg.hashes            14 recorded hash(es) match the working tree and the spec hash
PASS    rehearsal.complete       .scratch/rt3/runs/local-smoke-20261207-205009: 12 of 12 units done, 4 valid local-model row(s), 0 unresolved, same tasks as the spec: True
PASS    rehearsal.health         oracle: 4 row(s) all reward 1; nop: 4 row(s) all 0 on corrections and 1 on controls
PASS    rehearsal.profile        ~/projects/CascadeBench/.scratch/rb/sim/gateway/rb-sim-plan.toml carries the profile of this rehearsal's results.jsonl (sha256 5fe8e5ebfadf1a9c...)
PASS    owner.checklist          .scratch/rb/sim/docs/HUMAN_REVIEW_SIGNOFF.md: all eleven answered yes; sign-off: Rehearsal Owner, 2026-12-08
PASS    console.record           owner attests: limit 17 USD, auto-reload off, geography global, dedicated key, read on 2026-12-08
PASS    key.file                 ~/projects/CascadeBench/.scratch/rb/sim/key/fake.key: mode 600, owner <user>, 28 bytes, filesystem ext2/ext3, inside the repo but git-ignored (content not read)
PASS    gateway.config           pilot gateway .scratch/rb/sim/gateway/rb-sim.toml: ceiling 17, per-trial cap 4.00, uncertain-spend bound 2.00, models claude-opus-5-5, upstream http://127.0.0.1:40137
PASS    gateway.verify           cb gateway verify --config .scratch/rb/sim/gateway/rb-sim.toml: READY
PASS    ledger.filesystem        the ledger directory is on the Linux filesystem (ext2/ext3)
PASS    ledger.verify            cb budget verify: 518 entries, head 518 a686ca5b1e22177b, anchored yes, torn tail 0 bytes 
MANUAL  ledger.head              no --expected-head given: record the head (518:a686ca5b1e22177b61a9...) in the report and pass it next time
PASS    ledger.grant             granted 17 USD = the ceiling; spent 0.3072928, reserved 0, available 16.6927072
PASS    ledger.authorization     experiment rb-sim is authorized up to 17 USD (at most 17); spent 0.3072928, headroom 16.6927072
PASS    isolation.probe          the isolation probe passed on fertilizer-0-d66a8cec; every task has the same Dockerfile and docker-compose.yaml (image fae0580db03a5dc3)
PASS    canary.record            canary 2026-12-06 passed, Console delta 0.00 USD, models claude-opus-5-5
MANUAL  manual.prices_live       a person reads the provider's live pricing page today and confirms configs/pricing.toml (as_of, every rate) matches it
MANUAL  manual.prereg_read       the owner has read the frozen preregistration (thresholds, models, K, stopping rule) and agrees: it is the document the report will be judged against
MANUAL  manual.key_never_in_chat the key never appeared in a chat message, a command line, a ticket or a screenshot; if it did, revoke it now and make a new one (docs/PILOT_RUNBOOK.md phase 8)
MANUAL  manual.owner_present     the owner is at the terminal for the launch and for the first hour, with the Console open (revoking the key is the emergency stop)

RESULT (SIMULATION): no FAIL; 6 MANUAL, 33 PASS. This is a rehearsal against a fake provider: not a go.
```
The `repo.ledger_policy` line above is from before line 28 of `.gitignore` became `/ledger/*`; today the preflight prints
`PASS repo.ledger_policy ledger/ledger.jsonl is git-ignored ...` (7.4).

## Appendix A. The helper programs

Save each to `.scratch/pilot/<name>` (git-ignored) with the Write tool or a heredoc whose delimiter is quoted. They read the ledger, the gateway's status document and request log, and the run directory; none reads the key; none prints the gateway token. All were run, as quoted above. They need `source scripts/env.sh`
and are run with `python -I`.

### A.1 `canary_request.py`: one Terminus-2-shaped request through the running gateway (phase 3.5)

Save as `.scratch/pilot/canary_request.py`.

```python
"""One Terminus-2-shaped request through the running gateway (the canary of docs/PILOT_RUNBOOK.md, phase 3).

    python -I canary_request.py --gateway-json RUN_DIR/gateway.json --model claude-opus-5-5 \
        [--max-tokens 32] [--repeat 0] [--temperature T] [--user-id ID] [--session-id ID]

* The body has the shape LiteLLM sends for Terminus-2 (docs/GATEWAY.md section 4): ``model``,
  ``max_tokens``, one user message whose content is a list with one text block carrying
  ``cache_control``; the headers are LiteLLM's (``anthropic-version``, ``accept``, ``user-agent``)
  plus ``X-Session-ID``.
* The gateway's per-run token is read from the token file named in ``gateway.json`` (mode 0600
  required); it is sent in ``x-api-key`` and never printed.  The provider key never appears here.
* ``--repeat K`` adds K sentences (about 17 tokens each) to make the prompt realistic in size.
* ``--temperature 5`` makes a request the gateway accepts and the provider rejects (the error-body
  probe; Opus 5.5 rejects any value, Sonnet 5.5 and Haiku 5.5 any value but 1.0, every model 5);
  ``--user-id rb-spend-limit`` is only meaningful against the rehearsal's fake provider.
* Exactly one attempt is made (no retry).  Exit status: 0 for HTTP 200 with a usage object, 1 for
  any other answer, 2 for a usage error.
"""

from __future__ import annotations

import argparse
import json
import stat
import sys
from importlib import metadata
from pathlib import Path

import httpx

SENTENCE = "The quick brown fox jumps over the lazy dog while the committee reviews the budget. "


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway-json", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--max-tokens", type=int, default=32)
    parser.add_argument("--repeat", type=int, default=0)
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument("--user-id", default=None)
    parser.add_argument("--session-id", default="canary-1")
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args()

    info = json.loads(Path(args.gateway_json).read_text(encoding="utf-8"))
    token_path = Path(info["token_file"])
    mode = stat.S_IMODE(token_path.stat().st_mode)
    if mode & 0o077:
        print(f"refusing: token file {token_path} has mode {mode:04o}", file=sys.stderr)
        return 2
    token = token_path.read_text(encoding="ascii").strip()
    url = f"http://{info['host']}:{info['port']}/v1/messages"

    prompt = "Reply with the single word: ok. " + SENTENCE * args.repeat
    body: dict[str, object] = {
        "model": args.model,
        "max_tokens": args.max_tokens,
        "messages": [
            {
                "role": "user",
                "content": [{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}],
            }
        ],
    }
    if args.temperature is not None:
        body["temperature"] = args.temperature
    if args.user_id is not None:
        body["metadata"] = {"user_id": args.user_id}
    headers = {
        "content-type": "application/json",
        "accept": "application/json",
        "anthropic-version": "2023-06-01",
        "user-agent": f"litellm/{metadata.version('litellm')}",
        "x-api-key": token,
        "x-session-id": args.session_id,
    }
    print(
        f"POST {url} model={args.model} max_tokens={args.max_tokens} prompt_chars={len(prompt)} "
        f"session={args.session_id}" + (f" temperature={args.temperature}" if args.temperature is not None else "")
    )
    try:
        response = httpx.post(url, headers=headers, content=json.dumps(body), timeout=args.timeout)
    except httpx.HTTPError as exc:
        print(f"no answer: {type(exc).__name__}")
        return 1
    print(f"HTTP {response.status_code}")
    for name in sorted(response.headers):
        if name.startswith("x-cascadebench") or name in ("request-id", "retry-after", "anthropic-ratelimit-requests-remaining"):
            print(f"  header {name}: {response.headers[name]}")
    try:
        answer = response.json()
    except ValueError:
        print("  body is not JSON:", response.text[:300].replace(token, "[token]"))
        return 1
    print(json.dumps(answer, indent=2, sort_keys=True))
    if response.status_code == 200 and isinstance(answer, dict) and isinstance(answer.get("usage"), dict):
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
```

### A.2 `canary_check.py`: judge the canary requests from the gateway's own request log (phase 3.6)

Save as `.scratch/pilot/canary_check.py`.

```python
"""Judge the canary requests from the gateway's own request log (docs/PILOT_RUNBOOK.md, phase 3).

    python -I canary_check.py --config GATEWAY.toml [--from-line N] [--expect ok,ok,unbilled_error]

Reads ``requests.jsonl`` of the gateway's run directory and ``collect_status`` (the same document
as ``cb gateway status --json``); contacts nothing and prints no secret.  For every log line from
``--from-line`` on (1-based) it applies the pass criteria of the runbook:

  ok               status 200, billing exact, input_bound_source count_tokens, real prompt tokens
                   not above input_bound_tokens, booked == actual <= reserved, no refusal
  unbilled_error   a provider error body that the gateway booked as zero (release)
  anything else    FAIL (refused, uncertain, anomaly)

and, once, the state of the gateway: not halted, ledger verifies, nothing left reserved.
``--expect`` is the list of outcomes you intended, in order; a different outcome is a FAIL.
Exit status 1 if anything failed.
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

from cascadebench.gateway.config import load_config
from cascadebench.gateway.status import collect_status


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--from-line", type=int, default=1)
    parser.add_argument("--expect", default="")
    args = parser.parse_args()
    config = load_config(args.config)
    log_path = Path(config.request_log_path)
    lines = [json.loads(x) for x in log_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    chosen = lines[args.from_line - 1 :]
    expected = [x for x in args.expect.split(",") if x]
    failures = 0

    def verdict(ok: bool, text: str) -> None:
        nonlocal failures
        if not ok:
            failures += 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {text}")

    print(f"{len(chosen)} request(s) in {log_path} from line {args.from_line}")
    if expected:
        verdict(len(expected) == len(chosen), f"{len(chosen)} request(s) logged, {len(expected)} expected")
    for number, row in enumerate(chosen, start=args.from_line):
        outcome = row.get("outcome")
        tokens = row.get("tokens") or {}
        prompt = sum(int(tokens.get(k) or 0) for k in ("input", "cache_read", "cache_write_5m", "cache_write_1h"))
        print(
            f"line {number}: {row.get('request_id')} model {row.get('model')} outcome {outcome} "
            f"status {row.get('status')} refusal {row.get('refusal')} billing {row.get('billing')} "
            f"bound {row.get('input_bound_tokens')} ({row.get('input_bound_source')}) "
            f"prompt {prompt} output {tokens.get('output')} reserved {row.get('reserved_usd')} "
            f"booked {row.get('booked_usd')}"
        )
        if expected and number - args.from_line < len(expected):
            verdict(outcome == expected[number - args.from_line], f"outcome is {expected[number - args.from_line]}")
        if outcome == "ok":
            verdict(row.get("status") == 200 and row.get("refusal") is None, "HTTP 200 and no refusal")
            verdict(row.get("billing") == "exact", "billing is exact (the usage object was complete and modelled)")
            verdict(row.get("input_bound_source") == "count_tokens",
                    "input bound came from the provider's count endpoint (not the byte fallback)")
            bound = row.get("input_bound_tokens")
            verdict(isinstance(bound, int) and prompt <= bound,
                    f"real prompt tokens {prompt} are not above the bound {bound}")
            if isinstance(bound, int) and prompt:
                print(f"         bound / real prompt = {bound / prompt:.2f} (the margin is 10 percent + 512 tokens)")
            booked, actual, reserved = (Decimal(str(row.get(k) or 0)) for k in ("booked_usd", "actual_usd", "reserved_usd"))
            verdict(booked == actual and booked <= reserved, f"booked {booked} = actual {actual} and within the reservation {reserved}")
        elif outcome == "unbilled_error":
            verdict(Decimal(str(row.get("booked_usd") or 0)) == 0 and row.get("billing") in ("none", None),
                    "the provider's error body was recognised and booked as zero")
            print(f"         provider answered HTTP {row.get('upstream_status')}")
        else:
            verdict(False, f"unexpected outcome {outcome!r}: {row.get('reason')}")
    status = collect_status(config)
    verdict(status["halted"] is False, f"gateway not halted ({status.get('halt_reason')})")
    verdict(status["ledger"]["ok"] is True, "ledger verifies")
    verdict(Decimal(status["reserved_usd"] or "0") == 0, f"nothing left reserved (reserved {status['reserved_usd']})")
    print(f"  ledger: spent {status['spent_usd']} reserved {status['reserved_usd']} available {status['available_under_ceiling_usd']}")
    print("CANARY CHECK:", "PASS" if failures == 0 else f"FAIL ({failures})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
```

### A.3 `profile_from_run.py`: the token profile of a local dress rehearsal as a plan block (phase 0.6)

Save as `.scratch/pilot/profile_from_run.py`.

```python
"""Turn the trajectories of a local dress rehearsal into the token profile of the gateway's plan.

    python -I profile_from_run.py RUN_DIR [--condition local-qwen] [--margin 1.5] [--max-turns 30] \
        [--id haiku-gw --model claude-haiku-5-5 --trials 108 --max-tokens 8192 --effort medium]

Reads ``RUN_DIR/results.jsonl`` (which units are valid trials of the condition) and, for each, the
Terminus-2 trajectory in ``RUN_DIR/jobs/<job>/<trial>/agent/trajectory.json`` (Harbor's ATIF file:
one ``metrics`` object per agent step with ``prompt_tokens``, ``completion_tokens``,
``cached_tokens``).  It prints the measured shape and a ``[[conditions]]`` fragment for the plan of
``cb gateway estimate`` (docs/GATEWAY.md section 9):

* ``typical``     each quantity at its median over the trials
* ``pessimistic`` each quantity at its own 90th percentile; ``requests``, ``tool_result_tokens``
                  and ``output_tokens`` multiplied by ``--margin`` (default 1.5), ``prefix_tokens``
                  not: an API model can take more steps and write more than a local one, so the
                  margin is a judgement the preregistration must state, not a measurement;
                  then bounded: ``requests`` at most ``--max-turns``, and the last request's
                  prompt at most ``max_prompt_tokens`` (the tool result cut first, then the output)
* ``uncached_input_tokens`` an assumption in both: 150 (typical), 300 (pessimistic)

and the line ``# profile-source: RESULTS sha256:<hash of results.jsonl>`` that the preflight
checks, so the plan can be traced to the rehearsal it came from.  Reads files only.
A LOCAL model's tokens are not an API model's: the profile is a first estimate.  Only the first
batch of the paid run gives measured per-trial costs (``cb gateway estimate --results-dir``); the
canary's gateway log (``--gateway-log``) adds only the largest reservation of one request.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from pathlib import Path


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    k = (len(ordered) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def trial_shape(path: Path) -> dict[str, float] | None:
    trajectory = json.loads(path.read_text(encoding="utf-8"))
    steps = [s for s in trajectory.get("steps", []) if s.get("source") == "agent" and s.get("metrics")]
    if not steps:
        return None
    prompts = [int(s["metrics"]["prompt_tokens"]) for s in steps]
    outputs = [int(s["metrics"]["completion_tokens"]) for s in steps]
    cached = [int(s["metrics"].get("cached_tokens") or 0) for s in steps]
    growth = [prompts[i] - prompts[i - 1] for i in range(1, len(prompts))]
    appended = statistics.fmean(growth) if growth else 0.0
    out = statistics.fmean(outputs)
    return {
        "requests": len(steps),
        "prefix": prompts[0],
        "output": out,
        "tool_result": max(0.0, appended - out),
        "max_prompt": max(prompts),
        "uncached_after_first": statistics.fmean([p - c for p, c in zip(prompts[1:], cached[1:])]) if len(prompts) > 1 else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir")
    parser.add_argument("--condition", default=None, help="condition id of the local model (default: every route=local row)")
    parser.add_argument("--margin", type=float, default=1.5)
    parser.add_argument("--id", default="opus-gw")
    parser.add_argument("--model", default="claude-opus-5-5")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--max-turns", type=int, default=None, help="the paid condition's step limit (max_turns): the pessimistic requests never exceed it")
    args = parser.parse_args()
    run = Path(args.run_dir)
    results = run / "results.jsonl"
    raw = results.read_bytes()
    rows = [json.loads(x) for x in raw.decode("utf-8").splitlines() if x.strip()]
    chosen = [
        r for r in rows
        if r.get("valid") and (r.get("condition") == args.condition if args.condition else r.get("route") == "local")
    ]
    shapes, missing = [], 0
    for row in chosen:
        files = sorted((run / "jobs" / str(row.get("job"))).glob(f"{row.get('trial')}/agent/trajectory.json"))
        shape = trial_shape(files[0]) if files else None
        if shape is None:
            missing += 1
        else:
            shapes.append(shape)
    if not shapes:
        print(f"no trajectory found for {len(chosen)} valid row(s) of the condition: nothing to profile", file=sys.stderr)
        return 1
    keys = ("requests", "prefix", "output", "tool_result", "max_prompt")
    print(f"trials profiled: {len(shapes)} of {len(chosen)} valid row(s) ({missing} without a trajectory)")
    print(f"{'':14}{'min':>9}{'median':>9}{'p90':>9}{'max':>9}")
    for key in keys:
        column = [s[key] for s in shapes]
        print(f"{key:14}{min(column):9.0f}{statistics.median(column):9.0f}{pct(column, 0.9):9.0f}{max(column):9.0f}")
    digest = hashlib.sha256(raw).hexdigest()

    def shape_at(q: float | None, factor: float) -> dict[str, int]:
        pick = (lambda col: statistics.median(col)) if q is None else (lambda col: pct(col, q))
        return {
            "requests": max(1, math.ceil(pick([s["requests"] for s in shapes]) * factor)),
            "prefix_tokens": math.ceil(pick([s["prefix"] for s in shapes])),
            "tool_result_tokens": math.ceil(pick([s["tool_result"] for s in shapes]) * factor),
            "output_tokens": math.ceil(pick([s["output"] for s in shapes]) * factor),
            "uncached_input_tokens": 150 if q is None else 300,
        }

    typical, pessimistic = shape_at(None, 1.0), shape_at(0.9, args.margin)
    max_prompt = math.ceil(max(s["max_prompt"] for s in shapes) * args.margin)
    # The pessimistic trial is bounded by two limits the plan states (the owner's decision of 2026-12-15,
    # docs/PREREGISTRATION.md 12): its requests never exceed the step limit, and its last prompt
    # (prefix + (requests - 1) x (tool result + output) + uncached) never exceeds max_prompt_tokens. To fit,
    # the tool result per request is cut first and the output per request (the dearer tokens) only if needed.
    bounded = []
    if args.max_turns is not None and pessimistic["requests"] > args.max_turns:
        bounded.append(f"requests {pessimistic['requests']} -> {args.max_turns} (the step limit)")
        pessimistic["requests"] = args.max_turns
    last = pessimistic["prefix_tokens"] + (pessimistic["requests"] - 1) * (pessimistic["tool_result_tokens"] + pessimistic["output_tokens"]) + pessimistic["uncached_input_tokens"]
    if last > max_prompt and pessimistic["requests"] > 1:
        room = max(0, (max_prompt - pessimistic["prefix_tokens"] - pessimistic["uncached_input_tokens"]) // (pessimistic["requests"] - 1))
        before = (pessimistic["tool_result_tokens"], pessimistic["output_tokens"])
        pessimistic["output_tokens"] = max(1, min(pessimistic["output_tokens"], room))
        pessimistic["tool_result_tokens"] = max(0, min(pessimistic["tool_result_tokens"], room - pessimistic["output_tokens"]))
        bounded.append(f"last prompt {last} -> at most {max_prompt}: tool result {before[0]} -> {pessimistic['tool_result_tokens']}, output {before[1]} -> {pessimistic['output_tokens']} per request")
    print()
    print(f"# profile-source: {results} sha256:{digest}")
    print("[[conditions]]")
    print(f'id = "{args.id}"')
    print(f'model = "{args.model}"')
    print(f'effort = "{args.effort}"')
    print(f"trials = {args.trials}")
    print(f"max_tokens = {args.max_tokens}")
    print(f"max_prompt_tokens = {max_prompt}   # the largest prompt seen in the rehearsal x {args.margin}")
    for note in bounded:
        print(f"# pessimistic bound: {note}")
    for name, shape in (("typical", typical), ("pessimistic", pessimistic)):
        print(f"\n[conditions.{name}]")
        for key, value in shape.items():
            print(f"{key} = {value}")
    print(
        "\n# uncached_input_tokens is an ASSUMPTION (a local server's cache is not the API's). A LOCAL model's steps and\n"
        "# tokens are not an API model's: this is a first estimate. Only the first batch of the paid run gives measured\n"
        "# per-trial costs (cb gateway estimate --results-dir); the canary adds only the largest reservation of one request.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### A.4 `watch_once.py`: one look at a running pilot: alerts and facts (phases 4 and 5)

Save as `.scratch/pilot/watch_once.py`.

```python
"""One look at a running paid pilot (docs/PILOT_RUNBOOK.md phase 4): read-only, prints no secret.

    python -I watch_once.py --config GATEWAY.toml --run-dir RUN_DIR [--state FILE]
                            [--expected-per-trial USD] [--stuck-minutes 10]

Combines ``collect_status`` (the gateway's status document: the same as ``cb gateway status --json``)
and ``cascadebench.runner.status`` (the same as ``cb status``).  With ``--state FILE`` it remembers the
previous look (the refusal counts of the running gateway session and the spend) and reports what is NEW
since then.  After a restart of the gateway the counts start again from the new session's: old ones never alert.
Prints one line per fact and the word ALERT at the start of every line that needs a person.
Exit status: 0 nothing to do, 1 at least one ALERT.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from cascadebench.gateway.config import load_config
from cascadebench.gateway.status import collect_status
from cascadebench.runner import status as run_status

STOP_CODES = {
    "ceiling_exhausted", "authorization_exhausted", "grant_exhausted", "no_authorization",
    "authorization_revoked", "request_limit", "halted", "ledger_unverifiable", "ledger_unavailable",
    "internal_error", "stale_prices", "provider_account_error", "request_too_costly",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--state", default=None)
    parser.add_argument("--expected-per-trial", default=None)
    parser.add_argument("--stuck-minutes", type=float, default=10.0)
    args = parser.parse_args()
    config = load_config(args.config)
    doc = collect_status(config)
    try:
        run = run_status(Path(args.run_dir))
    except Exception:  # no run directory yet (before the first launch)
        run = None
    previous = {}
    if args.state and Path(args.state).is_file():
        previous = json.loads(Path(args.state).read_text(encoding="utf-8"))
    alerts = 0

    def say(text: str, alert: bool = False) -> None:
        nonlocal alerts
        alerts += 1 if alert else 0
        print(("ALERT " if alert else "      ") + text)

    now = datetime.now(UTC)
    say(f"{now:%H:%M:%SZ} experiment {doc['experiment']}: ready={doc['ready']} halted={doc['halted']} running={doc['running']}",
        alert=not doc["ready"] or doc["halted"])
    for reason in doc["not_ready_reasons"]:
        say(f"not ready: {reason}", alert=True)
    for warning in doc["warnings"]:
        say(f"warning: {warning}")
    spent, reserved = Decimal(doc["spent_usd"] or 0), Decimal(doc["reserved_usd"] or 0)
    ceiling = Decimal(doc["ceiling_usd"])
    say(f"ledger: spent {spent} + reserved {reserved} of ceiling {ceiling}; available {doc['available_under_ceiling_usd']}; "
        f"this experiment spent {doc['experiment_spent_usd']}, authorization {doc['authorization_usd']}, headroom {doc['experiment_headroom_usd']}",
        alert=not doc["ledger"]["ok"] or spent + reserved > ceiling)
    if previous.get("spent"):
        delta = spent - Decimal(previous["spent"])
        say(f"spent since the last look ({previous.get('at')}): {delta} USD")
    # what is new in the request log.  `log.refusals` is cumulative over every gateway session of the
    # experiment (the log is appended across restarts), so a rule on it fires on the counts of a session
    # that is over; `log.refusals_this_session` counts the running session only (GATEWAY.md 10.1).
    log = doc["log"]
    session = log.get("session")
    now_refused = log.get("refusals_this_session")
    if now_refused is None:  # a gateway package without the per-session counters: the old, cumulative field
        now_refused = log.get("refusals") or {}
    old = previous.get("refusals", {}) if previous.get("session") == session else {}
    for code, count in sorted(now_refused.items()):
        new = count - old.get(code, 0)
        if new > 0:
            say(f"{new} new request(s) refused or flagged '{code}' (gateway session {session}: total {count})",
                alert=code in STOP_CODES)
    say(f"request log: {log['lines']} lines in all, outcomes {log['outcomes']}, booked {log['booked_usd']} USD; "
        f"this gateway session ({session}): {log.get('lines_this_session', '?')} lines")
    for kind in ("uncertain", "anomaly"):
        n = (log.get("outcomes") or {}).get(kind, 0)
        if n > previous.get("outcomes", {}).get(kind, 0):
            say(f"{n} request(s) with outcome '{kind}' (billing could not be established or an assumption broke)", alert=True)
    # the log and the ledger must agree on what this experiment spent
    booked = Decimal(log["booked_usd"] or 0)
    exp_spent = Decimal(doc["experiment_spent_usd"] or 0)
    if exp_spent != booked:
        say(f"the ledger says this experiment spent {exp_spent} but the request log booked {booked}: "
            f"difference {exp_spent - booked} (a dead session's recovered spend, an adjustment or a spend the log does not show)", alert=True)
    # in flight
    if doc["open_reservations"]:
        biggest = max(Decimal(r["amount_usd"]) for r in doc["open_reservations"])
        say(f"{len(doc['open_reservations'])} reservation(s) open, together {reserved} USD (largest {biggest}); at most max_concurrent x per_request_cap = "
            f"{config.max_concurrent} x {config.per_request_cap_usd} is normal",
            alert=reserved > config.max_concurrent * config.per_request_cap_usd)
    # per trial
    cap = doc["per_session_cap_usd"]
    for key, row in sorted(doc["sessions"].items(), key=lambda kv: Decimal(kv[1]["committed_usd"]), reverse=True)[:3]:
        say(f"trial {key[:48]}: committed {row['committed_usd']} of cap {cap}, {row['requests']} request(s)"
            + (" (stopped by its own cap)" if row.get("refused_for_cap") else ""),
            alert=Decimal(row["committed_usd"]) >= Decimal(cap or 0) * Decimal("0.75") and not row.get("refused_for_cap"))
    # silence while a batch is open
    last = doc["last_request_at"]
    if run is not None and run.open_batches and doc["running"]:
        if last:
            age = (now - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() / 60
            say(f"last model request {age:.1f} minute(s) ago (batch {', '.join(run.open_batches)} is open)", alert=age > args.stuck_minutes)
        else:
            say("a batch is open but the gateway has seen no request yet")
    # the runner
    if run is None:
        say("runner: no run directory yet")
    else:
        states = ", ".join(f"{k} {v}" for k, v in sorted(run.states.items()))
        say(f"runner: units {run.n_units}: {states}; accepted statuses {dict(run.statuses)}; batches closed {len(run.closed_batches)} open {len(run.open_batches)}; complete {run.complete}")
        for note in run.notes:
            say(f"runner note: {note}", alert="blocked" in note or "attribution" in note)
        if run.damaged_trials:
            say(f"damaged trials: {', '.join(run.damaged_trials)}", alert=True)
    if args.expected_per_trial and run is not None:
        rows = [json.loads(x) for x in (Path(args.run_dir) / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()] \
            if (Path(args.run_dir) / "results.jsonl").exists() else []
        costs = [Decimal(r["cost_usd"]) for r in rows if r.get("route") == "gateway" and r.get("cost_usd") is not None]
        if costs:
            mean = sum(costs) / len(costs)
            say(f"finished gateway trials: {len(costs)}, mean cost {mean:.4f} USD (expected {args.expected_per_trial}, the runner halts at 2x)",
                alert=mean > 2 * Decimal(args.expected_per_trial))
    if args.state:
        Path(args.state).write_text(json.dumps({
            "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "spent": str(spent), "refusals": now_refused,
            "session": session, "outcomes": log.get("outcomes") or {},
        }), encoding="utf-8")
    print("ALERTS: %d" % alerts if alerts else "no alert")
    return 1 if alerts else 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### A.5 `reconcile.py` is gone: `cb budget reconcile` replaces it (phase 6)

The helper program that compared the ledger with the request log and the Console, and booked the difference with `Ledger.reconcile_total`, is replaced by `cb budget reconcile`
(`docs/CLI.md` section 5; code `src/cascadebench/cli/budget.py` and `src/cascadebench/cli/reconcile.py`, tests `tests/cli/test_cli_budget_ledger_commands.py`). Nothing needs to be saved to `.scratch/pilot/` for phase 6 any more.

| What the helper did | The command |
| --- | --- |
| `compare ... --console-total USD` | `cb budget reconcile --ledger L --compare --console-cost USD --console-input-tokens N --console-output-tokens N [--model M] [--request-log requests.jsonl]`: read-only, exit 0 only for `OK` |
| the ledger against the gateway's request log, request by request | the same command with `--request-log` (`LOG_DIFFERS` when they disagree) |
| the tokens "to set beside the Usage page" (read from the log) | typed in by the OWNER from the Usage page and **compared** with the tokens of the requests the ledger booked from the provider's own usage (`TOKENS_DIFFER`) |
| `book ... --provider-total USD --evidence ... --reason ... [--apply]` | the same command without `--compare`, with `--evidence`, `--reason` and `--instruction`; it asks for the Console figure to be **typed at a terminal** (no `--apply` flag: the typed confirmation is the owner's word) |
| `python -I -c 'from cascadebench.budget import Ledger; ...head()'` | `cb budget head --ledger L [--json]` |
| `revoke_authorization` through `python -I -c` | `cb budget revoke --ledger L --experiment NAME [--reason TEXT]` (no confirmation: it can only stop spending) |

Differences to know: the verdict names are those of the helper (`OK`, `OVER`, `UNDER`) plus `TOKENS_DIFFER` and `LOG_DIFFERS`; the phantom allowance and the 0.02 USD tolerance are the same rule (6.4);
the helper's two-step dry run (`book` without `--apply`) is now `--compare` (read-only) followed by the typed booking, and the tokens are an input, not an output.

### A.6 `harbor_config_dump.py`: the first batch's Harbor config, for Harbor's own dry run (phase 4.6)

Save as `.scratch/pilot/harbor_config_dump.py`.

```python
"""Write the Harbor job config the runner WOULD use for the first batch, for Harbor's own dry run (nothing is launched).

    python -I harbor_config_dump.py SPEC OUT.json [LEDGER] [JOBS_DIR]

docs/RUNNER.md 7.3 steps 3 and 4 for a gateway spec ("inspect the generated config without running anything", then
Harbor's own view of the credentials).  The runner's config points at task snapshots inside the run directory,
which do not exist before the first launch, so the task paths are replaced by the spec's own task directories and
``jobs_dir`` by JOBS_DIR (default: next to OUT).  The file holds no key and no token.
"""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

from cascadebench.budget import Ledger
from cascadebench.runner import load_spec, plan


def main() -> int:
    spec_path, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
    ledger = Ledger(Path(sys.argv[3])) if len(sys.argv) > 3 and sys.argv[3] else None
    jobs_dir = Path(sys.argv[4]) if len(sys.argv) > 4 else out.parent / "jobs"
    spec = load_spec(spec_path)
    config = plan(spec, ledger=ledger).batches[0].harbor_config
    sources = {
        Path(entry).name: str((spec_path.parent / entry).resolve())
        for entry in tomllib.loads(spec_path.read_text(encoding="utf-8")).get("tasks", [])
    }
    for task in config["tasks"]:
        task["path"] = sources.get(Path(task["path"]).name, task["path"])
    config["jobs_dir"] = str(jobs_dir.resolve())
    out.write_text(json.dumps(config, indent=2, default=str) + "\n", encoding="utf-8")
    for agent in config.get("agents", []):
        print(
            json.dumps(
                {
                    "name": agent.get("name"),
                    "model_name": agent.get("model_name"),
                    "model_api_key_name": agent.get("model_api_key_name"),
                    "base_url": agent.get("base_url"),
                    "kwargs": sorted((agent.get("kwargs") or {})),
                    "env_overrides": sorted((agent.get("env") or {})),
                }
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

