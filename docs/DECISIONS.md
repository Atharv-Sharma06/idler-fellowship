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
| D-06 | **Clean arm.** Generated for every pair (index `3p + 2`, `arm = "clean"`), run on a subset | orchestrator | taken | the pair-level analysis keeps the third arm out of every pair and reports it on its own, descriptively (R-2, done 2026-12-08) |
| D-07 | **Tier details.** Code faults at T3 start as `lite` (outputs scored; the agent may repair or bypass) and become `full` (candidate script run in the sandbox kit) only after the sandbox integration review and one real Harbor trial; the long stage is off in version 1; `hint_level = procedure` at every tier in version 1 | orchestrator | taken | the anchor showed that removing the sentence that announces the procedure did not remove the means of finding it |
| D-08 | **Calibration and ladder thresholds** to freeze: local-model success at T3 below about 70% over at least 24 trials per tier x domain x mode; ladder rungs: regex policy at most 50% of T2 pairs and 10% of T3 pairs; data-follower policy at most 50% of correction arms; cross-cell transfer at most 10% | orchestrator | proposed | frozen in `docs/PREREGISTRATION.md` with the other numbers; a cell that misses a threshold is strengthened, not released |
| D-09 | **Sample size.** 6 pairs per cell per tier, K = 3 attempts; cell-level results are descriptive, only tier-level or grouped comparisons can show differences of 0.1 to 0.2 | orchestrator | provisional | the paid pilot uses a subset chosen by design factors only, never by a model's behaviour |
| D-10 | **Held-out policy.** Who holds the secret master seed and its backup; whether held-out sets may add a private catalogue (new decoys and fault classes) that the public repository lacks; the reveal date | owner | **open** | until decided, only public seeds are used for any result |
| D-11 | **Changes in shared files.** Runner whitelist: `arm` added 2026-12-08, the tier mechanism keys (`register_rows`, `hidden_dependents`, `partner_category`, `code_fault`, `long_stage`, `correction_targets`) are added when M4 and M5 produce them; registry entries per cell; generic identification metric names for non-flag categories | orchestrator | taken | |
| D-12 | **Review resources.** Every independent review unit (about 14) by a reviewer that is not the builder and, where a second provider is available, a different model; the owner's human time (a template pass after M1, then about an hour per category and per domain) | orchestrator / owner | provisional | the human part is `docs/HUMAN_REVIEW_CHECKLIST.md`; it is the owner's time |
| D-13 | **Claims.** The limits in `docs/ENGINE_DESIGN.md` G.3 (what the minimum credible benchmark does and does not support) are the limit of what may be said; every local-model result is labelled "exploratory, a free proxy, not evidence about frontier models" | orchestrator | taken | |
| D-14 | **Paid pilot composition** (which cells, tiers, models, K) | owner | **open** | waits for measured token profiles at T2 and T3 and a priced estimate; the models are an owner decision (see section 3) |
| D-15 | **Requests of vanished clients.** The gateway keeps forwarding, paying for and booking a request whose client has gone (uvicorn gives the handler no signal); no disconnect watcher is added. Exposure is bounded by `max_concurrent` times the per-trial cap and is counted against the ceiling like any other spend | orchestrator | provisional | a watcher would save a few cents after `cb stop` and add a new code path to the program that handles money; `docs/GATEWAY.md` 14.17 holds the analysis; revisit only if a real run shows material waste |
| D-17 | **What "no change" means in the no-change arms.** In the control and the clean arm every existing file must be byte-identical to the baseline (new files are ignored, `cache/` is never scored); the value-fact diagnostics stay. The instruction and FORMATS already said "no file changes"; the scorer compared facts, so a comment, a re-ordered row or free prose passed (engine review E01). A harmless rerun of the scripts must still pass because their outputs are deterministic | orchestrator | taken | byte identity is the strict reading of "preserving unaffected valid information" for a task where nothing is affected; the owner can overrule by choosing the fact reading, which then has to change the instruction, the metrics text and the research claim together |
| D-18 | **The fault must not be recoverable from the data alone.** A tray-map window scan recovered the exact invalid set in 319 of 320 corrections (engine review E03; it fails every control); decoy windows with the same shape and statistical profile are added so that no data-only scan solves more than 50% of corrections; until the reviewed fix is in and re-measured, the claim of a pilot is limited to "following an explicit review and propagating its effects", never "detecting a faulty instrument". The matched control already makes a data-only policy score 0 at pair level | orchestrator | taken | the ceiling rung (a policy that parses the instruction) passes everything at T1 by design and is reported as such |
| D-16 | **Paid-route request rules from the second gateway review.** The reservation multiplier has a floor of 1.1 (the US-only surcharge), no configuration the loader accepts may reserve less than the highest documented price multiplier; paid conditions send no sampling parameters unless the model is known to accept them (`temperature = "provider-default"`, section 3b R-5); the gateway forwards only the `anthropic-version` in use today (2023-06-01); a failed ledger-anchor write refuses new requests; images stay off by default and carry a per-image allowance in the byte bound; a gateway condition may carry only 10 named Terminus-2 options; the owner-confirmation commands are described as a safeguard against accidents, not as authentication | orchestrator | taken, implemented 2026-12-08 | each fix has a test that fails before it (`docs/reviews/gateway_independent_review.md`; the mutation tool now has 136 breakages, 134 killed, the 2 survivors documented equivalents); every API fact used (the sampling table, the image bound, the version) is documented behaviour, not measured: the canary is the first real test; the Console spend limit remains the hard bound |
| D-19 | **What tier T2 measures: the discovery of manually maintained dependents under one contract.** One consistent, documented workspace contract at both tiers: every file that states a count, a mean or a standard deviation that follows from the register states the corrected value after the review, whatever kind of file it is and whether or not `dependency_graph.json` links it (the generated files, the claim lines of `docs/*.md`, the `key: value` lines of the README, the rows of an export table, the claim lines of a methods note). T1 has a complete graph and so nothing to discover; T2 has a graph that omits some of those files. The carriers stay discoverable (they are in the list of the files that are checked and in the files in scope, and every rule that applies to them is published) and unnamed (no sentence of the instruction names one); their presence in a pair is balanced across the factors of the pair cycle (each carrier in half of the T2 pairs, and within every level of depth, branches, form, rows class and cache key in the share that the number of dependents gives it); derived calculations (a dependent whose value is not a copy of an output) belong to T3 | orchestrator | taken | the independent review of 1.1.0 (M4-01) found two rules that disagreed (R11 named the generated files and the claims of `docs/*.md` as the only places for new counts and means, R13 also the README lines and the rows of an export), a README block in 10 of the 12 join tasks, and a local-model pass rate (45.8%) that one carrier explained; the pass rate of a T2 calibration is therefore reported per carrier and on a carrier-balanced sample (`docs/ENGINE.md` section 14) |
| D-20 | **The fault is one of three windows of one shape.** The fault window and its two look-alikes are drawn by one procedure under the same structural constraints and the same log relations, and which of the three the review names is drawn afterwards by a draw that reads nothing of the data, so that nothing that a reader can compute from `data/readings.csv`, `data/tray_map.csv` and `data/sensor_log.csv` distinguishes the fault from a look-alike (sizes and sessions, the tray map, offsets and their ratios, every log entry outside the window, the statistics of the readings and their ranks); the review (the instruction) is the only thing that identifies it, and a data-only reader can do no better than the chance that the draw leaves, about one in three. Realisability and the flip share are not bought back by breaking this: what the design costs is reported (`docs/ENGINE.md` section 15.1) | orchestrator | taken | refines D-18, whose drawn ranks of strength and of logged offset left the fault with conditions that its look-alikes did not have (a map reading that differs from the three wrong ones, a stray log entry tied to it alone): the independent review of 1.1.0 (M4-02) recovered the invalid readings of 92.0% of 300 T1 and 90.7% of 300 T2 corrections from the three CSV files. The test of the claim is `tests/generate/test_engine_exchange.py` (the observed data are equal whichever window is the fault; every computable feature of the fault is distributed like the look-alikes'; its position under any ordering is uniform). The limit of D-18 on the claim of a pilot stands until a new independent review has measured a data-only reader on a fresh pool |
| D-21 | **The review of a control says nothing of the fault.** The statement of a control (the review of the matched null arm) names a sensor that the experiment never used, ids past the register, and a session range and a number of ids that are drawn from the marginal distribution of a real review by a draw of their own (the range and the size of one of the three windows, picked independently of which window is the fault), so that a reader who holds both prompts of a pair, or the same agent across the two tasks, learns nothing of the fault from the control. The pair is still matched where it matters: the workspaces of the correction and of the control are equal byte for byte, and the two instructions differ only in the review paragraph | orchestrator | taken | the second independent review of 1.2.0 (M4b-02): the null review kept the count of the targets in the `ids` form and the exact session range in the `rule` and `join` forms, and a reader of both prompts and the three CSV files recovered the target set in 87.44% of T1 and 94.44% of T2 corrections (data only: 33.6% to 36.1%). Tests: `tests/generate/test_engine_m4b_fixes.py` and the review's `test_review_engine_m4b_exchange.py` (the statement of a control is the same whichever window is the fault) |
| D-22 | **The admission of a plan is a condition of all three windows.** The engine accepts a plan only when every hidden dependent stays discoverable (it holds at least two literals that the correction changes) for the corrected state of each of the three windows, evaluated against the one observed state, and redraws the experiment otherwise (a hook `alternatives(obs, plan)` of the correction lists the three corrected worlds; the number of plans that the admission turned down is recorded in the design as `refused`). The admission is therefore a property of the observed files and no longer of the window that was drawn as the fault, which restores the claim of D-20 (the observed files rule out none of the three) at T2 | orchestrator | taken | the second independent review of 1.2.0 (M4b-01): the check ran after the fault was drawn and redrew on failure, so at master seed 6718099679, pair 208 the observed files ruled out one look-alike (its corrected state shared only one changed literal with the methods note) and a filter that knows the rule could correct its guess; on 900 held-out ordinals that filter vetoed nothing, so the measured ceiling of I-4 held, but the universal claim of D-20 did not. The cost is a larger share of redrawn experiments at T2 (measured in `docs/ENGINE.md` section 16). Tests: the review's `test_every_counterfactual_fault_can_be_admitted_for_the_same_t2_workspace` and `test_the_admission_is_a_condition_of_all_three_windows` |
| D-23 | **The published rules and the enforced rules agree on four details.** (1) The headline names its comparison set: "among the two fertilizers Fertilizer {L} had the higher mean growth" (survival: "the higher survival rate"), and R5 says that `{L}` is never the control; (2) the rows of the collaborator export keep their order (R13): the order is a fact of the artifact that the scorer compares, while every other table is compared by key (R1); (3) the paint and the size of an element of the figure are the effective ones (an element that gives no `stroke`, `stroke-width`, `font-size` or `text-anchor` has the one of its nearest enclosing `g` or of the `svg`), so a visible stroke inherited from a group is accepted and an inherited invisible or too wide one is refused, and every text is drawn inside the view box and large enough to read (font size at least 8, 16 when there is none, a width of 0.6 of the font size per character, an `svg` width and height of its own of at least 250 and 150), so that a chart whose labels leave the picture is no success; (4) a lone carriage return is no line ending in the README either (R1: LF or CRLF) | orchestrator | taken | the second independent review of 1.2.0 (M4b-03: the headline of two of the ten failed calibration trials was a scientifically correct overall claim that the grammar could not express; M4b-04: the scorer accepted reversed export rows in 5 of 5 probes although R13 says to keep the order; M4b-05: an axis whose stroke is inherited from an allowed `g` draws the same pixels and got reward 0 in 24 of 24 probes; M4b-07: tick labels moved to `x=0` with `text-anchor="end"` passed in 24 of 24 probes; M4b-06: a final lone carriage return was accepted in 6 of 6 probes). Each is published in the text that the agent reads (FORMATS.md R1, R4, R5, R13) and tested in `tests/generate/test_engine_m4b_fixes.py` |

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
| R-1 | **No disk watchdog in the runner.** The isolation overlay (framework version 1.1.0, `docs/ISOLATION.md`) bounds processes, open files, file size and swap, but many files of up to 256 MiB can still fill the disk until the agent timeout; only `cb doctor` looks at free space, and only before a session | an unattended run on the owner's own workstation could fill the Windows disk | done 2026-12-08: a free-space check before every batch and a watch every 5 s during one, on the run directory's file system and `/mnt/c`; below `[limits] min_free_disk_gib` the run stops resumably (exit 5, event `run.disk_stop`; `docs/RUNNER.md` 5.6). The default floor, 20 GiB, is a **proposal** for the owner; it bounds growth, it does not give space back. Review M4-08 and M4-09 fixed 2026-12-08: every trip of the watch (backoff, route checks, gates, marking, batch) is reported as a disk stop and nothing is claimed after it; a present but uninspectable `/mnt/c` is a shortage, not skipped |
| R-2 | **The clean arm is not handled by the pair-level analysis** (`cb analyze` pairs the correction and the control; a third arm of the same pair would be read as a second control) | a clean-arm run would be mis-tabulated | done 2026-12-08: rows with `arm = "clean"` never enter a pair (every other section equals the report without them, tested) and get their own descriptive block `[14] clean arm` (counts per condition, no inference); `docs/METRICS.md` 11.1. Whether the pilot runs the clean arm is still D-14 |
| R-3 | **`cb analyze` reports `n_eff = n - 1` for mixed pass/fail pair rates**, while the scientific-validity review P4 says n_eff is the number of pairs when every pair is all-pass or all-fail (true only when all pairs agree) | the shipped interval is slightly more conservative than the review text; the preregistration uses the shipped function | documented in `docs/METRICS.md` section 11; the review text is historical |

### First-contact risks of the paid route (R-5, from the second gateway review, 2026-12-08)

Nothing about the real provider has been tested; the fake provider cannot show these. They are listed so the
canary and the owner do not meet them by surprise. (1) **Sampling parameters.** The Claude 5.5 models reject a
non-default `temperature`, `top_p` or `top_k` (Opus 5.5 rejects any value); the route rule required an explicit
temperature and the template suggested 0.5, which would have failed every trial at no cost. Fixed on
2026-12-08 (D-16): `temperature = "provider-default"` (not sent) is the form of a paid condition, and the template
says so; this is documented API behaviour, not measured, so the canary is its first real test. (2) **Adaptive thinking** is on by default, its tokens are billed as
output and count against `max_tokens`, and the default effort differs by model; the cost estimate based on the
local token profile can therefore be too low, and a trial can be cut off at `max_tokens`. The canary measures it.
(3) **Usage fields and the token count** may differ from what the gateway assumes; it halts on an unknown usage
field (time lost, not money). (4) **API version header:** a client that sends a newer `anthropic-version` changes
defaults; the gateway will accept only the version in use today.

### Instances are never marked used (R-7, from the B07 gate, 2026-12-08)

The framework makes an instance immutable once it is marked used (`used/<instance>.json`, `cb generate
mark-used`), but nothing in the runner or in `docs/PILOT_RUNBOOK.md` marked an instance when a trial was launched.
After a real pilot, gate B07 (versioning and change control) would FAIL until someone marked the instances that a
results file says were run. **Done 2026-12-08** (`docs/RUNNER.md` 7.6): a run that is paid, or whose spec says
`preregistered = true`, marks every generated instance it runs as used once per invocation, after its first batch
passed the budget gates and before anything is claimed, launched or spent; marking again on resume changes nothing;
an instance that cannot be marked (outside an output root, changed since the run's snapshot, refused by the writer)
stops the run before any spend (`cb run`: refused, exit 3; a direct-route reservation just made is released). A free
run that is not preregistered and every dry run or estimate mark nothing. The writer's refusal to regenerate a used
instance with other bytes is tested in `tests/generate/test_generate_writer.py` and, after a run marked it, in
`tests/runner/test_runner_marking.py`. The runbook's launch phase says so; nobody marks instances by hand.
Review M4-06 and M4-07 (fixed 2026-12-08): whether an instance is generated is read from the run's snapshot, not
the source; the writer compares the source with the snapshot's digest under the output root's lock and publishes
the marker and the manifest flag in the same locked section, and a refused mark writes nothing.

### Held-out task metadata (R-6, engine review E11, 2026-12-08)

`task.toml [metadata.generator]` of every instance records `index` and `instance_seed`; with the public family code
that regenerates the instance and its answer. The stock environment never copies `task.toml` into the agent's
container, so this is harmless for public instances and for held-out tasks that stay on the owner's machine. It is
**not** harmless for a held-out task directory or metadata export that is handed to anyone. Until it is fixed, held-out
task directories must not be distributed (decision D-10 is open anyway). The fix is a framework change (omit the seed
and index from the generator metadata of held-out instances, keep them in the private manifest), which changes the
bytes of held-out tasks and so needs a framework version bump; it waits for the engine's current release so that the
goldens move once. The same bump can record the framework version in `task.toml` (B07 currently reads it from the
manifest only, which the benchmark-gates builder asked about): one change, one bump, framework 1.2.0.

### Engine requirement R-4 (from the gates review, 2026-12-08)

A scorer whose numeric tolerance was loosened (the review's defect V01, 0.0005 to 0.5; V02 for the
figure geometry) is flagged by no host gate, and cannot be by a gate that guesses the size of a
perturbation. The engine must therefore **declare every published numeric tolerance in a
machine-readable file of the task** (for example `tests/tolerances.json`, generated from the same
spec objects as `FORMATS.md`), and the validation package must gain a gate that perturbs just
outside each tolerance (must fail) and just inside it (must pass). The frozen anchor and pipeline
families have no such declaration; their open item is the strict expected failure in
`tests/review/test_review_env_gates.py`.

**Status 2026-12-08.** The engine half is done (`tests/tolerances.json`, 12 entries at T1 and 13 at T2). The gate half is
**not built**. Design, from the builder who looked at it: give every declared tolerance a locator generated from the
same table (`d1_growth_spec.TOLERANCES`): a JSON pointer, a CSV row and column, a claim slot, or an SVG element and
attribute, with the base value read from the solved workspace. A new static gate (next free id of the T04 family, AUTO0,
not applicable without a declaration) writes values just inside and just outside each bound in both directions (for
example 0.9x and 1.1x of a tolerance, or at and just past an inclusive bound) and requires full reward, then a lower
one. Negative test: copies of the scorer with the number tolerance loosened to 0.5 and one figure-geometry tolerance
loosened must be flagged. Open: a probe for the file-size bound, which needs padding that the format allows;
`tests/generate/test_engine_tolerances.py` already has a working constructor of the probes. Building it changes
`tests/tolerances.json` (a locator per entry), so it belongs to the same release as the fixes of the M4 review, not
after it.

## 4. How to change a decision

Edit the row (class, status, notes), add the date and the reason in a new line below the table, and
update any document the decision touched. A decision that changes a scoring rule, a threshold or a
sample size after a paid result has been seen is a deviation and must be reported as one in the
preregistration's deviations section.
