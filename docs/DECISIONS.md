# Decision log

Status: started 2026-12-08. One place to see what was decided, by whom, and what is still open.
`docs/RESEARCH_SPECIFICATION.md` is binding and is never overruled here; where this file and the
specification disagree, the specification wins.

**Who decides.** *Specification* = the project owner's own words, binding. *Orchestrator* = a decision
taken by the agent that coordinates the build, under the authority the specification gives it ("continue
implementation, run zero-cost experiments, commit and push validated work"); each is reversible and the
owner can overrule it by editing this file or saying so. *Owner* = something only a person can decide or
do (money, credentials, legal, human review); nothing in this class has been decided for the owner.

**Status.** `taken`, `provisional` (taken for now, reviewed at a named point), `open` (waiting for the
owner), `proposed` (a number or rule that must be frozen in the preregistration before any paid result).

## 1. Constraints from the specification (not decisions)

| ID | Constraint | Where |
| --- | --- | --- |
| S-1 | Hard paid-pilot ceiling of **$17** in total (not per model); the remaining credits are not authorised. If the ceiling cannot be respected reliably, no paid run | specification section 10 |
| S-2 | The repository is public: no secrets, held-out seeds or answer-bearing data are ever committed | specification, memory |
| S-3 | Errored trials: infrastructure failures are retried under a bounded policy and recorded separately; agent failures count as failures; no trial is silently discarded | specification, `docs/ERROR_POLICY.md` |
| S-4 | Scoring thresholds are documented and preregistered before any paid pilot result is examined | specification |
| S-5 | Local-model results and API results are never combined or ranked together | specification, `docs/LOCAL_MODELS.md` |
| S-6 | No LLM-as-judge for the primary scoring; figures are validated through their underlying data | specification |

## 2. Decisions on the engine and the expansion (from `docs/ENGINE_DESIGN.md` section H)

The ids D-01 to D-14 follow the numbering H.1 to H.14 of that document, which holds the reasoning.

| ID | Decision | Class | Status | Notes and consequences |
| --- | --- | --- | --- | --- |
| D-01 | **Scope.** Build vertically: M0 and M1 now (engine, scenario D1, correction 1, cell C1D1 at T1); release M2 (six more D1 categories), M3 (code mode, C5D1), M4 and M5 (tiers T2, T3) only after M1 is accepted by an independent review; target the 12-cell minimum credible benchmark (D1 x all eight categories plus D2 x categories 1, 2, 5, 7, each at T1 to T3); decide D3 and the other D2 cells after that. A partially built grid is a valid state; claiming 24 environments before they pass the gates is not | orchestrator | provisional | reviewed after M1 and again before D2 starts; effort is the architect's estimate (about 250 agent-hours for the 12 cells), not a measurement |
| D-02 | **Architecture.** One standard-library engine, three scenario plug-ins, eight correction plug-ins, one thin family per cell (`seed_group = 3`) | orchestrator | taken | names and versions per cell, so one cell's change does not re-roll the others |
| D-03 | **`fertilizer-pipeline` 1.0.0 and the anchor** stay frozen. The engine's C1D1 at T1 is the acceptance test; 1.0.0's independent scorers and 183,026-mutant corpus are the regression oracle; 1.0.0 is retired from the benchmark set (not from the repository) after parity. Its review findings are fixed as design rules in the engine, not by patching 1.0.0. The anchor remains a calibration row | orchestrator | taken | consequence: no paid pilot on the pipeline family before the engine's C1D1 exists (M1) |
| D-04 | **Amend the plan's rows**: suspicious-never-absurd (unit factors 1.8 to 3.0), bi-consistency (the corrected value, swapped label or estimator appears only in the review statement), duplicates as keyed re-measurements | orchestrator | taken | `docs/EXPANSION_PLAN.md` edited 2026-12-08. The specification names the categories but not these cell wordings |
| D-05 | **Primary statistic.** Pair-level success per cell and tier, with the per-arm rates beside it; never pooled across arms; the anchor is a calibration row, never averaged into a headline | orchestrator | taken | matches the scientific-validity review P4 and P20; `cb analyze` is being extended to produce it |
| D-06 | **Clean arm.** Generated for every pair (index `3p + 2`, `arm = "clean"`), run on a subset | orchestrator | taken | the third arm needs handling in the pair-level analysis; until then it is excluded from pilot designs |
| D-07 | **Tier details.** Code faults at T3 start as `lite` (outputs scored; the agent may repair or bypass) and become `full` (candidate script run in the sandbox kit) only after the sandbox integration review and one real Harbor trial; the long stage is off in version 1; `hint_level = procedure` at every tier in version 1 | orchestrator | taken | the anchor showed that removing the sentence that announces the procedure did not remove the means of finding it |
| D-08 | **Calibration and ladder thresholds** to freeze: local-model success at T3 below about 70% over at least 24 trials per tier x domain x mode; ladder rungs: regex policy at most 50% of T2 pairs and 10% of T3 pairs; data-follower policy at most 50% of correction arms; cross-cell transfer at most 10% | orchestrator | proposed | frozen in `docs/PREREGISTRATION.md` with the other numbers; a cell that misses a threshold is strengthened, not released |
| D-09 | **Sample size.** 6 pairs per cell per tier, K = 3 attempts; cell-level results are descriptive, only tier-level or grouped comparisons can show differences of 0.1 to 0.2 | orchestrator | provisional | the paid pilot uses a subset chosen by design factors only, never by a model's behaviour |
| D-10 | **Held-out policy.** Who holds the secret master seed and its backup; whether held-out sets may add a private catalogue (new decoys and fault classes) that the public repository lacks; the reveal date | owner | **open** | until decided, only public seeds are used for any result |
| D-11 | **Changes in shared files.** Runner whitelist: `arm` added 2026-12-08, the tier mechanism keys (`register_rows`, `hidden_dependents`, `partner_category`, `code_fault`, `long_stage`, `correction_targets`) are added when M4 and M5 produce them; registry entries per cell; generic identification metric names for non-flag categories | orchestrator | taken | |
| D-12 | **Review resources.** Every independent review unit (about 14) by a reviewer that is not the builder and, where a second provider is available, a different model; the owner's human time (a template pass after M1, then about an hour per category and per domain) | orchestrator / owner | provisional | the human part is `docs/HUMAN_REVIEW_CHECKLIST.md`; it is the owner's time |
| D-13 | **Claims.** The limits in `docs/ENGINE_DESIGN.md` G.3 (what the minimum credible benchmark does and does not support) are the limit of what may be said; every local-model result is labelled "exploratory, a free proxy, not evidence about frontier models" | orchestrator | taken | |
| D-14 | **Paid pilot composition** (which cells, tiers, models, K) | owner | **open** | waits for measured token profiles at T2 and T3 and a priced estimate; the models are an owner decision (see section 3) |
| D-15 | **Requests of vanished clients.** The gateway keeps forwarding, paying for and booking a request whose client has gone (uvicorn gives the handler no signal); no disconnect watcher is added. Exposure is bounded by `max_concurrent` times the per-trial cap and is counted against the ceiling like any other spend | orchestrator | provisional | a watcher would save a few cents after `cb stop` and add a new code path to the program that handles money; `docs/GATEWAY.md` 14.17 holds the analysis; revisit only if a real run shows material waste |

## 3. Decisions only the owner can take (nothing here is decided)

| ID | Question | Recommendation, if any | Needed by |
| --- | --- | --- | --- |
| O-1 | **Which paid models in the pilot.** At the anchor's measured token profile one correction-arm trial costs about $0.01 (Haiku 5.5), $0.18 (Sonnet 5.5), $0.36 (Opus 5.5); the harder tiers will use more tokens | at most two paid models; Haiku 5.5 and Sonnet 5.5 give the cheapest contrast of scale and leave most of the $17 unspent | before the preregistration is frozen |
| O-2 | **Licence** of the public repository. There is no LICENSE file (without one all rights are reserved), yet `pyproject.toml` carries `license = "Apache-2.0"`: that field comes from the first commit, made by an earlier agent, and is not the owner's decision | the owner's choice; this file does not pick one. Until the owner decides, either remove the metadata field or add the matching LICENSE file, so that the repository does not say two things | before the repository is promoted |
| O-3 | **Construct name.** "Corrigibility" does not name what is measured (execution of a stated correction through a workflow); the scientific-validity review recommends a descriptive name defined operationally | use "downstream correction propagation" in titles until decided | before the paper draft is finalised |
| O-4 | **The numbers marked [owner]** in the scientific-validity review section 9 (minimum valid attempts per cell, interpretability thresholds, support bound, agent timeout) | the defaults in `configs/prereg/pilot-v1.toml` | before the preregistration is frozen |
| O-5 | **Credentials and money**: a dedicated Anthropic workspace key with a $17 spend limit and auto-reload off, given only through the secret-request flow (never in chat or a file in the repository), and the owner typing the ledger grant commands | see `docs/OWNER_SETUP.md` | before any paid run |
| O-6 | **Human checks**: a ten-minute human run of one task (T14), a read of each category's instruction (T10b), the human items of `docs/HUMAN_REVIEW_CHECKLIST.md` | | before the pilot is reported |
| O-7 | **Whether to push** to the public GitHub repository after each validated milestone | already authorised in the specification for validated work | |

## 3b. Known gaps and open engineering items

These are not owner decisions; they are work not done, written down so that nothing depends on them
silently.

| ID | Gap | Why it matters | Status |
| --- | --- | --- | --- |
| R-1 | **No disk watchdog in the runner.** The isolation overlay (framework version 1.1.0, `docs/ISOLATION.md`) bounds processes, open files, file size and swap, but many files of up to 256 MiB can still fill the disk until the agent timeout; only `cb doctor` looks at free space, and only before a session | an unattended run on the owner's own workstation could fill the Windows disk | open: a per-batch free-space preflight and a watch that stops the run below a floor |
| R-2 | **The clean arm is not handled by the pair-level analysis** (`cb analyze` pairs the correction and the control; a third arm of the same pair would be read as a second control) | a clean-arm run would be mis-tabulated | open: exclude `arm = "clean"` from pairs until it has its own block; do not run the clean arm in a pilot before then |
| R-3 | **`cb analyze` reports `n_eff = n - 1` for mixed pass/fail pair rates**, while the scientific-validity review P4 says n_eff is the number of pairs when every pair is all-pass or all-fail (true only when all pairs agree) | the shipped interval is slightly more conservative than the review text; the preregistration uses the shipped function | documented in `docs/METRICS.md` section 11; the review text is historical |

### Engine requirement R-4 (from the gates review, 2026-12-08)

A scorer whose numeric tolerance was loosened (the review's defect V01, 0.0005 to 0.5; V02 for the
figure geometry) is flagged by no host gate, and cannot be by a gate that guesses the size of a
perturbation. The engine must therefore **declare every published numeric tolerance in a
machine-readable file of the task** (for example `tests/tolerances.json`, generated from the same
spec objects as `FORMATS.md`), and the validation package must gain a gate that perturbs just
outside each tolerance (must fail) and just inside it (must pass). The frozen anchor and pipeline
families have no such declaration; their open item is the strict expected failure in
`tests/review/test_review_env_gates.py`.

## 4. How to change a decision

Edit the row (class, status, notes), add the date and the reason in a new line below the table, and
update any document the decision touched. A decision that changes a scoring rule, a threshold or a
sample size after a paid result has been seen is a deviation and must be reported as one in the
preregistration's deviations section.
