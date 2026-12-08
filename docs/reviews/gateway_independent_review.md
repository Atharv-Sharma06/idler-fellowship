# Gateway: second independent review (2026-12-08)

Reviewer: Claude Opus 5.5, fresh context, after an interrupted first independent reviewer (Codex)
and the earlier review (`docs/reviews/gateway_review.md`). Subject: the spend gateway and its
budget primitive as committed in **955885b** (the "pre-fix" tree, rebuilt as a detached worktree by
`.scratch/indep/codex_run/make_prefix_worktree.sh`). Nothing here spent money or reached a real
provider: every run used the fake provider (`tests/gateway/mock_upstream.py`), temporary ledgers
and the fake key `sk-ant-api03-FAKE-KEY-for-tests-only-...`. No file under `src/` was edited.

Labels: **verified** = I ran it (the command and its output are given); **documented** = taken
from a document I read, not checked; **judgement** = my reasoning, not run.

## Verdict

**Is the 17 USD ceiling reliably respected? Yes, for requests that go through the gateway in the
pilot's configuration, with three conditions; and the paid pilot should still not start before one
non-budget problem (R2-F4) is settled.**

* In the pilot's configuration (Terminus-2, no streaming, concurrency 2, Haiku 5.5 and Sonnet 5.5,
  global routing, text-only content, the shipped `worst_case_multiplier = 1.10`) I found **no path
  by which requests through the gateway book more than the ceiling** on the ledger. Every
  reservation is checked against the ceiling inside the ledger's lock, the worst case is an upper
  bound of every usage the price table can price (300 random cases per model, by hand at the Haiku
  tier boundary, verified), and every uncertain outcome is booked at the full reservation
  (verified).
* **Condition 1: the provider behaves as the gateway assumes.** Its token count must be within the
  10 % + 512 margin of the billed prompt, and its bill must follow `configs/pricing.toml`. Neither
  can be checked against a fake. If either is wrong, the first affected answer is booked at its real
  cost and halts the gateway, but the requests already in flight (at most 2 in the pilot) can each
  exceed their reservation: the ledger can then pass 17 by that excess (documented as 14.16 in
  `docs/GATEWAY.md`). The supervised smoke test (`docs/GATEWAY.md` 7, step 9) and the Console spend
  limit equal to the ceiling are what cover this.
* **Condition 2: nothing else holds the key.** Another process of the same user can read the key
  file, write the ledger, recompute its hash chain and pass the owner's "typed confirmation" (Q4,
  verified). The gateway does not and cannot prevent that. Only the Console spend limit does.
* **Condition 3: a permitted configuration knob stays at its default.** With
  `worst_case_multiplier` below 1.10 and a workspace that routes to the US, the ceiling is exceeded
  (I01, verified: 17.0074088 USD on a 17 USD ceiling with multiplier 1). The owner's checklist sets
  routing to global. The code allows the combination.
* **Before the paid pilot:** the experiment template tells the owner to set `temperature`, for
  example `0.5`. According to the API reference, Claude Sonnet 5.5 and Haiku 5.5 reject a sampling
  value other than the default with HTTP 400, and Opus 5.5 rejects any (R2-F4, documented, not
  verified against the provider). No money is lost: a 400 is released as unbilled. But every trial
  would fail, and the gateway does not halt on a 400. Also, the owner's guide says the program
  refuses if the assistant tries to confirm for the owner (I03). That is not true, and the guide
  must say only what is true.

**Status after the fixes (added 2026-12-08, commit 501c62c).** The verdict above describes the
pre-fix tree. All twelve findings were then addressed: I01, I02, I04 to I08, R2-F1, R2-F3 and R2-F4
in code, each with a test that fails on the pre-fix tree; I03 and R2-F2 in the documents. The
candidate tests of this review lost their expected-failure marks, and the gateway's mutation tool
now has 136 breakages (134 killed, two documented equivalents). Conditions 1 and 2 are properties of
the design, not defects: the provider's behaviour (every provider fact the fixes rely on is
documented, not measured, so the canary is their first real test) and the Console spend limit.

## Failure modes considered

Price arithmetic (units, rounding, per-million rates, cache-write lifetimes, the Haiku long-prompt
tier, the US multiplier, fast mode, batch, server tools, thinking, images and documents,
multi-byte text, the byte fallback); settlement from missing, malformed, unmodelled or contradictory
usage; streams; ledger damage (truncation, removed, reordered, duplicated or edited lines, a stale
copy, a consistent rollback, a lagging anchor, concurrent writers, a failed fsync); halts that do
not reach a request; the owner's confirmation; key and token leaks in files, status, logs, responses
and containers; the loopback service's input (credentials, sizes, chunking, paths, methods, headers,
redirects, proxies, TLS); route rules that could send a paid model around the gateway; and whether
the existing tests notice deliberate breakages (22 new mutants).

## Findings

Severity scale of the brief: **critical** = the ceiling can be exceeded or a credential is exposed;
**major** = the gate can fail open in a realistic situation, or an owner-facing document is
materially wrong; **minor**; **nit**. "Codex" means the interrupted first reviewer had the
candidate; "earlier review" means `docs/reviews/gateway_review.md`.

| Id | Severity | Finding | Pilot exposed? | Who had it |
| --- | --- | --- | --- | --- |
| I01 | major | `worst_case_multiplier` may be anywhere from 1 up; below 1.1 with US routing the ceiling is exceeded | no (1.10, global) | Codex |
| I03 | major | `docs/OWNER_SETUP.md` says the program refuses if the assistant tries to confirm for the owner. It does not | yes (it is the owner's guide) | Codex |
| R2-F4 | major (stops the pilot; no money at risk) | the template's example temperature 0.5 is, per the API reference, rejected by all three Claude 5.5 models | yes, if the example is followed | new |
| I02 | minor | a failed head-anchor write only logs a warning; the anchor then lags and protection against truncation silently weakens | only on a disk error | Codex |
| I04 | minor | the runner's attestation reads the ceiling, the session cap and two halting options from the configuration file, not from the live gateway | only if the file is edited while the gateway runs | Codex (cap only); ceiling and options new |
| I05 | minor | `task_network_isolated` is true when any service has no network, not the `main` one; it is also only a warning | no (the probe of `docs/ISOLATION.md` is the gate) | Codex |
| I07 | minor | a halt that arrives while a request's tokens are being counted does not stop that request | at most 1 request (concurrency 2) | Codex |
| I08 | minor | a stream whose last `message_delta` lacks `output_tokens`, or sets it to null, is priced with an earlier delta's count | no (no streaming) | Codex |
| R2-F1 | minor | with `image` allowed, the byte bound is below the image tokens of small, highly compressed images | no (images not allowed by default) | new (the earlier review's G3 fix did not cover it) |
| R2-F2 | minor | `docs/GATEWAY.md` says the same 10 % covers US routing and absorbs a price rise; with US routing nothing is left for a rise | no (global) | new |
| R2-F3 | minor | the route check accepts the Terminus-2 option `extra_env`, which Harbor puts into the task container's shell environment | no (not set) | new |
| I06 | nit | the key scrubber does not recognise base64, hex or partial spellings | no | Codex |

### I01 (major, verified): a permitted multiplier lets US routing pass the ceiling

*Where.* `config.py:216` accepts any `worst_case_multiplier >= 1`. `bounds.py:234` prices
`inference_geo = "us"` answers at x1.1, and the only cover for that is the multiplier.
*Evidence.* In the pre-fix worktree, `pytest tests/review/test_zz_indep2_repro.py -s` (source in
`.scratch/indep2/repro/`) uses Sonnet 5.5, `max_tokens` 4096, the byte bound and a ledger already at
17 minus one reservation. The answer uses the whole bound as 1-hour writes, with US routing:

```
C1 multiplier 1:    status 200 reserved 0.074088  actual 0.0814968 spent 17.0074088 halted the cost ... is above the reservation
C1 multiplier 1.05: status 200 reserved 0.0777924 actual 0.0814968 spent 17.0037044 halted ...
C1 multiplier 1.1:  status 200 reserved 0.0814968 actual 0.0814968 spent 17         halted None
```

*Why it matters.* The overshoot per request is at most (1.1 / multiplier - 1) x its reservation.
There are at most `max_concurrent` such requests before the first one halts the gateway, so the
overshoot is cents for the pilot, and the Console limit is the backstop. By the letter of the scale
this is critical. I rate it major because it needs two non-default settings.
*Smallest fix.* Refuse `worst_case_multiplier < 1.1` (or apply the x1.1 inside `worst_case_cost`
independently of the margin). *Expectation of the Codex test* (ledger <= 17): right.
*Held at the default:* `test_us_inference_at_the_ceiling_with_the_default_margin` (passes).

### I03 (major, verified): the owner's confirmation is not owner authentication

*Where.* `cli/_common.py:219-248`: `confirm_typed` checks only `sys.stdin.isatty()`. It does not
look at `/dev/tty`, an environment variable or the process tree. `--yes-i-am-the-user` turns the
check off, and the line is then read from any standard input. `docs/OWNER_SETUP.md:89` says the
assistant "is not allowed to do it for you and the program refuses if it tries".
*Evidence.* `bash .scratch/indep2/q4_confirm.sh` (temporary ledger):

```
1 piped, no flag          -> refused: standard input is not a terminal ... exit 3
2 closed stdin, no flag   -> refused ... exit 3
3 /dev/null, with flag    -> refused: no confirmation was typed, exit 3
4 piped, with flag        -> recorded entry 2, exit 0
5 python pty.fork, no flag -> recorded entry 3, child exit 0
7 script(1) wrapper        -> recorded entry 4, exit 0
ledger: exp4 2, exp5 2, exp7 2; exp1, exp2, exp3 None
```

A direct call of `record_authorization` needs no terminal at all. Every gateway test does this in
`make_ledger`, and so does `test_the_library_needs_no_confirmation_at_all`. A process of the same
user can also rewrite the ledger and its anchor so that `verify()` passes
(`test_limit_a_rewritten_chain_with_a_rewritten_anchor_verifies`).
*Why it matters.* The guide is what the owner relies on. The confirmation proves that a terminal
was attached, not that the owner typed the line. The only control that holds against an assistant
running as the same user is outside the workstation: the Console spend limit.
*Smallest fix.* Reword the guide: the prompt guards against accidents and scripts that do not try
to get past it, and an assistant must not run these commands. It does not stop a process of the
same user. Say that the Console limit is the real guard. *Expectation of the Codex test*: right.

### R2-F4 (major for the pilot, no money at risk; documented, not verified against the provider)

*Where.* `harbor/routes.py` `_check_sampling` requires an explicit temperature between 0 and 2 for
the gateway route. `configs/experiments/gateway-pilot-template.toml:82` gives the example "e.g.
0.5". The Claude API reference bundled with this session (model table cached 2026-11-03) says:
Sonnet 5.5 and Haiku 5.5 reject non-default `temperature`/`top_p`/`top_k` with a 400, and Opus 5.5
rejects them at any value. It also says API version `2026-10-21` rejects them on every model.
*Why it matters.* The gateway forwards the 400, releases the reservation (unbilled) and does not
halt, because a 400 `invalid_request_error` is not an account error. Harbor retries it up to nine
times per query, so every trial ends as a `BadRequestError`. No budget is at risk, but the pilot
would be wasted.
*Fix (the owner decides).* Make the template's example `1.0`, the documented default. Better,
refuse a non-default sampling value for these models in the route rule. Whether LiteLLM 1.112.2
drops the parameter for these models was not checked. Test:
`test_the_pilot_template_does_not_suggest_a_rejected_temperature` (strict xfail).

### I02 (minor, verified)

*Where.* `ledger.py:460-464`. *Evidence.* With `_write_anchor` failing (ENOSPC), three requests
were served and forwarded, and the anchor stayed at seq 2 while the ledger reached seq 11:

```
C2 statuses [200, 200, 200] provider saw 3 anchor seq 2 ledger head 11 halted None
```

*Why it matters.* The consequence is real but needs a second event.
`test_limit_a_lagging_anchor_lets_a_committed_entry_vanish_as_a_torn_tail` shows it. With a
lagging anchor, losing only the final newline of the ledger makes the last committed entry (a
5 USD reservation) a "torn tail": `verify()` says ok, the reservation disappears from the balance,
and the next append cuts it off. *Smallest fix.* Halt the gateway, or refuse the next transaction,
when the anchor could not be written. The entry already written is durable and its request may
proceed. The Codex expectation (refuse the current request) is stricter than needed but safe.

### I04 (minor, verified; broader than the candidate)

*Where.* `runner/gateway_client.py:220` (`attest` loads the configuration from disk) and
`gateway/status.py:123-131`. *Evidence:*

```
C4 attested ceiling 5 cap 1; live ceiling 17 cap 2
```

The attestation's `ceiling_usd`, `per_session_cap_usd`, the `halt_on_account_error` check and the
`max_uncertain_spend_usd` warning all come from the file, not from the gateway that is running.
*Why it matters.* If the file is edited without a restart, the runner reports a ceiling the
gateway does not enforce. The ledger's authorization is still an independent bound, so this is
minor. *Fix.* Compare the live `GET /_cb/status` (`budget.ceiling_usd`, `per_session_cap_usd`) with
the file and refuse on a difference.

### I05, I07, I08, I06 (verified)

```
C5 main networked, sidecar isolated -> isolated=True
C7 in-count request -> 200, provider messages 1; next request -> 401 halted
C8 merged output_tokens = 10          (final delta {"output_tokens": null})
C6 {'raw': True, 'base64': False, 'hex': False, 'prefix20': False}
```

* **I05** `routes.py:707-716` (`any` service): the result only drives a warning and a manifest field
  (`runner/engine.py:1860`, `layout.py:339`). No credential is in the container, so this is not a
  spend path. Fix: look at `services.main`, after merging the overlay.
* **I07** `app.py:668-669` checks for a halt before `count_tokens` and not after. At most
  `max_concurrent` requests can slip through after a halt, which is what 14.16 already assumes, and
  each is reserved under the ceiling. Fix: call `_check_running()` again after the count.
* **I08** `app.py:200` merges deltas and drops `None`. The real API sends one cumulative
  `message_delta` (documented), and Terminus-2 does not stream. Fix: price only the last delta's
  `output_tokens`, and book in full when it is missing.
* **I06** `credentials.py:172` scrubs the raw, JSON-escaped and URL-quoted spellings only. The key
  is sent only to the configured provider, so only a provider or proxy that echoes an encoded key
  could expose it. Fix: document the scrubber as a literal-echo guard. Adding base64 is
  reasonable, but no list of encodings is complete.

### R2-F1 (minor, verified): images allowed, byte bound below the image charge

`bounds.py:28-30` argues that "an image costs at most about 1,600 tokens ... while their base64
text is many times larger in bytes". A 1568 x 1568 lossless WebP of one colour is about 150 bytes.
Sixty of them make a request whose byte bound is far below 60 x 1,600 tokens
(`test_the_byte_bound_covers_inline_images_when_they_are_allowed`, strict xfail). The image charge
is per image and the overhead is per request. This matters only when the count endpoint fails and
`image` was opted into. The response is then an anomaly that halts. Fix: add a per-image allowance
to the byte bound, or refuse images on the byte path.

### R2-F2 (minor, documentation)

`docs/GATEWAY.md` section 3 says "the 10 percent reservation margin absorbs a small rise in what a
request can cost". Section 5.2 spends the same 10 % on US routing, which then costs exactly the
reservation (verified above), so with US routing nothing absorbs a rise. Strict xfail
`test_the_margin_is_not_claimed_twice`.

### R2-F3 (minor, verified)

`python .scratch/indep2/q7_routes.py`: a gateway condition is accepted with `kwargs.extra_env`,
`llm_backend` and `use_responses_api`. Harbor 0.28.0 passes `extra_env` to the `TmuxSession` in
the task container (`harbor/agents/terminus_2/terminus_2.py`, around line 600). `ENDPOINT_KWARGS`
(`routes.py:131`) does not list it. This is a channel from the experiment specification into the
container that the route rules do not close. With `network_mode: none` it cannot spend. Strict
xfail `test_a_gateway_condition_cannot_send_values_into_the_container`. Fix: refuse `extra_env` on
the gateway route. `llm_backend` other than LiteLLM is refused by Harbor itself, and
`use_responses_api` would hit an unserved path; refusing both is cheap.

### Observations, not findings

The client's `anthropic-version` (any `YYYY-MM-DD`) is forwarded. A future version could change
defaults; consider an allow-list. The gateway accepts `temperature` and the other sampling options
(R2-F4 is about the route rule and the template).

## What held (verified)

The new tests are in `tests/review/test_review_gateway_indep2_{accounting,ledger,controls,mutants}.py`.
On the pre-fix worktree, `PYTHONPATH=<pre-fix worktree>/src python -m pytest
tests/review/test_review_gateway_indep2_*.py` gives `87 passed, 4 xfailed in 12.08s`. On the
working tree late in the fixer's work, together with the three Codex files, the result was
`1 failed, 131 passed, 4 xfailed`. The one failure is the Codex wording test of I03, which waits for
the guide to be rewritten. The new files pass `ruff check` and `ruff format --check`.

* **Q1 arithmetic.** All money is exact `Decimal` with `Inexact` trapped (`budget/money.py`): no
  rounding exists to go wrong. By hand: Haiku 5.5 at 100,000 prompt tokens 0.02255 USD and at
  100,001 0.1127511 USD (long-prompt rates for every token, output included), Sonnet 5.5 10,000/4,096
  0.089056, Opus 5.5 866/1,000 0.0296208. Property (Hypothesis, 300 examples): for Haiku, Sonnet and
  Opus 5.5, any split of up to `N` prompt tokens over the four input fields, any output up to `M`,
  routing none/global/us/not_available, and the cache split present or absent, the exact cost is at
  most the default reservation. Settlement books exactly the independently computed Sonnet cost
  (four usages). Six kinds of malformed usage are booked at the full reservation. The byte bound
  counts UTF-8 bytes of the raw body (a multi-byte and an escaped body), and the forwarded body is
  never longer than the raw one. The price table's Opus, Sonnet and Haiku 5.5 input, output and
  cache-read rates, and the Haiku 100,000-token tier ($0.50 / $2.50), agree with the bundled API
  reference (documented; cache-write rates not listed there).
* **The current API surface is refused before anything is sent** (no message and no count call):
  `fallbacks` (both forms), `thread`, `inference_geo`, `speed`, `service_tier`, `container`,
  `context_management`, `mcp_servers`, `output_config.task_budget`, web search, web fetch, code
  execution, MCP toolset and advisor tools, unknown `thinking` and `metadata` keys, file documents;
  and the betas for server-side fallback, threads, fast mode, task budgets and compaction.
* **Q3 ledger.** Damage that the chain and anchor detect: a stale copy under the current anchor
  (refused, and a reservation is refused too), plus the Codex tests for truncation, removed,
  reordered, duplicated and edited lines (passing). A failed fsync of an append leaves the file byte
  for byte as it was. Eight threads with separate `Ledger` objects reserve exactly floor(5 / 0.7) = 7
  times under a 5 USD ceiling, and the chain verifies. **What they cannot detect** (pinned as
  passing "limit" tests): a consistent rollback of ledger and anchor together (Codex test), and a
  rewritten chain with a rewritten anchor. Only a head kept elsewhere (`--expected-head`) exposes
  these.
* **Q5 key hygiene.** After a success, a provider error echoing the key in body and header, a stream
  echoing it, a wrong token and a refused option: no file under the test's directory (ledger,
  anchor, lock, run directory, request log, `gateway.json`) contains the key or the token in
  raw, percent, JSON-escaped, hex or base64 (three alignments) form, apart from their own 0600 files.
  `collect_status` contains neither. The provider sees the configured key, never the token and
  never a client header. `pytest tests/gateway -m docker` on the pre-fix tree: **2 passed in 37.96
  s** (a real Terminus-2 trial through the gateway; key and token absent from the container and
  from 40 files; no container left behind). A task compose file that reads `${CB_GATEWAY_TOKEN}` is
  reported by `find_host_interpolation`.
* **Q6 loopback input.** Duplicated `x-api-key` headers (either order) never forward without the
  token. A wrong `x-api-key` is not rescued by a right `Bearer`. A chunked body over the limit is
  refused unread. Seven odd paths and methods reach nothing. A query string does not reach the
  provider (the path forwarded is exactly `/v1/messages`). A provider 307 is not followed and is
  booked in full. The upstream client verifies certificates (`CERT_REQUIRED`, hostname check),
  ignores `HTTPS_PROXY` and `SSL_CERT_FILE`, and targets only the configured URL.
* **Q7 routes.** Fourteen attempts to point a gateway condition elsewhere are refused: `api_base`,
  `base_url`, `llm_kwargs`, extra keys in `llm_call_kwargs`, a remote or other loopback URL, another
  port, `openai/` and `bedrock/` prefixes, an `api_key_value`, and the direct, local and free
  routes. A local condition cannot use a paid model name, a remote URL or the gateway port. Preflight
  refusals (no authorization, stale prices, halted, not running) were checked by reading
  `gateway_client.attest` and `status.collect_status`, which are covered by the existing suites.

## Mutation review (Q8, verified)

22 new mutants (`.scratch/indep2/mutants.py`), none of them in the 79 of `mutation_review.py`. Each
is applied to a copy of the pre-fix source and run against `tests/gateway`, `tests/budget` and the
six original `test_review_gateway_*.py` files (`-x -n 6`, docker excluded). Baseline on the copy:
1268 passed, with one test deselected because it checks where the package lives
(`test_default_pricing_path_is_the_repository_file`). Command: `SKIP_BASELINE=1 bash
.scratch/indep2/run_mutants.sh` (747 s).

| Mutant | Existing suites | Killed by |
| --- | --- | --- |
| m01 count margin rounds down | killed | `test_the_input_bound_uses_the_count_only_when_it_is_below_the_byte_bound` |
| m02 count margin tokens dropped | killed | same |
| m03 byte bound without the fixed overhead | killed | `test_the_byte_bound_covers_the_raw_request_plus_a_fixed_overhead` |
| **m04 byte bound counts characters, not bytes** | **survived** | `test_the_byte_bound_counts_utf8_bytes_of_the_raw_body` (new) |
| m05 worst case takes the cheapest input field | killed | `test_estimate.py::test_the_worst_case_reservation_is_the_gateway_formula...` |
| m06 breaker trips one failure late | killed | `test_status.py::test_a_halt_is_reported...` |
| m07 phantom-spend total not accumulated | killed | `test_d1_phantom_spend_is_bounded_even_when_failures_alternate` |
| m08 request total cap admits one extra | killed | `test_the_total_request_limit_is_final` |
| m09 unmodelled usage booked at min(cost, reservation) | killed | `test_unmodelled_usage_books_in_full_and_stops_the_gateway` |
| **m10 settlement never retried** | **survived** | `test_m10_a_settlement_survives_one_busy_ledger` (new) |
| m11 negative provider count accepted | killed | `test_without_a_usable_count_the_byte_bound_is_used[negative]` |
| **m12 ceiling contention classified final at the boundary** | **survived** | `test_m12_contention_at_exactly_the_ceiling_is_transient` (new) |
| m13 Haiku long tier at exactly 100,000 | killed | `test_haiku_prices_a_long_prompt_at_the_long_prompt_rates` |
| m14 prompt length ignores cache reads | killed | `test_a_cap_below_one_reservation_is_not_feasible...` |
| m15 anchor truncation check off by one | killed | `test_a_corrupt_or_tampered_ledger_refuses_and_halts[truncated]` |
| m16 ledger append not fsynced | killed | `test_a_failed_fsync_rolls_the_append_back` |
| **m17 anchor not fsynced before the rename** | **survived** | `test_m17_the_new_anchor_is_fsynced_before_it_replaces_the_old` (new) |
| **m18 status `available` ignores reservations** | **survived** | `test_m18_status_available_counts_open_reservations` (new) |
| m19 status ready when the ceiling is exactly used | killed | `test_a_ceiling_that_is_reached_is_a_reason` |
| m20 stream usage trusted without `message_stop` | killed | `test_an_interrupted_or_damaged_stream_books_the_full_reservation[no-message-stop]` |
| **m21 a well-formed provider 5xx does not feed the breaker** | **survived** | `test_m21_well_formed_provider_5xx_feed_the_breaker` (new) |
| m22 an overrun booked at the reservation | killed | `test_a_cost_above_the_reservation_is_booked_in_full_and_stops_the_gateway` |

16 were killed by the existing suites and 6 survived. All 6 survivors are killed by the new tests
(re-run with the new files added: 6 of 6 killed). None of them is equivalent. m18 matters most for
money: the runner starts a batch on `available_under_ceiling_usd`.

## First reviewer (interrupted)

| Candidate | Verdict | Severity | Right expectation? | Pilot exposure |
| --- | --- | --- | --- | --- |
| 1 US routing with a permitted multiplier | confirmed | major | yes | none at 1.10 and global |
| 2 anchor write failure only warns | confirmed, with the consequence shown | minor | stricter than needed; halting after the request is enough | disk error only |
| 3 "the program refuses if it tries" | confirmed: pipe with the flag, a pty and `script` all pass | major (owner document) | yes | the guide |
| 4 attestation from the file | confirmed, and broader (ceiling, options) | minor | yes, and compare the ceiling too | edits without a restart |
| 5 any isolated service counts | confirmed; only a warning | minor | yes | none for spend |
| 6 base64 not scrubbed | confirmed (hex, prefixes too) | nit | hardening only | none |
| 7 halt misses a request in counting | confirmed | minor | yes | at most 1 request |
| 8 incomplete final delta | confirmed (null too) | minor | yes | none (no streaming) |

## What I could not check

* Anything about the real provider: its tokenizer and count endpoint (condition 1), the real
  `usage` object, error bodies, whether a failed request is billed, the temperature rejection of
  R2-F4, and how many tokens a 5.5 model bills for an image (R2-F1 uses the gateway's own 1,600
  figure).
* The prices against the live pricing page. I compared them only with the API reference bundled in
  this session, which does not list cache-write rates.
* A consistent rollback, or a forgery by a process of the same user. By design these are
  undetectable without a head kept off the workstation.
* Real power loss: crashes were simulated with failing `fsync` and `write` calls, plus the existing
  SIGKILL tests.
* Whether Harbor expands `${VAR}` templates inside `extra_env` (R2-F3 is reported without that).
* The fixer's changes. The candidates were judged on 955885b. My test files were also run once
  against the working tree while the fixer was at work (see "What held"). They must be run again
  when it is done.

Working files: `.scratch/indep2/` (the mutants and their runner, the Q4 and Q7 probes, the
candidate reproductions, the test sources).
