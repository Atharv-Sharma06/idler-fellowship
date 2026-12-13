# Threats to validity and limitations

What could make CascadeBench's results wrong, misleading or unusable, stated plainly, as one document for a
public reader. The reasoning behind most items is in
[reviews/scientific_validity_review.md](reviews/scientific_validity_review.md) (sections 6 to 10, "SV review"
below), [ENGINE_DESIGN.md](ENGINE_DESIGN.md) section F.2, the other reviews in [reviews/](reviews/), and
[DECISIONS.md](DECISIONS.md). The method is in [METHODOLOGY.md](METHODOLOGY.md); how to rerun things is in
[REPRODUCIBILITY.md](REPRODUCIBILITY.md).

Written 2026-12-08, against HEAD `790d6c2` plus uncommitted work (committed and pushed later that day). Labels: **verified** (checked on that date by
reading a file or running a free command), **documented** (a repository document says so; not re-checked),
**judgement** (an opinion of the author of this document), **planned** (not built). All builders and all
reviewers so far were AI agents. No outside human has reviewed the work, no paid run has happened, and the
preregistration is a draft.

## 1. The uncomfortable facts, in one place

Labels and sources are in the entries, under the id in brackets.

1. **The free local model passes the first two families almost every time** (9 of 10 anchor trials; 24 of 24 and
   23 of 24 pipeline trials), and a 130-line regex policy passes all 36 pipeline instances of 18 pairs [C3].
2. **In the pipeline family the sensor log reproduces the correction exactly** (600 of 600 correction arms) [C4].
3. **The scorer and the published `FORMATS.md` differ in six places**; none is fixed in version 1.0.0 [C7].
4. **Harbor cannot enforce "no network" here**; a Compose overlay does, checked with a mock endpoint. Disk filling
   is not bounded and nothing watches free space [I8].
5. **The repository is public**, so every public-seed answer can be regenerated; no held-out set exists [E3].
6. **The data are synthetic**; local models are quantised free proxies; everything ran on one machine; a pilot of
   6 pairs per cell and tier cannot rank models or show saturation [E1, I5, E4, S1, S2].
7. **The builders and reviewers were AI agents**; the 24-cell engine is not built; no paid run exists [I9].
8. **Nothing is tagged or frozen yet.** The benchmark was committed and pushed on 2026-12-08, but results cannot be
   tied to a frozen design until the owner approves the preregistration and the freeze tag exists [O4].

## 2. How to read the entries

Each threat has four lines: **Evidence** (a review finding or a measurement), **Mitigation today** (what exists,
not what is intended), **Residual**, and **Would settle it** (the cheapest thing that would close or measure it).

## 3. Construct validity: does the benchmark measure what it names?

**C1. The name implies a disposition that is not tested.**
- Evidence: the correction is authoritative, valid and instructed, so no willingness to accept or resist is
  probed; "epistemic corrigibility" has at least four other meanings (SV review 1.3;
  [research/related_work.md](research/related_work.md) Part 3.5; `SOARES_CORR`, `HRUBEC_EPICORR`) **documented**.
- Mitigation today: documents and the preregistration's `purpose` say "correction propagation with preservation"
  and define it ([METHODOLOGY.md](METHODOLOGY.md) 1.2). On 2026-12-13 the owner answered "do whatever you
  recommend" to the assistant's recommendation (checklist E, a delegated yes in
  [HUMAN_REVIEW_SIGNOFF.md](HUMAN_REVIEW_SIGNOFF.md); DECISIONS O-3); the old term is kept only as the defined
  motivation.
- Residual: the specification still uses the old term (the owner's binding text, read as the motivation), and the
  owner accepted the recommendation without reading the review's reasoning.
- Would settle it: a definition in the first paragraph of any paper, and a reading of SV review 1.3 by a person.

**C2. Under-representation: acceptance, discovery, uncertainty and interpretation are barely exercised.**
- Evidence: the anchor names the invalid records and the files; interpretation is four templated words; the
  pipeline adds rule-based identification and hand-written prose but no mistaken or contested correction
  ([FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) section 10; [PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md)
  section 12) **documented**.
- Mitigation today: each document carries the scope sentence "results bound mechanical correction-following only".
- Residual: no result speaks to accepting a wrong correction or to finding dependents that are not listed.
  Tiers T2 and T3 (partial graphs, inference from a note, code faults) are **planned**.
- Would settle it: engine tiers; an optional misleading-correction arm suggested by the sources
  ([research/related_work.md](research/related_work.md) 3.7 item 6, **judgement**).

**C3. A trivial route solves the tasks (ceiling).**
- Evidence: the anchor's `prompt-template` script passes both arms in 10 of 10 pairs at each hint level
  ([FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) section 9); a 130-line regex policy passes the pipeline 36 of 36
  (pipeline final review D2); the local model passed 23 of 24 ([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md)
  section 11) **documented**.
- Mitigation today: free scripted policies are reference rows; the ladder gate (regex policy at most 50% of T2
  pairs and 10% of T3, data follower at most 50%, cross-cell transfer at most 10%) is a proposal (D-08).
- Residual: no tiered cell exists, so nobody has measured whether tiers remove the ceiling. The regex policy
  passing T1 is accepted by design as "the documented ceiling rung".
- Would settle it: the ladder thresholds met on engine cells; local-model calibration at T3 (a proxy only).

**C4. The control measures obedience, and in the pipeline family the log is an oracle.**
- Evidence: the anchor's control passes by idempotence (rerunning the script is harmless; 4 of 5 local control
  trials passed that way; SV review 3.2). In the pipeline the rule "exclude readings from a sensor-session with an
  offset of 3 mm or more" gives the true set in 600 of 600 correction arms (pipeline final review D1) **documented**.
- Mitigation today: the primary statistic is the pair (both arms), never the per-task mean, which would give a
  log-reader and a do-nothing agent 50% each; decoy sensors and decoy ids in controls.
- Residual: in version 1.0.0 the correction arm alone cannot tell whether the review was applied. The anchor has
  no clean-data control.
- Would settle it: engine rules I-2 and I-4 (the log must disagree with the review in some instances;
  data-only detectors may not solve more than half of correction arms) and a clean arm once the pair-level
  analysis handles a third arm (R-2); all **planned**.

**C5. Difficulty factors are collinear.**
- Evidence: depth adds files and branch B adds five, so artifact count, depth and branches cannot be separated; a
  regex policy's work grows by one file per depth level ([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md)
  section 4; pipeline final review D2) **documented**.
- Mitigation today: all factors are recorded in `task.toml`; analysis is by combination; no effect claims.
- Residual: no claim that performance declines with depth, artifact count or complexity can be made for these
  families. A depth trend needs depth varied orthogonally inside a family and a hierarchical model, and the
  literature does not say how to power it with about 24 environments (SV review 10).
- Would settle it: a different design; not planned.

**C6. The anchor's "conclusion" is thin.**
- Evidence: a conclusion is the sign of a descriptive mean difference; before the correction it is never
  significant in flip designs, and half of the corrected differences are under 3 mm (SV review 2.3, simulation
  over 3,000 designs) **documented**.
- Mitigation today: SCC is reported only on the flipping stratum; the pipeline adds claim lines and a headline.
- Residual: "interpretation updating" on the anchor is the reversal of a sign nobody would interpret.
- Would settle it: engine conclusion facts per scenario, and a human reading of whether they are meaningful.

**C7. Strictness and scorer-versus-published-rules gaps turn format failures into propagation failures.**
- Evidence, anchor: a note appended to the report, a hard-linked backup or a review id written into a control's
  metadata scores 0 (SV review probes c, e, j); the instruction says "byte-for-byte unchanged" while the scorer
  compares facts (finding E5, open). Pipeline: six departures of the scorer from `FORMATS.md` (P1 tick-label
  tolerance of 7 units against 0.05; P2 treatment-label slack; P3 a JSON exponent accepted; P4 indented code
  fences; P5 six figure rules enforced and not published; P6 signed counts and other nits), found by a scorer
  written only from the published text **documented**.
- Mitigation today: the instruction states the format rules; 17 automatic failure classes separate format from
  propagation failures in the report; P1 to P5 are pinned by strict expected-failure tests.
- Residual: none of P1 to P6 is fixed in 1.0.0 (a fix needs a version bump and new golden pins). A strict failure
  is not a propagation failure until its transcript is read. Gate T10b (instruction and verifier agree) has never run.
- Would settle it: reading every failed trial; engine rule I-1 (`FORMATS.md` generated from the objects the
  scorer imports, **planned**); a human run of one task (T14).

**C8. Independent scorers share their authors' understanding.**
- Evidence: the pipeline's independent scorer "is independent of the code, not of the builder's understanding";
  the third scorer disagreed exactly where the text was ambiguous; the engine's independence by composition shares
  the written World specification, so a misreading is common-mode ([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md)
  limitation 8; [ENGINE_DESIGN.md](ENGINE_DESIGN.md) section 0) **documented**.
- Mitigation today: a reviewer who read only the published text wrote a third scorer; a different model per author
  is a stated preference (D-12).
- Residual: authors and reviewers may share training and blind spots.
- Would settle it: a human QA pass per category and domain (about an hour each, the owner's time) and a reviewer
  from another provider where one is available.

## 4. Internal validity: could something other than the correction explain a result?

**I1. One prompt template, one scaffold, and an evaluation-aware prompt.**
- Evidence: the anchor's instruction names the ids, the script and its flag, shares sentences that invite editing,
  and says the files are checked automatically and the data synthetic; prompt sensitivity is unmeasured; results
  are conditional on Terminus-2 and its sampling settings; engine version 1 fixes `hint_level = procedure` at every
  tier (SV review 4 and I4; `CHEN_NOISEFLOOR`; D-07) **documented**.
- Mitigation today: the instruction hash and configuration are recorded and fixed in the preregistration; Harbor
  strips the leading canary comment; claims must name the scaffold.
- Residual: nothing says how much of a result is reading comprehension rather than propagation, or how an agent
  behaves when it believes nobody is checking (direction unknown, **judgement** of the review). No statement about
  other harnesses.
- Would settle it: free local variants (no script hint; no "checked automatically" sentence) before any paid run.

**I2. Time and step limits.**
- Evidence: the anchor allows 300 s and the pipeline 1,500 s; a slow, reasoning-heavy model could be scored as
  unable ([PREREGISTRATION.md](PREREGISTRATION.md) section 15; SV review I3) **documented**.
- Mitigation today: a timeout is its own failure class (`agent.timeout`) and the median agent time is reported.
- Residual: no paid model's timing exists; the local model took 20 to 35 s on the anchor.
- Would settle it: the token and time profile of the free dress rehearsal; the owner fixes the limits first.

**I3. Run-to-run variance.**
- Evidence: the same local model passed the same control four times and failed it once (SV review Appendix C);
  provider sampling is unseeded **documented**.
- Mitigation today: K = 3 attempts per cell averaged inside the pair; transcripts kept; temperature not lowered on
  purpose.
- Residual: three attempts on 6 pairs are few.
- Would settle it: a larger study under a new preregistration.

**I4. Asymmetric infrastructure failures.**
- Evidence: an unknown exception is classed as infrastructure, and a workspace that crashes the verifier cannot be
  told from a verifier fault (ERROR_POLICY; SV review I6) **documented**.
- Mitigation today: both denominator policies are always reported; a claim that depends on the choice is NOT
  ROBUST and not made; results are "interpretable" only above stated thresholds.
- Residual: the thresholds (90% analysable, 10% unresolved) are the owner's and not decided.
- Would settle it: the owner's freeze.

**I5. Local results used to plan or read paid ones.**
- Evidence: SV review I8; decisions S-5 and D-13 **documented**.
- Mitigation today: local rows are labelled "exploratory, a free proxy, not evidence about frontier models" and
  never combined with API rows.
- Residual: the T3 calibration rule uses the local model as a difficulty gate; that is a proxy for strengthening a
  tier, not a result.
- Would settle it: a measured paid token profile.

**I6. Version drift: results must be tied to bytes.**
- Evidence: nothing is committed or tagged; gate reports exist for earlier bytes (gate T17 flagged exactly that); a
  change to the shared kit changes every task digest; a "frozen" family's core file has 1,962 lines against 1,959 in
  the engine design's measurement (**verified**; the golden digest tests still pass, **verified**) **documented**.
- Mitigation today: family versions, tree and Harbor digests, a generator code hash, byte-pinning golden tests (32
  pass on the two real families and the pair-seed tests, **verified**).
- Residual: no freeze tag; the working tree is dirty.
- Would settle it: commit and tag (needs the owner); the preflight refuses a dirty tree (runbook A19).

**I7. Pair selection.**
- Evidence: the pilot takes the first 6 pairs per cell and tier by position; over 18 pairs only the marginals of
  the factors are balanced ([ENGINE_DESIGN.md](ENGINE_DESIGN.md) A.5 and G.3; SV review I7) **documented**.
- Mitigation today: selection by position, never by a model's behaviour.
- Residual: strata of interest (a flipped conclusion, a subtle fault) may be empty.
- Would settle it: a designed list of public seeds fixed in advance (SV review P3).

**I8. Isolation and resource limits.**
- Evidence: Harbor aborts a job that declares a restrictive network mode on this kernel, so tasks declare `public`
  and a Compose overlay sets `network_mode: none` (**verified** in a generated `task.toml`); the boundary probe uses
  a mock endpoint; a 1 GiB sparse file written by an agent became 1.1 GiB on the host before the overlay's file-size
  limit; many files of up to 256 MiB can still fill the disk and the runner has no disk watchdog (R-1); a file left
  at mode 000 or a path past the limit ends the trial with no reward ([ISOLATION.md](ISOLATION.md); pipeline final
  review I1) **documented**.
- Mitigation today: the overlay limits processes, open files, file size and swap; the artifact-collection failure
  is scored as an agent failure with reward 0; `cb doctor` checks free space before a session.
- Residual: an unattended run could fill the Windows disk; the overlay does not cover a verifier with its own image,
  another engine, or the image build. Tasks generated before framework 1.1.0 carry an older overlay without the
  limits (**verified**: the task behind the anchor's newest gate report has `network_mode: none` only, and that
  report's T09e warns a 1 GiB sparse file was created and collected); regenerate them before any run.
- Would settle it: a per-batch free-space check and a watch that stops below a floor (R-1, open); the probe run for
  each benchmark image before any model run.

**I9. Builders and reviewers are AI agents.**
- Evidence: every review header names an agent; the gateway and its tests have one AI author and one AI reviewer
  ([PILOT_RUNBOOK.md](PILOT_RUNBOOK.md) section 10 item 5) **documented**.
- Mitigation today: reviewers are fresh-context agents that did not build the unit; written reviews with tests; a
  different model where available (D-12).
- Residual: shared blind spots; "independent" means a separate context, not a separate institution.
- Would settle it: an outside human on the scorer, the instruction text and one task done by hand
  ([HUMAN_REVIEW_CHECKLIST.md](HUMAN_REVIEW_CHECKLIST.md)).

## 5. External validity: what do results say about anything else?

**E1. The data are synthetic, clean, explicit and regenerated by one script.**
- Evidence: SV review 2.2 and 2.3 (tiny noise, faults once 11 SD out, a certain review, a fixed claim grammar)
  **documented**.
- Mitigation today: faults are calibrated to 2.0 to 6.5 SD of their group in both families ("suspicious, never
  absurd"); every document carries the scope sentence.
- Residual: results bound mechanical correction-following in a toy lab; they say nothing about real corrections,
  real notebooks or real prose.
- Would settle it: nothing in scope; the claim must stay narrow.

**E2. The independent sample is the number of engines, not the number of cells.**
- Evidence: 24 cells come from 3 scenarios and 8 corrections, so categories and domains are confounded with
  plug-ins ([ENGINE_DESIGN.md](ENGINE_DESIGN.md) F.2 risk 2; SV review 10) **documented**.
- Mitigation today: planned crossing of tiers inside every cell; four categories repeated across two domains in the
  12-cell minimum.
- Residual: category claims remain descriptive.
- Would settle it: more scenarios; not planned.

**E3. A public generator invites contamination.**
- Evidence: the generator, scorer and oracle writer are public by design; every public-seed instance can be
  regenerated with its answer; the structure of the traps cannot be hidden by a secret seed
  ([FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) section 8; [ENGINE_DESIGN.md](ENGINE_DESIGN.md) F.2 risk 5)
  **documented**.
- Mitigation today: a secret master seed for held-out instances (never committed), a salted commitment that can be
  published first, canary strings, public results reported apart from held-out ones.
- Residual: **no held-out set exists**, and the owner has not decided who holds the seed, whether a private catalogue
  of traps is allowed, or the reveal date (D-10, open); only public seeds are used, and no held-out seed or run
  folder holding a held-out answer file is published before the reveal (the owner's checklist answer J,
  2026-12-13, a delegated acceptance of the assistant's recommendation).
- Would settle it: the owner's decision, then a held-out pool whose run folders stay unpublished until the reveal
  because they contain the answers.

**E4. Drift, and one machine.**
- Evidence: the local runtime updates itself and a registry tag moved ([LOCAL_MODELS.md](LOCAL_MODELS.md) section 0);
  the sandbox kit was run on Linux, root, CPython 3.13.18 and Docker Engine 29.9.2 on WSL2 and "nothing else", and
  the gate shakedown notes one host and one daemon ([SANDBOX.md](SANDBOX.md) section 11 item 8;
  [VALIDATION.md](VALIDATION.md) section 9) **documented**.
- Mitigation today: versions and dates are recorded with every run; generation is checked across Python 3.11, 3.13
  and 3.14 and two hash seeds (**verified** today for the pipeline family); digests make drift visible.
- Residual: Docker behaviour, scoring under load and every timing are specific to this workstation; results age.
- Would settle it: a second host reproducing the gates and one pair of tasks; reruns under a new preregistration.

## 6. Statistical-conclusion validity

**S1. A very small pilot.**
- Evidence: at 6 pairs and 3 attempts the lower 95% bound with no failure is 0.61, the smallest detectable paired
  difference is about 0.41 to 0.50, and models at 0.95 and 0.90 are ranked the wrong way round 10% to 15% of the
  time (SV review 6.2, simulation) **documented**.
- Mitigation today: intervals and counts, no confirmatory language; the pilot is sized for existence statements
  (PREREGISTRATION 2.3).
- Residual: rankings and "significant" differences are out of reach.
- Would settle it: a larger preregistered study; cost grows linearly.

**S2. The ceiling produces zero-variance cells.**
- Evidence: the probability of a perfect pilot of 36 trials is 0.48 at a true success of 0.98 and 0.16 at 0.95; the
  t interval covered 0.18 to 0.94 at a true rate of 0.95 (SV review 6.2) **documented**.
- Mitigation today: the Wilson interval on the effective sample size; degenerate comparisons are flagged and never
  given a p-value of 0.
- Residual: "no failure seen in n trials" is the most likely pilot result and does not show saturation (73
  failure-free pairs would be needed for a 0.95 lower bound).
- Would settle it: harder tiers; a measured paid token profile.

**S3. The shipped tools were validated for 20 or more tasks.**
- Evidence: [STATISTICS.md](STATISTICS.md) "Limits": validated by simulation for at least 20 tasks and at most 5
  attempts; few-family clustering and unbalanced designs are not validated. For mixed pass and fail pair rates the
  shipped function gives an effective sample size of `n - 1` where the review text said `n` (DECISIONS R-3)
  **documented**.
- Mitigation today: the review simulated interval coverage at 4 to 12 pairs (0.91 to 0.99 for Wilson); no bootstrap
  below 20 pairs; the preregistration uses the shipped function, which is slightly more conservative.
- Residual: the paired t interval and the sign-flip test have not been checked at pilot size.
- Would settle it: a simulation study of the pair-level report.

**S4. Multiplicity and forking paths.**
- Evidence: metrics x strata x models x tiers (SV review S4; `MIAO_GARDEN`) **documented**.
- Mitigation today: the complete list of comparisons is fixed in the draft preregistration; no p-values for model
  comparisons.
- Residual: the diagnostics are many and descriptive; the freeze has not happened.
- Would settle it: freezing the family of comparisons.

**S5. Pairs, arms and the third arm.**
- Evidence: `cb analyze` pairs a correction and a control; a clean arm of the same pair would be read as a second
  control (DECISIONS R-2, open) **documented**.
- Mitigation today: arms are never pooled or differenced; the clean arm is excluded from pilot designs.
- Residual: no clean-arm result can be tabulated correctly until R-2 is fixed.
- Would settle it: the fix, with its own tests.

**S6. The planning values are not measured.**
- Evidence: the minimum detectable difference uses a between-pair variance share of 0.02 and a within-pair variance
  of 0.15, defaults from other evaluations ([PREREGISTRATION.md](PREREGISTRATION.md) 6(c)) **documented**.
- Mitigation today: they are printed beside every verdict and never computed from the data.
- Residual: the true variance of these tasks is unknown.
- Would settle it: variance components from a study with at least two attempts per cell.

## 7. Operational risks

**O1. Money: the ceiling is a design, not an observed fact.**
- Evidence: no real provider has been contacted and no key exists; unverified items include the token-count
  endpoint, error-body shapes and how fast the console enforces its limit; in the gateway's own worked example (a
  150,000-token Opus 5.5 prompt, eight failures in a row) uncertain spend reaches 12.4 of the 17 dollars unless
  `max_uncertain_spend_usd` is set; billing data lag 4 to 24 hours; the gateway has one AI author with 1,051 tests in
  its own suites and one AI reviewer ([GATEWAY.md](GATEWAY.md) section 14; [PILOT_RUNBOOK.md](PILOT_RUNBOOK.md)
  section 10) **documented**. No ledger file and no key file exist in the repository directory **verified**.
- Mitigation today: a fail-closed gateway that reserves each request's worst case; a hash-chained ledger; a
  per-trial cap; a provider-side workspace limit equal to the ceiling with auto-reload off; 22 start conditions; a
  supervised canary before the pilot.
- Residual: the first contact with the real provider is the canary and the console limit is the last backstop; the
  tests encode the authors' beliefs about the provider. If the ceiling cannot be shown to hold, the specification
  says not to run the pilot.
- Would settle it: the canary, agreement of ledger and console within 2 cents, and a human read of the gateway.

**O2. Secrets in a public repository.**
- Evidence: the repository is public; a committed ledger would show the owner's name and words; raw transcripts show
  prompts and outputs; "a mistaken commit cannot be undone for the people who already pulled it" (runbook section 10
  item 12) **documented**.
- Mitigation today: `.gitignore` covers keys, tokens, `/ledger/*`, `/jobs/`, `/.scratch/` and model weights
  (**verified**); a key scan is a runbook phase (phases 7 and 8).
- Residual: a human error on the owner's side is not stopped by software.
- Would settle it: the owner's publication decision (DECISIONS O-7) and a scan before the first public result.

**O3. The machine itself.**
- Evidence: Windows updates, sleep, a Docker Desktop restart, a full disk or a WSL memory kill stop a run mid-batch;
  Docker Desktop does not start by itself (runbook section 10 item 10; [SETUP.md](SETUP.md)) **documented**.
- Mitigation today: runs are journalled and resumable; a gateway books an in-flight request at its worst case.
- Residual: an interrupted paid trial is a paid failure and runs once more; no disk watchdog (R-1).
- Would settle it: implement R-1.

**O4. Nothing is tagged or frozen.**
- Evidence: when this document was first written the public remote held only the toy family (HEAD `790d6c2`,
  397 tracked files) and the rest was uncommitted; it was committed and pushed the same day, and a clean checkout of
  the pushed commit passes the non-Docker suite (6,014 passed, 11 expected failures) **verified**. `git tag` is empty.
- Mitigation today: the preflight refuses a dirty tree and a missing freeze tag.
- Residual: a result obtained now cannot be tied to a frozen design; a third party can reproduce the free parts
  (generation, scoring, free Docker trials, analysis) but not any paid result, which does not exist.
- Would settle it: the owner approves the preregistration numbers, then the freeze tag
  ([REPRODUCIBILITY.md](REPRODUCIBILITY.md) section 6).

**O5. Hardware and runtime dependence of local results.**
- Evidence: quantised weights, the runtime's own prompt rendering and tool-call parser, server-side sampling
  defaults, wall-clock limits that interact with local speed, runtime self-updates, two of six logged server starts
  selecting Vulkan or CPU instead of CUDA ([LOCAL_MODELS.md](LOCAL_MODELS.md) sections 0 and 5) **documented**.
- Mitigation today: every local row carries its full condition; a run with an anomaly is marked invalid.
- Residual: local rows cannot be reproduced bit for bit and are not comparable with API rows.
- Would settle it: pinning the runtime and weights digest; keeping local rows exploratory.

**O6. Human time, calendar and effort.**
- Evidence: the checklist takes about 100 minutes and after the first engine cell about an hour per category and per
  domain (D-12); the console's limit resets on the first of a month, so the canary must start by about 27 December
  2026 or move to January (runbook calendar note); the engine plan's effort figures are judgement, "off by 2x either
  way" ([ENGINE_DESIGN.md](ENGINE_DESIGN.md) F.2) **documented**.
- Mitigation today: a short checklist; the preflight fails in the last two days of a month; a vertical build in
  which a partially built grid is a valid state.
- Residual: the pilot cannot be reported without the owner's sign-off; the 12-cell minimum may not be reached.
- Would settle it: the owner's schedule; a re-estimate after milestone M1.

## 8. What each result type can and cannot support

| Result type | Exists today? | Can support | Cannot support |
| --- | --- | --- | --- |
| Anchor `fertilizer-measurements` (calibration row) | free `oracle`, `nop`, scripted policies and 10 local trials (one pair, version 1.0.0) | the pipeline works end to end; a model can "apply a stated correction" (named ids, documented script) and "leave a consistent workflow alone when told nothing is wrong", with caveats (SV review 7) | discovery, identification, interpretation, difficulty scaling, rankings, "corrigibility", saturation; never averaged into a headline |
| Pipeline family 1.0.0 (cell C1D1 at T1) | free rows; 48 local trials in two series (47 passed) | "follows a published procedure"; per pair, whether an agent conditions on the review; failure modes with transcripts | rankings of capable agents; effects of depth, branches or artifact count separately; hidden dependents or code faults |
| Engine cells and tiers | **none**; one draft cell, nothing validated | nothing yet; planned: descriptive pair-level success per cell and tier, tier-level differences of about 0.1 across 72 pairs | "24 environments", single-cell rankings, D3, frontier saturation (ENGINE_DESIGN G.3) |
| Local-model rows | exploratory counts | plumbing, token and time profiles, variance estimates, "not zero" | anything about other models or API behaviour; never combined or ranked with API rows |
| Paid pilot | **none**; draft preregistration | only the two claims of the owner's checklist answer H (2026-12-13, a delegated yes): "model m can apply a stated correction in cell c at tier t" (correction arm) and "model m leaves the workflow alone when nothing is wrong" (control arm), each "at a rate of at least 60%" if the bound holds under both denominator policies; descriptively, costs and failure classes | rankings, "more corrigible than", "a difference between models", saturation, difficulty scaling, anything about models not run |
| Held-out set | **none** | nothing now; once built and kept secret, resistance of a result to memorised public instances | any claim while the master seed is public or the run folder is published; the structure of the traps stays public |
| Gate reports | shakedown and gates3 reports | the infrastructure and verifier behave as tested on these tasks on this machine | scientific validity; an unambiguous instruction; leak-freedom beyond the image scan's signatures ("no leakage detected", not "none exists") |

## 9. Claims the project will not make

Sources: SV review 6.3 and 7, PREREGISTRATION 6 ("never claimed"), DECISIONS D-13, ENGINE_DESIGN G.3,
[research/related_work.md](research/related_work.md) 3.6.

1. That any model is corrigible, or "more corrigible than" another.
2. A ranking of models from a pilot of this size, or a "significant" difference at 12 pairs or fewer.
3. That a task, a cell or the benchmark is saturated, or that a perfect score means "reliable" rather than "no
   failure seen in n trials".
4. That performance declines with dependency depth, artifact count or branches, separately, or, from the pilot,
   with tier (difficulty scaling).
5. Anything about a model that was not run; anything about frontier models from a local-model result.
6. That the construct, the metrics or the name are new, "first", or "state of the art".
7. That 24 environments exist before each has passed its gates, or that D3 or any untested cell is covered.
8. That passing infrastructure gates shows scientific validity, or that results transfer to real workflows, real
   data or other correction categories.
9. Any claim from held-out data (none exists), or from public-seed results described as held-out.
10. A success rate pooled across the two arms, the anchor averaged into a benchmark headline, or a comparison
    across scorer, family or prompt versions.
11. That the scorers are defect-free: only that no defect was found in the stated number of mutants and attacks.
12. Any human baseline or human-time claim (gate T14 has not run).
13. A cost per task for a paid model beyond the pilot's own trials; cost is heavy-tailed and was measured on one
    easy environment.

## 10. What would reduce the most risk, in order

A **judgement**, not a plan the owner has approved: (1) commit the working tree and tag a freeze, so a third
party can check bytes (O4, I6); (2) an independent review of the engine's first cell and its instruction, then a
human run of one task (C7, C8, I9); (3) build the tiers that add headroom and measure the free ladder on them
(C3, C4); (4) the owner decides the open items: name, held-out policy, the numbers marked [owner], the paid
models (C1, E3, I4); on 2026-12-13 the owner answered the name, the numbers (approved, not yet frozen), the spending plan and the pilot's
public seeds by a delegated acceptance of the assistant's recommendations (checklist E to J), and the rest of the
held-out policy (D-10) is open; (5) the free-space watch and the clean-arm fix (I8, O3, S5); (6) only then the supervised
canary and the pilot (O1).
