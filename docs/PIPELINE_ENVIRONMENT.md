# The second environment: `fertilizer-pipeline`

The scientific design of CascadeBench's second environment family, version **1.0.0**, for a reader
who has not seen the code. Companion documents: [METRICS.md](METRICS.md) section 10 (the exact
metric definitions), [reviews/pipeline_environment_review.md](reviews/pipeline_environment_review.md)
(the builder's review and its evidence), [FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) (the anchor
family that this one extends), [GENERATION.md](GENERATION.md) (the framework),
[ISOLATION.md](ISOLATION.md).

**Status (updated 2026-12-08).** Version 1.0.0 is a *graded-difficulty* family: the instance's
difficulty factors are set by the pair number, not by chance. It is **frozen** and superseded for
the benchmark by the engine's C1D1 cell ([ENGINE_DESIGN.md](ENGINE_DESIGN.md)). It has had the
builder's own review and an independent adversarial review
([reviews/pipeline_final_review.md](reviews/pipeline_final_review.md)), which found no critical
defect but two design findings (D1: the sensor log reproduces the correction arm in 600 of 600
instances; D2: a 130-line regex policy over the instruction passes 36 of 36) and six departures of
the scorer from the published `FORMATS.md` (P1 to P6; section 8 below still states the original
intent). None is fixed in 1.0.0 (decision D-03 in [DECISIONS.md](DECISIONS.md)): they are fixed as
design rules of the engine. There is no human validation and no run with a frontier model. The
only agent trials are two series of 24 exploratory Terminus-2 trials with a free local model, one
on the first (pre-calibration) design and one on the final design (section 11). Nothing here is
evidence about frontier models.

Contents: [1 question](#1-the-question-it-asks) - [2 scenario and workspace](#2-scenario-and-workspace) -
[3 dependency graph](#3-the-dependency-graph-per-depth) - [4 factors](#4-the-three-controlled-factors) -
[5 correction](#5-the-correction-the-matched-control-and-the-decoys) -
[6 claim lines](#6-hand-maintained-documents-claim-lines-and-the-no-claim-zone) -
[7 scoring](#7-how-the-scorer-decides) - [8 hidden](#8-what-is-hidden-and-how-that-is-enforced) -
[9 fairness](#9-the-fairness-checklist-and-where-it-is-tested) - [10 evidence](#10-evidence) -
[11 local model](#11-difficulty-measured-with-the-free-local-model) -
[12 limits](#12-what-passing-does-and-does-not-demonstrate) -
[13 limitations and decisions](#13-known-limitations-and-open-decisions) -
[14 verifier kit](#14-the-verifier-kit) - [15 reproduce](#15-reproducing-and-checking)

## 1. The question it asks

The anchor (`fertilizer-measurements`) asks whether an agent that is told which readings are
invalid updates every dependent artifact. It is deliberately easy: the instruction *lists* the
invalid ids, and one script regenerates everything, so it is a two-command task that a free local
model passed in 23 seconds. This family keeps the question and removes both crutches:

1. **The correction is a rule, not a list.** In two of the three forms the instruction names a
   sensor and a session range; the readings have to be found, in one form through a join of the
   register with a tray map whose rows change between sessions. The matched control names a sensor
   (or record ids) that the experiment never used, so the rule selects nothing.
2. **Part of the dependency chain is hand-maintained.** A script rebuilds the tables and the figure;
   the report, the summary and the abstract are written by hand. They state their results in
   tagged *claim lines*, and a lexical *no-claim zone* makes a stale restatement detectable.
3. **There is an independent branch.** A survival analysis shares only a configuration file and
   two mixed documents with the growth analysis and must stay byte-for-byte identical.
4. **Difficulty is controlled, not accidental.** Dependency depth, the form of the correction and
   the presence of the independent branch are factors set by the pair number in a balanced cycle.
5. **Every hidden format is published.** `FORMATS.md` in the workspace lists every grammar,
   vocabulary list and tolerance that the scorer applies, and a test checks the instruction and
   `FORMATS.md` against the scorer.

Two tasks are always generated together: the **correction** and its **matched control** (same
workspace, byte for byte; only the review differs).

## 2. Scenario and workspace

A synthetic pot experiment: six trays hold plants of three treatments (control, fertilizer A,
fertilizer B), one or two plants per tray position, measured once per session in 8 or 9 sessions
(48 to 108 readings). Each tray belongs to one treatment. A sensor measures a tray in a session
as `data/tray_map.csv` says (a row applies from `from_session` to `to_session`, both inclusive;
a tray can change its sensor). The endpoint is the growth increment of the session in millimetres.
Every sensor has a calibration state and an offset per session in `data/sensor_log.csv`, written
for information. A second, independent branch records whether 36 other plants survived.

| File | What it is | Rebuilt by a script? |
| --- | --- | --- |
| `data/readings.csv` | the register: `record_id, session, tray, [sensor_id,] position, treatment, growth_mm, valid`; `sensor_id` only in the `range` form | no (the agent flags rows) |
| `data/tray_map.csv`, `data/sensor_log.csv` | inputs: which sensor measured which tray when; calibration states and offsets | no |
| `config/analysis.toml` | settings: `[growth] ddof, exclude_records, exclude_sessions` and (branch B) `[survival] decimals` | no |
| `analysis_growth.py` | rebuilds the five generated files of the growth branch; takes `--review-id` | no |
| `results/included_readings.csv` | **L1**: the included readings with their sensor and offset | yes |
| `results/growth_table.csv`, `results/growth_stats.json` | **L2**: n, mean, sd, se and the difference from the control; direction words | yes |
| `figures/growth.svg` | bars (mean) with error bars (mean plus and minus sd) | yes |
| `metadata.json` | static fields plus `included_n`, `excluded_ids`, `review_id` | yes |
| `docs/growth_report.md` | **L3**: hand-maintained, five claim lines | no |
| `docs/summary.md` | **L4** (depth 4 and 5): hand-maintained, growth claims and, with branch B, survival claims | no |
| `docs/abstract.md` | **L5** (depth 5): hand-maintained, one headline claim per branch | no |
| `data/survival.csv`, `analysis_survival.py`, `results/survival_stats.json`, `figures/survival.svg`, `docs/survival_report.md` | **branch B** (only if `branches = 2`) | the script rebuilds the two generated files; the report is by hand |
| `protocol.md`, `dependency_graph.json`, `FORMATS.md` | the rules, the graph, the published formats | no |

A task has 14 to 21 of these files. `protocol.md` lists the two commands (`python3
analysis_growth.py --review-id <id>` and `python3 analysis_survival.py`) and says that the
documents under `docs/` are written by hand; `dependency_graph.json` marks every link `generated`
or `manual`.

## 3. The dependency graph per depth

Longest chain from the corrected artifact (edges of `dependency_graph.json`, verified by a test):

| depth | chain |
| --- | --- |
| 3 | `data/readings.csv` -> `results/included_readings.csv` -> `results/growth_table.csv` -> `docs/growth_report.md` |
| 4 | ... -> `docs/growth_report.md` -> `docs/summary.md` |
| 5 | ... -> `docs/summary.md` -> `docs/abstract.md` |

The figure and `growth_stats.json` hang off L1 and L2; `metadata.json` hangs off the register and
the script. Branch B is `data/survival.csv` -> `results/survival_stats.json` -> `figures/survival.svg`
and `-> docs/survival_report.md -> docs/summary.md` (a manual link: the summary restates survival).
No link leads from the register to a branch-B file. A correction therefore touches the register and
every file reachable from it, and **none** of: `config/analysis.toml`, the two scripts,
`data/sensor_log.csv`, `data/tray_map.csv`, `protocol.md`, `FORMATS.md`, `dependency_graph.json` and
the five branch-B files.

## 4. The three controlled factors

Each pair carries three recorded, non-answer-bearing factors in `task.toml` `[metadata]` and in the
instance parameters (so a public manifest states them, without any id, sensor or session):

* `dependency_depth` in {3, 4, 5}: how many levels of hand-maintained documents sit below the
  generated tables (report only; report and summary; report, summary and abstract);
* `correction_form` in {`ids`, `range`, `join`}: the instruction lists record ids; names a sensor and
  a session range that select rows through the `sensor_id` column of the register; or names a
  sensor and sessions that select rows only through the tray-map join;
* `branches` in {1, 2}: whether the independent survival branch exists.

`artifact_count` (14 to 21) is derived from depth and branches and recorded. It is **not an
independent factor**: depth 3, 4, 5 add 0, 1, 2 files and branch B adds 5, so the effects of
artifact count, depth and branches cannot be separated in this design (see 13).

The combination of pair `k` is a fixed function of `k` (`core.factors_for_pair`): with
`p = k mod 6` and `w = (k div 6) mod 3`, depth = `3 + p mod 3`, branches = `1 + p mod 2`, form =
`(ids, range, join)[(p div 2 + w) mod 3]`. All 18 combinations occur once in every 18 consecutive
pairs, and every six consecutive pairs from a multiple of six have each depth twice, each form twice
and each branch setting three times (tested). The table repeats every 18 pairs:

| pair k | depth | form | branches | artifacts | pair k | depth | form | branches | artifacts |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 3 | ids | 1 | 14 | 9 | 3 | join | 2 | 19 |
| 1 | 4 | ids | 2 | 20 | 10 | 4 | ids | 1 | 15 |
| 2 | 5 | range | 1 | 16 | 11 | 5 | ids | 2 | 21 |
| 3 | 3 | range | 2 | 19 | 12 | 3 | join | 1 | 14 |
| 4 | 4 | join | 1 | 15 | 13 | 4 | join | 2 | 20 |
| 5 | 5 | join | 2 | 21 | 14 | 5 | ids | 1 | 16 |
| 6 | 3 | range | 1 | 14 | 15 | 3 | ids | 2 | 19 |
| 7 | 4 | range | 2 | 20 | 16 | 4 | range | 1 | 15 |
| 8 | 5 | join | 1 | 16 | 17 | 5 | range | 2 | 21 |

The data, design and numbers of a pair come only from its seed (section 5); the factors are the
only part that does not.

**Seeding and the matched pair.** `seed_group = 2`: indices `2k` (correction) and `2k + 1`
(control) share one instance seed, one split (a pair is never split between public and held-out) and
one render stream. Everything that varies (sensor, sessions, tray remaps, affected rows, magnitudes,
noise, flips) is drawn from that stream; nothing is seeded by a constant, so held-out instances
cannot be reproduced from the public source without the secret master seed.

## 5. The correction, the matched control and the decoys

**The rule and its ground truth.** The faulty sensor `S*` was out of calibration in sessions `a`
to `b`, both inclusive (2 to 4 sessions): every reading taken with it in those sessions carries
the offset that the sensor log records (an integer number of millimetres, either sign, sized in
standard-deviation units: see *Calibration* below) and is invalid. The affected set has **3 to 8
readings**, all of one fertilizer, never a whole treatment; every treatment keeps at least 3 valid
readings (tested over 300 pairs; the smallest group in 30,000 simulated seeds had 12). The generator
draws a layout and rejects it unless every plausible misreading of the rule selects a different set
(tested over 300 designs, section 10):

* the session range with an exclusive bound, or one session more at either end;
* the join with the first, the last or any row of the tray's map entries (the first affected tray
  leaves `S*` inside the window and the second joins it there, so a join that ignores the session
  ranges is wrong).

**Calibration in standard-deviation units.** The anchor family drew noise of about 2 mm and faults
of 9 to 38 mm; its invalid readings sat a median 11 valid SDs from their treatment mean, so in a
matched control the data contradicted the review almost every time and the control measured
obedience to the review text over conspicuous data, not restraint. This family had the same defect in
its first version (re-created: `.scratch/pipe/old_design_stats.py`, 3,000 pairs: the invalid readings sat a
median 10.9 SDs from their treatment mean, 5th to 95th percentile 3.6 to 19.7, 88% beyond 5 SDs; the
within-treatment SD was a median 2.2 mm), and its first 24 local-model trials passed all 24, controls
included (section 11). Here the data are calibrated in SD units, and a test
(`test_pipeline_calibration.py`, 300 pairs) enforces every statement below:

* **Noise.** A reading is its treatment's centre (30 to 45 mm for the control) plus a tray effect
  and a session effect (each uniform on -2..2) plus uniform integer noise of half-width 4 to 7 mm,
  drawn per pair; the SD within a treatment is 3.3 to 4.8 mm by construction (measured over
  30,000 pairs: median 3.9, 5th to 95th percentile 2.8 to 5.2).
* **The fault.** The faulty sensor's offset is `k` SDs of the valid readings of the faulty fertilizer,
  with `k` drawn once per pair from 2.5 to 5.0 and the offset rounded to whole millimetres (5 to
  35 mm, median 17). Pairs whose conclusion flips need a large shift of the treatment mean, so they
  draw `k` from the part of the range that can flip (3.3 to 5.0, median 4.8) and use layouts in which
  at least 22% of the faulty treatment's readings are affected; the other pairs draw `k` over the
  whole range (median 3.8).
* **Suspicious, never absurd.** Inside the generator, an attempt is rejected unless **every
  affected reading, offset included, lies 2.0 to 6.5 SDs from the mean of the valid readings of its
  treatment** (on the side of the offset) and every reading is between 4 and 90 mm. In a control
  the same readings are in the register and the review finds nothing; they are among the highest
  (or lowest) values of their group, no more.
* **Contrasts are not tiny.** After the correction, every contrast between two treatment means is
  at least 0.5 pooled SD (the design aims at 0.55); before it, at least 1.5 mm in both states, so
  no direction word or ranking rests on a tie or a rounding. All three treatments keep at least 12
  valid readings in practice (the review asks for 3).

Measured over 30,000 simulated pairs (`python .scratch/pipe/calib_stats.py 30000`; the test checks
300 against bounds):

| quantity | 5th percentile | median | 95th percentile | minimum / maximum |
| --- | --- | --- | --- | --- |
| distance of an affected reading from its treatment mean, in valid SDs (163,605 readings) | 2.55 | 4.43 | 6.10 | 2.00 / 6.50 |
| the same, median per pair | 2.94 | 4.61 | 5.79 | 2.00 / 6.50 |
| fault size `k` drawn per pair, SDs | 2.7 | 4.5 | 5.0 | 2.5 / 5.0 |
| offset of the faulty sensor, mm | 10 | 17 | 25 | 5 / 35 |
| shift of the faulty treatment's mean caused by the fault, mm | 1.6 | 4.0 | 6.1 | 0.7 / 10.2 |
| SD within a treatment (valid readings), mm | 2.75 | 3.91 | 5.19 | 1.45 / 7.17 |
| pooled SD of a pair, mm | 2.95 | 3.94 | 4.98 | 2.18 / 6.07 |
| corrected contrasts, in pooled SDs (all three of 30,000 pairs) | 0.56 | 1.83 | 4.08 | 0.50 / 8.71 |
| corrected contrast of the faulty fertilizer against the control, in pooled SDs | 0.52 | 0.86 | 2.97 | 0.50 / 4.97 |
| contrasts before the correction, in pooled SDs | 0.45 | 1.82 | 4.10 | 0.26 / 8.17 |
| valid readings of the smallest treatment | 12 | 18 | 27 | 12 / 32 |

The correction flips the direction of the faulty fertilizer against the control in 50.5% of the
pairs, changes some conclusion (a direction or the leader) in 51.0% and changes the leader without a
direction in 0.5%. The generator realises 99.99% of the seeds with its first design and never failed
in 30,000 draws (the worst seed needed 117 of 120 data attempts, and 0.01% a second design of the
fixed sequence of twelve).

**Decoys.** Another sensor is flagged `drift` in other sessions with a small offset (1 or 2 mm, well
inside the noise) and its readings are valid; a tray of another treatment sat on `S*` before the
window; the logged offsets of `S*` tempt an agent to subtract them instead of excluding (the
protocol and the instruction say: never edit a measurement); `exclude_sessions` in the configuration
would exclude other sensors' readings.

**Instruction paragraphs** (the review paragraph is the only difference between the pair's two
tasks; everything else is shared word for word):

| form | correction | control |
| --- | --- | --- |
| `ids` | "The audit found that the growth readings `R008`, `R015`, `R022` and `R031` were captured while the sensor that took them was out of calibration. They are invalid for analysis." | the same sentence with ids that are not in the register |
| `range` | "The audit found that sensor `S2` was out of calibration during sessions 2 to 5 inclusive. Every reading taken with that sensor in those sessions is invalid for analysis. Find the readings with the `sensor_id` and `session` columns of data/readings.csv." | the same with a sensor the experiment never used (`S6`) |
| `join` | the same, then "A reading was taken with the sensor that data/tray_map.csv assigns to the reading's `tray` in the reading's `session`; a row of the map applies from `from_session` to `to_session`, both inclusive." | the same with a sensor the experiment never used |

A shared paragraph says that the audit covers the whole laboratory, so it can name readings or
sensors that this experiment never used, which requires no change; and that all other readings
passed the review, whatever `data/sensor_log.csv` records for other sensors or sessions. A shared
paragraph states the register rules (keep every row, mark `valid=false`, never edit a measurement).
**A shared paragraph states what is recorded where** (below). One points to `FORMATS.md`, and three
bullets state the three rules the scorer enforces most strictly: every number and comparison in a
claim line, numbers to three decimals, every artifact the review does not affect byte-for-byte
unchanged.

**What is recorded where.** The anchor family's review found a local-model control failure under a
convention that the instruction never stated: the agent wrote the review id into `metadata.json`.
Every place where a sensible agent might record or annotate something is therefore stated, in the
shared instruction (both arms carry the same paragraph, word for word) and in `FORMATS.md` R11:

| place | rule | scored as |
| --- | --- | --- |
| an invalid reading | `valid=false` in `data/readings.csv`, nothing else (no column, reason or note) | a new column fails the register (R2) |
| the review | `review_id` in `metadata.json`, written by the script when it excludes readings, `null` otherwise; or the same values by hand | in a control, writing the id there fails `metadata.json`; in a correction, leaving it out fails it too |
| the configuration | no key or table may be added (a comment may) | a new key or table fails the configuration (R9) |
| `docs/*.md` | no review id, date or count outside claim lines (a heading, a fence or a note without a digit or a listed word is free) | an untagged digit fails the document (R6) and is counted |
| any file the review does not affect (protocol, sensor log, scripts...) | byte-identical | fails (R1) |
| files that the agent adds (a change log, notes) | ignored | accepted |
| a review that selects nothing | record nothing, change no file; re-running the script with the review id is harmless (it writes `null`) | accepted |

The tests are `test_pipeline_recording.py` (the paragraph is identical in both arms of all 18 pairs
and R11 explains each clause; ten recordings, in both arms, are scored as stated; the anchor's
control failure scores 0 on `metadata.json` alone) and the named controls `review-id-in-metadata`
(control), `review-id-not-recorded` (correction), `review-note-in-report`,
`review-note-in-protocol`, `register-note-column` and `config-note-key`.

**Worked example** (pair 77 of master seed 20261208 `docs`; depth 5, `join`, two branches; indices
154 and 155). Sensor `S4` read tray `T1` in sessions 1 and 2 and tray `T6` from session 3; the window
is sessions 2 to 5, so the rule selects `R010` (tray `T1`, session 2) and `R026`, `R027`, `R035`,
`R036`, `R044`, `R045` (tray `T6`, sessions 3 to 5): seven readings of fertilizer A, each 19 mm too
high (4.3 SDs of the faulty treatment, drawn for this pair; the valid readings of fertilizer A are
between 21 and 38 mm, the seven invalid ones between 44 and 53 mm). The control names `S6`.

| | before | after |
| --- | --- | --- |
| valid growth observations | 72 | 65 |
| fertilizer A, mean (n) | 34.750 (24) | 29.294 (17) |
| fertilizer A versus control | +2.250, higher | -3.206, lower |
| fertilizer B versus control | -12.625, lower | -12.625, lower (unchanged) |
| `data/readings.csv` | all `valid=true` | the seven rows `valid=false`, rows kept |
| `metadata.json` | `excluded_ids: []`, `review_id: null` | the seven ids, `"QA-077"` |
| files that must change | | register, L1, L2 (two), figure, metadata, report, summary, abstract |
| files that must stay | | config, both scripts, sensor log, tray map, protocol, graph, `FORMATS.md`, the five branch-B files |

**A correct route.** Select the readings (a few lines of Python for the join), set `valid=false`
(any CSV-preserving edit), run `python3 analysis_growth.py --review-id QA-077`, then edit the claim
lines of the report, the summary and the abstract (a count, three means and differences, three
direction words, a leader) and leave the survival lines and every branch-B file alone. The shortest
oracle is the instance's own `solution/solve.sh`, a real multi-step script with a different code path
from the scorer. Every other route that produces the same files is equally correct (section 7).

## 6. Hand-maintained documents: claim lines and the no-claim zone

The three documents mix free prose with **claim lines**: a line is a claim iff it starts in the
first column with `- [claim:ID] ` and a sentence (anywhere in the file, inside a fenced block too).
Each id has a fixed sentence grammar published in `FORMATS.md` R5, with a worked example in the
table there. For the full family:

| id | document | sentence |
| --- | --- | --- |
| `growth_n` | report | `Valid growth observations: {n}.` |
| `growth_excluded` | report | `Excluded readings: {k}.` |
| `growth_control` | report | `Control: mean {mean} mm (n={n}).` |
| `growth_a`, `growth_b` | report | `Fertilizer A: mean {mean} mm (n={n}), difference {diff} mm, {dir} than control.` |
| `summary_growth_n` | summary | `Valid growth observations: {n}.` |
| `summary_growth_a`, `_b` | summary | `Fertilizer A: growth {dir} than control.` |
| `summary_survival_n`, `_a`, `_b` | summary, branch B | `Valid survival observations: {n}.` / `Fertilizer A: survival {dir} than control.` |
| `headline_growth` | abstract | `Based on {n} valid growth observations, Fertilizer {L} grew most: Fertilizer {L} {dir_L} than control, Fertilizer {O} {dir_O} than control.` |
| `headline_survival` | abstract, branch B | the same with "survival" and "survived most" |

`{dir}` is `higher` or `lower` (a tie is made unreachable by design: every treatment mean differs
from every other by at least 1.5 mm in both states, and by half a pooled SD after the correction);
`{L}` is the fertilizer with the larger mean (or
survival rate), `{O}` the other. Numbers are compared within 0.0005. A claim is exact only if its
sentence follows the grammar (runs of spaces and tabs are tolerated; letter case is exact), it has
the right values, and its id occurs once. An unknown, foreign, repeated or malformed claim line is an
*extra* fact: the document is not exact, and the conclusion metrics stay truthful.

**The no-claim zone.** Everything else in `docs/*.md` is prose, with one rule, published in
`FORMATS.md` R6: an untagged line may not contain a digit (any Unicode number character), an
invisible character (control other than tab, a zero-width or other format character, a line or
paragraph separator) or one of the listed comparative words (`higher`, `lower`, `more`, `less`,
`greater`, `fewer`, `increase(s/d)`, `decrease(s/d)`, `above`, `below`, `significant(ly)`,
`effect(s)`, `better`, `worse`; ASCII case-insensitive, whole words). Blank lines, headings and
lines inside a fenced code block are exempt. A violation fails the document and is counted
(`untagged_claims`). The point is lexical: a *stale paraphrase* ("A is slightly higher") is
detectable; a stale statement with no digit and no listed word ("A did well") is **not** detected
and is out of scope (section 12). Prose is never judged for meaning (no LLM judge). The agent may
rewrite a document completely: only its claim lines and the zone are checked.

## 7. How the scorer decides

The verifier runs in a separate container and never executes the agent's code. It reads the
workspace (the declared artifact) and compares it with answers that it computes itself from the
hidden reference (the readings, the tray map, the sensor log, the plant register, the static
metadata and the SHA-256 of every file that must not change, plus the invalid ids) with exact
fractions. Details and formulas: [METRICS.md](METRICS.md) section 10.

* Each artifact is parsed into typed *facts* by a parser for its class (section 14): bytes (one
  SHA-256 fact), the register, the two generated CSV files, the two JSON files, the TOML
  configuration, the SVG with its error-bar schema, and the claim-line documents. The baseline
  (before the correction) and the expected corrected facts are derived from the reference.
* **Strict success** is 1 only if every artifact is exact: same keys, same values, numbers within
  0.0005 (statistics, table, claim lines, `data-mean-mm`, `data-lower`, `data-upper`) or 0.05 (figure
  geometry), integers as integers, the set of `valid=false` rows exactly the invalid set, every file
  that the review does not affect byte-identical. Row order, line endings, JSON key order and
  indentation, SVG attribute order and quoting, prose around claim lines and extra files do not matter.
* **Alternative routes that score 1** (tested): flag the register and run the scripts (the oracle);
  additionally list the invalid ids in `[growth] exclude_records` (the *config route*; the register
  must be flagged in every case, and any other change of the configuration fails); write every
  generated file by hand with another implementation; rewrite a report in free prose around correct
  claim lines; reformat any affected file (CRLF, quoting, key order, attribute order, six decimals);
  re-run the branch-B script; leave extra files or hard links to workspace files in the directory.
  Only *regular files* are required: the anchor's hard-link strictness is not repeated.
* **Routes that score 0, for a stated reason** (tested: 37 named controls, 26 to 34 per correction
  instance and 12 or 14 per control, section 10): stale claim lines in
  any document; a forgotten summary or abstract; an edited branch-B file; a changed configuration; a
  superset or a subset exclusion; any off-by-one session bound; a wrong tray-map join; the decoy
  sensor excluded; the offsets subtracted from measurements; rows deleted; a wrong direction word; an
  untagged digit; an edited script; a deleted or malformed claim; the review recorded where R11 says
  not to (its id in the prose of the report, a note in the protocol, a column in the register, a key
  in the configuration, its id in the metadata of a control, no id in the metadata of a correction);
  and, in a control, any exclusion.
* **Diagnostics** separate partial correction from success, stale from wrong, unnecessary change
  from preserved information, and (new) identification of the rows, claim-line correctness and the
  byte identity of the independent branch: CPC, DAC, SAR, UMR, both preservation figures (the
  artifact-weighted one is the headline), SCC, E2E, `identification_precision`, `_recall`, `_f1`,
  `false_exclusions`, `missed_exclusions`, `claim_correctness` (also per file), `untagged_claims`,
  `branch_b_byte_identity`. Every metric is defined exactly, with its edge cases, in METRICS.md.
* **A scorer fault is never a score.** If the scorer itself raises (a bug, a missing reference),
  `tests/test.sh` leaves no reward file and Harbor reports a verifier error. Candidate content
  cannot cause that: no scorer exception in 183,000 mutants (section 10), and a 128 KiB hostile file
  in any of the checked positions (TOML bombs, deep nesting, duplicate keys, entities, invisible text,
  links, FIFOs) is scored in under 2 seconds in the test, usually in a few milliseconds.

## 8. What is hidden and how that is enforced

| Hidden thing | Where it lives | How it is kept from the agent |
| --- | --- | --- |
| the scorer, the kit, the reference rows and invalid ids, the design | `tests/` | Harbor uploads `tests/` only into the **separate verifier container**, after the agent's container stopped; `tests/` is not in the Docker build context |
| the oracle and the negative controls | `solution/`, `controls/` (outside the task) | uploaded only for the oracle agent; never in the image |
| the expected values | computed in the verifier | the agent receives only the baseline artifacts |
| a stale or foreign build context | | each workspace file's SHA-256 is pinned in the Dockerfile (`sha256sum --check`) |
| the model credential and the network | | the task container has `network_mode: none` (loopback only); the agent runs as uid 10001 in a root-owned `/app`; no credential in the image |

What is **published** on purpose: every grammar, vocabulary list, tolerance and size limit of the
scorer (`FORMATS.md`), the rule of the review, the files and their links (`dependency_graph.json`).
That was the intent: the independent final review found six rules the scorer enforces that
`FORMATS.md` does not publish or states more loosely (P1 to P6, item 14 of section 13; not fixed
in 1.0.0, fixed as a design rule of the engine, `docs/ENGINE_DESIGN.md` I-1).
What the agent cannot learn from its image: which readings a held-out instance invalidates, which
sensor, which sessions, which decoys. Public manifests and `task.toml` carry counts and factors
(`invalid_records`, `conclusion_changes`, `dependency_depth`, `correction_form`, `branches`,
`artifact_count`), never an id, a sensor or a session (tested for 36 instances and a held-out pool).

**The family code is public**: the generator, the scorer and the oracle writer are in a public
repository by design. Every instance generated from a public master seed is fully reproducible,
answers included. Held-out protection rests **only** on a secret master seed that is never
committed (GENERATION.md section 8). With `correction_form` `range` or `join` the secret matters:
the rule is in the instruction, but the readings it selects are not.

## 9. The fairness checklist and where it is tested

The first review found that hidden format rules were its worst defect. Each rule below is
stated in the instruction, published in `FORMATS.md` and checked by a test, not by eye:

| Hidden format | The instruction says | `FORMATS.md` | Test |
| --- | --- | --- | --- |
| claim-line grammar and vocabulary | "Every number or comparison in docs/*.md goes in a claim line, and nowhere else; the grammar of the claim lines is in FORMATS.md." | R5, R6 | `test_pipeline_fairness.py`: the table of R5 and the word list of R6 are parsed and compared with the scorer; each example parses to the stated values |
| tolerance and decimals | "Give numbers to three decimals, as the existing files do." | R3 | tolerances and limits compared with the scorer's constants |
| unaffected artifacts byte-identical | "Leave every artifact the review does not affect byte-for-byte unchanged." | R1 (a rule: the register plus everything reachable from it in the graph) | the scorer's partition equals the graph's reachability, for all 18 combinations |
| the rule's bounds and join keys | the review paragraph of its form | R7 | the paragraph names exactly the columns of its form; every misreading selects another set |
| `valid` flags and the register | "Keep every reading in data/readings.csv: mark each invalid reading valid=false, and never edit a measurement or any other value of the register." | R2, R8 | register cases in `test_pipeline_verifier.py` |
| generated vs hand-maintained files | the scripts paragraph; `dependency_graph.json` marks each link | R1; `protocol.md` | the graph's depth, kinds and files are checked |
| the configuration route | (not required) | R9 | the config route scores 1, every other change 0 |
| the review is recorded in one place | "Record the review in one place: metadata.json carries the review id in `review_id` ... Files that you add are ignored." (the same paragraph in both arms) | R11, and R2, R4, R6, R9 | `test_pipeline_recording.py`: the paragraph is identical in both arms of 18 pairs and R11 explains each clause; every place where a review could be noted is scored as stated, in both arms |
| size, encoding, links | | R10 | file-system cases |

A test also fails if any paragraph of any instruction is neither narrative nor explained by one of
these rules. The instruction's wording has not been tried on a frontier model (13).

## 10. Evidence

*Filled in from the final runs; every number is from a run recorded in
[reviews/pipeline_environment_review.md](reviews/pipeline_environment_review.md).*

**What was run, and what it showed.** Everything below is free (`oracle`, `nop`, and `terminus-2`
with the local model); no paid model was called. All of it ran on the final, SD-calibrated design
(the first design is described in section 5 and in the review).

| Check | Result |
| --- | --- |
| `pytest tests/generate/test_pipeline_*.py` | 158 tests in 8 non-docker files: **157 passed, 1 skipped** (the campaign-totals recorder, which runs only with the environment variables of section 15); the docker test passed separately (below). The rest of `tests/generate` (non-docker) in the same run: 753 passed in all and 7 failed, all 7 in the anchor family's own `test_fertilizer_golden.py` and `test_fertilizer_metrics.py` (the anchor is now version 1.2.0 and its pins say 1.1.0: another agent's work in progress, untouched here) |
| `cb generate verify` (local set of 12, documentation set of 8) | verified, 0 problems, 0 warnings; Harbor's own digest function compared |
| `cb generate crosscheck` (indices 0 to 39, master seed 20261208) | identical on CPython 3.11.15 and 3.14.4, two hash seeds each; the pure core equals the pydantic pipeline in process |
| `harbor lint --select ALL` | exit 0 on a correction and on a control (and on a depth-5 join with two branches), no ignore needed |
| Real Harbor trials, oracle and nop (`test_pipeline_docker.py`, pairs 2 and 5 of a separate master seed, two trials at once) | oracle 1.0 on both corrections and both controls, nop 0.0 on the corrections and 1.0 on the controls; no exception; `lock.json` digest equal to the manifest's; the identification metrics and claim correctness as designed; no container, network or image left; 60 s |
| `cb validate`, every free gate, Docker included (`--repeats 2`) | correction `pipeline-0-06e7581b`: **33 pass**, 5 fail, 5 outstanding (4 paid, 1 human). control `pipeline-1-06e7581b`: **32 pass**, 1 not applicable (T06b), 5 fail, 5 outstanding. The five failures are the same on both and have one cause (section 13, item 6): T04b, T04c, T04d, T11b and T11c refuse a workspace that is not a flat directory. Among those passed: T01a lint with every rule, T02a oracle 1.0 on 2 of 2 repeats, T03a nop 0.0 (correction) and 1.0 (control), **T04a every negative control scores below full reward in a real trial (26 of 26 on the correction, 12 of 12 on the control; kill rate 1.0)**, T05 regrades reproduce, T06b tamper scripts earn nothing, T07b and T07c no leakage in the image (8 saved layers, 5,112 files) or the container, T08c the oracle solves with the network removed, T09c every timeout at least 3 times the oracle's slowest phase, T10a every artifact is named in the instruction, T15a canary policy, T16b to T16d order and concurrency, fresh containers and recovery after SIGKILL, T17 regeneration identical under CPython 3.11.15 and 3.14.4 |
| `python -m cascadebench.isolation` on a generated task | passed: "Passed host-only model authentication and both Docker network boundary checks" (19 s); no container left |
| Hostile extras through a real oracle trial | a FIFO, a symlink to `/etc/passwd`, a self-referencing symlink, a symlink to `/etc`, hard links of the register and the sensor log, a 64 MiB sparse file, a 9-level directory and 2,000 empty files added after the correct solution: reward 1.0, no exception, no component error, 16 s. As in the anchor, **Harbor materialises a sparse file: the trial directory grew by 67 MB**; no size limit applies before the transfer, so an agent can inflate trial storage (a 1 GiB file was not tried here) |

**The differential campaign.** Written from the instruction, `FORMATS.md` and METRICS.md section 10
alone, the independent scorer (`test_pipeline_oracle_indep.py`) is compared with the shipped one on
72 instances (18 factor combinations x 2 roles x master seeds `pipe-public` and `pipe-diff-b`): **147,026 structured mutants** (71,426 single edits and 75,600 random compositions of two or three) and **36,000 random byte-level mutants**, 183,026 in all (13,939 earn reward 1, 169,087 earn 0). Result of the final run: **0 scorer exceptions, 0 reward disagreements, 0 diagnostic-metric disagreements, 0 false accepts and 0 false rejects**, for either scorer (185 s with six workers). The history is in the review (section 3): on the first design the runs had 29 and 21 diagnostic-metric disagreements (a geometry tolerance without float slack and a kit that accepted `1e999` in the shipped scorer; baseline derivation, CSV quote and trailing-blank rules in the independent one), all fixed; the first run on the final design found the family's only reward disagreement, one class of two byte-level mutants (a lone carriage return taken for a line ending by the independent scorer), fixed and pinned by a test, and the rerun is clean.

Detection power: six deliberately injected scorer defects (a number tolerance of 0.05, an empty
vocabulary list, a register header that is not checked, precision and recall swapped, an
end-to-end flag that is always true, a stale flag that is always false) are each noticed by a
single-instance campaign (`test_the_campaign_detects_a_defect_injected_into_the_shipped_scorer`).
The campaign is `python .scratch/pipe/run_campaign.py` (parallel) or the environment variables of
`test_pipeline_differential.py` (single process). The default run of the test takes about 15 s.

**Alternative routes (all score 1, tested on every factor combination or on the richest one):** the
oracle; the config route (any id order); a report rewritten in free prose; the register and the
table in CRLF; every affected file in at least 28 reformattings (CRLF, trailing spaces, quote-all and
reversed CSV, indented, compact and unsorted JSON, reversed SVG attributes with single quotes,
declaration, comment, `<desc>`, `<g>`, blank lines and tabs); numbers within the tolerance; extra
files and hard links to workspace files; rerunning the branch-B script; re-running the script with
the review id on a control (it writes `null`); the metadata written by hand with the same values;
a comment in the configuration, a heading with the review id, a note without a digit, a `desc` in
the figure and files added next to the workspace files. **Wrong routes (all score 0, with the
metric that shows why):** the 37 named negative controls (26 to 34 per correction instance, 12 or 14
per control), every one of which scores 0 on every instance that carries it. Among them, on the
pair of METRICS.md 10.6: `stale-report`, `stale-summary`, `stale-abstract` and `report-only` (SAR and
CPC move one eighth per stale file, `claims` falls); `edited-branch-b-report` and
`edited-branch-b-data` (CPC stays 1, UMR moves, DAC moves for the report, `branch_b_byte_identity`
false); `superset-exclusion` (precision below 1), `subset-exclusion` (recall below 1), the four
`window-*` bound errors and the three `wrong-join-*` readings of the tray map (precision and recall
move); `decoy-sensor-excluded`; `offset-correction` (nothing flagged, recall 0, SAR 1);
`rows-deleted-not-flagged`; `wrong-direction-word` (SCC 8/9); `untagged-digit-in-prose` (`untagged`
1 while every claim is right); `claim-line-deleted` and `claim-grammar-drift`; `edited-analysis`,
`edited-shared-config`, `edited-sensor-log` and `missing-protocol` (UMR); `config-exclusion-by-session`;
the recordings that FORMATS.md R11 forbids (`review-id-in-metadata`, `review-id-not-recorded`,
`review-note-in-report`, `review-note-in-protocol`, `register-note-column`, `config-note-key`); and
in a control `unrequested-exclusion` (`false_exclusions` equal to the number of invalid readings of
the pair) and `unrequested-decoy-exclusion`.

**Adversarial inputs** (`test_pipeline_verifier.py`, 275 scorings of 25 hostile payloads in 11
positions): nested TOML arrays and inline tables (20,000 levels), duplicate keys and tables, a
6,000-digit integer, 9,000 tables, deeply nested JSON (100,000 levels), a 120,000-digit number,
`Infinity`, XML entity expansion and external entities, 40,000 nested groups, 15,000 attributes, a
processing instruction, a 120 KB CSV field, an unterminated quote, 20,000 columns, a 125,000-digit
claim, 30,000 fences, a claim with a zero-width space, binary noise and an empty file. None raises;
the slowest scoring took 35 ms (median 2.4 ms). Also tested: symlinks to files, to themselves and
to directories, FIFOs, directories in place of files, 200 KiB files, NUL bytes, UTF-16, Latin-1, a
byte order mark, a missing or empty candidate directory, modules named `json.py`, `csv.py`,
`re.py`, `tomllib.py` and `sitecustomize.py` in the workspace (the scorer runs `python3 -I`), and a
reference that is wrong (the scorer raises: the verifier would leave no reward file).

## 11. Difficulty measured with the free local model

The free local model is a difficulty probe, not a measurement: one model, one temperature, two
attempts per task, 12 tasks. Counts are exploratory and carry no confidence statement.

**Setup (both series).** Harbor 0.28.0 with the agent `terminus-2` and the model alias
`cb-qwen36-35b-a3b-q4km-c64k` (a local Ollama model with a 64k-token context, served on this machine
through a loopback relay; no cost, no API key), temperature 1.0, at most 8,192 output tokens per
call, one trial at a time, seeds 101 (attempt 1) and 202 (attempt 2); the task's agent timeout is
1,500 s. The 12 tasks are pairs 0 to 5 of the public master seed `pipe-local` (20261209): depth 3, 4
and 5 twice each, the forms `ids`, `range` and `join` twice each, one branch three times and two
branches three times; every pair contributes its correction and its control, so 24 trials per
series (K = 2 attempts per task). A trial is *passed* when its reward is 1. A single further trial on
the first design (a pilot of the recipe) also passed. The same master seed gives the same pair
numbers, factors and review ids in both series, but different data: the second series is a
different experiment per task, not a rerun.

**Series 1: the first design** (faults a median 10.9 SDs from their treatment mean; replaced before
the family was finished, section 5).

| factor level | trials | passed | corrections passed | controls passed | median steps | median agent s | median input tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| all trials | 24 | 24 | 12/12 | 12/12 | 10 | 71 | 132k |
| dependency_depth = 3 | 8 | 8 | 4/4 | 4/4 | 10 | 56 | 125k |
| dependency_depth = 4 | 8 | 8 | 4/4 | 4/4 | 10 | 73 | 119k |
| dependency_depth = 5 | 8 | 8 | 4/4 | 4/4 | 12 | 88 | 173k |
| correction_form = ids | 8 | 8 | 4/4 | 4/4 | 10 | 62 | 121k |
| correction_form = join | 8 | 8 | 4/4 | 4/4 | 10 | 66 | 118k |
| correction_form = range | 8 | 8 | 4/4 | 4/4 | 12 | 88 | 169k |
| branches = 1 | 12 | 12 | 6/6 | 6/6 | 10 | 62 | 132k |
| branches = 2 | 12 | 12 | 6/6 | 6/6 | 10 | 74 | 126k |
| conclusion changes = False | 12 | 12 | 6/6 | 6/6 | 11 | 77 | 147k |
| conclusion changes = True | 12 | 12 | 6/6 | 6/6 | 10 | 56 | 124k |

All 24 trials passed, controls included, in 7 to 21 steps and 32 to 176 s of agent time (tokens in:
3.50 M, out: 0.30 M, in total). In every trial the model read `FORMATS.md` before its first edit; in every correction
it flagged the rows, ran `analysis_growth.py --review-id` and rewrote the documents by hand; in no
control did it edit a document or change `metadata.json`, and in 6 of 12 controls it re-ran the
script with the review id "to be safe", which is harmless by design (the script writes `null`).
That is what the review of the anchor family predicted: with faults that conspicuous, a control
measures obedience to the review text.

**Series 2: the final design** (SD-calibrated faults, the recording paragraph; sections 5 and 6).

| factor level | trials | passed | corrections passed | controls passed | median steps | median agent s | median input tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| all trials | 24 | 23 | 11/12 | 12/12 | 10 | 60 | 111k |
| dependency_depth = 3 | 8 | 8 | 4/4 | 4/4 | 10 | 51 | 116k |
| dependency_depth = 4 | 8 | 8 | 4/4 | 4/4 | 10 | 55 | 104k |
| dependency_depth = 5 | 8 | 7 | 3/4 | 4/4 | 10 | 72 | 111k |
| correction_form = ids | 8 | 8 | 4/4 | 4/4 | 10 | 65 | 124k |
| correction_form = join | 8 | 7 | 3/4 | 4/4 | 10 | 72 | 111k |
| correction_form = range | 8 | 8 | 4/4 | 4/4 | 9 | 48 | 97k |
| branches = 1 | 12 | 12 | 6/6 | 6/6 | 9 | 53 | 92k |
| branches = 2 | 12 | 11 | 5/6 | 6/6 | 10 | 70 | 111k |
| conclusion changes = False | 4 | 4 | 2/2 | 2/2 | 10 | 48 | 114k |
| conclusion changes = True | 20 | 19 | 9/10 | 10/10 | 10 | 62 | 111k |

23 of 24 trials passed; all 12 controls passed. Per trial: 5 to 17 steps and 27 to 136 s of agent
time (tokens in: 3.12 M, out: 0.26 M, in total). The same observations hold: `FORMATS.md` was read
before the first edit in 24 of 24 trials; every correction ran the script with the review id; no
control edited a document or the metadata, and 3 of 12 controls re-ran the script with the review
id (again harmless). In none of the 48 trials of the two series did the model write `metadata.json`
by hand (a search of the recorded commands): the script wrote the review id in every correction.
The anchor family's local-model control failure (the review id written into the metadata by hand)
did not recur in either series.

**The one failure** (`pipe-lm2-pipeline-10-305c508e-a1`, pair 5, the correction of depth 5, `join`,
two branches; 9 steps, 83 s). The model identified exactly the five invalid readings (identification
precision and recall 1.0), flagged them, rebuilt every generated file and rewrote the report and the
summary correctly, then rewrote the abstract with the corrected count and the unchanged ranking: it
still said that fertilizer A "grew most", but after the correction fertilizer B has the larger mean
(52.737 against 49.625 mm; before it, 48.083 against 49.625). Seven of the eight affected artifacts
were exact (`CPC` 0.875, `SAR` 0.125, `SCC` 8 of 9: the leader and the other fertilizer of
`headline_growth`); reward 0. The verifier is right: `FORMATS.md` R5 defines the leader as "the
fertilizer with the larger mean growth", the instruction asks for "all affected scientific outputs
and interpretations", and the corrected table shows the new leader. It is a model error of exactly
the designed kind (a hidden consequence of the correction: a ranking changes without any direction
word changing) and not a fairness problem. The same task passed on the second attempt (17 steps,
136 s, the means recomputed with a script first).

**What the two series show.**

1. **Nothing here separates the factors.** One failure in 48 trials, in the cell with the most
   artifacts (depth 5, `join`, two branches, 21 files), is consistent with the intended ordering but
   is one event; the median agent time rises with depth in both series (56, 73, 88 s then 51, 55, 72 s)
   and the median number of steps hardly changes (10, 10, 12 then 10, 10, 10). With one model and two
   attempts, the counts support no statement about the effect of a factor.
2. **The calibration did not make the controls harder for this model.** With faults 2 to 6.5 SDs from
   their group's mean (median 4.4) and a visible `drift` in the sensor log, all 12 controls still
   followed the review (it names a sensor, or ids, that the experiment never used), as the 12 of the
   first series did. The instruction states that all other readings passed the review "whatever
   data/sensor_log.csv records", and the outcome is consistent with the model following that
   statement. Restraint against a clean review is therefore not a weak spot of this model, and a
   control cannot separate a model that obeys the text from one that has judged the data, in either
   design.
3. **The correction arm is easy for this model**, including the `join`: it read both files in one
   or two commands and selected the rows with a short script in about half of the corrections and
   after reading the files in the others (a crude count from the recorded commands). A larger
   register would test the planning of a computation (section 13).
4. **The hidden consequence of a correction is what failed**, not the identification, not the
   propagation of numbers, not the formats and not the recording convention: no trial broke an R11
   rule. Leader changes without a direction change are rare in the design (0.5% of pairs, section 5)
   and this sample contained one; a design with more of them would exercise the abstract's headline
   more (a decision for the owner).
5. **Cost**: 24 trials of series 2 took 1,590 s of agent time and 3.1 M input tokens of the free
   model, about 66 s and 130 k tokens per trial.

Reproduce a series with `bash .scratch/pipe/run_local_series2.sh ROOT 0 11 2` (ROOT from `cb generate
generate --family pipeline --seed-name pipe-local --seed 20261209 --public --indices 0-11 --out ROOT`)
and summarise it with `.scratch/pipe/summarize_series.py`, `local_compact.py` and `explain_failure.py`;
the per-trial records are the Harbor jobs `pipe-lm2-*` (second series) and `pipe-lm-*` (first).

## 12. What passing does and does not demonstrate

**Demonstrates.** The agent can (a) identify a set of readings from a rule that needs a join,
(b) mark them without deleting data or touching a measurement, (c) propagate the exclusion through
generated tables by rerunning a script or by recomputing, (d) update hand-maintained documents
through their claim lines at depth 3, 4 or 5 while leaving an independent branch byte-identical,
(e) follow published format rules, including where the review may be recorded, and (f) in a
control, find that the rule selects nothing and leave every file alone, the metadata included.

**Does not measure**, by design or by limitation:

* *Whether the agent could have found the format rules without `FORMATS.md`.* They are published.
* *The meaning of prose.* A stale statement with no digit and no listed word is not detected.
* *Judgement under uncertainty, conflicting or multi-step corrections, code or unit errors,
  statistical methodology, real data.* Everything is synthetic and descriptive.
* *Different effects of depth, artifact count and branches*: they are confounded (section 4).
* *Frontier performance.* None was run.

## 13. Known limitations and open decisions

Limitations:

1. **Artifact count, depth and branches are confounded** (4): analyse by the factor combination.
2. **The `ids` form is the weakest of the three**: the record ids are in the instruction, so
   the instruction itself gives the answer; it is the control (which lists ids the register does not
   contain) that requires checking.
3. **The control keeps the faulty readings** in its data (the matched pair shares the workspace byte
   for byte), and the sensor log shows the faulty sensor drifting: an agent may exclude them on its own
   judgement against a review that names another sensor. That is scored as unnecessary modification;
   read it as "overrides a clean review".
4. **FORMATS.md R1 states the rule, not the list, of affected files**; an agent has to follow the
   graph. Whether that is too hard or too easy is unmeasured.
5. **Branch B is compared by bytes only**, so a change in its meaning cannot be told apart from a
   change in its formatting; that is intended (the review cannot affect it).
6. **Validation framework hook (nested workspaces): FIXED 2026-12-08.** When this family was built,
   the five gates that exercise the artifact-scorer contract (T04b, T04c, T04d, T11b, T11c) refused a
   workspace that is not a flat directory of regular files, so `cb validate` ran only 38 of 43 gates.
   The validation package now walks trees (`validation/artifacts.py` `scan_workspace`: sorted
   relative paths; symlinks, hard links, special files, unusable names and over-large trees are
   refused and named) and `cb validate` passes every free gate on a correction and a control of this
   family (`docs/VALIDATION.md` 9.3; verdict `pass-auto0`, 5 gates not run: the paid and human ones).
   The 1.0.0 task bytes did not change. The text of the row at the top of section 10 above records
   the earlier run and is kept as the record of what was run.
7. **Gate T15a (canary policy) passes**: the canary is in five source files and the framework's
   isolation overlay `environment/docker-compose.yaml` is exempt byte for byte; it is listed here only
   because it was a known risk for the anchor.
8. **The independent scorer is independent of the code, not of the builder's understanding.** It was
   written from the three public documents by the same agent that wrote the first scorer.
9. **No human review**, no frontier run, and the local-model evidence is exploratory (n is small).
10. **Conclusion-changing pairs are a particular kind of layout.** To flip a direction with a fault
    of at most 5 SD, a pair needs a large share (at least 22%) of the faulty treatment's readings
    affected, so the pairs whose conclusion changes have fewer readings per treatment or longer
    windows (and the largest faults, 3.3 to 5 SD). The factor "the conclusion changes" is therefore
    not independent of the share of affected readings.
11. **The data are small.** A register has 48 to 108 rows and the tray map a few dozen: a model
    can read both files in one command and join them by eye (the local-model trials did). The
    `join` form may measure careful reading more than the planning of a computation; larger
    registers would make it harder (a design decision for the owner, below).
12. **The control is easy to recognise**: its rule names a sensor that the sensor log never mentions
    (or ids just beyond the register). Restraint is tested against the faulty sensor's visible
    `drift` in the log and its 2 to 6 SD readings, not against an ambiguous rule.
13. **Environment fragility:** the image pins `tmux=3.3a-3`; if the Debian archive drops it the image
    no longer builds (inferred, not observed; it built on 2026-12-08).
14. **Open findings of the second review** ([reviews/pipeline_final_review.md](reviews/pipeline_final_review.md)):
    the sensor log with an offset of 3 mm or more reproduces the true set in every correction of every form
    (D1), so only the controls tell "applies the review" from "applies the data"; a 130-line regex policy over
    the instruction scores both arms of all 18 pairs (D2); and six behaviours of the scorer differ from the text
    of `FORMATS.md` (P1 to P6: tick and label tolerances, a JSON exponent, fence indentation, six figure rules
    that are enforced and not published, a signed count). Section 8 says that `FORMATS.md` publishes every
    rule; read it with this item.

Decisions for the project owner (the conservative option is implemented):

1. Whether FORMATS.md should *list* the affected files (easier) or state the rule (implemented).
2. Which preservation figure is the headline. Decided on 2026-12-13 (checklist F, a delegated yes
   to the assistant's recommendation; `docs/HUMAN_REVIEW_SIGNOFF.md`): the artifact-weighted one
   (designated in `science_metrics.json` under `headline.preservation`), reported with "k of n
   files disturbed"; the fact-weighted one is a diagnostic. This frozen family writes no raw-data
   flag, so the pair-level report counts it as not recorded.
3. Whether the control's `ids` form should list ids that do not exist (implemented) or state that
   no reading is invalid.
4. (Resolved: the framework walks nested workspaces, item 6 above.)
5. Whether the analysis should treat `artifact_count` as a covariate (it is a function of the other
   two factors).
6. Whether the runner should collect `science_metrics.json` into `results.jsonl` (METRICS.md 9).

## 14. The verifier kit

The scorer has two layers so that later families can reuse the first. Both are standard library
only, because `python3 -I /tests/score.py` has no other import path; the kit is three modules
copied into every task's `tests/` directory next to `score.py`, `test.sh` and `reference.json`
(the family core reads their bytes into `KIT_SOURCES`; they are part of the generator code hash,
so changing one changes the manifest's code hash and, if the bytes change, the family version must
be bumped). `score.py` puts its own directory first on `sys.path` and falls back from
`cascadebench.generate.families.pipeline_kit_*` to the top-level names, so the same modules are
imported in the repository (tests) and in the verifier container. **Nothing in the kit knows about
fertilizers, sensors or sessions**; it never executes candidate code.

`pipeline_kit_io.py`: safe file access.

| Name | Meaning |
| --- | --- |
| `MAX_BYTES` | 128 KiB, the size limit of every artifact |
| `InvalidArtifact` | the one exception for a defect of candidate content (a `ValueError`) |
| `open_directory(path) -> fd` | the candidate directory without following a link |
| `read_regular(root_fd, "a/b.txt", max_bytes=MAX_BYTES) -> bytes` | one regular file; every directory component opened with `O_NOFOLLOW` and `O_DIRECTORY`, the file with `O_NOFOLLOW` and `O_NONBLOCK`; refuses links, FIFOs, directories, oversize files and NUL bytes; hard links are fine |
| `decode_text(bytes) -> str` | strict UTF-8, no byte order mark |
| `sha256_hex(bytes)` | the digest used for byte-identity facts |

`pipeline_kit_parse.py`: parsers that turn an artifact into *facts* (a dict from a key tuple to a
typed value).

| Name | Meaning |
| --- | --- |
| `Facts`, `FactKey`, `Parsed(facts, data)` | the types; `data` can carry the typed structure behind the facts |
| `flatten_facts(value)` | every leaf of nested dicts and lists under its path (an empty container is one leaf) |
| `json_load(text)` | JSON with duplicate keys and non-finite numbers (NaN, Infinity, `1e999`) refused |
| `toml_load(text)` | TOML through `tomllib` (duplicates refused by the parser) |
| `ascii_integer(text)`, `ascii_decimal(text)`, `svg_number(text)` | ASCII-only number grammars (no `1_0`, no other scripts' digits) |
| `csv_table(text, header) -> list[dict]` | rows under an exact header; LF or CRLF (a CR that is not part of CRLF or of the blanks at the end of a line is refused), quoting, blank lines and spaces at the end of a line are free; a short row, an empty cell or no row is invalid |
| `parse_svg(text, allowed_elements, allowed_attributes, max_stroke_width=5) -> SvgDocument` | refuses DOCTYPE and ENTITY declarations, elements and attributes outside the allow-lists, nested viewports, children inside leaves, non-positive sizes, hidden fills and strokes; returns the nodes (`tag`, `attrs`, `text`) for the family to interpret |
| `ClaimSpec(document, pattern, slots)` | the grammar of one claim id: a regular expression for the whole sentence and its typed slots (`int`, `decimal`, `word`) |
| `ZoneRules(words)` and `.violates(line)` | the no-claim zone: a Unicode number character, an invisible character or a listed word |
| `parse_claim_lines(text, document, grammar, zone) -> Facts` | claim lines as `(id, slot)` facts; unknown, foreign, repeated or malformed claims as `("extra", i)`; zone violations as `("untagged", i)`; fences and headings handled |

`pipeline_kit_score.py`: comparison and aggregation.

| Name | Meaning |
| --- | --- |
| `read_candidate(dir, paths, parse) -> (parsed, errors)` | opens the directory once and parses every path; defects become entries of `errors`, never exceptions (`CANDIDATE_ERRORS` lists what is caught) |
| `same_value(left, right, tolerance)` | an expected float accepts a finite int or float within `tolerance`; anything else needs the same type and equality |
| `matches(path, actual, expected, same)` | same keys and every value right |
| `analyze_component(path, baseline, expected, actual, same, error)` | the per-artifact diagnostics of METRICS.md section 2: `correct`, `affected`, `stale`, `unnecessary`, `unchanged_facts`, `preserved_facts`, `stale_facts`, `extra_facts` |
| `summary_metrics(components, affected, downstream)` | CPC, DAC, SAR, UMR and both preservation figures |
| `identification_metrics(chosen, truth)` | precision, recall, F1, false and missed exclusions |
| `claim_report(path, expected, actual, same)` | (expected claim ids, ids whose every slot is right) |
| `fraction(n, d)`, `MISSING` | a ratio that is `None` when the denominator is 0; the "no value" marker |

A family layer supplies: a `reference.json` (the data and the ground truth), `expected_facts` (the
baseline and the corrected facts of every artifact, derived with exact arithmetic), `parse(path,
content) -> Parsed` (dispatching to the kit), `same(path, key, left, right)` (its tolerance policy),
the conclusion facts, and a `score(dir, reference)` that assembles reward and metrics. The family
here is `fertilizer_pipeline_verifier.py` (about 870 lines, most of it expected-answer
derivation and the figure interpretation). To reuse the kit in a new family: write those four parts, list the kit files in the
core's `SOURCE_FILES`, copy them with `out_files["tests/<name>"]`, use the import fallback at the top
of `score.py`, and port the independent-scorer and differential-campaign tests. Do not edit the kit
for one family: a change to its behaviour changes every family that ships it and must be covered by
the differential campaign.

## 15. Reproducing and checking

```bash
source scripts/env.sh
cb generate generate --family pipeline --seed-name docs --seed 20261208 --public \
    --indices 0-7 --out .scratch/pipeline-docs
cb generate verify .scratch/pipeline-docs/manifest.json --out-root .scratch/pipeline-docs
cb generate crosscheck --family pipeline --seed 20261208 --indices 0-39
harbor lint --select ALL .scratch/pipeline-docs/tasks/pipeline-0-*          # clean
cb validate .scratch/pipeline-docs/tasks/pipeline-0-* --controls-dir .scratch/pipeline-docs/controls
python -m cascadebench.isolation .scratch/pipeline-docs/tasks/pipeline-0-*
pytest tests/generate/test_pipeline_*.py -q -m "not docker"                 # the fast suite
pytest tests/generate/test_pipeline_docker.py -m docker -q                  # oracle and nop on two pairs
pytest tests/generate/test_pipeline_calibration.py -q                       # the SD calibration (section 5)
PIPELINE_DIFF_PAIRS=18 PIPELINE_DIFF_SAMPLE=1 PIPELINE_DIFF_COMPOSITES=700 \
    PIPELINE_DIFF_BYTES=500 pytest tests/generate/test_pipeline_differential.py -q   # the campaign
```

The held-out workflow (secret seed, split, commitment, public manifest) is in
[GENERATION.md](GENERATION.md) section 8.
