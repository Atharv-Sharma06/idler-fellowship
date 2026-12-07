# Claude API costs and limits for a 200 USD agentic-evaluation budget

Verified on 2026-12-05 (official pages fetched between 20:59 and 21:12 UTC).
Scope: the first-party Claude API (`api.anthropic.com`) billed through a Claude Console
organization. All prices are US dollars per million tokens (MTok) unless stated otherwise.

## How to read this document

Every statement carries one of these evidence levels. Source keys such as `[P]` point to
Appendix A, which lists each URL and the date it was read.

| Tag | Meaning |
| --- | --- |
| LIVE | Read today on an official live page (raw Markdown or HTML fetched with `curl`, no summarizing model in between). |
| RAN | Checked by running code locally or by reading installed source code in this repository's virtualenv. |
| SKILL | Stated only in the bundled `claude-api` skill (its price table is labelled "cached: 2026-11-03"); not re-checked live. |
| INFER | My inference from verified facts. Treat as a hypothesis until a pilot confirms it. |
| ASSUME | A planning assumption. Replace it with a measured value as soon as one exists. |
| UNVERIFIED | Could not be verified. Listed again in section 7. |

No paid API call was made to produce this document. Nothing here was measured on this
project's own account; every per-trial cost figure is either an Anthropic-published
measurement (LIVE) or the output of an assumption-driven model (ASSUME).

## 0. Summary

1. **Current lineup and list prices** (LIVE `[P]`, cross-checked on `[CP]`, `[M]`, `[PC]` and the
   four per-model pages): Fable 5.2 is 8 / 40 (input / output), Opus 5.5 is 4 / 20,
   Sonnet 5.5 is 2 / 10, Haiku 5.5 is 0.10 / 0.50 up to a 100,000-token prompt and
   0.50 / 2.50 above it. Cache reads cost 0.20, 0.20, 0.10 and 0.01 (0.05 above 100k).
2. **The cached skill table matches the live pages on every price.** The disagreements are
   all outside the price table (section 1.4). The one that matters for this study: the skill
   says `xhigh` is "the default in Claude Code", while the live Claude Code docs say the
   Claude Code default is `medium` for all four current models.
3. **Default effort depends on who sends the request.** The API default (no `effort` sent) is
   `high` for Fable 5.2 and Sonnet 5.5 and `medium` for Opus 5.5 and Haiku 5.5 `[EF]`.
   Claude Code sends its own default, `medium`, for all four `[CC-MC]`. Anthropic's published
   runs show this choice moving cost per attempt by about 4x on Fable 5.2 and about 2x on
   Sonnet 5.5 (section 5.2). The study has to pick one definition of "normal settings" and
   write the effort level into every run configuration.
4. **In an agent loop almost all input tokens are cache reads**, so three things drive cost:
   the number of model requests (cache reads grow roughly with its square), output and
   thinking tokens, and cache misses. One full re-write of a 150,000-token context costs
   1.50 USD on Fable 5.2 against 0.03 USD for reading it (section 3.5).
5. **Budget.** Under the explicit assumptions of section 6, one trial costs roughly
   0.01 to 1.5 USD on Haiku 5.5, 0.18 to 4.2 USD on Sonnet 5.5, 0.35 to 8.4 USD on Opus 5.5
   and 0.63 to 11.8 USD on Fable 5.2. Anthropic's own published per-attempt costs span
   0.01 USD (short Haiku sessions) to 19 USD (Fable 5.2 at `high` on long repository tasks).
   With a 15 percent reserve, 200 USD buys on the order of 100 medium-sized Opus 5.5 trials
   or 60 medium-sized Fable 5.2 trials, and only 14 to 20 long ones. A pilot of a few trials
   per model must replace these assumptions before the main run is sized.
6. **Rate limits.** At the Start tier, 4 to 8 concurrent agent trials sit far below the
   published limits for Opus 5.5, Sonnet 5.5 and Haiku 5.5. Fable 5.2 has a 4x smaller token
   allowance, so 8 concurrent Fable trials can use about half of its output-token limit in a
   heavy minute. A new organization may be placed in an "Evaluation" tier whose lower limits
   are not published; the only way to know is the Console Rate limits page.
7. **Reconciliation.** Harbor's `cost_usd` for the `claude-code` agent is Claude Code's own
   client-side estimate (or a litellm price-table estimate), not billing data (RAN). The
   authoritative figures are the Console Cost page, the Usage and Cost Analytics API (needs
   an organization and an Admin API key) and the credit balance on the Billing page.

## 1. Prices (deliverable a)

### 1.1 Current models

The Models overview page `[M]` lists exactly four "latest models". Prices from `[P]`,
verified 2026-12-05; identical figures appear on `[PC]`, `[CP]` and the per-model pages
`[MF]`, `[MO]`, `[MS]`, `[MH]`.

| Model | API ID | Input | 5-minute cache write | 1-hour cache write | Cache read | Output | Batch input / output |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Claude Fable 5.2 | `claude-fable-5-2` | 8.00 | 10.00 | 16.00 | 0.20 | 40.00 | 4.00 / 20.00 |
| Claude Opus 5.5 | `claude-opus-5-5` | 4.00 | 5.00 | 8.00 | 0.20 | 20.00 | 2.00 / 10.00 |
| Claude Sonnet 5.5 | `claude-sonnet-5-5` | 2.00 | 2.50 | 4.00 | 0.10 | 10.00 | 1.00 / 5.00 |
| Claude Haiku 5.5, prompt up to 100,000 tokens | `claude-haiku-5-5` | 0.10 | 0.125 | 0.20 | 0.01 | 0.50 | 0.05 / 0.25 |
| Claude Haiku 5.5, prompt over 100,000 tokens | `claude-haiku-5-5` | 0.50 | 0.625 | 1.00 | 0.05 | 2.50 | 0.25 / 1.25 |

All four have a 1M-token context window and a 128K maximum output (LIVE `[M]`). Claude
Mythos 5.2 (`claude-mythos-5-2`, verified organizations only) has the same prices as
Fable 5.2 (LIVE `[P]`).

Cache-read multipliers relative to base input (LIVE `[P]`): 0.025x on Fable 5.2, Mythos 5.2,
Fable 5.1 and Mythos 5.1; 0.05x on Opus 5.5 and Sonnet 5.5; 0.1x on every other model.
Cache writes are 1.25x (5-minute) and 2x (1-hour) on every model.

A consequence worth noticing (INFER from the table): Fable 5.2 and Opus 5.5 have the same
cache-read price (0.20). In long sessions, where cache reads dominate, Fable 5.2 costs much
less than twice Opus 5.5 for the same token counts (about 1.4x in the long scenario of
section 6).

### 1.2 Other models still served on the Claude API

LIVE `[P]`, verified 2026-12-05. Listed for completeness; the study should not need them,
but Claude Code can fall back to some of them automatically (section 5.3).

| Model | API ID | Input | 5-minute write | 1-hour write | Cache read | Output |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Claude Fable 5.1 | `claude-fable-5-1` | 10.00 | 12.50 | 20.00 | 0.25 | 50.00 |
| Claude Fable 5 | `claude-fable-5` | 10.00 | 12.50 | 20.00 | 1.00 | 50.00 |
| Claude Opus 5 | `claude-opus-5` | 5.00 | 6.25 | 10.00 | 0.50 | 25.00 |
| Claude Opus 4.8 | `claude-opus-4-8` | 5.00 | 6.25 | 10.00 | 0.50 | 25.00 |
| Claude Opus 4.7 | `claude-opus-4-7` | 5.00 | 6.25 | 10.00 | 0.50 | 25.00 |
| Claude Opus 4.6 | `claude-opus-4-6` | 5.00 | 6.25 | 10.00 | 0.50 | 25.00 |
| Claude Opus 4.5 (deprecated, retires 2027-01-22 `[RN]`) | `claude-opus-4-5` | 5.00 | 6.25 | 10.00 | 0.50 | 25.00 |
| Claude Sonnet 5 | `claude-sonnet-5` | 2.00 | 2.50 | 4.00 | 0.20 | 10.00 |
| Claude Sonnet 4.6 | `claude-sonnet-4-6` | 3.00 | 3.75 | 6.00 | 0.30 | 15.00 |
| Claude Haiku 4.5 | `claude-haiku-4-5` | 1.00 | 1.25 | 2.00 | 0.10 | 5.00 |

Mythos 5.1 and Mythos 5 (limited availability) are priced like Fable 5.1 and Fable 5.
Batch prices are half of these on every model `[P]`.

### 1.3 Everything else that changes cost

All LIVE and verified 2026-12-05 unless tagged otherwise.

| Rule | Detail | Source |
| --- | --- | --- |
| Long context | Claude 4.6 and later models bill the whole 1M window at standard rates (a 900k-token request pays the same per-token rate as a 9k one). Haiku 5.5 is the exception. | `[P]` |
| Haiku 5.5 tiering | A request whose prompt is over 100,000 tokens pays the higher list for every token of that request, output included. Prompt length counts uncached input, cache writes and cache reads. Each request is priced on its own; earlier requests keep their price. | `[P]` |
| Batch API | 50 percent off all usage (input, output, cache reads and writes; the discounts stack). Results within 24 hours, most batches under 1 hour. Not usable for a client-side tool loop such as Claude Code (INFER: each turn needs a synchronous tool round trip), and not available for Managed Agents sessions. | `[P]` `[BP]` `[CO]` |
| Fast mode | `speed: "fast"`: Fable 5.2 and Mythos 5.2 at 16 / 80, Opus 5.5 at 8 / 40, Opus 5 (research preview) at 10 / 50. Up to 2.5x output tokens per second. Cache multipliers and the data residency multiplier apply on top. Not available with the Batch API. Separate rate limits. Switching speed misses the prompt cache. Removed from Opus 4.8 on 2026-11-30. | `[P]` `[FM]` `[RN]` |
| Data residency | `inference_geo: "us"` multiplies every token category by 1.1 on Claude 4.6 and later. The default is global routing at standard prices (the request default is the workspace's `default_inference_geo` `[MC]`). | `[P]` |
| Thinking | Thinking tokens are billed as output tokens at the full generated length, even when the thinking text is omitted or summarized. Thinking blocks kept from earlier turns are billed again as input (cache reads when cached) on all four current models. | `[TH]` `[TS]` `[CW]` |
| Tool definitions | Tools add input tokens on every request: a tool-use system prompt (286 tokens on Opus 5.5, Sonnet 5.5 and Haiku 5.5 with `tool_choice` auto or none), 325 tokens for the Anthropic bash tool and 974 for the text editor tool on Claude 4.7 and later, plus every custom tool schema. These are already inside the `usage` counts. | `[P]` |
| Web search (server tool) | 10 USD per 1,000 searches (0.01 USD each) plus the tokens of the results, which stay in context for later turns. A failed search is not billed. | `[P]` |
| Web fetch (server tool) | No extra charge beyond tokens. | `[P]` |
| Code execution (server tool) | Free with web search or web fetch of version `20260209` or later; otherwise 1,550 free container-hours per month, then 0.05 USD per hour per container, 5-minute minimum. | `[P]` |
| Tokenizer | Claude 4.7 and later models produce about 30 percent more tokens for the same text than Sonnet 4.6 and earlier. Count with the target model ID. Token counting is free (Start tier: 5,000 requests per minute). | `[P]` `[TC]` |
| Refusals | A safety-classifier refusal before any output is billed only for the categories `bio`, `frontier_llm` and `reasoning_extraction`. A refusal that arrives mid-stream is billed. A fallback attempt on another model is billed at that model's rates. | `[RF]` |
| Failed requests | "You're billed only for successful API calls and completed tasks. Failed requests aren't charged." A request that was on track to succeed is still charged if the client disconnects or times out in the middle. | `[H-PAY]` |
| Managed Agents | Tokens at the model prices plus 0.08 USD per session-hour of `running` time. Only relevant if the study uses Managed Agents; it does not apply to Claude Code or the plain Messages API. | `[P]` |
| Priority Tier | No longer sold, and not supported on any of the four current models. Ignore it. | `[ST]` |
| Free tier | None. No free credits for new accounts. Minimum credit purchase is 5 USD. Purchased credits expire one year after purchase and are non-refundable. | `[P]` `[H-PAY]` |
| Volume or research discounts | "Academic and research discounts might be available", negotiated case by case through sales. | `[P]` |

### 1.4 Cached skill versus live pages

Prices: **no disagreement**. Every number in the skill's "Current Models (cached: 2026-11-03)"
table, in its per-model descriptions (cache reads, cache writes, batch) and in its fast-mode
section equals the live value read today.

Differences found elsewhere:

| # | Cached skill says | Live page says | Impact |
| --- | --- | --- | --- |
| 1 | The table is labelled "cached: 2026-11-03". | The same skill text already contains Fable 5.2 (released 2026-11-09 `[RN]`) and the removal of Opus 4.8 fast mode (2026-11-30 `[RN]`), so the content is newer than its label. | None on numbers. Do not trust the label as a freshness date. |
| 2 | `xhigh` is "the best setting for most coding and agentic use cases on Fable 5 / Opus 4.7/4.8 / Sonnet 5, and the default in Claude Code". | Claude Code's default effort is `medium` for Fable 5.2, Opus 5.5, Sonnet 5.5 and Haiku 5.5, `xhigh` only for Opus 4.7, and `high` for the other models `[CC-MC]`. | High. It changes cost per trial severalfold (section 5.2). |
| 3 | The Admin API is beta and lives under `client.beta.organization` (since 2026-08-26). | Since 2026-09-30 the core Admin API methods, rate limits included, are out of beta under `client.organization`; the `beta` namespace is kept. The Usage and Cost Analytics endpoints are still beta `[RN]` `[RA]` `[UA]`. | Low. Affects only how reconciliation scripts are written. |
| 4 | "An early-access preview lets some Console organizations" set spend limits through the API. | "The Spend Limits API is available to Claude Enterprise organizations only. It is not available to Claude Platform (Claude Console) organizations." `[SL]` | Low. Set spend limits in the Console UI. |
| 5 | Fable 5.2 fast mode is described for "Messages API requests on the Claude API" (plus a Foundry deployment where offered). | Also available on both Google Cloud offerings `[FM]`. | None for a first-party study. |
| 6 | The skill table of current models omits Claude Mythos 5 (its `shared/models.md` includes it). | Mythos 5 is listed at 10 / 50 `[P]`. | None. |
| 7 | The skill has no tier table, no spend-cap amounts and no mention of ramp limits. | Tiers are Evaluation, Start, Build, Scale and Custom, with caps of 500, 1,000 and 200,000 USD per month on Start, Build and Scale, and a ramp limit with error code `ramp_limit_exceeded` `[RL]`. | Not a contradiction, an omission. Section 2 uses the live page. |

## 2. Rate limits, usage tiers and spend limits (deliverable b)

### 2.1 How rate limits work

All LIVE `[RL]`, verified 2026-12-05.

* Three limits per model class, enforced per organization: requests per minute (RPM), input
  tokens per minute (ITPM) and output tokens per minute (OTPM). Exceeding any of them returns
  HTTP 429 `rate_limit_error`; when the response has a `retry-after` header, it gives the
  seconds to wait.
* The limiter is a token bucket: capacity refills continuously up to the limit. A limit of
  60 RPM may be enforced as 1 request per second, so short bursts can be rejected.
* **ITPM counts only uncached input.** `input_tokens` and `cache_creation_input_tokens` count;
  `cache_read_input_tokens` does not. Total input of a request is the sum of the three.
* OTPM counts tokens actually generated, in real time. `max_tokens` does not count, so a
  large `max_tokens` has no rate-limit cost.
* **Ramp limits** cap how fast usage on a model can grow. After a sharp increase, or a burst
  of requests within a few seconds, a request can get a 429 while under ITPM and OTPM. The
  ramp limit is the recent per-minute peak plus a step and rises by one step per minute.
  On the Messages API the error carries `error.details.error_code: "ramp_limit_exceeded"`.
  The step and the starting amount vary by model and are not published; the error message
  usually states them. Cache reads do not count toward the ramp limit either.
* Each model row has its own limits. Fable 5.2 has its own bucket (Fable 5.1 and Fable 5
  share another one). Opus 5.5 has its own bucket, separate from Opus 5 and from the
  combined Opus 4.x bucket.
* Response headers report the state: `anthropic-ratelimit-requests-*`,
  `anthropic-ratelimit-input-tokens-*`, `anthropic-ratelimit-output-tokens-*` and
  `anthropic-ratelimit-tokens-*` (each with `-limit`, `-remaining`, `-reset`), and
  `retry-after`. Remaining-token values are rounded to the nearest thousand.
* The SDKs retry a failed request twice by default and honor `retry-after` `[ER]`.
  Claude Code retries a failed API request 10 times by default
  (`CLAUDE_CODE_MAX_RETRIES`) `[CC-ENV]`. A rejected request is not billed `[H-PAY]`.

### 2.2 Usage tiers

Standard limits for the four current models (LIVE `[RL]`, verified 2026-12-05):

| Tier | Monthly spend cap | Fable 5.2 (RPM / ITPM / OTPM) | Opus 5.5, Sonnet 5.5, Haiku 5.5, each (RPM / ITPM / OTPM) |
| --- | ---: | --- | --- |
| Evaluation | not published | not published, "below the standard limits" | not published, "below the standard limits" |
| Start | 500 USD | 4,000 / 500,000 / 100,000 | 4,000 / 2,000,000 / 400,000 |
| Build | 1,000 USD | 10,000 / 1,500,000 / 300,000 | 10,000 / 5,000,000 / 1,000,000 |
| Scale | 200,000 USD | 13,000 / 4,000,000 / 800,000 | 13,000 / 10,000,000 / 2,000,000 |
| Custom | none | arranged with the account team | arranged with the account team |

How an organization gets its tier:

* "Organizations are placed on a tier automatically based on usage history and account
  standing and can move to a higher tier over time as they use the API." (LIVE `[RL]`)
* "Usage tiers are assigned automatically. There's no deposit or purchase that moves you up,
  and you don't need to take any action." (LIVE `[H-HL]`) The older Tier 1 to Tier 4 scheme
  was consolidated into Start, Build and Scale on 2026-06-26 (LIVE `[RN]`); material that
  describes deposit-based tiers is out of date.
* "New organizations and organizations with limited usage history may start in the
  Evaluation tier, with limits below the standard limits shown on this page while account
  history is established. ... they increase automatically as your organization builds usage
  history." (LIVE `[RL]`; the Help Center `[H-RL]` says the same and gives no numbers either)
* A Console organization linked to a Max, Ultra or Team plan for monthly API credits is moved
  to at least the Start tier, and to at least the Build tier "if their monthly credits are
  over $200 USD" (LIVE `[SC]`; the Help Center `[H-HL]` words the second case as "linked to a
  Team plan").
* A higher tier can be requested in the Console once the organization uses at least
  50 percent of its current limits (LIVE `[H-HL]`).

**What an account with a small prepaid balance typically gets.** The balance itself buys no
tier. A new organization with 200 USD of purchased credit is placed in either the Evaluation
tier (lower, unpublished limits) or the Start tier, and Anthropic decides which (LIVE for the
rule; the outcome for this account is UNVERIFIED). The actual tier and limits are shown on the
Console Rate limits page (`platform.claude.com/spending/rate-limits`). Read them before
choosing a concurrency level. Whether the Evaluation tier has a monthly spend cap below
200 USD is UNVERIFIED: the published cap table starts at Start. One case is settled by the
docs: if the 200 USD is the Ultra plan's monthly API credit, the linked organization is at
least Start tier (LIVE `[SC]`).

Other published limits at Start (LIVE): Message Batches API 1,000 RPM, 200,000 batch requests
in the processing queue, 100,000 requests per batch `[RL]`; token counting 5,000 RPM, separate
from message limits `[TC]`.

### 2.3 Spend limits and credits

| Mechanism | Behavior | Source |
| --- | --- | --- |
| Tier spend cap | The maximum an organization can spend per calendar month. When reached, the API returns HTTP 429 `rate_limit_error` with `error.details.error_code: "enforced_spend_limit_reached"` and no `retry-after` header until 00:00 UTC on the first day of the next month. Retries cannot succeed. | LIVE `[RL]` `[ER]` |
| Organization spend limit (self-set) | A monthly limit below the tier cap, set under Spend limits in the Console (`platform.claude.com/spending/spend-limits`). When reached, requests return HTTP 400 `invalid_request_error` with a message starting "You have reached your specified API usage limits". | LIVE `[RL]` |
| Workspace spend limit | A monthly limit per workspace, same page, same HTTP 400 behavior ("... specified workspace API usage limits"). Email alerts at a chosen amount are available when Anthropic bills the organization directly. A limit on the default workspace "might not count or stop some usage" (Console playground, Managed Agents sessions, Claude Code signed in with a Console account), so use a dedicated workspace. | LIVE `[RL]` `[WS]` |
| Prepaid credits | Usage draws down purchased credits. "If you run out of credits, you can no longer call the API or use the playground until you add more." The error text is "Your credit balance is too low to access the Anthropic API. ..." | LIVE `[H-PAY]` `[SC]` |
| Auto-reload | Buys more credits automatically when the balance falls below a threshold. With auto-reload on, the prepaid balance is not a ceiling. | LIVE `[H-PAY]` |
| Plan-included monthly API credits | Max 100 USD, Ultra 200 USD, Team up to 500 USD pooled, per billing cycle, no rollover. They cover the Messages and Batches APIs, Managed Agents, the Agent SDK and `claude -p` run with an API key from the linked Console organization; they do not cover interactive Claude Code. They are spent before purchased credits and count toward the tier spend cap. | LIVE `[SC]` `[H-MC]` |
| Spend limits API | Enterprise only; not available to Console organizations. | LIVE `[SL]` |

All limits are monthly, on the calendar month. None of them is a lifetime project budget.
If the study spans a month boundary, a 200 USD monthly workspace limit resets on the first.
The only lifetime ceiling is the credit balance itself, and only with auto-reload off.

The HTTP status returned when the credit balance is exhausted is UNVERIFIED (the docs give
the message text, not the status; 402 `billing_error` exists for "an issue with your billing
or payment information" `[ER]`).

### 2.4 What this implies for 4 to 8 concurrent agentic trials

The arithmetic below is INFER on top of ASSUME values; the limits are LIVE.

ASSUME, per running trial: 4 model requests per minute (range 2 to 6), about 2,050 tokens of
new uncached input plus cache write per request (range 1,200 to 4,050) and 600 output tokens
per request (range 300 to 1,000).

| Load | RPM | ITPM (uncached plus cache writes) | OTPM | Share of Fable 5.2 Start limits (ITPM / OTPM) | Share of Opus, Sonnet or Haiku 5.5 Start limits (ITPM / OTPM) |
| --- | ---: | ---: | ---: | --- | --- |
| 4 trials, central | 16 | 32,800 | 9,600 | 7% / 10% | 2% / 2% |
| 8 trials, central | 32 | 65,600 | 19,200 | 13% / 19% | 3% / 5% |
| 8 trials, heavy (6 requests per minute, 4,050 in, 1,000 out) | 48 | 194,400 | 48,000 | 39% / 48% | 10% / 12% |

Events that add to this:

* **Cold start.** Each trial's first request writes its whole fixed prefix to the cache.
  Eight trials started in the same few seconds each write about 20,000 tokens (ASSUME):
  160,000 ITPM at once, 32 percent of the Fable 5.2 Start limit, and exactly the pattern the
  ramp limit targets.
* **Cache misses.** A request that misses the cache counts its whole context toward ITPM as
  a cache write. One 150,000-token re-write is 30 percent of the Fable 5.2 Start ITPM limit;
  one at 360,000 tokens (just before Claude Code's default auto-compaction, section 3.2) is
  72 percent. Two of those in one minute exceed it.

Conclusions:

1. On a Start-tier organization, 4 to 8 concurrent trials are comfortably within limits for
   Opus 5.5, Sonnet 5.5 and Haiku 5.5. RPM is never the binding limit.
2. For Fable 5.2 on Start, 8 concurrent trials are feasible in steady state, but output
   tokens and cache-miss re-writes can reach the limit in a bad minute. Four to six is the
   safer setting until the Console charts show the headroom.
3. In the Evaluation tier the limits are unknown. Start with 1 or 2 concurrent trials, read
   the limits in the Console, and raise concurrency only after that.
4. Stagger trial starts (for example one new trial every 30 to 60 seconds). It avoids the
   ramp limit and lets later trials read a prefix that an earlier trial already cached
   (section 3.2).
5. A 429 does not cost money, but waiting for retries consumes the trial's wall-clock
   budget. If Harbor's agent timeout is tight, rate limiting can turn into timeouts and bias
   pass rates. Keep concurrency identical across compared conditions and watch the
   "Rate-Limited Requests" view on the Console Usage page `[H-CR]`.
6. Mixing models spreads load: each model row has its own bucket, so 4 Fable trials plus
   4 Opus trials press on two separate limits (INFER from `[RL]`).

## 3. Prompt caching in an agent loop (deliverable c)

### 3.1 Mechanics that matter

All LIVE `[PC]`, verified 2026-12-05.

* Caching is a prefix match over the rendered request in the order `tools`, `system`,
  `messages`. A cache entry is written only at a `cache_control` breakpoint (or at the
  automatic breakpoint on the last cacheable block when the top-level `cache_control` field is
  used). A read looks back at most 20 block positions for an entry an earlier request wrote;
  a run of consecutive tool calls or tool results counts as one position. Up to 4 breakpoints.
* Lifetimes: 5 minutes by default, 1 hour with `ttl: "1h"`. A read refreshes the entry at no
  extra cost. **The lifetime runs from the start of the request that wrote or read the
  entry**, so generation time counts against it: after a 4-minute response the next request
  has about 1 minute.
* Minimum cacheable prefix is 512 tokens on all four current models. Shorter prefixes are
  silently not cached.
* An entry becomes readable only after the first response starts. Parallel requests with the
  same new prefix all pay the write.
* Caches are isolated per organization and, on the Claude API, per workspace, and are scoped
  to one model. Changing the model, the tool list, the system prompt, the thinking
  configuration, top-level effort or the speed invalidates some or all of the cache.
  Setting effort explicitly to the model's default equals omitting it and invalidates nothing.
* Thinking blocks cannot carry a breakpoint but are cached as part of earlier assistant
  turns. On all four current models earlier thinking blocks stay in context, so they are
  read from the cache (and billed as cache reads) on every later request `[TH]`.
* Caching does not change the model's output: "The response you receive is identical to what
  you would get if prompt caching were not used."

### 3.2 What Claude Code does

All LIVE `[CC-PC]` `[CC-CT]` `[CC-MC]` `[CC-ENV]`, verified 2026-12-05, except where tagged.

* Claude Code enables caching itself. Every request re-sends the full context in three
  layers: system prompt (core instructions and tool definitions), project context
  (`CLAUDE.md`, auto memory, unscoped rules) and the conversation (messages, responses, tool
  results). On a normal turn the prefix is the entire previous request and only the latest
  exchange is new.
* **TTL with an API key: 5 minutes for every request**, the main conversation as well as
  subagents, compaction and other side requests. The 1-hour TTL is the default only on a
  Claude subscription within plan usage. With an API key it must be requested:
  `CLAUDE_CODE_PROMPT_CACHE_TTL=1h` (main conversation), `CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL=1h`
  (everything else) or `ENABLE_PROMPT_CACHING_1H=1` (both). `claude -p "hello" --output-format json`
  shows which TTL was used in `usage.cache_creation`.
* The cache is "effectively scoped to one machine and directory": the system prompt embeds
  auto-memory paths and the conversation opens with the working directory, platform, shell,
  OS version and a git status snapshot. "Sessions you run in parallel in the same directory
  build matching prefixes and can read each other's cache." INFER: Harbor trials that run in
  identically configured containers may share the system-and-tools prefix, so a trial started
  after another one's first response could read it instead of writing it. That would save
  about 0.20 USD per trial on Fable 5.2, 0.10 on Opus 5.5 and 0.05 on Sonnet 5.5 for a
  20,000-token prefix (section 6.4). UNVERIFIED until a pilot shows
  `cache_read_input_tokens > 0` on the first request of a second trial.
* A subagent starts its own conversation with its own system prompt and its own cache.
* Compaction replaces the history with a summary. It costs one extra request (which reads
  the old prefix from the cache if it is still warm) and the following request re-writes the
  shorter conversation. Since Claude Code v2.1.334 the default auto-compact window on models
  with a native 1M window is "auto", which is 400,000 tokens, and compaction runs at about
  367,000 tokens; earlier versions compacted near 1M. The window can be set between 100,000
  tokens and the model's context window with `CLAUDE_CODE_AUTO_COMPACT_WINDOW`. (Documented
  default; not checked inside a Harbor container.)
* Cache-miss triggers inside a headless trial: a gap longer than the TTL between two requests,
  compaction, an automatic model fallback after a safety refusal (section 5.3), a change of
  model or effort, and image eviction. The gap is the realistic one for terminal tasks: a
  foreground shell command has a default timeout of 2 minutes and the model may raise it to
  10 minutes (`BASH_DEFAULT_TIMEOUT_MS`, `BASH_MAX_TIMEOUT_MS`), and the gap also includes the
  generation time of the request before it. A command that runs longer than 5 minutes minus
  that generation time (so roughly 4 minutes after a 1-minute response) expires a 5-minute
  entry (INFER from the documented TTL rule and timeouts).
* Per-turn size limits that bound how fast the context grows: shell output read back is
  capped at 30,000 characters by default and file reads at 25,000 tokens.

Harbor's `claude-code` agent (RAN, Harbor 0.28.0 source,
`harbor/agents/installed/claude_code.py`): it runs
`claude --verbose --output-format=stream-json ... --print` with `ANTHROPIC_MODEL` set,
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` and `IS_SANDBOX=1`, permission mode
`bypassPermissions` by default, and installs the `latest` Claude Code release unless a version
is pinned. It sets no cache TTL, no effort and no turn or budget limit unless the agent
options `reasoning_effort`, `max_turns`, `max_budget_usd` or `max_thinking_tokens` are given.
Three of these fall back to environment variables when the option is absent
(`CLAUDE_CODE_EFFORT_LEVEL`, `CLAUDE_CODE_MAX_TURNS`, `MAX_THINKING_TOKENS`, resolved by
`apply_env_fallbacks` in `harbor/agents/options.py`), so a variable left set in the shell that
launches Harbor silently changes the run.

### 3.3 Typical token mix of a long agent session

LIVE `[CO]` and `[CC-CO]`, verified 2026-12-05. These are Anthropic's figures, not
measurements from this project.

| Observation | Figure |
| --- | --- |
| Production agent loops on the first-party API, 14 days to 2026-08-23, 303,003 organization-days | Median 84.2 percent of all input tokens read from cache; upper quartile 91.7 percent; top decile 95.9 percent or more for coding |
| Coding requests with 25 or more prior tool calls (six-hour sample) | 92 percent cache read, 7 percent cache write, under 1 percent uncached |
| Anthropic's DeepResearch Bench II runs | 89 to 93 percent of input tokens read from cache |
| Health check | "Below about 80%, look for something breaking the cache." Deep in a task a well-built loop pays full price on under 1 percent of its input. |
| Claude Code `/usage` example in the docs (Sonnet 4.6) | 1.2k input, 5.3k output, 940.0k cache read, 50.0k cache write, 0.55 USD. That is 94.8 percent read, 5.0 percent write and 0.1 percent uncached input; output is 0.5 percent of all tokens. |
| Cost without caching, same token counts | 3.3x on SWE-bench Pro with Opus 5.5, 3.1x with Sonnet 5.5, 1.7x for short Haiku 5.5 sessions (median 4 requests), 7.3x for a small triage agent |
| Output per turn on repository tasks | Median a few hundred tokens; with a 128K cap, 1.7 percent of Fable 5.2 turns exceeded 16,384 tokens and 7 of 17,750 exceeded 64,000 |
| Turns per attempt on that repository-task set | About 130 for Fable 5.2 and about 106 for Fable 5.1 (INFER: 17,750 turns over 133 tasks and 14,331 over 135, as reported in reference 12 of `[CO]`) |
| Cost concentration | On a 20-problem research run, two problems carried 43 percent of the spend |

The same page states the mechanism: "A 40-turn task sends its first turn 40 times, so task
cost grows with roughly the square of turn count. Caching does not stop the resending, but
each resend costs about a tenth as much (a twentieth on Claude Opus 5.5 and Claude Sonnet
5.5, a fortieth on Claude Fable 5.2 ...)."

RAN: the Claude Code example re-priced with the function in Appendix B gives 0.5526 USD,
matching the documented 0.55.

### 3.4 Computing cost from the usage fields of a response

Fields of the `usage` object (LIVE `[MC]`, verified 2026-12-05):

| Field | Meaning |
| --- | --- |
| `input_tokens` | Uncached input only: the tokens after the last cache breakpoint. |
| `cache_creation_input_tokens` | Tokens written to the cache by this request. Equals the sum of the two fields below. |
| `cache_creation.ephemeral_5m_input_tokens` | Tokens written with the 5-minute lifetime. |
| `cache_creation.ephemeral_1h_input_tokens` | Tokens written with the 1-hour lifetime. |
| `cache_read_input_tokens` | Tokens read from the cache. |
| `output_tokens` | All generated tokens, thinking included. "The inclusive, authoritative total used for billing." |
| `output_tokens_details.thinking_tokens` | The part of `output_tokens` spent on reasoning. Informational; do not add it. |
| `server_tool_use.web_search_requests`, `.web_fetch_requests` | Server tool calls made by this request. |
| `service_tier` | `standard`, `priority` or `batch`. |
| `speed` | `standard` or `fast`. |
| `inference_geo` | Where inference ran, for example `global`. |

Total prompt size of a request is
`input_tokens + cache_creation_input_tokens + cache_read_input_tokens`.

Cost of one response (LIVE: this is the method on `[CO]`, "How to price a task"):

```text
cost = input_tokens                               x P_input
     + cache_creation.ephemeral_5m_input_tokens   x P_input x 1.25
     + cache_creation.ephemeral_1h_input_tokens   x P_input x 2
     + cache_read_input_tokens                    x P_cache_read
     + output_tokens                              x P_output
     + server_tool_use.web_search_requests        x 0.01 USD
```

with all token prices per token (table value divided by 1,000,000), and then:

1. Haiku 5.5: choose the price list per request. If
   `input_tokens + cache_creation_input_tokens + cache_read_input_tokens > 100,000`, every term
   of that request, output included, uses the higher list.
2. If `usage.speed` is `"fast"`, use the fast-mode input and output prices; the cache
   multipliers apply to the fast input price.
3. If `usage.inference_geo` is `"us"`, multiply the token terms by 1.1.
4. If `usage.service_tier` is `"batch"`, multiply the token terms by 0.5.
5. Sum over every request of the trial, including subagent, compaction and other side
   requests, and including requests on any other model (price each at its own model's rates).

Details that are easy to get wrong:

* `cache_read_input_tokens` uses the model's own multiplier (0.025x, 0.05x or 0.1x of input),
  so take the cache-read price from the table, do not compute `0.1 x input`.
* When streaming, input-side counts arrive in `message_start` and the final cumulative
  `output_tokens` only in the last `message_delta` `[MC]` `[TS]`.
* When compaction on the server, the advisor tool or server-side fallback is used, some
  tokens appear only in `usage.iterations`; sum that array instead of the top-level totals
  `[CO]` `[RF]`. Claude Code does its own compaction with an ordinary extra request, so this
  should not arise there (INFER).
* If `cache_creation` is absent, price all of `cache_creation_input_tokens` at the 5-minute
  rate (INFER: 5 minutes is the default lifetime). Appendix B does this.
* The token counts "will not match one-to-one with the exact visible content" of the request
  and response `[MC]`. Use the reported counts, never a local tokenizer.

### 3.5 What a cache miss costs

RAN (Appendix B prices): cost of re-writing a whole context once with the 5-minute rate,
against reading it.

| Context size | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 | Fable 5.2 |
| ---: | --- | --- | --- | --- |
| 50,000 tokens | 0.006 vs 0.0005 | 0.125 vs 0.005 | 0.25 vs 0.01 | 0.50 vs 0.01 |
| 150,000 tokens | 0.094 vs 0.0075 | 0.375 vs 0.015 | 0.75 vs 0.03 | 1.50 vs 0.03 |
| 300,000 tokens | 0.188 vs 0.015 | 0.75 vs 0.03 | 1.50 vs 0.06 | 3.00 vs 0.06 |

A write is 12.5x a read on Haiku 5.5, 25x on Opus 5.5 and Sonnet 5.5 and 50x on Fable 5.2
(LIVE `[CO]`). On the two expensive models a handful of misses can cost more than the rest of
the trial. If the pilot shows gaps over 5 minutes, the 1-hour TTL is the documented remedy:
all writes then cost 2x instead of 1.25x (60 percent more per write), and Anthropic's
break-even, measured on Sonnet 5.5 and Opus 5.5 with pauses between 5 minutes and an hour,
is about 1 turn in 30 following such a gap (rule of thumb: use 1 hour once about 1 turn in 20
does) `[CO]`. It changes billing only, not model behavior.

## 4. Measuring actual spend for reconciliation (deliverable d)

Four layers, from most immediate to most authoritative.

### 4.1 Per-response `usage` (immediate, exact token counts)

Every Messages API response carries the fields of section 3.4. With Claude Code in
`--output-format stream-json` each assistant message carries `message.usage`, and the final
`result` event carries the session totals (LIVE `[CC-CT]` `[CC-HL]`):

* `total_cost_usd`: cumulative **client-side estimate**, computed "from a price table bundled
  at build time". It "can drift from what you are actually billed" when prices change or the
  installed version does not know a model. It includes subagent requests.
* `modelUsage`: per model `inputTokens`, `outputTokens`, `cacheReadInputTokens`,
  `cacheCreationInputTokens`, `costUSD` and `costBasis` (`list`, `managed` or `unknown`).
  Includes subagents. This is the field to recompute cost from.
* `usage`: top-level loop only; it excludes subagents and, on an `error_max_budget_usd`
  result, the response that crossed the budget.
* Per-step `output_tokens` on assistant messages is a placeholder taken at `message_start`.
  Read output tokens from the `result` event.
* A crashed or killed session may emit zeroed totals or no `result` event at all.

### 4.2 What Harbor records (RAN, Harbor 0.28.0 source)

* Harbor tees the stream to `claude-code.txt` in the trial's agent log directory and takes the
  **last** `result` event.
* Trial cost resolution (`_resolve_total_cost`): if any `modelUsage` entry has
  `costBasis == "unknown"`, re-price all models with litellm's price table; otherwise use
  `total_cost_usd` (recorded as `cost_source: "claude_code_estimate"`). With no `result`
  event, fall back to pricing each recorded step with litellm (`"litellm_estimate"`), or no
  cost at all if a step cannot be priced.
* The trial result stores `agent_result.n_input_tokens` (which **includes** cache reads and
  cache writes), `n_cache_tokens` (cache reads only), `n_output_tokens`, `cost_usd`,
  `model_usage` and `metadata.cost_source`. Cache-write tokens are not a top-level field, so
  cost cannot be recomputed from the three token totals alone; use `modelUsage` from
  `claude-code.txt` or the per-step metrics.
* The litellm 1.112.2 price table bundled in this repository's virtualenv has entries for
  all four current models and they equal today's live prices, including the Haiku 5.5
  over-100k keys (RAN: `.scratch/cost/litellm_prices.py` with
  `LITELLM_LOCAL_MODEL_COST_MAP=True`). By default litellm fetches a newer table from the
  network at import time; that path was not exercised.
* No job-level cost cap was found in `harbor/models/job/config.py`,
  `harbor/models/trial/config.py` or `harbor/job.py` (a search for budget, cost-limit and
  spend terms returned nothing). The only per-trial cap is the agent option `max_budget_usd`,
  which becomes Claude Code's `--max-budget-usd`.

Known gaps between these local numbers and the bill (LIVE for each mechanism, INFER that they
apply here):

1. A trial killed by a timeout was charged for requests that were in flight `[H-PAY]`, but
   those requests are not in the last `result` event.
2. Step-level fallback pricing may rest on placeholder output-token counts and then
   undercounts output.
3. For Haiku 5.5, session totals cannot reproduce the per-request 100,000-token rule. Whether
   Claude Code's own estimate models that rule is UNVERIFIED.
4. Prices bundled in an old Claude Code or litellm release can be stale.
5. `--max-budget-usd` is checked after each response, so spend can pass the cap by one
   response plus whatever running subagents still spend `[CC-AL]`.

### 4.3 Console (authoritative, manual)

LIVE `[H-CR]` `[RL]` `[H-PAY]`. Visible to the Developer, Billing and Admin roles.

* **Cost page** (`platform.claude.com/spending/cost`, short form `platform.claude.com/cost`):
  spend per model, per workspace and per day, including web search and code execution, with
  CSV export.
* **Usage page** (`platform.claude.com/spending/api-usage`): tokens by model, workspace, API
  key and time down to the minute, rate-limited requests, and charts of uncached ITPM and OTPM
  against the limits with the cache-read share.
* **Billing page** (`platform.claude.com/spending/billing`): credit balance, credit usage,
  expiry dates, auto-reload. For an organization used only for this study, starting balance
  minus current balance is the simplest total (INFER).
* **Rate limits** and **Spend limits** pages: current tier, limits, caps.
* The Console cannot break usage down by individual user. A dedicated API key and workspace
  per study (or per condition) is what makes Console figures attributable.

### 4.4 Usage and Cost Analytics API (authoritative, scriptable)

LIVE `[UA]` `[AK]` `[UL]`, verified 2026-12-05.

* Endpoints: `GET /v1/organizations/analytics/usage` (tokens and request counts) and
  `GET /v1/organizations/analytics/cost` (USD). Beta: send
  `anthropic-beta: analytics-usage-cost-2026-08-24` and an `anthropic-version` header.
  In the Python SDK: `client.beta.organization.analytics.usage.list(...)` and `.cost.list(...)`.
* **Credentials.** A Console Admin API key (`sk-ant-admin01-...`, created by an organization
  admin at `platform.claude.com/keys/admin-keys`) or an OAuth token with the `org:admin` scope.
  An ordinary API key scoped to a workspace does not work, and an Admin key cannot call
  models. **An individual Console account cannot create an Admin API key**; it must first be
  turned into an organization (`platform.claude.com/settings/organization`).
* Usage row fields: `uncached_input_tokens`, `cache_creation.ephemeral_5m_input_tokens`,
  `cache_creation.ephemeral_1h_input_tokens`, `cache_read_input_tokens`, `output_tokens`,
  `total_tokens`, `server_tool_use.web_search_requests`, `requests`.
* Cost row fields: `amount` (after discounts, before credits) and `list_amount`, both decimal
  strings in **cents** with six decimals (`"41280.000000"` is 412.80 USD), `currency`.
  Extra groupings on cost only: `cost_type` (`tokens`, `web_search`, `code_execution`,
  `session_usage`) and `token_type`.
* Group and filter by `model`, `workspace_id`, `api_key_id`, `service_tier`, `context_window`,
  `speed`, `inference_geo`, `product`, `actor` (up to five group dimensions). Time buckets
  `1m`, `1h`, `1d` (`ending_at` required; `1m` spans at most 24 hours). A request spans at
  most 31 days; `starting_at` must be on or after 2026-01-01.
* **Freshness.** "Data typically refreshes within 4 hours of the underlying usage and can take
  up to 24 hours." Each response has `data_refreshed_at`; data after it is missing or partial.
  It cannot serve as a real-time budget guard.
* The legacy endpoints `GET /v1/organizations/usage_report/messages` and
  `GET /v1/organizations/cost_report` (same credentials; the live page shows cURL examples
  only) are fresher for tokens: usage appears "within about 30 minutes", with `1m`, `1h` or
  `1d` buckets, while cost is daily only.
* Claude Code can also export OpenTelemetry metrics such as `claude_code.cost.usage` and
  `claude_code.token.usage` when `CLAUDE_CODE_ENABLE_TELEMETRY=1` and an exporter are set
  `[CC-MON]`. These are the same client-side estimates as `total_cost_usd`.

### 4.5 Suggested reconciliation routine

INFER; none of this costs money.

1. One Console workspace and one API key for the study; nothing else uses them.
2. Record the Billing page balance before the first paid request.
3. After every trial, store the last `result` event (`modelUsage`, `total_cost_usd`) and
   recompute cost per model with Appendix B. Keep a running ledger; this is the real-time
   budget signal.
4. After each batch of trials, wait at least 4 hours (up to 24), then compare the ledger with
   the Console Cost page or `/analytics/cost` filtered to the workspace or key.
5. Explain differences with section 4.2's list before spending more. Treat the Console as
   right.

## 5. Default inference settings that matter for reproducibility (deliverable e)

### 5.1 Messages API defaults per model

LIVE `[TH]` `[EF]` `[M]` `[PC]`, verified 2026-12-05.

| Setting | Fable 5.2 | Opus 5.5 | Sonnet 5.5 | Haiku 5.5 |
| --- | --- | --- | --- | --- |
| `thinking` omitted | adaptive thinking | adaptive thinking | adaptive thinking | adaptive thinking |
| `thinking: {"type": "disabled"}` | 400 error | 400 error | 400 error | thinking off at effort `high` or below; 400 at `xhigh` or `max` |
| Other way to reduce thinking | none (lower effort) | none (lower effort) | `{"type": "between_tools"}` at effort `high` or below turns off up-front thinking | lower effort |
| `{"type": "enabled", "budget_tokens": N}` | 400 error | 400 error | 400 error | 400 error |
| **Default effort when `output_config.effort` is omitted** | **`high`** | **`medium`** | **`high`** | **`medium`** |
| Effort levels accepted | `low`, `medium`, `high`, `xhigh`, `max` | same | same | same |
| Thinking `display` default | `omitted` (thinking text hidden, still billed) | `omitted` | `omitted` | `omitted` |
| `temperature`, `top_p`, `top_k` | non-default values return 400; any value returns 400 on API version `2026-10-21` | same | same | same |
| Context window, max output | 1M, 128K | 1M, 128K | 1M, 128K | 1M, 128K |
| Minimum cacheable prefix | 512 tokens | 512 | 512 | 512 |
| Model ID | pinned snapshot | pinned snapshot | pinned snapshot | pinned snapshot |

Notes:

* "Setting `effort` to the model's default ... produces exactly the same behavior as omitting
  the `effort` parameter entirely" `[EF]`, and it does not invalidate the cache `[PC]`.
* Effort is "a behavioral signal, not a strict token budget" and it affects all output:
  text, tool calls and thinking. Lower effort means fewer and terser tool calls `[EF]`.
* Sampling parameters cannot be set on these models, so there is no `temperature = 0` and no
  seed. Run-to-run variation has to be handled with repeated trials (INFER from `[TH]`).
* "Every Claude model ID is a pinned snapshot, including the dateless IDs used from the 4.6
  generation on" `[M]`. Use the full IDs. Claude Code's aliases (`opus`, `sonnet`, `haiku`,
  `fable`) move to newer models over time `[CC-MC]`.
* Other request defaults: standard speed, global inference geography (unless the workspace
  sets a different `default_inference_geo`), standard service tier.

### 5.2 Claude Code defaults differ from API defaults

LIVE `[CC-MC]`, verified 2026-12-05.

| | Fable 5.2 | Opus 5.5 | Sonnet 5.5 | Haiku 5.5 |
| --- | --- | --- | --- | --- |
| Effort when the API receives none `[EF]` | `high` | `medium` | `high` | `medium` |
| Effort Claude Code sends when nothing is configured | `medium` | `medium` | `medium` | `medium` |

Claude Code resolves effort in this order: the `CLAUDE_CODE_EFFORT_LEVEL` environment
variable, a level picked in the session, the `--effort` flag, settings, then the model
default above. `CLAUDE_CODE_EFFORT_LEVEL=auto` (or `unset`) makes Claude Code send no effort,
so the API default applies. Thinking cannot be turned off in Claude Code on any of the four
models. Harbor's `claude-code` agent passes `--effort` only when its `reasoning_effort` option
has a value, either given explicitly or picked up from a `CLAUDE_CODE_EFFORT_LEVEL` variable
in the launching environment (RAN). The option accepts `low`, `medium`, `high`, `xhigh` and
`max`, not `auto`.

Why this matters for cost, from Anthropic's internal agentic-coding benchmark (370 repository
tasks, plain API agent, cost per attempt, LIVE `[CO]` reference 11):

| Model | `low` | `medium` | `high` | `xhigh` |
| --- | ---: | ---: | ---: | ---: |
| Fable 5.2 | 1.05 | 1.34 | 5.39 | not reported |
| Opus 5.5 | 0.35 | 0.84 | 1.38 | 4.11 |
| Sonnet 5.5 | not reported | 0.16 | 0.33 | not reported |

So "leave effort unset" means `medium` everywhere under Claude Code, but `high` for Fable 5.2
and Sonnet 5.5 if the same models are called through the API directly, a 4.0x and 2.1x
difference in published cost per attempt.

The study must choose one definition of "normal settings" and state it:

* **API default**: Fable 5.2 `high`, Opus 5.5 `medium`, Sonnet 5.5 `high`, Haiku 5.5 `medium`.
* **Harness default**: `medium` for all four under Claude Code.

Either way, write the level explicitly into each run configuration (Harbor option
`reasoning_effort`) and record it with the results. An explicit value equal to the default
behaves identically to omitting it, so this is not a deviation, only documentation.

### 5.3 Other Claude Code behaviors that affect reproducibility and cost

LIVE `[CC-MC]` `[CC-PC]` `[CC-ENV]` unless tagged.

* **Version.** Harbor installs the `latest` Claude Code unless a version is pinned (RAN). The
  system prompt, tool definitions, default effort and the auto-compact window have all
  changed between recent versions (for example auto-compaction at 400,000 instead of 1M
  tokens from v2.1.334; Fable 5.2 needs v2.1.321 or later). Pin the version for the study.
* **Automatic model fallback.** When a safety classifier flags a request, Claude Code re-runs
  it on another model and the session continues there: Fable models and Opus 5.5 fall back to
  Opus 5 (biology) or Opus 4.8 (cybersecurity), Sonnet 5.5 to Sonnet 5 (cybersecurity).
  "Workloads in offensive security or biology ... trigger fallback frequently, often on the
  first request." A fallback changes the model under test, the prices and the cache. Detect
  it by the model names in `modelUsage`. Setting `switchModelsOnFlag` to `false` makes a
  flagged request end with a refusal in non-interactive mode instead of switching.
* **Data retention.** Fable 5.2 "requires 30-day data retention and isn't available under
  legacy zero data retention" unless Anthropic authorizes it `[MF]`. The skill adds that such
  an organization gets a 400 on every Fable request (SKILL).
* **Feature flags.** Harbor sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` (RAN), which also
  turns off feature-flag fetching, and every fresh container is a "first session". Flag-gated
  features are therefore absent in trials; the documented list does not include effort or
  caching behavior.
* **Auto-compaction** at about 367,000 tokens (default window 400,000) bounds context growth.
  For Haiku 5.5 this default lets prompts run far past 100,000 tokens, where every token costs
  5x. Lowering the window to 100,000 (the minimum) would avoid most of that, but it changes
  agent behavior and is a deviation that needs a justification.
* **Web search.** Web searches carry a per-request fee on top of tokens: 0.01 USD per search
  on the API `[P]`, and Claude Code's cost estimate counts web search as a per-request fee
  `[CC-CT]`. Harbor's `disable_web_search` option disallows the WebSearch and WebFetch tools
  (RAN). Whether to allow web access is a design decision with a small cost side.
* **Output cap.** Claude Code picks `max_tokens` per model; `CLAUDE_CODE_MAX_OUTPUT_TOKENS`
  overrides it, and Harbor forwards that variable from the host environment (RAN). The
  per-model default values are UNVERIFIED. Anthropic's guidance is 64,000 for agentic work,
  because a lower cap ends attempts without lowering cost per solved task `[CO]`.

Knobs sorted by what they change:

| Changes billing only | Changes when a trial stops | Changes model behavior |
| --- | --- | --- |
| cache TTL (5 minutes or 1 hour), staggered starts, workspace and key layout, spend limits, auto-reload | `max_budget_usd`, `max_turns`, Harbor timeouts | effort, auto-compact window, output cap, web search on or off, fallback switch, Claude Code version, model ID |

## 6. Worked example (deliverable f)

Everything in this section is a model, not a measurement. The prices are LIVE; the token
profile is ASSUME; the arithmetic is RAN (`.scratch/cost/worked_example.py`, summarized in
Appendix B).

### 6.1 Assumptions

| # | Assumption (every row is ASSUME) | Value |
| --- | --- | --- |
| A1 | Harness | Claude Code in print mode with an API key, one conversation per trial, as Harbor's `claude-code` agent runs it |
| A2 | Caching | Every cache write at the 5-minute rate; the first request writes the fixed prefix; every later request reads everything the previous request contained and writes only what was appended; no cache miss, no compaction |
| A3 | Fixed prefix P0 (system prompt, tool definitions, environment text, task instruction) | 20,000 tokens. Not verified for the current Claude Code version; measure it as `cache_creation_input_tokens` of the first request |
| A4 | Tokens appended per request | The previous response's output (thinking included, since the current models keep it in context) plus the tool result: g = o + r |
| A5 | Uncached input per request | 50 tokens |
| A6 | Token profile is the same for every model | In reality stronger models and higher effort take more turns and think more (section 5.2) |
| A7 | No web search, no subagents, no retries, no refusals or fallback, no fast mode, global inference geography, synchronous requests | |
| A8 | Reserve | 15 percent of the budget (30 USD) held back for the pilot, re-runs, cache misses and estimate error, leaving 170 USD |
| A9 | List prices, no tax | Taxes on credit purchases are outside this model |

Three trial sizes:

| Scenario (ASSUME) | Model requests N | Tool result r per request | Output o per request | Context at the end |
| --- | ---: | ---: | ---: | ---: |
| S, short | 15 | 900 | 300 | 38,000 |
| M, medium | 50 | 1,500 | 500 | 120,000 |
| L, long | 150 | 1,400 | 600 | 320,000 |

Resulting token totals (RAN):

| Scenario | Uncached input | Cache writes | Cache reads | Output | Input mix (read / write / uncached) |
| --- | ---: | ---: | ---: | ---: | --- |
| S | 750 | 36,800 | 389,200 | 4,500 | 91.2% / 8.6% / 0.2% |
| M | 2,500 | 118,000 | 3,332,000 | 25,000 | 96.5% / 3.4% / 0.1% |
| L | 7,500 | 318,000 | 25,032,000 | 90,000 | 98.7% / 1.3% / 0.03% |

The read shares are at or above the top of Anthropic's production range (section 3.3)
because the model assumes zero cache misses. Real trials will be somewhat worse.

In closed form, with N requests:
`cache reads = (N-1) x P0 + g x (N-1)(N-2)/2`, `cache writes = P0 + (N-1) x g`,
`output = N x o`. The quadratic term is why long trials are expensive.

### 6.2 Cost of one trial

The three tiers are Haiku 5.5, Sonnet 5.5 and Opus 5.5; Fable 5.2 is added as the frontier
tier above them. RAN, USD per trial at list prices:

| Scenario | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 | Fable 5.2 |
| --- | ---: | ---: | ---: | ---: |
| S, short | 0.011 | 0.18 | 0.35 | 0.63 |
| M, medium | 0.12 | 0.88 | 1.77 | 2.87 |
| L, long | 1.49 | 4.21 | 8.43 | 11.85 |
| Same token counts without caching (S / M / L) | 0.04 / 0.80 / 11.9 | 0.90 / 7.2 / 51.6 | 1.80 / 14.3 / 103 | 3.59 / 28.6 / 206 |

Composition of scenario M (RAN):

| Component | Sonnet 5.5 | Opus 5.5 | Fable 5.2 |
| --- | ---: | ---: | ---: |
| Cache reads, 3,332,000 tokens | 0.33 | 0.67 | 0.67 |
| Cache writes, 118,000 tokens | 0.30 | 0.59 | 1.18 |
| Output, 25,000 tokens | 0.25 | 0.50 | 1.00 |
| Uncached input, 2,500 tokens | 0.005 | 0.01 | 0.02 |
| Total | 0.88 | 1.77 | 2.87 |

Haiku 5.5 note: in M, 10 of the 50 requests have a prompt over 100,000 tokens, and in L,
110 of 150. That makes M 2.0x and L 4.4x more expensive than the base price list alone would
(RAN).

### 6.3 What 200 USD buys

RAN. Whole trials of one model and one size; the second number keeps the 15 percent reserve.

| Scenario | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 | Fable 5.2 |
| --- | ---: | ---: | ---: | ---: |
| S, short | 18,489 / 15,716 | 1,127 / 958 | 563 / 479 | 316 / 269 |
| M, medium | 1,615 / 1,372 | 226 / 192 | 113 / 96 | 69 / 59 |
| L, long | 134 / 114 | 47 / 40 | 23 / 20 | 16 / 14 |

A balanced design costs the sum of the columns it uses. At M sizes, one task run once on
Haiku, Sonnet and Opus costs 0.12 + 0.88 + 1.77 = 2.77 USD, so 170 USD covers 61 such triples
(for example 20 tasks x 3 repeats). Adding Fable 5.2 makes it 5.64 USD per quadruple, or 30
quadruples (10 tasks x 3 repeats).

### 6.4 Sensitivity

RAN, scenario M with one change at a time, USD per trial:

| Variant | Haiku 5.5 | Sonnet 5.5 | Opus 5.5 | Fable 5.2 |
| --- | ---: | ---: | ---: | ---: |
| Baseline M | 0.12 | 0.88 | 1.77 | 2.87 |
| Prefix 12,000 instead of 20,000 | 0.09 | 0.82 | 1.65 | 2.71 |
| Prefix 30,000 | 0.16 | 0.96 | 1.91 | 3.06 |
| Output doubled (1,000 per request) | 0.23 | 1.25 | 2.51 | 4.23 |
| Tool results doubled (3,000 per request) | 0.32 | 1.24 | 2.49 | 3.95 |
| Requests doubled (N = 100) | 0.67 | 2.22 | 4.45 | 6.56 |

Doubling the number of requests multiplies cost by about 2.3 to 2.5 on the three larger
models (5.4x on Haiku because of its price step). One cache miss in the middle of an M trial
(about 70,000 tokens of context) adds roughly 0.17 USD on Sonnet 5.5, 0.34 on Opus 5.5 and
0.69 on Fable 5.2 (write minus read at that size). Reading the 20,000-token prefix from
another trial's cache instead of writing it would save 0.002, 0.048, 0.096 and 0.196 USD per
trial on Haiku, Sonnet, Opus and Fable.

### 6.5 Anchors: Anthropic's published costs per attempt

LIVE `[CO]`, verified 2026-12-05. These are Anthropic-internal runs, "directional, not
guarantees", mostly with a plain API agent or Managed Agents rather than Claude Code, priced
from the runs' recorded token usage at list prices with 5-minute caching. Trial counts are
`200 / cost`, rounded down (RAN).

| Published measurement | USD per attempt | Trials per 200 USD |
| --- | ---: | ---: |
| Haiku 5.5 `medium`, Managed Agents task set, median 4 requests per session | about 0.011 | 18,181 |
| Sonnet 5.5 `medium`, internal agentic-coding benchmark | 0.16 | 1,250 |
| Opus 5.5 `medium`, SWE-bench Pro subset (per task) | 0.21 | 952 |
| Sonnet 5.5 `high`, internal agentic-coding benchmark | 0.33 | 606 |
| Opus 5.5 `low`, internal agentic-coding benchmark | 0.35 | 571 |
| Opus 5.5 `medium`, internal agentic-coding benchmark | 0.84 | 238 |
| Fable 5.2 `low`, internal agentic-coding benchmark | 1.05 | 190 |
| Fable 5.2 `medium`, internal agentic-coding benchmark | 1.34 | 149 |
| Opus 5.5 `high`, internal agentic-coding benchmark | 1.38 | 144 |
| Opus 5.5 `medium`, internal repository-task set, 64,000-token cap | about 4 | 50 |
| Opus 5.5 `xhigh`, internal agentic-coding benchmark | 4.11 | 48 |
| Fable 5.2 `high`, internal agentic-coding benchmark | 5.39 | 37 |
| Opus 4.7, 4.8 and 5 at `high`, Terminal-Bench 3 on Managed Agents (5 / 25 prices, time limits 2.5x the benchmark's own) | 8 to 15 | 13 to 25 |
| Fable 5.2 `high`, internal repository-task set, 64,000-token cap | about 19 | 10 |

Also published, per solved task on the SWE-bench Pro subset: Sonnet 5.5 `high` 0.11,
Opus 5.5 `low` 0.12 and `medium` 0.22, Fable 5.2 `low` 0.39 and `high` 1.39.

How the model compares: the S to L envelope brackets every published figure except the most
expensive one (Fable 5.2 at `high` on long repository tasks, about 19 USD, above L's 11.85).
At equal effort the model's Fable-to-Opus ratio for M (1.62) matches the published ratio at
`medium` (1.34 / 0.84 = 1.60). At API-default effort the published ratio is 6.4
(5.39 / 0.84), which the equal-token assumption A6 cannot reproduce.

### 6.6 Reading the result

* The per-trial cost of this project's tasks is unknown within two orders of magnitude until
  it is measured. Plan a pilot first: 2 or 3 tasks per model at the intended settings, with a
  per-trial `max_budget_usd`. Under the M assumptions such a pilot costs roughly 11 to 17 USD
  for all four models together (5.64 USD per task); under L it could reach about 80 USD
  (25.98 USD per task), which is why the cap matters (INFER).
* From the pilot, read N, P0, the appended tokens per request, output per request, the
  cache-read share and the number of cache misses, and re-run the model with those values.
* Cost per trial is heavy-tailed `[CO]`. Size the budget on the 90th percentile of pilot
  trials, not the mean, and cap each trial.
* The cheapest ways to stretch 200 USD that do not change model behavior: avoid cache misses
  (1-hour TTL if long commands are common), stagger starts, never re-run finished trials,
  keep failed-trial retries off unless needed. The largest lever that does change behavior
  is effort (section 5.2).

## 7. Not verified, and what is needed from the account owner

Not verified (no account access and no paid call was allowed):

1. The usage tier, actual rate limits and spend cap of the organization that holds the
   200 USD. Evaluation-tier limits and any Evaluation-tier spend cap are not published.
2. Whether the 200 USD is purchased credit (expires one year after purchase) or the Ultra
   plan's monthly API credit (200 USD per billing cycle, no rollover). The plan credit covers
   `claude -p` with an API key but expires at the end of the billing cycle.
3. Whether auto-reload is off.
4. The real size of Claude Code's fixed prefix (system prompt plus tool definitions) for the
   version the study will pin, and the real turn counts, tool-result sizes and output per turn
   of this project's tasks.
5. Whether separate Harbor trials actually share a cached prefix.
6. Whether Claude Code sends effort `medium` by default in Harbor's headless, flag-less
   container sessions exactly as documented for interactive use. Setting effort explicitly
   removes the question.
7. Whether Claude Code's `total_cost_usd` applies the Haiku 5.5 over-100,000-token prices.
8. The HTTP status returned when the credit balance is exhausted.
9. Claude Code's per-model default `max_tokens`.
10. The ramp-limit step and starting amount for each model.
11. The network-fetched litellm price table (only the bundled table was checked).
12. The one statement tagged SKILL (a zero-data-retention organization gets a 400 on Fable
    requests).
13. Claude Code's default auto-compact window inside a Harbor container (documented as
    400,000 tokens from v2.1.334).

Needed before the main run:

1. Console Rate limits page: tier name and the RPM, ITPM and OTPM for each model to be used.
2. Console Billing page: credit type, expiry date, auto-reload state.
3. A decision on what "normal settings" means for effort (API default or harness default).
4. A decision on web search (on or off) and on the cache TTL.
5. A pinned Claude Code version.
6. A dedicated workspace and API key, a workspace spend limit, and, if scripted
   reconciliation is wanted, an organization with an Admin API key.
7. Approval for a small paid pilot with a per-trial cost cap.

## Appendix A. Sources

All fetched on 2026-12-05 with HTTP 200. For `platform.claude.com/docs` and
`code.claude.com/docs` the Markdown rendering was fetched (the same URL with `.md` appended).
The docs MCP server that the skill recommends was not available in this session, so the
documented fallback (`curl`) was used. The Help Center article URLs were located with a web
search restricted to official domains and then fetched directly. Raw copies are in
`.scratch/cost/live/` (gitignored, not durable).

| Key | Page | URL |
| --- | --- | --- |
| `[P]` | Pricing | https://platform.claude.com/docs/en/about-claude/pricing |
| `[CP]` | Public pricing page | https://claude.com/pricing |
| `[M]` | Models overview | https://platform.claude.com/docs/en/about-claude/models/overview |
| `[MF]` | Claude Fable 5.2 | https://platform.claude.com/docs/en/models/fable-5-2/overview |
| `[MO]` | Claude Opus 5.5 | https://platform.claude.com/docs/en/models/opus-5-5/overview |
| `[MS]` | Claude Sonnet 5.5 | https://platform.claude.com/docs/en/models/sonnet-5-5/overview |
| `[MH]` | Claude Haiku 5.5 | https://platform.claude.com/docs/en/models/haiku-5-5/overview |
| `[RL]` | Rate limits | https://platform.claude.com/docs/en/api/rate-limits |
| `[PC]` | Prompt caching | https://platform.claude.com/docs/en/build-with-claude/prompt-caching |
| `[BP]` | Batch processing | https://platform.claude.com/docs/en/build-with-claude/batch-processing |
| `[FM]` | Fast mode | https://platform.claude.com/docs/en/build-with-claude/fast-mode |
| `[EF]` | Effort | https://platform.claude.com/docs/en/build-with-claude/effort |
| `[TH]` | Thinking | https://platform.claude.com/docs/en/build-with-claude/thinking |
| `[TS]` | Steering thinking and cost | https://platform.claude.com/docs/en/build-with-claude/thinking-steering-and-cost |
| `[MC]` | Create a Message (API reference) | https://platform.claude.com/docs/en/api/messages/create |
| `[ER]` | Errors | https://platform.claude.com/docs/en/api/errors |
| `[CO]` | Optimizing for cost and intelligence | https://platform.claude.com/docs/en/about-claude/models/optimizing-for-cost-and-intelligence |
| `[TC]` | Token counting | https://platform.claude.com/docs/en/build-with-claude/token-counting |
| `[CW]` | Context windows | https://platform.claude.com/docs/en/build-with-claude/context-windows |
| `[RN]` | Release notes | https://platform.claude.com/docs/en/release-notes/overview |
| `[UA]` | Usage and Cost Analytics API | https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api |
| `[UL]` | Usage and Cost API (legacy) | https://platform.claude.com/docs/en/manage-claude/usage-cost-api |
| `[AK]` | Admin API keys and tokens | https://platform.claude.com/docs/en/manage-claude/admin-api-keys |
| `[RA]` | Rate Limits API | https://platform.claude.com/docs/en/manage-claude/rate-limits-api |
| `[WS]` | Workspaces | https://platform.claude.com/docs/en/manage-claude/workspaces |
| `[SL]` | Spend Limits API | https://platform.claude.com/docs/en/manage-claude/spend-limits-api |
| `[ST]` | Service tiers | https://platform.claude.com/docs/en/api/service-tiers |
| `[SC]` | API credits for Max, Ultra, and Team plans | https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers |
| `[RF]` | Refusals and fallback | https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback |
| `[CC-PC]` | Claude Code: prompt caching | https://code.claude.com/docs/en/prompt-caching |
| `[CC-CO]` | Claude Code: manage costs | https://code.claude.com/docs/en/costs |
| `[CC-MC]` | Claude Code: model configuration | https://code.claude.com/docs/en/model-config |
| `[CC-HL]` | Claude Code: run programmatically | https://code.claude.com/docs/en/headless |
| `[CC-ENV]` | Claude Code: environment variables | https://code.claude.com/docs/en/env-vars |
| `[CC-CT]` | Agent SDK: track cost and usage | https://code.claude.com/docs/en/agent-sdk/cost-tracking |
| `[CC-AL]` | Agent SDK: agent loop (budget headroom) | https://code.claude.com/docs/en/agent-sdk/agent-loop |
| `[CC-MON]` | Claude Code: monitoring | https://code.claude.com/docs/en/monitoring-usage |
| `[H-PAY]` | Help Center: How do I pay for my Claude API usage? | https://support.claude.com/en/articles/8977456-how-do-i-pay-for-my-claude-api-usage |
| `[H-MC]` | Help Center: Monthly API credits for Max, Ultra, and Team plans | https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans |
| `[H-RL]` | Help Center: Our approach to rate limits for the Claude API | https://support.claude.com/en/articles/8243635-our-approach-to-rate-limits-for-the-claude-api |
| `[H-HL]` | Help Center: How can I get higher rate limits on the Claude API? | https://support.claude.com/en/articles/10366389-how-can-i-get-higher-rate-limits-on-the-claude-api |
| `[H-CR]` | Help Center: Cost and usage reporting in the Claude Console | https://support.claude.com/en/articles/9534590-cost-and-usage-reporting-in-the-claude-console |

Local references read: the bundled `claude-api` skill of Claude Code 2.1.337 (`SKILL.md`
content as delivered by the skill loader, and `shared/models.md`, `prompt-caching.md`,
`cost-optimization.md`, `token-counting.md`, `live-sources.md`, `admin-api.md`,
`error-codes.md`, `agent-design.md`), and the Harbor 0.28.0 source in `.venv`
(`harbor/agents/installed/claude_code.py`, `harbor/models/agent/context.py`,
`harbor/models/trial/result.py`, `harbor/models/job/config.py`).

## Appendix B. Cost function

Tested copy: `.scratch/cost/usage_cost.py` (RAN: its checks reproduce the 0.348 USD token
cost of the pricing page's Opus 5.5 example and the 0.80 and 0.02 USD figures for writing
and reading 100,000 tokens on Opus 5.5 from `[CO]`). Prices are the LIVE values of
section 1.1.

```python
MTOK = 1_000_000

# (input, cache_read, output) in USD per million tokens, read on 2026-12-05.
# Cache writes are 1.25x (5 minute) and 2x (1 hour) the input price.
PRICES = {
    "claude-fable-5-2": (8.00, 0.20, 40.00),
    "claude-opus-5-5": (4.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.01, 0.50),
}
# Haiku 5.5 uses this list for any request whose prompt is over 100,000 tokens.
HAIKU_5_5_LONG = (0.50, 0.05, 2.50)
HAIKU_5_5_THRESHOLD = 100_000
FAST = {"claude-fable-5-2": (16.00, 80.00), "claude-opus-5-5": (8.00, 40.00)}
WEB_SEARCH_USD = 10.00 / 1000


def request_cost(model, usage):
    """List-price cost in USD of one Messages API response, from its usage object."""
    uncached = usage.get("input_tokens") or 0
    read = usage.get("cache_read_input_tokens") or 0
    written = usage.get("cache_creation_input_tokens") or 0
    split = usage.get("cache_creation") or {}
    write_1h = split.get("ephemeral_1h_input_tokens") or 0
    write_5m = written - write_1h  # anything not reported as 1-hour is a 5-minute write
    output = usage.get("output_tokens") or 0  # includes thinking tokens

    p_in, p_read, p_out = PRICES[model]
    if model == "claude-haiku-5-5" and uncached + read + written > HAIKU_5_5_THRESHOLD:
        p_in, p_read, p_out = HAIKU_5_5_LONG
    if usage.get("speed") == "fast":
        read_multiplier = p_read / p_in
        p_in, p_out = FAST[model]
        p_read = p_in * read_multiplier

    tokens = (
        uncached * p_in
        + write_5m * p_in * 1.25
        + write_1h * p_in * 2.0
        + read * p_read
        + output * p_out
    ) / MTOK
    if usage.get("inference_geo") == "us":
        tokens *= 1.1
    if usage.get("service_tier") == "batch":
        tokens *= 0.5
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests") or 0
    return tokens + searches * WEB_SEARCH_USD
```

The agent-loop model of section 6 applies this per request with, for request k of N:
uncached input 50, cache read `0 if k == 1 else P0 + (k - 2) * g`, cache write
`P0 if k == 1 else g`, output `o`, where `g = r + o`.
