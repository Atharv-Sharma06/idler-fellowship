# Index of `docs/`

One line for every file in this directory: what it is, who it is for, and its status. Built on 2026-12-08 by
reading the first lines of each file and, where a status needs it, the body; nothing here is from memory.
Statuses are snapshots. The column **git** says whether the file was tracked (**T**) or not yet committed (**U**)
when the index was built on 2026-12-08, before the work was committed and pushed the same day; every file listed
here is tracked after that push ([REPRODUCIBILITY.md](REPRODUCIBILITY.md) section 0). "Stale" means the file says
something the code or a later document contradicts; the contradiction is named. Start with the [README](../README.md).

Audiences: **everyone**; **owner** (the project owner's decisions and actions); **builders** (people or agents
extending the code); **reviewers**; **readers** (outsiders who want the method and its limits).

## Specification, decisions, and what the owner must do

| File | What it is | For | Status | git |
| --- | --- | --- | --- | --- |
| [RESEARCH_SPECIFICATION.md](RESEARCH_SPECIFICATION.md) | the owner's master specification and execution authorisation: mission, 24 environments, eleven metrics, gates, budget | everyone | **binding**; nothing overrules it | U |
| [DECISIONS.md](DECISIONS.md) | decision log: constraints, engine decisions D-01 to D-20, owner-only O-1 to O-7, open gaps R-1 to R-3 | owner, builders | living; started 2026-12-08 | U |
| [HUMAN_REVIEW_CHECKLIST.md](HUMAN_REVIEW_CHECKLIST.md) | what the owner must look at and decide before expansion or a paid run (about 105 minutes; rewritten 2026-12-13 for the pilot cell `cascade-c1d1`, with commands that were run) | owner | answered, all by delegation: decisions E to J on 2026-12-13 as delegated yes answers to the assistant's recommendations (the owner did not read the review's reasoning); A to D and the sign-off K on 2026-12-14, after the owner ran items 1 to 3 by hand (items 4 and 5 were run and judged by the assistant alone); recorded in [HUMAN_REVIEW_SIGNOFF.md](HUMAN_REVIEW_SIGNOFF.md) | U |
| [HUMAN_REVIEW_SIGNOFF.md](HUMAN_REVIEW_SIGNOFF.md) | the owner's answers to the checklist, one line per letter, read by `scripts/pilot_preflight.sh` | owner | E to J answered 2026-12-13 and A to D and K 2026-12-14, all by delegation; C and D rest on the assistant's reading alone | U |
| [OWNER_SETUP.md](OWNER_SETUP.md) | the owner's page for the paid pilot: Console, key, ledger commands | owner | the Console steps were carried out on 2026-12-13: by the owner's attestation in `ledger/console-record.txt` (git-ignored, no secret), a dedicated workspace with a 17 USD monthly limit, the Start rate-limit tier, and the key handed over by the private card and stored at mode 600 on the Linux filesystem; the ledger commands are not typed yet: no ledger exists and no paid call has been made | U |

## Design

| File | What it is | For | Status | git |
| --- | --- | --- | --- | --- |
| [METHODOLOGY.md](METHODOLOGY.md) | the benchmark's method with a built / reviewed / planned status per part | readers | new 2026-12-08; written by an AI agent, not reviewed | U |
| [EXPANSION_PLAN.md](EXPANSION_PLAN.md) | the plan from the first environment to 24: grid, tiers, acceptance | builders, owner | design; section 3 (build order) superseded by ENGINE_DESIGN section G; mentions anchor 1.1.0 | T |
| [ENGINE_DESIGN.md](ENGINE_DESIGN.md) | design of one engine for 24 cells x 3 tiers, with risks, milestones M0 to M8 and 14 owner decisions | builders, reviewers, owner | the contract of the engine; milestones M1 (the engine and the first cell, C1D1 at T1) and M4 (tier T2 of that cell) are built, the others are design only; the design itself has had no independent review | U |
| [ENGINE.md](ENGINE.md) | the engine as built (milestones M1 and M4, cell `cascade-c1d1` 1.4.0): module map, interfaces, invariants and their tests, the T2 mechanisms, the fixes of the M1 review (E01 to E16, E11 open), of the M4 review (M4-01 to M4-05 and M4-11, section 15), of the M4b review (section 16) and of the M4c review and an independent check of those fixes (section 17), local calibrations, deviations from the design | builders, reviewers | built and tested by its own author; 1.1.0, 1.2.0 and 1.3.0 were each reviewed independently; 1.4.0 fixes the third review's findings and was amended after an independent check of those fixes (not a full review); its first Docker validation (six instances, before the amendment) passed five and failed one on a false alarm of gate T04c, since fixed; the amended bytes were validated in Docker (`pass-auto0` on the same six instances, section 17.5); 1.4.0 was named the pilot's cell by the sign-off K on 2026-12-14; no tier T3 | U |
| [ENGINE_CHECKPOINT.md](ENGINE_CHECKPOINT.md) | short note pointing an independent author at a pool of cell C1D1 instances under `.scratch/` | builders | working note; the pool is git-ignored and not in the repository | U |
| [FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) | design of the anchor family `fertilizer-measurements` 1.2.0, its scorer, baselines, limits | readers, reviewers | built; three AI reviews; no human review; says one local trial where a review counts ten | U |
| [PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) | design of the family `fertilizer-pipeline` 1.0.0: factors, claim lines, scorer, local-model series | readers, reviewers | built; stale in places: its status says no independent review exists and section 13 item 6 says five gates refuse nested workspaces; both were later answered | U |
| [SANDBOX.md](SANDBOX.md) | the kit that runs agent-written code inside the verifier: threat model, attacks, what is not protected | builders, reviewers | built and reviewed; no benchmark task uses it yet | U |
| [GENERATION.md](GENERATION.md) | the deterministic task-generation framework: seeds, manifests, held-out splits, canaries | builders | current in design; its status header (2026-12-05) says only a toy family exists, which is stale | T |

## Methods and metrics

| File | What it is | For | Status | git |
| --- | --- | --- | --- | --- |
| [METRICS.md](METRICS.md) | exact definitions of the eleven metrics, family changes, pair-level analysis and failure classes | everyone | current (section 12, engine cells, added 2026-12-08); section 5 contradicts sections 1 and 9 on cost, time and failure rate (section 5 is stale) | U |
| [STATISTICS.md](STATISTICS.md) | guide to `cascadebench.stats`: intervals, paired comparisons, the pair-level analysis, limits | builders, readers | current; validated by simulation for 20 or more tasks only | T |
| [ERROR_POLICY.md](ERROR_POLICY.md) | the errored-trial policy: five classes, the outcome table, bounded retries | everyone | current; tested against fakes and free agents only | U |
| [PREREGISTRATION.md](PREREGISTRATION.md) | prose half of the pilot's preregistration; the numbers are in `configs/prereg/pilot-v1.toml` | owner, readers | **DRAFT 0.3** (2026-12-15); not frozen; no tag exists | U |

## Validation, reviews and limits

| File | What it is | For | Status | git |
| --- | --- | --- | --- | --- |
| [VALIDATION.md](VALIDATION.md) | the acceptance-gate framework: 75-gate catalogue, verdicts, policies, acceptance matrix, the benchmark card (B06 to B09) | everyone | current (updated 2026-12-08 with the four benchmark gates and the gates review answers) | T |
| [CHANGELOG.md](CHANGELOG.md) | versions of the framework and every family, in the `## <unit> <version>` form the B07 gate parses | everyone | current (2026-12-08); written from `git log` and the documents | U |
| [THREATS_TO_VALIDITY.md](THREATS_TO_VALIDITY.md) | threats to construct, internal, external and statistical validity, operational risks, what each result can support | readers, owner | new 2026-12-08; AI-written, not reviewed | U |
| [validation/README.md](validation/README.md) | index of validation reports, the environment fingerprint and the smoke task's fixes | builders | current (2026-12-08); the entry for the pilot's ladder file added 2026-12-15 | T |
| [validation/ladder-pilot-1.json](validation/ladder-pilot-1.json) | the scripted policies of the ladder (P0 to P4) on the 36 instances of pilot-1, by tier, policy and arm, with every pair's rewards; written by `scripts/engine_ladder.py` on 2026-12-15 | reviewers, readers | not a `cascadebench.validation` report; public seed, no answer file; hashed by the freeze message under the role `ladder` (PREREGISTRATION section 8) | U |
| [validation/gates2_review.md](validation/gates2_review.md) | review of the gate work left uncommitted on 2026-12-07 (16 findings) | reviewers | historical | U |
| [validation/hello-smoke.md](validation/hello-smoke.md) (+ `.json`) | gate report of the smoke task 1.1.0 | builders | `pass-auto0`; older gate code | T |
| [validation/smoke-set.md](validation/smoke-set.md) (+ `.json`) | set-gate report of the smoke task | builders | `pass-auto0`; older gate code | T |
| [validation/fertilizer-0-9be719e3.md](validation/fertilizer-0-9be719e3.md), [fertilizer-1-9be719e3.md](validation/fertilizer-1-9be719e3.md) (+ `.json`) | anchor 1.1.0 correction task and control, shakedown of 2026-12-07 | reviewers | `pass-auto0`; "family may still change"; not final | U |
| [validation/fertilizer-v110-set.md](validation/fertilizer-v110-set.md) (+ `.json`) | set gates over that pair | reviewers | `pass-auto0`; shakedown | U |
| [validation/fertilizer-0-d66a8cec.md](validation/fertilizer-0-d66a8cec.md), [fertilizer-1-7eb99782.md](validation/fertilizer-1-7eb99782.md) (+ `.json`) | development pair of anchor 1.0.0 | reviewers | `fail` (T11a, T16a, T17), addressed by 1.1.0; shakedown | U |
| [validation/fertilizer-dev-set.md](validation/fertilizer-dev-set.md) (+ `.json`) | set gates over the development pair | reviewers | `fail` (B02c); shakedown | U |
| [validation/fertilizer-0-9a14b04d.md](validation/fertilizer-0-9a14b04d.md), [fertilizer-1-9a14b04d.md](validation/fertilizer-1-9a14b04d.md) (+ `.json`) | anchor 1.2.0 correction task and control, written by another agent on 2026-12-08 | reviewers | `fail` (T15a, T17): the task has the older network-only overlay; work in progress | U |
| [validation/fertilizer-pair-9a14b04d.md](validation/fertilizer-pair-9a14b04d.md) (+ `.json`) | set gates over that pair | reviewers | `fail` (B02c); work in progress | U |
| [validation/pipeline-0-7a9053ed.md](validation/pipeline-0-7a9053ed.md), [pipeline-1-7a9053ed.md](validation/pipeline-1-7a9053ed.md) (+ `.json`) | pipeline 1.0.0 correction task and control, all free gates | reviewers | `pass-auto0`, 5 gates not run | U |
| [validation/pipeline-pair-7a9053ed.md](validation/pipeline-pair-7a9053ed.md) (+ `.json`) | set gates over that pair | reviewers | `pass-auto0`, 10 gates not run | U |
| [reviews/scientific_validity_review.md](reviews/scientific_validity_review.md) | measurement-validity review of the anchor, power calculations, preregistration advice P1 to P20 | owner, reviewers | AI judgement, not human validation; on anchor 1.1.0 | U |
| [reviews/fertilizer_environment_review.md](reviews/fertilizer_environment_review.md) | review of the anchor's scorer by the agent that also fixed it (v1.0.0 to 1.2.0), with a mutation corpus | reviewers | not independent of its fixer; superseded in part by rev3 | U |
| [reviews/first_environment_final_review.md](reviews/first_environment_final_review.md) | independent adversarial review (rev3) of the anchor and its gates; 46 scorer defects | reviewers | independent AI review; findings fixed or reported | U |
| [reviews/pipeline_environment_review.md](reviews/pipeline_environment_review.md) | the builder's own review of the pipeline family | reviewers | by the builder; superseded in part by rev4 | U |
| [reviews/pipeline_final_review.md](reviews/pipeline_final_review.md) | independent adversarial review (rev4) of the pipeline family; findings D1, D2, P1 to P6 | owner, reviewers | independent AI review; D1, D2, P1 to P6 reported and not fixed | U |
| [reviews/sandbox_review.md](reviews/sandbox_review.md) | independent review (rev1) of the sandbox kit | reviewers | independent AI review; major findings fixed | U |
| [reviews/gateway_review.md](reviews/gateway_review.md) | independent review (rev1) of the gateway and the ledger primitive | reviewers | independent AI review; five major findings fixed; pilot "must not run on this evidence alone" | U |
| [reviews/gateway_independent_review.md](reviews/gateway_independent_review.md) | second independent review (Claude Opus 5.5) of the gateway; verifies eight candidates found by an interrupted Codex review; I01 to I08, R2-F1 to R2-F4 | owner, reviewers | independent AI review of commit 955885b; no path to exceed 17 USD in the pilot's configuration; fixes in progress (2026-12-08) | U |
| [reviews/engine_m1_review.md](reviews/engine_m1_review.md) | independent review (Codex gpt-6.2-sol) of the engine and its first cell, commit 245f580; 16 findings E01 to E16, policy measurements over 960 tasks | owner, builders | independent AI review; 5 critical, 7 major; fixed in cascade-c1d1 1.1.0 except E11 (open); E10 fixed in the generator | U |
| [reviews/engine_m4_review.md](reviews/engine_m4_review.md) | independent review (Codex gpt-6.2-sol) of the engine cell cascade-c1d1 1.1.0 (tier T2) and the runner commit bc7a783; verdict: hold the scientific pilot; one critical (a data-only detector recovers 92% of T1 and 91% of T2 correction targets), seven major, three minor; audit of all 13 failed local calibration trials; 18 strict expected-failure tests | owner, builders | independent AI review (2026-12-08); the engine findings are fixed in cell 1.2.0 (`ENGINE.md` section 15), the runner findings in 2634c13; the tests of the findings are in `tests/review/test_review_engine_m4_*.py`; the second review (`engine_m4b_review.md`) read 1.2.0 | U |
| [reviews/engine_m4b_review.md](reviews/engine_m4b_review.md) | second independent review (Codex gpt-6.2-sol, xhigh) of cascade-c1d1 1.2.0 (c4cfe52); verdict: the data-only leak is closed at tested scale (best blind detector 36.1% of T1 and 35.0% of T2 target sets against the 50% gate), hold the scientific pilot; findings M4b-01 to M4b-10 (null review leaks the pair, post-selection admission at T2, ambiguous headline, export order, SVG visibility and paint, small diagnostics); all 84 calibration rewards reproduced; 12 strict expected-failure tests | owner, builders | independent AI review (2026-12-13); fixed in cell 1.3.0 (`ENGINE.md` section 16) | U |
| [reviews/engine_m4c_review.md](reviews/engine_m4c_review.md) | third independent review of cascade-c1d1 1.3.0 (749cbf8); verdict: proceed after fixes, keep the paid pilot on hold; findings M4c-01 to M4c-08 (an axis drawn with a vanishing stroke, overlapping labels, a malformed `viewBox`, deep nesting refused, the export's order and a lone CR, cross-arm access to the matched CSVs, two paragraphs of ENGINE 16) | owner, builders | independent AI review (2026-12-13); fixed or answered in 1.4.0 (`docs/ENGINE.md` section 17) | U |
| [reviews/runner_budget_review.md](reviews/runner_budget_review.md) | independent review (rev1) of the runner, Harbor layer and budget package | reviewers | independent AI review; critical findings fixed (2026-12-05) | T |
| [reviews/stats_validation_review.md](reviews/stats_validation_review.md) | independent review (rev2) of the statistics and validation packages | reviewers | independent AI review (2026-12-05); one critical finding reported | T |

## Running, isolation and budget

| File | What it is | For | Status | git |
| --- | --- | --- | --- | --- |
| [SETUP.md](SETUP.md) | single-machine setup and command reference | everyone | current; section 10 says only a toy family exists (stale) | T |
| [CLI.md](CLI.md) | every `cb` command, option and exit code | everyone | current | T |
| [RUNNER.md](RUNNER.md) | the experiment runner: units, batches, resume, retries, routes, the paid path | builders | current | T |
| [REPRODUCIBILITY.md](REPRODUCIBILITY.md) | how to reproduce the work, what is deterministic, secret or hardware-dependent | readers | new 2026-12-08; AI-written, not reviewed | U |
| [E2E_FREE_PILOT.md](E2E_FREE_PILOT.md) | a recorded zero-cost run of the whole lifecycle through `cb` | builders | historical (2026-12-05); free agents only | T |
| [ISOLATION.md](ISOLATION.md) | how the agent, model access and verifier are separated; the Compose overlay and its limits | everyone | current; the disk limit is open (DECISIONS R-1) | U |
| [GATEWAY.md](GATEWAY.md) | the spend-bounding gateway: guarantees, threat model, evidence, when the pilot must not run | builders, owner | built and reviewed; tested against a fake provider only | U |
| [PILOT_RUNBOOK.md](PILOT_RUNBOOK.md) | how to run the 17-dollar pilot: phases, owner and assistant steps, abort criteria | builders, owner | written 2026-12-08; nothing run with money | U |
| [LOCAL_MODELS.md](LOCAL_MODELS.md) | assessment of local open-weight models; smoke check; how to label local results | builders | current for 2026-12-05 to 07; the runtime updates itself | T |
| [PROFILING.md](PROFILING.md) | the concurrency profiler: policy, method, what a sweep on synthetic tasks can tell | builders | current; measured on synthetic tasks, to be repeated on real ones | T |
| [profiling/sweep-20261206-main.md](profiling/sweep-20261206-main.md) (+ `.json`) | the recorded concurrency sweep (oracle, three synthetic tasks, levels 1 to 12) | builders | historical measurement | T |
| [HARDWARE.md](HARDWARE.md) | generated hardware and software report of the workstation | builders | snapshot of 2026-12-05; stale: shows 31 GiB WSL memory before the 40 GiB cap | T |
| [harbor/agents.md](harbor/agents.md) | Harbor 0.28.0 ground truth: agents, credentials, telemetry, cost accounting, local models | builders | reference; established 2026-12-05 | T |
| [harbor/jobs.md](harbor/jobs.md) | Harbor 0.28.0: jobs, trials, results, concurrency, resume, caching, Docker | builders | reference; established 2026-12-05 | T |
| [harbor/tasks.md](harbor/tasks.md) | Harbor 0.28.0: authoring tasks, network policy, artifacts, rules | builders | reference; established 2026-12-05 | T |

## Research and literature

| File | What it is | For | Status | git |
| --- | --- | --- | --- | --- |
| [research/related_work.md](research/related_work.md) | bounded literature search with annotated entries and a conservative positioning (Part 3) | readers | note of 2026-12-07; not a systematic review; no novelty claim | T |
| [research/related_work.bib](research/related_work.bib) | BibTeX entries of that note (keys with underscores; the prose writes them with hyphens) | readers | companion data | T |
| [research/benchmark_rigor.md](research/benchmark_rigor.md) | what the literature supports for trustworthy agent benchmarks; the source of the gate list | builders, reviewers | note of 2026-12-05 | T |
| [research/eval_statistics.md](research/eval_statistics.md) | statistics for small-budget agent evaluations; derivations behind `cascadebench.stats` | builders | note of 2026-12-05; implementable specification | T |
| [research/api_costs.md](research/api_costs.md) | Claude API prices and limits for a 200-dollar budget | owner, builders | verified 2026-12-05; prices age | T |
| [paper/DRAFT.md](paper/DRAFT.md) | draft research paper: construct, design, metrics, validation and reviews, protocol; results limited to the local-model calibration (an engineering proxy) and placeholders for every paid or preregistered result | readers, owner | draft of 2026-12-13, brought up to date on 2026-12-15 (the pilot's cell 1.4.0 and design, the later engine reviews, the owner's setup); AI-written, not reviewed; no paid result, no novelty claim | U |
| [IDLER_REPORT.md](IDLER_REPORT.md) | the Idler Fellowship pilot-project report: aims, what was built (with counts), reviews, money, done and not done, risks, owner decisions | owner | draft of 2026-12-13, brought up to date on 2026-12-15; AI-written, not reviewed; the fellowship's format is unknown, so it is a plain report | U |

## This file

[INDEX.md](INDEX.md) is the file you are reading: new 2026-12-08, AI-written, not reviewed. Regenerate it by
reading the first lines of each file in `docs/`; do not edit statuses without checking the file.
