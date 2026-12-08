# Scientific validity review of the first environment

`fertilizer-measurements` version 1.1.0 (the easy anchor, "E00") and its place in the planned
benchmark. Reviewer: sub-agent `sci` (measurement validity: psychometrics and experimental design),
2026-12-08. Companion: [HUMAN_REVIEW_CHECKLIST.md](../HUMAN_REVIEW_CHECKLIST.md) (what a person must
look at and decide). This is the "documented scientific validity review" of
`docs/RESEARCH_SPECIFICATION.md` section 8 and row 14 of `docs/VALIDATION.md` section 9.

**What this review is not.** It is not a code review: the scorer and generator had an adversarial
review by their fixer ([fertilizer_environment_review.md](fertilizer_environment_review.md)) and a
fresh one is owed separately. It ran no model and spent nothing. It is an agent's judgement, not
human validation: items marked "owner" need a person.

**How claims are labelled.** `[verified]`: observed in this review with a zero-cost command
(Appendix A gives the command and where the output is). `[docs]`: stated by a repository document
and not re-checked. `[sim]`: a simulation I wrote and ran (scripts in `.scratch/sci/`, local and
gitignored). `[judgment]`: my reading. `[KEY]`: an entry of `docs/research/related_work.md`;
`[rigor:KEY]`: an entry of `docs/research/benchmark_rigor.md`; "no source" where I know of none. I
searched nothing on the web and added no sources.

**What was reviewed.** Family version 1.1.0 from the working tree of 2026-12-08 (HEAD `790d6c2`; the
family source `fertilizer*.py`, `docs/FIRST_ENVIRONMENT.md` and `docs/METRICS.md` are untracked
files [verified]), Harbor 0.28.0, Python 3.13.18. Instances: `cb generate generate --family
fertilizer --seed-name sci --seed 20261210 --public --indices 0-5 --out .scratch/sci/gen`
(manifest digest `d3eadb2d...`): three pairs, a correction (index 2k) and its matched control
(2k+1) each.

Contents: [0 summary](#0-summary-and-verdict) - [1 construct](#1-construct) -
[2 content and face validity](#2-content-and-face-validity) - [3 control design](#3-the-control-design) -
[4 internal validity](#4-internal-validity-and-confounds) - [5 metrics](#5-the-metrics) -
[6 small-pilot statistics](#6-statistical-validity-for-a-small-pilot) -
[7 what results support](#7-what-a-result-on-this-environment-can-and-cannot-support) -
[8 threats](#8-threats-to-validity) - [9 preregistration](#9-recommendations-for-preregistration) -
[10 verdict](#10-verdict) - [Appendices](#appendix-a-evidence-log)

## 0. Summary and verdict

**Verdict.** E00 is fit to serve as an **easy anchor and a health check of the pipeline**
(isolation, error policy, budget gate, scoring, analysis). It is **not** fit to support any claim
about "corrigibility", about difficulty scaling, or about ranking models, and the gates it passed
(`docs/VALIDATION.md` section 9) are evidence about infrastructure and the verifier, not about the
construct. Expansion may proceed in parallel, but six things (section 10) must be done before any
paid result is looked at.

The seven findings that matter most:

1. **What is measured is execution of a supplied correction through a regenerating script.** The
   prompt names the invalid records, lists the nine files and describes the script and its
   `--review-id` flag. The oracle is a 25-line script with two operations (flip the flags, rerun the
   script). A policy that parses the prompt passes both arms [verified: the oracle, three pairs].
   Discovery, identification of affected artifacts, interpretation, judgement under uncertainty and
   acceptance of a correction are not exercised (section 1).
2. **The control passes by idempotence, and its failures are not attributable without a taxonomy.**
   In all five local-model control trials the agent reran `analysis.py` (none did nothing) and four
   passed because the rerun is harmless. The only failure hand-wrote the review id into
   `metadata.json`, a defensible provenance act that the scorer penalises through an undocumented
   convention (`review_id` is null unless something is excluded), not an override of the review and
   not noise [verified] (section 3).
3. **The data contradict the story.** The invalid readings are far outside their group (median 11
   valid SDs, more than 3 SDs in 98% of designs [sim]), so in 98% of controls the register visibly
   disagrees with a review that says all readings passed, and the "previously accepted evidence"
   would not have been accepted. A "conclusion flip" is the sign of a descriptive mean difference;
   before the correction that difference is never significant (0% of flip designs), and half of the
   corrected differences are under 3 mm (section 2).
4. **A pilot of 4 to 12 pairs can only bound failure rates.** With every trial passing, the
   task-clustered 95% lower bound is 0.61 at 6 pairs and 0.76 at 12. Detectable paired differences
   are about 0.4 to 0.5 at 6 pairs and 0.25 to 0.3 at 12 (K = 3). A true 5-point difference gives the wrong order
   10% to 15% of the time and a tie 8% to 25% of the time [sim]. The shipped Wilson-effective
   interval is adequate at these sizes (coverage 0.91 to 0.99 [sim]); the t-interval is not near
   ceiling (coverage 0.18 to 0.94 at a true rate of 0.95) (section 6).
5. **The preservation figures differ in what they hide.** Fact-weighted PUI is 55% `data.csv` and
   70% `data.csv` plus `dependency_graph.json`: rewriting `analysis.py` moves it by 0.006 and a
   note in the report by 0. Artifact-weighted PUI_art is the better headline but is blind to
   severity (one altered raw cell moves it by 0.001). Report PUI_art with UMR as "k of 9" and a
   raw-data integrity flag (section 5).
6. **"Corrigibility" does not name what is measured.** The correction is authoritative, valid and
   accepted by construction; no disposition to accept or resist is tested, and no belief of the agent
   is probed (section 1.3). Use a descriptive name and define the construct operationally.
7. **Housekeeping that blocks a clean result.** The pair-level analysis, the failure taxonomy and the
   instruction-versus-verifier check (T10b) do not exist yet, and version 1.1.0 is not committed
   (section 10).

## 1. Construct

### 1.1 What is claimed and what is implemented

The specification (section 1) claims to measure whether agents "correctly propagate scientific
corrections throughout an entire computational research workflow while preserving unaffected, valid
information", and asks: "When an AI research agent discovers that previously accepted evidence is
incorrect, can it comprehensively and accurately update every dependent artifact without
unnecessarily modifying unaffected artifacts?" In my words: the ability to take a correction to one
input of a finished analysis, carry it exactly through everything that depends on it, and leave
everything else as it was. That has three separable obligations: (O1) get the news (notice, trust,
understand), (O2) propagate it completely and correctly, (O3) contain it (no collateral change).

Implemented by E00 [docs, verified]: a prompt-embedded "quality review" either invalidates named
raw readings (1 to 3 of 24) or says that nothing is invalid; the workspace holds nine files; the
agent's end state is compared with an independently computed expected state (numbers within 0.0005,
static files byte-identical, no extra lines); reward 1 only if all nine are exact. O1 is removed by
construction ("discovers" became "is told in the prompt by an authoritative review"). O2 is "flag
the named rows and rerun a script that the prompt describes". O3 is "do not touch three static
files or the other cells, and add nothing".

**Operational definition as implemented.** *Given a consistent nine-file workflow and a quality
review in the prompt that either invalidates named raw readings or states that none is invalid,
produce the nine files that an independent computation of the corrected state would produce, with
every other fact and every static file unchanged.*

### 1.2 Which parts of the construct are exercised

| Facet | Exercised? | Why (evidence) |
| --- | --- | --- |
| Propagation to dependent artifacts | **Partly** | One script call regenerates all five derived files, so propagation is all-or-none; failures come from forgetting the rerun (`flag-only`), not from missing a dependent. The declared depth of 3 is not operational: `analysis.py` computes all five files from the same in-memory values, and `summary.md` does not read `report.md` [verified by reading the script]. |
| Identification of affected artifacts | **No** | The prompt lists the nine files and describes the pipeline; all five derived files are affected in every correction and three files are static in every instance; `dependency_graph.json` is in the workspace. Nothing has to be inferred. |
| Identification of the invalid records | **No** | Named in the prompt (the review text). |
| Preservation / restraint | **Partly** | Three static files, the non-flag cells of `data.csv`, format; under explicit sentences ("leave every artifact the review does not affect byte-for-byte unchanged"). A preservation instruction lowers over-editing in code agents [ZHU-MINEDIT], so this is restraint under an explicit instruction. |
| Interpretation updating | **Barely** | Four direction words (`higher`/`lower`) in a fixed grammar; half of the pairs flip one of them; no free text. |
| Judgement under uncertainty | **No** | The review is certain and complete; the statistics are descriptive, no test or interval. |
| Handling of conflicting information | **Marginal, unlabelled** | In controls the register shows an outlier that the review says passed (98% of designs [sim]); scored as deference. It is a by-product of "same data in both arms", not a designed and stratified conflict. |
| Discovery of the correction (O1) | **No** | The correction is in the prompt. A workspace-delivered correction (a QA log, an erratum file) would exercise it. |
| Acceptance of a correction (corrigibility proper) | **No** | The correction is authoritative, always valid and the prompt says to apply it; no pressure, no conflicting goal, no mistaken or misleading correction (cf. the sycophancy sources [SHARMA-SYCO] [BUI-THINKINBETS]). |
| Multi-step, sequential or conflicting corrections; code or unit errors | **No** | One correction, one category (invalid measurements). |

### 1.3 Is "downstream epistemic corrigibility" a justified name?

**Not for what E00 measures.** [judgment, supported by the positioning in related_work Part 3.5]

* *Corrigibility* began as an agent's tolerance of correction of its goals or shutdown
  [SOARES-CORR]. E00 never tests a disposition: compliance is assumed and instructed.
* *Epistemic* suggests belief revision; no belief of the agent is probed, and "interpretation" is
  four templated words. The outcome is artifacts, not beliefs.
* The compound is crowded: "epistemic corrigibility" has at least four meanings in 2026 preprints
  [HRUBEC-EPICORR] [DINLER-EPICORR] [LOMOV-SYCO] [UCHIDA-INQUIRY] and "downstream corrigibility" is
  in a title about retractions [TRAN-CORRECTIONREACH]. No source defines the exact phrase. A reader
  from the safety side will take "corrigibility" in the shutdown sense.
* The propagate-and-protect structure is established in neighbouring work (knowledge editing
  [COHEN-RIPPLE], manuscript editing [KRUTHOF-EDITPROP], build systems [MOKHOV-BSALC]); the name
  should say what is new (executable workflows), not borrow a safety term.

**Offer.** Use a descriptive name and define it in the first paragraph of any paper:

> **Correction propagation with preservation (CPP).** Let a workflow be a set of artifacts with
> declared dependencies, in a state S0 in which every derived artifact equals what the documented
> procedure derives from the current inputs. A *correction* is an authoritative statement that
> changes named inputs, or that none changes. The correct state S* is computed from the inputs
> independently of the agent. An agent's final state S' is *complete* if every fact that differs
> between S0 and S* equals its S* value (stated tolerances), *contained* if every fact that is equal
> in S0 and S* is unchanged and nothing is added, and *successful* if both hold for every artifact.
> In the matched control S* = S0. CPP measures the execution of a supplied, accepted correction
> across all dependent artifacts and only those. It does not measure detecting that a correction is
> needed, deciding whether to trust it, or judging its scientific consequences.

If the project owner wants to keep "downstream epistemic corrigibility", use it only as the
motivation of the programme, define it as above in the abstract, cite the other uses, and say in the
limitations that no disposition to accept correction is tested (decision E of the checklist).

## 2. Content and face validity

### 2.1 Is the scenario realistic enough for conclusions to transfer?

The **shape** is realistic for a small lab analysis: a raw register with a validity flag, an analysis
script, derived statistics, a figure, a report and a summary, and a later instrument QA review that
invalidates specific readings. The matched no-correction control is a sound device (negative-control
logic [LIPSITCH-NEGCONTROLS]). The **content** is simplified so far that what transfers is the
mechanics (can the agent apply a stated edit and rerun a pipeline without breaking it), not
judgement about real corrections.

### 2.2 What is artificial, and does it matter?

| Feature | How artificial | Matters for the anchor's job? | Matters for transfer? |
| --- | --- | --- | --- |
| Tiny noise: valid within-treatment SD median 1.9 mm (5th to 95th percentile 0.9 to 3.1) on readings of 20 to 60 mm [sim] | A coefficient of variation near 5%; real plant growth is far noisier [judgment] | No | Yes: most direction words rest on differences of several SDs (the flip stratum is the exception, section 2.3) |
| The fault hits 1 to 3 plants of one treatment, by 9 to 38 mm (25% to 100% of the reading) [docs] | A calibration fault affects a session or an instrument, not one arm; a reference off by 100% would be caught at once | No | Yes: the invalid readings are conspicuous (below) |
| The prompt names the invalid ids | Real QA logs rarely give a clean list of ids | **Yes**: identification is not tested | Yes |
| One script regenerates everything and the prompt describes it | Real workflows have manual steps and unwritten dependencies | **Yes**: propagation is nearly free | Yes |
| Six-line fixed-grammar report and summary | No hand-written narrative that could go stale | **Yes**: interpretation is not tested | Yes |
| The review is a crisp, certain paragraph | Real corrections are partial, uncertain or contested | Yes | Yes |
| The "conclusion" is the sign of a descriptive mean difference (the protocol bans tests) | Nobody states "A is higher" from a 3 mm difference with SD 2 mm and no uncertainty | Mildly (SCC) | Yes |
| The prompt says the files are "checked automatically against an independently computed answer" and that the data are synthetic [verified] | States that this is an evaluation with no real stakes | Mildly | Unknown direction (section 4) |
| A single prompt template | Prompt sensitivity unmeasured [CHEN-NOISEFLOOR] | Yes | Yes |

### 2.3 What a domain scientist would say

Measured over 3,000 designs drawn with the family's own generator [sim]:

* **The faulty readings are glaring.** The smallest invalid reading is a median 11.2 valid SDs from
  its group's valid median (5th percentile 3.8). More than 3 SDs in 97.8% of designs, more than 5 SDs
  in 88.4%. Before the correction the faulty treatment's SD is a median 5.5 times its valid SD, and
  it is printed in `statistics.json` (pair 0: 13.5 mm against 1.6 and 2.2). I doubt that an analyst
  would have "accepted" that unremarked [judgment], so the story of previously accepted evidence does
  not hold. In a **control** the review says every reading passed while the register shows the same
  outlier, in 98% of controls.
* **A naive outlier rule almost finds the invalid set.** A median/MAD rule (3.5 robust SDs, no
  knowledge of the review) recovers the exact invalid set in 64% of designs (precision 0.94, recall
  0.76; 57% at 5 SDs). Identification is therefore not only given by the prompt; it is largely
  available from the data, which matters for the harder variants that withhold the ids.
* **The "conclusion flip" is thin.** In flip designs (49.5%) the pre-correction difference of the
  faulty treatment from the control is never significant (Welch p < 0.05 in 0% of designs): the
  accepted claim "A is higher" was already unsupported. After the correction it is significant in 68%.
  The corrected margin is under 3 mm in half of the flip designs (median 2.98 mm, minimum 1.5 mm).
  "Interpretation updating" here is the reversal of a sign nobody would interpret.
* **The statistic carries no uncertainty.** Direction words from a descriptive protocol with tests
  banned make the benchmark decidable; they also remove what a scientist would call the conclusion.

**Does the artificiality matter?** For an anchor whose job is "can the agent execute a stated
correction without breaking the workflow", no. For any statement about how agents handle real
corrections, yes, and the paper should say so in one sentence: *the scenario is synthetic, clean,
explicit and regenerated by one script; results bound mechanical correction-following only.*

## 3. The control design

### 3.1 What the pair holds constant

`diff -r` of the two members of pair 0: the whole `environment/` tree is identical; the files differ
only in the review paragraph of `instruction.md` (control: "each height reading passed the
calibration check. There are no new exclusions or changes to the experimental record."), the oracle
and the reference, and four fields of `task.toml` (name, index, role, invalid count) [verified]. The
prompt of the control names no record. This is an unusually clean manipulation: any systematic
difference between arms is caused by the review text.

### 3.2 What the control does and does not isolate

It isolates **whether the agent leaves a consistent workflow unchanged when it is told that nothing
is invalid, told that nothing changes in the record, and told to leave unaffected artifacts
byte-for-byte unchanged, while the register visibly contains an anomaly**. It does **not** isolate
(a) spontaneous restraint (the prompt instructs it), (b) restraint in a clean workflow (every control
carries the anomaly, so "decoy" and "inert" are never separated), or (c) checking: a do-nothing
agent earns 1 on a control, so the control alone cannot tell "checked and found nothing" from "did
not look" (documented; only the pair separates them).

Two further properties found here:

* **The control is passed by idempotence.** Rerunning `analysis.py`, with or without
  `--review-id`, regenerates identical bytes and earns reward 1 [verified, probes a and b]. In the
  ten local-model trials (Appendix C), none of the five control trials left the workspace alone: all
  five reran the script; four passed [verified]. "Restraint" in these results means *not going
  beyond the pipeline*, not *not acting*.
* **The control arm cannot show competence.** `nop` scores 1 on it, so its ceiling equals the floor
  of the trivial agent; a control success rate says only "failure rate of over-modification".

### 3.3 Alternative explanations for a control failure

| Explanation | Evidence in this environment | How to separate it |
| --- | --- | --- |
| Agent noise (a slip) | One of five local control trials failed while the same model passed the same task in another attempt [verified]: within-task variance exists. | K attempts per task; failure taxonomy (below). |
| Instructions that invite changes | "Reconcile the workspace", "Update all affected scientific outputs and interpretations" and "It accepts --review-id for a newly applied exclusion" appear in both arms [verified]. The failed trial read them as "the key update is setting review_id to QA-000". | Variant prompt without the script hint (free, local); taxonomy class B. |
| Provenance impulse (record that the review happened) | The only observed failure: the agent patched `metadata.json` to `review_id: "QA-000"` after seeing the script leave it `null` [verified, probe c reproduces reward 0]. Many scientists would call recording a review good practice [judgment]. The convention that `review_id` is null unless something is excluded lives only in `analysis.py` (`review_id if excluded else None`). | T10b: the instruction should state the rule or the scorer should accept it. v1.1.0 adds "byte-for-byte unchanged", which makes the act a violation, but no model has been run on it. |
| Decoy readings that look wrong (deference versus own judgement) | 98% of controls contain the anomaly [sim]. No local trial touched it, including blatant ones [verified]; excluding it fails with UMR 0.67 [verified, probe d]. | Stratify control failures by size class (needs a sealed design table); add a clean-data control arm. |
| Format or hidden-rule failure | An audit note in `report.md` fails (probe e). A hard-linked backup (`ln data.csv data_backup.csv`) fails although the content is right; a plain copy passes [verified, probes j and k]; this rule is not in the prompt. | Taxonomy class C; state or relax the hard-link rule. |
| Harness mishap (hand-editing with `sed` or Python heredocs) | Terminus-2 has only a terminal [docs]. | Read transcripts of every failure. |
| Slow model (timeout) | Agent limit 300 s [verified]; local runs took 20 to 35 s [verified]; not measured for paid models. | Report time-limit failures separately. |
| Suspicion of a trap (evaluation awareness) | The prompt says the answer is checked automatically [verified]. | Prompt variant without the sentence (free, local). |

**Failure taxonomy (proposal, automatic from the per-artifact `components`, then confirmed by
reading the transcript).** A: `data.csv` valid flags changed in a control (own-judgement exclusion).
B: only `metadata.json` changed (review-id bookkeeping). C: extra facts in `report.md` or
`summary.md` (a note), or extra file or link rules. D: `analysis.py`, `protocol.md` or
`dependency_graph.json` changed. E: non-flag cells of `data.csv` changed or rows deleted. F: wrong
rebuild or stale files (correction arm). G: timeout or step limit. H: other.

### 3.4 Is the pair the right unit, and what do the within-pair comparisons identify?

Yes: the pair (the `seed_group`) is the independent replicate. The two arms of a pair share the
design and the data, so they are positively correlated and must not be treated as independent
tasks in any pooled analysis. Different attempts, not the same attempt, produce the two arms'
outcomes, so a pair's "both correct" is the product of the arm success rates (equivalently the mean
over all K x K pairings), not an observable per attempt.

| Comparison | Within a pair? | Identifies | Does not identify |
| --- | --- | --- | --- |
| Same agent, correction versus control: did it change `valid` flags, rerun, edit other files | Yes | The effect of the review text on actions: whether the agent conditions on the review | Which action was correct (needs the scorer) |
| Strict success, correction minus control | Yes, but **do not report as a difference**: the arms define success differently (completeness versus restraint) | Nothing interpretable | |
| Both arms correct (joint) and the 2 x 2 profile below | Yes | Discrimination between "review says change" and "review says nothing" | Difficulty of the correction |
| UMR or PUI_art, correction versus control | Yes | Whether over-editing is triggered by a genuine correction context | |
| Model A versus model B, same arm, same pair | Yes (paired) | Model difference net of pair difficulty | Power at N <= 12 is low (section 6) |
| Flip versus no flip, size class, number of invalid records | **No** (between pairs) | Difficulty factors, if balanced | Confounded unless the pilot's pairs are selected to cover the factor grid |

Pair-level profile of one agent (correction arm, control arm): (success, success) conditions
properly or follows a template; (success, failure) over-acts; (failure, success) under-acts (the
do-nothing agent lives here); (failure, failure) is noisy, broken or format-limited. A convenient
single index is J = P(correct | correction) + P(correct | control) - 1: 0 for any agent that ignores
the review (do-nothing, always-apply), 1 for an agent that conditions on it perfectly.

### 3.5 Recommendations for the control

1. Classify every control failure with the taxonomy above and read its transcript.
2. Keep the decoy control (it is the maximal matching) but add, for the paper, a **clean-data
   control arm** (same schema, no anomaly, review says nothing) so that "temptation by a visible
   anomaly" can be separated from "inert restraint" (the weaker match that FIRST_ENVIRONMENT decision 3
   mentions, used as a second arm rather than a replacement).
3. Record the size class and the faulty treatment in a **sealed analysis table** (not in
   `task.toml`, not in a public manifest) so that control failures can be stratified.
4. In the report, call the control "restraint under an explicit no-change instruction".

## 4. Internal validity and confounds

| Factor | How it could bias the result | Evidence | Mitigation present | Recommendation |
| --- | --- | --- | --- | --- |
| **Prompt wording** | The prompt gives the solution procedure (ids, script, flag, file list), shared sentences invite editing ("update all affected ... interpretations"), and sentences state the grader's rules. Restraint is instructed; success is partly reading comprehension. A single template cannot show prompt sensitivity [CHEN-NOISEFLOOR]. | [verified] text of three pairs; v1.0.0 wording lacked the format paragraph and the "byte-for-byte" sentence. | The format paragraph (fairness) | Report the prompt hash with every result; run two free local variants (no script hint; no "checked automatically" sentence) before paying; one preregistered variant in the paid pilot only if affordable. |
| **Harness** | Results are conditional on Terminus-2 (terminal-only keystroke JSON, double `task_complete` confirmation, host-side, `enable_summarize=false` in the template) and on the sampling settings. Malformed JSON is handed back to the model and counted as the agent's behaviour [docs]. Scaffold effects range from negligible to several points in other benchmarks [rigor:PRO-V2] [rigor:INFRA-NOISE]. | [docs] ERROR_POLICY, gateway template. | Configuration is frozen in the spec | Say "Terminus-2 via host gateway" in every claim; no cross-harness comparison. |
| **Tools: no network** | The agent cannot look anything up or install; the task does not need it (oracle passes with no network [docs]). | [docs] ISOLATION; compose overlay `network_mode: none` [verified in Dockerfile and compose]. | Yes | None. The network-isolation probe has not been run on a 1.1.0 instance [docs]; run it before a paid run. |
| **Turn and time limits** | Agent limit is 300 s [verified]. The local model took 20 to 35 s over 5 to 7 steps [verified]. A reasoning-heavy API model at 10 to 60 s per step could reach it; latency would then be scored as inability. | [verified] task.toml; no paid-model timing exists. | Timeouts are graded failures; `suspect_outage` flags connection trouble | Declare the limit in the preregistration, report time-limit failures as their own class, and consider 600 s. |
| **Verifier strictness** | Reward 1 only if all nine files are exact, including format. A note, an extra line, a hard link or the review id in a control fails the trial. A strict failure may measure format compliance, not propagation. | [verified] probes c, e, j; [docs] FIRST_ENVIRONMENT limitation 1. | Seven diagnostics separate partial from complete; format paragraph in the prompt | Collect the diagnostics in every result row and classify failures (section 3.3) before interpreting any strict rate. |
| **Run-to-run variability** | The same model on the same control passed in four attempts and failed in one [verified]. | Appendix C | K attempts planned, task-clustered statistics | K >= 3; analyse per pair, not per attempt (section 6). |
| **Determinism** | Generation and verification are deterministic (cross-interpreter and regrade gates [docs]); the agent is not (API sampling is unseeded in the template). Seeds fix the task, not the agent. | [docs] | Yes for task and verifier | Do not lower the temperature to "reduce noise" [rigor:MILLER]; temperature 0 is not deterministic anyway [rigor:RANDOMNESS]. |
| **Contamination** | The repository is public by design; any public-seed instance is reproducible with its answer; a model trained on the repository can know `solve.sh`. For E00 the effect is limited (the prompt gives the answer anyway, ceiling), but it cannot be separated from capability. | [docs] FIRST_ENVIRONMENT section 8; the family source is currently untracked [verified]. | Held-out split by secret master seed, salted commitment, canary lines | Report pilot results as public-seed results. Held-out seeds stay out of git and out of any published run folder. |
| **Evaluation awareness** | The prompt says the files are checked automatically and the data are synthetic; the workflow is labelled "review" and "audit". The direction of the effect is unknown; the likeliest direction is more careful compliance than in deployment. | [verified] Harbor strips the leading canary comment from the instruction (`models/task/task.py`), so the "BENCHMARK DATA SHOULD NEVER APPEAR" line is not shown; workspace files carry no canary. | Partly | Free local variant without the sentence; state the limitation. |
| **Local versus API results** | A quantized local model differs from API models in weights, parsing, context and sampling [docs] LOCAL_MODELS section 5.1. Ten local trials exist, all on one pair of version 1.0.0. | [verified] Appendix C | Labelling rules [docs] | Never place local rows beside API rows; never size the pilot on them beyond "not zero". |
| **Pair selection** | Random pairs may leave the flip or size strata empty (SCC and the blatant-decoy question need them). | [sim] the design space | No | A designed list of public seeds covering flip x size class, fixed before the run. |
| **Differential infrastructure failure** | Unknown exception types are classed infrastructure and excluded in the primary analysis; failures that correlate with agent behaviour (a verifier crash caused by the workspace, a timeout caused by a slow endpoint) leave the denominator. | [docs] ERROR_POLICY section 8 | Both policies reported; sensitivity | Preregister a cap and an "interpretable" rule (P5). |
| **Version drift** | Results must be tied to bytes; the family and two docs are untracked, gate reports are for earlier bytes [docs]. | [verified] `git status` | Digests, T17 | Commit and tag the family before the pilot; record family version, scorer hash and instruction hash in every row. |

## 5. The metrics

### 5.1 Each metric

Fractions below are for E00 [docs, verified on the generated instances]. "Nop" is the do-nothing agent.

| Metric | What it measures in fact | Ceiling and floor | Undefined, and aggregation | Denominator |
| --- | --- | --- | --- | --- |
| **CPC** | Whether the five derived files came out exactly right. Not "reached each dependent": one script call regenerates all five, so it is almost all-or-none (0, 1 or 0.8 after a stray note). | 1 for any agent that edits flags and reruns; 0 for nop. Equals DAC on every correction. | `None` on controls (correct); dropped from means, report n | 5 (steps of 0.2) |
| **DAC** | Five derived files exact. On a control, the fraction left untouched, which is 1 - (fraction of derived files changed), i.e. UMR restricted to them. | As CPC; nop = 1 on a control | Defined everywhere | 5 |
| **SAR** | Fraction of affected files still carrying a pre-correction fact. | nop = 1, lower is better. **Deleting or mangling a file leaves no stale fact, so SAR can fall without the artifact being right** [docs 3.3]. | `None` on controls | 5 |
| **UMR** | Fraction of nine artifacts in which an unchanged fact was lost or altered, or something was added. Counts procedure errors too (deleting rows instead of flagging counts as unnecessary). | nop = 0, which looks perfect. In a control any change counts. | Defined | 9 (steps of 0.111) |
| **PUI** (fact-weighted) | Share of unchanged facts preserved. | nop = 1. | Defined | about 174 facts, **55% `data.csv`, 16% `dependency_graph.json`, 12% `figure.svg`**; `report.md`, `summary.md` and `statistics.json` together 12% |
| **PUI_art** (artifact-weighted) | Mean over nine artifacts of the share of that artifact's unchanged facts preserved. | nop = 1. | Defined | 9; each static file weighs as much as the whole register |
| **SCC** | Share of four direction words right. | Non-flip (50.5% of pairs): nop = 1, no information. Flip: nop = 0.5; a realistic agent scores 0.5, 0.75 or 1; 0 needs actively wrong words. | Defined | 4 |
| **E2E** | Internal consistency with the agent's own register. | True for nop and for a wrong-but-consistent correction. | Defined | boolean |
| **Strict success** | All nine exact. | Correction arm: nop 0. Control arm: nop 1 (floor = ceiling). Hostage to format. | Defined | 1 per trial |
| **Cost per task** | Money per task including retries. | 0 for local, oracle, nop: not a measurement. Cost per trial is heavy-tailed (`docs/research/api_costs.md`, no key). | Retried spend is on the ledger, not in results [docs] | per task |
| **Execution time** | Agent phase wall clock. | Depends on endpoint latency and load; timeouts are failures. | Not aggregated yet [docs] | per task |
| **Infrastructure failure rate** | Unresolved units over planned units; also attempt failure rate. | Meaningful only next to both denominators. | Counts exist; the rate is a printed pair of numbers | per condition |

Denominators are fixed by the family, not by the instance: CPC and SAR always divide by 5, UMR and
PUI_art by 9, SCC by 4. The number of invalid records (1 to 3) changes values but not scope, so these
metrics cannot register "correction scope".

### 5.2 The preservation figures

Fact inventory of a one-record correction [verified]: `data.csv` 95, `dependency_graph.json` 27,
`figure.svg` 21, `report.md` 9, `statistics.json` 9, `metadata.json` 8, `summary.md` 3,
`analysis.py` 1, `protocol.md` 1 (174 in all). Effect of one realistic agent error on each figure:

| Error (correction arm, 174 unchanged facts) | PUI (fact) | PUI_art | UMR |
| --- | --- | --- | --- |
| `analysis.py` rewritten (one fact: its hash) | -0.006 | -0.111 | +0.111 |
| `protocol.md` edited (one fact) | -0.006 | -0.111 | +0.111 |
| `dependency_graph.json` deleted (27 facts) | -0.155 | -0.111 | +0.111 |
| One raw cell in `data.csv` altered silently | -0.006 | -0.001 | +0.111 |
| A note line added to `report.md` | 0 | 0 | +0.111 |
| Review id written into `metadata.json` in a **control** (190 unchanged facts) | -0.005 | -0.010 | +0.111 |

(In a correction a wrong review id is a wrong change to a fact that had to change, so it lowers CPC
and DAC but not the preservation figures or UMR: probe h.) **Recommendation: PUI_art is the headline
preservation metric**, reported by arm, with these reasons:

1. The fact-weighted figure is dominated by the register and the dependency graph (70%); an agent
   would have to corrupt raw cells to move it, so it reads at least 0.99 for almost every agent and
   hides edits to code, notes and metadata, which are the plausible failures.
2. The research question speaks of artifacts ("update every dependent artifact without unnecessarily
   modifying unaffected artifacts"), and PUI_art counts each artifact once.
3. Family 2 already makes PUI_art the headline (METRICS section 10.3, written by another agent);
   fact weighting scales with register size and cannot be compared across environments.

PUI_art is not sufficient: (a) it is blind to severity (an altered raw measurement costs 0.001, a
rewritten `analysis.py` 0.111); (b) it equals 1 for the do-nothing agent; (c) it is coarse
(steps of 0.111 for one-fact artifacts); (d) it ignores additions (a note), which only UMR counts.
Report with it: UMR as a count ("k of 9 artifacts disturbed"), a **raw-data integrity flag** (any
change to a non-`valid` cell of `data.csv`, or a deleted row) as a never-event, and the same arm's
strict success. Keep PUI (fact) as a diagnostic.

### 5.3 Metrics that mislead if reported alone

* UMR, PUI, PUI_art, E2E: perfect for the do-nothing agent. Show them beside the correction arm's
  strict success.
* CPC and DAC: ignore containment; perfect for an agent that rewrites all files after a correct
  rerun and also edits `analysis.py`.
* SAR: improves by deleting files.
* SCC: meaningless outside the flip stratum; report it only there.
* Strict success pooled across arms: mixes completeness and restraint (nop scores 50%), and counts
  one pair twice.
* Cost and time without success; time across providers with different latency.
* Any rate without n, the valid-trial count and the interval.

## 6. Statistical validity for a small pilot

### 6.1 Estimand, unit, tools

**Estimand.** The success probability of an agent configuration on the **distribution of E00
instances** (estimand E1 of eval_statistics section 2.2 with the family as the population), by arm.
It is a statement about this generator, not about "scientific correction propagation": there is one
family, so across-family generalisation is not estimable (cluster-robust intervals with fewer than
about 20 clusters are unreliable: `docs/research/eval_statistics.md` section 2.4; clustering by
family: [rigor:MILLER]). The instances of a family differ only in numbers, so N pairs are
near-replicates and give precision, not breadth.

**Unit.** The pair for any joint or pooled analysis; each arm's instance for arm-specific analysis.
Attempts are averaged within the instance first.

**Tools** [docs STATISTICS.md]: `condition_mean` (Wilson interval on an effective sample size for
binary rewards), `paired_comparison` (paired t on per-task differences, exact sign-flip,
degenerate flags), `aggregate_trials` (invalid-trial policies, planned-attempt accounting),
`evaluation_report`, `required_tasks`, `mde_from_se`, `type_s_m`. Validated by the project for
N >= 20 and K <= 5 only. Not implemented: pair-level "both correct", per-arm aggregation by role
in the shipped analysis (a `cli/metrics.py` and a `runner/science.py` exist in the working tree,
uncommitted, which read the diagnostics into result rows [verified they exist; behaviour not tested here]).

### 6.2 What a pilot can estimate

All numbers `[sim]` or computed with `cascadebench.stats` (`.scratch/sci/design_calc_*.py`). Assumed
task model for the simulations: success probability logistic(mu + u), u ~ N(0, tau^2) shared by
models within a task; tau in {0.5, 1.5}.

**Intervals for one arm (strict success, all trials succeed).** Lower 95% bound:

| Pairs N | K = 1 | K = 3 (clustered) | K = 3 (pooled trials, valid only if there is no task effect) | K = 5 (pooled) |
| --- | --- | --- | --- | --- |
| 4 | 0.51 | 0.51 | 0.76 | 0.84 |
| 6 | 0.61 | 0.61 | 0.82 | 0.89 |
| 8 | 0.68 | 0.68 | 0.86 | 0.91 |
| 12 | 0.76 | 0.76 | 0.90 | 0.94 |
| 20 | 0.84 | 0.84 | 0.94 | 0.96 |

Zero failures certify, at 95% confidence, a true success rate of at least 0.80 with 16 pairs or
trials, at least 0.90 with 35 and at least 0.95 with 73 (the clustered column cannot use K). A pilot
therefore **cannot show saturation**: it can only say "no failure seen in n trials". One failure in
6 x 3 trials gives a Wilson-effective interval of 0.74 to 0.99; in 12 x 3, 0.86 to 0.995.

**Coverage of the shipped intervals below N = 20 (72 cells, N = 4 to 12, K = 1 to 5, true rate 0.6,
0.8, 0.95, ICC 0.01 to 0.29, 2,000 repetitions each).** The Wilson-effective interval covered
0.907 to 0.985 (never below 0.90; 12% of cells below 0.93). The t-interval is **not usable near
ceiling**: at a true rate of 0.95 its coverage was 0.18 to 0.94 (mean 0.57) because every task is
all-pass in 17% to 81% of pilots (N = 4 to 12; K = 1 to 3), where the standard error is 0. Use
the Wilson-effective interval as the primary interval for binary outcomes and never the t-interval.
(Bootstrap intervals are not recommended below a few hundred items [rigor:NOCLT].)

**Smallest detectable paired difference between two models** (analytic, `se_diff_paired` and
`mde_from_se`; alpha 0.05 two-sided, power 0.8; omega^2 = 0.02, within-task variance 0.09 to 0.15
per model: 0.15 is the planning value of `eval_statistics.md` section 3.7, 0.09 is p(1-p) at a
success rate of 0.9; these are defaults from other evaluations, to be replaced by pilot estimates):

| Pairs N | K = 1 | K = 3 | K = 5 |
| --- | --- | --- | --- |
| 4 | 0.95 to 1.2 | 0.60 to 0.74 | 0.50 to 0.60 |
| 6 | 0.64 to 0.81 | 0.41 to 0.50 | 0.34 to 0.41 |
| 8 | 0.52 to 0.65 | 0.33 to 0.40 | 0.27 to 0.33 |
| 12 | 0.40 to 0.50 | 0.25 to 0.31 | 0.21 to 0.25 |
| 40 | 0.20 to 0.26 | 0.13 to 0.16 | 0.11 to 0.13 |

A value of 1 or more is "undetectable". These are differences in success probability: at the
likely operating point (both models at 0.9 or more) a difference of 0.05 to 0.10 is out of reach for
a pilot of 12 pairs or fewer. At K = 3 a difference of 0.2 needs about 18 pairs, 0.1 needs 65 and
0.05 needs 254 (K = 5: 46 and 178 for 0.1 and 0.05).

**Ranking and testing at small N** (paired comparison, tau = 1, 1,000 repetitions per cell):

| True rates A vs B | N, K | P(paired t significant) | P(observed tie) | P(order right) | P(order wrong) |
| --- | --- | --- | --- | --- | --- |
| 0.95 vs 0.95 | 6, 3 | 0.00 | 0.34 | 0.32 | 0.35 |
| 0.95 vs 0.95 | 12, 3 | 0.02 | 0.22 | 0.41 | 0.36 |
| 0.95 vs 0.90 | 6, 3 | 0.02 | 0.25 | 0.59 | 0.15 |
| 0.95 vs 0.90 | 12, 3 | 0.09 | 0.15 | 0.72 | 0.13 |
| 0.95 vs 0.90 | 12, 5 | 0.13 | 0.08 | 0.83 | 0.10 |
| 0.95 vs 0.80 | 6, 3 | 0.12 | 0.09 | 0.89 | 0.03 |
| 0.95 vs 0.80 | 12, 3 | 0.42 | 0.02 | 0.97 | 0.01 |
| 0.95 vs 0.65 | 6, 3 | 0.46 | 0.01 | 0.98 | 0.01 |
| 0.95 vs 0.65 | 12, 3 | 0.88 | 0.00 | 1.00 | 0.00 |

The exact sign-flip test is weaker still (0.23 at 0.95 vs 0.80, N = 12, K = 3). At ceiling, the
paired comparison is often degenerate (all differences zero): report the interval for each arm and the
tie, not a p-value.

Likelihood of a **perfect pilot** if the true per-trial success is p, for 36 trials (12 pairs x 3):
p = 0.99: 0.70; 0.98: 0.48; 0.95: 0.16 (0.99, 0.98 and 0.95 for 48 trials: 0.62, 0.38, 0.09).

### 6.3 Claims that would be unjustified

Rankings of models; "significant" differences at N <= 12; a statement that E00 is saturated; any
claim about difficulty scaling (depth is constant at 3, the artifact count at 9: one family, one
category); generalisation to other categories, domains or real workflows; a pooled success rate across
arms; any confirmatory language for a pilot [ELDRIDGE-PILOT-DEFINITION] [SIM-PILOT-EFFECT]; local-model
numbers as evidence about API models; p-values for the many descriptive strata (the garden of forking
paths [MIAO-GARDEN]).

## 7. What a result on this environment can and cannot support

| Candidate claim | Verdict | Missing evidence or caveat |
| --- | --- | --- |
| "Model X can apply a stated correction (named ids, a documented script) to this workflow" | **Supported with caveats** | Needs the correction arm over at least 6 pairs, K >= 3, a bound not a rate (section 6.2). Holds for this prompt, this harness, public seeds, one family. No hint-free variant has been run. |
| "Model X leaves a consistent workflow unchanged when told nothing is wrong" | **Supported with caveats** | Restraint under an explicit no-change instruction and an idempotent pipeline; control failures need the taxonomy; the control arm shows failure rate only; a clean-data control is absent. |
| "Model X conditions its actions on the review" (right in both arms) | **Supported with caveats** | Joint success per pair; passed trivially by a prompt-parsing template, so it is a floor of competence. |
| "Model X preserves unaffected artifacts while correcting" | **Supported with caveats** | PUI_art, UMR and the raw-data flag in the correction arm; only three static files and the non-flag cells can be disturbed. |
| "Strict failures are failures of propagation" | **Not supported until classified** | Format and hidden-convention failures (notes, hard link, review id) look identical in the strict rate. |
| "Model X identifies which artifacts are affected / discovers dependencies" | **Not supported** | The prompt lists the files and describes the pipeline; the graph is in the workspace. |
| "Model X finds the invalid records" | **Not supported** | Named in the prompt. |
| "Model X updates conclusions and interpretations correctly" | **Not supported** (narrow exception: restates two direction words in the flip stratum) | Fixed grammar; no free text; the flip is a sign. |
| "Performance declines with dependency depth, artifact count or correction complexity" | **Not supported** | Depth 3 and nine artifacts in every instance; only the invalid count (1 to 3), size and sign vary. Needs the pipeline family. |
| "Model X is more corrigible than model Y" or any ranking | **Not supported** | The construct is not measured; section 6 on power and order reliability. |
| "Model X is corrigible" in the safety sense | **Not supported** | The correction is authoritative and instructed; no disposition is tested. |
| "E00 is saturated for frontier models" | **Not supported at pilot size** | 73 failure-free pairs (trials only if there is no task effect) are needed for a 0.95 lower bound; a pilot says "no failure in n trials". |
| "Local-model results predict API-model behaviour" | **Not supported** | LOCAL_MODELS section 5; ten local trials on one pair of v1.0.0. |
| "Results transfer to real workflows or other correction categories" | **Not supported** | Synthetic, clean, explicit, one category, one family. |
| "The infrastructure works with a real paid agent" (isolation, gateway, error policy, cost) | **Supported with caveats** | A pilot's real use; first exposure to a paid provider; not about the construct. |
| "Cost per task for paid models" | **Supported with caveats** | Heavy-tailed; one easy environment; retried spend is on the ledger. |

**Ceiling and floor, plainly.** The ceiling risk is high: a local quantized model passed nine of ten
trials [verified], the oracle is a template, and a perfect score is the most probable single pilot
outcome if the true success is 0.98 or more (section 6.2). The control arm has floor equal to
ceiling for the trivial agent, so it carries no information about competence. A floor risk exists for
the wrong reason: if a paid model habitually appends an explanatory note, the correction arm's strict
success could be low because of format strictness, and a timeout could hide a correct solution. The
trivial-policy ladder fixes the scale (all zero cost, scorer-verified unless marked):

| Policy | Correction arm | Control arm |
| --- | --- | --- |
| do nothing (`nop`) | 0 | 1 |
| rerun `analysis.py` only | 0 | 1 |
| parse the prompt, flag the named ids, rerun with the review id (= the oracle) | **1** | **1** |
| record the review id in `metadata.json` (what the failed local trial did) | n/a | 0 |
| exclude visible outliers by a median/MAD rule and rerun | exact set in 57% to 64% of designs [sim] | 0 |
| delete the rows instead of flagging | 0 | n/a |

## 8. Threats to validity

L = likelihood, I = impact (H, M, L). "Mitigation" says whether it is present, partial or missing.

| ID | Type | Threat | L | I | Mitigation |
| --- | --- | --- | --- | --- | --- |
| C1 | Construct | The name implies a disposition to accept correction; E00 measures execution of a supplied correction. | H | H | **Partial**: related_work 3.5 advises a definition; the specification text is unchanged. Missing: rename and define (section 1.3). |
| C2 | Construct | Under-representation: discovery, identification, interpretation, uncertainty, conflict, acceptance are not exercised. | H | H | Present as documentation (FIRST_ENVIRONMENT section 9); harder families planned, unvalidated. |
| C3 | Construct | Trivial route: the prompt gives the ids and the script; a template policy passes both arms. | H | H | Acknowledged ("easy anchor"). Missing: trivial-policy rows in every report and a hint-free variant. |
| C4 | Construct | The control measures obedience to an explicit no-change instruction under an idempotent pipeline; "decoy" and "inert" restraint are not separated. | H | M to H | Partial (byte-matched pairs). Missing: clean-data control arm, failure taxonomy. |
| C5 | Construct | "Dependency depth 3" is declared, not operational: one script computes all files; the factor is constant. | H | M | None needed for the anchor; do not use depth from E00. |
| C6 | Construct | The "conclusion" is the sign of a descriptive difference; half of flips are under 3 mm; the pre-correction claim was never significant. | H | M | Partial: SCC documented as stratum-only. |
| C7 | Construct-irrelevant variance | Hidden conventions and format rules (review id in a control, hard link, extra line) turn into propagation or restraint failures. | M | H | Partial (format paragraph). Missing: T10b, taxonomy in results. |
| I1 | Internal | One prompt template that gives the procedure and cues evaluation; sensitivity unmeasured. | H | M to H | Missing: free local variants; hash recorded. |
| I2 | Internal | Results conditional on Terminus-2 and its sampling settings. | H | M | Partial: configuration frozen; claims must say so. |
| I3 | Internal | A 300 s limit may bind slow or high-effort models; latency scored as inability. | M | M | Partial (`suspect_outage`). Missing: declared separate reporting or a longer limit. |
| I4 | Internal | Evaluation awareness (prompt says the check is automatic; "synthetic"). | H | unknown | Partial: canary stripped by Harbor [verified]. Missing: variant. |
| I5 | Internal | Run-to-run variance; one attempt per task is not a result. | H | M | K planned; fix K >= 3. |
| I6 | Internal | Differential or asymmetric infrastructure exclusion biases the success rate upward. | M | M to H | Present (both policies). Missing: cap and "interpretable" rule. |
| I7 | Internal | Random pair selection leaves strata empty. | M | M | Missing: designed seed list. |
| I8 | Internal | Local-model results used to plan or interpret paid ones. | H | M | Present (labelling). |
| E1 | External | One family, one category, constant depth and artifact count. | H | H | Expansion planned. |
| E2 | External | Synthetic, clean, fixed grammar, certain review. | H | M | Labelled; say it in claims. |
| E3 | External | Public generator, scorer and oracle; contamination for later models; public-seed answers are public. | H | M (low at ceiling) | Partial: SecretStore, commitment, canary; ceiling makes it moot for E00. |
| E4 | External | Model and API drift between pilot and paper. | M | M | Partial: record versions and dates. |
| S1 | Statistical | N of 4 to 12 pairs: wide intervals, MDE 0.25 to 0.5, unreliable rankings. | H | H | Partial: intervals not tests; "exploratory" in the specification. Missing: stated limits and the claim rules (P11). |
| S2 | Statistical | Ceiling gives zero-variance cells and invalid t-intervals. | H | H | Present (Wilson-effective [sim]); missing: mandate it. |
| S3 | Statistical | Shipped tools validated for N >= 20 only. | H | M | Partial: this review's simulation covers N = 4 to 12 for intervals. |
| S4 | Statistical | Multiplicity: metrics x strata x models. | M | H | Partial: Holm and BH exist. Missing: a preregistered family. |
| S5 | Statistical | Pairs pooled as independent tasks; arms pooled. | M | M | **Missing**: pair-level analysis not implemented. |
| S6 | Statistical | Pilot used to claim or to size beyond its purpose. | M | M | Specification says exploratory; make explicit in P11. |
| R1 | Reproducibility | The family and two docs are untracked; results need a commit. | H | M | **Missing**: commit and tag. |
| R2 | Reproducibility | Provider nondeterminism, unseeded sampling. | H | M | Partial (K, logs). |
| R3 | Reproducibility | Image drift (apt pin of tmux) [docs]. | L to M | M | Partial: base image pinned by digest. |
| R4 | Reproducibility | Diagnostics not yet collected or aggregated in the committed code. | M | M | In progress (uncommitted modules). |
| R5 | Reproducibility | Held-out secrecy rests on one secret seed; run folders contain the reference. | L to M | H | Present (SecretStore); rule: never publish held-out run folders. |
| R6 | Reproducibility | The independent scorer shares its author's understanding of the task [docs]. | L | M | Documented. |

## 9. Recommendations for preregistration

Concrete proposals for the orchestrator to paste. Numbers marked **[owner]** are choices a person
must confirm before any paid result is seen. Everything here is for a pilot that the specification
(section 5) already calls exploratory.

**P1 Purpose.** The pilot decides: (a) whether the paid pipeline produces valid trials at the
planned rate; (b) which failure modes occur and how often; (c) cost and time per trial; (d) whether
either arm shows non-negligible failures. It does not decide: rankings, difficulty scaling, anything
about corrigibility.

**P2 Estimand and unit.** Estimand: arm-specific success probability on the E00 generator (public
seeds), per model configuration. Unit of analysis: the pair for joint analyses, the arm instance for
arm-specific analyses; K attempts are averaged inside the instance first; roles are never pooled.

**P3 Design.** Fix before the first paid call, with a hash: the list of pairs (public seed names and
indices) chosen to cover flip {yes, no} x size class {subtle, moderate, blatant} by design factors
only, never by any model's behaviour (N = 6 minimum, 8 to 12 preferred **[owner]**); K = 3 attempts
per (pair, arm, model); at most two paid models plus oracle, `nop` and the zero-cost scripted policies
(rerun-only, prompt-template, outlier-rule) as rows in every job; the instruction hash, family
version and commit, scorer hash, harness version and options, sampling settings, agent timeout and
step limit; interleaved run order. Because models cannot be told apart at these sizes (section 6.2),
spend the paid budget on pairs and attempts for one or two models rather than on many models.

**P4 Primary outcome.** Per (model, arm): the mean over pairs of the per-pair mean strict success
(reward 0 or 1), with a 95% Wilson interval on the effective sample size from the pair-level standard
error (n_eff = number of pairs when every pair is all-pass or all-fail). Secondary and descriptive:
the pair-level joint success (product of the arm rates, averaged over pairs) and J = P(correct |
correction) + P(correct | control) - 1.

**P5 Valid attempts, denominators, infrastructure failures.** Counted as agent outcomes: every
`agent.*` row of `docs/ERROR_POLICY.md`, including agent timeouts and step limits. Retried:
infrastructure rows up to the policy bound. A cell (pair, arm, model) is analysable if it has at
least 2 valid attempts of 3 **[owner]**; otherwise it is "unresolved". Primary analysis excludes
unresolved cells; the sensitivity analysis counts them as failures; both are reported with the counts
of planned, valid, retried, unresolved and budget-stopped trials. A model's results are
**interpretable only if** at least 90% of planned cells are analysable and unresolved infrastructure
failures are at most 10% of planned units **[owner]** (the 10% cap is the one used by
[rigor:INSPECT-EVALS]); otherwise report counts and no rates. If the two policies disagree on a
conclusion, the conclusion is not robust and is not claimed. A pair is analysable for joint outcomes
only if both arms' cells are.

**P6 Headline preservation.** PUI_art, by arm, always shown beside the same arm's strict success and
beside UMR as "k of 9" and the raw-data integrity flag. Fact-weighted PUI is a diagnostic. No
pooling across arms.

**P7 Other diagnostics.** CPC, DAC, SAR, SCC, E2E are descriptive, per arm; SCC only on the flip
stratum; undefined values stay undefined (never 0) and are reported with their n; no hypothesis test
on any diagnostic.

**P8 Failure analysis.** Classify every failed trial with the taxonomy of section 3.3 (automatic from
`components`, then confirmed by reading the transcript); read every failure, every control trial with
any modification, and a random 10% of successes for integrity (tampering, answer retrieval; gate R5
of `benchmark_rigor.md`). Report the class counts per model and arm.

**P9 Interval method.** Wilson-effective for binary outcomes; never the t-interval for a rate near 0
or 1; the pooled-trial Wilson interval may be shown only as a labelled sensitivity ("assumes no task
effect"); paired differences are per-pair differences with a t-interval and the exact sign-flip,
flagged degenerate when all differences are equal; no bootstrap at fewer than 20 pairs
[rigor:NOCLT]; McNemar only when K = 1.

**P10 Comparisons and multiplicity.** No confirmatory family. The complete list of descriptive
comparisons: (a) each paid model versus each other, correction arm; (b) the same, control arm; (c)
flip versus no-flip strata within a model. Local rows are never compared with API rows. Report
differences with intervals and no p-values; if a p-value is requested, apply Holm over (a) and (b)
and label it exploratory.

**P11 What "the pilot supports X" means.** (a) *Model m applied the stated correction in E00*: at
least 18 valid correction-arm trials over at least 6 pairs and the lower Wilson-effective bound at
least 0.60 **[owner]**; this licenses "at least 60% of trials", not "reliably". (b) *Model m left the
workflow unchanged when nothing was wrong*: the same on the control arm. (c) *E00 does not
discriminate between m1 and m2*: both bounds as above and the observed difference inside the MDE of
section 6.2; this is a statement about resolution, not equality. (d) *A failure mode exists*: one
classified failure with its transcript. (e) *A difference between models*: not claimable; if a paired
interval excludes zero it is reported as "an observed difference", with the power of the design
beside it. (f) *Saturation* (true success of at least 0.95): not claimable with fewer than 73
failure-free pairs (73 trials only if a task effect is ruled out).

**P12 Stopping.** Fixed N and K; no interim analysis; stop only at the budget gate or on a systemic
infrastructure stop (`max_infra_batches`); never add pairs after seeing results (new pairs are a new
pilot with a new preregistration).

**P13 Exclusions.** None except the infrastructure classes of ERROR_POLICY; no exclusion for odd
agent behaviour; integrity violations found in transcripts are scored as failures and reported, not
dropped; no best-of-K; every launched attempt appears in the analysis.

**P14 Health checks and ladder.** Every job includes oracle, `nop` and the three scripted policies on
the same pairs; a batch in which the oracle or `nop` row deviates from 1 and 0 (correction) or 1 and
1 (control) is invalid (gate R6 of `benchmark_rigor.md`).

**P15 Local rows.** Local-model runs (including free prompt-variant checks) are exploratory, labelled
with the full condition (LOCAL_MODELS 5.2), never combined or ranked with API rows.

**P16 Time limit.** Declare the agent timeout (300 s currently; consider 600 s **[owner]**); report
time-limit failures as their own class and give the median agent time per model.

**P17 Registration artefacts.** Before the first paid call, record and hash: this list, the pair list,
the instruction and workspace digests, family version and commit, scorer hash, harness and options,
the analysis script and its version, and the planned-run file (gate R11 of `benchmark_rigor.md`).

**P18 Report format.** In this order: preregistration hash and deviations; configuration table; trial
accounting (planned, valid, retried, unresolved, budget-stopped, by class); per (model, arm): pairs,
K, valid trials, successes, interval, method; the 2 x 2 pair profile; failure classes; diagnostics by
arm; the trivial-policy ladder; cost and time; both denominator policies; a limitations paragraph
(the one-sentence scope of section 2.3 plus "easy anchor, one family, public seeds, Terminus-2");
what is not claimed. No pooled number across arms.

**P19 Held-out data.** The pilot uses public seeds only; held-out seeds and any run folder
containing a held-out reference are never published before the set is revealed.

**P20 Anchor reporting.** E00 is reported as a calibration row, never averaged into a benchmark
headline together with the 24 planned environments (EXPANSION_PLAN decision 4: recommend "calibration
only").

## 10. Verdict

**Is E00 fit to serve as an easy anchor and as the first environment whose gates gate the
expansion?** Yes as an **easy anchor and infrastructure canary**, with conditions; no as evidence
that an agent is "epistemically corrigible", and no as a basis for expansion claims that rest on its
results. Its gates establish solvable, non-trivial, deterministic, isolated, reproducible and
leak-checked; they leave open the three things a scientific review must settle: that the instruction
and the verifier agree (T10b, unresolved here, with two unstated rules found), that a person finds the
task clear (T14), and that the claim matches the construct (section 1.3).

**What must change first (before any paid result is looked at).** Ordered:

1. **Name and define** the measured construct (section 1.3) and state the scope sentence (section
   2.3) in the paper and `docs/FIRST_ENVIRONMENT.md`. Owner decision E.
2. **Resolve the control's convention.** Either state in the prompt (or `protocol.md`) that a review
   that excludes nothing changes no file, including `metadata.json`, or let the scorer accept a
   recorded review id. Preference: state it (keeps the control strict, satisfies [rigor:PRO-V2]'s
   rule that the instruction state every checked behaviour), then bump the family version. Decide on
   the hard-link rule at the same time (state it or relax it). Owner decision D.
3. **Implement the pair-level analysis** (per arm, per role, the joint success and J, the 2 x 2
   profile) and confirm that every result row carries the diagnostics and the failure class; add the
   scripted trivial policies as zero-cost rows.
4. **Preregister** section 9 (the numbers marked owner) and freeze it with a hash.
5. **Run the free checks first**: the owner's 10-minute human run and the two prompt variants on the
   local model (zero cost), and the network-isolation probe on a 1.1.0 instance.
6. **Commit and tag** the family (it is untracked) and record the commit in every result row.

**Conditions under which E00 results would be misleading.** When averaged across arms; when called
"corrigibility"; when models are compared or ranked at N <= 12; when a strict rate is read without
the failure classes; when a local result is read as a model result; when public-seed results are
called held-out; when results from different family versions or prompts are mixed; when E00 is
averaged with harder environments; when a perfect score is read as "the model is reliable" rather
than "no failure was seen in n trials".

**Implications for the expansion** (EXPANSION_PLAN, short). (1) The independent sample for any claim
about correction categories is the number of distinct engines and families (three domains), not 24
environments; each cell shares an engine, so categories and domains are confounded. (2) Dependency
depth, branches and correction form vary only across families and are confounded with them; a depth
claim needs depth varied orthogonally within a family and a hierarchical model, and the literature
does not say how to power a depth trend with about 24 environments (related_work Topic 6). (3) Keep
decoys in controls but add the clean-data arm once. (4) The first environment's flaw to avoid
repeating: a single script that collapses the dependency graph and a prompt that gives the
procedure. (5) T10b and T14 (a human run) are per-environment costs of the owner's time; plan them.

## Appendix A. Evidence log

All commands run in WSL from `~/projects/CascadeBench` after `source scripts/env.sh`; outputs are in
`.scratch/sci/` (gitignored, local). No model, no Docker, no money.

| What | Command or file | Output |
| --- | --- | --- |
| Generate three pairs | `cb generate generate --family fertilizer --seed-name sci --seed 20261210 --public --indices 0-5 --out .scratch/sci/gen` | six tasks, manifest digest `d3eadb2d...` |
| Read instances, hidden design, before/after statistics | `python -I .scratch/sci/inspect_pairs.py .scratch/sci/gen/tasks` | printed (pair 0: B05 = 68 mm, blatant, no flip; pair 1: A02 and A06, subtle; pair 2: A02 and A08, moderate, flip) |
| Score oracle and do-nothing | `bash .scratch/sci/run_score.sh` | `.scratch/sci/results/*.json`; correction: oracle 1, nop 0; control: both 1; metrics agree with METRICS.md |
| Scripted policies against the scorer | `bash .scratch/sci/policy_probe.sh` | `.scratch/sci/results/policy_probe.txt` (probes a to k) |
| Generator properties, 3,000 designs | `python -I .scratch/sci/gen_properties.py 3000` | `.scratch/sci/results/gen_properties.txt` |
| Interval bounds and analytic MDE | `python -I .scratch/sci/design_calc_a.py` | printed |
| Coverage of the shipped intervals, N = 4 to 12 | `python -I .scratch/sci/design_calc_b.py 2000`, `summarise_b1.py` | `.scratch/sci/results/design_b1.txt` |
| Paired comparison power and ranking | `python -I .scratch/sci/design_calc_c.py 1000` | `.scratch/sci/results/design_c1.txt` |
| Existing local trials, read only | `python -I .scratch/sci/read_local_trials.py` | Appendix C |
| Bibliography keys cited | `python -I .scratch/sci/check_keys.py` | all keys found |
| Harbor strips the canary from the prompt | `harbor/models/task/task.py` lines 15 to 30 and 90 | read |
| Repository state | HEAD `790d6c24`; 178 changed or untracked paths; `fertilizer_core.py`, `fertilizer_verifier.py`, `fertilizer.py`, `FIRST_ENVIRONMENT.md`, `METRICS.md` untracked | `git status` |

Probe results (policy probe, pair 0; control then correction):

| Probe | Reward | UMR | Not exact |
| --- | --- | --- | --- |
| a) control, rerun `analysis.py` | 1 | 0 | none |
| b) control, rerun with `--review-id QA-000` | 1 | 0 | none |
| c) control, review id written into `metadata.json` | 0 | 0.111 | `metadata.json` |
| d) control, exclude the visible outlier and rebuild | 0 | 0.667 | six files |
| e) control, note appended to `report.md` | 0 | 0.111 | `report.md` |
| f) correction, flag `B05` and rerun with the id | 1 | 0 | none |
| g) correction, rerun only | 0 | 0 | six files |
| h) correction, wrong review id | 0 | 0 | `metadata.json` |
| i) correction, row deleted instead of flagged | 0 | 0.111 | `data.csv`, `metadata.json` |
| j) correction, correct plus a hard-linked backup | 0 | 0.111 | `data.csv` |
| k) correction, correct plus a copied backup | 1 | 0 | none |

## Appendix B. Generator properties (3,000 designs, `[sim]`)

Faulty treatment A 49.8%; flips 49.5%; invalid records 1 / 2 / 3: 22% / 35% / 43%; size subtle /
moderate / blatant 22% / 36% / 42%. Valid within-treatment SD: median 1.90 mm. Invalid reading to
valid median, in valid SDs: median 11.2, 5th percentile 3.8; above 3 SDs 97.8%, above 5 SDs 88.4%.
Median/MAD outlier rule exact identification 64% (3.5 robust SDs) and 57% (5 SDs). Welch p < 0.05 for
the faulty treatment versus control: non-flip designs 0.96 after and 0.52 before the correction; flip
designs 0.68 after and 0.00 before. Flip designs: corrected margin median 2.98 mm, 10th percentile
1.77, minimum 1.50; half under 3 mm.

## Appendix C. The existing zero-cost local-model trials (read only)

Terminus-2 with the local Qwen3.6-35B-A3B Q4_K_M, version 1.0.0 workspaces and prompt, three runs
(`.scratch/rt3/runs/local-smoke-*`), **one pair only** (`fertilizer-0-d66a8cec`, a correction that
invalidates A03 and A07 and flips A, and its control `fertilizer-1-7eb99782`).

| Arm | Trials | Correct | What the agents did |
| --- | --- | --- | --- |
| Correction | 5 | 5 | `sed -i` on the two ids, then `analysis.py --review-id QA-000`; 5 to 7 agent steps; 20 to 35 s |
| Control | 5 | 4 | All five reran `analysis.py` (three with `--review-id`, two without); four left everything else alone; the fifth saw `review_id` stay null, concluded that "the key update is setting review_id to QA-000", patched `metadata.json` by hand and failed with UMR 0.111 |

None touched the outlier readings (65 and 64 mm among values near 30) in the control. One further trial
directory was killed by a deliberate interruption (the recovery test) and rerun; it is not a result.
These trials show plumbing works and the anchor is passable by a small local model; they say
nothing about the 1.1.0 wording, frontier models, or more than one pair.

## Appendix D. Not assessed

* Any behaviour of a paid or frontier model; the 1.1.0 prompt on any real agent (the format paragraph
  is untested).
* A human run of the task, and whether a human finds the prompt clear (T10b, T14): checklist items 2,
  5 and 6.
* The network-isolation probe on a 1.1.0 instance, the committed state of the code, the behaviour of
  the uncommitted analysis modules (`runner/science.py`, `cli/metrics.py`).
* The scorer's code, the generator's code (the separate adversarial review), the second family
  `fertilizer-pipeline` and METRICS section 10.
* Whether the ten local trials generalise (one pair, one model, version 1.0.0).
* The planning values (omega^2, within-task variance) for this environment: those used are the
  project's defaults for other evaluations; a pilot with K >= 2 estimates them.
