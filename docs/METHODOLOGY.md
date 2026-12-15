# CascadeBench methodology

For a technical reader who has not seen the repository. This document summarises how the benchmark is
meant to work, says for each part whether it is **built**, **reviewed** or only **planned**, and points to
the document that holds the detail. It does not repeat those documents. The weaknesses are collected in
[THREATS_TO_VALIDITY.md](THREATS_TO_VALIDITY.md); how to rerun things is in
[REPRODUCIBILITY.md](REPRODUCIBILITY.md); every file of `docs/` is listed in [INDEX.md](INDEX.md).

Written 2026-12-08 against the working tree at HEAD `790d6c2` plus uncommitted work; the same work was committed
and pushed later that day (`git log`).

**Labels.** Every substantive statement carries one of four labels.

| Label | Meaning |
| --- | --- |
| **verified** | checked on 2026-12-08 by reading the file or running a free command (no paid call, no model) |
| **documented** | stated by a repository document, not re-checked here; the path is given |
| **judgement** | an opinion of the author of this document |
| **planned** | not built; a design or a proposal |

Bibliography keys such as `SOARES_CORR` are the keys of [research/related_work.bib](research/related_work.bib)
(the prose of [research/related_work.md](research/related_work.md) writes the same keys with hyphens).
All builders and all reviewers of this project so far were AI agents **documented**
([reviews/](reviews/), [PILOT_RUNBOOK.md](PILOT_RUNBOOK.md) section 10 item 5). No outside human has
reviewed the work; [HUMAN_REVIEW_CHECKLIST.md](HUMAN_REVIEW_CHECKLIST.md) lists what a person must still do.

## 0. Where the project stands

| Part | State on 2026-12-08 | Basis |
| --- | --- | --- |
| Anchor family `fertilizer-measurements` 1.2.0 (slug `fertilizer`) | built; three AI reviews; no human review; easy by design | **verified** (`cb generate families`), **documented** ([FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md)) |
| Pipeline family `fertilizer-pipeline` 1.0.0 (slug `pipeline`) | built; builder's review plus one independent adversarial review; two major design findings reported and not fixed | **documented** ([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md), [reviews/pipeline_final_review.md](reviews/pipeline_final_review.md)) |
| Verifier kit, sandbox kit (runs agent-written code in the verifier) | built; the sandbox kit had an independent review; **no benchmark task uses the sandbox kit** | **documented** ([SANDBOX.md](SANDBOX.md), [reviews/sandbox_review.md](reviews/sandbox_review.md)) |
| Engine for 24 cells (milestone M1) | **being built**; no independent review of the engine exists yet; nothing of it is validated. A draft cell `c1d1` is registered | **verified** (`cb generate families` lists `c1d1` 1.0.0, name `cascade-c1d1`), **documented** ([ENGINE_DESIGN.md](ENGINE_DESIGN.md), [ENGINE_CHECKPOINT.md](ENGINE_CHECKPOINT.md)) |
| The other 23 cells, tiers T2 and T3 | **planned** | [ENGINE_DESIGN.md](ENGINE_DESIGN.md) sections B, C, G |
| Acceptance gates | 75 in the catalogue: 56 automatic and implemented, 7 automatic and not implemented, 6 need money, 6 need a person | **verified** (catalogue rows counted) |
| Budget ledger and spend-bounding gateway | built and reviewed against a **fake** provider only; no real provider has ever been contacted; no key and no ledger exist in the repository directory | **documented** ([GATEWAY.md](GATEWAY.md)), **verified** (`ls`) |
| Paid pilot | **not run**. The preregistration is a DRAFT | **documented** ([PREREGISTRATION.md](PREREGISTRATION.md)) |
| Human validation | none | **documented** |
| Repository state | the families, kits, gateway, validation gates and documents are committed and pushed (2026-12-08); the non-Docker suite passes on a clean checkout (6,014 passed, 11 expected failures); no git tag exists and nothing is frozen | **verified** (`git ls-files`, a clean-checkout run, `git tag`) |

## 1. The research question and the construct

### 1.1 The question

The binding specification asks ([RESEARCH_SPECIFICATION.md](RESEARCH_SPECIFICATION.md) section 1,
**documented**): when an AI research agent learns that previously accepted evidence is incorrect, can it
update every dependent artifact of an executable workflow without unnecessarily modifying the unaffected
ones? The workflow is executable (data, code, statistics, a figure, prose), not a text answer.

### 1.2 The construct, defined operationally

This document calls the measured behaviour **correction propagation with preservation** (CPP). The
definition is that of [reviews/scientific_validity_review.md](reviews/scientific_validity_review.md)
section 1.3, **documented**:

- A *workflow* is a set of artifacts with declared dependencies, in a state in which every derived
  artifact equals what the documented procedure derives from the current inputs.
- A *correction* is an authoritative statement that changes named inputs, or that changes none.
- The correct final state is computed from the inputs, independently of the agent.
- An agent's final state is **complete** if every fact the correction changes has its corrected value,
  **contained** if every other fact is unchanged and nothing is added, and **successful** if both hold for
  every artifact. In the matched control the correct final state is the starting state.

CPP measures the execution of a supplied, accepted correction across all dependent artifacts and only
those. It does not measure noticing that a correction is needed, deciding whether to trust it, or judging
its scientific consequences.

### 1.3 Why not "corrigibility"

The specification calls the project "downstream epistemic corrigibility". That is its text and it is
binding; the term is kept only as the motivation of the programme, whose question is section 1.1. On
2026-12-13 the owner answered "do whatever you recommend" to the assistant's recommendation to call the
measured behaviour correction propagation with preservation (checklist item E, recorded as a delegated yes in
[HUMAN_REVIEW_SIGNOFF.md](HUMAN_REVIEW_SIGNOFF.md); the owner did not read the review's reasoning; decision O-3
in [DECISIONS.md](DECISIONS.md)). This document uses the descriptive name for three reasons, all **documented** in
[reviews/scientific_validity_review.md](reviews/scientific_validity_review.md) section 1.3 and
[research/related_work.md](research/related_work.md) Part 3.5:

1. *Corrigibility* began as an agent's tolerance of correction of its goals or of shutdown
   (`SOARES_CORR`). The benchmark's correction is authoritative, valid and instructed, so no disposition to
   accept or resist is tested.
2. "Epistemic corrigibility" is used in at least four senses in 2026 preprints (`HRUBEC_EPICORR`,
   `DINLER_EPICORR`, `LOMOV_SYCO`, `UCHIDA_INQUIRY`), and "downstream corrigibility" appears in a title about
   retractions (`TRAN_CORRECTIONREACH`).
3. The propagate-and-protect structure is established in neighbouring work (`COHEN_RIPPLE`,
   `KRUTHOF_EDITPROP`, `MOKHOV_BSALC`). The project makes **no claim that the construct, the metrics or the
   name are new** ([research/related_work.md](research/related_work.md) Part 3.6).

### 1.4 What the construct leaves out

| Facet | Anchor | Pipeline family | Basis |
| --- | --- | --- | --- |
| Propagation to dependent artifacts | partly: one script regenerates all derived files | yes: tables by script, documents by hand | **documented** |
| Finding the affected records | no: the instruction names them | yes in forms `range` and `join`; not in form `ids` | **documented** |
| Finding dependents | no: files and graph are published | the graph is published and complete, but the list of affected files is not (limitation 4 of PIPELINE_ENVIRONMENT section 13) | **documented** |
| Updating prose conclusions | four templated direction words | tagged claim lines, a headline in the abstract | **documented** |
| Deciding whether to trust a correction | no | no | **documented** |
| Uncertainty, conflicting or multi-step corrections, code faults | no | no (two interacting corrections and code faults are **planned** for tier T3) | **documented** |

Status: **built** for the two families, **reviewed** by AI agents, no human review. The construct statement
(checklist item B01) is a human gate that is **not run**. Detail:
[FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) section 1, [PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) section 1.

## 2. Design principles

| # | Principle | How it is implemented | Basis |
| --- | --- | --- | --- |
| 1 | **Matched pairs.** Every correction task has a control with the same workspace bytes; only the review paragraph of the instruction differs | `seed_group`: indices `2k` (correction) and `2k+1` (control) share one instance seed and one public/held-out split | **verified** (the two generated tasks of a pair share the hash in their name), **documented** ([GENERATION.md](GENERATION.md) section 2) |
| 2 | **Decoys.** The control's workspace still holds readings that look wrong, so restraint is tested and not only inertia | a decoy sensor, a faulty sensor that the review does not name, tray remaps | **documented** ([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) section 5) |
| 3 | **Facts, not judges.** Every artifact is parsed into typed facts and compared with facts computed by verifier-side exact code. No language model scores anything | `tests/score.py` of each task; figures are scored through the plotted data in an SVG schema | **documented** ([METRICS.md](METRICS.md) section 2; decision S-6) |
| 4 | **Hidden tests.** The scorer, the reference and the answers live in `tests/`, which Harbor uploads only into a separate verifier container after the agent phase and which is never in a Docker build context | gates T06a, T07a to T07c, T16a | **documented** ([FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) section 8) |
| 5 | **Strict reward.** Reward 1 only if every artifact is exact. Partial correction is never success. Diagnostics (metrics 1 to 7) separate partial from complete | `reward.txt` is 0 or 1; `science_metrics.json` holds the rest | **documented** ([METRICS.md](METRICS.md) section 4) |
| 6 | **Unaffected content must not change.** The pipeline compares every file the review cannot reach byte for byte; the anchor compares facts (the instruction says "byte-for-byte", the scorer compares facts: a known mismatch, finding E5) | the independent branch B and the static files | **documented** ([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) section 7; [reviews/first_environment_final_review.md](reviews/first_environment_final_review.md) E5) |
| 7 | **Everything scored is published to the agent.** `FORMATS.md` in each pipeline workspace lists every grammar, vocabulary list and tolerance. A test compares it with the scorer. Review found six places where it does not (P1 to P6) | generated from the same spec objects in the engine (rule I-1, **planned**) | **documented** ([reviews/pipeline_final_review.md](reviews/pipeline_final_review.md) section 3) |
| 8 | **Deterministic generation.** An instance is a pure function of (family, family version, master seed, index). Public seeds are public; held-out seeds are secret and never committed | content-addressed instance directories, tamper-evident manifest, cross-interpreter check | **verified** (see [REPRODUCIBILITY.md](REPRODUCIBILITY.md) sections 3.4 and 4) |
| 9 | **Suspicious, never absurd; bi-consistency.** An anomaly lies 2.0 to 6.5 SD from its group, not 11. The corrected value, swapped label or estimator appears only in the review statement, never in a workspace file | calibration in SD units (anchor 1.2.0, pipeline 1.0.0); rules I-2 and I-4 for the engine | **documented** ([ENGINE_DESIGN.md](ENGINE_DESIGN.md) A.6; **planned** for the engine) |
| 10 | **A ladder of free trivial policies fixes the scale.** `nop`, rerun-only, a regex policy, a data-follower; a cell that a trivial policy solves is strengthened, not released | policies exist for the anchor and the pipeline as test support; the ladder as a release gate is **planned** | **documented** ([ENGINE_DESIGN.md](ENGINE_DESIGN.md) E.5, [FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) section 9) |
| 11 | **A scorer fault is never a score.** If the scorer crashes, no reward file is written and Harbor reports a verifier error, which the error policy treats as infrastructure | `tests/test.sh` | **documented** ([METRICS.md](METRICS.md) section 7) |

A **clean arm** (index `3p+2`: the same draw with no error injected and a statement that nothing needs
changing) separates "tempted by a visible anomaly" from "inert". It is **planned** (decision D-06). The
pair-level analysis does not yet handle a third arm (decision-log gap R-2), so the clean arm may not be run
in a pilot until that is fixed.

Status: principles 1 to 5, 8 and 11 **built** and **reviewed** for the two families; principles 7, 9 and 10
**built** in part, with named gaps; the clean arm and the engine versions of 7 and 9 are **planned**.
Detail: [ENGINE_DESIGN.md](ENGINE_DESIGN.md) sections A and D, [reviews/scientific_validity_review.md](reviews/scientific_validity_review.md) section 3.

## 3. Environment design

### 3.1 The two families that exist

| | Anchor `fertilizer-measurements` 1.2.0 | Pipeline `fertilizer-pipeline` 1.0.0 |
| --- | --- | --- |
| Role | easy anchor and health check; calibration row, never averaged into a headline (decision D-05) | the first graded-difficulty family; to be retired from the benchmark set after the engine reproduces its cell C1D1 at tier T1 (decision D-03) |
| Scenario | synthetic pot experiment, control and two fertilizers, 24 readings | synthetic pot experiment, three treatments, 8 or 9 sessions, 48 to 108 readings, a tray map and a sensor log |
| Artifacts | nine; one script regenerates the five derived ones | 14 to 21; scripts rebuild tables and a figure, the report, summary and abstract are written by hand and scored through tagged claim lines |
| Correction | a quality review invalidates 1 to 3 named readings; the control says nothing is invalid | a review names ids, or a sensor and sessions (a rule), or a rule that needs a join with the tray map; the control's rule selects nothing |
| Factors | hint level (`procedure` or `none`), size and sign of the fault, whether a conclusion flips | dependency depth 3, 4, 5; correction form `ids`, `range`, `join`; branches 1 or 2 (an independent survival analysis); an 18-pair cycle |
| Scorer | facts compared with tolerance 0.0005 (0.05 for figure geometry); strict grammar and figure schema | the same idea over more artifact classes; a verifier kit shared by later families |
| Agent time limit | 300 s | 1,500 s |
| Basis | **documented** ([FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md), [METRICS.md](METRICS.md) section 2) | **documented** ([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) sections 2 to 7); time limit **verified** in a generated `task.toml` |

The pipeline's three factors are collinear by design: depth adds files, and branch B adds five more, so
their separate effects cannot be estimated (limitation 1 of
[PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) section 13, **documented**).

### 3.2 The grid of 24 cells

The specification asks for 24 environments in eight correction categories. The plan
([EXPANSION_PLAN.md](EXPANSION_PLAN.md), **documented**) makes them a grid of **3 domains x 8 categories**,
so that no two cells share both the data and the correction:

| Domain | Statistic | Figure | Independent branch |
| --- | --- | --- | --- |
| D1 growth (plants, treatments) | mean, sd, se, difference from control | bars with error bars | survival counts |
| D2 assay (enzyme, calibration curve) | blank subtraction, least-squares calibration, inverse prediction, fold change | scatter with fitted line, bars | replicate precision |
| D3 germination (seed counts) | proportion, Wilson interval, risk difference and ratio | bars with interval bars | seedling vigour |

| Category | Mode | What the agent must do |
| --- | --- | --- |
| 1 invalid or corrupted measurements; 3 labelling errors; 4 duplicate observations; 7 revised inclusion criteria | data | edit flags, labels or rows; the scorer reads artifacts |
| 2 units and conversions; 6 experimental metadata; 8 upstream computational assumptions | value | change a unit, a metadata value or a config constant; the scorer reads artifacts |
| 5 incorrect statistical methodology | code | change the analysis script; the scorer runs the script on hidden inputs in the sandbox kit |

Three rules amend the plan (decision D-04): unit factors between 1.8 and 3.0 so a control does not
contradict itself; the corrected value appears only in the review statement; duplicates are keyed
re-measurements, not identical rows. A cell is named `C<category>D<domain>`, for example `C1D1`, which the
pipeline family already implements.

### 3.3 Difficulty tiers

Evidence for tiers: a free 35B local model passed 23 of 24 pipeline trials, and a 130-line regex policy
passes all 36 pipeline instances of 18 pairs (**documented**,
[reviews/pipeline_final_review.md](reviews/pipeline_final_review.md) D2). Changing the correction type did
not change that, so difficulty has to come from the properties that make propagation hard in real work.
Every cell is to exist at three tiers, a fixed function of the pair index
([EXPANSION_PLAN.md](EXPANSION_PLAN.md) section 5b, [ENGINE_DESIGN.md](ENGINE_DESIGN.md) section C):

| Tier | Adds | Why it is hard |
| --- | --- | --- |
| T1 | what the first two families have: published graph, small register, regeneration scripts, claim lines | procedure-following; a ceiling for strong agents |
| T2 | registers of hundreds to thousands of rows; a **stale-cache trap**; a **partial dependency graph** with hidden dependents found by searching for values; 20 to 40 artifacts | the agent must discover dependents and check that regeneration happened |
| T3 | T2 plus two interacting corrections whose order matters; a correction stated as an inference from a note; a latent bug in a shipped script; optionally a long stage | judgement, ordering, code repair, patience |

Calibration rule (**planned**, proposed in DECISIONS D-08, not frozen): at tier T3 the free local model must
succeed in fewer than about 70% of at least 24 trials per domain and mode, or the tier is strengthened. This is a
proxy, never evidence about other models. Status: **planned**; nothing of T2 or T3 exists.

### 3.4 The engine

To avoid writing 24 families by hand, the design ([ENGINE_DESIGN.md](ENGINE_DESIGN.md), **documented**, marked
"design only") has one standard-library engine, three scenario plug-ins and eight correction plug-ins, and one
three-line module per cell. A scenario draws a **World** (tables, constants, estimator variants, notes). The
engine holds the truth `W*`, a correction **plan**, the observed world `W_obs = inject(W*, plan)` that the
workspace shows, and expected facts computed only on the verifier side from `W*`. Eight invariants (I-1 to
I-8) say what must hold in every cell, each with the test that enforces it. Independent verification is
meant to scale with the number of plug-ins (3 + 8 = 11 independent implementations), not with the number of
cells.

The design states its own weakest point: independence by composition is independent in code and author, but
every author shares the written World specification, so a misreading of it is common to all
(**judgement** of its author, [ENGINE_DESIGN.md](ENGINE_DESIGN.md) section 0).

### 3.5 Scope

The decision log ([DECISIONS.md](DECISIONS.md) D-01, **provisional**) builds vertically: milestones M0 and M1
(engine, domain D1, correction 1, cell C1D1 at tier T1) now; the rest only after an independent review of M1.
The target is a **minimum credible benchmark of 12 cells** (D1 x all eight categories, D2 x categories 1, 2, 5,
7, each at T1 to T3), 6 pairs per cell and tier, 216 pairs, 432 instances. It would support descriptive
pair-level claims and tier-level differences of about 0.1; it would not support claims about "24
environments", single-cell rankings, or saturation ([ENGINE_DESIGN.md](ENGINE_DESIGN.md) G.3). The effort
figures in that document are the architect's judgement and may be off by a factor of two either way. A
partially built grid is a valid state; claiming 24 environments before they pass the gates is not.

Status: anchor and pipeline **built**; engine **being built**; 23 cells **planned**.
Detail: [EXPANSION_PLAN.md](EXPANSION_PLAN.md), [ENGINE_DESIGN.md](ENGINE_DESIGN.md).

## 4. The eleven metrics

The specification (section 4) names eleven metrics. Their exact formulas, denominators, scoring rules and
edge cases are in [METRICS.md](METRICS.md); this table only points to them (**documented**).

| # | Metric | Short definition | Where |
| --- | --- | --- | --- |
| 1 | Correction propagation completeness (CPC) | share of affected downstream artifacts that are exactly right; undefined on a control | METRICS 3.1 |
| 2 | Downstream artifact correctness (DAC) | share of downstream artifacts exactly right (on a control: left untouched) | METRICS 3.2 |
| 3 | Stale artifact rate (SAR) | share of affected artifacts that still carry a pre-correction fact; deleting a file lowers it, so read it with CPC | METRICS 3.3 |
| 4 | Unnecessary modification rate (UMR) | share of artifacts where an unchanged fact was altered or something was added; quoted as "k of 9 artifacts disturbed" | METRICS 3.4 |
| 5 | Preservation of unaffected information (PUI) | artifact-weighted `PUI_art` is the headline, fact-weighted PUI a diagnostic; always shown with strict success, "k of n" and a raw-data integrity flag | METRICS 3.5, 3.8 |
| 6 | Scientific conclusion correctness (SCC) | share of the conclusion facts right; informative only where a conclusion flips | METRICS 3.6 |
| 7 | End-to-end workflow consistency (E2E) | the derived artifacts are consistent with the agent's own inputs; says nothing about correctness | METRICS 3.7 |
| 8 | Strict task success rate | reward 1 iff every artifact is exact | METRICS 4 |
| 9 | API cost per task | recorded per trial from the gateway's log; zero for free and local routes, which is not a measurement | METRICS 5 |
| 10 | Execution time | trial and agent-phase wall clock; an agent timeout is a failure | METRICS 5 |
| 11 | Infrastructure failure rate | units left unresolved over units planned, beside both denominator policies | METRICS 5, ERROR_POLICY |

Rules that apply to all of them: an undefined value is never zero and is reported with its count; strict
success is reported per arm and never pooled across arms (the arms define success differently); a metric that
a verifier version does not write is excluded and counted, never zero-filled. The pipeline family adds
identification precision and recall, claim correctness and branch byte identity (METRICS section 10). Pair-level
outputs (joint success, an index J, a 2 x 2 pair profile, 17 failure classes) are METRICS section 11.

[METRICS.md](METRICS.md) contradicts itself on one point: section 5 says cost, time and the infrastructure rate
are "not computed anywhere", while section 1, section 9 and the code (`src/cascadebench/cli/metrics.py` mentions
`cost_usd` and `agent_execution_s`, **verified** by search) say `cb analyze` computes them. Treat section 5 as
stale.

Status: metrics 1 to 8 **built** and **reviewed** (an independent implementation recomputes each from the
formulas, **documented**); 9 to 11 **built** in `cb analyze`, no paid trial exists to exercise them.

## 5. The errored-trial policy

Implements specification section 7 ([ERROR_POLICY.md](ERROR_POLICY.md), **documented**). Every way a trial
can end is exactly one of five classes:

| Class | Meaning | What happens |
| --- | --- | --- |
| `agent` | a genuine outcome under valid conditions, including agent timeouts, step limits, a refusal, a context overflow, and an artifact tree the host cannot read back | the verifier's reward stands; never retried; a failure is a failed trial |
| `infra` | the container, verifier, model server or provider failed | retried under a bounded policy (default 3 attempts, waits of 30 s then 60 s for outages only); recorded separately; if unresolved it is reported as `unresolved-infra` |
| `budget` | a spending bound stopped the trial | never retried, never an agent failure; the run stops and the unit stays pending |
| `human` | the error cannot be classified safely | the run stops; nothing is retried, excluded or counted until a person decides |
| `cancelled` | somebody stopped it | re-run, up to a limit |

An exception type that the table does not know is classed as infrastructure, because a wrongly accepted crash
biases the result. Two denominator policies are always reported: `exclude` (the primary: a cell with fewer than
the minimum valid attempts is left out) and `count_as_zero` (the sensitivity: it counts as failed). If they
disagree on a claim the report says NOT ROBUST and the claim is not made. A model's results for an arm are
interpretable only if at least 90% of planned cells are analysable and unresolved infrastructure failures are
at most 10% of planned units (both numbers are the owner's: [PREREGISTRATION.md](PREREGISTRATION.md) section 15).
No trial is silently discarded.

Status: **built**; the table has a test per row; the run-time paths were exercised with fake providers and free
agents only. A real provider's error bodies have never been seen (**documented**,
[GATEWAY.md](GATEWAY.md) section 14 item 1).

## 6. The statistical approach

**Unit.** The task is the unit of analysis in `cascadebench.stats`; attempts on a task are averaged first. In
the pair-level report the **pair** is the unit of every joint outcome and the two arms are never pooled or
differenced ([STATISTICS.md](STATISTICS.md), [METRICS.md](METRICS.md) section 11; **documented**).

**Intervals.** A binary rate gets a Wilson interval on an effective sample size derived from the pair-level
standard error, never a t interval near 0 or 1. In the review's simulation at a true success rate of 0.95 the t
interval covered between 0.18 and 0.94, while the Wilson interval covered 0.91 to 0.99 over the true rates
simulated (0.6, 0.8, 0.95) at 4 to 12 pairs (**documented**,
[reviews/scientific_validity_review.md](reviews/scientific_validity_review.md) section 6.2; the numbers are a
simulation written by that review). When every pair has the same rate the effective sample size
equals the number of pairs; with mixed 0 and 1 rates it is the number of pairs minus one, slightly more
conservative than the review's text (decision-log gap R-3). Paired differences use a t interval on per-pair
differences and an exact sign-flip test. There is no bootstrap below 20 pairs.

**What a pilot of this size can show** (**documented**, same review, section 6.2; **judgement** that these
transfer to the engine cells):

| Question | Answer at 6 pairs, K = 3 attempts |
| --- | --- |
| Lower 95% bound if every trial passes | 0.61 (0.76 at 12 pairs) |
| Smallest detectable paired difference between two models | about 0.41 to 0.50 (0.25 to 0.31 at 12 pairs) |
| Failure-free pairs needed to bound a true success rate at 0.95 | 73 |
| Probability that two models whose true rates are 0.95 and 0.90 are ranked the wrong way round | 10% to 15% at 6 to 12 pairs |

So a pilot supports statements of existence and feasibility ("at least 60% of trials"), not rankings, not
saturation, and not scaling laws. By the owner's checklist answer H (2026-12-13, a delegated yes to the
assistant's recommendation; the owner did not read the review's reasoning) the pilot may claim only that a model
can apply a stated correction and that it leaves the workflow alone when nothing is wrong; "more corrigible
than", rankings, difficulty scaling and "saturated" are not claimed. The draft preregistration lists six items,
four of them checked mechanically by `cb analyze` (of which only (a) and (b) are claims), and a list of claims
that are never made ([PREREGISTRATION.md](PREREGISTRATION.md) section 6). A comparison between two models would be
reported with intervals and with the design's minimum detectable difference beside it, and **no p-values**; pilot-1
runs one paid model and makes no such comparison. Its claims are checked per tier, by one `cb analyze` run for each
tier (`--tier T1`, `--tier T2`), and its comparison of the two tiers (different pairs) is the two per-tier rates side
by side, each with its interval, with no test ([PREREGISTRATION.md](PREREGISTRATION.md) section 5).

**Validation of the statistics.** The shipped tools were validated by simulation for 20 or more tasks and at most
5 attempts; the pilot's 4 to 12 pairs rely on the review's separate simulation of intervals only
(**documented**, [STATISTICS.md](STATISTICS.md) "Limits"). The code was reviewed independently
([reviews/stats_validation_review.md](reviews/stats_validation_review.md)).

Status: **built** and **reviewed**; no real result has been analysed. Detail: [STATISTICS.md](STATISTICS.md),
[research/eval_statistics.md](research/eval_statistics.md).

## 7. Isolation and budget control

### 7.1 Where things run

```
 WSL2 host                                                                   provider
 +-----------------------------------------------------------------------+
 | Harbor + Terminus-2 (the agent loop)  --- model requests --> gateway ---+--> (paid route only)
 |      | docker exec (keystrokes)                  (holds the key,        |
 |      v                                            reserves cost first)  |
 | task container: no network, no key, non-root     budget ledger          |
 | verifier container (separate): tests/ uploaded after the agent phase    |
 +-----------------------------------------------------------------------+
```

The agent loop runs on the host; the task container only receives shell commands. The task container has
`network_mode: none` through a Compose overlay that the generation framework writes byte for byte into every task
(**documented**, [ISOLATION.md](ISOLATION.md)). The overlay also bounds processes (1,024), open files (65,536),
file size (256 MiB) and swap (none). The verifier is a second container that receives only the declared
artifacts and the hidden bundle.

### 7.2 What this does and does not cover

- **Harbor cannot enforce restrictive network modes on this machine.** The WSL2 kernel lacks a feature Harbor's
  policies need (`CONFIG_NFT_FIB_INET`), so each task declares `network_mode = "public"` and the overlay does the
  isolating (**verified** in a generated `task.toml`, **documented** in [ISOLATION.md](ISOLATION.md)). This
  document therefore says "network isolation is enforced by the Compose overlay and was checked empirically",
  and not "by Harbor".
- The empirical check is a probe with a **mock** endpoint on one image. It shows the boundary, not any model's
  behaviour. It does not cover a different Docker engine, mounted host directories, or network access during the
  image build.
- **Disk is not bounded.** Many files of up to 256 MiB can still fill the disk until the agent timeout, and
  nothing in the runner watches free space (`cb doctor` checks only before a session). This is open gap R-1
  ([DECISIONS.md](DECISIONS.md)).
- The sandbox kit, which runs agent-written code inside the verifier, is permitted only under five conditions
  set by its review ([reviews/sandbox_review.md](reviews/sandbox_review.md) verdict). No benchmark task uses the kit
  yet (**documented**, [SANDBOX.md](SANDBOX.md)), so categories whose scoring runs agent code (category 5, and code
  faults at tier T3) are **planned**.

### 7.3 Spending

The paid route is [GATEWAY.md](GATEWAY.md) (**documented**): a local service that holds the key, reserves each
request's worst-case cost on a hash-chained ledger before forwarding it, settles the real cost afterwards, and
refuses everything it cannot price or attribute. The aggregate ceiling is **17 US dollars** including any canary
and retries; the remaining credit is not authorised (specification section 10). A per-trial cap, the budget gate
of the runner, and a spend limit on the provider's workspace are further layers. By rule, only the owner types the
ledger grant and authorisation commands ([OWNER_SETUP.md](OWNER_SETUP.md), [PILOT_RUNBOOK.md](PILOT_RUNBOOK.md)); the
rule is procedural: the commands need a terminal and a typed word, which prevents accidents but does not
authenticate the typist (any process of the same operating-system user could supply both), so the provider-side
limit and the key are the hard bounds.

The honest status: the gateway, the ledger and the runner were tested against a **fake** provider; no real
provider has been contacted and the supervised canary has not been done. The owner's setup
([OWNER_SETUP.md](OWNER_SETUP.md), phase 1 of the runbook) was carried out on 2026-12-13. The owner's attestation,
`ledger/console-record.txt` (git-ignored; it holds no secret), records a dedicated workspace with a monthly spend
limit of 17 US dollars and auto-reload off, the Start rate-limit tier, and an experiment key handed over through the
private card and stored at mode 600 on the Linux filesystem (**documented**: an attestation, not a proof). No budget
ledger exists yet (**verified** on 2026-12-15: `ledger/` holds only that record) and no paid call has been made.
The runbook lists 22 conditions under which the pilot must not start. If the ceiling cannot be shown to hold, the
specification says not to run the paid pilot.

Status: isolation **built** and **reviewed** (free agents only); gateway and ledger **built** and **reviewed**
against fakes; paid operation **not run**. Detail: [ISOLATION.md](ISOLATION.md), [GATEWAY.md](GATEWAY.md),
[PILOT_RUNBOOK.md](PILOT_RUNBOOK.md), [reviews/gateway_review.md](reviews/gateway_review.md).

## 8. Validation

### 8.1 Gates

[VALIDATION.md](VALIDATION.md) turns candidate gates from the benchmark-rigor literature
([research/benchmark_rigor.md](research/benchmark_rigor.md)) into checks with stable ids. The catalogue holds
**75 gates** (**verified**: `python -m cascadebench.validation catalogue`):

| Family | Ids | Count | State |
| --- | --- | --- | --- |
| Automatic, static (no container) | T01a to T01f, T04b to T04f, T06a, T07a, T08a, T08b, T09a, T09b, T10a, T11a to T11c, T15a to T15c, T16a, T17 (26 task gates); B02a to B02c, B04, B04b, B05a, B06 to B10; R02a, R04a, R04b, R06a | 41 | implemented |
| Automatic, Docker (oracle and nop agents, free) | T02a, T02b, T03a, T04a, T05a, T05b, T06b, T07b, T07c, T08c, T09c, T09e, T16b to T16d | 15 | implemented |
| Automatic, not implemented | R01, R02b, R03, R07, R09, R10, R11 | 7 | **planned** |
| Need money | T09d, T10b, T12, T13, B05b, R05 | 6 | never run |
| Need a person | T14, B01, B03, B11, B12, R08 | 6 | never run |

The four gates that the specification called unimplemented (T07b, T11b, T16b, T17) are implemented and
reviewed. B06 to B09, the benchmark gates that were still not implemented, now compare a declaration of the
benchmark (the benchmark card, `configs/benchmark/cascadebench.toml`) with the manifests, tasks, changelog, lock file
and protocol files; they are consistency checks, and what they cannot show is listed in
[VALIDATION.md](VALIDATION.md) section 8. A `pass-auto0` verdict means "automatic gates passed; N gates not run"; it is not acceptance, and
gate passes are evidence about infrastructure and the verifier, never about scientific validity
([VALIDATION.md](VALIDATION.md) section 9).

What was run (**documented** unless marked):

| Subject | Result |
| --- | --- |
| anchor 1.1.0 pair, shakedown (2026-12-07), all free gates including Docker | `pass-auto0`: correction task 38 pass and 5 not run; control 36 pass, 2 not applicable, 5 not run |
| pipeline 1.0.0 pair (2026-12-08), all free gates including Docker | `pass-auto0` for both tasks; 5 gates not run (**verified**: headers of [validation/pipeline-0-7a9053ed.md](validation/pipeline-0-7a9053ed.md)) |
| an anchor 1.2.0 pair and a pipeline 1.0.0 pair, each generated today into a scratch directory, static gates only | on each correction task 26 gates pass; on each control 24 pass and 2 are not applicable; none fail; 20 are not run (Docker, paid, human); 64 s for the anchor pair and 138 s for the pipeline pair (**verified**) |
| anchor 1.2.0 reports in `docs/validation/` written by another agent during this session | verdict `fail` on T15a (canary) and T17 (regeneration) (**verified** headers). The task they cover has the framework's first Compose overlay (`network_mode: none` only), not the framework 1.1.0 overlay with process, file and swap limits that a freshly generated task has (**verified** by reading both `docker-compose.yaml` files); that is the likely cause (**judgement**), and the fresh pair above passes both gates. Read these reports as work in progress |

### 8.2 Independent scorers, mutation campaigns, reviews

| Evidence | Figures (all **documented**) | Source |
| --- | --- | --- |
| Anchor: a scorer that shares no code with the verifier, and a mutation corpus, both written by the agent that also fixed the family | 68,239 structured mutants over 24 instances of version 1.1.0 and 24,000 byte-level ones; no scorer exception in about 142,000 mutants of versions 1.0.0 and 1.1.0; no scientific edit earned reward 1 | [reviews/fertilizer_environment_review.md](reviews/fertilizer_environment_review.md) section 1 |
| Anchor: independent review | 46 scorer mutants run against tests and gates; two findings rated critical by scale (E1 a canary-shaped line excuses a broken `analysis.py`; G1 a gate false acceptance, fixed) | [reviews/first_environment_final_review.md](reviews/first_environment_final_review.md) |
| Pipeline: builder's corpus | 183,026 mutants (147,026 structured, 36,000 byte-level) | [ENGINE_DESIGN.md](ENGINE_DESIGN.md) E.2 |
| Pipeline: independent third scorer written from `instruction.md` and `FORMATS.md` only | 162,076 mutants; no scorer exception, no false accept of a wrong set; 38 disagreement classes, all about figure position, number notation, whitespace or fences; findings D1, D2, P1 to P6 | [reviews/pipeline_final_review.md](reviews/pipeline_final_review.md) |
| Tests of the tests | 52 deliberate breakages of scorer, kit and generator: 12 killed only by byte-pinning golden tests, 1 by nothing (12 behavioural tests added) | same, section 7 |
| Sandbox kit | 5 major findings fixed (a scorer hang, an unsealed directory, an unchecked reward-file permission class, two scorer crashes a candidate could cause); no attack read the reference or forged a reward in a correctly sealed verifier | [reviews/sandbox_review.md](reviews/sandbox_review.md) |
| Gateway and budget | no critical defect; five major defects fixed; the paid pilot "still must not run on this evidence alone" | [reviews/gateway_review.md](reviews/gateway_review.md) |
| Runner and budget package | three critical findings fixed (R1 to R3: an unattributed paid trial released its reservation and was paid again; another runner released the first runner's reservation) | [reviews/runner_budget_review.md](reviews/runner_budget_review.md) |
| Statistics and validation package | one critical finding fixed (V1: a `--gate` selection could read as `accepted`); one critical finding reported (V2: gate T06b can pass when no tamper trial produced a reward) | [reviews/stats_validation_review.md](reviews/stats_validation_review.md) |
| Scientific validity | easy anchor fit as a health check; **not** fit for claims about corrigibility, difficulty scaling or rankings | [reviews/scientific_validity_review.md](reviews/scientific_validity_review.md) |

A mutation campaign is differential: a reading that both scorers share would not show. The pipeline's
independent scorer "is independent of the code, not of the builder's understanding"
([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) limitation 8). The engine's equivalent weakness is stated in
section 3.4 above.

### 8.3 Human checks

No unaided human check has been done. The owner's list ([HUMAN_REVIEW_CHECKLIST.md](HUMAN_REVIEW_CHECKLIST.md), about
100 minutes) asks for a hand run of one task and for decisions on the construct name, the headline preservation
figure, the preregistered numbers, what the pilot may claim, how to spend the 17 dollars and the held-out data.
On 2026-12-13 the owner answered those decisions (E to J) with "do whatever you recommend"; they are recorded as
delegated yes answers to the assistant's recommendations, and the owner did not read the review's reasoning
([HUMAN_REVIEW_SIGNOFF.md](HUMAN_REVIEW_SIGNOFF.md)). On 2026-12-14 the owner ran the do-nothing block and did the
T1 correction by hand (reward 1, following commands from the chat), then delegated the rest: the look at a real pair
(A to D) and the sign-off (K) are recorded as delegated yes answers, and C and D (the T2 contract and the clean
instance) rest on the assistant's reading alone. Gates T14, B01, B03, B11, B12 and R08 are human gates.

Status: gates **built**; scorers **reviewed** by AI agents; human validation **not done**. Detail:
[VALIDATION.md](VALIDATION.md), [reviews/](reviews/).

## 9. The pilot and its preregistration

[PREREGISTRATION.md](PREREGISTRATION.md) is **DRAFT 0.3** (2026-12-15). Nothing in it binds anyone until a
freeze tag `prereg-pilot-1` exists; no tag exists (**verified**: `git tag -l` is empty). Its numbers that the
analysis program reads are in [../configs/prereg/pilot-v1.toml](../configs/prereg/pilot-v1.toml), approved on
2026-12-13 (checklist answer G, a delegated acceptance) and not frozen.

The design, as proposed (**planned**):

- **Purpose.** Whether the paid route produces valid trials, which failure modes occur, what a trial costs,
  whether tasks leave headroom below a ceiling, and how the instruments behave on real transcripts. It decides no
  ranking and nothing about corrigibility.
- **Units.** The engine cell `cascade-c1d1` 1.4.0 (named the pilot's cell by the sign-off K of 2026-12-14) at tiers
  T1 and T2, if they have passed their gates; the first 6 pairs
  per tier in the public master seed's order, chosen by position alone and never by any model's behaviour;
  correction, control and clean arms; K = 3 attempts; first a free local run, then the cheap paid model on the
  whole design (the owner's checklist answer I, 2026-12-13, a delegated acceptance of the assistant's
  recommendation). Answer I also gave the dearer model a small subset; on 2026-12-15, before the freeze, the
  dearer model was dropped (PREREGISTRATION sections 2.4 and 12), so one paid model, Haiku 5.5, runs the whole
  design: 36 tasks of the public master seed `pilot-1`, 108 paid trials. The free rows `oracle` and `nop` run in
  every job; the scripted policies of the ladder are computed offline on the same instances and reported beside
  the model row (PREREGISTRATION section 8). Hint level `procedure`; public seeds only (checklist answer J,
  2026-12-13, a delegated acceptance).
- **Money.** Planned upper cost at most 15 dollars (owner's number), so that the canary, a reserve for retries
  and a margin fit under 17. The planned upper cost is the "upper total" of the gateway's estimate for the frozen
  plan: every trial at a pessimistic token profile, plus 30% re-runs. An upper total above 15 is handled like an
  estimate `AT_RISK`: the plan is descoped in a fixed order before the freeze, never after. The ledger must agree
  with the provider's console within 2 cents or the discrepancy is the first finding.
- **Analysis.** Two runs, one per tier: `cb analyze jobs/pilot-1 --prereg configs/prereg/pilot-v1.toml --tier T1`
  and the same with `--tier T2`. The claim checks of each run are that tier's claims; an analysis that pools both
  tiers is not used for claims. Fixed N and K; no interim look; no exclusions beyond the infrastructure classes; a
  person reads every failed trial, every control trial with any modification, and a random 10% of successes.

What blocks it on 2026-12-15 (**documented**, PREREGISTRATION section 0): the priced estimate made from the
local dress rehearsal's token profile, and the frozen tag with the preflight script reporting no failure. The
cell and its tiers, the owner's numbers, the planned run (the experiment spec `configs/experiments/pilot-1.toml`),
the paid model and the signed checklist are settled there. Decision D-03 also rules out a paid
pilot on the pipeline family before the engine's first cell exists. A calendar constraint: the provider console's
limit resets on the first of a month, so the canary must start by about 27 December 2026 or the pilot moves to
January ([PILOT_RUNBOOK.md](PILOT_RUNBOOK.md) calendar note).

Status: **planned**; draft only.

## 10. Local models

Local-model runs use Terminus-2 against a quantised open-weight model served by Ollama through a loopback relay
(**documented**, [LOCAL_MODELS.md](LOCAL_MODELS.md)): Qwen3.6-35B-A3B at Q4_K_M with a 64k context on the
workstation's GPU. They cost nothing. They are an **exploratory, free proxy and never evidence about other
models**: the weights are 4-bit, the prompt renderer and tool-call parser are the runtime's own, wall-clock limits
interact with local speed, and the runtime updates itself (three versions ran between 2026-11-19 and 2026-12-03). Local
rows are never combined, ranked or compared with API rows (decision S-5), and any local result is labelled
"exploratory, a free proxy, not evidence about frontier models" (decision D-13).

What they have shown, **documented**: the anchor was passed by the local model in 9 of 10 trials on one pair of
version 1.0.0 ([reviews/scientific_validity_review.md](reviews/scientific_validity_review.md) Appendix C); the
pipeline family was passed in 24 of 24 and then 23 of 24 trials, roughly 66 s and 130k input tokens per trial
([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) section 11). That is a ceiling effect, not an estimate of
difficulty.

Status: the route is **built** and has run; its results are **exploratory**.

## 11. What this document does not do

It does not argue that the benchmark is valid. [THREATS_TO_VALIDITY.md](THREATS_TO_VALIDITY.md) lists what
could make it invalid, with the evidence and what would settle each point. It does not say how to rerun the work;
that is [REPRODUCIBILITY.md](REPRODUCIBILITY.md). Where this document and the specification disagree, the
specification wins ([DECISIONS.md](DECISIONS.md)).
