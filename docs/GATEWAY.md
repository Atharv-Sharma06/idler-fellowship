# The model gateway: a hard spending bound for paid Terminus-2 runs

`cascadebench.gateway` is a local HTTP service that every paid model request must pass through.
It holds the real API key, reserves each request's worst-case cost on the budget ledger before
forwarding it, settles the real cost afterwards, and fails closed whenever it cannot prove that a
request is affordable. It exists because **Terminus-2 has no spending limit of its own**
(`docs/ISOLATION.md`, last section; `docs/harbor/agents.md` 5.1): the runner's `max_budget_usd`
reaches only Claude Code, which runs inside the task container and cannot reach a provider.

Status (2026-12-07; cancellation and halt review added 2026-12-08, section 16.1; two independent
reviews of the spend controls, 16.2 and 16.3): implemented, independently reviewed (section 16,
`docs/reviews/gateway_review.md`, `docs/reviews/gateway_independent_review.md`) and tested against a
fake provider only. **No real model provider was ever contacted, no real key
exists in this environment, and no paid request has been made.** Everything in section 11 is
evidence from fakes; section 14 lists what that evidence does not cover. The paid pilot must not
run unless every condition in section 13 holds.

Code: `src/cascadebench/gateway/`. The one ledger primitive the gateway needs (a reservation that
also checks an absolute ceiling, and a cap per trial, inside the ledger's critical section) is the
public budget API `Ledger.reserve_under_ceiling` (`src/cascadebench/budget/ceiling.py`,
section 5.6).
Tests: `tests/gateway/`, `tests/budget/test_budget_ceiling.py` and
`tests/review/test_review_gateway_*.py`. Verified with Harbor 0.28.0, LiteLLM 1.112.2, Python
3.13.18, Starlette 1.10.0, uvicorn 0.55.0, httpx 0.29.0, Docker Desktop engine 29.9.2.

## Contents

1. [What it guarantees](#1-what-it-guarantees)
2. [Architecture](#2-architecture)
3. [Threat model](#3-threat-model)
4. [What Terminus-2 and LiteLLM send, and how they react](#4-what-terminus-2-and-litellm-send-and-how-they-react)
5. [Admission and settlement rules](#5-admission-and-settlement-rules)
6. [Configuration reference](#6-configuration-reference)
7. [Running a pilot through the gateway](#7-running-a-pilot-through-the-gateway)
8. [The ledger: units, entries, recovery, speed](#8-the-ledger-units-entries-recovery-speed)
9. [Pilot cost tooling: `estimate`](#9-pilot-cost-tooling-estimate)
10. [Command-line reference](#10-command-line-reference)
11. [Evidence](#11-evidence)
12. [Defence in depth: checklist for the budget owner](#12-defence-in-depth-checklist-for-the-budget-owner)
13. [When the paid pilot must NOT run](#13-when-the-paid-pilot-must-not-run)
14. [Known gaps and residual risks](#14-known-gaps-and-residual-risks)
15. [Changes needed outside this package](#15-changes-needed-outside-this-package)
16. [Review and resolution](#16-review-and-resolution)

## 1. What it guarantees

For any sequence of requests that go through the gateway, **recorded spend plus open
reservations never exceeds the ceiling** (17 USD for the pilot), provided the provider never
bills a request for more than its worst case (section 5.2). Requests that the gateway cannot
price, cannot reserve, or cannot attribute are refused before anything is sent. A request whose
billing cannot be established is booked as spent at its full reservation, never as free. If the
ledger is missing, corrupt or tampered with, or if anything the gateway assumed turns out to be
wrong, it stops admitting requests (it *halts*) until a person restarts it.

With `per_session_cap_usd` set, the same holds **per trial**: the spent plus reserved money of
one client session never exceeds the cap (section 5.8), and the refusal that says so is
distinguishable from "the ceiling is reached".

It does **not** guarantee anything about money spent by other means: another process holding the
key, another key, another account (section 3). The only protection against those is the spend
limit on the provider's side (section 12), which is why that checklist is part of the design.

## 2. Architecture

```
 WSL host
 ┌──────────────────────────────────────────────────────────────────────────────────────────┐
 │  Harbor process (Terminus-2 + LiteLLM)                                                    │
 │    knows: gateway URL, per-run bearer token (--api-key-name)   never the provider key     │
 │        │  docker exec (keystrokes)                  │  POST /v1/messages                   │
 │        ▼                                            ▼                                      │
 │  ┌───────────────────────────┐        ┌──────────────────────────────────────────────┐   │
 │  │ task container            │        │ gateway  (127.0.0.1:<port>, one per ledger)  │   │
 │  │ network_mode: none        │        │  1 authenticate token   2 validate request   │   │
 │  │ no credential, no route   │        │  3 bound input tokens   4 price worst case   │   │
 │  └───────────────────────────┘        │  5 RESERVE on ledger (atomic, ceiling)       │   │
 │                                       │  6 forward with the real key  7 SETTLE       │   │
 │      budget ledger (hash-chained,     └────────────┬─────────────────────────┬───────┘   │
 │      locked, fsynced)  ◄────────────────────────── ┘                         │           │
 └───────────────────────────────────────────────────────────────────────────────┼───────────┘
                                                                                  ▼ HTTPS
                                                                       api.anthropic.com  (or a fake)
```

* One gateway process serves one (ledger, experiment). A second one is refused by an `flock`
  on `<ledger>.gateway-<experiment>.lock` next to the real ledger file (symbolic links resolved,
  so neither a different `state_dir` nor another spelling of the path avoids it), which the
  kernel drops if the process dies.
* The gateway speaks only `POST /v1/messages`, non-streaming and streaming. `GET /_cb/health`
  (no authentication, reveals only "ok" and "halted") and `GET /_cb/status` (token required) are
  for operators. **Everything else is refused explicitly** (HTTP 404/405, code `not_served`).
* The real key is read once, inside the gateway, from a file (mode 0600 enforced) or from a
  named environment variable of the gateway. It is revealed in exactly one place
  (`Upstream._headers`), never logged, never written, never returned (section 3). Harbor gets a
  random per-run token instead, selected by *name* with `--api-key-name`, so Harbor's own
  scrubber, its job files and the Docker environment never see the real key.
* Ledger calls run on one dedicated thread. The ledger's own file lock still arbitrates with other
  processes (the runner, a person with a shell).
* After a request is reserved, **a task, not the HTTP handler, owns it** until it is settled, and
  the settlement is a task of its own that nothing cancels. A client that disconnects, a server that
  cancels the handler, or a gateway that is stopped cannot leave a request unbooked or booked twice:
  an in-flight request whose task is cancelled is booked at its full reservation (section 5.9 has the
  rule for every await point, and the tests that cancel at each).

Modules (`src/cascadebench/gateway/`): `config` (strict TOML), `credentials` (key, token,
redaction), `errors` (refusals), `request` (allow-list validation), `bounds` (worst case, bounds,
exact cost), `admission` (the only ledger client), `app` (pipeline, forwarding, streaming,
settlement), `upstream` (the only code that holds the key), `server` (lock, recovery, socket,
uvicorn), `reqlog`, `records` (the halt and per-session records), `status` (the machine-readable
status), `estimate`, `cli`.

## 3. Threat model

**What it protects against**

| Threat | How |
| --- | --- |
| A runaway agent loop, a retry storm, high concurrency | Every request reserves its worst case first; nothing is forwarded unless it fits under the ceiling; a request-rate cap, a concurrency limit and a per-request cap bound the rest. |
| Concurrent requests racing past the ceiling | The check and the reservation are one critical section of the ledger (`Ledger.reserve_under_ceiling`, section 5.6). Tested with 240 concurrent connections, and with eight processes at the budget level. |
| One runaway trial using the whole ceiling | The per-session cap (section 5.8), if configured: it limits spent plus reserved of one client session in the same critical section, and its refusal (`session_cap_exceeded`) is distinct from the ceiling's. |
| Options that change the price in ways the table does not model | Allow-list: fast mode, service tiers, regional inference, server tools, MCP, containers, context management and unlisted beta features are refused by name (section 5.1). |
| The agent (or the model) learning the key | The key never enters Harbor, the task container, a job directory or any log. A provider that echoes the key back **as it is** is scrubbed (`credentials.Scrubber`, a *literal-echo guard* and no more: finding I06), in exactly these spellings: plain, JSON-escaped, URL-quoted (either case of the escapes, with and without `/` kept, every character escaped), hexadecimal (either case), and base64 in both alphabets, at any position of a longer encoded text and with or without padding (`tests/gateway/test_scrubber_encodings.py`; a fragment of at least 10 base64 characters stands for a secret of at least 8; a value shorter than 8 characters is not scrubbed). Not covered: a secret that was split, reordered, compressed, encrypted, interleaved with other text or otherwise transformed (base64 of a hex form, for one). The key is kept from the model by never being in a place the model or the agent can read; the scrubber is the last line, not the defence. |
| Anything in the task container reaching the gateway | The container has no network at all (`network_mode: none`); verified inside a real trial (section 11.3). The gateway also listens on loopback only and demands the token. |
| A tampered, truncated, reordered or deleted ledger | Every ledger call re-verifies the whole hash chain and the head anchor. Any failure refuses the request and halts the gateway. |
| A crash or `kill -9` of the gateway | Open reservations of a dead session are booked as spent at their full amount by the next gateway (never released). Verified with a real SIGKILL. |
| A stale price table | Every request checks the table's age (30 days by default) and is refused if it is older. |
| Uncertain billing (reset, timeout, truncated or malformed answer) | Booked at the full reservation. |

**What it does not protect against**

* **Another process of the same operating-system user.** It can read the key file or
  `/proc/<pid>/environ` of the gateway, and call the provider directly. The gateway cannot
  prevent that (a separate OS user would need system changes that were not authorised). The
  mitigations are a dedicated key, a dedicated Console workspace with a spend limit equal to the
  ceiling, and auto-reload off (section 12).
* **A compromised host process** (Harbor itself, a Python dependency, a shell on the workstation).
  Same reasoning. Terminus-2's own code runs in the Harbor process and is trusted.
* **A provider-side price change** inside the freshness window: the table is the source of cost.
  The 10 percent of the default multiplier is **not** a margin for a price rise (independent review
  finding R2-F2): it is the price multiplier of US-only inference, which a request cannot rule out
  (5.2), and with a workspace routed US-only it is used up entirely, so nothing is left for a rise.
  A rise is covered only by a `worst_case_multiplier` above 1.1 in the gateway configuration (1.1 is
  the floor; `estimate` uses the larger of the plan's and the configuration's, section 9), at the
  price of reserving more per request. Otherwise it is caught only by reconciling against the
  Console (`Ledger.reconcile_total`).
* **Usage reported late or wrongly.** Settlement trusts the `usage` object of the response; the
  provider's billing data arrives hours later (`docs/research/api_costs.md` 4.4). Differences are
  found by reconciliation, not by the gateway.
* **Spend by requests that bypass the gateway**: the runner's Claude Code conditions (separately
  gated by their own reservations), manual `curl`, a developer's own login.
* **A trial that is expensive but legitimate**: the ceiling is aggregate. Without
  `per_session_cap_usd` one runaway trial can consume it (`status` warns when no cap is
  configured). With it, the trial is stopped at its own cap; a client that invents a new session id
  for every request escapes the cap, which matters only for a client that is not Harbor (section
  5.8). Also bound trials with Terminus-2 `max_turns`, the task's agent timeout, and the runner's
  halting rule (section 15).
* **Availability.** The gateway is a single point of failure, and fails closed.

## 4. What Terminus-2 and LiteLLM send, and how they react

Measured on 2026-12-07 against Harbor 0.28.0 and LiteLLM 1.112.2 with loopback stubs
(`tests/gateway/tools/probe_litellm.py`, `tests/gateway/test_client_compat.py`,
`tests/gateway/test_gateway_docker.py`). Older knowledge of Harbor or LiteLLM is wrong where it
disagrees.

**The request.** `harbor run -a terminus-2 -m anthropic/claude-opus-5-5 --base-url URL
--api-key-name VAR` makes LiteLLM send, non-streaming:

```
POST {URL}/v1/messages
user-agent: litellm/1.112.2     anthropic-version: 2023-06-01     accept: application/json
content-type: application/json  x-api-key: <the value of $VAR>
{"model": "claude-opus-5-5", "max_tokens": 128000, "messages": [{"role": "user",
  "content": [{"type": "text", "text": "...", "cache_control": {"type": "ephemeral"}}]}]}
```

* **`max_tokens` is 128,000 unless the agent sets it.** LiteLLM fills it in from its cost map for
  Opus 5.5. That alone reserves 2.56 USD of output per request (5.12 for Fable 5.2). The pilot
  conditions **must** set `--ak 'llm_call_kwargs={"max_tokens": N}'` (verified: it reaches the
  body). The gateway refuses anything above `max_output_tokens` and the message tells the person
  what to set. A request without `max_tokens` is refused too.
* `reasoning_effort` becomes `"thinking": {"type": "adaptive", "display": "summarized"}` and
  `"output_config": {"effort": "high"}`; `max_thinking_tokens` becomes adaptive thinking with an
  effort. Both are accepted. No `anthropic-beta` header was sent in any measured configuration.
* Terminus-2's summarisation sub-calls add a top-level **`session_id` body field** and an
  `X-Session-ID` header. The provider's API would reject the unknown field, so the gateway
  removes it before forwarding and logs it. With `--ak 'session_id_headers=["X-Session-ID"]'`
  every request of a trial carries that trial's session id (verified equal to the trial's
  `trajectory.json` `session_id`), which is how **cost per trial** is attributed from the log.
* LiteLLM never calls `/v1/messages/count_tokens` for Terminus-2 and does not stream. The gateway
  supports streaming anyway (section 5.4). It calls the provider's count endpoint itself, but does
  not serve that endpoint (or any other) to clients.
* **Which session ids exist.** Read from `harbor/agents/terminus_2/terminus_2.py` (not exercised in
  a paid run): with `session_id_headers` the agent sets those headers on every call to its own
  session id (a UUID4 unless one is given); after a context hand-off it continues as
  `<id>-cont-<n>`, and its summarisation sub-calls use `<id>-summarization-<n>-summary`,
  `...-questions` and `...-answers` (header and body field). The gateway maps all of them to the
  trial's own id for its cost cap (section 5.8). Without `session_id_headers` no header is sent and
  all requests share one session.

**The reaction to a refusal.** Harbor's `LiteLLM.call` retries every exception except
context-length, output-length and `AuthenticationError`, three times with waits of at least four
seconds; `Terminus2._query_llm` wraps it in three more attempts without a wait. So:

| What the gateway returns | LiteLLM raises | Measured result |
| --- | --- | --- |
| Final refusal, HTTP 401 `authentication_error` | `AuthenticationError` | one gateway request per LiteLLM call (no wait, no retry by Harbor's wrapper); **three** per Terminus-2 query; then the trial ends with `exception_type: AuthenticationError`, `policy {should_retry: false, should_grade: false, has_valid_reward: false}`, no verifier result. Nothing is forwarded. |
| Transient refusal, HTTP 429 with `retry-after` (rate cap, budget held by requests in flight, ledger lock busy) | `RateLimitError` | retried by Harbor with waits. |
| Provider 529 / 500 / 429 passed through | `InternalServerError` / `RateLimitError` | as without a gateway. |

401 is used for *every* final refusal (budget, ledger, validation) because it is the only status
that Harbor's wrapper does not retry and that cannot be mistaken for a context-length error
(a 400 can). Refusal messages avoid every phrase LiteLLM maps to another exception ("prompt is too
long", "overloaded", ...); `test_fail_closed.py` checks the texts against LiteLLM's own
classifier. **The runner must therefore recognise a gateway refusal in a trial's exception**
(`AuthenticationError` whose message starts `cascadebench-gateway refused`) and stop the run
instead of classifying it as an infrastructure failure and retrying (section 15).

## 5. Admission and settlement rules

### 5.1 What is accepted

`request.py` allows exactly these body fields: `model`, `messages`, `max_tokens`, `system`,
`stream`, `temperature`, `top_p`, `top_k`, `stop_sequences`, `metadata` (`user_id` only),
`thinking` (`type`, `budget_tokens`, `display`), `output_config` (`effort`, `format`), `tools`
(custom client tools only), `tool_choice`, `cache_control`, and the client extension
`session_id` (removed before forwarding). **Content blocks** are accepted only if their type is in
`allowed_content_types` (default: `text`, `tool_use`, `tool_result`, `thinking`,
`redacted_thinking`; `tool_result` content and `system` blocks are checked recursively): a
document or image that the provider fetches (URL, stored file) or renders per page (a PDF) has
tokens that the bytes of the request do not bound (section 5.2). Adding `image` to the list
accepts inline base64 images only, each charged `image_allowance_tokens` (at least 4,784) on top of
the bytes (5.2), and adding `document` accepts plain-text documents only; a PDF,
a URL and a file id are refused whatever the list says. The body that is forwarded is re-serialised from what
was validated; duplicate keys, `NaN`, non-objects and invalid UTF-8 are refused. Refused by name:
`speed`, `service_tier`, `inference_geo`, `mcp_servers`, `container`, `context_management`,
`betas`, typed (server) tools, any other field, any `anthropic-beta` value that is not in
`allowed_betas`, and any `anthropic-version` that is not in `allowed_anthropic_versions` (code
`unsupported_version`). **The API version is an allow-list** (independent review, second round): the
gateway used to forward whatever version the client sent, and a newer one can change what a request
means and what it costs (2026-10-21 rejects `temperature`, `top_p` and `top_k` on every model); the
default list holds only the 2023-06-01 that LiteLLM 1.112.2 sends, a request without the header is
sent as 2023-06-01 and so needs it listed, and a second version is a decision of the budget owner
(it needs the bounds of this document checked against it, and the canary repeated). The model must
be on the allow-list **and** priced (`UnknownModelError` is a refusal, never a zero).

**Sampling parameters are forwarded as the client sent them** (independent review finding R2-F4).
`temperature`, `top_p` and `top_k` are on the list because older models take them; the gateway does not
know which model rejects which value. The Claude 5.5 models reject a non-default value with HTTP 400 and
Opus 5.5 any value, and that answer passes through unchanged with the reservation released (section
5.4). A paid trial must therefore not send one, and what stops it is the **runner's route rule**, not
the gateway: a gateway condition sends no temperature (`sampling.temperature = "provider-default"`, the
option is left out) unless the model's row of `PAID_SAMPLING` (`src/cascadebench/harbor/routes.py`, the
one table, with its source and date) says it takes a number, `top_p` and `top_k` cannot be set at all,
and the agent options of a paid condition are an allow-list (`docs/RUNNER.md` 7.5). The canary's case
C (`docs/PILOT_RUNBOOK.md`) sends a rejected value on purpose, so that the provider's 400 can be
classified before the pilot: it needs Opus 5.5 (any value is rejected) or a value other than 1.0 on
Sonnet 5.5 or Haiku 5.5.

### 5.2 The worst-case formula

For model `m`, an upper bound `N` on the prompt tokens, `M = max_tokens`:

```
worst = multiplier x max over f in { uncached input, cache read, 5-minute write, 1-hour write } of
        PriceTable.cost_bounds( m, Usage(f = N, output = M) ).upper
```

* `cost_bounds(...).upper` is the budget package's own bound: for Haiku 5.5, when `N` exceeds the
  100,000-token tier, every rate is the dearer of the two cards **including output**.
* Putting all `N` tokens in the dearest input-side field (the 1-hour cache write, 2x input)
  makes the bound independent of how the request is split between cached and uncached tokens.
* `M` bounds everything the model can bill as output, thinking included (the response's
  `output_tokens` is inclusive, `docs/research/api_costs.md` 3.4).
* `multiplier` is 1.10 by default and **can never be lower: 1.1 is a floor** (the constant
  `bounds.MIN_WORST_CASE_MULTIPLIER`). It covers `inference_geo = "us"` (x1.1), the one surcharge
  a request cannot rule out: the provider applies the *workspace's* default inference geography
  when a request names none, and a request may not name one (`inference_geo` is refused by name,
  5.1), so the gateway never knows from a request which price it will be billed at. Responses
  that report it are priced with the x1.1. A reservation below the floor could be exceeded by such
  a response and the ceiling crossed with the request answered (independent review finding I01:
  `worst_case_multiplier = 1` ended a ledger of 17 USD at 17.008624). So the configuration
  loader refuses `worst_case_multiplier` below 1.1 (`ConfigError`), the plan of `estimate`
  (`worst_case_multiplier` of a plan file, 9) refuses it as well, the estimate that `cb budget
  estimate`, `cb run --dry-run` and the preflight of a real run show uses the larger of the plan's
  and the gateway configuration's multiplier (and count margins), and `worst_case_cost` raises
  `ValueError` for a lower one: the reservation, the estimate and the preflight hold one number.
  The other surcharges in `configs/pricing.toml` are not reachable by an allowed request: fast mode
  (about 2x), the priority and batch tiers and server tools such as web search (0.01 USD a call)
  each need a request field that 5.1 refuses, and a response that reports one is booked at no less
  than its reservation and halts the gateway (5.4). `tests/gateway/test_reservation_floor.py`
  fails if a new `[[unmodelled]]` entry is added without saying how it is covered.

Example, tested by hand: Opus 5.5, `N` = 866, `M` = 1,000: (866 x 8 + 1,000 x 20) / 10^6 x 1.10 =
**0.0296208 USD** (`test_fail_closed.worst_case_of_the_standard_request`). A Hypothesis property
test checks, for every model in the price table, every split of the prompt between the four
input fields and bounds around 100,000, that the exact cost never exceeds the worst case (and
x1.1 never exceeds it with the margin).

**The input bound `N`.** The gateway asks the provider's free `POST /v1/messages/count_tokens`
(same model, messages, system, tools, thinking) and uses `ceil(count x 1.10) + 512 +
len(output_config in bytes)`, never more than the byte bound. (`output_config` can carry a JSON
schema that the provider adds to the prompt; the count call is not sent it, so its bytes are
added; this is review finding G3.) If counting is off, fails, times out, or returns anything but a
non-negative integer, it uses the **byte bound**: `len(request body in bytes) + 8192`.

*Why bytes bound tokens (for text).* A Claude token stands for at least one byte of the text it
was cut from (the tokenizer works on UTF-8 bytes; no token stands for zero bytes of input). The
text the model reads is a subset of the request body: JSON syntax, field names and escapes add
bytes that are never tokenized, and a JSON escape (`\u00e9`) is longer than the character it
stands for. So text tokens never exceed body bytes. What is not text and is still in the bytes
(role markers per message, the tool-use system prompt the provider adds) is covered by the fixed
8,192-token overhead. In practice the bound is three to four times the real count (unverified,
see section 16), so a byte-bounded request can be refused by the per-request cap although it
would have been cheap; that error is in the safe direction.

**This is an argument, not a measurement:** nothing was tokenized with Anthropic's tokenizer
here. And it is an argument about text only. It does **not** hold for content whose tokens do not
come from the bytes of the request: a document or an image given by URL or file id is fetched by
the provider (no bytes at all in the request), and a PDF is priced per page (a page can be a few
bytes). The first version of this section covered them with "an image is at most about 1,600
tokens and a PDF page about 3,000, covered by the fixed overhead"; that is a per-item figure
against a fixed allowance, and it fails from the third page, or for one URL (review finding G3).
Those blocks are therefore refused (`allowed_content_types`, section 5.1) rather than bounded.
The provider count is not trusted alone either: a response whose prompt is larger than the bound
used is an anomaly and halts the gateway (section 5.5).

**Inline images, the one opt-in case that has a bound of its own** (independent review finding
R2-F1). An inline base64 image is charged by its pixels, `ceil(width / 28) x ceil(height / 28)`
tokens, capped at 4,784 for images of up to 2,576 pixels on a side (the standard tier caps at
1,568), however few bytes it compresses to: a lossless one-colour WebP of 1,568 x 1,568 pixels is
about 150 bytes and 3,136 tokens, so a request with sixty of them is under 20,000 bytes and
188,000 tokens. The bytes do not bound that, and the fixed 8,192 tokens cover two or three images
at most. So the byte bound is
`len(body) + 8,192 + images x image_allowance_tokens`, where `images` counts every inline image
block of the messages (those inside `tool_result` content and in the `content` source of a
document included) and `image_allowance_tokens` is at least 4,784, the most one image can cost (a
lower value is a `ConfigError`; a higher one only makes the bound looser, in the safe direction).
The byte bound also caps the provider's count, so the allowance protects a request with images when
the count endpoint answers too. The figures come from the vision documentation (read 2026-12-08);
they were not measured, and nothing in the pilot sends an image: images are off by default
(`allowed_content_types`) and the owner who adds `image` accepts a bound that is argued, not
observed. A URL, a stored file and a PDF stay refused whatever the list says. (Tests:
`tests/gateway/test_image_allowance_and_versions.py`, and the reviewer's own case in
`tests/review/test_review_gateway_indep2_accounting.py`.)

### 5.3 Admission, in order (every step before 8 can refuse, and nothing is forwarded)

| # | Step | Refusal codes (final = HTTP 401, transient = 429) |
| --- | --- | --- |
| 1 | Token (`x-api-key` or `Authorization: Bearer`), constant-time compare | `bad_token` |
| 2 | Not halted, not shutting down, `max_requests_total` not used up | `halted`, `shutting_down`, `request_limit` |
| 3 | Body read (size-limited) and validated (5.1, content blocks included) | `body_too_large`, `bad_request`, `unsupported_option`, `unsupported_beta`, `unsupported_version`, `unknown_model`, `model_not_allowed`, `missing_max_tokens`, `max_tokens_over_limit` |
| 4 | Request-rate cap (sliding minute) | `rate_cap` (transient, `retry-after`) |
| 5 | Price table fresh | `stale_prices` |
| 6 | Concurrency slot (`max_concurrent`), then step 2 again | (waits); `halted` or `shutting_down` if the gateway halted or began to stop while this request waited (5.5) |
| 7 | Free token count, then **step 2 once more**, then the input bound (5.2), worst case, per-request cap | `halted` or `shutting_down` if the gateway halted or began to stop during the count (up to `count_timeout_s`, 5.5); `request_too_costly` |
| 8 | **Reserve atomically on the ledger** (5.6); first the head anchor is made current if it is known to lag (below) | `no_authorization`, `authorization_revoked`, `authorization_exhausted`, `grant_exhausted`, `ceiling_exhausted`, **`session_cap_exceeded`** (this trial's own cap, 5.8), `budget_busy` (transient), `ledger_busy` (transient), **`ledger_anchor_unwritable`** (transient: the head anchor cannot be written, below), `ledger_unverifiable` (halts), `ledger_unavailable` (halts), `internal_error` (halts) |
| 9 | **Step 2 a last time, immediately before forwarding** (the reservation, which can wait for the ledger lock for up to `ledger_lock_timeout_s`, is given back unspent when the gateway halted meanwhile: 5.5), then forward with the real key | `halted` or `shutting_down` (the request holds a reservation: it is released, nothing is booked, nothing is sent) |

Budget refusals distinguish **contention** from **exhaustion**: a reservation that would fit if
every other open reservation were released is `budget_busy` (429, retry shortly); one that cannot
fit even then is `ceiling_exhausted` / `authorization_exhausted` / `grant_exhausted` (401, final:
stop the run) or `session_cap_exceeded` (401, final: this trial is over, the run is not). When a
reservation fails both the ceiling and the session cap, the ceiling is reported.
The (free) token count of step 7 happens before the reservation, so a budget refusal may follow
a count call; validation refusals (steps 1 to 5) send nothing at all, not even a count.

**The head anchor (step 8; independent review finding I02).** The ledger keeps, next to its file,
an *anchor*: the `seq` and `hash` of its last entry, rewritten after every append. Its job is to
reveal a ledger that was **cut back to an earlier state**, which would make the gateway forget what
it had already spent and let it spend the same money again; a hash chain alone cannot see a cut
at its end. An append commits its entries first and writes the anchor last. If that last step
fails (a full disk, a read-only file system) the entries are on disk and the append still succeeds
(refusing to report money that is booked would be worse), but the anchor *lags* and the newest
entries are not protected against being removed unnoticed. The ledger remembers the failure
(`Ledger.anchor_fault`) and `Ledger.sync_anchor()` repairs it (it appends nothing, refuses a
ledger that fails verification and never creates a missing anchor: that takes `reanchor`). The
gateway's rule is that **it takes on no new spending while the anchor cannot be written**:

* before reserving, a known lag is repaired; if that fails the request is refused with the
  transient `ledger_anchor_unwritable` (429 with `retry-after`, never a halt) and **nothing is
  written**;
* the first failure is only known after the reservation was committed: then the reservation is
  released unspent (nothing was sent) and the request is refused the same way; if even that release
  cannot be written the gateway halts (`ledger_unavailable`, the reservation stays open and is booked
  as spent by the next start);
* settlements are never refused for it: a request that was sent is booked whatever the anchor says;
* the gateway admits again **by itself, with no restart**, as soon as an anchor write succeeds
  (each request retries it while the failure lasts); `GET /_cb/status` says meanwhile
  `ledger_anchor: {"ok": false, "error": ..., "since": ..., "head_seq": ..., "refusal": ...}` and
  the status document of 10.1 reports `ledger.anchor_lag` (entries the anchor does not cover) and a
  warning. A gateway that cannot write the anchor when it **starts** does not start (`StartupError`);
  a start that can writes it, which repairs a lag that a crash left.
* the lag is not a `not_ready_reasons` entry of 10.1 on purpose: the running gateway repairs it by
  itself and refuses requests until it can, so the runner would otherwise wait for a repair that only a
  request or a restart can make. The warning is carried into the batch manifest.

Tested by `tests/budget/test_budget_anchor_fault.py` and `tests/gateway/test_anchor_fault.py`
with a synthetic disk error and the fake provider.

### 5.4 Settlement

| What happened | Booked | Ledger entries |
| --- | --- | --- |
| 2xx, usage complete, modelled, within bounds | cost of the reported usage at the table prices (per field; Haiku per request), the rest of the reservation released | spend (`price_table`), release |
| 2xx, usage missing or malformed (no usage, not JSON, string or float or negative or boolean count, cache split that disagrees with its total) | **full reservation** | spend (`assumed_worst_case`) |
| 2xx, usage reports something unmodelled (`service_tier` other than standard, `speed` other than standard, `inference_geo` other than global/us, `server_tool_use`, `iterations`, **any usage field that is not one of the documented keys**, or an unknown key inside `cache_creation`) or another model answered | the larger of the reservation and the cost; gateway **halts** | spend (`assumed_worst_case`) |
| 2xx, but prompt above the bound used, output above `max_tokens`, or cost above the reservation | the cost; gateway **halts** (`halt_on_anomaly`, default true) | spend (`price_table`), overrun visible in the ledger |
| Provider error, status in `unbilled_error_statuses` (default 400 401 403 404 413 422 429 500 529) **and** a well-formed provider error body | **nothing** | release |
| Provider error 401 or 403, or an error whose message says the account's spend limit is reached or its credit is too low (`You have reached your specified ...`, `credit balance is too low`), or the usage tier's monthly spend cap (HTTP 429 `rate_limit_error` with `error.details.error_code` exactly `enforced_spend_limit_reached`, `docs/research/api_costs.md` 2.3) | as the row above, **and the gateway halts** (`halt_on_account_error`, default true): every later request would fail the same way. The answer is passed on once as the provider sent it; its log line says `refusal = "provider_account_error"` | release (or spend, per the status) |

*The tier cap is recognised by its code, not by a sentence:* the documentation gives its status, its
error type and its code, but not its message, so the match does not depend on the message. The code
must be a string at `error.details.error_code` of a well-formed error envelope (`type` `error`, an
`error.type`) and equal `enforced_spend_limit_reached` exactly; `ramp_limit_exceeded` (a rate that
passes: retrying is right), any other code, the code in the message only, beside `details` or at the
top level are **not** account errors (`tests/gateway/test_account_errors.py` has the near misses). The two
sentences keep their patterns. Without the halt, a 429 is released as an unbilled error and neither
counts as a failure nor stops anything (the failure breaker counts 5xx and malformed answers only), so
the run would go on asking a provider that can no longer answer. If the provider ever moves the code,
a cap answer is passed on like any 429 until the person reading the status or the Console notices.
| Any other status (502, 503, 504, redirects, an error status with another body) | full reservation | spend (`assumed_worst_case`) |
| Connection reset or refused, timeout, cancellation, gateway stopped mid-flight | full reservation | spend (`assumed_worst_case`) |
| Stream: `message_stop` seen, usage from `message_start` + the `message_delta` events, **the last of which must carry `output_tokens` itself**, no error event | exact cost | as above |
| Stream: reset, closed early, no `message_stop`, malformed event, `error` event, client left, **or a final `message_delta` without `output_tokens` (absent, empty or null) or an output count that goes down between deltas** | full reservation; client receives an `error` event when the provider failed | spend (`assumed_worst_case`) |

*The final count is in the final event* (independent review finding I08). The usage of a stream is
cumulative: `message_start` carries a placeholder for the output (the tokens counted so far) and each
`message_delta` the count so far, so an earlier delta that has `output_tokens` is only a lower bound of
what was generated. When the last delta lacks it, pricing the stream from the earlier one books less than
the provider billed, so the outcome is uncertain and the whole reservation is booked, like any stream
whose usage cannot be trusted (`tests/gateway/test_halt_and_stream_rules.py`). The other fields are
merged across the deltas (later over earlier), so a field that an earlier delta reported and the last
one dropped (`server_tool_use`) still makes the response unmodelled.

Cache writes reported without the split by lifetime are priced at the 1-hour rate (the budget
package's default would be the cheaper 5-minute rate). A response model that is not the requested
one (an alias, or the same id with a dated suffix, is fine) is an unmodelled anomaly.

*The unbilled statuses are a decision, not a fact about this account.* They rest on the
provider's statement that failed requests are not billed (`docs/research/api_costs.md` 1.3); a 5xx
that arrives through an intermediary is treated as uncertain. `unbilled_error_statuses = []`
books every non-2xx answer in full, at the price of burning budget during a provider outage
(the circuit breaker, 8 failures in a row, halts the gateway first).

### 5.5 When the gateway halts

A halted gateway refuses every request (`halted`, final) until it is restarted, **including the
requests that are waiting for a concurrency slot when it halts**: each is checked again when it gets
its slot (step 6 of 5.3) and refused instead of being reserved and forwarded; only requests that
already hold a reservation run to their settlement. (Before 2026-12-08 only a request's first look
at the gateway's state counted, so a queue behind `max_concurrent` kept being admitted after a
halt, and the overshoot bound of 14.16 was not `max_concurrent` requests.)

**The rule is: after a halt (or the start of a stop) no new request reaches the provider.** The
state is therefore looked at once more at the two other places where a request waits before it is
sent (independent review finding I07): **after the free token count** (up to `count_timeout_s`, 30 s
by default; step 7 of 5.3), before anything is reserved, so nothing is written for it; and
**immediately before forwarding** (step 9), after the reservation, which can wait for the ledger lock
for up to `ledger_lock_timeout_s`: the reservation is then **released unspent** (a `release` entry, no
spend, counter `released_unsent`) and the request is refused `halted` or `shutting_down`. A request
that was already sent is not cut off: it runs to its settlement. `tests/gateway/test_halt_and_stream_rules.py`
holds the request at each of these places with a halt and with a stop, for plain and streamed requests.
It halts on:
a ledger that fails verification or cannot be written; a settlement the ledger could not record
(the reservation stays open and counts against the ceiling; the next start books it as spent);
the anomalies of 5.4; `max_consecutive_upstream_failures` provider failures in a row;
`max_uncertain_spend_usd` booked for requests whose billing could not be established (if set);
a provider that rejects the gateway's credentials or says the account's limit is reached, its credit is
gone or its tier's monthly spend cap is reached (5.4); and any
unexpected exception inside the gateway. `GET /_cb/status` and `status` show the reason; the
reason is also written to `<run dir>/halted.json` the moment it happens, so it survives the
process, and a start removes it (restarting is the person's decision to continue, section 13).

### 5.6 Why concurrent requests cannot pass the ceiling

`Ledger.reserve_under_ceiling` (a public method of the budget package; the rules are in
`budget/ceiling.py`, tested in `tests/budget/test_budget_ceiling.py`) runs inside the ledger's
own transaction: the exclusive file lock is held while it (a) re-reads and verifies the whole
ledger, (b) checks the authorization headroom, the available balance, `spent + reserved + this
reservation <= ceiling` for the *whole ledger* and, for the per-session cap, `spent + reserved`
of the trial's units plus this reservation, and (c) appends and fsyncs the entry. A process
killed at any step of this leaves either no entry or a whole one (the budget tests kill it before
the append, in the middle of the write, before and after the anchor). A spend only converts reserved money into spent money (or
releases it); a release only lowers `reserved`. So `spent + reserved` rises only through a
reservation that was checked, or through an overrun, which is an anomaly that halts the gateway.
The ceiling counts every experiment and every adjustment on the ledger, because it is aggregate.

### 5.7 Recovery after a crash

On start, after the single-instance lock is held (so every other session is dead), the head
anchor is made current first (a crash between the commit of an entry and the write of its anchor
leaves it behind; a gateway that cannot write it does not start, 5.3), then every open
reservation whose unit is `gw/<other session>/...` of this experiment is booked as spent at its
full amount (`assumed_worst_case`, note "a gateway session ended without settling this request").
Units that are not gateway units, and units of other experiments, are left alone. `recover`
does this on its own, `status` and `verify` report it. A gateway refuses to start when spend plus
reservations already reach the ceiling (recovery would not change that sum).

### 5.8 The per-session (per-trial) cost cap

`per_session_cap_usd` (optional; `status` and `verify` warn when it is missing) limits what one
**client session** may have spent plus have reserved. Without it one trial can use the whole
ceiling.

*Which session.* The gateway takes the body field `session_id` if there is one, else the header
`X-Session-ID` (a value that is not a short identifier, `[A-Za-z0-9._:/-]{1,128}`, counts as no
id). It maps the id to the trial's **session key**: the part before a `-cont-<n>` or a
`-summarization-<n>-<kind>` suffix, the shapes Terminus-2 derives from a trial's id (section 4), so
a trial's summarisation calls are charged to the trial. Requests with no id share one default
session, `(no-session)`, with the same cap; no client can choose that key (parentheses are not
valid in an id). The agent must be started with `--ak 'session_id_headers=["X-Session-ID"]'`
(section 7); otherwise the whole run is one session and the cap limits the whole run.

*How it is enforced.* The key is the last segment of every ledger unit
(`gw/<gateway session>/<n>/<model>/<key>`, a `/` in the key written `~`), so a trial's totals are
sums of the ledger's own units: they cannot drift from the money the ceiling counts, they
survive a restart, and a request booked as spent by recovery stays in its trial. The check is
rule 4 of `Ledger.reserve_under_ceiling`, made in the same critical section as the ceiling:
`spent + reserved` of the trial's units, plus this reservation, must be at most the cap (inclusive
to the last microdollar). A reservation is a request's **worst case**, so a trial is refused when
its spend so far plus the next request's worst case would pass the cap, not only when it has
already spent the cap: leave room for one reservation above a trial's expected cost (`estimate`
flags a plan that does not).

*The refusal.* HTTP 401, header `x-cascadebench-refusal: session_cap_exceeded`, and a message that
starts `cascadebench-gateway refused this request [session_cap_exceeded]:` and says "only this
trial is stopped". LiteLLM raises `AuthenticationError`, Harbor does not retry it, the trial ends
(`exception_type: AuthenticationError`, section 4), and nothing was sent to the provider. It is
final for the trial, not for the run: the gateway does not halt, other trials go on. When the cap
and the ceiling are both passed, the ceiling is reported (`ceiling_exhausted`), because the whole
run is then out of money. A trial's own concurrent requests that fit once another one settles get
`budget_busy` (429), not this refusal.

*What the runner does with it.* `session_cap_exceeded` means the trial hit **its own** cost cap:
an agent-caused budget overrun, to be scored as a failed trial and **not retried** (a retry would
spend again up to the same cap). `ceiling_exhausted`, `authorization_exhausted`,
`grant_exhausted` and a `halted` gateway mean stop the whole run. Where to read it:

* the trial's exception message (`[session_cap_exceeded]`);
* the request log: `refusal = "session_cap_exceeded"`, `client_session`, `session_key`;
* `<run dir>/sessions.json` (written at every such refusal, kept across restarts):
  `{"schema_version": 1, "experiment", "per_session_cap_usd", "gateway_session", "updated",
  "refused_for_cap": {"<session key>": {"refusals", "first_refused_at", "last_refused_at",
  "client_session", "gateway_session", "cap_usd", "spent_usd", "reserved_usd", "requested_usd"}}}`
  (the numbers are those of the *last* refusal);
* `status --json` (section 10.1): `sessions_refused_for_cap` and, per session, `refused_for_cap`,
  `cap_refusals`, `committed_usd`, `cap_remaining_usd`.

*Limits.* The cap is a guard against a runaway trial of a trusted Harbor, not against a hostile
holder of the token: a client that invents a new session id per request escapes it (the ceiling
still holds). A session id is whatever the client says: two trials given the same id share a cap.

### 5.9 Cancellation: who owns a request, and what is booked wherever it ends

A `task.cancel()` can reach the handler at any `await`. uvicorn does **not** cancel the handler of
a client that has gone (with `h11`, the installed HTTP implementation, it only flags the
disconnect, which the handler would learn of when it reads or sends), but it does when its
graceful-shutdown timeout runs out; other ASGI servers cancel on every disconnect; and a streaming
response that a server never iterates is a third way to lose a request. The design does not depend
on which server runs it. A request is owned by three things in turn:

| Owner | Owns the request | Cancellation reaches it | If it is cancelled |
| --- | --- | --- | --- |
| the **handler** (the task the server runs) | from the arrival until the reservation exists and its task is started | yes | the slot is given back; a reservation that was being written is released (nothing was sent) |
| the **request task** (`_run_admitted`) | from the reservation until the provider has answered or failed | only from `shutdown`, after the grace period, while it waits for the provider; the handler waits for it behind `asyncio.shield`, so a client cannot reach it | the whole reservation is booked as spent: the request may have reached the provider |
| the **settlement** (`_start_settlement`) | the booking: the ledger write, the request record, the log line, the counters, the halting rules | never (its own task; `shutdown` waits for it and does not cancel it) | -- |

There is **one settlement per request**: whoever else ends the request (a cancelled task, a
response nobody reads) joins the settlement that exists instead of booking again, so a request is
booked once and its log line says what the ledger says. What is booked, wherever the request
ends (each row is a test of `tests/gateway/test_cancellation.py`):

| The request ends while | Was it sent? | Booked |
| --- | --- | --- |
| it waits for a concurrency slot | no | nothing (no reservation exists) |
| it waits for a slot and the gateway halts or begins to stop meanwhile | no | nothing: it is refused (`halted` / `shutting_down`) when it gets its slot, not reserved or forwarded (5.5) |
| the provider counts its tokens (free) | no | nothing |
| its reservation is being written | no | the reservation is released: no spend |
| between the reservation and the start of its task (an exception) | no | the reservation is released: no spend |
| the provider has it and **the handler** is cancelled or the client leaves | maybe | what the answer reports, exactly, when it completes (a well-formed provider rejection: released) |
| the provider has it and **its task** is cancelled (the gateway stops) | maybe | the whole reservation, as spent (`assumed_worst_case`) |
| an unexpected exception inside the gateway | maybe | the whole reservation, as spent; the gateway halts |
| the answer is in hand and the settlement is pending (any cancellation, any number) | yes | what the answer reports, exactly, **once** |
| the booking at the worst case is pending (any cancellation) | maybe | the whole reservation, **once** |
| a stream: the handler is cancelled before it takes the response, the server is cancelled while it sends the head, or the body is dropped unread | yes | the whole reservation; the connection to the provider is closed; the slot comes back |
| a stream: the client leaves in the middle | yes | the whole reservation |

The rule behind it is the one of 5.4: a reservation is released without a spend only when it is
certain that nothing was sent (or the provider rejected the request in a well-formed way);
whenever the request may have reached the provider and the outcome is unknown, the whole worst
case is booked as spent. The concurrency slot comes back in every row.

*What this does not do.* It does not stop a request whose client has gone. uvicorn gives the
handler no signal, so a request that was waiting for a slot when its client left is reserved,
forwarded and booked when its turn comes (14.17). The ceiling and the per-trial cap count it.

*A zero on the ledger is not an empty queue.* While a queue of such requests drains, `reserved`
passes through zero between a settlement and the next reservation (a few milliseconds: the answer
has been booked, the request queued behind it has not reserved yet). A script that waits for the
first `reserved == 0` can read that instant and a moment later two reservations again. Wait for the
gateway to be quiet instead: `GET /_cb/status` `in_flight` and `counters` unchanged, and the ledger
head unchanged, for a second (`settle_down` in `tests/gateway/test_concurrency.py`).

*Tested.* `tests/gateway/test_cancellation.py` drives the ASGI application in process, holds the
request at one await point on an event it controls (a provider that answers when told, a ledger
thread that is busy or blocked inside the reservation or the settlement), cancels the handler, the
task or both there, and checks the ledger (verifies, no reservation left, the booked spend, the
entries), the request log, the semaphore and that the next request is served. On the sources as they
were before the cancellation review 10 of its 29 tests fail (the rows with a stream, a pending
settlement, the hand-over, and a halt that reaches a queued request; 16.1) and 19 pass (they pin
protections that were already sound). The same promise through a real server and sockets is
`test_concurrency.py::test_the_semaphore_does_not_lose_requests_under_cancellation`.

## 6. Configuration reference

One `[gateway]` table, strict (unknown keys are errors), relative paths resolved against the
file. `src/cascadebench/gateway/examples/gateway.example.toml` is annotated; a test keeps it valid.
Money has no default.

| Key | Default | Meaning |
| --- | --- | --- |
| `experiment` | required | ledger experiment; the owner must have recorded its authorization |
| `ledger` | required | ledger file (local ext4) |
| `ceiling_usd` | required | the gateway's own absolute ceiling over the whole ledger |
| `per_request_cap_usd` | required | largest worst case of one request (at most the ceiling) |
| `per_session_cap_usd` | none | most one trial (client session) may have spent plus reserved (at most the ceiling); section 5.8 |
| `models` | required | allow-list; each must be priced |
| `api_key_file` / `api_key_env` | exactly one | where the key is read (file must be mode 0600) |
| `upstream_base_url` | `https://api.anthropic.com` | https, or http for a loopback fake |
| `host`, `port` | `127.0.0.1`, `0` | loopback only (anything else is a configuration error) |
| `pricing_path` | `configs/pricing.toml` | price table |
| `max_price_age_days`, `allow_stale_prices` | `30`, `false` | stale table refuses every request unless allowed |
| `max_output_tokens` | `16384` | `max_tokens` above this is refused |
| `max_request_bytes` | 16 MiB | body size limit |
| `count_tokens` | `auto` | `auto` or `off` (always the byte bound) |
| `count_margin_factor`, `count_margin_tokens` | `1.10`, `512` | inflation of the provider count |
| `fallback_overhead_tokens` | `8192` | fixed overhead of the byte bound |
| `image_allowance_tokens` | `4784` | what the byte bound adds for each inline image (only if `image` is in `allowed_content_types`); **at least 4,784**, the most one image can cost: a lower value is a `ConfigError` (5.2) |
| `worst_case_multiplier` | `1.10` | factor on every reservation; **at least 1.1** (the price multiplier of US-only inference, which no request can rule out): a lower value is a `ConfigError` (5.2) |
| `max_concurrent` | `8` | requests that hold a slot: from the token count (before the reservation) to the settlement; the others wait |
| `max_requests_per_minute`, `max_requests_total` | `120`, none | rate cap (transient refusal), total cap (final) |
| `unbilled_error_statuses` | see 5.4 | provider errors booked as zero |
| `allowed_betas` | effort, interleaved thinking, thinking display | other `anthropic-beta` values are refused |
| `allowed_anthropic_versions` | `["2023-06-01"]` | the `anthropic-version` values that are forwarded (the one LiteLLM sends); any other is refused as `unsupported_version`, and a request without the header is sent as 2023-06-01, which then must be listed (5.1) |
| `allowed_content_types` | `text`, `tool_use`, `tool_result`, `thinking`, `redacted_thinking` | content block types a request may carry; `image` and `document` can be added (inline base64 images and plain-text documents only), section 5.1 |
| `max_consecutive_upstream_failures` | `8` | circuit breaker (consecutive failures only; the example sets 3) |
| `max_uncertain_spend_usd` | none | bound on what may be booked as spent for requests whose billing could not be established (a reset, a timeout, a 502/503/504, malformed usage) since the start; the gateway halts when it is passed. Counts failures that alternate with successes, which the breaker does not (14.13) |
| `halt_on_anomaly` | `true` | halt on the anomalies of 5.4 |
| `halt_on_account_error` | `true` | halt when the provider rejects the gateway's credentials (401, 403), says the account's spend limit is reached or its credit is too low, or reports its tier's monthly spend cap (`enforced_spend_limit_reached`) (5.4); `false` passes such answers on without halting |
| `connect_timeout_s`, `request_timeout_s`, `count_timeout_s` | `10`, `1200`, `30` | upstream timeouts |
| `shutdown_grace_s` | `30` | time to settle in-flight requests on SIGTERM |
| `log_path`, `log_content_hashes` | `<run dir>/requests.jsonl`, `false` | request log; opt-in hashes (never content) |
| `state_dir`, `token_file` | `<ledger dir>/gateway/<experiment>/` | status file, token, request log, `halted.json`, `sessions.json` (the instance lock is not here: it is `<ledger>.gateway-<experiment>.lock` next to the ledger; give each experiment its own directory, the records in it are per gateway) |
| `ledger_lock_timeout_s` | `60` | wait for the ledger lock |

### The request log

One JSON line per request: `ts`, `request_id` (the same id is the ledger `source_ref`), `session`,
`client_session`, `session_key` (the trial the request is charged to, 5.8), `endpoint`, `model`, `stream`, `outcome` (`ok`, `refused`, `unbilled_error`,
`uncertain`, `anomaly`), `status`, `refusal`, `reason`, `reserved_usd`, `actual_usd`,
`booked_usd`, `billing` (`exact`, `assumed_worst_case`, `none`), `tokens`
(`input`, `cache_read`, `cache_write_5m`, `cache_write_1h`, `output`), `input_bound_tokens`,
`input_bound_source`, `max_tokens`, `upstream_status`, `latency_ms`, `ledger_unit`, `ledger_seq`,
and with `log_content_hashes` the SHA-256 of the forwarded body and of the answer. Never keys,
never prompt or response text. Unknown fields are dropped, secrets are scrubbed from every line.
`refusal` is the refusal code; on the line of a request whose answer made the gateway halt (or
that got the same answer while in flight) for an account error (a provider 401 or 403, the spend
limit, an empty credit balance, the tier's monthly spend cap) it is `provider_account_error`, although that answer was passed on as the provider sent it: the client
cannot tell it from the agent's own failure, the log can. Only a client that holds the token gets
a line for a path the gateway does not serve; anyone else gets the same 404 and a counter
(`unauthenticated`), so a stranger cannot grow the log.

## 7. Running a pilot through the gateway

Nothing here has been done with a real key. Every step marked **owner** is a person's decision.

1. **Owner:** create the dedicated Console workspace, key and spend limit (section 12). Put the
   key in a file outside the repository: `mkdir -p ~/.config/cascadebench && install -m 600
   /dev/null ~/.config/cascadebench/pilot-anthropic.key`, then paste it in an editor. Never on a command line, never in `.env.experiment`.
2. **Owner:** record the grant and the authorization on the ledger, only on explicit
   instruction (`budget.record_authorization(ledger, experiment="pilot-1", limit=Decimal("17"), ...)`).
3. Write `configs/gateway/pilot-1.toml` from the example. `ceiling_usd = "17"`, and a
   `per_session_cap_usd` above (expected trial cost + the largest reservation of one request).
4. `python -m cascadebench.gateway verify --config configs/gateway/pilot-1.toml` must print `READY`.
5. `python -m cascadebench.gateway estimate --plan <plan>.toml --ledger <ledger>` (section 9)
   must say `OK`, or the owner must accept `AT_RISK` knowingly.
6. In its own terminal (or a `tmux` session that outlives the runner):
   `python -m cascadebench.gateway serve --config configs/gateway/pilot-1.toml`. It prints the
   URL and the **path** of the token file; a new token is written on every start, so a Harbor
   started earlier must be restarted.
7. Harbor sees only the URL and the token. The token goes into Harbor's environment under a
   name of your choice (here `CB_GATEWAY_TOKEN`), by the launcher, from the token file:

   ```bash
   harbor run -p <task> -a terminus-2 -m anthropic/claude-opus-5-5 \
     --base-url http://127.0.0.1:<port> --api-key-name CB_GATEWAY_TOKEN \
     --ak record_terminal_session=false --ak enable_summarize=false --ak max_turns=<N> \
     --ak 'llm_call_kwargs={"max_tokens": 4096}' --ak 'session_id_headers=["X-Session-ID"]' \
     -n 1 -k 1 -o <jobs> --job-name <prefix>-<name> -y --quiet
   ```

   `session_id_headers` is what makes the cap per trial instead of per run (section 5.8).
   Run `--dry-run` first: the auth table must show `--api-key-name CB_GATEWAY_TOKEN - selected`,
   `--base-url - selected`, and every ambient row "not set" (recorded in section 11.3).
   `enable_summarize=false` is a design choice: summarisation adds three model calls when the
   context is nearly full. `max_tokens` is mandatory (section 4).
8. While it runs: `python -m cascadebench.gateway status --config ... --json` (section 10.1):
   `ready` false, `halted` true, or a budget code in **`log.refusals_this_session`** (`ceiling_exhausted`,
   `authorization_exhausted`, `grant_exhausted`, `provider_account_error`) means stop the run
   (`log.refusals` is cumulative over every session of the experiment, so after a restart it still
   holds the old session's counts and must not drive a stop rule);
   `sessions_refused_for_cap` lists the trials that hit their own cap, which are scored as failed and
   are not a reason to stop (section 15).
9. **The first paid request is a supervised smoke test**, not the pilot: one trial, a
   `ceiling_usd` and an authorization of 2 USD (record the pilot's authorization only afterwards).
   Check in the request log that `input_bound_source` is `count_tokens` (the real count endpoint
   accepted the request), that `outcome` is `ok` (no anomaly: the real usage object, model name
   and prompt count agree with the assumptions of sections 5.2 and 5.4), and that the booked
   amount matches the Console to the cent after four to twenty-four hours. Everything the
   gateway verified here, it verified against a fake (section 14.1).
10. Afterwards: `SIGTERM` the gateway (it settles in-flight requests, up to `shutdown_grace_s`, prints
   `gateway: stopped` and exits 0; section 10.2), wait four to twenty-four hours, compare the ledger with
   the Console cost page (`docs/research/api_costs.md` 4.5) and record the difference with
   `cb budget reconcile` (the budget owner; it books through `Ledger.reconcile_total`;
   `docs/CLI.md` section 5).

### 7.1 First contact: what the provider decides when the spec does not (documented, not built)

Everything above was verified against a fake provider. Four properties of the Claude 5.5 models are
known only from the API reference (read on 2026-12-08), change what a trial sends, costs and measures,
and are visible nowhere in the code. Nothing here is enforced by the gateway or the runner; the canary
(`docs/PILOT_RUNBOOK.md` 3.6) must **record** each one, and the preregistration must state the settings
that were in force.

1. **Adaptive thinking is on by default** with the Claude 5.5 models: a request that never mentions
   `thinking` may still think. The thinking tokens are billed as output tokens and **count against
   `max_tokens`**, so a trial can end with `stop_reason: "max_tokens"` and little or no visible answer
   at a limit that looked ample. The money stays bounded (the gateway reserves the full `max_tokens`
   as output, section 5.2); the *result* does not: size `max_tokens` from what the canary shows each
   model really uses, and record the stop reasons. A fixed thinking budget cannot be asked for:
   `max_thinking_tokens` (`budget_tokens`) is refused by the route rule because the 5.5 models reject it
   (`docs/RUNNER.md` 7.5).
2. **The default effort differs by model**: Haiku 5.5 medium, Sonnet 5.5 high, Opus 5.5 medium. A
   comparison of models that run on their own defaults is confounded with effort. The condition's
   `effort` (sent as `reasoning_effort`; section 4 shows the request it becomes) makes it one chosen
   value; leaving it out is a choice too, and either way the preregistration states the effort of every
   condition. The gateway template leaves it out, deliberately: it is the owner's decision.
3. **The `usage` object may carry fields nobody has seen.** Any key outside the documented ones makes
   the response unmodelled: the request is booked at its **full reservation** and the gateway **halts**
   on the first one (section 5.4, rule G2; `halt_on_anomaly` stays true). Thinking and effort are the
   likeliest sources of a new field. The canary exists to meet the first one at a cost of cents, and
   the remedy is a reviewed code change (add the key to `KNOWN_USAGE_KEYS` once the provider's
   documentation and the Console say what it costs), never a switch.
4. **Record, in the canary report:** the `thinking` blocks that appear (and the share of
   `usage.output_tokens` that is not visible text), every `stop_reason` seen, the effort in force for each
   model, the exact keys of `usage` as the provider sent them, and the settings the spec leaves to the
   provider (temperature `provider-default`; effort; `max_tokens`; `max_turns`; summarisation).

What is **not** built: the gateway adds no `thinking` or `effort` field to a request, caps thinking
separately, or reads these facts from a response to change its own behaviour; and no preflight rule checks
the preregistration for them. Each would be written from the canary's real answers, not from this
section.

## 8. The ledger: units, entries, recovery, speed

One request = one unit `gw/<gateway session>/<n>/<model>/<trial>` of the configured experiment
(gateway session = 8 hex digits, new at every start; trial = the client session key, 5.8). Entries per request: a **reservation**; then either **spend +
release** (exact cost below the reservation), **spend** alone (the full reservation, or a cost at
or above it), or **release** alone (provider rejection). `source_ref` is the request id, which is
also the request-log id, so each ledger spend can be matched to its log line. The request log
adds the trial (`client_session`) that the ledger lacks.

**Speed.** Every ledger call replays and verifies the whole file. Measured here
(`tests/gateway/tools/bench_ledger.py`): 48 ms per call at 1,500 entries, 202 ms at 6,000, 561 ms at
15,000 (about 37 microseconds per entry). A request makes two calls (reserve, settle); three
entries per request means 2,000 requests is about 6,000 entries. A 17 USD pilot at a few cents
per request stays in the hundreds of milliseconds; it would not at tens of thousands of
requests. Incremental replay in the budget package would remove the limit (not done: not in this
package's scope).

## 9. Pilot cost tooling: `estimate`

`python -m cascadebench.gateway estimate --plan plan.toml [--ledger L] [--results-dir RUN]
[--gateway-log requests.jsonl] [--json]`; exit 0 only for `OK`.

A plan lists conditions (model, reasoning setting, trials, `max_tokens`) with per-trial costs
either from **stated agent-loop shapes** (`typical` and `pessimistic`, the model of
`docs/research/api_costs.md` section 6, labelled `ASSUMPTION (not measured)`) or from
**measured trial costs** (`--results-dir` reads `results.jsonl` of a runner run directory; trials
without a recorded cost are not read as zero) and the largest reservation seen in a gateway log
(`--gateway-log`). Totals come from the budget package (`estimate_from_assumptions`,
`estimate_from_pilot`, `estimate_plan`); the reservation per request is the gateway's own
formula on the largest prompt of the condition. `retry_fraction` and `max_retry_fraction` are the
expected and the pessimistic share of trials that the bounded retry policy runs again. The plan may
state the margins of the gateway that will run it (`count_margin_factor`, `count_margin_tokens`,
`worst_case_multiplier`); it follows the gateway's own rules, so `worst_case_multiplier` below 1.1,
`count_margin_factor` below 1 and a negative `count_margin_tokens` are refused (5.2), and when a plan
is read for an experiment (`cb budget estimate`, `cb run --dry-run`, the preflight of a real run) the
larger of the plan's and the gateway configuration's value of each is used, so that the estimate
never reserves less than the gateway will.

Verdict (`OK`, `AT_RISK`, `NOT_FEASIBLE`) and flags, each naming the failed condition:
`EXPECTED_COST_ABOVE_CEILING`, `RESERVATION_ABOVE_REMAINING`, `REQUEST_OVER_CAP`,
`CONCURRENCY_TOO_HIGH` (**worst-case reservation x concurrency does not fit inside the remaining
ceiling**; the report gives the largest safe concurrency), `TAIL_STARVATION` (after the expected
spend, the remainder cannot hold the reservations of the requests in flight, so the last trials
stall), `UPPER_COST_ABOVE_CEILING`. With a per-session cap (`[plan] per_session_cap_usd` or
`--session-cap`), per condition: `TRIAL_CAP_BELOW_RESERVATION` (the cap cannot hold one request's
worst case: **NOT_FEASIBLE**), `TRIAL_CAP_BELOW_EXPECTED` (the expected cost of a trial passes the
cap: **NOT_FEASIBLE**), `TRIAL_CAP_TOO_TIGHT` (expected cost plus one reservation passes it, so
the last requests of a typical trial may be refused: AT_RISK) and `TRIAL_CAP_BELOW_UPPER` (the
pessimistic cost of a trial passes it: AT_RISK). The gateway keeps the ceiling in all cases; the
verdict says whether the plan can *finish*.

The shipped example (`examples/plan.example.toml`, **assumptions, not measurements**) gives:

```
  condition               model                  trials    expected       upper   reservation/request
  sonnet-high             claude-sonnet-5-5          24     6.19824     46.6128             0.9344808
  opus-medium             claude-opus-5-5            12     6.19824     46.6128             1.8689616
  expected total, with 0.10 re-runs : 13.636128 USD
  upper total, with 0.30 re-runs    : 121.19328 USD
  in flight at concurrency 4        : 7.4758464 USD (largest safe concurrency: 9)
  per-session (per-trial) cost cap  : 4 USD
  VERDICT: AT_RISK: ... FLAG TAIL_STARVATION ... FLAG UPPER_COST_ABOVE_CEILING ...
```

The reservation is large because the pessimistic shape reaches a 180,000-token prompt; the
gateway reserves per request from the real prompt, so early requests reserve far less.

## 10. Command-line reference

`python -m cascadebench.gateway <command> --config FILE [--ledger L] [--experiment E]`

| Command | Reads the key | Writes the ledger | Network | Purpose |
| --- | --- | --- | --- | --- |
| `verify [--json]` | yes (and drops it) | no | none | preflight: config, key readable, prices fresh, ledger verifies, authorization, ceiling room, run directory writable; exit 1 means NOT READY |
| `serve [--port P] [--token-file F]` | yes | reservations, settlements, recovery | provider (when requests arrive) | the gateway; blocks until SIGINT or SIGTERM, then stops gracefully and exits 0 (10.2); exit code 2 if it refuses to start |
| `status [--json]` | no | no | none | the machine-readable status (10.1): readiness with reasons, halt, budget, open reservations, per-session totals and cap refusals, request-log summary; exit 1 only if the configuration or the ledger cannot be read (the JSON is still printed) |
| `recover` | no | books dead-session reservations | none | explicit recovery (refused while a gateway runs) |
| `estimate --plan P [--session-cap USD] [...]` | no | no | none | section 9 |

`cb gateway ...` should delegate to the same functions (section 15). No command prints a key or
a token; `serve` prints the token file's path.

An option that names something (`--config`, `--ledger`, `--experiment`, `--token-file`, `--plan`,
`--pricing`, `--results-dir`, `--gateway-log`, `--session-cap`) given an **empty or blank value is
a usage error**: one line on standard error (`gateway: --experiment is empty; give it a value or
leave it out`), exit status 2, nothing read or written. It used to be taken for "option not given",
so `--experiment "$EXPERIMENT"` with the variable unset silently used the configuration's
experiment. The pass-through functions test `is not None`, not truthiness (`--port 0` is a value).
(`tests/gateway/test_cli.py`)

### 10.1 The status document (`status --json`, schema version 1)

Python: `cascadebench.gateway.status.collect_status(config)`. It reads the verified ledger, the
request log, `halted.json`, `sessions.json` and the instance lock; it writes nothing and never
reads the key or the token. Amounts are decimal strings in USD. The live gateway's own
`GET /_cb/status` (token required) is a different, smaller document for operators: it adds
`limits` (what this process enforces, the same table as below), `ledger_anchor` (`{"ok": true}`, or
`ok: false` with `error`, `since`, `head_seq` and the `refusal` code `ledger_anchor_unwritable` while
the head anchor cannot be written, 5.3) and `halted` / `closing`.

**The attestation** (`PackageGatewayClient.attest`, which the runner calls before every batch with
`gateway` conditions) reads this document, so everything it reports and decides on is the running
gateway's own: `per_session_cap_usd`, `ceiling_usd`, `halt_on_account_error` and
`max_uncertain_spend_usd` come from `limits.enforced`, never from the configuration file. A file
that no longer agrees with the running gateway is "not ready" and the attestation refuses with the
reason ("the running gateway enforces per_session_cap_usd = 2 but the configuration file says 1 ...";
restart the gateway or restore the file). `GatewayReport.status["limits_source"]` records where the
values came from.

| Key | Meaning |
| --- | --- |
| `schema_version` | `1`; changes only when a key is removed or changes meaning |
| `generated_at` | UTC time of this reading |
| `experiment` | the ledger experiment |
| `ready` | **true only if** a gateway of this experiment is running, not halted, the ledger verifies, the experiment is authorized with headroom, money is left under the ceiling and the price table is fresh |
| `not_ready_reasons` | list of strings, empty when `ready` |
| `warnings` | list of strings that do not make it not ready (open reservations of an ended session, no `per_session_cap_usd`) |
| `running`, `gateway` | whether a process holds the instance lock; its `gateway.json` (`pid`, `session`, `host`, `port`, `started`, `token_file`, `limits`) |
| `halted`, `halt_reason`, `halted_at` | the gateway halted (from `halted.json`: true also after the process has ended; a start clears it) and why |
| `ceiling_usd`, `spent_usd`, `reserved_usd` | the ceiling **the running gateway enforces** (see `limits`) and what the ledger holds as spent and reserved (`null` when the ledger cannot be verified) |
| `limits` | `source` (`running gateway`, or `configuration file` when no gateway runs or one recorded nothing), `enforced` (the shown values: `ceiling_usd`, `per_request_cap_usd`, `per_session_cap_usd`, `max_uncertain_spend_usd`, `worst_case_multiplier`, `halt_on_account_error`) and `configuration_file` (what the file says now). A running gateway reads its configuration **once**, when it starts, and records what it enforces in `gateway.json`; the file can be edited later and nothing changes until a restart. So the document reports the running gateway's values, and when they differ from the file the gateway is **not ready**, with one reason per limit (`the running gateway enforces per_session_cap_usd = 2 but the configuration file says 1 ...`); a running gateway that recorded no limits is not ready either. Independent review finding I04: the cap used to be taken from the file, so an edited file was attested as live |
| `available_usd` (also `available_under_ceiling_usd`) | `ceiling - spent - reserved`; negative after an overrun |
| `authorization_usd`, `experiment_spent_usd`, `experiment_reserved_usd`, `experiment_headroom_usd` | the experiment's authorization and its own figures |
| `open_reservations` | every open reservation of the experiment: `unit`, `amount_usd`, `kind` (`gateway` or `other`), `model`, `session_key` |
| `open_gateway_reservations` | the same for `gw/` units, `{unit: amount_usd}` |
| `per_session_cap_usd` | the cap **the running gateway enforces** (`limits`), or `null` |
| `sessions` | per session key: `spent_usd`, `reserved_usd`, `committed_usd`, `cap_usd`, `cap_remaining_usd`, `requests`, `refused_for_cap`, `cap_refusals`, `first_cap_refusal_at`, `last_cap_refusal_at` |
| `sessions_refused_for_cap` | the session keys that were stopped by their own cap (from `sessions.json`) |
| `last_request_at` | UTC time of the last line of the request log |
| `ledger` | `ok`, `busy` (another process held the ledger lock for longer than the status was willing to wait, 10 s: reported, not waited for), `entries`, `head_seq`, `anchor_lag` (entries that the head anchor does not cover: 0 for a healthy ledger, more after a failed anchor write, 5.3; also a warning), `problems` |
| `prices_as_of` | date of the price table |
| `log` | the request-log summary. **Cumulative over every gateway session of the experiment** (the request log is appended across restarts): `lines`, `outcomes`, `refusals`, `booked_usd`, `last_request_at`. **For one session only**: `session` (the running gateway's session; with no gateway running, the session of the last line of the log; `null` for an empty log), `lines_this_session`, `outcomes_this_session`, `refusals_this_session`, `booked_usd_this_session`. A session that has not logged anything yet has empty counts and `0`. The `*_this_session` fields were added with the schema version unchanged (1): no key was removed or changed meaning |

What the runner should do with it: do not start a batch unless `ready`; stop the run when `halted`
or when **`log.refusals_this_session`** has `ceiling_exhausted`, `authorization_exhausted`,
`grant_exhausted` or `provider_account_error`; score the trials named in `sessions_refused_for_cap`
as failed, without a retry (5.8). Do **not** drive that rule from `log.refusals`: after a restart it
still holds the refusals of the sessions that are over (the log is appended, never reset), so a stop
rule on it fires on old counts the moment the gateway is started again. (Compare two readings only if
you need a rate.) To attribute log lines to a trial use `session_key`, not `client_session`: a trial's
summarisation calls carry other `client_session` values (`<id>-summarization-...`).

### 10.2 Stopping `serve`: signals, exit status, what is left

`serve` stops **gracefully** on SIGTERM and on SIGINT (Ctrl-C):

1. uvicorn stops accepting connections and lets the requests in flight finish (up to
   `shutdown_grace_s`, plus a few seconds of uvicorn's own); the application's shutdown then settles
   every request that did finish at its real cost and **books every request that did not at its worst
   case** (`assumed_worst_case`, never released; 5.4). This is exactly what a stop did before.
2. The socket is closed, the single-instance lock released and `gateway.json` removed.
3. `gateway: SIGTERM received; the requests in flight were settled or booked at their worst case` and
   `gateway: stopped` are printed, and the exit status is **0**.

Why 0, not 143: the process ended because it was told to, after doing everything a stop must do. uvicorn
used to re-raise the signal after its shutdown with the default handler restored, which killed the
process on the spot (143, no `gateway: stopped`, `gateway.json` left behind, the `finally` that releases
the socket and unlinks the status file never ran); SIGINT ended in a `KeyboardInterrupt` traceback.
`gateway.server.StopSignals` takes the signals for the length of `serve`, so the re-raised signal is
absorbed and `serve` returns normally. A signal that arrives before the first request (during the start,
or between the banner and the server answering) is not lost: the start finishes, the gateway serves
nothing and stops the same way. A *second* signal during the start abandons it (`gateway: start
abandoned`, exit 1; nothing was served and everything is released); a second SIGINT while stopping is
uvicorn's "force" and still leaves the settlement to the application's shutdown.

Exit status of `serve`: **0** a graceful stop; **2** refused to start (5.7); **1** the start was
abandoned by a second signal. **SIGKILL, a crash, the OOM killer, a power cut are not stops**: nothing
runs, `gateway.json` stays (a stale file: `status` ignores it, because the kernel dropped the lock and the
pid is dead; the next start rewrites it), and the reservations of the requests in flight stay open until
`recover` or the next start books them as spent in full (5.7). `tests/gateway/test_graceful_stop.py`
runs a real `serve` subprocess for each of these, with the fake provider.

## 11. Evidence

### 11.1 Tests

After the cancellation review (2026-12-08, 16.1): `pytest tests/gateway tests/budget
tests/review/test_review_gateway_*.py -q -n 6 -m "not docker"` (about 41 seconds): **1,269 passed**;
`pytest tests/gateway -m docker -q`: **2 passed in 39.6 seconds** (the shared Docker engine also ran
other agents' containers; none of this run was left); the flaky test of 5.9, 30 rounds x 8
parallel processes (240 runs): **0 failures after, 5 before**; `test_cancellation.py`, 5 rounds x 8
(40 runs of its 29 tests): **0 failures**; `ruff check` and `ruff format --check` clean. The count
went from 1,146 to 1,269 tests: 29 cancellation, 14 command-line, 80 mutation-anchor.

After the review of section 16: `pytest tests/gateway tests/budget tests/review/test_review_gateway_*.py
-q -n 8 -m "not docker"` (about 35 seconds): **1,051 passed**; `pytest tests/gateway -m docker -q`
(about 35 seconds, serial): **2 passed in 37 seconds (job prefix `gwrev-`; no container, network or image left)**; the whole non-docker suite: **4,363 passed, 22 failed, 14 xfailed in 143 seconds without `tests/generate`, whose run hung on a named-pipe test of another owner's unfinished verifier; the 22 failures are in other owners' unfinished work (validation gate T04c, `tests/review/test_review_env_gates.py`) plus one hardware kill test that passes alone, none in the gateway, budget or runner packages**. Before the
review the gateway suite alone was 258 tests (about 75 seconds serially). `ruff check` and `ruff format
--check` are clean on the files of the review. The tests run against a hand-written fake provider (`mock_upstream.py`) that can reply with chosen usage and
latency, answer with errors, reset the connection (RST), cut a response or a stream, never
answer, and send malformed usage; it records every request.

| File | What it proves |
| --- | --- |
| `test_reservation.py` | the gateway's use of the budget primitive (`Ledger.reserve_under_ceiling`; its own tests are `tests/budget/test_budget_ceiling.py`): ceiling inclusive to the last microdollar, whole-ledger scope, classification transient vs final, nothing written on refusal, threads cannot pass it |
| `test_session_cap.py` | the per-trial cap (5.8): inclusive boundary, trial isolation, Terminus-2's derived ids, the default session, ceiling-before-cap, contention vs refusal, dead-session booking, concurrency, the `sessions.json` record and its survival of a restart, configuration |
| `test_status.py` | the status document (10.1): readiness and every reason, halt persisted across the process, open reservations, per-session rows, a corrupt ledger, no writes, no secrets, and that this document lists every key |
| `test_estimate_session_cap.py`, `test_hardening.py` | the cap flags of `estimate`; the unit tests of the fixes G1 to G3, G6, G7, G12 and G13 (session keys, content blocks, `output_config`, unknown usage fields, a null cache split, the lock path and the wait for it, the removed knob, the phantom-spend bound) |
| `test_fail_closed.py` | vanished, deleted, garbage-appended, amount-edited, truncated, reordered, anchor-less and binary ledgers; read-only ledger; revoked / exhausted / missing authorization; the ceiling exactly at the boundary (admitted) and one ten-millionth of a dollar short (refused); per-request cap; 25 request shapes the gateway cannot price; malformed bodies; unlisted betas; unserved endpoints; wrong, missing and truncated tokens; rate cap; total cap; stale price table (at start and per request, and the opt-out); startup refusals. Every refusal asserts the provider saw **no billable request** and the ledger is unchanged |
| `test_concurrency.py` | 240 concurrent connections against a ceiling for about five: admitted == provider-seen == reservations == spends, `spent + reserved <= ceiling` at every instant a reader sampled, 401 vs 429 classes; 200 concurrent requests all admitted when the ceiling allows; clients that vanish (twelve, two slots, a real server) leave no reservation and no lost slot (it waits for the gateway to be quiet, not for the first zero: 5.9) |
| `test_cancellation.py` | 29 tests, no timing: the handler, the request task or both cancelled at every await point (waiting for a slot, with a halt or a stop arriving meanwhile, counting tokens, the reservation being written or queued, between the reservation and its task, at the provider, the settlement pending or queued in the ledger thread, the worst case being booked, a stop during a settlement) and a stream that is never read, whose server is cancelled sending its head, or whose client leaves in the middle: what is booked is the usage, the whole reservation or nothing exactly as the table of 5.9 says, once; no reservation left, the ledger verifies, the slot comes back, the next request is served |
| `test_mutation_anchors.py` | 80 cases, 0.1 second: every breakage of the mutation review still finds exactly one place in the source it breaks (a reworded or moved line would otherwise show up as `SKIPPED` at the end of a 20-minute run), and the names are distinct |
| `test_uncertain_billing.py` | reset, timeout, half a response, 12 kinds of malformed usage, every unmodelled attribute, anomalies (prompt above the bound, cost above the reservation), 8 provider rejections passed through at zero cost with headers filtered, 502/503/504 and non-provider bodies booked in full, the knob, the breaker, a client that gives up, streams (complete, reset, closed, clean cut, no stop, malformed, error event), the input bound (margin, 6 failure modes, byte cap, off, pause after 3 failures), cache lifetimes, the answering model |
| `test_recovery.py` | dead sessions booked as spent (never released), other units untouched, idempotent, single-instance lock, graceful stop settles, a request in flight at shutdown booked in full, **a real SIGKILL of a `serve` subprocess with a request in flight**, then recovery by the next one; the key is not in the process's command line or output |
| `test_no_secret_leaks.py` | after success, every refusal, hostile provider echoes (error body, header, model text, stream) and failures, the key is in no response and in no file but its own, the token in no file but its own; `repr`/`str`/`format` of every object; `Secret` cannot be pickled, copied or compared to text; key and token files are checked |
| `test_properties.py` | Hypothesis: worst case >= exact cost for every model and prompt split (400 examples); monotonic; a state machine over reserve, settle (exact, uncertain, unbilled), crash-and-recover (40 sequences x 30 steps) with the invariants `spent + reserved <= ceiling`, ledger == model, refusals classified exactly |
| `test_client_compat.py` | the real Harbor `LiteLLM` wrapper and `litellm.acompletion` against the gateway: the exact body, effort/thinking, `session_id`, the 128,000 `max_tokens` refusal, six kinds of final refusal raise `AuthenticationError` with **one** gateway request and no wait, the rate cap raises `RateLimitError`, provider 529 raises `InternalServerError`, streaming is settled exactly |
| `test_config_and_request.py`, `test_estimate.py`, `test_cli.py`, `test_examples.py` | configuration, request analysis, bounds (Haiku tier), the estimator and its flags, the commands (an empty `--experiment`, `--ledger`, ... is a usage error, exit 2, one line, also through `cb gateway`), the shipped examples |
| `test_account_errors.py` | the provider says the account can spend no more (5.4): the tier's monthly cap by its documented code (any message, any of four statuses, a streamed request, `halt_on_account_error = false`), the two sentences unchanged, 35 near-miss bodies that must **not** halt (`ramp_limit_exceeded`, the code in the wrong place or with another case, `details` of the wrong type, not an error envelope); the halt survives the process; nothing is booked |
| `test_graceful_stop.py` | `serve` as a real subprocess with the fake provider (10.2): SIGTERM and SIGINT give exit 0, `gateway: stopped`, no `gateway.json`, a free lock, a verifying ledger; a signal sent the moment the banner is printed is neither lost nor fatal (three rounds each); a second signal changes nothing; a request finishing within the grace period is settled at its real cost, one still in flight after it is booked at its worst case; a SIGKILL is still recovered by `recover` and by the next start; the signal guard itself |
| `test_status_session_counters.py` | `log.refusals` is cumulative and `log.refusals_this_session` counts the running session only (10.1): across a real restart, with a torn last line, without a running gateway, the old keys and `schema_version` unchanged |

After the independent review of the spend controls (2026-12-08, 16.2), these files were added (run
against the fake provider and temporary ledgers only, nothing contacts a provider):

| File | What it proves |
| --- | --- |
| `test_reservation_floor.py` | the floor of 1.1 (5.2): refused by the loader (TOML, mapping, constructor, `with_overrides`), by the plan of `estimate` and by `worst_case_cost`, accepted from 1.1 up; the floor is the number of `pricing.toml` and every `[[unmodelled]]` charge is covered by it or refused by name; end to end, a response billed at the US-only price fits exactly under the ceiling (refused at 1.0999 x the list-price worst case, admitted and answered at 1.1 x, the ledger ending at 17) |
| `test_anchor_fault.py`, `tests/budget/test_budget_anchor_fault.py` | the head anchor (5.3): an append whose anchor write fails still succeeds and is remembered; `sync_anchor` repairs a lag, appends nothing, and never creates a missing anchor or blesses a cut-back ledger; the gateway refuses with `ledger_anchor_unwritable` (nothing written once the fault is known, the reservation of the first failing request released unspent), settles a request that was already sent, resumes by itself, does not start when it cannot write the anchor and repairs a lag when it starts; the status says so |
| `test_halt_and_stream_rules.py` | a halt or a stop reaches a request waiting for its token count and one whose reservation is being written (the reservation is released unspent), plain and streamed, and not one that was already sent; a stream is billed exactly only when its last `message_delta` carries `output_tokens` (5 shapes that book in full, 4 that are exact) |
| `test_status_limits.py` | the status and the attestation report the running gateway's limits (10.1): an edited cap or ceiling is not attested and not ready, one reason per differing limit, money compared as numbers, no gateway or no recorded limits, the sessions use the live cap |
| `test_scrubber_encodings.py` | base64 (both alphabets, padded or not, every alignment; a Hypothesis property over random secrets and neighbouring bytes, 300 examples per run, and a one-off run of 60,000 examples of each property found no counterexample), percent-encoding in either case, hexadecimal, the key echoed through the gateway; ordinary text and other credentials are left alone |
| `tests/harbor/test_harbor_task_isolation.py` | `task_network_isolated` (I05): the `main` service decides, every other service must be isolated or share its namespace, two files are merged in Harbor's order, and anything that cannot be judged is not isolated |

The mutation review gained 30 breakages for these findings (names starting `[I01]` to `[I08]`) and
one changed (the stream rule); `test_mutation_anchors.py` pins that each still finds exactly one place
to break. Run in full on the sources of that day (`mutation_review.py --jobs 5`, 1,444 seconds): **109
breakages, 107 killed, 2 survivors, the same two equivalent mutants as before** (a ceiling validated
twice, a refusal that the allow-list also makes); the 30 new ones are each killed by the test of
their own finding. The tool's suites now include
`test_review_gateway_indep_accounting.py` and `_runtime.py` and the tests of the Compose check, the
preflight and the attestation (`tests/harbor/test_harbor_task_isolation.py`,
`tests/runner/test_runner_gateway_setup.py`, `tests/runner/test_runner_gateway_client.py`).

The review added `tests/budget/test_budget_ceiling.py` (every rule at its boundary, groups, eight
processes racing, a process killed before the append, in the middle of the write and before and
after the anchor) and `tests/review/test_review_gateway_*.py` (a SIGKILL at each of five steps of a
request, two racing recoveries, a stream whose client left, odd credentials and files, a
fuzzed validator, redirects and proxies, the anomaly boundaries, provider answers that must or
must not halt).

**Mutation check** (`tests/gateway/tools/mutation_check.py`): 14 deliberate breakages (ceiling check removed,
uncertain billing released instead of booked, token check bypassed, scrubber disabled, recovery
releasing, per-request cap off, ledger corruption not halting, `max_tokens` not required,
unbilled-error rule off, output tokens left out of the worst case, cache-write premium left out,
model allow-list ignored, settlement booking the reservation, rate cap off): **all 14 are caught.**

**Mutation review** (`tests/gateway/tools/mutation_review.py`, on a copy of the source, so a crash
leaves nothing broken): at the review, 67 breakages, **65 killed**, 2 survivors that are equivalent mutants (a ceiling validated twice, a refusal that the allow-list also makes). See `docs/reviews/gateway_review.md` for the list. **Re-run in full after the cancellation review (2026-12-08, four workers, 1,295 seconds): 79 breakages (the 67, the tier spend cap, and 11 new ones for cancellation and for a halt reaching queued requests), 77 killed, the same 2 equivalent survivors, none skipped.** The new ones: a handler that awaits its task unshielded; a reservation written for a client that left that is not given back; a slot that is not given back; a failure between the reservation and its task; a settlement that is not shielded or is booked twice; a stop that cancels a settlement; a stream response that is not booked when the handler never took it, when the server dropped it unread, or when it never tells the gateway it is done; a queued request that is not checked against a halt (`docs/reviews/gateway_review.md` has the test that kills each). `tests/gateway/test_mutation_anchors.py` fails at once when a breakage no longer finds the code it names.

### 11.2 What the tests do not show

They show behaviour against a fake that follows the Anthropic documentation and what LiteLLM
sends today. They show nothing about the real provider's answers, tokenizer, count endpoint,
billing, error bodies or latency (section 14).

### 11.3 A real Harbor Terminus-2 trial through the gateway (zero cost)

`tests/gateway/test_gateway_docker.py`, run on 2026-12-07. Chain: Harbor 0.28.0 (Terminus-2,
LiteLLM) -> gateway -> fake provider playing a scripted agent. The task is the isolation probe of
`docs/ISOLATION.md` (a task with Compose `network_mode: none`, a non-root agent, a separate
verifier) with an environment dump as a declared artifact; the key is the fake string
`sk-ant-api03-FAKE-KEY-for-tests-only-...` that the fake insists on.

* `harbor run --dry-run` printed `API key precedence: 1. --api-key-name CB_GATEWAY_TOKEN -
  selected (********vLyo)`, every ambient row "not set", `Base URL precedence: 1. --base-url -
  selected (http://127.0.0.1:<port>)`, and `Dry run OK - 1 trial(s); nothing was run`; the
  provider saw no request.
* The trial completed with no exception and verifier reward 1. Inside the container, before the
  marker was written: no interface but `lo`, one line (the header) in `/proc/net/route`, no Docker
  socket, no hidden fixture, non-root, no `CB_GATEWAY_TOKEN` / key variable, and **connecting to
  the gateway's port failed on `127.0.0.1` and on the Docker bridge address `172.17.0.1`** (the
  agent exits non-zero otherwise, which would have failed the verifier).
* The provider saw two `/v1/messages` requests and two free count calls: `model
  claude-opus-5-5`, `max_tokens 2048`, `x-api-key` = the fake provider key, never the token.
* Ledger: grant, authorization, then reservation (0.0882816 USD, input bound 4,912 tokens from
  the count), spend 0.0137 USD, release; reservation 0.0882816, spend 0.00242, release. Spent
  0.01612 USD, reserved 0; `ledger.verify()` ok. The two gateway log lines match entry for entry
  (`ledger_unit`, `booked_usd`), and carry the trial's `client_session`, equal to the trial's
  `trajectory.json` `session_id`.
* The key and the token appear in none of 40 files scanned (job directory, Harbor's log, the
  container environment dump, the ledger, its anchor and lock, the gateway log), except the token
  in its own mode-0600 file and the key in its own key file. Docker had no container, network or
  image of this run left afterwards.

### 11.4 What a budget refusal does to a real trial

Same test file, second test: a ceiling that no worst case fits under. Terminus-2 made **3**
requests, all refused (`request_too_costly`), nothing reached the provider, nothing was spent or
reserved, and the trial ended with `exception_type: AuthenticationError`, the gateway's message
in `exception_message`, `policy {should_retry: false, should_grade: false, has_valid_reward:
false}` and no verifier result. This is what the runner has to recognise (section 15).

## 12. Defence in depth: checklist for the budget owner

The gateway bounds what passes through it. These bound what does not. Do all of them before the
first paid request, and write down the date and the value read from the Console.

1. **A dedicated Console workspace** for the pilot, containing nothing else. A limit on the
   default workspace "might not count or stop some usage" (`docs/research/api_costs.md` 2.3).
2. **A spend limit on that workspace equal to the ceiling (17 USD)**, set in the Console
   (Spend limits page). Limits are monthly and reset on the 1st: do not let the pilot span a
   month boundary, or set it again.
3. **A dedicated API key** created in that workspace and used by nothing else. Revoke it when the
   pilot ends. Keep it in a 0600 file outside the repository; never in a command line, a shell
   history, `.env.experiment`, a chat or a ticket.
4. **Auto-reload off**, and the prepaid balance no larger than the pilot needs, so that the
   balance itself is a lifetime ceiling (`docs/research/api_costs.md` 2.3).
5. **Workspace default inference geography = global** (a US default multiplies every price by
   1.1. The gateway's 1.1 factor reserves for exactly that, so with a US default nothing is left
   over for a price rise (section 3); global removes the surcharge, and the owner should not rely on
   the factor for anything else).
6. **Read the account's tier and rate limits** on the Rate limits page; an Evaluation tier has
   unpublished, lower limits. Set `max_concurrent` accordingly.
7. **Check the price table** against the live pricing page on the day (`as_of` in
   `configs/pricing.toml`; every rate for a model in use must have `verified_live = true`).
8. **Reconcile** after the pilot against the Console cost page, four to twenty-four hours later,
   and record the difference with `Ledger.reconcile_total`.
9. Keep `claude-code` conditions (which call the provider from inside a container that cannot
   reach it) out of the same paid run unless they are separately gated; they are not covered by
   this gateway.

## 13. When the paid pilot must NOT run

Do not run it, and say so in the pilot's record, if **any** of these is true:

1. `python -m cascadebench.gateway verify` does not end in `READY`, or `tests/gateway` (including
   `-m docker`), `tests/budget` and `tests/review/test_review_gateway_*.py` do not pass on the
   current Harbor, LiteLLM, Python and Docker versions. Re-run both after any upgrade.
2. No authorization for the pilot's experiment name is recorded on the ledger by the owner, or
   the gateway's `ceiling_usd` is not the approved ceiling.
3. Any item of section 12 is not done: above all the workspace spend limit equal to the ceiling,
   a dedicated key, auto-reload off.
4. A real provider key could be reached by anything other than the gateway: it is in Harbor's
   environment, an env file, a command line, a repository file or a log; or Harbor has any way to
   reach the provider other than through the gateway's URL.
5. The paid Terminus-2 conditions do not set `llm_call_kwargs.max_tokens`, point anywhere but at
   the gateway, or select anything but the gateway token with `--api-key-name`; or the dry run
   does not show exactly that.
6. The task image's isolation probe (`python -m cascadebench.isolation <task>`) has not passed for
   the benchmark image being used, or the tasks of the pool do not share one image recipe (the
   Dockerfile without its per-file SHA-256 pins, and `docker-compose.yaml`;
   `scripts/pilot_preflight.sh --image-recipes`), so that the one probe does not speak for all.
7. The price table is older than the day of the run, or any rate of a model in use is not
   `verified_live`.
8. `estimate` is not `OK` for the plan (or the owner has not accepted an `AT_RISK` in writing), or
   `concurrency x worst-case reservation` exceeds the remaining ceiling.
9. The gateway is `halted`, a settlement failed, or `status` shows open gateway reservations that
   nobody has explained.
10. The ledger is on a network or Windows filesystem (file locks and fsync are not trustworthy
    there), or more than one process may write it without going through the budget package.
11. The runner does not stop on a gateway refusal (section 15), so a refused trial would be
    retried or counted as infrastructure noise; or it retries a trial that was stopped by its
    own cap (`session_cap_exceeded`) instead of scoring it as failed.
12. Anyone proposes to raise the ceiling or `allow_stale_prices` or `halt_on_anomaly = false` or
    `halt_on_account_error = false` or `allowed_content_types` or `allowed_anthropic_versions` or
    `unbilled_error_statuses` to make a run pass. That needs the owner's explicit decision.
13. `per_session_cap_usd` is not set, or the agent is not started with
    `--ak 'session_id_headers=["X-Session-ID"]'` (one trial could then use the whole ceiling, or
    the whole run is one session), or `estimate` flags a `TRIAL_CAP_*` problem that nobody has
    accepted.
14. The supervised smoke test of section 7 (step 9) has not been done and checked against the
    Console, or it showed an `anomaly`, a `count_tokens` fallback to `bytes`, or a booked amount
    that differs from the Console.
15. More than one ledger file is in use for the pilot's money (the ceiling is a property of one
    ledger and of the gateway's configuration, section 14.14).

## 14. Known gaps and residual risks

1. **Nothing was run against the real provider.** Unverified: that the token-count endpoint
   accepts the fields the gateway sends and returns what the gateway expects; that its count is
   within the 10 percent + 512 margin of the billed prompt; the exact shape of real error bodies
   (the unbilled rule needs `type: error` with `error.type`, as documented); the real
   `anthropic-beta` headers LiteLLM sends for Claude 5.x with other options (an unlisted one is
   refused, and the message names it); that a mid-stream failure is billed as assumed; whether
   Anthropic's tokenizer respects "at least one byte per token" (a documented argument).
2. **Same-user and host compromise** are out of scope (section 3). The key file is only as safe
   as the user account.
3. **The gateway is trusted to hold the key; Harbor is trusted not to be hostile.** The task
   container is not trusted and cannot reach anything.
4. **A trial is capped only if `per_session_cap_usd` is set and the agent sends a session id**
   (5.8). Otherwise one trial can use the whole ceiling, bounded only indirectly by the
   per-request cap, `max_turns`, the agent timeout and the runner's halting rule. The cap is a
   guard against a runaway trial of a trusted Harbor: a client that changes its session id escapes
   it.
5. **Phantom spend.** Uncertain outcomes book the full worst case, which exceeds the real bill.
   A provider outage can therefore consume budget that was never charged until the breaker
   stops it. Reconciliation corrects the ledger afterwards.
6. **The ledger replays everything on every call** (section 8): fine for a 17 USD pilot,
   not for a long run.
7. **Streaming is implemented and tested but unused by Terminus-2**, and was never run against
   the real provider.
8. **The halting rule of the runner is not integrated** (section 15).
9. **Settlement can fail.** If the ledger cannot record a settlement after four tries, the
   reservation stays open (counted against the ceiling), the gateway halts, and the next start
   books it as spent. The log line says `settlement failed`.
10. **Provider-side price or billing changes** inside the freshness window are not detected.
11. A **provider that applies fast mode or a priority tier by default** would make the exact
    cost above the reservation for the first affected requests (booked, then halted); with
    `max_concurrent` requests in flight the exposure is that many requests beyond their
    reservations, bounded by the workspace spend limit.
12. The gateway does not limit the **input size** except through the per-request cap; a very
    large prompt is refused only when its worst case is too costly.
13. **Phantom spend during a provider outage.** Every uncertain outcome (a reset, a timeout, a
    502/503/504) books the request's whole worst case, and the circuit breaker counts only
    *consecutive* failures: a failure, a success, a failure never trips it. With a 150,000-token
    Opus 5.5 prompt and `max_tokens` 4,096 one reservation is 1.5466 USD, so eight failures in a
    row book 12.4 USD of the 17 USD ceiling (14.7 USD at 180,000 tokens) for requests that may
    never have been billed; Harbor and Terminus-2 retry a 502 up to nine times per query, each
    retry a separate reservation. Reconciliation corrects the ledger afterwards, not the pilot.
    `max_consecutive_upstream_failures = 3` and `max_uncertain_spend_usd` (the example sets 2 USD;
    the default is none, which keeps the behaviour described here) bound it; whether to set them
    is the owner's decision (review finding D1).
14. **The ceiling is a property of the gateway's configuration and of one ledger file.** It counts
    every experiment on that ledger, but another spender on the ledger (the runner's own paid
    conditions) is not stopped by it, only counted; and a second ledger file is a second ceiling.
    The experiment's authorization on the ledger is the second, independent bound (review finding
    D2).
15. **A provider that changes the *meaning* of a known usage field** (not its presence) is not
    detected; unknown fields are (5.4). Neither is a price change inside the freshness window.
16. **The overshoot of a wrong token count.** The guarantee of section 1 is conditional on the
    input bound `N` being an upper bound. If the provider's count endpoint undercounts (a part of
    the request it does not count, a changed tokenizer), the first affected response is booked at
    its real cost and the gateway halts (5.4), but the requests already in flight were reserved
    with the same wrong bound: the overshoot is at most `max_concurrent` x (real prompt - bound) x
    the dearest input price of the model (for example 4 x 100,000 tokens x 8 USD/MTok = 3.2 USD
    on Opus 5.5). This is what the supervised smoke test (section 7) at concurrency 1 is for, and
    what the workspace spend limit (section 12) is for after it.
17. **A request whose client has gone is still forwarded, paid and booked** (5.9). uvicorn gives
    the handler no signal when a client disconnects, so an agent that gives up on a request (a
    timeout, a killed trial) and sends the next one pays for both; a request that was waiting for a
    slot is forwarded when its turn comes. The ceiling and the per-trial cap count every one of
    them, so it wastes budget and never breaks the bound. Dropping a queued request whose client
    left needs an explicit disconnect watcher (the handler would race the slot against
    `request.is_disconnected()`). It was not added: a request that is dropped is a new path in the
    code that holds the money, and the owner may prefer the simpler behaviour. The owner's decision.

## 15. Changes needed outside this package

These files belong to other owners and were **not** changed by the gateway's author or by the
review.

*State at the time of the review (2026-12-07).* The runner and the CLI had started to use this
package while it was reviewed (`runner/gateway_client.py`, `harbor/outcomes.py`, `cb gateway ...`),
and `session_cap_exceeded` is already a per-trial code there, not a budget stop. Two details are
still open: the runner attributes log lines to a trial by `client_session`, but a trial's
summarisation calls carry other values (`<id>-summarization-...`), so it should use `session_key`;
and the log-only code `provider_account_error` (5.4) is not among the runner's budget codes. The
list below is the original one, reduced where it has been done.

1. **Runner (`cascadebench.runner`, `cascadebench.harbor`).**
   * *Terminus-2 conditions.* A paid condition with `agent = "terminus-2"` must pass `--base-url`
     (the gateway URL, read from the status file `<run dir>/gateway.json`), the selected variable
     name as `model_api_key_name` (the **token** variable, not a provider key), and the agent
     kwargs `llm_call_kwargs={"max_tokens": N}`, `session_id_headers=["X-Session-ID"]`,
     `record_terminal_session=false`, `enable_summarize` per the design, `max_turns`. The env
     file of the run carries only the token variable (`env_allow`), written by the launcher from
     the token file (a new token every start). A provider key must be refused in the env file
     for these conditions.
   * *Budget gate.* The per-trial reservation (`require_authorization` per unit) must not be made
     for gateway-gated conditions: the gateway reserves per request, and doing both would count
     the money twice. In its place, before each batch the runner checks that a gateway is
     running for the same ledger and experiment (`gateway.json` + `GET /_cb/status` with the
     token), that it is not `halted`, and that `available_under_ceiling_usd` covers the batch
     (`estimate` logic). `run_job`'s `PaidJobRefusedError` rule needs a corresponding "gateway
     attested" path.
   * *The halting rule.* Stop the run (never retry) when the gateway reports `halted`, or when a
     trial's exception is `AuthenticationError` with `cascadebench-gateway refused` in its
     message, or when the gateway log has refusals with a budget code. Classify such a trial as
     a new status (for example `GATEWAY_REFUSED`), not `INFRA_ERROR`: otherwise `retry.statuses`
     re-runs it (3 refused requests each time) and it is counted as infrastructure noise. The
     existing `budget.HaltingRule` can be fed the gateway's booked spend (ledger spends of
     units `gw/...`) against the runner's per-trial expectations.
   * *The log line of an account error.* The request whose answer made the gateway halt for the
     provider's 401, 403, spend-limit or empty-credit answer (and any in flight that got the same
     one) reaches the agent as the provider's
     own error (an `AuthenticationError` or a `BadRequestError`, not a gateway refusal); only its
     log line says `refusal = "provider_account_error"`. Treat that code as a budget stop; every
     later request is refused `[halted]`.
   * *The one refusal that is not a reason to stop.* `[session_cap_exceeded]` in the exception
     (or the trial's key in `sessions_refused_for_cap` of `status --json`) means that trial hit
     **its own** cost cap: score it as a failed trial (an agent-caused budget overrun, spec
     section 7), do not retry it, and carry on with the other trials (5.8). Every other gateway
     refusal code with a budget meaning stops the run. Use `status --json` (10.1) before each
     batch: start only when `ready`, stop when `halted`.
   * *Cost per task.* Group the gateway log (or the ledger spends joined on `source_ref`) by
     `client_session`, which equals the trial's `trajectory.json` `session_id`, and write it to
     `results.jsonl` instead of Harbor's LiteLLM estimate.
   * *Trial retries.* Keep `max_retries = 0`, as the runner already does: every Harbor retry is
     gated and billed.
2. **CLI (`cascadebench.cli`).** Add `cb gateway {serve,verify,status,recover,estimate}` that
   call `cascadebench.gateway.cli.main` with the same arguments, and make `cb budget estimate`
   able to print the `estimate` verdict for Terminus-2 plans.
3. **Budget package (`cascadebench.budget`): done in the review.** The primitive is now the
   public `Ledger.reserve_under_ceiling` (rules in `budget/ceiling.py`, exported:
   `GroupLimit`, `GroupTotals`, `GroupDenial`, `ReservationDenied`, `DenialKind`,
   `group_totals`), additive: the ledger file format and the hash chain are unchanged. The pin
   in `tests/budget/test_budget_package_rules.py` (the package's module list) exists so that a
   new module of the package is a reviewed act: every rule test of that file runs over the
   package's `*.py` files automatically (no network, no credentials, no float, no file I/O in
   pure modules, annotations), so the pin only forces the list to be updated by hand; it was
   never a technical obstacle, `ceiling.py` was added to it.
4. **Experiment template (`configs/experiments/pilot-template.toml`).** It is a Claude Code
   template (`api_key_name`, `max_budget_usd`). A Terminus-2 pilot needs: conditions with
   `agent = "terminus-2"`, the model, a pinned Harbor version note, the kwargs above, a
   `[gateway]` reference to `configs/gateway/<experiment>.toml` (new, from
   `examples/gateway.example.toml`), the plan used for `estimate`, and the 17 USD ceiling in one
   place. `.gitignore` already excludes `/.scratch/`, `*.key` and `.env.*`; the gateway's run
   directory (token, request log) defaults to a `gateway/` directory next to the ledger, which
   must be git-ignored too (it holds a token and per-request usage).

## 16. Review and resolution

An independent adversarial review of this package (2026-12-07; `docs/reviews/gateway_review.md`
has the method, what was found sound, and what could not be checked) tried to break it with
failing tests (`tests/review/test_review_gateway_*.py`), fault injection, fuzzing and a mutation
run, and then implemented the three requested additions. Severity: **critical** = money beyond
the ceiling, a leaked key or an unbooked spend (none was found); **major** = breaks a stated
invariant or wastes the pilot on a realistic path; **minor** = limited consequence.

| Id | Severity | Where (before the fix) | Finding | Test | Status |
| --- | --- | --- | --- | --- | --- |
| G1 | major | `config.py` `lock_path`, `server.py` | The single-instance lock lived in `state_dir` and was named by the unresolved ledger path: a second gateway for the same experiment with another `state_dir` (or a symlinked path) was not refused, booked the first one's requests in flight as spent, and then the first booked them again (double counting; the recorded spend could pass the ceiling). | `test_g1_*` (3), `test_the_single_instance_lock_belongs_to_the_ledger_and_the_experiment` | fixed: the lock is `<real ledger>.gateway-<experiment>.lock` |
| G2 | major | `bounds.py` `price_usage` | A `usage` field that is not one of the documented keys was ignored, so a new billable category would have been booked as zero. | `test_g2_*`, `test_a_usage_key_that_is_not_documented_is_unmodelled_not_zero`, `test_the_documented_usage_keys_are_modelled` | fixed: unknown keys are unmodelled (booked at no less than the reservation; `halt_on_anomaly`) |
| G3 | major | `request.py`, `bounds.py` | Content blocks whose tokens the request bytes do not bound (a document or image by URL or file id, a PDF, server-tool blocks) were accepted, so the byte-bound argument of 5.2 was false for them; and the bytes of `output_config` (a JSON schema) were in neither the count call nor the bound. | `test_g3_*` (8), `test_text_tool_and_thinking_blocks_are_still_accepted`, `test_an_image_or_a_document_needs_the_owner_to_allow_the_type`, `test_the_bytes_of_output_config_are_added_to_the_count_based_bound` | fixed: `allowed_content_types` (default text and tool blocks); `output_config` bytes added to the bound |
| G4 | none | `app.py` streams | Hypothesis: a stream whose client left before the first byte never starts its generator, leaking the reservation and a slot. Not reproduced with uvicorn 0.55.0 and Starlette 1.10.0 (FIN and RST). | `test_g4_a_stream_whose_client_left_before_the_first_byte_is_still_settled` | sound; test kept as a regression guard |
| G5 | major | `app.py` `_settle_response` | A provider 401 or 403 (revoked key, missing permission) was passed on request after request without halting: every trial ended as an `AuthenticationError` that looks like the agent's failure. | `test_g5_*` | fixed: halts (`halt_on_account_error`) |
| G6 | minor | `config.py` | `max_count_requests_per_minute` was accepted, validated and never used. | `test_a_knob_that_never_did_anything_is_no_longer_accepted` | fixed: removed |
| G7 | minor | `app.py` `_StreamTracker` | A stream whose final `message_delta` carried no `output_tokens` was priced with the placeholder of `message_start`. | `test_g7_*` | fixed: booked in full |
| G8 | minor | `app.py` `_not_served` | Any process that reached the loopback port could grow the request log with unauthenticated requests. | `test_g8_*` | fixed: only the token's holder is logged |
| G9 | major | `app.py` `_settle_response` | The owner's backstop (section 12: the Console spend limit, which the provider reports as HTTP 400 "You have reached your specified API usage limits", or an empty credit balance) was passed on as an ordinary 400: no halt, each remaining trial burned up to nine requests and ended as a `BadRequestError`. | `test_g9_*` | fixed: halts (`halt_on_account_error`) |
| G10 | minor | `tests/gateway/*` | `from conftest import ...` resolved to whichever `conftest.py` was loaded last, so `pytest tests/gateway tests/budget` failed at collection. | `pytest tests/gateway tests/budget` | fixed: helpers live in `gwsupport.py` |
| G11 | minor | this document, the example configuration | The 1,600-token image and 3,000-token PDF page "covered by the fixed overhead" claim (false, G3); the example comment gave 0.35 and 0.70 USD for reservations that are 0.385 and 0.770 USD with the 1.10 multiplier. | by hand (section 5.2 of this document) | fixed |
| G12 | minor | `bounds.py` `price_usage` | A response with `cache_creation_input_tokens` and an explicit `"cache_creation": null` was priced at the 5-minute write rate (the cheapest) instead of the dearest; only an *absent* split was treated as 1-hour. | `test_g12_*` | fixed |
| G13 | minor | `server.py` `acquire_instance_lock` | The instance lock was tried once without waiting, and `status` (polled by the runner) probes the same lock for an instant: a start that coincided with a probe was refused as "another gateway already serves". | `test_g13_*` | fixed: a wait of 2 seconds |
| D1 | design | `app.py` breaker | Phantom spend can consume most of the ceiling in one outage (14.13). | arithmetic in 14.13; `test_d1_*` for the option | option added, off by default: `max_uncertain_spend_usd`; the owner decides (the alternative is the old behaviour) |
| D2 | design | `reserve_under_ceiling` | The ceiling is a gateway setting, not a ledger property (14.14). | `test_the_ceiling_is_a_gateway_setting_but_the_authorization_is_the_ledgers` | reported |

Requested additions: **(1)** the per-session cap, 5.8, with `session_cap_exceeded`, `sessions.json`,
the `estimate` flags; **(2)** the public budget primitive, 5.6 and 15.3, with budget-level tests;
**(3)** the status document, 10.1.

**Claims of this document that were verified** (and how): the hand example, 0.0296208 USD
(arithmetic, and `test_fail_closed.worst_case_of_the_standard_request`); the 2.56 and 5.12 USD
for `max_tokens` 128,000 (arithmetic); the speed figures of section 8 (re-measured: 53, 206 and
549 ms at 1,502, 6,002 and 15,002 entries); the example plan's numbers (re-run, section 9);
the versions of the header (installed packages and `docker version`); the retry behaviour of
Harbor's wrapper and of `Terminus2._query_llm` (read in the installed source: three attempts
each, wait 4 to 15 seconds for the wrapper, none for the query); the 240-connection test (it is
`test_concurrency.py`); the 14 mutations of `mutation_check.py` (14 are executed; one table entry
is an inert placeholder). **Not verified and not verifiable here:** that Anthropic's tokenizer
never makes a token shorter than a byte; what the real count endpoint counts (`output_config`,
thinking blocks of earlier turns, tools); the real error bodies and statuses (including the exact
text of the spend-limit answer that G9 matches); that a failed request is not billed; the real
`usage` object of a plain request (G2 would halt on a harmless extra field, and the first paid
request is a supervised smoke test for that reason, section 7); the prices in `configs/pricing.toml`
against the live page (they match `docs/research/api_costs.md`, which was read live on 2026-12-05);
and everything in section 14.1.

### 16.1 Cancellation review (2026-12-08)

`test_the_semaphore_does_not_lose_requests_under_cancellation` failed about one run in forty on a
busy machine (5 of 240 runs of a series of 8 parallel processes x 30 rounds), always with
`h.reserved() == 0.0592416` (two reservations, one per slot) after about three seconds. The review
recorded every ledger transaction and every cancellation of a failing run (`docs/reviews/gateway_review.md`,
"Cancellation review", with the timeline). **Nothing was cancelled, nothing was stuck and no
reservation was leaked.** uvicorn does not cancel the handler of a client that has gone, so the ten
queued requests of the vanished clients still ran, two at a time, and were booked like any other
(twelve provider calls, twelve `ok`), and between one pair and the next the ledger is at zero for about a
millisecond; the test stopped waiting at the first zero and read two reservations on its next
line. The test now waits until the gateway has been quiet for a second: **0 failures in 240 runs after,
5 in 240 before.**

The deterministic tests written for it (`tests/gateway/test_cancellation.py`) cancel the handler, the
request task or both at each await point; run on the sources as they were, 10 of the 29 failed (and
19 passed, which pins what was already sound). They found four defects that the real server does
not reach with a plain disconnect, but another ASGI server, uvicorn at the end of its
graceful-shutdown timeout, or a halted gateway does (C2, C3, C4, C6); C5 is the command-line mistake
found while checking the pass-through options:

| Id | Severity | Where (before) | Finding | Status |
| --- | --- | --- | --- | --- |
| C2 | major, unused path | `app.py` streams | A streaming response that the server never iterates (the handler cancelled while the provider was still answering, or the server cancelled while it sent the response head) was never booked: the reservation stayed open until the next start, the concurrency slot was lost for good and the provider connection stayed open. Terminus-2 does not stream | fixed: the response tells the gateway when the server is done with it; the request is booked in full |
| C3 | minor | `app.py` | A request whose task was cancelled while its answer was being booked was booked a second time as "uncertain": the ledger held the exact cost (the second booking is a no-op there) but the request log said `uncertain` / `assumed_worst_case` / the reservation, and `max_uncertain_spend_usd` was fed the reservation. `shutdown` cancelled every pending task after the grace period, settlements included | fixed: one settlement per request, in a task nothing cancels; `shutdown` cancels only what waits for the provider |
| C4 | minor, defensive | `app.py` `_messages` | An exception between the reservation and the start of its task gave the slot back and left the reservation open | fixed: the reservation is released |
| C5 | minor | `cli.py` | An empty `--experiment`, `--ledger`, ... was read as "not given" and the configuration's value used silently (section 10) | fixed: usage error, exit status 2 |
| C6 | major, safety | `app.py` `_messages` | A request waiting for a concurrency slot was checked against `halted` and `closing` only when it arrived. After a halt (an anomaly, the breaker, an account error, a ledger failure) the requests queued behind `max_concurrent` were still reserved and forwarded one after another, so the overshoot after a first anomaly (14.16) was the length of the queue, not `max_concurrent` requests. The ceiling still held (every reservation is checked) | fixed: the check is repeated when the slot is taken (`_check_running`) |

What the tests pinned and found already sound (they passed on the unchanged source) is in the review
document: a request that leaves while it waits for a slot, while its tokens are counted or while its
reservation is written is released with no spend; a handler cancelled while the provider has the
request leaves a task that finishes and books the usage once; a task cancelled there books the
whole reservation once; a provider refusal after the client left is released; an unexpected
exception books the whole reservation and halts.

### 16.2 Independent review of the spend controls (2026-12-08)

A reviewer of another model family read the gateway cold and wrote, in three test files
(`tests/review/test_review_gateway_indep_*.py`), the behaviour it wanted where the code differed:
eight candidates, each decided on its merits. Seven are confirmed and fixed here; the eighth (I03) is
the wording of the owner guide and is handled there. None crossed the 17 USD ceiling in a real run;
I01 did on a configuration that the loader accepted.

| Id | Severity | Where (before the fix) | Finding | Status |
| --- | --- | --- | --- | --- |
| I01 | major, safety | `config.py`, `bounds.py` | `worst_case_multiplier` accepted any value from 1: with 1 a response billed at the US-only price (x1.1) cost more than its reservation, and a ledger of 17 USD ended at 17.008624 with the request answered. | fixed: a floor of 1.1 in the loader, in the plan of `estimate`, in the preflight and in `worst_case_cost` (5.2) |
| I02 | major, safety | `ledger.py` `_transact` | A failed write of the head anchor was a log warning and nothing else: the gateway kept admitting while the newest entries were unprotected against a cut-back. | fixed: refused with `ledger_anchor_unwritable` until it can be written, resumes by itself (5.3) |
| I04 | major | `status.py`, `gateway_client.py` | The status and the attestation took the per-session cap (and the ceiling) from the configuration file, which can be edited after the gateway started. | fixed: the running gateway's recorded limits are reported; a difference makes the status not ready (10.1) |
| I05 | major | `harbor/routes.py` | `task_network_isolated` was true if any service of any Compose file had `network_mode: none`, whichever it was. | fixed: it judges `main`; every other service must be isolated or share its namespace; the files are merged in Harbor's order |
| I06 | major | `credentials.py` | The scrubber did not know the base64 of a secret (any alignment, either alphabet), nor lower case or fully escaped percent-encoding, nor hexadecimal. | fixed (the `Scrubber` spellings) |
| I07 | major, safety | `app.py` `_messages` | A request that was waiting for the free token count when the gateway halted was still reserved and forwarded. | fixed: the state is checked after the count and again right before forwarding (5.5) |
| I08 | minor | `app.py` `_StreamTracker` | A stream whose last `message_delta` lacked the output count was priced from an earlier delta, booking less than was billed. | fixed: booked in full (5.4) |

What the review left to the owner (not decided here): whether the provider's token count needs a
*minimum* margin (`count_margin_factor`, `count_margin_tokens` and `fallback_overhead_tokens` accept
1, 0 and 0: the margin is the only cover for a count that is an estimate, and a response whose
prompt exceeds the bound halts the gateway after booking it, which stops the run but does not
prevent the overshoot of that one request).

### 16.3 Second independent review (2026-12-08)

A second reviewer (`docs/reviews/gateway_independent_review.md`: another model, fresh context, after
the interrupted first one) verified the eight candidates above and found four more problems, plus an
observation and 22 new mutants. None put money at risk, and none was met by a real run (nothing real
has run): R2-F4 would have made every trial of the paid pilot fail at no cost, which is why it came
first. All are handled; the tests are in
`tests/review/test_review_gateway_indep2_{accounting,controls,ledger,mutants}.py` (their strict
`xfail` markers are gone) and in the files named below.

| Id | Severity | Where (before the fix) | Finding | Status |
| --- | --- | --- | --- | --- |
| R2-F4 | major for the pilot, no money at risk | `gateway-pilot-template.toml`, `harbor/routes.py`, `runner/spec.py` | The template suggested `temperature = 0.5` and the route rule required a number. The Claude 5.5 models reject a non-default sampling value with HTTP 400 and Opus 5.5 any value, so every trial would have ended as a `BadRequestError`. | fixed: `sampling.temperature = "provider-default"` sends nothing (part of the spec hash and the manifest); a number only for a model of the table `PAID_SAMPLING`, within the API's 0 to 1; any other model takes none; the template and the docs say so (5.1, `docs/RUNNER.md` 7.5; `tests/harbor/test_harbor_paid_sampling.py`, `tests/runner/test_runner_paid_sampling.py`). The table is the documented behaviour, not a measurement: the canary is its first real test |
| R2-F1 | minor | `request.py`, `bounds.py` | With `image` allowed, the byte bound (per request) was below the tokens of small, highly compressed images (charged per image). | fixed: `image_allowance_tokens` (at least 4,784) per inline image, nested ones included, added to the byte bound (5.2; `tests/gateway/test_image_allowance_and_versions.py`) |
| R2-F2 | minor, documentation | section 3 of this document | The same 10 percent was claimed for US routing (5.2) and as a margin for a price rise. With US routing nothing is left for a rise. | fixed: section 3 and 12.5 say so; a rise needs a `worst_case_multiplier` above 1.1 |
| R2-F3 | minor | `harbor/routes.py` | A gateway condition accepted `extra_env` (Terminus-2 puts it into the shell environment of the task container: a channel from the specification into the container), `llm_backend` and `use_responses_api`. | fixed: the agent options of a paid condition are an allow-list, `GATEWAY_AGENT_OPTIONS`, checked at load, at launch and on Harbor's document (`docs/RUNNER.md` 7.5) |
| obs. | observation | `request.py` | The client's `anthropic-version` (any date) was forwarded; a newer version can change what a request means and what it costs. | fixed: `allowed_anthropic_versions`, by default only the 2023-06-01 that LiteLLM sends; other versions are refused as `unsupported_version` (5.1) |
| I06 | nit (wording) | `credentials.py`, section 3 | "In whatever spelling" overstated what the scrubber does. | documented as a literal-echo guard, with the spellings it knows and what it does not cover |
| m04, m10, m12, m17, m18, m21 | six mutants that the suites let survive | `tests/gateway/tools/mutation_review.py` | Their killers (`test_review_gateway_indep2_*.py`) were not part of the suites that the mutation tool runs; m18 matters most (the runner starts a batch on `available_under_ceiling_usd`). | killed: the files are in the tool's suites and the six mutants are in its table |

The mutation tool (`tests/gateway/tools/mutation_review.py`) has 27 more breakages for this round (the six
above, six for R2-F1, three for the API version, eight for R2-F4 and four for R2-F3). The whole tool,
136 breakages, on the final source: 134 killed and the 2 documented equivalent mutants (a plain ceiling
that is not validated, fast mode accepted), no unexplained survivor (2,060 s, 6 at a time). What the
first contact with the provider can still change that none of this tests is in 7.1.
