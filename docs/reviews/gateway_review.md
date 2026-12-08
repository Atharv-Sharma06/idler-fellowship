# Review: the model gateway and the budget primitive behind it (rev1)

Independent adversarial review, 2026-12-07, of `src/cascadebench/gateway/` (written by another
agent and described by `docs/GATEWAY.md`), of the one ledger primitive it needs, and of the way
it is tested, against `docs/RESEARCH_SPECIFICATION.md` sections 6, 7 and 10 (the hard USD 17
aggregate ceiling, the separation of infrastructure failures from agent failures, and "if the
ceiling cannot be respected reliably, do not run the paid pilot"). Its author said that the
gateway is correct and tested against a fake provider only. The standard of evidence is that of
`docs/reviews/runner_budget_review.md`.

Method: read every module and every claim of `docs/GATEWAY.md`; wrote a failing test for each
suspicion under `tests/review/test_review_gateway_*.py` (support module
`test_review_gateway_support.py`, which reuses the gateway's own harness: a fake provider on a
loopback port, a ledger in a temporary directory, a fake key); ran those tests against a snapshot
of the **original** source (`PYTHONPATH` on a copy taken before any change) to prove that the
defects were real; then fixed what was clear-cut, implemented the three requested additions
(per-session cap, public budget primitive, machine-readable status) and ran the tests again. A
finding marked **fixed** has a test that fails on the original code and passes now (the "before"
run: 23 of the 112 review tests fail on the original code, 20 of them showing G1, G2, G3, G5, G7, G8
and G9 and 3 needing options that did not exist; G12 and G13 were shown on the original code by a
script; all pass now). A finding marked **reported** needs a design decision and says
which option was chosen and what the alternative is.

Rules kept: no call to any real provider, no key (the only key is the fake string of the test
harness), no `harbor check/analyze/upload/publish/hub/auth`, no authorization or grant on any
ledger but a temporary one, no `sudo`, no installation, no change to `pyproject.toml`, `uv.lock`,
`.gitignore` or `scripts/env.sh`, no state-changing git command; Docker: job names `gwrev`-prefixed
where Harbor was involved (the two existing gateway Docker tests, serially), `TMPDIR` under
`.scratch/gwrev/`, no container, network or image left behind.

Severity: **critical** = money beyond the ceiling, a leaked key or an unbooked spend;
**major** = breaks a stated invariant, or wastes the pilot, on a realistic path; **minor** = a gap
with limited consequence or an unusual trigger.

**Result in one sentence:** no critical defect was found (the ceiling, the booking of uncertain
requests and the handling of the key held up under every attack tried, including a SIGKILL at each
step of a request), five major defects were found and fixed (an unexcluded second gateway, unknown
usage fields read as zero, content that the byte bound cannot bound, and two ways in which the
account's own refusal to serve was passed on without stopping the pilot), and the pilot still
must not run on this evidence alone (section "Conditions").

## Summary

| Id | Severity | Property | Location (before) | Status | One line |
|---|---|---|---|---|---|
| G1 | major | 1, 3 | `gateway/config.py:226`, `server.py:50` | fixed | The single-instance lock was keyed by `state_dir` and by the unresolved ledger path: a second gateway for one experiment was not refused and booked the first one's requests in flight twice |
| G2 | major | 2 | `gateway/bounds.py:145-200` | fixed | A `usage` field that is not a documented key was ignored: a new billable category would have been booked as zero |
| G3 | major | 1, 2 | `gateway/request.py`, `bounds.py`, `docs/GATEWAY.md` 5.2 | fixed | Content whose tokens the request bytes do not bound (URL or file documents and images, PDFs, server-tool blocks) was accepted; `output_config` bytes were in neither the count nor the bound; the documentation's argument for the byte bound was wrong for them |
| G4 | none | 3 | `gateway/app.py` streams | sound | Hypothesis (a stream whose client left before the first byte leaks its reservation and a slot) was not reproduced with uvicorn 0.55.0 and Starlette 1.10.0 |
| G5 | major | 5 | `gateway/app.py:706` | fixed | A provider 401 or 403 (revoked key, missing permission) was passed on request after request without halting: every trial ended as an `AuthenticationError` that looks like the agent's |
| G6 | minor | 7 | `gateway/config.py:154` | fixed | `max_count_requests_per_minute` was accepted and validated and never used |
| G7 | minor | 2, 3 | `gateway/app.py:169` | fixed | A stream whose last `message_delta` has no `output_tokens` was priced with the placeholder of `message_start` |
| G8 | minor | 5 | `gateway/app.py:423` | fixed | Any process that could reach the loopback port could grow the request log with unauthenticated requests |
| G9 | major | 5 | `gateway/app.py:741` | fixed | The owner's backstop (the Console spend limit, HTTP 400 "You have reached your specified API usage limits"; or an empty credit balance) was passed on as an ordinary 400: no halt, up to nine requests per trial query, every remaining trial a `BadRequestError` |
| G10 | minor | 6 | `tests/gateway/*` | fixed | `from conftest import ...` resolved to whichever `conftest.py` was loaded last: `pytest tests/gateway tests/budget` failed at collection |
| G11 | minor | 7 | `docs/GATEWAY.md`, example configuration | fixed | The documentation's image/PDF overhead argument (G3) and the example's 0.35 and 0.70 USD figures (0.385 and 0.770 with the 1.10 multiplier) |
| G12 | minor | 2 | `gateway/bounds.py:166` | fixed | `cache_creation_input_tokens` with an explicit `"cache_creation": null` was priced at the 5-minute write rate (the cheapest); only an absent split was priced at the 1-hour rate |
| G13 | minor | 5 | `gateway/server.py:55` | fixed | The instance lock was tried once without waiting, and `status` probes the same lock: a start that coincided with a status poll of the runner was refused as "another gateway already serves" |
| D1 | design | 3, 5 | `gateway/app.py` breaker | option added | Phantom spend: one outage can book most of the ceiling for requests that were never billed; `max_uncertain_spend_usd` (off by default) bounds it |
| D2 | design | 1 | `Ledger.reserve_under_ceiling` | reported | The ceiling is a gateway setting and one ledger's property, not a global one |

## Findings

### G1 (major, fixed): the single-instance lock did not exclude a second gateway

`config.lock_path` was `<run_dir>/gateway.lock`, with `run_dir` the configured `state_dir` or
`<ledger dir>/gateway/<experiment>` computed from the **unresolved** ledger path. A second gateway
for the same experiment and ledger with another `state_dir`, or reaching the ledger through a
symbolic link, took a different lock. Its start-up recovery ("every reservation of another session
is dead") then booked the **live** gateway's requests in flight as spent in full; when the answers
arrived, the first gateway booked them again (a spend is never refused for lack of balance, and the
unit no longer held anything to release). Nothing here can lose real money (every error is an
over-count), but it breaks "a second one is refused", and in a nearly full ledger the recorded
spend plus reservations can pass the ceiling by the double count.
Demonstrated: `test_g1_a_second_gateway_for_the_same_experiment_is_refused_whatever_its_state_dir`,
`test_g1_the_lock_follows_the_ledger_through_a_symlink`,
`test_g1_a_live_gateways_reservation_is_not_booked_by_a_second_start` (all three fail on the
original code; the last shows `spent > 0` behind the live gateway's back).
Fix: the lock is `<real ledger path>.gateway-<experiment>.lock` next to the ledger, symbolic links
resolved (`GatewayConfig.lock_path`); `state_dir` still decides where the token, log and status
file go. Unit test: `test_the_single_instance_lock_belongs_to_the_ledger_and_the_experiment`.

### G2 (major, fixed): usage fields that the code does not read were read as zero

`price_usage` priced `input_tokens`, `output_tokens`, the cache fields and flagged `service_tier`,
`speed`, `inference_geo`, `server_tool_use` and `iterations`; any other key of `usage` was
ignored. A billable category that the provider adds (the document already lists
`output_tokens_details`, `iterations`, `server_tool_use` as having appeared over time) would have
been booked as zero without a trace, which is the failure the gateway exists to prevent.
Demonstrated: `test_g2_an_unknown_usage_field_is_not_silently_ignored` (a reply with two extra
fields: outcome `ok`, spent 0.0014, no halt).
Fix: `bounds.KNOWN_USAGE_KEYS` is the documented set (`docs/research/api_costs.md` 3.4); any other
key, and any unknown key inside `cache_creation`, makes the response *unmodelled*: booked at no less
than the reservation, the gateway halts (`halt_on_anomaly`, which also provides the alternative:
`false` books and continues). `test_known_informational_usage_fields_do_not_trip_the_gateway`
guards the other direction. **Cost of the fix:** if the real provider's `usage` has a harmless
extra field, the first real request halts the gateway; that is why the first paid request is a
supervised smoke test (`docs/GATEWAY.md` section 7, step 9).

### G3 (major, fixed): content that the byte bound cannot bound; `output_config`

The byte bound ("a token stands for at least one byte of the request body", plus 8,192) is an
argument about text. (a) A document or image given by **URL or file id** is fetched by the
provider: it has no bytes in the request. (b) A **PDF** is priced per page and a page can be a few
bytes; the documentation's claim that "an image is at most about 1,600 tokens and a PDF page about
3,000, covered by the fixed overhead" is a per-item figure against a fixed overhead and fails from
the third page on. (c) `output_config` can carry a JSON schema that the provider adds to the
prompt; `count_tokens` is not sent it, so with counting on, the reservation was priced on a prompt
without it. Terminus-2 and Harbor's wrapper send none of this (no image or document code in
`harbor/agents/terminus_2` or `harbor/llms/lite_llm.py`), so the exposure was a client other than
Harbor; the overrun would have been booked (anomaly, halt), never lost.
Demonstrated: `test_g3_content_whose_tokens_are_not_bounded_by_the_request_bytes_is_refused` (7
shapes forwarded on the original code) and `test_g3_structured_output_schema_is_part_of_the_input_bound`
(a 40 KB schema, the count says 20 tokens, the bound was 542).
Fix: content blocks are refused unless their type is in `allowed_content_types` (default `text`,
`tool_use`, `tool_result`, `thinking`, `redacted_thinking`; recursive; `system` is text only);
`image` and `document` are opt-in and then limited to inline base64 images and plain-text
documents; the bytes of `output_config` are added to the count-based bound. The alternative
(accepting media) is the configuration key, documented in `docs/GATEWAY.md` 5.1.

### G4 (not a defect): a stream whose client left before its first byte

Starlette's `StreamingResponse` runs `listen_for_disconnect` first on ASGI servers that announce
spec version below 2.4; an already-disconnected client would cancel `stream_response` before the
generator started, and the generator's `finally` (which spawns the settlement and frees the slot)
would never run. With the installed uvicorn the settlement happened in every attempt (FIN and RST).
`test_g4_a_stream_whose_client_left_before_the_first_byte_is_still_settled` stays as a guard; a
different ASGI server would have to be re-tested. (It was: the cancellation review of 2026-12-08,
below, reached the same hazard by a route this one did not take, a *cancelled handler*, and there
it was real: C2.)

### G5 (major, fixed): the provider rejecting the gateway's key did not stop anything

`test_the_real_key_being_rejected_is_passed_on_and_costs_nothing` documents the passing-on as
intended. It is right about the money (nothing is billed) and wrong about the pilot: LiteLLM turns
401 into `AuthenticationError`, which Harbor does not retry, so every trial of the run ends at its
first request with an exception that carries the **provider's** text, not the gateway's
"cascadebench-gateway refused", so the runner cannot tell it from the agent's own failure
(specification section 7: separate infrastructure failures from genuine model failures). Nothing
told anybody that the run was dead.
Demonstrated: `test_g5_a_provider_that_rejects_the_gateways_credentials_stops_the_gateway[401, 403]`.
Fix: a provider 401 or 403 halts the gateway (`halt_on_account_error`, default true; the answer
itself is still passed on once, the reservation released, `halted.json` and `status --json` say why).

### G9 (major, fixed): the owner's own spend limit was an ordinary 400

`docs/GATEWAY.md` section 12 makes the Console workspace spend limit the backstop for everything
the gateway cannot bound. `docs/research/api_costs.md` 2.3 (LIVE, 2026-12-05) records what happens
when it fires: HTTP 400 `invalid_request_error`, "You have reached your specified API usage
limits". The gateway classified that as an unbilled 400 (rightly: nothing was billed), passed it
on, reset its failure counter and carried on; LiteLLM raised `BadRequestError`, which Harbor retries
three times with waits and Terminus-2 three more. The pilot would have limped on, each remaining
trial burning up to nine requests and failing with an error that is the account's, not the
agent's.
Demonstrated: `test_g9_the_providers_spend_limit_message_stops_the_gateway` (four messages,
including "credit balance is too low"; the exact current text is unverified).
Fix: an error whose message matches `you have reached your specified` or `credit balance is too
low` halts the gateway (same switch as G5). `test_g9_an_ordinary_bad_request_does_not_stop_the_gateway`
guards against over-halting; `test_the_account_error_halt_can_be_switched_off_by_the_owner` shows
the alternative.

### G12 and G13 (minor, fixed)

* **G12** `price_usage` defaulted a write without a lifetime split to the 1-hour rate by testing
  `"cache_creation" not in api_usage`; with `"cache_creation": null` the key is present, the test
  was false, and the budget package's own default (the cheaper 5-minute rate) applied. The
  reservation (priced at the dearest field) still covers the request, so this under-*books* by
  up to 37.5 percent of the cache-write cost, not the ceiling.
  `test_g12_a_null_or_absent_cache_split_is_priced_at_the_one_hour_rate`.
* **G13** `status` takes the instance lock for an instant to see whether a gateway is running
  (`gateway_is_running`); the runner will poll it. `acquire_instance_lock(timeout=0)` made a
  start that met a probe fail with the message of a second gateway. A wait of two seconds fixes
  that and still refuses a real second gateway (`test_g13_*`, original code shown to refuse at once).

### G6, G7, G8, G10, G11 (minor, fixed)

* **G6** `max_count_requests_per_minute` (default 600) was a configuration key that did nothing; a
  reader would believe that count calls are rate limited. Removed (a config that names it is now an
  error). `test_a_knob_that_never_did_anything_is_no_longer_accepted`.
* **G7** `message_start.usage.output_tokens` is a placeholder; if the final `message_delta` has no
  `output_tokens`, the stream was priced with it, i.e. as nearly free. Now booked in full
  (`test_g7_a_stream_whose_final_usage_has_no_output_count_is_booked_in_full`).
* **G8** `_not_served` wrote a log line for every request to any other path, before any
  authentication; a stranger on the loopback interface could fill the disk. Only a request that
  carries the token is logged; the others are counted. `test_g8_a_stranger_cannot_grow_the_request_log`.
* **G10** see the table. `tests/gateway/gwsupport.py` now holds the helpers and fixtures with a
  name that is unique in the test tree; `conftest.py` re-exports them. Without this the review's
  own command line (`pytest tests/gateway tests/budget tests/review/test_review_gateway_*.py`)
  could not run.
* **G11** documentation; see `docs/GATEWAY.md` 5.2 and 16.

## Design notes (no defect demonstrated; for a decision)

* **D1, phantom spend.** Every uncertain outcome books the full worst case (that is the safe
  direction and it was tested), and the breaker counts only *consecutive* failures. With a
  150,000-token Opus 5.5 prompt and `max_tokens` 4,096 one reservation is 1.5466 USD, so the eight
  consecutive failures of the default breaker book 12.4 USD of the 17 (14.7 USD at 180,000
  tokens), and Harbor plus Terminus-2 retry a 502 up to nine times per query. A flapping provider
  (fail, succeed, fail) never trips the breaker at all. Options: lower
  `max_consecutive_upstream_failures` (3), and/or a cap on total `assumed_worst_case` spend that
  halts the gateway. **Implemented as an option, not as the default:** `max_uncertain_spend_usd`
  (halts when the booked phantom spend since the start passes it; counts failures that alternate
  with successes; `test_d1_phantom_spend_is_bounded_even_when_failures_alternate`). The default is
  unchanged (no bound) because the conservative direction for *money* is what the gateway
  already does and the bound trades availability for budget; the shipped example sets it (2 USD)
  with a breaker of 3. The owner decides.
* **D2, the ceiling is not a ledger property.** `reserve_under_ceiling` bounds `spent + reserved`
  of the whole ledger by the number the gateway was configured with; another spender on the
  ledger (the runner's `claude-code` conditions, another experiment) is counted but never refused
  by it; a second ledger file is a second ceiling; a mistyped `ceiling_usd` is bounded only by the
  experiment's authorization (`test_the_ceiling_is_a_gateway_setting_but_the_authorization_is_the_ledgers`
  shows that bound holds). A ledger-level ceiling would need a new entry kind, which the brief
  excludes (no change to the file format).
* **The unbilled statuses are a decision** (as the document says): 500 and 529 are booked as
  zero because the provider says failed requests are not billed; a 500 that arrives after a long
  generation through any intermediary is booked in full (not in the list: 502, 503, 504).
* **Rate and phantom interplay with LiteLLM:** each retry is a separate reservation; there is no
  idempotency key. Sound for the ledger (each is booked), costly for D1.

## Checked and found sound

Property numbers are those of the assignment.

**1. Spend beyond the ceiling or the authorization.** The reservation is one critical section of
the ledger (exclusive file lock, whole ledger re-read and verified, rules evaluated, entry
appended and fsynced): 240 concurrent connections against a ceiling for five requests (author),
eight processes racing for 24 slots of a 17 USD ceiling and a 6 USD group at the budget level
(`test_processes_racing_can_never_pass_the_ceiling_or_the_group_limit`), two gateways for two
experiments on one ledger (`test_two_gateways_for_two_experiments_cannot_pass_the_ceiling_together`),
a process killed before the append, in the middle of the write, before and after the anchor
(`test_a_process_killed_at_any_step_leaves_a_ledger_that_still_enforces_the_ceiling`). Every rule
is inclusive to the last microdollar (ceiling, authorization, balance, group; one microdollar over
is refused). Amounts are exact `Decimal` with a trap on rounding; a float, a bool, a NaN, an
exponent string, zero and a negative number are refused for the ceiling, the caps and the
reservation; the worst case of any request is positive. The model is canonicalised before pricing
and the canonical id is what is forwarded: case variants, a dated id, a zero-width suffix, an
unlisted dearer model and a priced-but-unallowed model are all refused with nothing forwarded
(`test_model_names_that_are_not_exactly_priced_and_allowed_are_refused`); an alias is forwarded as
its canonical id, and the count call is made for the same model. The forwarded body contains only
validated fields and the provider sees only six headers of the gateway's choosing (the second
`anthropic-beta` header, cookies, `Authorization`, `X-Session-ID` do not reach it). Clock: the
ledger does not check timestamps, so a step of the clock cannot make it unverifiable; the price
table is refused when post-dated or older than 30 days, at start and per request.

**2. Unmodelled cost drivers.** The allow-list refuses `speed`, `service_tier`, `inference_geo`,
`mcp_servers`, `container`, `context_management`, `betas`, typed (server) tools and any other
field; thinking tokens are in `output_tokens` and bounded by `max_tokens`; every cache-write
lifetime is covered by pricing the whole prompt at the dearest input field; the Haiku long-prompt
tier is taken per request with the dearer card for every rate; a response from another model is
booked at the dearer price and halts; usage priced from `message_start` plus the last
`message_delta` (after G7); a 2xx without usable usage is booked in full. Redirects are never
followed and environment proxies are ignored (tests added: they would have survived the
original suite). The 1.10 multiplier covers `inference_geo = us` exactly: a request answered with
the maximum prompt, the maximum output, all prompt tokens as one-hour writes and US inference
costs exactly its reservation and is not an anomaly
(`test_the_most_expensive_legitimate_answer_costs_exactly_its_reservation`).

**3. Accounting.** A SIGKILL at each of five steps (after the reservation, before the send, with
the answer received, with the settlement half written, after the settlement) leaves a ledger that
verifies; after `recover`, nothing is open, nothing was released instead of booked, the spend is
at least what the fake provider could have billed (and exactly the reservation when the kill
preceded the settlement); `recover` is idempotent, and four processes racing it book each
reservation once (`test_review_gateway_crash.py`). A client that leaves, before or after the
provider answers, for a normal request or a stream, leaves nothing open; retries are separate
reservations, all booked; a ledger locked by another process for 1.5 s delays but does not lose a
settlement, and one locked for longer than the timeout halts the gateway with the reservation open.

**4. Key and token.** The key is in no file, process argument, `/proc/<pid>/environ`, ledger,
log, status file or output of the serving process, also when the provider echoes it in the body
and in two headers; the key file is refused at modes 0640, 0604, 0660, 0644, 0666, and through a
symbolic link to a loose file; the token file and the request log are mode 0600, the run
directory is not world-writable; the token is compared with `hmac.compare_digest` and nowhere
else is it compared; missing, empty, truncated, extended, case-changed and `Basic` credentials
are refused, a wrong `x-api-key` is not rescued by a right `Authorization`, and two `x-api-key`
headers are decided by the first. Fuzzing the validator (Hypothesis, 400 + 300 examples, plus nine
hostile bodies: deep nesting, duplicate keys, NaN, Infinity, BOM, lone surrogates, `1e2`): it
returns a validated body or a refusal, never anything else.

**5. Availability.** 60 clients against a slow provider with `max_concurrent` 8: all answered, the
provider never saw more than eight at once; a count endpoint slower than its timeout falls back to
the byte bound without blocking; the real LiteLLM client against a halted gateway raises
`AuthenticationError` with one request and nothing forwarded; a 400, 404, 413, 422 and 429 do not
halt (a person would call each noise).

**6. The tests themselves.** See "Mutation review".

**7. Documentation claims.** Verified (arithmetic, re-measurement, installed source): the hand
example 0.0296208 USD; 2.56 and 5.12 USD for `max_tokens` 128,000; the ledger speed (53, 206 and
549 ms at 1,502, 6,002 and 15,002 entries; the document says 48, 202 and 561); the example plan's
output; the versions; Harbor's retry counts (3 and 3, wait 4 to 15 s for the wrapper); the 14
executed mutations of the author's tool. Wrong and fixed: the image and PDF overhead argument, the
two reservation figures of the example configuration. Unverified: the list under "Not verified".

## What was added (the three requested features)

**1. The per-session (per-trial) cost cap** (`docs/GATEWAY.md` 5.8, `tests/gateway/test_session_cap.py`,
`test_client_compat.py`, `test_estimate_session_cap.py`). `per_session_cap_usd` (optional, at most
the ceiling). The client's session id (body `session_id`, else `X-Session-ID`) is mapped to a
*session key*: Terminus-2's derived ids (`<id>-cont-<n>`, `<id>-summarization-<n>-<kind>`) belong to
`<id>`; no id means the shared `(no-session)`. The key is the last segment of every ledger unit, so
the trial's totals are sums of the ledger's own units and the check is rule 4 of the atomic
reservation: `spent + reserved + this reservation <= cap`, inclusive to the last microdollar.
The refusal is HTTP 401 `session_cap_exceeded` (final, distinct from `ceiling_exhausted` and the
other budget codes; the ceiling wins when both fail; contention within the trial is a transient
`budget_busy`), the gateway does not halt, and the fact is recorded in the request log
(`refusal`, `client_session`, `session_key`), in `<run dir>/sessions.json` (survives restarts) and
in `status --json` (`sessions_refused_for_cap`; per session `refused_for_cap`, `cap_refusals`,
`committed_usd`, `cap_remaining_usd`). `estimate` flags `TRIAL_CAP_BELOW_RESERVATION`,
`TRIAL_CAP_BELOW_EXPECTED` (both NOT_FEASIBLE), `TRIAL_CAP_TOO_TIGHT` and `TRIAL_CAP_BELOW_UPPER`
(AT_RISK). *Alternative not taken:* an in-memory per-session counter in the gateway (simpler,
but lost at a restart and not part of the atomic step).

**2. The public budget primitive** (`src/cascadebench/budget/ceiling.py`, `Ledger.reserve_under_ceiling`,
`tests/budget/test_budget_ceiling.py`, 44 tests). Additive: the ledger file format and the hash
chain are untouched. The rules (authorization, balance, ceiling, group limits) are a pure function
of the book (`check_reservation`); `GroupLimit(name, limit, includes)` names a group of units by a
predicate; `ReservationDenied` carries `kinds`, `transient`, `groups`. The gateway no longer
reaches into `Ledger._transact`; `gateway/reservation.py` is deleted. **The pin** in
`tests/budget/test_budget_package_rules.py::test_the_package_has_the_expected_modules` exists so
that a new module of the budget package is a deliberate act: every other rule of that file
(no network or credential words, no float, no file I/O in pure modules, full annotations, frozen
dataclasses, documented exports) is parametrised over `PACKAGE_DIR.glob("*.py")`, so a new module
is checked automatically and the pin only forces a person to look. It was not a technical obstacle:
`ceiling.py` was added to the list and passes every rule.

**3. The status document** (`gateway/status.py`, `status --json`, `docs/GATEWAY.md` 10.1,
`tests/gateway/test_status.py`). `ready` with `not_ready_reasons`, `halted` with `halt_reason`
(persisted in `halted.json` the moment the gateway halts, so it survives the process),
`ceiling_usd`, `spent_usd`, `reserved_usd`, `available_usd`, `open_reservations`, `sessions` and
`sessions_refused_for_cap`, `last_request_at`, plus ledger, price-table and request-log summaries.
It reads only; a ledger that cannot be verified or is busy is reported, not raised or waited for;
the existing keys of `status --json` are kept. A test checks that `docs/GATEWAY.md` documents every
key.

## Mutation review

`tests/gateway/tools/mutation_review.py` applies one breakage at a time to a **copy** of the source
(the author's tool edits the repository in place) and runs the gateway, budget and review-gateway
suites with `-x`.

67 breakages applied on a copy of the source: **65 killed**, 2 survived, both equivalent mutants (explained below). One full run took 1,418 s with three workers; four mutations were re-run to record the test that kills them (first column: the breakage; last: the first test that failed).

| Breakage | Result | First failing test |
|---|---|---|
| a plain ceiling is not validated | survived: equivalent: `check_reservation` validates the ceiling again, before anything is written | |
| fast mode accepted | survived: equivalent: the allow-list still refuses the field `speed`; only the message differs | |
| US inference multiplier not applied | killed | `tests/gateway/test_config_and_request.py::test_price_usage_prices_each_field_at_its_own_rate_and_flags_the_unmodelled` |
| a busy ledger is waited for by status | killed | `tests/gateway/test_status.py::test_a_busy_ledger_is_reported_not_waited_for` |
| a group-readable key file is accepted | killed | `tests/gateway/test_no_secret_leaks.py::test_token_files_are_private_and_checked` |
| a non-loopback host is accepted | killed | `tests/gateway/test_config_and_request.py::test_unsafe_or_incomplete_configurations_are_refused[<lambda>-loopback0]` |
| a null cache split is priced at the 5-minute rate | killed | `tests/gateway/test_hardening.py::test_g12_a_null_or_absent_cache_split_is_priced_at_the_one_hour_rate` |
| a provider 401 or 403 does not halt | killed | `tests/review/test_review_gateway_availability.py::test_g5_a_provider_that_rejects_the_gateways_credentials_stops_the_gateway[401-authentication` |
| a start does not wait for a status probe | killed | `tests/gateway/test_hardening.py::test_g13_a_start_that_coincides_with_a_status_probe_waits_instead_of_failing` |
| a stream without final output tokens is trusted | killed | `tests/review/test_review_gateway_bounds.py::test_g7_a_stream_whose_final_usage_has_no_output_count_is_booked_in_full` |
| a zero ceiling is accepted | killed | `tests/gateway/test_reservation.py::test_validation_of_the_ceiling_itself` |
| another model answering is the same model | killed | `tests/gateway/test_config_and_request.py::test_same_model_recognises_aliases_and_dated_snapshots` |
| authorization boundary is exclusive | killed | `tests/budget/test_budget_ceiling.py::test_a_process_killed_at_any_step_leaves_a_ledger_that_still_enforces_the_ceiling[before_append-False]` |
| ceiling check removed | killed | `tests/gateway/test_concurrency.py::test_two_hundred_and_forty_requests_against_a_ceiling_for_a_handful[unbounded]` |
| ceiling ignores open reservations | killed | `tests/gateway/test_concurrency.py::test_two_hundred_and_forty_requests_against_a_ceiling_for_a_handful[unbounded]` |
| ceiling is inclusive (>= instead of >) | killed | `tests/gateway/test_properties.py::test_boundary_reservations_against_a_ceiling_of_two[2]` |
| content blocks are not checked | killed | `tests/gateway/test_hardening.py::test_an_image_or_a_document_needs_the_owner_to_allow_the_type` |
| cost equal to the reservation is an anomaly (>=) | killed | `tests/review/test_review_gateway_bounds.py::test_the_most_expensive_legitimate_answer_costs_exactly_its_reservation` |
| documents of any source accepted | killed | `tests/gateway/test_hardening.py::test_an_image_or_a_document_needs_the_owner_to_allow_the_type` |
| environment proxies are used | killed | `tests/review/test_review_gateway_bounds.py::test_environment_proxies_are_ignored_by_the_upstream_client` |
| every session shares one cap | killed | `tests/gateway/test_session_cap.py::test_a_trial_is_stopped_by_its_own_cap_and_the_message_says_so` |
| everything is transient | killed | `tests/gateway/test_client_compat.py::test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried` |
| grant boundary is exclusive | killed | `tests/budget/test_budget_ceiling.py::test_the_available_balance_boundary_is_inclusive_and_exact` |
| group contention is never transient | killed | `tests/gateway/test_session_cap.py::test_contention_inside_a_session_is_transient_and_not_a_cap_refusal` |
| group limit boundary is exclusive | killed | `tests/gateway/test_client_compat.py::test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried` |
| group limit ignores reservations | killed | `tests/budget/test_budget_ceiling.py::test_random_sequences_never_pass_the_ceiling_or_a_group_limit` |
| group totals ignore other experiments' separation | killed | `tests/budget/test_budget_ceiling.py::test_group_totals_agree_with_the_ledger` |
| group totals ignore spend | killed | `tests/gateway/test_client_compat.py::test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried` |
| images need no inline source | killed | `tests/gateway/test_hardening.py::test_an_image_or_a_document_needs_the_owner_to_allow_the_type` |
| max_tokens limit is exclusive | killed | `tests/review/test_review_gateway_bounds.py::test_max_tokens_exactly_at_the_gateways_limit_is_admitted_one_above_is_not` |
| max_tokens not required | killed | `tests/gateway/test_fail_closed.py::test_requests_the_gateway_cannot_price_are_refused[<lambda>-missing_max_tokens]` |
| model allow-list ignored | killed | `tests/gateway/test_fail_closed.py::test_requests_the_gateway_cannot_price_are_refused[<lambda>-model_not_allowed]` |
| no instance lock | killed | `tests/gateway/test_cli.py::test_status_shows_the_budget_and_the_request_log` |
| output at max_tokens is an anomaly (>=) | killed | `tests/review/test_review_gateway_bounds.py::test_an_answer_that_ends_at_max_tokens_is_normal_one_above_is_not` |
| output_config bytes not added to the bound | killed | `tests/gateway/test_hardening.py::test_the_bytes_of_output_config_are_added_to_the_count_based_bound` |
| per-request cap is exclusive | killed | `tests/gateway/test_concurrency.py::test_two_hundred_and_forty_requests_against_a_ceiling_for_a_handful[unbounded]` |
| per-session cap never applied | killed | `tests/gateway/test_client_compat.py::test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried` |
| phantom spend is never bounded | killed | `tests/review/test_review_gateway_accounting.py::test_d1_phantom_spend_is_bounded_even_when_failures_alternate` |
| prompt above the bound is not an anomaly at equality (>=) | killed | `tests/review/test_review_gateway_bounds.py::test_a_prompt_exactly_at_the_bound_is_not_an_anomaly_one_above_is` |
| provider headers all passed through | killed | `tests/gateway/test_no_secret_leaks.py::test_the_key_and_the_token_never_appear_anywhere_they_should_not` |
| rate cap off | killed | `tests/gateway/test_client_compat.py::test_the_rate_cap_reaches_the_agent_as_a_rate_limit_error` |
| recovery before the lock | killed | `tests/gateway/test_recovery.py::test_reservations_of_a_dead_session_are_booked_as_spent_on_restart` |
| recovery releases instead of booking | killed | `tests/gateway/test_cli.py::test_status_warns_about_reservations_of_a_dead_session` |
| redirects are followed | killed | `tests/review/test_review_gateway_bounds.py::test_a_redirect_from_the_provider_is_never_followed` |
| serve and verify do not warn about a missing cap | killed | `tests/gateway/test_session_cap.py::test_verify_says_when_there_is_no_cap` |
| session cap refusal reported as a ceiling refusal | killed | `tests/gateway/test_client_compat.py::test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried` |
| stale prices are accepted per request | killed | `tests/gateway/test_client_compat.py::test_a_final_refusal_reaches_the_agent_as_an_authentication_error_and_is_not_retried[stale]` |
| the account-error log marker is dropped | killed | `tests/review/test_review_gateway_availability.py::test_g5_a_provider_that_rejects_the_gateways_credentials_stops_the_gateway[401-authentication` |
| the cap refusal is not recorded | killed | `tests/gateway/test_session_cap.py::test_the_stopped_trial_is_recorded_for_the_runner` |
| the halt is not persisted | killed | `tests/gateway/test_status.py::test_a_halt_is_reported_survives_the_process_and_ends_with_a_restart` |
| the lock lives in the run directory again | killed | `tests/gateway/test_hardening.py::test_the_single_instance_lock_belongs_to_the_ledger_and_the_experiment` |
| the request log is world-readable | killed | `tests/review/test_review_gateway_secrets.py::test_files_that_hold_or_describe_a_secret_are_private` |
| the scrubber does nothing | killed | `tests/gateway/test_no_secret_leaks.py::test_the_key_and_the_token_never_appear_anywhere_they_should_not` |
| the session cap may exceed the ceiling | killed | `tests/gateway/test_session_cap.py::test_a_bad_cap_is_a_configuration_error['18']` |
| the spend-limit message does not halt | killed | `tests/review/test_review_gateway_availability.py::test_g9_the_providers_spend_limit_message_stops_the_gateway[400-You have reached your specifi` |
| the token file is world-readable | killed | `tests/gateway/test_no_secret_leaks.py::test_token_files_are_private_and_checked` |
| token check bypassed | killed | `tests/gateway/test_cli.py::test_status_shows_the_budget_and_the_request_log` |
| token compared with == | killed | `tests/review/test_review_gateway_secrets.py::test_the_token_comparison_is_constant_time_and_the_only_comparison` |
| trial ids of Terminus-2 are not normalised | killed | `tests/gateway/test_hardening.py::test_the_session_key_is_the_trial_a_terminus_2_id_belongs_to[abc-cont-2-abc]` |
| unauthenticated paths are logged | killed | `tests/review/test_review_gateway_availability.py::test_g8_a_stranger_cannot_grow_the_request_log` |
| unbilled errors need no provider error body | killed | `tests/gateway/test_uncertain_billing.py::test_an_error_status_without_a_provider_error_body_is_booked_in_full` |
| uncertain billing is released | killed | `tests/gateway/test_recovery.py::test_a_request_still_in_flight_at_shutdown_is_booked_in_full` |
| unknown usage fields ignored | killed | `tests/gateway/test_hardening.py::test_a_usage_key_that_is_not_documented_is_unmodelled_not_zero` |
| unmodelled usage ignored | killed | `tests/gateway/test_uncertain_billing.py::test_unmodelled_usage_books_in_full_and_stops_the_gateway` |
| worst case without output | killed | `tests/gateway/test_client_compat.py::test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried` |
| worst case without the cache-write premium | killed | `tests/gateway/test_client_compat.py::test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried` |
| worst case without the margin multiplier | killed | `tests/gateway/test_client_compat.py::test_the_trial_cap_reaches_the_agent_as_an_authentication_error_and_is_not_retried` |

## Not verified (could not be demonstrated here)

* That Anthropic's tokenizer never produces a token shorter than a byte (the argument of 5.2;
  also the document's "three to four times the real count" for the byte bound),
  what the real `count_tokens` counts (`output_config`, thinking blocks of earlier turns, tools,
  documents by URL), and whether its count is within 10 percent plus 512 of the billed prompt. The
  gateway fails closed on a wrong count (an anomaly halts it, the cost is booked), but the first
  real request is the first test.
* The real error bodies, statuses and wording (the G5 and G9 matchers), that failed requests are
  not billed, that a mid-stream failure is billed, the real `usage` object of a plain request.
* The prices of `configs/pricing.toml` against the live page (they equal `docs/research/api_costs.md`,
  read live on 2026-12-05; this review fetched nothing).
* Behaviour with an ASGI server other than uvicorn 0.55.0, and with a ledger on a filesystem other
  than WSL's ext4 (locks and fsync are not trustworthy on drvfs or a network share).
* Harbor's own behaviour after a refusal (`exception_type: AuthenticationError`, no retry) was
  measured by the author's Docker test; this review re-ran both Docker tests (below) but changed
  neither.

## Conditions under which the pilot must not run

`docs/GATEWAY.md` section 13 lists them; this review added: no `per_session_cap_usd` or no
`session_id_headers` (item 13); a `TRIAL_CAP_*` flag of `estimate` that is not accepted; no
supervised smoke test checked against the Console (item 14); more than one ledger file for the
pilot's money (item 15); a runner that retries a trial stopped by its own cap (item 11). The
status document's `ready` is necessary, not sufficient.

## Test results

* `pytest tests/gateway tests/budget tests/review/test_review_gateway_*.py -q`, the command of the
  assignment, serially: **1,051 passed, 2 skipped** (the two Docker tests, which run only with
  `-m docker`) in 184 s; with `-n 8 -m "not docker"`: 1,051 passed in 37 s. Before the review this
  command did not even collect (G10).
* `pytest tests/gateway -m docker -q`, serially, job prefix `gwrev-`, scratch under
  `.scratch/gwrev/it`: **2 passed** in 37 s (a real Harbor Terminus-2 trial through the gateway
  against the fake provider, and a trial refused by the gateway). Afterwards `docker ps -a`,
  `docker network ls` and `docker images` show no container, network or image of the run
  (the one running container, `cb-local-llm-relay`, belongs to another agent).
* The whole non-docker suite, `pytest -q -n 8 -m "not docker"`: it did **not** complete as
  specified. A worker hung for ten minutes in `tests/generate` (blocked in `open()` on a named
  pipe, `wchan=wait_for_partner`, a test of another owner's unfinished verifier) and the run was
  stopped. Without `tests/generate`: **4,363 passed, 22 failed, 14 xfailed** in 143 s. The 22
  failures are `tests/validation/test_gates_semantic.py` (8) and `test_gates_family.py` (3) and
  `tests/review/test_review_env_gates.py` (10), all about the validation gate T04c of the
  fertilizer environment, and one `tests/hardware` kill test (SIGHUP) that passes when run alone
  (3 passed): in files that other agents were editing, none imports `cascadebench.gateway` or
  `cascadebench.budget`. `tests/runner`, `tests/harbor`, `tests/cli` and every other package passed.
* `ruff check` and `ruff format --check`: clean on every file of the review (62 files).
* Review tests on the original source: 23 failed, 89 passed (see Method).
* Mutation review: see above.

## Cancellation review (2026-12-08)

**Trigger.** `tests/gateway/test_concurrency.py::test_the_semaphore_does_not_lose_requests_under_cancellation`
(twelve clients that give up after 0.15 s, a provider that answers after 0.5 s, `max_concurrent = 2`,
a real server on a loopback port) failed on a busy machine: **5 of 240** runs in a series of 8
parallel processes x 30 rounds, every time with `assert Decimal('0.0592416') == 0` on
`h.reserved()`, after 3.2 seconds, never after the 20 seconds that its polling loop may wait. The
number is two reservations: 2 x 0.0296208 USD, one per slot.

**Question.** Three explanations were possible: (a) a cancellation point in the handler between the
reservation and the `try/finally` that settles it (a vanished client cancels the handler while it
waits for the semaphore, for the provider, or between the answer and the booking); (b) a request
that is really still in flight or stuck; (c) a reader of the ledger at a bad moment.

**Method.** A scratch copy of the test (not part of the repository) with recorders: every ledger
transaction (begin, end, the entries it wrote), every call of the test's polling loop, whether any
handler (`_messages`) or any admitted-request task (`_run_admitted`) was ever cancelled, and when each
request reached the fake provider. Its first run failed and printed (seconds since the start;
`reserved` is replayed from the ledger entries):

```
0.5636  ledger    Spend+Release seq 5..6   -> reserved 0.0296208   request 1 settled
0.5650  ledger    Spend+Release seq 7..8   begins
0.5665  ledger    ... ends                 -> reserved 0           request 2 settled: ZERO
0.5668  provider  count_tokens             request 3: a handler whose client left at 0.21 s
0.5680  ledger    Reservation seq 9        begins
0.5694  poll      h.reserved() -> 0        the test's loop sees the zero and stops waiting
0.5694+ assert    h.reserved() -> 0.0592416   requests 3 and 4 have reserved: the two slots
0.5704  ledger    Reservation seq 9 ends;  seq 10 ends at 0.5720
...     four more pairs; the last settlement ends at 3.1254
zero-reserved windows between a settlement and the next reservation: 1.5, 0.1, 0.1, 0.8, 1.4 ms
provider saw 12 /v1/messages and 12 count_tokens; request log: 12 x ok / 200
no HANDLER-CANCELLED, no ADMITTED-CANCELLED, no RELEASE-UNSENT line anywhere
```

**Result: (c), in the test; there was no leak.** uvicorn 0.55.0 with `h11` does not cancel the handler
of a client that has gone (it only sets a flag), so the ten queued requests of the vanished clients
still ran, two at a time, each reserved, forwarded and booked like any other: twelve provider calls,
twelve `ok` log lines, `reserved` back at zero and every slot free at the end, 3.1 s after the
start. Between one pair and the next the ledger is legitimately at zero for a millisecond (an answer
has been settled, the request that was waiting behind it has not reserved yet), and the test left its
loop on the first zero (`while h.reserved() != 0`) and read two reservations on its very next line.
Not (a): nothing was cancelled. Not (b): nothing was stuck (a stuck request would have kept the
loop for its full 20 seconds). Not a read in the middle of a settlement either: a settlement is one
append of the spend and the release under the ledger's lock, and a reader sees both or neither.
The probability of landing in a window of about a millisecond with a 50 ms poll is the 2 percent
that was measured. **Fix:** the test waits until the gateway has been quiet for a second (the
ledger's head, the provider's counts, the gateway's counters and its requests in flight unchanged),
counts any client-side exception, and keeps its invariants (nothing reserved, the slots back: now
two requests overlap at the provider, every forwarded request booked once). **0 failures in 240
runs** of the same series after the fix, 5 in 240 before.

**What the deterministic tests found** (`tests/gateway/test_cancellation.py`, 29 tests, run on a
copy of the sources as they were before this review: 10 failed, 19 passed). These were not the cause
of the flake: they are other ways in which a cancellation, or a halt, could lose money, leave a slot
or let a queue through, which the real server does not take with a plain disconnect (it does not
cancel handlers) but another ASGI server, uvicorn at the end of its graceful-shutdown timeout, or a
halted gateway does.

| Id | Severity | Where (before) | Finding | Test that failed before | Status |
|---|---|---|---|---|---|
| C1 | test | `test_concurrency.py` | The wait treated one reading of zero as an empty queue (above) | the series: 5 of 240 | fixed in the test |
| C2 | major (unused path) | `app.py` `_run_stream` | A streaming response that the server never iterates was never booked: the handler cancelled while the provider was still answering (the task returned its `StreamingResponse` to nobody), or the server cancelled while it sent the response head (the body generator never started and has no `finally`). The reservation stayed open until the next start (then booked as spent), the concurrency slot was lost for good (`max_concurrent` such events and the gateway serves nothing), the provider connection stayed open. Terminus-2 does not stream | `test_a_stream_whose_handler_is_cancelled_before_the_provider_answers_is_still_booked`, `test_a_stream_whose_server_is_cancelled_while_it_sends_the_first_bytes_is_still_booked` | fixed: `_StreamResponse.finished`, `_drop_unread_stream` |
| C3 | minor | `app.py` `_run_admitted` | A request whose task was cancelled while its answer was being booked was booked a second time as "uncertain" (a no-op on the ledger: the first booking wins), so the request log said `uncertain` / `assumed_worst_case` / 0.0296208 where the ledger held the exact 0.0014, and `max_uncertain_spend_usd` was fed the reservation. Reached by `shutdown` after the grace period, which cancelled every pending task, settlements included. `cb reconcile` would have reported the difference | `test_a_stop_does_not_interrupt_a_settlement`, `test_a_request_whose_settlement_is_pending_is_booked_at_its_usage_once[task-*, both-*]` | fixed: one settlement per request in a task nothing cancels; `shutdown` cancels only what waits for the provider |
| C4 | minor (defensive) | `app.py` `_messages` | An exception between the reservation and the start of its task left the reservation open and gave the slot back | `test_nothing_between_the_reservation_and_the_task_that_owns_it_can_lose_it` | fixed: the hand-over is inside the protected region; the reservation is released |
| C5 | minor | `cli.py` `_config`, `_estimate` | An empty option (`--experiment ""`) was read as "not given" (truthiness), so the configuration's own value was used silently; the same for `--ledger`, `--token-file`, `--pricing`, `--results-dir`, `--gateway-log`, `--session-cap` | `test_an_empty_option_is_a_usage_error_not_silently_ignored[...]` and 3 more | fixed: usage error, exit 2, one line; the code tests `is not None` |
| C6 | major (safety) | `app.py` `_messages` | A request waiting for a concurrency slot was checked against `halted` and `closing` only when it arrived. After a halt (an anomaly, the breaker, an account error, a ledger failure) the requests queued behind `max_concurrent` were still reserved and forwarded one after another when they got their slots, so the overshoot after a first anomaly (14.16) was the length of the queue, not `max_concurrent` requests. The ceiling still held: every reservation is checked | `test_a_request_that_waited_for_a_slot_is_refused_when_the_gateway_halted_or_stopped_meanwhile[halts, stops]` | fixed: the check is repeated when the slot is taken (`_check_running`) |

Pinned and found already sound (they passed on the unchanged source): a request that leaves while it
waits for a slot, while its tokens are counted, or while its reservation is being written (running
or queued behind a busy ledger thread: released, nothing sent); a handler cancelled while the
provider has the request (the task finishes: booked at the answer's usage, once); a task cancelled
there (the whole reservation, once); a provider refusal after the client left (released); a
stream whose client leaves in the middle (the whole reservation); an unexpected exception inside the
gateway (the whole reservation, the gateway halts).

**Mutation review of this work** (`tests/gateway/tools/mutation_review.py`, the whole tool, four
workers, 1,295 s): 79 breakages, **77 killed**, 2 survivors, the same two equivalent mutants as at
the first review (a plain ceiling that `check_reservation` validates again; fast mode that the
allow-list refuses by another message), none skipped: nothing that was killed before is lost.
Eleven breakages are new, and each is killed by a test of `tests/gateway/test_cancellation.py`:

| Breakage | Result | First failing test |
|---|---|---|
| a client that leaves cancels its request (the handler awaits the task unshielded) | killed | `test_a_request_in_flight_at_the_provider_is_booked_at_its_usage_when_only_the_client_leaves` |
| a reservation written for a client that left is not given back | killed | `test_a_client_that_leaves_while_its_reservation_is_written_gets_it_back[running]` |
| a slot is not given back when the handler is cancelled | killed | `test_a_request_that_leaves_while_its_tokens_are_counted_gives_the_slot_back` (also `...halted_or_stopped_meanwhile[halts]`) |
| a failure between the reservation and its task keeps the reservation | killed | `test_nothing_between_the_reservation_and_the_task_that_owns_it_can_lose_it` |
| a settlement is cancelled with the task that waits for it (not shielded) | killed | `test_a_request_whose_settlement_is_pending_is_booked_at_its_usage_once[task-running]` |
| a request cancelled during its settlement is booked a second time | killed | `test_a_request_whose_settlement_is_pending_is_booked_at_its_usage_once[task-running]` |
| a stop cancels a settlement under way | killed | `test_a_stop_does_not_interrupt_a_settlement` |
| a stream response the handler never took is not booked | killed | `test_a_stream_whose_handler_is_cancelled_before_the_provider_answers_is_still_booked` |
| a stream response the server dropped unread is not booked | killed | `test_a_stream_whose_handler_is_cancelled_before_the_provider_answers_is_still_booked` |
| a stream response never tells the gateway that the server is done with it | killed | `test_a_stream_whose_server_is_cancelled_while_it_sends_the_first_bytes_is_still_booked` |
| a request that waited for a slot is not checked against a halt | killed | `test_a_request_that_waited_for_a_slot_is_refused_when_the_gateway_halted_or_stopped_meanwhile[halts]` |

`tests/gateway/test_mutation_anchors.py` (80 cases) fails at once when a breakage no longer finds
exactly one place in the source (the tool would only say `SKIPPED` at the end of its twenty minutes).

**Test results of the cancellation review** (2026-12-08):

* The series that failed: `pytest tests/gateway/test_concurrency.py::test_the_semaphore_does_not_lose_requests_under_cancellation`
  in 8 parallel processes x 30 rounds. Original test: **5 failed of 240** (all `0.0592416`, all after
  3.2 to 3.3 s). Reworked test, after the fix of the test and before the halt fix: 240 of 240
  passed; on the final code: **240 of 240 passed** (4.8 to 5.1 s each).
* `tests/gateway/test_cancellation.py`: 8 parallel processes x 5 rounds on the final code: 40 of 40
  passed (29 tests each); on a copy of the sources as they were before this review: **10 failed, 19 passed**.
* `pytest tests/gateway tests/budget tests/review/test_review_gateway_*.py -q -n 6 -p no:cacheprovider -m "not docker"`:
  **1,269 passed** in 41 s (1,146 before: 29 cancellation tests, 14 command-line tests and 80
  mutation-anchor cases were added).
* `pytest tests/gateway -m docker -q -p no:cacheprovider`: **2 passed** in 39.6 s (a real Harbor
  Terminus-2 trial through the gateway against the fake provider, and a trial refused by it); the
  containers that `docker ps` showed afterwards belong to other agents (the local-model relay and
  their verifiers), none to this run.
* `ruff check` and `ruff format --check`: clean on `src/cascadebench/gateway`, `tests/gateway` and
  `tests/review/test_review_gateway_*.py` (53 files).
* Not verified: behaviour with an ASGI server other than uvicorn 0.55.0 with `h11` that really
  cancels handlers on a disconnect (simulated here by cancelling the handler task in process;
  hypercorn, daphne or granian were not run), and any of the above against the real provider.
