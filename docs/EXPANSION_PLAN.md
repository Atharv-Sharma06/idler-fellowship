# Expansion plan: from the first environment to 24

Status: design, written 2026-12-08 before any expansion code exists. It is the contract the
builders and the reviewers work against. `docs/RESEARCH_SPECIFICATION.md` section 3 is the
requirement; this file is how it is met. Nothing here has been built or validated yet except
where a row says so.

## 1. Principles

1. **No expansion before the first environment passes its gates.** `fertilizer-measurements`
   1.1.0 (the easy anchor, `docs/FIRST_ENVIRONMENT.md`) must have its applicable gates passed and
   its independent review documented. The families below are built in parallel with that
   validation, but no environment counts as part of the benchmark until it has passed the same
   gates (section 5).
2. **Different, not superficially different.** The specification warns against tasks that differ
   only superficially. The 24 environments are therefore a grid of **3 scientific domains x 8
   correction categories**: the domain changes the data, the statistic, the artifacts and the
   figures; the category changes what is wrong and what has to be recomputed. No two cells share
   both.
3. **Difficulty is a controlled factor, not an accident.** Each instance records
   `dependency_depth` (3 to 5), `correction_form` (explicit ids, a rule, a rule needing a join, an
   inference from a note), `branches` (1 or 2), `conclusion_changes` (the correction flips a
   qualitative conclusion, or only moves numbers) and `artifact_count`. The research question
   about performance declining with depth, artifact count and correction complexity is then a
   question about recorded factors.
4. **Deterministic verification only.** Hand-maintained text is scored through tagged claim lines
   and a published vocabulary (`docs/PIPELINE_ENVIRONMENT.md` once written); code corrections are
   scored by running the agent's script in the sandbox kit (`docs/SANDBOX.md` once written) on
   hidden inputs; nothing is judged by a language model.
5. **Matched controls everywhere.** Every environment generates pairs: the correction task and a
   control with the same data, workspace and instruction wording, where the review finds nothing
   to change. Controls carry decoys (readings that look suspicious but passed review) so that
   restraint is tested, not only inertia.
6. **Public code, secret seeds.** The repository is public. Public instances use a public master
   seed; held-out instances use a secret one that never enters git; pairs share a seed
   (`seed_group = 2`) so a pair never straddles the split.

## 2. The grid

Environment ids are `C<category>D<domain>`: 8 categories x 3 domains = 24 cells = 24
environments. The anchor `fertilizer-measurements` is `E00`: the easy calibration environment the
specification asks for first, not one of the 24. Each cell yields many instances (pairs) from
seeds; a cell's difficulty factors vary across its instances where the cell allows it.

Domains, each with its own statistic, artifacts and figure:

| Domain | Scenario | Statistic | Figure | Second branch (must stay unchanged unless the correction reaches it) |
| --- | --- | --- | --- | --- |
| **D1 growth** | pot experiment, three fertilizer treatments | per-treatment mean, sd, se, difference from control | bars with error bars | survival counts |
| **D2 assay** | colourimetric enzyme assay with a calibration curve | blank subtraction, least-squares calibration (slope, intercept, R squared), inverse prediction of sample concentrations, fold change from control | calibration scatter with fitted line, bars | replicate precision (coefficient of variation) |
| **D3 germination** | seed germination counts per tray | proportion per treatment, Wilson interval, risk difference and ratio from control | bars with interval bars | seedling vigour (root length means) |

The corrections (the sentence is what the agent is told, abbreviated; "rule" means the affected
records must be found by applying it to the files):

| Category | D1 growth | D2 assay | D3 germination |
| --- | --- | --- | --- |
| **1 invalid or corrupted measurements** | C1D1: a sensor was out of calibration in sessions 4 to 6 (id list, session range, or a rule that needs the tray map join). Built as `fertilizer-pipeline`. | C1D2: the plate-reader lamp faulted for wells in columns 11 and 12 during run 3 (rule, join through the plate map) | C1D3: trays on bench 2 were contaminated by mould, their counts are invalid (rule, join through the bench map) |
| **2 units and conversions** | C2D1: site B recorded heights in inches but labelled them mm | C2D2: one standards batch was entered in mg/mL but analysed as ug/mL | C2D3: one supplier's seed counts were recorded in packs of 25 |
| **3 sample labelling errors** | C3D1: treatment labels of two trays were swapped (randomisation log) | C3D2: sample ids were transposed between two plate rows | C3D3: treatment labels of two trays were swapped |
| **4 duplicate observations** | C4D1: session 4 of one tray was entered twice under new record ids | C4D2: a plate was read twice and both reads were appended | C4D3: tray counts were pasted twice into the register |
| **5 incorrect statistical methodology (code)** | C5D1: the script uses the population sd; the protocol says sample sd and the Welch standard error | C5D2: the calibration is forced through the origin; the protocol says fit an intercept | C5D3: the script uses a Wald interval; the protocol says Wilson |
| **6 incorrect experimental metadata** | C6D1: the recorded measurement day is wrong, which changes per-day growth rates | C6D2: the recorded dilution factor is 10, it was 5 | C6D3: the recorded seeds per tray is 50 for one tray group, it was 40 |
| **7 revised inclusion and exclusion criteria** | C7D1: the amended protocol excludes plants whose baseline height was under 12 mm | C7D2: the amended protocol excludes samples below the limit of detection (blank mean plus three sd) | C7D3: the amended protocol excludes trays with fewer than 30 viable seeds |
| **8 corrections to upstream computational assumptions** | C8D1: the trimmed-mean fraction in the shared config was set wrongly | C8D2: the stock concentration of the standards in the constants file was wrong | C8D3: the germination-day cutoff constant in the config was 7, the protocol says 10 |

Verification mode per category: 1, 3, 4, 7 are data corrections (the agent edits flags, labels or
rows; the scorer reads artifacts); 2, 6, 8 are value corrections (units, metadata, config; the
scorer reads artifacts); 5 is a code correction (the scorer runs the agent's script on hidden
inputs in the sandbox kit, so a hard-coded output cannot pass).

## 3. Build order

| Wave | Work | Prerequisite |
| --- | --- | --- |
| 0 (done) | anchor family v1.1.0, independent review, 98,000-mutant differential test | |
| 1 (running) | `fertilizer-pipeline` = C1D1 with the three difficulty factors, hand-maintained documents, branches, TOML, error-bar SVG, and a reusable verifier kit; the sandbox kit for code scoring | wave 0 |
| 2 | D1 categories 2, 3, 4, 6, 7, 8 on the pipeline engine (no code execution); D1 category 5 once the sandbox kit has had an independent security review | wave 1 reviewed |
| 3 | D2 and D3, all categories: each domain is a new engine on the same kit, with its own independent scorer and mutation campaign | wave 1 reviewed |
| 4 | an independent reviewer per family (fresh context, adversarial; the standard of `docs/reviews/`) | each wave's families |
| 5 | final validation: gates, the independent scorer campaign, oracle, nop and local-model trials, concurrency re-profiling on the real tasks, checkpoint recovery | waves 2 to 4 |

Honest scope note: waves 2 and 3 are a large amount of work and this plan does not promise all 24
by any date. The benchmark is reported with exactly the environments that have passed the gates.
A partially built grid is a valid state; claiming 24 is not.

## 4. What each environment must contain

- A task family module (pure standard-library core, pydantic parameters) with `seed_group = 2`.
- A workspace of 10 to 24 files, an explicit dependency graph marking each edge `generated` or
  `manual`, a `FORMATS.md` stating every grammar and tolerance the scorer applies, and an
  instruction in which each hidden-format rule is stated.
- An oracle solution with a code path different from the scorer's; at least one negative control
  per failure class; for category 5 also controls that edit the code wrongly.
- An independent scorer written from the instruction alone and a differential mutation campaign
  (at least 50,000 structured and 20,000 byte-level mutants per family), with every
  disagreement fixed or documented.
- Recorded factors in `task.toml [metadata]` (never ids, sensors or values of the faulty data).
- A description for a reader who has not seen the code, a statement of what the environment does
  and does not measure, and a threats-to-validity paragraph.

## 5. Acceptance for an environment (the same gates as the first)

Oracle full reward on repeated runs; nop fails on correction tasks and passes controls; matched
control behaviour; deterministic generation (cross-interpreter); independent ground truth
(differential campaign); hidden-test protection and no leakage (image audit, T07a to T07c);
reproducible statistics; deliberately stale artifacts and unnecessary modifications detected
(negative controls); clean execution in fresh containers; checkpoint recovery; an independent
adversarial review; a documented scientific validity review; the human review checklist
(`docs/HUMAN_REVIEW_CHECKLIST.md`) for the gates that need a person.

## 6. Open decisions for the project owner

1. The domains: D2 and D3 are proposals; replacing them is cheap now and expensive later.
2. How many instances (pairs) per environment: the pilot needs few, the held-out set needs more.
3. Whether category 5 environments, which run agent-written code inside the verifier, may ship
   before the sandbox kit has had an independent security review (this plan says no).
4. Whether the easy anchor E00 is reported alongside the 24 or only used for calibration.
