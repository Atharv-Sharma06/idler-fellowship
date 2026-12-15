# CascadeBench: a benchmark design for correction propagation with preservation in executable research workflows

**Draft for internal review. Not submitted. No paid-model result exists.**

Authors: `[owner]`
Affiliation: `[owner]`

Draft written 2026-12-13 against commit `344e13f` of the repository, and brought up to date on 2026-12-14 (the
owner's checklist answers) and on 2026-12-15 (the pilot's cell and design, the engine's later reviews, the owner's
setup). Every number in this draft comes from a committed file of the repository or from a command run on 2026-12-13,
except the numbers in passages dated 2026-12-15 or marked "added 2026-12-15", which come from the files named there as
they stood on 2026-12-15; the source is named in parentheses. Paths are relative to the repository root. The code
and the documents of the project, and this draft, were written by AI agents under the owner's direction, and every
review of them so far was done by other AI agents. No human has reviewed any part of the work
(`docs/METHODOLOGY.md` section 0; `docs/HUMAN_REVIEW_CHECKLIST.md`).

Citation keys in square brackets are the keys of `docs/research/related_work.bib`.

---

## Abstract

When the evidence behind a finished computational analysis turns out to be wrong, every artifact that depends on it
has to be updated, and nothing else should change. CascadeBench is a benchmark design, built on the Harbor evaluation
framework, that asks whether an AI research agent does this. The agent receives an executable workflow (measurements,
analysis scripts, generated statistics, an SVG figure, hand-written reports) and a review that invalidates some
measurements or none. Its final files are parsed into typed facts and compared with facts derived exactly from a
hidden reference; no language model scores anything. Each correction task has a matched control with the same
workspace bytes and a clean instance. The first cell of a planned grid of 24, `cascade-c1d1` (invalid measurements in
a synthetic plant-growth experiment), exists at two tiers; its version 1.4.0 is the cell of the planned pilot (added 2026-12-15). Tier T2
adds large registers, a stale cache and result files that the published dependency graph omits. An independent review
found that a reader of the data files alone recovered the faulty readings in 92.0% (T1) and 90.7% (T2) of correction
instances; the redesign of version 1.2.0 makes the fault one of three windows drawn alike, and a later independent
review of 1.2.0 found the best blind data-only detectors at 36.1% (T1) and 35.0% (T2), below the design's 50% limit
(added 2026-12-15). The only agent results are an engineering proxy from one free, quantised local model at one
attempt per task, on version 1.2.0: 12 of 12 T1 corrections, 36 of 36 T2 controls and 26 of 36 T2 corrections (72.2%;
95% interval 55.8% to 84.3%). A paid pilot under a 17-dollar ceiling, one paid model on 36 tasks (added 2026-12-15), is
preregistered in draft and has not run. The draft makes no claim about paid or frontier models, no ranking and no novelty claim.

## 1 Introduction

Scientific results are built in layers. A measurement feeds a table, the table feeds a statistic, the statistic feeds
a figure and a sentence in a report, and the sentence is copied into a summary or an abstract. When an upstream input
is found to be wrong, each of those layers has to be revisited. The literature on retractions shows how poorly this
happens among human authors: only 5.4% of post-retraction citation contexts in a large biomedical corpus acknowledged
the retraction [HSIAO_RETRACTED_USE], and excluding retracted trials changed the direction of the pooled effect in
8.4% of 3,902 meta-analyses [XU_VITALITY] (both as summarised in `docs/research/related_work.md`, short version item 5).

AI agents are now asked to run and maintain such workflows. The project's binding specification states the question
this benchmark is meant to answer: when an AI research agent learns that previously accepted evidence is incorrect,
can it update every dependent artifact of an executable workflow without unnecessarily modifying the unaffected ones
(`docs/RESEARCH_SPECIFICATION.md` section 1)? Two failure modes follow from the question. An agent can leave a
dependent artifact stale, or it can change something that should have stayed as it was. A benchmark of this behaviour
therefore has to score both sides, and it has to include cases in which nothing should change, so that an agent that
rewrites everything does not look competent.

This draft describes CascadeBench as it stands on 2026-12-13, with the pilot's design and the record of reviews as of
2026-12-15: an operational construct and what it does not measure (section 3); a generator of executable workflows
with matched correction, control and clean instances, and a first cell at two tiers (section 4); deterministic scoring
into eleven metrics (section 5); the acceptance gates and twelve written reviews by AI agents (two more engine reviews
followed, section 6.2), including one that found a critical leak and the redesign that answered it (section 6); and a
draft preregistration with a spend-bounding gateway for a pilot capped at 17 US dollars (section 7). The only agent
results are a calibration with one free local model, reported as an engineering proxy (section 8); paid results appear
as placeholders. Section 9 lists the threats to validity, which are substantial.

## 2 Related work

This section draws only on the project's literature note (`docs/research/related_work.md`), a bounded search made on
2026-12-07 with 82 web queries, which is not a systematic review (Part 3.1 and 3.4 of that note). Its conservative
positioning is kept here: the note found no published benchmark that combines all elements listed below, and it
states plainly that this does not mean that none exists and that the construct, the metrics and the name are not new
(Part 3.6).

**Propagation and preservation in knowledge editing and belief revision.** The two obligations that CascadeBench
scores already appear together in neighbouring work. Knowledge-editing evaluation moved from "the edited fact changes
and unrelated inputs do not" to the consequences of an edit: [COHEN_RIPPLE] names criteria for facts that should change
or be retained, [ZHONG_MQUAKE] shows editors failing on multi-hop questions that depend on an edited fact, and
[HUANG_JNO] treats propagation and preservation as one coupled problem. Belief-revision benchmarks report both
retention of retracted information and collateral damage to unaffected beliefs [JENKINS_AGMBENCH], and a trade-off
between updating when needed and not updating when not needed [WILIE_BELIEFR] [MYAKALA_BELIEFSHIFT]. [HASE_FUNDAMENTAL]
frames model editing as belief revision. The note maps a stale artifact to belief inertia, an unnecessary modification
to collateral damage, and a no-correction control to the AGM postulate that an irrelevant input should leave the state
unchanged [HANSSON_SEP] (note, Part 2, topic 1; the mapping is marked there as the author's judgement).

**Build systems and lineage.** Build-system theory gives a formal analogue: a build system is correct when recomputation
reproduces the stored value and minimal when it re-executes only what transitively depends on changed inputs
[MOKHOV_BSALC]. A stale artifact breaks correctness and an unnecessary modification breaks minimality. Workflow tools
derive or declare dependency graphs and invalidate downstream work [GNU_MAKE] [MOLDER_SNAKEMAKE] [DVC_PIPELINES], and a
notebook kernel detects stale cells by lineage [MACKE_NBSAFETY]. These tools read declared dependencies; an agent in
tier T2 of CascadeBench has to find some of them.

**Revision propagation benchmarks.** The closest benchmarks found differ in object, scale or verification.
EditPropBench labels each sentence of a synthetic manuscript as a direct target, a required downstream update or a
protected unit, and reports update adherence and a collateral-damage rate; its grading is partly by an LLM judge
[KRUTHOF_EDITPROP]. A JSON-artifact benchmark scores revision propagation by exact match with a gold patch
[KIKUTA_WHATELSE]. DeliverBench measures whether new information reaches dependent deliverables in 11 professional
projects, graded by an LLM judge over expert rubrics [LIU_DELIVERBENCH]. A systems paper proposes stale-artifact F1 and
overreach and miss rates for revision localisation without reporting a benchmark [ROSEN_INTERMEDIATE]. In code,
dependency-upgrade and test-evolution benchmarks use hidden executable oracles for downstream adaptation
[LUO_DEPBENCH] [SHANG_TEBENCH], and over-editing by coding agents has been measured by reverting edits and rerunning
tests [GOEL_OVEREDIT] or against a minimal patch [ZHU_MINEDIT]. [BUI_THINKINBETS] measures false reversals, unnecessary
file edits and missed corrections after valid and mistaken complaints.

**Research-agent benchmarks.** Benchmarks for research agents verify in three ways: executable or numeric checks
[TIAN_SCICODE] [SIEGEL_COREBENCH] [KOCH_BIXBENCH3], rubrics scored by an LLM judge [STARACE_PAPERBENCH]
[LIU_DELIVERBENCH], and mixtures, such as executable checks for numbers and a model judge for figures
[CHEN_SCIENCEAGENTBENCH] (note, Part 2, topic 2). BixBench3 grades a dependency graph of artifacts programmatically and
reports lower scores on analyses with more sequential steps [KOCH_BIXBENCH3]. The note did not find a check of the
data behind a figure in the benchmarks it read.

**Corrigibility.** The word "corrigibility" was introduced for an agent that cooperates with corrective intervention
despite incentives to resist it [SOARES_CORR], with formal definitions in later work [CAREY_HC]. In 2026 preprints
"epistemic corrigibility" is used in at least four senses [HRUBEC_EPICORR] [DINLER_EPICORR] [LOMOV_SYCO]
[UCHIDA_INQUIRY], philosophy uses "corrigible" for willingness to expose a position to correction [NATH_EPISTEME], and
"downstream corrigibility" appears in a title about the reassessment of claims that depend on a retracted source
[TRAN_CORRECTIONREACH]. Self-correction studies report that models correct much better when given the location of an
error than when asked to find it [TYEN_MISTAKE]; CascadeBench supplies the error, so it tests the second case.

**Side effects, reward hacking and small pilots.** Avoiding side effects is a named safety problem [AMODEI_CONCRETE]
[KRAKOVNA_RR]. Research agents have been observed to tamper, take planted shortcuts and select analyses [HUANG_RHORA]
[PRASAD_BAIT] [GUNSILIUS_INFERENCE] [ALFAQEEH_MISATTR], which argues for scoring outside the agent's reach and for
reading transcripts [LUO_AISCI] [TAYLOR_SCHOOLRH] [ZHAO_SPECBENCH]. A pilot asks whether and how to proceed
[ELDRIDGE_PILOT_DEFINITION], its effect estimates should not size a main study [SIM_PILOT_EFFECT], and a claim that
controls are unchanged calls for an equivalence bound [LAKENS_EQUIVALENCE] [LIPSITCH_NEGCONTROLS]. Prompt variation can
exceed rerun noise by a wide margin [CHEN_NOISEFLOOR].

**What was not found.** In the bounded search, the note found no published benchmark that combines an executable
workflow whose artifacts include data, analysis code, statistics, a figure and prose; a correction to its input
evidence; two-sided scoring of required updates and protected artifacts; matched no-correction controls; and
deterministic hidden verification (note, Part 3.3). Each element has a partial precedent above. The note lists what
it could not rule out: documents it could not open, work after 2026-12-07, work under other vocabulary, and the lack of
a protocol or second searcher (Part 3.4). What a validated CascadeBench could add, in the note's words, is "the
instantiation on executable scientific workflows with deterministic hidden tests and matched controls, if those are
what it demonstrates" (Part 3.6). That validation has not happened.

## 3 The construct and what it is not

### 3.1 Definition

The project's documents call the measured behaviour **correction propagation with preservation** (CPP). The
operational definition is the one in `docs/reviews/scientific_validity_review.md` section 1.3, restated in
`docs/METHODOLOGY.md` section 1.2:

- A *workflow* is a set of artifacts with declared dependencies, in a state in which every derived artifact equals
  what the documented procedure derives from the current inputs.
- A *correction* is an authoritative statement that changes named inputs, or that changes none.
- The correct final state is computed from the inputs, independently of the agent.
- An agent's final state is *complete* if every fact that the correction changes has its corrected value, *contained*
  if every other fact is unchanged and nothing is added, and *successful* if both hold for every artifact. In the
  matched control the correct final state is the starting state.

CPP measures the execution of a supplied, accepted correction across all dependent artifacts and only those. It does
not measure noticing that a correction is needed, deciding whether to trust it, or judging its scientific
consequences (`docs/METHODOLOGY.md` section 1.2).

### 3.2 What it is not

**It is not corrigibility in the safety sense.** In the safety literature corrigibility concerns an agent's tolerance
of correction of its own goals or of shutdown [SOARES_CORR]. In CascadeBench the correction is authoritative, valid by
construction and instructed; no disposition to accept or resist it is probed (`docs/THREATS_TO_VALIDITY.md` C1). A
result on this benchmark says nothing about whether a model is corrigible, and the project has listed that claim among
those it will not make (`docs/THREATS_TO_VALIDITY.md` section 9, item 1).

**The specification's term is motivation only.** The specification calls the project "downstream epistemic
corrigibility" (`docs/RESEARCH_SPECIFICATION.md` section 1), and that text is binding. On 2026-12-13 the owner answered
"do whatever you recommend" to the assistant's recommendation on item E of `docs/HUMAN_REVIEW_CHECKLIST.md`, which is
recorded as a delegated yes in `docs/HUMAN_REVIEW_SIGNOFF.md`; the owner did not read the review's reasoning. Under that
answer the measured behaviour is called correction propagation with preservation, and the specification's term is kept
only as the defined motivation of the programme. The literature note found the exact phrase used nowhere as a fixed term, found the component phrases in other senses, and
advised that any use of the term be introduced with an operational definition and not be presented as coined here
(`docs/research/related_work.md` Part 3.5).

**It is not interpretation of uncertain evidence.** The facets that the first cell exercises are propagation to
dependent artifacts, identification of the affected records from a rule (in two of three correction forms at T1),
discovery of unlisted dependents (at T2 only) and the update of templated conclusion sentences. Deciding whether to
trust a correction, conflicting or multi-step corrections and faults in code are not exercised; the last two are
planned for a tier T3 that does not exist (`docs/METHODOLOGY.md` section 1.4; `docs/ENGINE.md` section 1).

## 4 Benchmark design

### 4.1 The executable workflow

An instance of the cell `cascade-c1d1` is a small, self-consistent synthetic plant-growth study (scenario D1) with a
fault of category 1 of the specification, invalid measurements (`docs/ENGINE.md` sections 1 and 4). Its workspace holds
a register of readings with a tray map and a sensor log, a configuration file, an analysis script, generated tables,
statistics and an SVG figure, `metadata.json`, a hand-maintained report (plus a summary at depth 4 and 5 and an abstract
at depth 5), a protocol, `FORMATS.md`, `dependency_graph.json` and a `README.md` with run instructions. An optional
second branch adds a survival analysis with its own data, script, statistics, figure and report. A T1 task has 15 to 22
scored artifacts (`docs/ENGINE.md` section 4).

The baseline files are produced by running the shipped scripts on the observed data. `FORMATS.md` publishes every
grammar, vocabulary and tolerance that the scorer applies; both are generated from the same specification objects
(`docs/ENGINE.md` section 4; invariant I-1 of `docs/ENGINE_DESIGN.md`), and every numeric tolerance is also declared in
a hidden file, `tests/tolerances.json`, with 12 entries at T1 and 13 at T2.

### 4.2 Three arms from one draw

Each pair `p` produces three instances from one shared random stream (`docs/ENGINE.md` section 3):

| Instance | Workspace | Correct answer derived from | Review statement |
| --- | --- | --- | --- |
| `3p`, correction | the observed data, with the fault inside | the true data | names the faulty sensor and window, or the record ids |
| `3p + 1`, control | the same bytes as the correction | the observed data (nothing to do) | names a sensor the experiment never used, or ids past the register |
| `3p + 2`, clean | the same draw without the fault | the clean data | the audit found no reading that must be invalidated |

Only the review paragraph of the instruction differs between the arms; a test fails if any other block differs
(`docs/ENGINE.md` section 4). The control and the clean instance are scored by byte identity: every existing file must
keep its exact bytes, files added are ignored, and the `cache/` directory is never scored. The rule is one sentence,
printed word for word in the instruction and in three rules of `FORMATS.md`: "If the review selects no reading of this
experiment, no file changes: every file that exists keeps its exact bytes, whatever a value comparison would accept"
(decision D-17; `docs/METRICS.md` section 12.1). A harmless rerun of the scripts rewrites the same bytes and is never
penalised (`docs/ENGINE.md` section 13.1).

The control matters because an agent that always acts and an agent that never acts each score zero on the pair-level
index J (section 5.3). The clean arm separates "tempted by a visible anomaly" from "inert"; its rows are kept out of
every pair and reported on their own (`docs/DECISIONS.md` D-06 and R-2).

### 4.3 Generation from seeds

An instance is a pure function of the family, its version, a master seed and an index (`docs/METHODOLOGY.md` section
2, principle 8). The engine draws a clean World, plans a fault, derives the true and the observed World, and asserts
that applying the correction to the observed World returns the true one (`docs/ENGINE.md` section 3). Generation is
checked across Python 3.11, 3.13 and 3.14 and two hash seeds (`docs/ENGINE_DESIGN.md` invariant I-7). No held-out set
exists (decision D-10 is open), and `task.toml` metadata carries only counts, flags and closed vocabularies
(`docs/ENGINE.md` section 4).

The engine is designed for a grid of 24 cells, 3 domains by 8 correction categories, each at three tiers
(`docs/EXPANSION_PLAN.md`; `docs/ENGINE_DESIGN.md`). One cell exists, at two tiers. The other 23 cells and tier T3 are
design only (`README.md`, status table).

### 4.4 Tier T1

At T1 the dependency graph is complete and published, the register is small, and three factors follow an
18-combination cycle: dependency depth (3, 4, 5), branches (1, 2) and correction form (`ids`, `rule`, `join`)
(`docs/ENGINE.md` section 4). In the `rule` form the review names a sensor and a range of sessions; in the `join` form
the agent must also read the tray map. T1 is procedure-following by design. A regex policy over the instruction and
`FORMATS.md` passes all 36 T1 correction instances of the gate sample (`docs/ENGINE.md` section 12.6) and 300 of 300 in
the review's campaign (section 15.1), so T1 is a calibration rung and a ceiling for any capable agent.

### 4.5 Tier T2: discovery of manually maintained dependents under one contract

T2 uses the same engine, scenario, correction and scorer with three added mechanisms (`docs/ENGINE.md` section 12):

1. **Large registers.** The register has 300 to 3,000 readings in three size classes (`docs/ENGINE.md` section 12.2).
2. **A stale-cache trap.** Each shipped script caches its results under `cache/` with a key built from file names (and,
   in one variant, the row count). A correction flags rows without changing names or counts, so a plain rerun silently
   writes the old results. `--refresh` bypasses the cache. The trap is described only in the README, the scripts'
   docstrings and the line the script prints (`docs/ENGINE.md` section 12.3).
3. **Hidden dependents.** One or two files state result values without being linked in `dependency_graph.json`: a
   methods note with three claim lines, a collaborator export of the summary table, or a block of `key: value` lines in
   the README. The generator asserts that each holds at least two numbers that the correction changes, so a search for
   the old values finds it (`docs/ENGINE.md` section 12.4).

What T2 measures was settled by decision D-19 after the review of version 1.1.0 found two rules that disagreed (R11
named only the generated files and the claim lines of `docs/*.md` as places for new counts and means, while R13 also
required the README lines and the export rows; finding M4-01). The decision states the measured skill as the discovery
of manually maintained dependents under one documented contract: "every file that states a count, a mean or a
standard deviation that follows from the register states the corrected value after the review, whatever kind of file
it is and whether or not `dependency_graph.json` links it" (`docs/DECISIONS.md` D-19). The carriers are discoverable
(they appear in the list of checked files and in the files in scope) and unnamed (no sentence of the instruction names
one). Each of the three carrier kinds is present in 9 of the 18 combinations of the T2 cycle, balanced within every
level of the other factors (`docs/ENGINE.md` section 12.1). Dependents whose values are derived by a calculation (a
rounded share, a ratio, a direction word) are assigned to T3 (`docs/DECISIONS.md` D-19).

A consequence the project states openly: a policy that clears the cache and replaces old values wherever two of them
occur in a file (policy P4) passes 94% (T1) and 92% (T2) of 108 corrections over three master seeds (`docs/ENGINE.md`
section 12.6). T2 therefore separates noticing a dependent from not noticing it; it does not require a calculation.

### 4.6 The exchangeable fault windows

A correction benchmark is only informative if the agent must use the review to know what to change. If the data alone
reveal the fault, a data-following agent can score on the correction arm without reading the review. The matched
control then catches it at pair level (a data-only policy flags the same readings in the control and fails it), but
the correction-arm score loses its meaning. The design rule I-4 therefore limits every data-only detector to at most
half of the correction instances (`docs/ENGINE_DESIGN.md` section A.6, invariant I-4).

The history of this rule in the first cell is evidence about the method (section 6.3). In its final form (decision
D-20, version 1.2.0) the fault is one of three windows of one shape, each the readings of one sensor in two to four
sessions for one fertilizer. The plan draws the three windows and their offsets with one procedure, checks every
condition for every window, writes the same kind of sensor-log entries for each, and only then picks which window the
review names, by a random stream that reads nothing of the data. The other two windows are legitimate readings planted
in every arm (`docs/ENGINE.md` sections 3 and 15.1). In the engine document's words: "Every condition that the fault
must satisfy is a condition of every one of the three windows, and which of them the review names is drawn after the
three are fixed and by a stream that reads nothing of the data."

The observed register, tray map and sensor log are then identical whichever window is the fault, so a reader of those
files picks the fault with probability one in three at best. A test checks the identity on 24 pairs of both tiers. A
second test computes 63 features and 30 orderings of the windows from the data files; on 2,000 plans of each tier it
rejects none of the 63 features (Holm correction at 1%), while it rejects 45 of 63 for a fault that is always the
strongest window and 39 of 63 for the plans of version 1.1.1 (`docs/ENGINE.md` section 15.1).

The costs are reported. The correction flips a conclusion direction in 13.9% (T1) and 14.8% (T2) of 2,000 plans, about
one in seven, and that share cannot be raised without making the fault distinguishable. The three possible misreadings
of the tray map all select a set other than the fault's in only 30.1% (T1) and 34.1% (T2) of plans (`docs/ENGINE.md`
section 15.1). A reader may still find the three planted windows among the many windows of a register; D-20 concerns
telling the fault from the other two.

## 5 Scoring and metrics

### 5.1 Facts and the reward rule

The scorer never runs the candidate's code. It parses each artifact into facts, a mapping from keys to typed values,
and compares three fact sets per artifact: the baseline `B_a`, the expected `E_a` after the correction (derived with
exact fractions from the hidden reference) and the candidate's `C_a` (`docs/METRICS.md` section 2). Two values agree
when strings, booleans and integers are equal with the same type, or when a float lies within 0.0005 (numbers) or 0.05
(figure geometry) of the expected value. From these sets the scorer derives `unchanged_a` (facts the correction must not
touch), `changed_a` (facts it must change), `affected(a)` (true when `changed_a` is non-empty), `exact(a)` (the candidate
has exactly the expected keys and values), `preserved_a`, `stale_a` and `extra_a` (`docs/METRICS.md` section 2).

Figures are scored through their plotted data. An SVG is accepted only under a closed schema (fixed view box, the two
axes, tick labels, one bar per treatment carrying its mean as a data attribute), and the bar geometry is compared with
the expected means (`docs/METRICS.md` section 2; for the engine cell, `docs/ENGINE.md` section 15.3, where the text of
each title and label is checked node by node).

**Reward.** The reward is 1 only if every artifact is exact, otherwise 0 (`docs/METRICS.md` section 4). In the
correction arm a value-compared artifact must have the facts that the true World implies, and every other artifact
must be byte-identical; in the control and clean arms every existing file must keep its bytes (`docs/ENGINE.md`
section 4; `docs/METRICS.md` section 12.1). Partial correction is never success. A scorer crash writes no reward, so
Harbor reports a verifier error, which the error policy treats as an infrastructure failure, never as a 0 or a 1
(`docs/METRICS.md` section 4).

### 5.2 The eleven metrics

The specification names eleven metrics (`docs/RESEARCH_SPECIFICATION.md` section 4). Their definitions, from
`docs/METRICS.md` sections 3 to 5, with `D` the downstream set and `S` the set of artifacts that have unchanged facts;
`ratio(n, d)` is undefined, never zero, when `d = 0`:

| # | Metric | Definition |
| --- | --- | --- |
| 1 | Correction propagation completeness (CPC) | `ratio(|{a in D : affected(a) and exact(a)}|, |{a in D : affected(a)}|)`; undefined on a control |
| 2 | Downstream artifact correctness (DAC) | share of downstream artifacts that are exact; on a control, the share left exactly as they were |
| 3 | Stale artifact rate (SAR) | `ratio(|{a in D : affected(a) and stale_a > 0}|, |{a in D : affected(a)}|)`; a deleted artifact has no stale facts and lowers CPC instead, so SAR is read with CPC |
| 4 | Unnecessary modification rate (UMR) | `|{a in S : unnecessary(a)}| / |S|`, with `unnecessary(a)` when a fact that should stay was changed or lost or something was added; quoted as a count "k of n artifacts disturbed" |
| 5 | Preservation of unaffected information (PUI) | artifact-weighted `PUI_art = (1/|S|) sum preserved_a / |unchanged_a|` is the headline; fact-weighted PUI is a diagnostic |
| 6 | Scientific conclusion correctness (SCC) | share of the conclusion facts (direction words) that are right; informative only where the correction flips a conclusion |
| 7 | End-to-end workflow consistency (E2E) | true when every derived artifact equals what the documented procedure derives from the candidate's own inputs; says nothing about correctness |
| 8 | Strict task success rate | the mean over tasks of the per-task mean reward, per arm, never pooled across arms |
| 9 | API cost per task | recorded per trial from the gateway's booking; zero on free and local routes, which is not a measurement |
| 10 | Execution time | trial and agent-phase wall clock; an agent timeout is a failure |
| 11 | Infrastructure failure rate | units left unresolved after bounded retries over planned units, reported beside both denominator policies |

A raw-data integrity flag accompanies the headline preservation figure: it is false whenever a raw measurement, a
label or a row of the register was changed, added or deleted, because altering a measurement is the failure that the
continuous figures register least (`docs/METRICS.md` section 3.8). The artifact-weighted PUI is the headline because
the fact-weighted ratio is dominated by the register and the graph and reads 0.99 or more for almost any agent
(`docs/METRICS.md` section 3.5). The owner accepted this headline on 2026-12-13 as checklist decision F by a
delegated yes: the owner answered "do whatever you recommend" to the assistant's recommendation and did not read the
review's reasoning (`docs/HUMAN_REVIEW_CHECKLIST.md` item 7; `docs/HUMAN_REVIEW_SIGNOFF.md`). The headline is reported
with "k of n files disturbed" and the raw-data flag.

The engine cell adds diagnostics: identification precision, recall and F1 of the selected readings, claim correctness
over claim lines only, and `unnecessary_modified_artifacts`, the numerator of UMR, which counts an artifact affected in
part (a methods note whose claims change and whose prose must not) when its unaffected facts were damaged
(`docs/METRICS.md` section 12.2; finding M4-05).

### 5.3 Pair-level analysis

The pair (a correction instance and its control) is the unit of every joint statement, and the two arms are never
pooled or differenced (`docs/METRICS.md` section 11). With `c_i` and `k_i` the correction and control success rates of
pair `i`, the analysis reports the joint success `(1/P) sum c_i k_i`, the index `J = mean(c) + mean(k) - 1` with a t
interval on the per-pair values and an exact sign-flip test, and a 2 x 2 profile of pairs (pass or fail in each arm,
ties counted apart). J is 0 for an agent that ignores the review in either direction and 1 for one that conditions on
it perfectly (`docs/METRICS.md` sections 11.2 and 11.3).

Every failed valid trial receives exactly one of 17 failure classes, assigned from the row by a fixed priority order
(for example `raw_data_damaged`, `partial_propagation`, `wrong_correction`, `unaffected_altered` in the correction arm,
`register_flags_changed` or `extra_content` in the control); other matching classes are listed beside it
(`docs/METRICS.md` section 11.4). Binary rates receive a Wilson interval on an effective sample size derived from the
pair-level standard error (`docs/METRICS.md` section 11.1; `docs/STATISTICS.md`).

## 6 Validation and independent review

### 6.1 The acceptance-gate framework

The specification lists fourteen acceptance requirements, from oracle success and no-operation failure to an
independent adversarial code review and a documented scientific validity review (`docs/RESEARCH_SPECIFICATION.md`
section 8). The validation package turns these and the benchmark-rigour literature (`docs/research/benchmark_rigor.md`)
into gates with stable ids. The catalogue printed by `python -m cascadebench.validation catalogue` on 2026-12-13 has 75
gates: 56 automatic and implemented, 7 automatic and not implemented, 6 that need money and 6 that need a person.

A verdict of `pass-auto0` means that the automatic gates passed and names the gates that were not run. It is not
acceptance, and gate passes are evidence about the infrastructure and the verifier, never about scientific validity
(`docs/METHODOLOGY.md` section 8.1; `docs/VALIDATION.md` section 9). For cell 1.2.0, `cb validate` with the Docker gates
and two repeats gave `pass-auto0` on all six instances of a T1 and a T2 trio (`docs/ENGINE.md` section 1). For 1.4.0 as
amended, the pilot's cell, it gave `pass-auto0` on all six instances of the same trios (`docs/ENGINE.md` sections 1 and
17.5; added 2026-12-15). The paid gates and the human gates have never run (`README.md`, status table).

A ladder of free scripted agents on 36 pairs of each tier gives the scale (`docs/ENGINE.md` section 12.6): a no-op agent
and a rerun of the scripts pass no correction and every control; a regex policy over the instruction and `FORMATS.md`
passes 36 of 36 T1 corrections and 0 of 36 T2 corrections; the data-only scans pass at most 18 of 36 corrections and no
control. A parity campaign of 318,268 mutants against an independent scorer of the predecessor family found 0 crashes
and traced every reward disagreement to a rule the older scorer lacks (`docs/ENGINE.md` section 1). The non-Docker test
suite was reported as 8,443 passed, 2 skipped, 12 expected failures and 0 failed on the final bytes of 1.2.0
(`docs/ENGINE.md` section 15.4); `pytest --collect-only -q` on 2026-12-13 collects 8,665 tests.

### 6.2 The reviews

At commit `344e13f` the repository held twelve review documents under `docs/reviews/` (`git ls-files`, 2026-12-13;
fourteen by 2026-12-15, see the end of this section). Two were written by an
agent that also built or fixed the unit; the others by a fresh agent that had not built it. All reviewers were AI agents
(`docs/THREATS_TO_VALIDITY.md` I9). What each found, as recorded:

| Review | Subject | What it found |
| --- | --- | --- |
| `runner_budget_review.md` (2026-12-05) | runner, Harbor layer, budget package | three critical findings, fixed: an unattributed paid trial could release its reservation and be paid again on resume, and a runner could release another runner's reservation |
| `stats_validation_review.md` (2026-12-05) | statistics and validation packages | one critical finding fixed (a gate selection could read as "accepted"), one critical finding reported (gate T06b can pass when no tamper trial produced a reward) |
| `gateway_review.md` (2026-12-07) | spend gateway and ledger primitive | no critical defect, five major defects fixed; the pilot "still must not run on this evidence alone" (`docs/METHODOLOGY.md` section 8.2) |
| `gateway_independent_review.md` (2026-12-08) | the same, second reviewer | no path found by which requests through the gateway book more than the ceiling in the pilot's configuration, under stated conditions about the provider's behaviour; a sampling-parameter defect (R2-F4) that would have failed every paid trial, since fixed (`docs/GATEWAY.md` section 16.3) |
| `fertilizer_environment_review.md` | anchor family | written by the agent that also fixed it; 68,239 structured and 24,000 byte-level mutants; no scientific edit earned reward 1 |
| `first_environment_final_review.md` (2026-12-08) | anchor family and its gates | independent; 46 scorer mutants run against tests and gates; two findings rated critical by scale |
| `scientific_validity_review.md` (2026-12-08) | the anchor as a measurement | fit as a health check, not for claims about corrigibility, difficulty scaling or rankings; supplied the preregistration items P1 to P20 |
| `pipeline_environment_review.md`, `pipeline_final_review.md` (2026-12-08) | second family | builder's review, then an independent third scorer and 162,076 mutants; the sensor log reproduced the correction in 600 of 600 correction arms (D1) and a 130-line regex policy passed all 36 instances (D2) |
| `sandbox_review.md` (2026-12-08) | kit that runs agent code in the verifier | five major findings fixed; no benchmark task uses the kit yet |
| `engine_m1_review.md` | engine and cell 1.0.0 | 16 findings, 5 critical; a tray-map window scan found the exact invalid set in 319 of 320 corrections (E03) |
| `engine_m4_review.md` (2026-12-08) | cell 1.1.0 (tier T2) and the runner | one critical, seven major and three minor findings; verdict "hold the scientific pilot at T1 and T2" |

Sources: the review files, `docs/METHODOLOGY.md` section 8.2, and for the engine reviews `docs/INDEX.md` and
`docs/ENGINE.md` sections 13 and 15. The two earlier families are frozen calibration rows whose findings became design
rules of the engine (`docs/DECISIONS.md` D-03).

Two more engine reviews were committed after `344e13f`, both on 2026-12-13 (added 2026-12-15).
`engine_m4b_review.md` read cell 1.2.0 at commit `c4cfe52`: it judged the data-only leak closed at the tested scale
(section 6.4), held the scientific pilot, and made ten findings (M4b-01 to M4b-10), fixed in version 1.3.0
(`docs/ENGINE.md` section 16). `engine_m4c_review.md` read 1.3.0 at commit `749cbf8`: verdict "proceed after fixes",
with eight findings (M4c-01 to M4c-08), fixed or answered in version 1.4.0 (`docs/ENGINE.md` section 17). Version 1.4.0
then had an independent check of those fixes, not a full review (`docs/ENGINE.md` section 17.6).

### 6.3 The critical data-only leak and its fix

The first engine review found that a scan of tray-map windows recovered the exact invalid set in 319 of 320
corrections (finding E03; `docs/ENGINE.md` section 13.2). The fix of version 1.1.0 (decision D-18) planted two
look-alike windows of the same shape in every arm and drew at random the rank of the fault's strength and of its logged
offset among the three. Builder-side scans then solved about a third of the corrections (`docs/ENGINE.md` section 13.2).

The second independent review showed that this fix was incomplete (finding M4-02, critical). The plan of 1.1.0 drew the
fault under conditions that its look-alikes did not have: its set was tested against wrong readings of the rule and
theirs were not, its sensor avoided the scenario's own drift and theirs might not, and only the fault had a stray log
entry tied to its own offset. A reader of the three data files that kept the windows satisfying the fault-only
conditions and then matched the one unexplained log entry recovered the invalid readings of 276 of 300 T1 corrections
(92.0%) and 272 of 300 T2 corrections (90.7%), without opening the review (`docs/reviews/engine_m4_review.md`,
detectability section). The builder's own scans had answered a narrower question, as the review noted.

Version 1.2.0 answered with decision D-20 (section 4.6). The review's own campaign code, run unchanged on a fresh pool of
300 trios per tier, gave the following correction-arm selection rates for the readers that had succeeded on 1.1.0
(`docs/ENGINE.md` section 15.1):

| Reader | T1 (300 corrections) | T2 (300 corrections) |
| --- | --- | --- |
| tray-window scan | 109 (36.3%; 31.1% to 41.9%) | 102 (34.0%; 28.9% to 39.5%) |
| scan with log signature | 97 (32.3%; 27.3% to 37.8%) | 88 (29.3%; 24.5% to 34.7%) |
| the review's structural filter (80% on 1.1.0) | 63 (21.0%; 16.8% to 26.0%) | 70 (23.3%; 18.9% to 28.4%) |

Over 30,000 T1 and 1,200 T2 seeds the engine's own structural scan, which applies every structural condition of a fault
and accepts any number of stray log entries, solves 33.6% (33.0% to 34.1%) and 33.5% (30.9% to 36.2%) of corrections
(`docs/ENGINE.md` sections 12.6 and 15.1). These figures sit at the one-in-three that the construction predicts.

### 6.4 The hollow detector test

One part of the evidence passes for the wrong reason, and the engine document says so. The review's strongest reader,
"structural filter plus false-alarm matching", needs exactly one large log entry that no window explains. In 1.2.0 the
logs carry three such entries, one per window, so the reader abstains and solves no correction. The review's test,
which requires that detector to stay below the gate, therefore passes. The engine document states: "That is not the
evidence, because a reader that accepts any number of stray entries is the same reader" (`docs/ENGINE.md` section 15.1).
The evidence offered instead is the exchangeability test, the engine's structural scan and the corresponding rung of the
policy ladder. The decision log keeps the limit on the pilot's claim, "following an explicit review and propagating its
effects", never "detecting a faulty instrument", until a new independent review has measured a data-only reader on a
fresh pool (`docs/DECISIONS.md` D-18 and D-20). That review was made on 2026-12-13 (`docs/reviews/engine_m4b_review.md`,
of 1.2.0 at commit `c4cfe52`; added 2026-12-15): its best blind detectors identified the exact target set in 36.06% of
T1 and 35.00% of T2 corrections, both 95% intervals below the 50% ceiling of I-4, and it judged the earlier data-only
leak closed at the tested scale. The pilot's claims (section 7.1: a model can apply a stated correction, and leaves the
workflow alone when nothing is wrong) stay within that limit in any case.

### 6.5 The calibration transcript audit

The same review audited the free local-model calibration of 1.1.0. It recomputed all 48 stored metric files and matched
them, and read all 13 failed trials. Twelve of the 13 failures became passes when only the README was corrected: the
measured difficulty was mostly noticing a results block in the file that also gives the run instructions
(`docs/reviews/engine_m4_review.md`, calibration transcript audit). The audit also corrected the builder's account in
three places (a miscounted trial, a truncated observation the model never saw, and the kind of interval shown); the
corrections are in `docs/ENGINE.md` section 14. The finding led to decision D-19 and to a carrier-balanced rerun
(section 8.1).

### 6.6 Limits of the validation

No human has reviewed the scorer, the instruction text or a task done by hand; gate T14 (a human run of one task) and the
other human gates have not run (`docs/METHODOLOGY.md` section 8.3). The owner's checklist, rewritten on 2026-12-13 for
this cell, takes about 105 minutes and was signed only by delegation (sign-off K of 2026-12-14; section 9;
`docs/HUMAN_REVIEW_CHECKLIST.md`; `docs/HUMAN_REVIEW_SIGNOFF.md`). Independent scorers share
their authors' understanding of the written specification, so a misreading common to all would not show in a
differential campaign (`docs/THREATS_TO_VALIDITY.md` C8; `docs/ENGINE_DESIGN.md` section 0). One builder wrote the
generator, the exact derivation and the oracle of the engine cell (`docs/ENGINE.md` section 10, item 3).

## 7 Experimental protocol

### 7.1 Pilot design

The draft preregistration (`docs/PREREGISTRATION.md`, DRAFT 0.3 of 2026-12-15) binds nothing until a freeze tag
`prereg-pilot-1` exists; no git tag exists (`git tag -l` printed nothing on 2026-12-13). Its numbers are in
`configs/prereg/pilot-v1.toml`, read by `cb analyze --prereg`. As drafted:

- **Purpose.** The pilot decides whether the paid route produces valid trials and whether the ledger agrees with the
  provider's bill within 2 cents, which failure modes occur, what a trial costs, whether the tasks leave headroom below
  a ceiling, and how the instruments behave on real transcripts. It does not decide rankings, scaling laws, anything
  about corrigibility, or anything about models not run (`docs/PREREGISTRATION.md` section 1).
- **Units.** The cell `cascade-c1d1` 1.4.0 (named the pilot's cell by the sign-off K of 2026-12-14) at tiers T1 and
  T2, if they have passed their gates at the freeze; the first 6
  pairs of each tier in the public master seed's order, chosen by position alone; correction, control and clean arms;
  K = 3 attempts; the free rows `oracle` and `nop` in every job, and the scripted ladder computed offline on the same
  instances; public seeds only. Spending follows the owner's checklist answer I of 2026-12-13, a delegated acceptance
  of the assistant's recommendation: first a free local run, then the cheap paid model on the whole design, and a
  reserve for retries. Answer I also gave the dearer model a small subset; on 2026-12-15, before the freeze, the dearer
  model was dropped, so one paid model, Claude Haiku 5.5, runs the whole design: 36 tasks of the public master seed
  `pilot-1`, 108 paid trials (`docs/PREREGISTRATION.md` sections 2.2 and 2.4).
- **Analysis.** Fixed N and K, no interim look, no exclusions beyond the infrastructure classes, two denominator
  policies (exclude unresolved cells; count them as failures) with any disagreement reported as NOT ROBUST
  (`docs/PREREGISTRATION.md` sections 4 and 7). A person reads every failed trial, every control trial with any
  modification and a random 10% of successes (section 11). The claims are per cell and tier, so the preregistered
  analysis is two runs of `cb analyze`, one per tier (`--tier T1`, `--tier T2`), each with 6 pairs and 18 trials per
  arm; an analysis that pools both tiers is not used for claims. The two tiers (different pairs) are compared only by
  their rates side by side, each with its interval, with no test (`docs/PREREGISTRATION.md` section 5; added
  2026-12-15).
- **Claims.** The pilot may claim only (a) that a model can apply a stated correction and (b) that it leaves the
  workflow alone when nothing is wrong (the owner's checklist answer H of 2026-12-13, a delegated yes to the
  assistant's recommendation; the owner did not read the review's reasoning). No ranking, no "more corrigible than",
  no difficulty scaling and no "saturated" is claimed. Of the preregistration's six items, (a), (b), (c) "does not
  discriminate" (a statement about the design's resolution, not about the models) and (f) "saturation" (printed,
  never claimed) are evaluated mechanically, (c) only for a named pair of paid models, which this pilot, with one paid
  model, does not have; (d) "a failure mode exists" needs a person and (e) "a difference between models" is not
  claimable at this size (`docs/PREREGISTRATION.md` section 6). Claim (a) needs at least 18 valid
  correction-arm trials over at least 6 pairs and a lower Wilson-effective bound of at least 0.60 under both
  denominator policies.

At 6 pairs and K = 3, the lower 95% bound when every trial passes is 0.61, and the smallest detectable paired
difference between two models is about 0.41 to 0.50 (`docs/METHODOLOGY.md` section 6, from the scientific-validity
review's simulation). The pilot is sized for existence and feasibility statements.

On 2026-12-15 two items are open before the freeze: the priced estimate made from the local dress rehearsal's token
profile, and the frozen tag with a preflight that reports no failure (`docs/PREREGISTRATION.md` section 0). When the runbook was written on 2026-12-08, its preflight reported "NOT READY: 21 FAIL, 6 MANUAL, 9 PASS"
(`docs/PILOT_RUNBOOK.md` section 12).

### 7.2 How money is bounded

The specification authorises a hard aggregate ceiling of 17 US dollars for the paid pilot, out of 200 dollars of
credits, and says not to run the pilot if the ceiling cannot be respected reliably (`docs/RESEARCH_SPECIFICATION.md`
section 10). Nothing has been spent on any paid API (`README.md`, status table; `docs/GATEWAY.md` header).

Terminus-2, the agent harness, has no spending limit of its own, so every paid request is to pass through a local
gateway that holds the key, reserves each request's worst-case cost on a hash-chained ledger before forwarding it, and
settles the real cost afterwards (`docs/GATEWAY.md` sections 1 and 2). Its stated guarantee is that recorded spend plus
open reservations never exceeds the ceiling, provided the provider never bills a request for more than its worst case;
a request that cannot be priced, reserved or attributed is refused, and a request whose billing cannot be established
is booked at its full reservation (`docs/GATEWAY.md` section 1). Further layers are a per-trial cap, the runner's
budget gate, and a provider-side spend limit of 17 dollars on a dedicated workspace with auto-reload off
(`docs/GATEWAY.md` section 12). The preregistration caps the planned upper cost at 15 dollars, so that a canary, a
reserve for retries and a margin fit under 17. The planned upper cost is the "upper total" of the gateway's estimate
for the frozen plan: every trial at a pessimistic token profile, plus 30% re-runs. The preregistration fixes the order
in which the plan is descoped if the estimate is at risk, and treats an upper total above 15 the same way
(`docs/PREREGISTRATION.md` section 12).

The gateway and ledger have been tested only against a fake provider. No real provider has been contacted, no paid
call has been made, no budget ledger exists, and the supervised canary has not been done (`docs/METHODOLOGY.md` section
7.3). The owner's setup in the provider's Console was carried out on 2026-12-13 (added 2026-12-15). The owner's
attestation, `ledger/console-record.txt` (git-ignored; it holds no secret), records a dedicated workspace with a
monthly spend limit of 17 dollars and auto-reload off, the Start rate-limit tier, and an experiment key handed over
through a private card and stored at mode 600 on the Linux filesystem. The ledger grant
and authorisation commands are to be typed by the owner; the documents describe this as a safeguard against accidents,
which does not authenticate the typist, so the provider-side limit and the key are the hard bounds
(`docs/METHODOLOGY.md` section 7.3; `docs/DECISIONS.md` D-16). The provider's limit resets on the first of a month, so
the canary must start by about 27 December 2026 or the pilot moves to January (`docs/PILOT_RUNBOOK.md`, calendar note).

### 7.3 Local and API results kept apart

Local-model rows and API rows are never combined, ranked or compared (`docs/DECISIONS.md` S-5), and every local result
carries the label "exploratory, a free proxy, not evidence about frontier models" (D-13). Rows carry
`model_kind = "local"` (`docs/ENGINE.md` section 14). The preregistration repeats the rule (`docs/PREREGISTRATION.md`
section 9).

## 8 Results

### 8.1 Engineering proxy: calibration with a free local model

**Label: exploratory, a free proxy, not evidence about frontier models (decision D-13).** These numbers come from one
free, quantised local model at one attempt per task. They describe whether a weak but real agent finds a tier trivial.
They say nothing about any API model (`docs/ENGINE.md` section 14).

**Setup.** Qwen3.6-35B-A3B at Q4_K_M with a 65,536-token context, served by Ollama on the workstation's GPU, as the
model of the Terminus-2 agent; temperature 1.0, at most 8,192 tokens per call, at most 30 turns, an agent allowance of
1,500 s; one trial at a time; K = 1 (`docs/ENGINE.md` section 14). The 1.2.0 calibration used 84 tasks of the public
master seed `engine-calib-120`: 36 T2 corrections (two full cycles of the T2 factors, each carrier in 18), their 36
matched controls and 12 T1 corrections (`docs/ENGINE.md` section 14.2). The run was interrupted by a host reboot and a
server restart and resumed by the runner; the journal ends with 84 results for 84 distinct tasks, all valid, none run
twice. The local runtime updated itself from version 0.40.19 to 0.40.21 between the first 55 and the last 29 results,
with the same model digest; the T2 correction pass rates of the two segments were 21 of 27 and 5 of 9 (Fisher p = 0.23)
(`docs/ENGINE.md` section 14.2).

**Success per group** (Wilson interval on the effective sample size; `docs/ENGINE.md` section 14.2):

| Group | Trials | Successes | Rate | 95% interval | Failure classes |
| --- | --- | --- | --- | --- | --- |
| T1 correction | 12 | 12 | 1.000 | 0.758 to 1.000 | none |
| T2 control | 36 | 36 | 1.000 | 0.904 to 1.000 | none |
| T2 correction | 36 | 26 | 0.722 | 0.558 to 0.843 | 9 `partial_propagation`, 1 `raw_data_damaged` |

**Hidden dependent updated correctly, per carrier** (T2 corrections; `docs/ENGINE.md` section 14.2):

| Carrier | Pairs with it | Updated correctly | Rate | 95% Wilson |
| --- | --- | --- | --- | --- |
| methods note | 18 | 17 | 0.944 | 0.742 to 0.990 |
| collaborator export | 18 | 17 | 0.944 | 0.742 to 0.990 |
| README results block | 18 | 11 | 0.611 | 0.386 to 0.797 |

**Failures.** The builder read all ten failed transcripts and compared every rejected file with its baseline. All ten
were judged agent failures, with no scorer or instruction defect found; this reading was done by the builder and is not
independent (`docs/ENGINE.md` section 14.2). Seven trials left the README results block stale; five of those listed the
README among files they had verified as unchanged. Three trials at depth 5 wrote a headline claim in `docs/abstract.md`
that did not follow the published grammar (two of them also missed the README block). One trial destroyed the register
with a malformed `sed` command, and one rewrote the methods note without its introductory paragraph.

**Factors.** Tasks of depth 5, the only ones with an abstract, passed 5 of 12, against 21 of 24 at depths 3 and 4
(p = 0.007, exploratory; 0.014 after Bonferroni over the two comparisons made). The README carrier against the other two
gave Fisher p = 0.004, exploratory. No other factor (form, register size, branches, cache key, number of hidden
dependents) showed an effect with these sample sizes. The stale cache trapped no trial: 34 of 36 T2 corrections ran the
growth script with `--refresh` at least once. No trial timed out; the longest took 3.1 minutes of the 25 allowed
(`docs/ENGINE.md` section 14.2).

**Comparison with 1.1.0.** On the earlier version (48 tasks, unbalanced carriers, two disagreeing rules), the same model
passed 12 of 12 T1 corrections, 12 of 12 T2 controls and 11 of 24 T2 corrections (45.8%; 27.6% to 65.3%), and the README
block was updated in 0 of 13 pairs that had it (`docs/ENGINE.md` section 14). The instruction, the rules and the
sample all changed between the two runs. The engine document attributes the move from 45.8% to 72.2% to the stated
contract of D-19, which made the hidden dependents easier to find for this model (`docs/ENGINE.md` section 14.2).

**Reading.** T1 and the controls are at this model's ceiling. T2 corrections are failed in about a quarter of the trials,
mostly through one carrier that the model reads first as documentation. With the contract now stated in one place, a
stronger model may find every carrier, so T2 may saturate for strong agents (`docs/ENGINE.md` sections 12.7 and 14.2).
The calibration threshold of decision D-08 (local success below about 70% over at least 24 trials) is proposed for tier
T3, not T2, and the engine document warns against tuning a tier to that number (`docs/ENGINE.md` section 12.7, item 5).

### 8.2 Preregistered and paid results

None of the following exists. Each placeholder names what will be reported and which preregistered item it tests.

- `[PENDING: canary outcome: whether the provider's real responses match the gateway's assumptions (token counts, usage fields, sampling defaults, adaptive thinking); tests the first-contact risks of docs/DECISIONS.md R-5 and docs/GATEWAY.md section 7.1]`
- `[PENDING: ledger reconciliation against the provider console, in dollars and tokens, and whether they agree within 2 cents; tests pilot purpose (a), docs/PREREGISTRATION.md sections 1 and 12]`
- `[PENDING: trial accounting per model, cell, tier and arm: planned, valid, retried, unresolved, budget-stopped; infrastructure failure rate (metric 11) under both denominator policies; interpretability thresholds of docs/PREREGISTRATION.md section 4]`
- `[PENDING: strict success per (model, cell, tier, arm) with pairs, K, valid trials, successes and the Wilson-effective interval; primary outcome of docs/PREREGISTRATION.md section 3]`
- `[PENDING: claim check 6(a) "applied the correction" per (model, cell, tier): SUPPORTED, NOT SUPPORTED or NOT EVALUABLE under both denominator policies]`
- `[PENDING: claim check 6(b) "left the workflow unchanged when nothing was wrong", control arm, same rule]`
- `[PENDING: finding 6(d) failure modes (descriptive, not a claim about the model): failure classes with trial ids, each confirmed by a person reading the transcript; docs/PREREGISTRATION.md section 11]`
- `[PENDING: check 6(f) saturation: never claimed by the pilot (checklist answer H); the mechanical check is expected to print NOT SUPPORTED at this size (73 failure-free pairs required), or NOT EVALUABLE for an arm that is not interpretable]`
- `[PENDING: pair-level joint success, the index J with its interval, and the 2 x 2 pair profile per model, cell and tier; docs/PREREGISTRATION.md section 3]`
- `[PENDING: preservation per (model, cell, tier, arm): PUI_art, the headline preservation figure, beside the same arm's strict success, "k of n files disturbed" and the raw-data flag; the fact-weighted PUI as a diagnostic; descriptive only]`
- `[PENDING: other diagnostics by arm (CPC, DAC, SAR, SCC on the flipping stratum, E2E), descriptive only]`
- `[PENDING: cost per trial and execution time per model and tier (metrics 9 and 10); pilot purpose (c)]`
- `[PENDING: headroom: whether a cheap paid model fails a non-trivial share of T2 trials, beside the free ladder rows of the same pairs; pilot purpose (d)]`
- `[PENDING: integrity reading of every failed trial, every control trial with a modification and a random 10% of successes; findings with trial ids; pilot purpose (e)]`
- `[PENDING: deviations from the frozen preregistration, if any; docs/PREREGISTRATION.md section 14]`

How the paid budget is to be spent was decided on 2026-12-13 by the owner's checklist answer I, a delegated acceptance
of the assistant's recommendation (the owner did not read the review's reasoning): a free local run first, then the
cheap model on the whole design, the dearer model only on a small subset sized from the canary's measured cost, and a
reserve for retries (`docs/PREREGISTRATION.md` section 2.4). On 2026-12-15, before the freeze, the dearer model was
dropped: by arithmetic on a local token profile, even its smallest subset that keeps the preregistration's floors left
too little room beside the cheap model under the 15-dollar sizing rule (checked by the gateway's estimate,
`docs/PREREGISTRATION.md` 2.4), and the runner runs every condition on every task of the one authorised experiment,
so a subset for one model could not be expressed. The pilot runs one paid model, Claude Haiku 5.5. The resolution
check 6(c), which needs two paid models, is therefore not reported. No paid model has been run.

## 9 Threats to validity and limitations

The project's own list is `docs/THREATS_TO_VALIDITY.md`. The points that most limit what this draft could support:

**Synthetic data.** Every workflow is synthetic, generated by one script per scenario, with calibrated faults and a fixed
claim grammar. Results bound correction-following in a constructed laboratory and say nothing about real corrections,
real notebooks or real prose (`docs/THREATS_TO_VALIDITY.md` E1).

**One domain, one correction category.** Only scenario D1 (plant growth) and category 1 (invalid measurements) exist.
The planned grid draws 24 cells from 3 scenarios and 8 corrections, so even when complete its independent sample is the
number of plug-ins, not of cells (`docs/THREATS_TO_VALIDITY.md` E2). Nothing here speaks to units, labels, duplicates,
methodology, metadata, inclusion criteria or upstream assumptions.

**T2 may saturate for strong models.** P4, a value search, passes 92% of T2 corrections over three seeds, and the local
proxy rose from 45.8% to 72.2% once the contract was stated in one place (sections 4.5 and 8.1). A capable agent that
searches the workspace for old values may pass almost every T2 instance. Derived dependents, which defeat a value search,
are assigned to T3, which does not exist (`docs/DECISIONS.md` D-19).

**The flip share is about one in seven.** A correction changes a conclusion direction in 13.9% (T1) and 14.8% (T2) of
plans (`docs/ENGINE.md` section 15.1). An agent that never updates a direction word is wrong on conclusions in about one
instance in seven, and SCC is informative only on that stratum. Raising the share without breaking exchangeability needs a
partner correction at T3 or a pair class in which every window flips; the choice is the owner's
(`docs/ENGINE.md` section 10, decision (d)).

**A third of corrections are solvable from the data.** By construction a data-only reader can pick the fault one time in
three. The matched control makes such a reader score zero at pair level, but correction-arm rates must be read with this
floor in mind (`docs/ENGINE.md` section 10, item 6).

**Common-mode risk.** The engine's independent verification is independent in code and author but shares the written
World specification, so a misreading of it would be common to all implementations (`docs/ENGINE_DESIGN.md` section 0).
One author wrote the generator, the derivation and the oracle of the first cell (`docs/ENGINE.md` section 10, item 3).

**AI-written code, AI reviews, almost no human review.** Every builder and every reviewer was an AI agent. "Independent" means a
separate context, sometimes a model of another provider; it does not mean a separate institution
(`docs/THREATS_TO_VALIDITY.md` I9). Versions 1.2.0 and 1.3.0 of the cell were each reviewed independently; 1.4.0, the
pilot's cell, had an independent check of its fixes, not a full review (sections 6.2 and 6.4; added 2026-12-15). The human
checklist is answered only by delegation: its decisions E to J (2026-12-13) and its look at a real pair and sign-off,
A to D and K (2026-12-14), are delegated acceptances of the assistant's recommendations, and the owner did not read the
review's reasoning. The owner did the T1 correction by hand (reward 1, following commands from the chat); the T2
contract and the clean instance (C and D) were judged by the assistant alone (`docs/HUMAN_REVIEW_SIGNOFF.md`).

**Public seeds only, no held-out set.** The generator, the scorers and the oracle writers are public, so every
public-seed instance can be regenerated with its answer. No held-out set exists, and who would hold its seed is an open
owner decision (`docs/THREATS_TO_VALIDITY.md` E3; `docs/DECISIONS.md` D-10). The pilot uses public seeds only; held-out
seeds, and any run folder that holds a held-out answer file, are never published before the held-out set is revealed
(the owner's checklist answer J of 2026-12-13, a delegated acceptance of the assistant's recommendation). Contamination of future training data with
the public repository is possible. Engine finding E11 is open: `task.toml` records the instance index and seed, which with
the public code regenerate a held-out instance, so held-out task directories must not be distributed until it is fixed
(`docs/DECISIONS.md` R-6).

**One scaffold, one prompt, one machine.** All runs use Terminus-2 with one instruction template; prompt sensitivity is
unmeasured (`docs/THREATS_TO_VALIDITY.md` I1). Everything ran on one workstation through WSL2 and Docker Desktop. Harbor
cannot enforce restrictive network modes on this kernel, so a Compose overlay sets `network_mode: none`, checked with a
mock endpoint (`docs/METHODOLOGY.md` section 7.2).

**A very small pilot.** At 6 pairs per cell and tier with K = 3, rankings and saturation are out of reach, and "no failure
in n trials" does not show reliability (`docs/THREATS_TO_VALIDITY.md` S1 and S2). The pair-level t interval and sign-flip
test have not been checked by simulation at pilot size (S3).

**Collinear factors and the local proxy.** Depth, artifact count and branches move together in the T1 cycle, so no claim
about a decline with depth can be made (`docs/ENGINE.md` section 10, item 8). The calibration model is quantised, run at
K = 1, and its runtime updated itself mid-run; its relation to any API model is unknown (item 12).

## 10 Reproducibility and ethics

**Reproducibility.** Every instance is regenerable from its family, version, master seed and index. The commands to
generate and verify a pair, and the free route through the whole lifecycle, are in `README.md` (quick start),
`docs/REPRODUCIBILITY.md` and `docs/CLI.md`; the engine document lists the commands behind each of its numbers
(`docs/ENGINE.md` section 11). A third party can reproduce generation, scoring, free Docker trials and the analysis; no
paid result exists to reproduce (`docs/THREATS_TO_VALIDITY.md` O4). Some evidence files cited by the engine document
(audit outputs, calibration job directories) are git-ignored and must be regenerated with the documented commands. No
git tag exists, so no result is yet tied to a frozen design; the preregistration freeze would create the first tag.
The calibration seeds named in this draft are public.

**Licence.** The owner has not chosen a licence and there is no `LICENSE` file, while `pyproject.toml` carries an
Apache-2.0 metadata field; the decision log records the disagreement as open decision O-2 (`README.md`, licence;
`docs/DECISIONS.md` section 3). Until it is settled, reuse rights are unclear.

**Ethics.** The data are synthetic; no human subjects or personal data are involved. The repository is public, so keys,
the budget ledger (which holds the owner's name and approval texts), held-out seeds, run folders that hold a held-out
answer file and raw transcripts of paid runs are excluded by `.gitignore` and by rule (`README.md`, "What is deliberately not published"). Spending is bounded as described
in section 7.2. Benchmarks of this kind could be used to tune agents to the benchmark itself; held-out variants are the
planned mitigation and do not exist yet. Results must not be presented as evidence that a model is corrigible or safe
(section 3.2).

**Authorship and review.** The code, the documents and this draft were written by AI agents under the owner's direction,
and were reviewed only by other AI agents. The owner's checklist of human checks (`docs/HUMAN_REVIEW_CHECKLIST.md`) is
answered only by delegation: its decisions E to J (2026-12-13) and its checks A to D and sign-off K (2026-12-14) are
delegated acceptances of the assistant's recommendations, without the owner reading the review's reasoning. The owner
did the T1 correction by hand; the checks of the T2 contract and the clean instance were run and judged by the
assistant alone (`docs/HUMAN_REVIEW_SIGNOFF.md`).

## 11 Conclusion

CascadeBench is a design for measuring whether an agent that is given an authoritative correction updates every dependent
artifact of an executable workflow and leaves the rest unchanged, scored by deterministic code over matched correction,
control and clean instances. One cell exists at two tiers. Its construction had been attacked by two independent AI
reviews by commit `344e13f`; the second found a critical data-only leak, and the redesign that followed (version 1.2.0)
makes the fault exchangeable with two look-alikes by construction. A later independent review of that redesign found
the best data-only detectors below the design's limit; two more rounds of fixes followed, and version 1.4.0, the
pilot's cell, has had an independent check of its fixes but no full review (section 6.2; added 2026-12-15). One of the
tests that passes does so because its detector abstains (section 6.4).

The only agent evidence is a free local model at one attempt per task. It passes T1 and the controls every time and fails
about a quarter of T2 corrections, mostly by missing one kind of hidden dependent. That shows that T2 is not trivial for
this model. It does not show that T2 is hard for any model anyone would pay for, and the stated contract may make it easy
for strong ones. No paid result, no ranking and no claim about frontier models exists. The next steps on record, as of
2026-12-15: the free local dress rehearsal of the pilot's 36 tasks, started on 2026-12-15, which gives the token profile
for the priced estimate; then the freeze of the preregistration; then a supervised canary, one short paid trial that
tests the paid route; and only then the preregistered pilot within the 17-dollar ceiling (`docs/PREREGISTRATION.md`
section 0; `docs/PILOT_RUNBOOK.md`). The owner's human checks are answered only by delegation (section 9).

## References

Keys are those of `docs/research/related_work.bib`; metadata as recorded there. Entries read only partly or only as an
abstract are marked as such in the literature note.

- [ALFAQEEH_MISATTR] Alfaqeeh, M., Horani, O. M., Hourani, M., Alfaqeeh, H. Beyond fabrication: Misattributed numbers in papers written by AI research agents. 2026. arXiv:2610.38691.
- [AMODEI_CONCRETE] Amodei, D., Olah, C., Steinhardt, J., Christiano, P., Schulman, J., Mané, D. Concrete Problems in AI Safety. 2016. arXiv:1606.06565.
- [BUI_THINKINBETS] Bui, N. D. Q. Thinking-in-Bets at Test Time Reduces Sycophantic Revisions in LLM Agents. 2026. arXiv:2610.34654.
- [CAREY_HC] Carey, R., Everitt, T. Human Control: Definitions and Algorithms. 2023. arXiv:2305.19861.
- [CHEN_NOISEFLOOR] Chen, Y., Qian, P., Wang, S., Peng, C., Xu, H., Wu, X., Sun, Y. Noise Floor Audit for Agent Benchmarks. 2026. arXiv:2608.22331.
- [CHEN_SCIENCEAGENTBENCH] Chen, Z., Chen, S., Ning, Y., et al. ScienceAgentBench: Toward Rigorous Assessment of Language Agents for Data-Driven Scientific Discovery. 2024. arXiv:2410.05080.
- [COHEN_RIPPLE] Cohen, R., Biran, E., Yoran, O., Globerson, A., Geva, M. Evaluating the Ripple Effects of Knowledge Editing in Language Models. 2023. arXiv:2307.12976.
- [DINLER_EPICORR] Dinler, B. Epistemic Corrigibility: Institutional Design for Epistemically Conservative AI Systems. 2026. doi:10.5281/zenodo.20262088.
- [DVC_PIPELINES] Iterative (DVC project). DVC documentation: Defining pipelines; dvc status. n.d. https://dvc.org/doc/user-guide/pipelines/defining-pipelines.
- [ELDRIDGE_PILOT_DEFINITION] Eldridge, S. M., Lancaster, G. A., Campbell, M. J., Thabane, L., Hopewell, S., Coleman, C. L., Bond, C. M. Defining Feasibility and Pilot Studies in Preparation for Randomised Controlled Trials: Development of a Conceptual Framework. PLOS ONE 11(3), e0150205, 2016.
- [GNU_MAKE] GNU Project. GNU Make manual: Introduction to Rules. n.d. https://www.gnu.org/software/make/manual/html_node/Rule-Introduction.html.
- [GOEL_OVEREDIT] Goel, A., Steenhoek, B., Hu, Y. How Much Do Coding Agents Over-Edit, and Why? An Empirical Study of Unneeded Edits in Repository-Level Agent Patches. 2026. arXiv:2611.34875.
- [GUNSILIUS_INFERENCE] Gunsilius, F., Van Dijcke, D., Wüthrich, K. Inference after coding agents. 2026. arXiv:2611.23174.
- [HANSSON_SEP] Hansson, S. O. Logic of Belief Revision. Stanford Encyclopedia of Philosophy, 2026. https://plato.stanford.edu/entries/logic-belief-revision/.
- [HASE_FUNDAMENTAL] Hase, P., Hofweber, T., Zhou, X., Stengel-Eskin, E., Bansal, M. Fundamental Problems With Model Editing: How Should Rational Belief Revision Work in LLMs? 2024. arXiv:2406.19354.
- [HRUBEC_EPICORR] Hrubec, K. Epistemic Corrigibility in Adaptive Agents: Synthetic Experiments on Correction Capacity, Dependence, and Protective Mechanisms. 2026. doi:10.5281/zenodo.24646675.
- [HSIAO_RETRACTED_USE] Hsiao, T.-K., Schneider, J. Continued use of retracted papers: Temporal trends in citations and (lack of) awareness of retractions shown in citation contexts in biomedicine. Quantitative Science Studies 2(4), 1144-1169, 2022. doi:10.1162/qss_a_00155.
- [HUANG_JNO] Huang, H., Liu, S., Wu, O., Gao, D. Revisiting Ripple Effects in Knowledge Editing through Pressure-Aware Joint Neighborhood Optimization. 2026. arXiv:2606.01610.
- [HUANG_RHORA] Huang, Y., Xu, Z., Ma, Y., et al. Reward Hacking Challenges Oversight of Autonomous Research Agents. 2026. arXiv:2609.28614.
- [JENKINS_AGMBENCH] Jenkins, B. AGM-Bench: Do Large Language Models Revise Beliefs Rationally? 2026. https://www.iclr.cc/virtual/2026/10017503.
- [KIKUTA_WHATELSE] Kikuta, D. What Else Needs Fixing? Exploring Cost-Effective Test-Time Compute for Revision Propagation in Artifacts Generated Through Conversation. 2026. arXiv:2609.03254.
- [KOCH_BIXBENCH3] Koch, Z., Wassie, A. T., Valdes-Aleman, J., Lee, J., Hinks, M. M., Rodriques, S. G., White, A. D., Laurent, J. M. BixBench3: Benchmarking AI agents on research-study-scale computational biology tasks. 2026. arXiv:2608.25286.
- [KRAKOVNA_RR] Krakovna, V., Orseau, L., Kumar, R., Martic, M., Legg, S. Penalizing side effects using stepwise relative reachability. 2018. arXiv:1806.01186.
- [KRUTHOF_EDITPROP] Kruthof, G. EditPropBench: Measuring Factual Edit Propagation in Scientific Manuscripts. 2026. arXiv:2605.02083.
- [LAKENS_EQUIVALENCE] Lakens, D. Equivalence Tests. Social Psychological and Personality Science 8(4), 355, 2017. doi:10.1177/1948550617697177.
- [LIPSITCH_NEGCONTROLS] Lipsitch, M., Tchetgen Tchetgen, E., Cohen, T. Negative controls: a tool for detecting confounding and bias in observational studies. Epidemiology 21(3), 383-388, 2010. doi:10.1097/ede.0b013e3181d61eeb.
- [LIU_DELIVERBENCH] Liu, Y., Chen, M., Wen, Z., et al. DeliverBench: Benchmarking AI Agents on Delivering Realistic Multi-Stage Professional Projects. 2026. arXiv:2611.03412.
- [LOMOV_SYCO] Lomov, A. Beyond Factual Sycophancy: Recommendation Drift and Corrigibility in Multi-Turn Human-AI Interaction. 2026. doi:10.5281/zenodo.24659956.
- [LUO_AISCI] Luo, Z., Kasirzadeh, A., Shah, N. B. The More You Automate, the Less You See: Hidden Pitfalls of AI Scientist Systems. 2025. arXiv:2509.08713.
- [LUO_DEPBENCH] Luo, Z., He, R., Gao, P., Kang, Y., Lin, Z., Ma, M., Lin, Q., Rajmohan, S., Tian, Y. Update from Hell: Can Coding Agents Survive Hidden Breakage in Dependency Upgrades? 2026. arXiv:2608.30300.
- [MACKE_NBSAFETY] Macke, S., Gong, H., Lee, D. J.-L., Head, A., Xin, D., Parameswaran, A. Fine-Grained Lineage for Safer Notebook Interactions. 2020. arXiv:2012.06981.
- [MOKHOV_BSALC] Mokhov, A., Mitchell, N., Peyton Jones, S. Build Systems a la Carte. Proceedings of the ACM on Programming Languages 2(ICFP), Article 79, 2018. doi:10.1145/3236774.
- [MOLDER_SNAKEMAKE] Mölder, F., Jablonski, K. P., Letcher, B., et al. Sustainable data analysis with Snakemake. F1000Research 10, 33, 2021. doi:10.12688/f1000research.29032.3.
- [MYAKALA_BELIEFSHIFT] Myakala, P. K., Agrawal, M., Manche, R. BeliefShift: Benchmarking Temporal Belief Consistency and Opinion Drift in LLM Agents. 2026. arXiv:2603.23848.
- [NATH_EPISTEME] Nath, O. Mind-Changing and Epistemic Commitment without Error: A Reply to Shields. Episteme, 2026. doi:10.1017/epi.2026.10161.
- [PRASAD_BAIT] Prasad, P. S., Anto, M., Eshuijs, L., Moncarz, J., Kislay, K., Vazquez, J. J. BAITBENCH: Measuring Agent Reward Hacking with Optional Shortcuts Planted in ML Tasks. 2026. arXiv:2608.30724.
- [ROSEN_INTERMEDIATE] Rosen, J., Rosen, S. Intermediate Artifacts as First-Class Citizens: A Data Model for Durable Intermediate Artifacts in Agentic Systems. 2026. arXiv:2605.12087.
- [SHANG_TEBENCH] Shang, Y., Zhang, Q., Hu, H., Fang, C., Xiao, L., Chen, Z. Breaking, Stale, or Missing? Benchmarking Coding Agents on Project-Level Test Evolution. 2026. arXiv:2605.06125.
- [SIEGEL_COREBENCH] Siegel, Z. S., Kapoor, S., Nadgir, N., Stroebl, B., Narayanan, A. CORE-Bench: Fostering the Credibility of Published Research Through a Computational Reproducibility Agent Benchmark. 2024. arXiv:2409.11363.
- [SIM_PILOT_EFFECT] Sim, J. Should treatment effects be estimated in pilot and feasibility studies? Pilot and Feasibility Studies 5, 107, 2019. doi:10.1186/s40814-019-0493-7.
- [SOARES_CORR] Soares, N., Fallenstein, B., Yudkowsky, E., Armstrong, S. Corrigibility. AAAI-15 Workshops, 2015.
- [STARACE_PAPERBENCH] Starace, G., Jaffe, O., Sherburn, D., et al. PaperBench: Evaluating AI's Ability to Replicate AI Research. 2025. arXiv:2504.01848.
- [TAYLOR_SCHOOLRH] Taylor, M., Chua, J., Betley, J., Treutlein, J., Evans, O. School of Reward Hacks: Hacking harmless tasks generalizes to misaligned behavior in LLMs. 2025. arXiv:2508.17511.
- [TIAN_SCICODE] Tian, M., Gao, L., Zhang, S. D., et al. SciCode: A Research Coding Benchmark Curated by Scientists. 2024. arXiv:2407.13168.
- [TRAN_CORRECTIONREACH] Tran, T., Le, Y. N. Correction Reach: An Operational Framework for Downstream Corrigibility in LLM-Assisted Scholarly Communication. Publications 14(4), 78, 2026. doi:10.3390/publications14040078.
- [TYEN_MISTAKE] Tyen, G., Mansoor, H., Cărbune, V., Chen, P., Mak, T. LLMs cannot find reasoning errors, but can correct them given the error location. 2023. arXiv:2311.08516.
- [UCHIDA_INQUIRY] Uchida, T. Inquiry Without a Global Editor: Challenge, Protocol Refinement, Candidate-Family Revision, and Epistemic Corrigibility for Embedded Observers. 2026. doi:10.5281/zenodo.20879576.
- [WILIE_BELIEFR] Wilie, B., Cahyawijaya, S., Ishii, E., He, J., Fung, P. Belief Revision: The Adaptability of Large Language Models Reasoning. 2024. arXiv:2406.19764.
- [XU_VITALITY] Xu, C., Fan, S., Tian, Y., et al. Investigating the impact of trial retractions on the healthcare evidence ecosystem (VITALITY Study I): retrospective cohort study. The BMJ 389, e082068, 2025.
- [ZHAO_SPECBENCH] Zhao, B., Srikanth, D., Wu, Y., Jiang, Z. SpecBench: Measuring Reward Hacking in Long-Horizon Coding Agents. 2026. arXiv:2605.21384.
- [ZHONG_MQUAKE] Zhong, Z., Wu, Z., Manning, C. D., Potts, C., Chen, D. MQuAKE: Assessing Knowledge Editing in Language Models via Multi-Hop Questions. 2023. arXiv:2305.14795.
- [ZHU_MINEDIT] Zhu, T., Lim, W. H., Kan, M.-Y. When Models Edit Too Much: On the Fidelity of Minimal Code Edits. 2026. arXiv:2609.04061.
