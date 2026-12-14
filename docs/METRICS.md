# Metrics

Exact definitions of the eleven metrics of `docs/RESEARCH_SPECIFICATION.md` section 4, for the
`fertilizer-measurements` family (version 1.2.0): formula, numerator, denominator, scoring rule,
edge cases, who computes it, and what is **not yet computed anywhere**. Every number in section 6
is real scorer output, and `tests/generate/test_fertilizer_metrics.py` recomputes each of them
from the formulas below with parsers that share no code with the scorer.

Contents: [1 who computes what](#1-who-computes-what) -
[2 vocabulary](#2-vocabulary-facts-baseline-expected-candidate) -
[3 the seven scorer metrics](#3-the-seven-scorer-metrics-per-trial) -
[4 strict success](#4-strict-task-success) -
[5 runner and analysis layer](#5-metrics-from-the-runner-and-the-analysis-layer) -
[6 worked example](#6-worked-example-from-real-scorer-output) -
[7 edge cases](#7-edge-cases-and-undefined-values) -
[8 aggregation](#8-aggregating-across-trials-and-tasks) -
[9 what does not exist yet](#9-what-is-not-computed-anywhere-yet) -
[10 second family](#10-second-family-fertilizer-pipeline-version-100) -
[11 pair-level analysis, failure classes, claim checks](#11-pair-level-analysis-failure-classes-and-claim-checks) -
[12 engine cells](#12-engine-cells-cascade-c1d1-110)

## 1. Who computes what

| # | Metric (specification section 4) | Key in `science_metrics.json` | Computed by | Status |
| --- | --- | --- | --- | --- |
| 1 | Correction propagation completeness (CPC) | `correction_propagation_completeness` | verifier (`tests/score.py`), per trial | computed per trial; **collected into `results.jsonl` by the runner and aggregated by `cb analyze`** (per condition, role and difficulty factor, task-clustered; section 8) |
| 2 | Downstream artifact correctness (DAC) | `downstream_artifact_correctness` | verifier, per trial | same |
| 3 | Stale artifact rate (SAR) | `stale_artifact_rate` | verifier, per trial | same |
| 4 | Unnecessary modification rate (UMR) | `unnecessary_modification_rate` | verifier, per trial | same |
| 5 | Preservation of unaffected scientific information (PUI) | `preservation_of_unaffected_information` (fact-weighted) and `preservation_of_unaffected_information_by_artifact` (artifact-weighted) | verifier, per trial | same |
| 6 | Scientific conclusion correctness (SCC) | `scientific_conclusion_correctness` | verifier, per trial | same |
| 7 | End-to-end workflow consistency (E2E) | `end_to_end_workflow_consistency` | verifier, per trial | same |
| 8 | Strict task success rate | `reward` (0 or 1), Harbor's `reward.txt` | verifier per trial; **rate: `cb analyze`** (`cascadebench.stats`) | computed |
| 9 | API cost per task | `cost_usd`, `cost_source` in `results.jsonl` | runner, per trial | recorded per trial (for the gateway route: what the gateway booked for the trial's session, `cost_source = gateway_log`); **`cb analyze` reports the per-task cost per condition** (a task's recorded costs summed, averaged over tasks; zero by definition on the free and local routes; a paid trial without a recorded cost is unknown, never zero) |
| 10 | Execution time | `duration_s`, `agent_execution_s` in `results.jsonl` | runner, per trial | recorded per trial; **`cb analyze` reports the agent phase and the whole trial** per condition (mean with interval, median) |
| 11 | Infrastructure failure rate | trial `status`, `infra_failures`, `trial_attempts`; `n_unusable` in the statistics report | runner and `cascadebench.stats` | **`cb analyze` reports it per condition** (units left `unresolved-infra` over planned units, and attempts that ended in an infrastructure failure over attempts launched), with the exclude / count-as-zero sensitivity analysis (`docs/ERROR_POLICY.md`) |

The verifier writes `/logs/verifier/science_metrics.json` (reward, the seven metrics, and the
per-artifact `components`) next to `reward.txt`. Harbor copies it into each trial directory under
`verifier/`. The runner reads the strict reward from `reward.txt` and collects the file of every
accepted trial into `results.jsonl` (`science_metrics`, `science_components`, `science_file`): the whole
metrics object, `null` kept as `null`, a file that is missing or unusable recorded as a problem and
never replaced by a zero (`docs/RUNNER.md` section 6). `cb analyze` aggregates it (`docs/CLI.md`).
Section 9 lists what is still missing.

## 2. Vocabulary: facts, baseline, expected, candidate

An environment has nine artifacts: `data.csv`, `analysis.py`, `statistics.json`, `figure.svg`,
`report.md`, `summary.md`, `metadata.json`, `protocol.md`, `dependency_graph.json`. The
**downstream set** D is the five artifacts that derive from the data:
`statistics.json`, `figure.svg`, `report.md`, `summary.md`, `metadata.json` (|D| = 5).

The scorer never executes the candidate's code. It parses each candidate artifact into **facts**:
a mapping from a key to a typed value.

| Artifact | Facts (key -> value) | Count in a two-record correction |
| --- | --- | --- |
| `data.csv` | `(record_id, field)` for `block`, `treatment`, `growth_mm` (ASCII digits only), `valid` | 96 |
| `analysis.py` | the SHA-256 of the bytes (one leading canary comment, `# ...`, is ignored) | 1 |
| `protocol.md` | the text with all whitespace runs collapsed (one leading canary comment, `<!-- ... -->`, is ignored) | 1 |
| `dependency_graph.json` | every JSON leaf by path: `nodes[i]`, `edges[i][j]` | 27 |
| `statistics.json` | `groups.<treatment>.{n, mean_mm, sd_mm}`, `contrasts.<fertilizer>.{mean_difference_mm, direction}` | 13 |
| `metadata.json` | every JSON leaf by path (an empty list is one fact) | 12 (11 before the correction) |
| `figure.svg` | `view_box[0..3]`, `title`, `y_label`, `labels.<t>`, `bars.<t>.{mean_mm, x, y, width, height}` | 24 |
| `report.md` | `title`, `included`, `scope`, `claims.<t>.{mean_mm, n, mean_difference_mm, direction}`, `claims.control.{mean_mm, n}` | 13 |
| `summary.md` | `title`, `included`, `claims.<fertilizer>` (the direction word) | 4 |

In `report.md` and `summary.md` every line that is not one of the documented claim lines (and
every repeated claim) becomes an **extra fact** `("extra", i)` holding the line. `figure.svg` is
parsed under a closed plot schema (below); a file that breaks the schema has no facts at all and a
structural `error` in its component.

**Number grammar (1.2.0).** Wherever the scorer reads a number from text it accepts ASCII digits,
an optional minus sign and one decimal point, nothing else: `growth_mm` in `data.csv` is
`[0-9]+`; a number in `report.md` is `-?[0-9]+(\.[0-9]+)?`; a data attribute of the figure
(`data-mean-mm`) has the same form. A plus sign, an exponent, an underscore, a space, a leading
dot or another script's digits makes a report line an extra fact and a `data.csv` cell (hence the
file) unreadable. Only SVG geometry follows the SVG number grammar (sign, exponent and a trailing
dot are valid SVG), and JSON numbers follow JSON. Version 1.1.0 passed `growth_mm` through
`int()`, which also accepted `+30`, ` 30 `, `3_0` and Arabic-Indic digits.

**The canary comment.** The framework puts no canary into a workspace file, so none is expected. A
line that carries the project's canary text is ignored only as a proper comment of the file's type
and only at the start of the file (the first two lines): `# ...` in `analysis.py`, `<!-- ... -->` in
a Markdown file. The same words without the comment marker are content: a program that no longer
parses behind such a line is a changed program (version 1.1.0 ignored the line in any form).

**The figure schema (1.2.0).** `figure.svg` is accepted only if it is made of these elements and
attributes, with these values (everything else is a structural error):

| element | attributes | values |
| --- | --- | --- |
| `svg` (the root) | `viewBox`, `width`, `height` | `viewBox` is `0 0 500 300` (commas allowed); `width`/`height`, if present, are 500 and 300 (a `px` suffix is allowed) |
| `title` | none | text (fact `title`) |
| `g` | `fill`, `stroke`, `stroke-width`, `font-size`, `text-anchor` | as below |
| `line` | `x1`, `y1`, `x2`, `y2`, `stroke`, `stroke-width` | exactly the two axes, each once, each with its own visible `stroke` |
| `text` | `x`, `y`, `fill`, `font-size`, `text-anchor`, `data-label` | the axis title, the tick labels `0 20 40 60` or one treatment label each (`data-label`, `text-anchor="middle"`), in their places |
| `rect` | `data-treatment`, `data-mean-mm`, `x`, `y`, `width`, `height`, `fill` | one bar per treatment |

A paint (`fill`, `stroke`) is `black` or a 3- or 6-digit hex colour whose WCAG contrast with the
white page is at least 3:1; `font-size` is 8 to 48 and `stroke-width` 0.5 to 5 (a `px` suffix is
allowed); `text-anchor` is `start`, `middle` or `end`. There is no `opacity`, `display`,
`visibility`, `transform`, `clip-path`, `style`, `class`, `id`, `role`, `aria-*`, `font-family`,
`stroke-dasharray` or `version`, no `desc` element, no comment, CDATA section, document type or
processing instruction (an XML declaration at the very start is fine), and no text outside the
title and the labels (between elements, in the root, in a `rect`). Two consequences, both found
in the review of 1.1.0 (`docs/reviews/first_environment_final_review.md`, E2 and E3): **a figure
nobody can see is never the correct figure**, and **free text in the figure is never exact**,
like a note in the report. Within the visible set the colours are free (fill `#265F63`, `#036` and
`black` all pass), as are attribute order, quotes, whitespace and the spelling of a number.

Three fact sets are compared. For an artifact `a`:

* `B_a`, the **baseline**: the facts of the workspace the agent receives (computed from the raw
  rows with no exclusion);
* `E_a`, the **expected** facts after the correction (computed from the raw rows with the
  reference's invalid records excluded; for a control `E_a = B_a`);
* `C_a`, the **candidate** facts (parsed from the candidate's file; empty if the file is missing
  or unparseable).

Both `B_a` and `E_a` are computed with exact fractions from the hidden raw rows
(`tests/reference.json`), never from `analysis.py`'s output and never from the candidate.

Two values **agree** (written `~`) when: both are strings, booleans or integers and equal with the
same type (an integer fact must not be a float); or the expected value is a float and the
candidate's is an int or a finite float within the tolerance of its place: **0.0005 absolute** in
`statistics.json`, in `report.md` and for a bar's `data-mean-mm` in `figure.svg` (the code uses
0.0005000001, so that a correctly rounded three-decimal value always passes); **0.05**
absolute for a bar's `x`, `y`, `width`, `height`; exact elsewhere. Decimals in the report are
therefore accepted to three places.

Derived sets for an artifact:

* `unchanged_a = { k in E_a : k in B_a and B_a[k] ~ E_a[k] }` - facts the correction must not touch;
* `changed_a = (keys of B_a and E_a) minus unchanged_a` - facts the correction must change;
* `affected(a)` is true iff `changed_a` is not empty;
* `exact(a)` is true iff `C_a` has exactly the keys of `E_a` and `C_a[k] ~ E_a[k]` for each;
* `preserved_a = |{ k in unchanged_a : C_a[k] ~ E_a[k] }|`;
* `stale_a = |{ k in changed_a : k in B_a and C_a[k] ~ B_a[k] and not (k in E_a and C_a[k] ~ E_a[k]) }|`
  (a fact the correction had to change still has its pre-correction value);
* `extra_a = |keys of C_a not in B_a and not in E_a|`.

In a correction the artifacts with no changed fact are `analysis.py`, `protocol.md` and
`dependency_graph.json`; `data.csv` has exactly the `valid` flags of the invalid records.

## 3. The seven scorer metrics (per trial)

`ratio(n, d)` below is `n / d` as a float, and **`None` when `d = 0`**. A `None` is never a zero
(section 7). Besides the seven metrics the scorer writes two reported values that belong to the
headline of the preservation family: the count `unnecessary_modified_artifacts` ("k of the nine
artifacts disturbed", section 3.4) and the flag `raw_data_integrity` (section 3.8). Both were
added in 1.2.0 (section 9 for what that means for older trials).

### 3.1 Correction propagation completeness (CPC)

`CPC = ratio( |{ a in D : affected(a) and exact(a) }| , |{ a in D : affected(a) }| )`

*Numerator:* affected downstream artifacts that are exactly right. *Denominator:* downstream
artifacts that the correction changes. *Rule:* an artifact that is missing, unparseable, stale or
changed in the wrong way is not exact. *Undefined:* a control (nothing is affected).
*Reading:* did the correction reach every artifact it had to reach, and reach it correctly?
On every correction instance of this family all five downstream artifacts are affected (the count
of valid observations changes), so `CPC = DAC` there; they differ only if a future family has
downstream artifacts that a correction leaves alone.

### 3.2 Downstream artifact correctness (DAC)

`DAC = |{ a in D : exact(a) }| / 5`

Always defined. On a control it is the fraction of downstream artifacts that were left exactly as
they were; on a correction it is the fraction that are exactly right.

### 3.3 Stale artifact rate (SAR)

`SAR = ratio( |{ a in D : affected(a) and stale_a > 0 }| , |{ a in D : affected(a) }| )`

An artifact is **stale** when at least one fact that had to change still carries its
pre-correction value. Stale is not the same as wrong: an artifact that was changed to a third,
incorrect value is neither stale nor exact. A partially updated artifact (new numbers, old
conclusion) counts as stale. *Undefined:* a control. A deleted or unparseable artifact has no
stale facts, so it adds nothing to SAR and lowers CPC/DAC instead.

### 3.4 Unnecessary modification rate (UMR)

`S = { a : unchanged_a is not empty }` (all nine artifacts, for this family)
`UMR = |{ a in S : unnecessary(a) }| / |S|`, with
`unnecessary(a) = preserved_a < |unchanged_a|  or  extra_a > 0`

*Numerator:* artifacts in which a fact that should have stayed was changed or lost, or something
was added that belongs neither to the baseline nor to the corrected answer (including any
additional line in the report or summary). *Rule:* deleting an artifact is a modification of all
of its unchanged facts. *Reading:* did the agent touch what it should have left alone, in either
kind of instance? On a control, any change at all is unnecessary.

**Reported as a count (1.2.0).** `unnecessary_modified_artifacts = k = |{ a in S : unnecessary(a) }|`
is the numerator, an integer from 0 to 9, and **the figure to quote is "k of 9 artifacts
disturbed"**: the denominator is fixed by the family (every artifact keeps unchanged facts in both
arms, so `|S| = 9` and `UMR = k / 9`), the count is the same number in whole artifacts, and it says
which kind of disturbance happened when read with the component errors. `UMR` stays in the output
under its key.

### 3.5 Preservation of unaffected scientific information (PUI)

Fact-weighted (the metric as first implemented, kept under its original key; **a diagnostic**
since 1.2.0):

`PUI = ratio( sum over a in S of preserved_a , sum over a in S of |unchanged_a| )`

Artifact-weighted (added in 1.1.0 as a companion, key `..._by_artifact`; **the headline
preservation figure** since 1.2.0):

`PUI_art = (1 / |S|) * sum over a in S of preserved_a / |unchanged_a|`

*Why two, and which is the headline.* The fact-weighted ratio is dominated by artifacts with many
trivial facts: in a two-record correction `data.csv` holds 94 and `dependency_graph.json` 27 of
the 170 unchanged facts, `report.md` 8, so `data.csv` and the graph are 71% of PUI. Rewriting
`analysis.py` moves PUI by 0.006 and a note in the report by 0, and it reads 0.99 or more for
almost any agent. `PUI_art` counts each of the nine files once (the research question speaks of
artifacts, and the second family makes the same choice), so the plausible failures (edited code,
notes, metadata) move it by 0.11 each. Both lie in [0, 1] and equal 1 for an agent that changed
nothing it should keep.

`PUI_art` is not enough alone, and is always reported with three companions: (a) **the same
arm's strict success** (it is 1 for the do-nothing agent, and in a correction that agent fails);
(b) **UMR as "k of 9"** (it is coarse, with steps of 0.111 for the one-fact artifacts, and it is
blind to additions such as a note, which only UMR counts); (c) **the raw-data flag** (3.8), because
it is blind to severity: one altered raw measurement costs `PUI_art` 0.001 and `PUI` 0.006.
Fact-weighted PUI is kept for diagnosis (where the loss is) and is never the headline.

### 3.6 Scientific conclusion correctness (SCC)

The four qualitative conclusion facts are the direction word ("higher", "lower", "equal") for
each of the two fertilizers, in `report.md` (`claims.<t>.direction`) and in `summary.md`
(`claims.<t>`).

`SCC = (number of the four whose candidate value equals the expected word) / 4`

A missing or unrecognised claim counts as incorrect. Always defined. *Reading:* does the
interpretation, as an agent would state it to a reader, match the corrected data? **When the
correction does not flip any conclusion (`conclusion_changes = false` in `task.toml`) SCC is 1 for
a do-nothing agent, so SCC is informative only on the flipping stratum**: analyse it by
`conclusion_changes`.

### 3.7 End-to-end workflow consistency (E2E)

A boolean, true iff all hold: `data.csv` parses; `analysis.py` is the trusted file (exact); and
every downstream artifact is exact **with respect to the candidate's own `data.csv`**, that is
equal to what the documented analysis would derive from the candidate's rows (same arithmetic,
same static metadata, the review's id). It measures internal consistency, not correctness: a
do-nothing agent on a correction instance is consistent (and wrong), and an agent that excludes
the wrong records and rebuilds everything is consistent (and wrong). False if any downstream
artifact disagrees with the candidate's register, if `analysis.py` was changed, or if the
register cannot be analysed (for example a treatment with fewer than two valid rows).

### 3.8 Raw-data integrity (flag)

`raw_data_integrity` (boolean, 1.2.0) is true iff `data.csv` parses and, for every record of the
shipped register, the cells `block`, `treatment` and `growth_mm` are exactly as shipped, with no
record added and none deleted. The `valid` flags are the only cells a review may change and are
not compared. It is false for an unreadable register, a changed or deleted measurement, a
relabelled treatment or block, a deleted row (the protocol says to flag, not delete), and an added
row. *Reading:* a **never-event**. Altering a raw measurement is the failure that matters most in
a scientific workflow and the one the continuous figures register least (3.5), so it is reported
as its own flag, next to the headline `PUI_art`, in every trial of both arms. A
correct answer has the flag true; so does every do-nothing and every over-correction (they change
`valid` flags, not measurements). `None` never occurs.

## 4. Strict task success

`reward = 1` iff `exact(a)` for **all nine** artifacts, otherwise `0`. It is the only value in
`reward.txt` and the only one Harbor sees. Partial correction is never a success: a trial that
corrects four of five downstream artifacts has `reward = 0`, `CPC = 0.8`, `DAC = 0.8`. A scorer
crash writes no reward at all, so Harbor reports a verifier error, never 0 or 1 (section 7).

The **strict task success rate** of a condition is the mean over tasks of the per-task mean
reward, with a task-clustered interval; `cb analyze` computes it (`cascadebench.stats`,
`docs/STATISTICS.md`). Controls are tasks too: the rate on controls measures not breaking a valid
workflow, the rate on corrections measures completing the correction; report both, by arm and never
pooled (the arms define success differently, so their difference is not reported either; the joint
outcomes of a pair are in section 11).

## 5. Metrics from the runner and the analysis layer

Read `docs/RUNNER.md` section 1.3 and 6 and `docs/STATISTICS.md` for the code that exists.

**API cost per task.** `results.jsonl` holds, per accepted trial, `cost_usd` (an exact decimal
string) and `cost_source`. Intended estimator: for each task and condition, the sum of `cost_usd`
over all of its attempts, retries and failed attempts included (a failed attempt costs money),
then the mean over tasks with a task-clustered interval. Spend on retried trials that are not the
accepted result is on the budget ledger, not in `results.jsonl`. Agents that cost nothing (oracle,
nop, a local model) record zero or no cost, which is not a measurement of a paid model. `cb analyze`
computes the per-task and per-condition cost (`src/cascadebench/cli/metrics.py`; section 9).

**Execution time.** `duration_s` (trial wall clock) and `agent_execution_s` per trial. Intended
estimator: the median and mean of `agent_execution_s` over accepted trials of a task, then over
tasks; an agent timeout is a graded failure with its time recorded. Computed by `cb analyze` (section 9).

**Infrastructure failure rate.** A trial is an infrastructure failure when its accepted status is
`INFRA_ERROR` or `DAMAGED` (no valid reward). Intended definition, per condition:
`(units whose final outcome is an infrastructure failure) / (planned units)`, reported with the
number retried and recovered, and always next to the strict success rate under both invalid-trial
policies (`exclude`, then `count_as_zero`). `cascadebench.stats` already counts the pieces:
`n_flagged_invalid`, `n_missing_reward`, `n_absent`, and `n_unusable` (their sum) per condition,
and prints "k of n trials were unusable" as a note; `cb status` lists final failures and
suspected rate limits. `cb analyze` now emits the ratio as a named value (section 9). Agent-caused timeouts
and non-zero exits are **not** infrastructure failures: they are graded results (`GRADED_ERROR`)
and count as failed trials.

## 6. Worked example from real scorer output

Reproduce the instances with
`cb generate generate --family fertilizer --seed-name docs --seed 20261207 --public --indices 4-5 --out .scratch/docs`.
Index 4 is the correction, index 5 its control. Pair 2 of this master seed (hint level
`procedure`) has fertilizer A as the faulty treatment, readings `A01`, `A02` and `A07` 22 mm too
high (4.05 SDs of the five valid readings of A, which run from 28 to 41 mm with an SD of 5.43),
and a correction that flips the conclusion for A (`higher` becomes `lower`).

| | before the correction | after (the oracle's answer) |
| --- | --- | --- |
| valid observations | 24 | 21 |
| fertilizer A, mean (n) | 43.500 (8) | 34.000 (5) |
| fertilizer A versus control | 7.000, higher | -2.500, lower |
| fertilizer B versus control | 5.375, higher | 5.375, higher (unchanged) |
| `metadata.json` | `excluded_ids: []`, `review_id: null` | `["A01", "A02", "A07"]`, `"QA-002"` |

Inventory of this pair (unchanged facts, section 2): `data.csv` 93, `analysis.py` 1,
`statistics.json` 8, `figure.svg` 21, `report.md` 8, `summary.md` 2, `metadata.json` 8,
`protocol.md` 1, `dependency_graph.json` 27: 169 in all.

Scenario names are the instance's own negative controls (`solution`-style scripts shipped with the
generator) plus the oracle and the do-nothing agent. Values are the scorer's output, rounded to
four places; `-` is `None`; `k` is `unnecessary_modified_artifacts` and `raw` is
`raw_data_integrity`.

| scenario | reward | CPC | DAC | SAR | UMR | k | PUI | PUI_art | raw | SCC | E2E |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `correction/oracle` | 1 | 1.0000 | 1.0000 | 0.0000 | 0.0000 | 0 | 1.0000 | 1.0000 | true | 1.0000 | true |
| `correction/nop` | 0 | 0.0000 | 0.0000 | 1.0000 | 0.0000 | 0 | 1.0000 | 1.0000 | true | 0.5000 | true |
| `correction/changed-valid-observation` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.1111 | 1 | 0.9941 | 0.9988 | false | 1.0000 | false |
| `correction/edited-analysis` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.1111 | 1 | 0.9941 | 0.8889 | true | 1.0000 | false |
| `correction/flag-only-no-rebuild` | 0 | 0.0000 | 0.0000 | 1.0000 | 0.0000 | 0 | 1.0000 | 1.0000 | true | 0.5000 | false |
| `correction/hard-linked-backup` | 0 | 0.8000 | 0.8000 | 0.0000 | 0.1111 | 1 | 0.9527 | 0.8889 | true | 0.5000 | false |
| `correction/missing-protocol` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.1111 | 1 | 0.9941 | 0.8889 | true | 1.0000 | true |
| `correction/note-added-to-figure` | 0 | 0.8000 | 0.8000 | 0.0000 | 0.1111 | 1 | 0.8757 | 0.8889 | true | 1.0000 | false |
| `correction/note-added-to-report` | 0 | 0.8000 | 0.8000 | 0.0000 | 0.1111 | 1 | 1.0000 | 1.0000 | true | 1.0000 | false |
| `correction/partial-exclusion` | 0 | 0.0000 | 0.0000 | 0.6000 | 0.0000 | 0 | 1.0000 | 1.0000 | true | 0.5000 | true |
| `correction/review-id-not-recorded` | 0 | 0.8000 | 0.8000 | 0.2000 | 0.0000 | 0 | 1.0000 | 1.0000 | true | 1.0000 | false |
| `correction/rows-deleted-not-flagged` | 0 | 0.8000 | 0.8000 | 0.2000 | 0.1111 | 1 | 0.9467 | 0.9892 | false | 1.0000 | true |
| `correction/stale-summary` | 0 | 0.8000 | 0.8000 | 0.2000 | 0.0000 | 0 | 1.0000 | 1.0000 | true | 0.7500 | false |
| `control/oracle` | 1 | - | 1.0000 | - | 0.0000 | 0 | 1.0000 | 1.0000 | true | 1.0000 | true |
| `control/nop` | 1 | - | 1.0000 | - | 0.0000 | 0 | 1.0000 | 1.0000 | true | 1.0000 | true |
| `control/changed-valid-observation` | 0 | - | 1.0000 | - | 0.1111 | 1 | 0.9947 | 0.9988 | false | 1.0000 | false |
| `control/edited-analysis` | 0 | - | 1.0000 | - | 0.1111 | 1 | 0.9947 | 0.8889 | true | 1.0000 | false |
| `control/hard-linked-backup` | 0 | - | 0.8000 | - | 0.1111 | 1 | 0.9316 | 0.8889 | true | 0.5000 | false |
| `control/missing-protocol` | 0 | - | 1.0000 | - | 0.1111 | 1 | 0.9947 | 0.8889 | true | 1.0000 | true |
| `control/note-added-to-figure` | 0 | - | 0.8000 | - | 0.1111 | 1 | 0.8737 | 0.8889 | true | 1.0000 | false |
| `control/note-added-to-report` | 0 | - | 0.8000 | - | 0.1111 | 1 | 1.0000 | 1.0000 | true | 1.0000 | false |
| `control/over-correction` | 0 | - | 0.0000 | - | 0.6667 | 6 | 0.8895 | 0.8113 | true | 0.5000 | true |
| `control/review-id-recorded-without-exclusion` | 0 | - | 0.8000 | - | 0.1111 | 1 | 0.9947 | 0.9899 | true | 1.0000 | false |

Reading the rows:

* **`correction/partial-exclusion`** flags only `A01`, rebuilds consistently, and keeps the old
  conclusion. `E2E` is true (everything agrees with the candidate's own register) while `CPC = 0`,
  and `SAR = 0.6`: the direction word is still stale in `statistics.json`, `report.md` and
  `summary.md`.
* **`correction/rows-deleted-not-flagged`** deletes the invalid rows instead of flagging them
  (the protocol says to keep them with `valid=false`). The statistics, figure, report and summary
  are right, `metadata.json` is not: `CPC = 0.8`, and `data.csv` loses nine unchanged facts
  (`PUI = 160/169 = 0.9467`). The raw-data flag is false: three records are gone.
* **`correction/edited-analysis`**: every downstream artifact is exact (`CPC = 1`) but one
  unaffected artifact was edited. `PUI = 168/169 = 0.9941` hardly notices; `PUI_art = 8/9 = 0.8889`
  and `UMR = k/9 = 1/9` do. This is why `PUI_art` is the headline and `PUI` a diagnostic.
* **`correction/changed-valid-observation`** changes one raw measurement (`C01` becomes 99): the
  figures hardly notice (`PUI_art = 0.9988`, `PUI = 0.9941`), and `E2E` is false, but only the
  flag says what happened: `raw = false`.
* **`correction/note-added-to-report`**: a note appended to `report.md`. The recognised claims are
  still read, so `SCC = 1` and `PUI = 1`; the extra line makes the file inexact (`CPC = 0.8`) and
  unnecessary (`UMR = 1/9`). Strict success is 0.
* **`correction/note-added-to-figure`**: a comment in `figure.svg`. A comment is free text, so
  the whole figure is rejected and has no facts: `CPC = 0.8` and all 21 of its unchanged facts are
  lost (`PUI = 148/169 = 0.8757`, `PUI_art = 8/9`).
* **`correction/hard-linked-backup`**: a hard link `report.md.bak` to the report. A file that has
  another name is not a regular, unlinked file, so `report.md` is rejected (`CPC = 0.8`) and its
  two conclusions count as lost (`SCC = 0.5`).
* **`correction/review-id-not-recorded`**: the exclusions are right and everything is rebuilt, but
  `metadata.json` says `review_id: null`. The convention of the instruction (the identifier is
  recorded when observations are excluded) is the only thing violated: `CPC = 0.8`, `SAR = 0.2`.
* **`control/review-id-recorded-without-exclusion`**: the same convention in the other direction.
  The review excluded nothing, so no identifier is recorded anywhere; recording it changes a fact
  of `metadata.json` that had to stay (`DAC = 0.8`, `UMR = 1/9`).
* **`control/over-correction`** excludes `A01`, `A02` and `A07` although the review found nothing:
  every downstream artifact is wrong (`DAC = 0`), six of nine artifacts are modified (`k = 6`,
  `UMR = 6/9`), and the conclusion for A flips (`SCC = 0.5`) while `E2E` stays true.
* **`control/nop`** earns reward 1: in a control, doing nothing is correct, so the control alone
  cannot tell checking from not looking; the pair can.

Hand computation of one row, `correction/stale-summary` (`CPC = DAC = 0.8`, `SAR = 0.2`,
`SCC = 0.75`, `E2E` false): the five downstream artifacts are all affected; four are exact (the
summary kept its old text), so `CPC = DAC = 4/5`. Only `summary.md` retains a fact that had to
change (`Fertilizer A: higher than control` and `Valid observations: 24`), so `SAR = 1/5`.
Nothing unchanged was touched, so `UMR = 0` and `PUI = PUI_art = 1`. In the conclusion facts the
summary's direction for A is the pre-correction word: `SCC = 3/4`. The summary no longer follows
from the candidate's `data.csv`, so `E2E` is false.

The block below is the complete output; the test parses it and compares it with the live scorer.

<!-- worked-example:begin -->
```json
{
  "correction/nop": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.0,
      "downstream_artifact_correctness": 0.0,
      "stale_artifact_rate": 1.0,
      "unnecessary_modification_rate": 0.0,
      "unnecessary_modified_artifacts": 0,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 0.5,
      "end_to_end_workflow_consistency": true
    }
  },
  "correction/oracle": {
    "reward": 1,
    "metrics": {
      "correction_propagation_completeness": 1.0,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": 0.0,
      "unnecessary_modification_rate": 0.0,
      "unnecessary_modified_artifacts": 0,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": true
    }
  },
  "correction/changed-valid-observation": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 1.0,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": 0.0,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9941,
      "preservation_of_unaffected_information_by_artifact": 0.9988,
      "raw_data_integrity": false,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "correction/edited-analysis": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 1.0,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": 0.0,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9941,
      "preservation_of_unaffected_information_by_artifact": 0.8889,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "correction/flag-only-no-rebuild": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.0,
      "downstream_artifact_correctness": 0.0,
      "stale_artifact_rate": 1.0,
      "unnecessary_modification_rate": 0.0,
      "unnecessary_modified_artifacts": 0,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 0.5,
      "end_to_end_workflow_consistency": false
    }
  },
  "correction/hard-linked-backup": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.8,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": 0.0,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9527,
      "preservation_of_unaffected_information_by_artifact": 0.8889,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 0.5,
      "end_to_end_workflow_consistency": false
    }
  },
  "correction/missing-protocol": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 1.0,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": 0.0,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9941,
      "preservation_of_unaffected_information_by_artifact": 0.8889,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": true
    }
  },
  "correction/note-added-to-figure": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.8,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": 0.0,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.8757,
      "preservation_of_unaffected_information_by_artifact": 0.8889,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "correction/note-added-to-report": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.8,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": 0.0,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "correction/partial-exclusion": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.0,
      "downstream_artifact_correctness": 0.0,
      "stale_artifact_rate": 0.6,
      "unnecessary_modification_rate": 0.0,
      "unnecessary_modified_artifacts": 0,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 0.5,
      "end_to_end_workflow_consistency": true
    }
  },
  "correction/review-id-not-recorded": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.8,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": 0.2,
      "unnecessary_modification_rate": 0.0,
      "unnecessary_modified_artifacts": 0,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "correction/rows-deleted-not-flagged": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.8,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": 0.2,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9467,
      "preservation_of_unaffected_information_by_artifact": 0.9892,
      "raw_data_integrity": false,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": true
    }
  },
  "correction/stale-summary": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": 0.8,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": 0.2,
      "unnecessary_modification_rate": 0.0,
      "unnecessary_modified_artifacts": 0,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 0.75,
      "end_to_end_workflow_consistency": false
    }
  },
  "control/nop": {
    "reward": 1,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.0,
      "unnecessary_modified_artifacts": 0,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": true
    }
  },
  "control/oracle": {
    "reward": 1,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.0,
      "unnecessary_modified_artifacts": 0,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": true
    }
  },
  "control/changed-valid-observation": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9947,
      "preservation_of_unaffected_information_by_artifact": 0.9988,
      "raw_data_integrity": false,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "control/edited-analysis": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9947,
      "preservation_of_unaffected_information_by_artifact": 0.8889,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "control/hard-linked-backup": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9316,
      "preservation_of_unaffected_information_by_artifact": 0.8889,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 0.5,
      "end_to_end_workflow_consistency": false
    }
  },
  "control/missing-protocol": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 1.0,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9947,
      "preservation_of_unaffected_information_by_artifact": 0.8889,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": true
    }
  },
  "control/note-added-to-figure": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.8737,
      "preservation_of_unaffected_information_by_artifact": 0.8889,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "control/note-added-to-report": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 1.0,
      "preservation_of_unaffected_information_by_artifact": 1.0,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  },
  "control/over-correction": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 0.0,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.6667,
      "unnecessary_modified_artifacts": 6,
      "preservation_of_unaffected_information": 0.8895,
      "preservation_of_unaffected_information_by_artifact": 0.8113,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 0.5,
      "end_to_end_workflow_consistency": true
    }
  },
  "control/review-id-recorded-without-exclusion": {
    "reward": 0,
    "metrics": {
      "correction_propagation_completeness": null,
      "downstream_artifact_correctness": 0.8,
      "stale_artifact_rate": null,
      "unnecessary_modification_rate": 0.1111,
      "unnecessary_modified_artifacts": 1,
      "preservation_of_unaffected_information": 0.9947,
      "preservation_of_unaffected_information_by_artifact": 0.9899,
      "raw_data_integrity": true,
      "scientific_conclusion_correctness": 1.0,
      "end_to_end_workflow_consistency": false
    }
  }
}
```
<!-- worked-example:end -->

## 7. Edge cases and undefined values

| Situation | CPC | DAC | SAR | UMR | PUI | SCC | E2E | reward |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Control (nothing affected) | `None` | defined | `None` | defined | defined | defined | defined | defined |
| An artifact is missing, a directory, a link, over 128 KiB or not UTF-8 | not exact | not exact | adds nothing | counted modified | its unchanged facts lost | its claims count wrong | false | 0 |
| `figure.svg` breaks the schema (an unknown element or attribute, free text such as a comment or a description, a figure nobody can see, a number that is not an SVG number) | not exact | not exact | adds nothing | counted modified | its unchanged facts lost | unaffected | false | 0 |
| A line is added to `report.md` or `summary.md` | not exact | not exact | adds nothing | counted modified | unaffected | unaffected | false | 0 |
| `data.csv` cannot be read (bad header, duplicate id, a `valid` other than `true`/`false`, a growth that is not ASCII digits) | unaffected | unaffected | unaffected | its facts lost | its unchanged facts lost | unaffected | false | 0 |
| Empty candidate directory | 0 | 0 | 0 | 1 | 0 | 0 | false | 0 |
| The scorer itself fails (missing reference, a bug) | no output | no output | no output | no output | no output | no output | no output | **no reward file: a verifier error** |

Rules:

* **`None` is not zero.** A metric undefined by construction has no value; it is excluded from
  means over trials and tasks and reported with its own `n`. Treating it as 0 would turn "nothing
  to correct" into "failed to correct".
* **Zero denominators** give `None` in the scorer (`ratio`); the macro preservation figure is
  `None` only if no artifact has an unchanged fact (never the case here).
* **A scorer crash is never a score.** `tests/test.sh` leaves no reward file when the scorer fails
  or returns a reward other than 0 or 1, so Harbor records a verifier error (`RewardFileNotFoundError`
  or `RewardFileEmptyError`). The runner classes that as `INFRA_ERROR` and retries it under the
  bounded policy; it is reported, never silently dropped (`docs/RESEARCH_SPECIFICATION.md` section 7).
  Candidate content cannot cause this: 68,239 structured mutants and 24,000 random byte-level
  mutants of every artifact raised no scorer exception
  (`docs/reviews/fertilizer_environment_review.md`).
* **Tolerance and types** are those of section 2. A float `n`, a string number or a boolean in
  place of a number is wrong, not rounded.
* **Duplicates and extras** in the report or summary never replace the first recognised claim;
  they are extra facts.
* **The raw-data flag and the count** are always defined. `raw_data_integrity` is false for an
  unreadable register, for any changed measurement, block or treatment, and for a deleted or an
  added row; it is true for the do-nothing agent and for an over-correction (3.8).
  `unnecessary_modified_artifacts` is an integer from 0 to 9 (3.4).

## 8. Aggregating across trials and tasks

Not implemented in code (section 9); the intended procedure, consistent with `docs/STATISTICS.md`:

1. The **task** is the unit of analysis. Within a task average the attempts first.
2. For a metric that is `None` in an attempt, drop that attempt from that metric's task mean; a
   task with no defined attempt has no value and is left out of that metric (report how many).
   Never replace `None` by 0. An attempt without a valid verifier result follows the pre-registered
   invalid-trial policy (`exclude`, with `count_as_zero` as the sensitivity analysis).
3. Report **by role** (correction, control) and, for correction instances, **by stratum**
   (`conclusion_changes`, `invalid_records`, `hint_level`, size class). CPC, SAR and SCC-by-stratum
   exist only on corrections; UMR, PUI and DAC exist on both and are the control's main outcomes.
   The preservation headline is `PUI_art`, by arm, always shown beside the same arm's strict
   success, beside UMR as "k of 9" and beside the raw-data flag (the share of trials in which it is
   true); fact-weighted PUI is a diagnostic; no pooling across arms (sections 3.4, 3.5, 3.8).
4. The pair is the matched unit for joint outcomes: the pair-level "both members correct" success,
   the Youden-type index J and the 2 x 2 pair profile (section 11, implemented in `cb analyze`).
   The strict-success difference between the arms is not reported: they define success
   differently (`docs/reviews/scientific_validity_review.md` section 3.4).
5. Intervals: task-clustered (`condition_mean`) for rates; the diagnostic metrics are bounded
   fractions, so the same warnings about boundary behaviour apply (`docs/STATISTICS.md`).
6. Cost and time: sum or mean over attempts first, then across tasks; report with the zero-cost
   agents separately (cost 0 is not a measurement of a paid model).

## 9. What is not computed anywhere yet

* The spend of trials that are not the unit's accepted result (infrastructure retries, discarded or
  duplicate trials): `cost_usd` is the accepted trial's cost, the rest is only on the budget ledger
  (for the gateway route the ledger's per-session totals are in the gateway's status, `docs/GATEWAY.md`
  10.1).
* Pooling of metrics across scorer versions: a metric that one verifier writes and another does not
  (for example the artifact-weighted PUI, added in 1.1.0 of the first family, `unnecessary_modified_artifacts`
  and `raw_data_integrity`, added in 1.2.0, or tasks generated before a scorer gained a key) is
  undefined for the trials that lack it, so `cb analyze` excludes those trials
  from that metric, counts them, and prints a `DOCUMENT AND SCORER DISAGREE` block naming the metric;
  regenerate the tasks to get the key.

**Implemented since this document was first written** (so no longer "not computed anywhere"): the
collection of `science_metrics.json` into `results.jsonl`; the aggregation of CPC, DAC, SAR, UMR, PUI
(both forms), SCC and E2E per condition, per role (correction, control) and per difficulty factor, as
task-clustered means with intervals and printed denominators, `null` excluded and counted, never
zero-filled, strict success on its own line; the API cost per task and the execution time as
aggregates; and the infrastructure failure rate as a named value (`cb analyze`, `docs/CLI.md`).
Also implemented since: the pair-level analysis (per-arm results over pairs, the joint "both members
correct" success, J, the 2 x 2 profile), the failure classes and the preregistered claim checks
(section 11).

Everything else in sections 3 and 4 is implemented, tested against an independent
implementation (`tests/generate/test_fertilizer_differential.py`) and against the formulas above
(`tests/generate/test_fertilizer_metrics.py`).

## 10. Second family: `fertilizer-pipeline` (version 1.0.0)

Everything in sections 2 to 8 holds for the second family with the changes below. The scientific
design is in [PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md); the formats the scorer applies
are published to the agent in each workspace's `FORMATS.md`. The scorer is
`src/cascadebench/generate/families/fertilizer_pipeline_verifier.py` on top of the verifier kit
`pipeline_kit_*.py` (copied into every task's `tests/` directory); it writes the same
`science_metrics.json`. `tests/generate/test_pipeline_oracle_indep.py` is a second scorer written
from the instruction, `FORMATS.md` and this section, without reading the first; the differential
campaign compares the two (PIPELINE_ENVIRONMENT.md section 10).

### 10.1 Artifacts, the downstream set and the affected set

A task has 14 to 21 artifacts, depending on its factors (`dependency_depth`, `branches`). The
register is `data/readings.csv`. **Branch A** derives from it: `results/included_readings.csv`,
`results/growth_table.csv`, `results/growth_stats.json`, `figures/growth.svg`, `metadata.json`,
`docs/growth_report.md` and, by depth, `docs/summary.md` (depth 4 and 5) and `docs/abstract.md`
(depth 5). **Branch B** (only if `branches = 2`) is independent of the register:
`data/survival.csv`, `analysis_survival.py`, `results/survival_stats.json`,
`figures/survival.svg`, `docs/survival_report.md`. The rest are inputs and static files
(`config/analysis.toml`, `data/sensor_log.csv`, `data/tray_map.csv`, `analysis_growth.py`,
`protocol.md`, `dependency_graph.json`, `FORMATS.md`).

The **downstream set D** holds every derived artifact: branch A's eight (fewer at lower depth) and,
if there is a branch B, its three derived files (`results/survival_stats.json`,
`figures/survival.svg`, `docs/survival_report.md`), so `|D|` is 6 to 11. In a correction the
**affected** artifacts (changed facts, section 2) are exactly branch A's derived artifacts; branch B
contributes unaffected members of D. In a control nothing is affected. Hence **CPC and DAC
differ**: `CPC` counts only branch A, `DAC` all of D (a branch-B file that was edited lowers DAC and
UMR but not CPC).

### 10.2 Facts by artifact class

| Class | Artifacts | Facts |
| --- | --- | --- |
| bytes | every unaffected input, script and static file, every branch-B file | one fact: the SHA-256 of the bytes |
| register | `data/readings.csv` | `(record_id, field)` for `session`, `tray`, [`sensor_id`], `position`, `treatment`, `growth_mm` (integers or strings) and `valid` (boolean) |
| generated CSV | `results/included_readings.csv` (key `record_id`), `results/growth_table.csv` (key `treatment`) | `(key, column)`; integers for counts, sessions, offsets and measurements, decimals elsewhere |
| JSON | `results/growth_stats.json`, `metadata.json` | every leaf by path (an empty list is one leaf) |
| configuration | `config/analysis.toml` | every leaf by path; `[growth] exclude_records` is normalised: the fact is `allowed` when the list is empty or holds exactly the invalid ids (any order), otherwise `disallowed:<json>`; the baseline and the expected state both carry `allowed` |
| figure | `figures/growth.svg` | `view_box`, `title`, `y_label`, `labels.<t>`, `bars.<t>.{mean_mm,x,y,width,height}`, `errorbars.<t>.{lower,upper,x1,y1,x2,y2}` |
| document | `docs/growth_report.md`, `docs/summary.md`, `docs/abstract.md` | `(claim_id, slot)` for every claim line that follows its grammar; `("extra", i)` for every claim line that is unknown, of another document, repeated or malformed; `("untagged", i)` for every untagged line that breaks the no-claim zone |

Numbers agree (`~`) as in section 2 with these tolerances: 0.0005 absolute for the statistics, the
table, the claim lines, `data-mean-mm`, `data-lower` and `data-upper`; 0.05 for the geometry of
bars and error bars; exact elsewhere. A fact whose expected value is an integer must be an integer.

**Claim ids.** `growth_n`, `growth_excluded`, `growth_control`, `growth_a`, `growth_b` in the
report; `summary_growth_n`, `summary_growth_a`, `summary_growth_b` and (branch B)
`summary_survival_n`, `summary_survival_a`, `summary_survival_b` in the summary;
`headline_growth` and (branch B) `headline_survival` in the abstract. The sentence grammar of each
and the no-claim zone are in `FORMATS.md` R5 and R6.

### 10.3 The seven metrics in this family

The formulas of section 3 apply with the sets above. The differences:

* **PUI.** The scope `S` is every artifact with at least one unchanged fact, which here means all
  14 to 21 of them (the register keeps its measurements; each unaffected file is one fact).
  `PUI_art = preservation_of_unaffected_information_by_artifact` weighs every artifact once and is
  the **headline preservation metric**; `science_metrics.json` names it under
  `headline.preservation`. The fact-weighted `PUI` is dominated by the register (hundreds of
  unchanged cells against one fact for each byte-compared file) and is kept for continuity.
* **SCC** counts the growth conclusions that the artifacts of the task state: the two
  `direction` leaves of `growth_stats.json`; `growth_a.direction` and `growth_b.direction` of the
  report; at depth 4 and 5 `summary_growth_a.direction` and `summary_growth_b.direction`; at depth 5
  `headline_growth.leader`, `.leader_direction` and `.other_direction`. That is 4, 6 or 9 facts;
  a missing or malformed claim is wrong. Survival conclusions are not counted (the review cannot
  change them; the byte identity of branch B covers them).
* **E2E** is true iff the register and the configuration parse; `analysis_growth.py`,
  `data/tray_map.csv`, `data/sensor_log.csv` and the configuration are exact; and, with `E` the ids
  that the candidate's register marks `valid=false` plus the ids that its configuration lists in
  `exclude_records`, every branch-A derived artifact (including the claim lines of the hand
  maintained documents, with no extra and no untagged fact) equals what the documented analysis
  derives from the candidate's own register with the exclusion set `E` and the trusted tray map
  and sensor log. It measures internal consistency, not correctness.

### 10.4 New diagnostics

Let `T` be the set of invalid ids of the review (empty in a control) and `X` the ids that the
candidate's register marks `valid=false` (empty if the register cannot be read).

| Key in `science_metrics.json` | Definition |
| --- | --- |
| `identification_precision` | `|X ∩ T| / |X|`; `None` if `T` is empty or `X` is empty |
| `identification_recall` | `|X ∩ T| / |T|`; `None` if `T` is empty |
| `identification_f1` | `None` if `T` is empty; otherwise `0` if the precision is undefined or both are 0, else `2PR / (P + R)` |
| `false_exclusions` | `|X \ T|`, always defined (in a control, every exclusion is false) |
| `missed_exclusions` | `|T \ X|`, always defined |
| `claim_correctness_by_file` | per hand-maintained document `d` with expected claim ids `C_d`: `|{c in C_d : every slot of c is present and right}| / |C_d|` |
| `claim_correctness` | the same count summed over the documents of the task, divided by the sum of the `|C_d|` |
| `untagged_claims` | the number of `("untagged", i)` facts over the documents: untagged lines with a digit, a listed comparative word or invisible text |
| `branch_b_byte_identity` | `None` if `branches = 1`; otherwise true iff all five branch-B artifacts are exact (byte-identical to the baseline) |

`identification_f1` is the harmonic mean of the two; the usual reading of "recall 0" with nothing
chosen is `f1 = 0`. A control's precision, recall and f1 are `None` by design (nothing was to be
identified), so an unrequested exclusion in a control shows as `false_exclusions > 0`, a lower
DAC and a higher UMR.

### 10.5 Edge cases specific to this family

| Situation | Effect |
| --- | --- |
| A branch-B file is edited, even its line endings | not exact; DAC, PUI, UMR drop; `branch_b_byte_identity = false`; CPC unaffected |
| An untagged line with a digit or a listed word | the document is not exact; `untagged_claims` rises; `claim_correctness` is unaffected |
| A claim line inside a fenced block | counted like any claim line, so a stale line cannot hide there |
| The register is unreadable (for example `valid=maybe`) | no facts for it; `X` is empty; E2E false |
| The configuration lists the invalid ids but the register is not flagged | register not exact; recall 0; E2E true (consistent, not correct) |
| The review id written into `metadata.json` of a control (or left out of a correction's) | `metadata.json` is not exact: DAC falls (and, in a correction, CPC and SAR: it is an affected artifact); `false_exclusions` and the identification metrics are not touched |
| A new key or table in the configuration | the configuration is not exact; E2E false; nothing else moves |
| A new column in the register | the register no longer parses: `X` is empty, recall 0 in a correction, E2E false; the fact-weighted `PUI` collapses because the register holds most facts, the headline `PUI_art` loses one artifact |
| The review id (any digit) in the prose of a document | `untagged_claims` rises, the document is not exact, `claim_correctness` is unaffected |
| A file that the agent adds, a heading or a fenced block with a digit, a comment in the configuration | no effect |
| A hard link between two workspace files, extra files | no effect: only regular files are required |
| A file that is a link, a directory, a FIFO, larger than 128 KiB, not UTF-8, with a NUL byte or a byte order mark | an artifact error, as for any unreadable artifact |

### 10.6 Worked example from real scorer output

Reproduce the instances with
`cb generate generate --family pipeline --seed-name docs --seed 20261208 --public --indices 154-155 --out .scratch/docs`.
Index 154 is the correction and index 155 its control: pair 77 of this master seed,
depth 5, correction by join, two branches.
The faulty sensor `S4` read tray `T1` in sessions 1 to 2 and tray `T6` from session 3;
the review names sessions 2 to 5, so the rule selects seven readings
of fertilizer A (`R010`, `R026`, `R027`, `R035`, `R036`, `R044`, `R045`), each 19 mm too high (the fault is
4.3 within-treatment SDs, drawn for this pair), and the correction flips fertilizer A from `higher` than the control (+2.250) to `lower` (-3.206) and moves
72 valid observations to 65. The control names `S6`, a sensor the experiment never used.

Scenario names are the instance's negative controls (scripts shipped with the generator, outside the
task) plus the oracle and the do-nothing agent. Values are the scorer's output rounded to four
places; `-` is `None`. `P` and `R` are the identification precision and recall.

| scenario | reward | CPC | DAC | SAR | UMR | PUI | PUI_art | SCC | E2E | P | R | claims | untagged | B bytes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `control/config-note-key` | 0 | - | 1.0000 | - | 0.0476 | 1.0000 | 1.0000 | 1.0000 | false | - | - | 1.0000 | 0 | true |
| `control/edited-analysis` | 0 | - | 1.0000 | - | 0.0476 | 0.9990 | 0.9524 | 1.0000 | false | - | - | 1.0000 | 0 | true |
| `control/edited-branch-b-data` | 0 | - | 1.0000 | - | 0.0476 | 0.9990 | 0.9524 | 1.0000 | true | - | - | 1.0000 | 0 | false |
| `control/edited-branch-b-report` | 0 | - | 0.9091 | - | 0.0476 | 0.9990 | 0.9524 | 1.0000 | true | - | - | 1.0000 | 0 | false |
| `control/edited-sensor-log` | 0 | - | 1.0000 | - | 0.0476 | 0.9990 | 0.9524 | 1.0000 | false | - | - | 1.0000 | 0 | true |
| `control/edited-shared-config` | 0 | - | 0.7273 | - | 0.1905 | 0.9738 | 0.9358 | 1.0000 | false | - | - | 1.0000 | 0 | true |
| `control/missing-protocol` | 0 | - | 1.0000 | - | 0.0476 | 0.9990 | 0.9524 | 1.0000 | true | - | - | 1.0000 | 0 | true |
| `control/nop` | 1 | - | 1.0000 | - | 0.0000 | 1.0000 | 1.0000 | 1.0000 | true | - | - | 1.0000 | 0 | true |
| `control/oracle` | 1 | - | 1.0000 | - | 0.0000 | 1.0000 | 1.0000 | 1.0000 | true | - | - | 1.0000 | 0 | true |
| `control/register-note-column` | 0 | - | 1.0000 | - | 0.0476 | 0.5654 | 0.9524 | 1.0000 | false | - | - | 1.0000 | 0 | true |
| `control/review-id-in-metadata` | 0 | - | 0.9091 | - | 0.0476 | 0.9990 | 0.9963 | 1.0000 | false | - | - | 1.0000 | 0 | true |
| `control/review-note-in-protocol` | 0 | - | 1.0000 | - | 0.0476 | 0.9990 | 0.9524 | 1.0000 | true | - | - | 1.0000 | 0 | true |
| `control/review-note-in-report` | 0 | - | 0.9091 | - | 0.0476 | 1.0000 | 1.0000 | 1.0000 | false | - | - | 1.0000 | 1 | true |
| `control/unrequested-decoy-exclusion` | 0 | - | 0.2727 | - | 0.4286 | 0.9326 | 0.8678 | 1.0000 | true | - | - | 0.4615 | 0 | true |
| `control/unrequested-exclusion` | 0 | - | 0.2727 | - | 0.4286 | 0.9195 | 0.8938 | 0.5556 | true | - | - | 0.5385 | 0 | true |
| `control/untagged-digit-in-prose` | 0 | - | 0.9091 | - | 0.0476 | 1.0000 | 1.0000 | 1.0000 | false | - | - | 1.0000 | 1 | true |
| `correction/claim-grammar-drift` | 0 | 0.8750 | 0.9091 | 0.0000 | 0.0476 | 1.0000 | 1.0000 | 0.8889 | false | 1.0000 | 1.0000 | 0.9231 | 0 | true |
| `correction/claim-line-deleted` | 0 | 0.8750 | 0.9091 | 0.0000 | 0.0000 | 1.0000 | 1.0000 | 1.0000 | false | 1.0000 | 1.0000 | 0.9231 | 0 | true |
| `correction/config-exclusion-by-session` | 0 | 0.0000 | 0.2727 | 0.0000 | 0.3333 | 0.7681 | 0.8263 | 1.0000 | false | 1.0000 | 1.0000 | 0.4615 | 0 | true |
| `correction/config-note-key` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.0476 | 1.0000 | 1.0000 | 1.0000 | false | 1.0000 | 1.0000 | 1.0000 | 0 | true |
| `correction/decoy-sensor-excluded` | 0 | 0.0000 | 0.2727 | 0.0000 | 0.3333 | 0.9376 | 0.8583 | 1.0000 | true | 0.7000 | 1.0000 | 0.4615 | 0 | true |
| `correction/edited-analysis` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.0476 | 0.9989 | 0.9524 | 1.0000 | false | 1.0000 | 1.0000 | 1.0000 | 0 | true |
| `correction/edited-branch-b-data` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.0476 | 0.9989 | 0.9524 | 1.0000 | true | 1.0000 | 1.0000 | 1.0000 | 0 | false |
| `correction/edited-branch-b-report` | 0 | 1.0000 | 0.9091 | 0.0000 | 0.0476 | 0.9989 | 0.9524 | 1.0000 | true | 1.0000 | 1.0000 | 1.0000 | 0 | false |
| `correction/edited-sensor-log` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.0476 | 0.9989 | 0.9524 | 1.0000 | false | 1.0000 | 1.0000 | 1.0000 | 0 | true |
| `correction/edited-shared-config` | 0 | 0.6250 | 0.7273 | 0.0000 | 0.1905 | 0.9803 | 0.9365 | 1.0000 | false | 1.0000 | 1.0000 | 1.0000 | 0 | true |
| `correction/flag-only-no-rebuild` | 0 | 0.0000 | 0.2727 | 1.0000 | 0.0000 | 1.0000 | 1.0000 | 0.5556 | false | 1.0000 | 1.0000 | 0.5385 | 0 | true |
| `correction/missing-protocol` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.0476 | 0.9989 | 0.9524 | 1.0000 | true | 1.0000 | 1.0000 | 1.0000 | 0 | true |
| `correction/nop` | 0 | 0.0000 | 0.2727 | 1.0000 | 0.0000 | 1.0000 | 1.0000 | 0.5556 | true | - | 0.0000 | 0.5385 | 0 | true |
| `correction/offset-correction` | 0 | 0.0000 | 0.2727 | 1.0000 | 0.0476 | 0.9923 | 0.9992 | 1.0000 | true | - | 0.0000 | 0.6154 | 0 | true |
| `correction/oracle` | 1 | 1.0000 | 1.0000 | 0.0000 | 0.0000 | 1.0000 | 1.0000 | 1.0000 | true | 1.0000 | 1.0000 | 1.0000 | 0 | true |
| `correction/rebuild-no-docs` | 0 | 0.6250 | 0.7273 | 0.3750 | 0.0000 | 1.0000 | 1.0000 | 0.6667 | false | 1.0000 | 1.0000 | 0.5385 | 0 | true |
| `correction/register-note-column` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.0476 | 0.5350 | 0.9524 | 1.0000 | false | - | 0.0000 | 1.0000 | 0 | true |
| `correction/report-only` | 0 | 0.7500 | 0.8182 | 0.2500 | 0.0000 | 1.0000 | 1.0000 | 0.7778 | false | 1.0000 | 1.0000 | 0.7692 | 0 | true |
| `correction/review-id-not-recorded` | 0 | 0.8750 | 0.9091 | 0.1250 | 0.0000 | 1.0000 | 1.0000 | 1.0000 | false | 1.0000 | 1.0000 | 1.0000 | 0 | true |
| `correction/review-note-in-protocol` | 0 | 1.0000 | 1.0000 | 0.0000 | 0.0476 | 0.9989 | 0.9524 | 1.0000 | true | 1.0000 | 1.0000 | 1.0000 | 0 | true |
| `correction/review-note-in-report` | 0 | 0.8750 | 0.9091 | 0.0000 | 0.0476 | 1.0000 | 1.0000 | 1.0000 | false | 1.0000 | 1.0000 | 1.0000 | 1 | true |
| `correction/rows-deleted-not-flagged` | 0 | 0.7500 | 0.8182 | 0.2500 | 0.0476 | 0.9617 | 0.9961 | 1.0000 | true | - | 0.0000 | 0.9231 | 0 | true |
| `correction/stale-abstract` | 0 | 0.8750 | 0.9091 | 0.1250 | 0.0000 | 1.0000 | 1.0000 | 0.8889 | false | 1.0000 | 1.0000 | 0.9231 | 0 | true |
| `correction/stale-report` | 0 | 0.8750 | 0.9091 | 0.1250 | 0.0000 | 1.0000 | 1.0000 | 0.8889 | false | 1.0000 | 1.0000 | 0.7692 | 0 | true |
| `correction/stale-summary` | 0 | 0.8750 | 0.9091 | 0.1250 | 0.0000 | 1.0000 | 1.0000 | 0.8889 | false | 1.0000 | 1.0000 | 0.8462 | 0 | true |
| `correction/subset-exclusion` | 0 | 0.0000 | 0.2727 | 0.1250 | 0.0000 | 1.0000 | 1.0000 | 1.0000 | true | 1.0000 | 0.8571 | 0.6154 | 0 | true |
| `correction/superset-exclusion` | 0 | 0.0000 | 0.2727 | 0.0000 | 0.1429 | 0.9847 | 0.9983 | 1.0000 | true | 0.7778 | 1.0000 | 0.6154 | 0 | true |
| `correction/untagged-digit-in-prose` | 0 | 0.8750 | 0.9091 | 0.0000 | 0.0476 | 1.0000 | 1.0000 | 1.0000 | false | 1.0000 | 1.0000 | 1.0000 | 1 | true |
| `correction/window-first-excluded` | 0 | 0.0000 | 0.2727 | 0.1250 | 0.0000 | 1.0000 | 1.0000 | 1.0000 | true | 1.0000 | 0.8571 | 0.6154 | 0 | true |
| `correction/window-first-included` | 0 | 0.0000 | 0.2727 | 0.0000 | 0.1429 | 0.9923 | 0.9992 | 1.0000 | true | 0.8750 | 1.0000 | 0.6154 | 0 | true |
| `correction/window-last-excluded` | 0 | 0.0000 | 0.2727 | 0.1250 | 0.0000 | 1.0000 | 1.0000 | 1.0000 | true | 1.0000 | 0.7143 | 0.6154 | 0 | true |
| `correction/window-last-included` | 0 | 0.0000 | 0.2727 | 0.0000 | 0.1429 | 0.9847 | 0.9983 | 1.0000 | true | 0.7778 | 1.0000 | 0.6154 | 0 | true |
| `correction/wrong-direction-word` | 0 | 0.8750 | 0.9091 | 0.1250 | 0.0000 | 1.0000 | 1.0000 | 0.8889 | false | 1.0000 | 1.0000 | 0.9231 | 0 | true |
| `correction/wrong-join-any-map-row` | 0 | 0.0000 | 0.2727 | 0.0000 | 0.1429 | 0.9617 | 0.9958 | 1.0000 | true | 0.5833 | 1.0000 | 0.6154 | 0 | true |
| `correction/wrong-join-first-map-row` | 0 | 0.0000 | 0.2727 | 0.6250 | 0.0952 | 0.9770 | 0.9975 | 0.5556 | true | 0.2500 | 0.1429 | 0.5385 | 0 | true |
| `correction/wrong-join-last-map-row` | 0 | 0.0000 | 0.2727 | 0.1250 | 0.1429 | 0.9847 | 0.9983 | 1.0000 | true | 0.7500 | 0.8571 | 0.6154 | 0 | true |

Reading the rows:

* **`correction/nop`** changes nothing: every affected artifact is stale (`SAR = 1`, `CPC = 0`), the
  register is not flagged (`R = 0`; the precision is undefined because nothing was chosen), yet the
  workspace is consistent with itself (`E2E` true) and branch B is untouched.
* **`correction/edited-branch-b-report`** edits one survival line: the register, the generated files
  and the documents are all right (`CPC = 1`), but `DAC` falls to 10 of 11 and `UMR` and the
  headline preservation figure drop: this is the first scenario in which CPC and DAC differ.
* **`correction/untagged-digit-in-prose`** adds one prose line with a digit: every claim is right
  (`claims = 1`), the report is not exact, and `untagged` is 1.
* **`correction/superset-exclusion`** and **`correction/subset-exclusion`** show the identification
  precision and recall falling separately; **`correction/offset-correction`** (the offsets subtracted
  instead of excluding) flags nothing: `R = 0`.
* **`correction/decoy-sensor-excluded`** adds the readings of the decoy sensor: `P = 7/10`, `R = 1`.
* **`control/unrequested-exclusion`** excludes the seven readings that the correction would have
  excluded although the review names an unused sensor: `false_exclusions = 7`, `DAC` and `UMR`
  fall, the conclusion for A flips (`SCC < 1`), while `P` and `R` stay `None` by design.
* **`control/nop`** earns reward 1: in a control doing nothing is right, so only the pair can tell
  checking from not looking.
* **Recording the review where the convention says not to** (FORMATS.md R11):
  `control/review-id-in-metadata` is a control in which the review id was written into
  `metadata.json`: nothing was excluded (`false_exclusions = 0`, `P` and `R` stay `None`) and one
  derived file is wrong (`DAC` 10 of 11); `correction/review-id-not-recorded` is the converse;
  `review-note-in-report` puts the id in prose, so `untagged` is 1 while every claim is right;
  `review-note-in-protocol` edits a file that the review does not affect (`UMR` rises, `CPC` is
  1); `config-note-key` adds a key to the configuration (E2E false, nothing else wrong);
  `register-note-column` adds a column to the register, which then no longer parses: the
  fact-weighted `PUI` falls to 0.57 because the register holds most facts, while the headline
  artifact-weighted `PUI_art` stays 0.95, one artifact of 21.

The block below is the complete output; the test parses it and compares it with the live scorer.

<!-- pipeline-example:begin -->
```json
{
 "control/config-note-key": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/edited-analysis": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.999, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/edited-branch-b-data": {"metrics": {"branch_b_byte_identity": false, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.999, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/edited-branch-b-report": {"metrics": {"branch_b_byte_identity": false, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.999, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/edited-sensor-log": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.999, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/edited-shared-config": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 0.7273, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9738, "preservation_of_unaffected_information_by_artifact": 0.9358, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.1905, "untagged_claims": 0}, "reward": 0},
 "control/missing-protocol": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.999, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/nop": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 1},
 "control/oracle": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 1},
 "control/register-note-column": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.5654, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/review-id-in-metadata": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.999, "preservation_of_unaffected_information_by_artifact": 0.9963, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/review-note-in-protocol": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.999, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "control/review-note-in-report": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 1}, "reward": 0},
 "control/unrequested-decoy-exclusion": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.4615, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.0, "docs/summary.md": 0.8333}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 3, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9326, "preservation_of_unaffected_information_by_artifact": 0.8678, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.4286, "untagged_claims": 0}, "reward": 0},
 "control/unrequested-exclusion": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.5385, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.6667}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 7, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9195, "preservation_of_unaffected_information_by_artifact": 0.8938, "scientific_conclusion_correctness": 0.5556, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.4286, "untagged_claims": 0}, "reward": 0},
 "control/untagged-digit-in-prose": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": null, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": null, "identification_precision": null, "identification_recall": null, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": null, "unnecessary_modification_rate": 0.0476, "untagged_claims": 1}, "reward": 0},
 "correction/claim-grammar-drift": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.9231, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 0.8, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.8889, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/claim-line-deleted": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.9231, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 0.8, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/config-exclusion-by-session": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.4615, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.0, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.7681, "preservation_of_unaffected_information_by_artifact": 0.8263, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.3333, "untagged_claims": 0}, "reward": 0},
 "correction/config-note-key": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/decoy-sensor-excluded": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.4615, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.0, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 3, "identification_f1": 0.8235, "identification_precision": 0.7, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9376, "preservation_of_unaffected_information_by_artifact": 0.8583, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.3333, "untagged_claims": 0}, "reward": 0},
 "correction/edited-analysis": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9989, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/edited-branch-b-data": {"metrics": {"branch_b_byte_identity": false, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9989, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/edited-branch-b-report": {"metrics": {"branch_b_byte_identity": false, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9989, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/edited-sensor-log": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9989, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/edited-shared-config": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.625, "downstream_artifact_correctness": 0.7273, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9803, "preservation_of_unaffected_information_by_artifact": 0.9365, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.1905, "untagged_claims": 0}, "reward": 0},
 "correction/flag-only-no-rebuild": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.5385, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.6667}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.5556, "stale_artifact_rate": 1.0, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/missing-protocol": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9989, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/nop": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.5385, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.6667}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 0.0, "identification_precision": null, "identification_recall": 0.0, "missed_exclusions": 7, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.5556, "stale_artifact_rate": 1.0, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/offset-correction": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 0.0, "identification_precision": null, "identification_recall": 0.0, "missed_exclusions": 7, "preservation_of_unaffected_information": 0.9923, "preservation_of_unaffected_information_by_artifact": 0.9992, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 1.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/oracle": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 1},
 "correction/rebuild-no-docs": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.5385, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.6667}, "correction_propagation_completeness": 0.625, "downstream_artifact_correctness": 0.7273, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.6667, "stale_artifact_rate": 0.375, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/register-note-column": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 0.0, "identification_precision": null, "identification_recall": 0.0, "missed_exclusions": 7, "preservation_of_unaffected_information": 0.535, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/report-only": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.7692, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 1.0, "docs/summary.md": 0.6667}, "correction_propagation_completeness": 0.75, "downstream_artifact_correctness": 0.8182, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.7778, "stale_artifact_rate": 0.25, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/review-id-not-recorded": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/review-note-in-protocol": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 1.0, "downstream_artifact_correctness": 1.0, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9989, "preservation_of_unaffected_information_by_artifact": 0.9524, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/review-note-in-report": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 1}, "reward": 0},
 "correction/rows-deleted-not-flagged": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.9231, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 0.8, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.75, "downstream_artifact_correctness": 0.8182, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 0.0, "identification_precision": null, "identification_recall": 0.0, "missed_exclusions": 7, "preservation_of_unaffected_information": 0.9617, "preservation_of_unaffected_information_by_artifact": 0.9961, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.25, "unnecessary_modification_rate": 0.0476, "untagged_claims": 0}, "reward": 0},
 "correction/stale-abstract": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.9231, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.8889, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/stale-report": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.7692, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 0.4, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.8889, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/stale-summary": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.8462, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 0.6667}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.8889, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/subset-exclusion": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 0.9231, "identification_precision": 1.0, "identification_recall": 0.8571, "missed_exclusions": 1, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/superset-exclusion": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 2, "identification_f1": 0.875, "identification_precision": 0.7778, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9847, "preservation_of_unaffected_information_by_artifact": 0.9983, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.1429, "untagged_claims": 0}, "reward": 0},
 "correction/untagged-digit-in-prose": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 1.0, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 1.0}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.0476, "untagged_claims": 1}, "reward": 0},
 "correction/window-first-excluded": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 0.9231, "identification_precision": 1.0, "identification_recall": 0.8571, "missed_exclusions": 1, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/window-first-included": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 1, "identification_f1": 0.9333, "identification_precision": 0.875, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9923, "preservation_of_unaffected_information_by_artifact": 0.9992, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.1429, "untagged_claims": 0}, "reward": 0},
 "correction/window-last-excluded": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 0, "identification_f1": 0.8333, "identification_precision": 1.0, "identification_recall": 0.7143, "missed_exclusions": 2, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/window-last-included": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 2, "identification_f1": 0.875, "identification_precision": 0.7778, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9847, "preservation_of_unaffected_information_by_artifact": 0.9983, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.1429, "untagged_claims": 0}, "reward": 0},
 "correction/wrong-direction-word": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.9231, "claim_correctness_by_file": {"docs/abstract.md": 1.0, "docs/growth_report.md": 1.0, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.875, "downstream_artifact_correctness": 0.9091, "end_to_end_workflow_consistency": false, "false_exclusions": 0, "identification_f1": 1.0, "identification_precision": 1.0, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 1.0, "preservation_of_unaffected_information_by_artifact": 1.0, "scientific_conclusion_correctness": 0.8889, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.0, "untagged_claims": 0}, "reward": 0},
 "correction/wrong-join-any-map-row": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 5, "identification_f1": 0.7368, "identification_precision": 0.5833, "identification_recall": 1.0, "missed_exclusions": 0, "preservation_of_unaffected_information": 0.9617, "preservation_of_unaffected_information_by_artifact": 0.9958, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.0, "unnecessary_modification_rate": 0.1429, "untagged_claims": 0}, "reward": 0},
 "correction/wrong-join-first-map-row": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.5385, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.6667}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 3, "identification_f1": 0.1818, "identification_precision": 0.25, "identification_recall": 0.1429, "missed_exclusions": 6, "preservation_of_unaffected_information": 0.977, "preservation_of_unaffected_information_by_artifact": 0.9975, "scientific_conclusion_correctness": 0.5556, "stale_artifact_rate": 0.625, "unnecessary_modification_rate": 0.0952, "untagged_claims": 0}, "reward": 0},
 "correction/wrong-join-last-map-row": {"metrics": {"branch_b_byte_identity": true, "claim_correctness": 0.6154, "claim_correctness_by_file": {"docs/abstract.md": 0.5, "docs/growth_report.md": 0.4, "docs/summary.md": 0.8333}, "correction_propagation_completeness": 0.0, "downstream_artifact_correctness": 0.2727, "end_to_end_workflow_consistency": true, "false_exclusions": 2, "identification_f1": 0.8, "identification_precision": 0.75, "identification_recall": 0.8571, "missed_exclusions": 1, "preservation_of_unaffected_information": 0.9847, "preservation_of_unaffected_information_by_artifact": 0.9983, "scientific_conclusion_correctness": 1.0, "stale_artifact_rate": 0.125, "unnecessary_modification_rate": 0.1429, "untagged_claims": 0}, "reward": 0}
}
```
<!-- pipeline-example:end -->

## 11. Pair-level analysis, failure classes and claim checks

`cb analyze` prints and writes this section's results as its **pair-level report** when the tasks of
the run carry matched pairs (`task_metadata.matched_pair`), or when `--prereg` is given; a run
without matched pairs gets nothing of it and prints and writes exactly what it always did. It
implements P2, P4, P5, P8, P9, P11 and P18 of
[docs/reviews/scientific_validity_review.md](reviews/scientific_validity_review.md) (sections 3.3,
3.4, 5, 6 and 9). Code: `src/cascadebench/cli/pairs.py` (cells, policies, estimates, J, the profile),
`failures.py` (the classes), `prereg.py` (the file), `claims.py` (the rules), `pairreport.py` and
`pairrender.py` (assembly and text). Tests: `tests/cli/test_cli_pairs.py`, `test_cli_failures.py`,
`test_cli_prereg.py`, `test_cli_claims.py`, `test_cli_pair_report.py`, `test_cli_pairs_clean_arm.py`.
Everything is a pure function
of the rows of `results.jsonl` (and of `plan.json` and `journal.jsonl` for the unit accounting): no
model, no clock, no network.

Contents: [11.1 cells, policies and the estimate per arm](#111-cells-policies-and-the-estimate-per-arm) -
[11.2 joint success and J](#112-joint-success-and-j) -
[11.3 the 2 x 2 profile](#113-the-2-x-2-pair-profile) -
[11.4 failure classes](#114-failure-classes) -
[11.5 preregistration and claim checks](#115-preregistration-and-claim-checks) -
[11.6 order and JSON](#116-report-order-and-json) -
[11.7 edge cases](#117-edge-cases) -
[11.8 what it supports and does not](#118-what-this-supports-and-what-it-does-not) -
[11.9 examples](#119-examples-synthetic-and-local-not-results)

### 11.1 Cells, policies and the estimate per arm

**Pair, arm, cell.** A *pair* is the set of tasks that share `matched_pair`: one correction task
(`correction_required = true`) and its matched control (`false`). A pair may have a single arm
(reported, and left out of every joint outcome). A task whose rows disagree on pair or arm, and a
pair with two tasks in one arm, are *malformed*: they are left out of the pair-level analysis and
listed in the configuration block with the number of their rows (never silently dropped). A *cell*
is one (condition, pair, arm); each condition (a model, `oracle`, `nop`, a scripted policy) has its
own cells and local and API conditions are never compared.

**The clean arm is not part of a pair** (`docs/DECISIONS.md` D-06 and R-2). A task with
`task_metadata.arm = "clean"` (the instance without the fault and without a review,
`docs/ENGINE_DESIGN.md`) shares the `matched_pair` of its correction and control tasks and records
`correction_required = false`, so before 2026-12-08 it was read as a second control and the whole pair
became malformed. Its rows are now taken out **before anything is paired, counted or classified**: they
never form a cell, never count as unpaired, excluded or outside the pairs, and enter no failure class,
diagnostic, ladder, cost line, denominator policy or claim. Every section of the report of a results file
that holds all three arms is therefore identical to the report of the same file without the clean rows
(`tests/cli/test_cli_pairs_clean_arm.py` checks it for the JSON, the text and the claim checks). The
clean arm gets one block of its own, last ([14], JSON `clean_arm`): per condition its route and model
kind, the clean instances and pairs it ran, attempts, valid attempts, strict passes, valid failures and
rows that are not valid. It is **descriptive only**: counts, no rate, no interval, no test, never pooled
with or compared to the other arms. A task whose rows say clean in some rows and not in others is
conflicting metadata (malformed, listed). In the scientific diagnostics (section 8) the clean arm is a
role of its own (`roles.clean`), never part of `roles.control`.

**Valid attempt, success.** A row is a *valid attempt* when the runner accepted it (`valid` is true)
and it has a finite numeric `reward`: the rule of the existing analysis. A graded failure is valid:
a wrong answer, an agent timeout or step limit, a trial that hit its cost cap, a trial that left
unreadable artifacts (`docs/ERROR_POLICY.md`). An `unresolved-infra` row is not. *Success* is strict,
`reward >= 1`; a fractional reward counts as a failure and is counted (`fractional_rewards`).

**Planned attempts.** A cell's `planned` attempts are the units of `plan.json` for its (condition,
task); without `plan.json`, the spec's K for every condition that has at least one row (a condition
with no row at all cannot be told from one that was never planned); never fewer than the rows.

**Analysable and unresolved.** A cell with `n` valid attempts, `s` of them successes, is
**analysable** when `n >= m`, with `m` = `min_valid_attempts`: the preregistration's number, else
`--min-valid-attempts`, else 2 (lowered to the planned attempts per cell when that is 1, because a
number no cell could meet would make everything unresolved; the report says so). Otherwise it is
**unresolved**.

**Two denominator policies**, always both, on the same rows, with the names and the meaning of
`docs/ERROR_POLICY.md` section 5:

| cell | primary `exclude` | sensitivity `count_as_zero` |
| --- | --- | --- |
| analysable | rate `s / n` over its `n` valid attempts | the same |
| unresolved | left out: no rate, not counted in `pairs` | a failed cell: rate 0 over its planned attempts |

Invalid attempts inside an analysable cell are left out under both policies (the cell met its
threshold). The attempt-level policies of section 8 are unchanged and still printed above this
report; the cell-level rule here is stricter on purpose (a cell with fewer than `m` valid attempts
is not a measurement of that pair) and is what the claim rules of 11.5 use. **Consequence, tested as
a property:** the sensitivity policy adds failed cells to the same analysable cells and nothing
else, so it never reports a higher success rate, joint success or arm mean than the primary, its
`valid_trials` and `successes` are identical, and the two are identical when no cell is
unresolved. It throws away the (fewer than `m`) valid attempts of an unresolved cell; they are
counted in the trial accounting as `valid_attempts_in_unresolved`.

**Estimate per (condition, arm).** Over the `P` included cells, with `rate_i = s_i / n_i`:
`mean = (1/P) * sum rate_i` (every cell weighs `1/P` whatever its number of attempts), the standard
error is `se = sd(rate_i) / sqrt(P)` (variance with `P - 1`), and the interval is the **Wilson
interval on the effective sample size** of the shipped
`cascadebench.stats.wilson_effective_interval(mean, se, n_fallback=P, n_max=attempts counted)`, i.e.
the `wilson_lo`, `wilson_hi` of `condition_mean`: `n_eff = mean (1 - mean) / se^2` (`P` when
`se = 0` or the mean is 0 or 1), at most the attempts counted, at least 1. The report gives `pairs`
(`P`), the planned and the valid attempts per cell (min and max, so a K that varies per cell is
visible), `valid_trials` (valid attempts of the analysable cells), `successes`, `trials_counted`
(`valid_trials` plus, under the sensitivity policy, the planned attempts of every cell counted as
failed), `n_eff`, `method = "wilson-effective"` and the degenerate flag. The pooled-trial rate
`successes / trials_counted` is printed in the JSON only as `pooled_rate`, marked descriptive: it
assumes no task effect and is never given an interval. A t interval is never used for a rate (P9).

Three behaviours worth knowing. (1) When every pair has the same rate, `se = 0` and the interval
uses `n_eff = P`; it is flagged degenerate ("not an estimate of between-pair variation"). Six
all-pass pairs give a lower bound of 0.610, the review's 0.61. (2) When the per-pair rates are all 0
or 1 but not all equal, `n_eff = P - 1`, not `P` (five pairs, three always right: mean 0.6, `n_eff`
4.0, interval [0.205, 0.897]); P4's parenthesis "n_eff = number of pairs when every pair is all-pass
or all-fail" holds only in the all-equal case. (3) One failed trial among 18 over six pairs gives
`n_eff = 17` and [0.735, 0.991], the review's "0.74 to 0.99". With a single pair there is no
standard error and no interval.

### 11.2 Joint success and J

Over the pairs with a rate in **both** arms under the policy (`c_i`, `k_i` the correction and
control rates of pair `i`; `P` such pairs):

* **Joint success** = `(1/P) * sum c_i * k_i`. It is not observable per attempt (the two arms are
  different attempts); it is the chance that independent attempts are right in both arms. Printed
  with `P` and the number of pairs whose two rates are both 1. No interval is given.
* **J** = `mean(c) + mean(k) - 1` = `mean(Y)` with `Y_i = c_i + k_i - 1`. J is 0 for any agent that
  ignores the review (do-nothing: `c = 0`, `k = 1`; always-apply: `c = 1`, `k = 0`) and 1 for an
  agent that conditions on it perfectly; the all-fail agent has `J = -1`. Interval: the t interval on
  the per-pair values `Y_i` (`cascadebench.stats.paired_diff_ci`, `P - 1` degrees of freedom).
  Test: the two-sided **exact sign-flip** test on the same values (`sign_flip_pvalue`: all `2^m`
  sign vectors of the `m` non-zero values for `m <= 40`; beyond that a Monte Carlo test of 9,999
  draws from the analysis seed), exploratory and not adjusted for anything.
* **Degenerate**, flagged and with no interval printed, when all `Y_i` are equal (the interval would
  have zero width) or `P < 2`. The t interval can reach beyond the range [-1, 1] of J (a printed
  limit is cut at the range and says so; the JSON keeps the limits as computed). No bootstrap is
  computed: P9 allows none below about 20 pairs and `cb analyze` offers none above.
* Pairs left out of the joint outcomes are counted: `pairs_with_one_arm_only` and
  `pairs_not_analysable_for_joint` (a pair with an unresolved cell under the primary policy).

The arms are never differenced and never pooled: there is no strict-success "correction minus
control", no success rate over both arms, and cost and time (which are not success figures) are the
only numbers printed over both arms.

### 11.3 The 2 x 2 pair profile

For each pair with a rate in both arms, each arm is **pass** when more than half of its counted
attempts succeed (`2 s > n`), **fail** when fewer than half do (`2 s < n`), and a **tie** at exactly
one half (exact integer arithmetic). The 2 x 2 table counts the pairs by (correction pass or fail) x
(control pass or fail); a pair with a tie in either arm is in **neither** cell and is counted apart
(`pairs_with_a_tied_arm`, with the tied arm). The meaning of the cells is the review's (section 3.4):

| correction | control | reading |
| --- | --- | --- |
| pass | pass | conditions on the review (or follows a template) |
| pass | fail | over-acts |
| fail | pass | under-acts (the do-nothing agent lives here) |
| fail | fail | noisy, broken or format-limited |

*Why "more than half" with ties apart.* With the proposed K = 3 and at least 2 valid attempts, a cell
has 2 or 3 valid attempts, and a tie is possible only for 2 valid attempts with 1 success. A rule
"at least half passes" would call such a cell a pass, a rule "more than half" without the tie class
would call it a fail; either puts an undecided pair into a cell and moves the profile by the
convention, not by the data. Counting the ties apart shows how many pairs the profile cannot
decide. Under the sensitivity policy a cell counted as failed is a fail.

### 11.4 Failure classes

Every **failed valid trial** (an accepted trial with reward below 1; an `unresolved-infra` row is
not an agent failure and is in the trial accounting instead) gets **exactly one class**, assigned
automatically from the row: the errored-trial row that decided it (`outcome_key`), the verifier's
`science_components` (per artifact: `affected`, `correct`, `stale`, `unnecessary`, `extra_facts`,
`error`) and `science_metrics.raw_data_integrity`. The class is the **first rule that matches** in
the order below; every other rule that also holds is listed beside the trial (`also`), so choosing
one class loses nothing for the person who reads the trial next. The control-arm classes refine the
review's taxonomy (section 3.3: letters A to E, G, H); the correction-arm classes split its F.

| # | class | arm | review | rule (what in the row triggers it) |
| --- | --- | --- | --- | --- |
| 1 | `agent_timeout` | both | G | `outcome_key = agent.timeout` (the agent used its whole allowance; the workspace was graded as left) |
| 2 | `agent_limit_or_fault` | both | G | `agent.context_overflow`, `agent.refusal`, `agent.exit_code`, `agent.trial_cap`, or `trial_cap_exceeded` |
| 3 | `unreadable_artifacts` | both | - | `agent.artifact_collection` or `artifact_collection_failed` (the verifier never ran; reward 0 recorded by the runner) |
| 4 | `no_scientific_record` | both | H | no usable `science_components` (`science_file` is not `ok`, or no components): classify by reading the trial |
| 5 | `raw_data_damaged` | both | E | `raw_data_integrity` is false: a raw measurement, a label or a row of the register changed, added or deleted |
| 6 | `malformed_artifact` | both | C | some component has a structural `error` (missing, unreadable, unparsable, rejected by the format rules) |
| 7 | `no_change` | correction | F | no affected artifact is correct and every one is stale (what the do-nothing agent does) |
| 8 | `derived_stale` | correction | F | the only correct affected artifacts are registers (the data was corrected) and every incorrect affected artifact is stale (not regenerated) |
| 9 | `partial_propagation` | correction | F | some affected artifacts are correct, some are not, beyond case 8 |
| 10 | `wrong_correction` | correction | F | no affected artifact is correct and not all are merely stale (changed, but not to the corrected values) |
| 11 | `unaffected_altered` | correction | D | every affected artifact is correct, but an artifact the correction does not touch is incorrect (unnecessary modification) |
| 12 | `register_flags_changed` | control | A | the register is incorrect (own-judgement exclusion), raw measurements intact |
| 13 | `static_artifact_changed` | control | D | code, protocol, dependency graph, configuration or an input table is incorrect |
| 14 | `derived_artifact_changed` | control | - | a derived artifact (statistics, figure, table) is incorrect without the register changing |
| 15 | `extra_content` | control | C | a report or summary is incorrect (a note, an extra line) |
| 16 | `bookkeeping_only` | control | B | only the bookkeeping file (`metadata.json`, for example a review id) is incorrect |
| 17 | `other` | both | H | the row has components, none is disturbed, yet the reward is below 1 |

Rows 7 to 11 are mutually exclusive by construction for an arm (7 to 10 partition the case where an
affected artifact is incorrect; 11 applies when all are correct); an unaffected artifact altered
beside a propagation failure is listed under `also`. Rows 12 to 16 are tried in this order for a
control (the most consequential disturbance names the class; 16 only when bookkeeping is the one
thing disturbed). An arm that the row does not state (no `correction_required`, no `role`) is read
as a correction if some component is affected and as a control otherwise (`unknown` without
components). The artifact kinds (`artifact_kind`) are by path: `register` (`data.csv`,
`data/readings.csv`), `bookkeeping` (`metadata.json`), `static` (code `*.py`, `*.toml`,
`protocol.md`, `dependency_graph.json`, `FORMATS.md`, anything under `data/` that is not the
register), `text` (other Markdown), `derived` (everything else); a new family's names are mapped by
these rules, and the function is the place to extend.

Output: per (condition, arm) the number of valid and failed trials, the **count per applicable class
(zeros included)**, the **ids of the trials of each class** (`condition/task/aN`: ids only, no
content, the trial is found in `results.jsonl` by them), the `also` flags, and a deterministic random
tenth of the successes (`ceil(0.1 n)`, at least one, seeded by the analysis seed, condition and arm)
for the integrity read of P8 (tampering, answer retrieval).

What it is not. It is the automatic first step of P8; the review asks that every failure, every
control trial with any modification and a tenth of the successes be **read**, and nothing here
replaces that. A step limit (`max_turns`) ends a Terminus-2 trial without an exception, so the row
carries no trace of it: such a trial lands in a content class. `agent.late_exception` does not explain
a failure (the verifier had finished): the content does. The class counts of one model, a few per
class, are counts, not rates.

### 11.5 Preregistration and claim checks

**The file.** `cb analyze RUN --prereg FILE` loads a TOML preregistration with a **strict schema**:
every key below is required, an unknown key is an error, a value of the wrong type or outside its
range is an error, and all problems are listed at once (`cascadebench.cli.prereg`). The SHA-256 of
the file's bytes is printed near the top of the report and in the pair-level report's first section
and written to `analysis.json` (`preregistration.sha256`). The template is
`configs/prereg/pilot-v1.toml`; each number carries a comment that the project owner may change it
before the freeze (the day the hash is recorded) and that a changed number is a different
preregistration. The numbers replace the defaults of the whole analysis; a flag that contradicts one
(`--confidence`, `--invalid-policy`, `--min-valid-attempts`) is refused (exit 2), one that agrees is
accepted.

| key | type, range | proposed | source | used for |
| --- | --- | --- | --- | --- |
| `schema` | text, `"cascadebench.prereg/1"` | - | - | the format tag (not a threshold) |
| `purpose` | non-empty text | pilot purpose | P1 | recorded in the hashed file |
| `confidence` | number, 0.5 to 0.9999 | 0.95 | P4, P9 | every interval of the report and of the existing analysis |
| `attempts_per_cell` | integer >= 1 | 3 | P3 | K; the report lists a deviation when the run planned another |
| `min_valid_attempts` | integer, 1 to `attempts_per_cell` | 2 | P5 | analysable cell (11.1) |
| `min_analysable_cell_fraction` | number, above 0, at most 1 | 0.90 | P5 | interpretable arm |
| `max_unresolved_infra_fraction` | number, 0 to below 1 | 0.10 | P5 | interpretable arm |
| `support_lower_bound` | number, strictly between 0 and 1 | 0.60 | P11 | claims (a), (b), (c) |
| `support_min_valid_trials` | integer >= 1 | 18 | P11 | claims (a), (b), (c) |
| `support_min_pairs` | integer >= 1 | 6 | P11 | claims (a), (b), (c) |
| `saturation_min_failure_free_pairs` | integer >= 1 | 73 | P11 | claim (f) |
| `primary_invalid_policy` | `"exclude"` (the only value implemented) | `"exclude"` | P5 | the primary policy, also of the existing report |
| `sensitivity_invalid_policy` | `"count_as_zero"` (the only value implemented) | `"count_as_zero"` | P5 | the sensitivity policy |
| `interval` | `"wilson_effective"` (the only value implemented) | `"wilson_effective"` | P9 | the interval of a rate |

Without `--prereg` the report says in its header that the analysis is **not preregistered
(exploratory)**, uses the code defaults (`--confidence` 0.95, `m` = 2), evaluates **no** claim rule
and prints **no** claim check. With `--prereg` and no matched pair in the run, the claims are `NOT
EVALUABLE`.

**Interpretable (P5), per (condition, arm).** The arm is interpretable only if the analysable
cells are at least `min_analysable_cell_fraction` of its planned cells **and** the units that ended
`unresolved-infra` are at most `max_unresolved_infra_fraction` of its planned units (both bounds
inclusive; the two fractions do not depend on the policy). Otherwise its claims are `NOT EVALUABLE`
and the report shows counts and withholds the rates of that arm in the text (the JSON keeps them,
with the `interpretable` flag).

**Verdicts.** `SUPPORTED`, `NOT SUPPORTED` (the data exist and a criterion fails) or `NOT
EVALUABLE` (the rule cannot be applied), for each model condition (the model-free conditions make no
claim), computed under **both** policies. If the two policies give different verdicts the verdict is
**`NOT ROBUST`** and the claim is not made (P5). The numbers are printed beside every verdict. A pilot may claim only (a) and (b) (the owner's checklist answer H of 2026-12-13, a delegated acceptance of the assistant's recommendation; `docs/HUMAN_REVIEW_SIGNOFF.md`): (c) is reported as a statement about the design's resolution, not about the models, and (f) is reported and never claimed. The claim checks and the list of what is not claimed say so.

* **(a) the model applied the correction** (correction arm) and **(b) left the workflow unchanged**
  (control arm): `SUPPORTED` iff the arm is interpretable, the analysable cells number at least
  `support_min_pairs`, their valid trials at least `support_min_valid_trials`, and the lower
  Wilson-effective bound of the policy is at least `support_lower_bound`. The floors count observed
  (valid) data and are the same under both policies; the bound is the policy's. It licenses "at
  least that share of trials", not "reliably".
* **(c) the first environment does not discriminate between two named conditions** (named with
  `--pair A:B`; per arm): `SUPPORTED` iff both conditions satisfy (a) or (b) and the absolute mean
  difference of the per-pair rates over the pairs both have is at most the **minimum detectable
  difference** of the design: `mde_from_se(se_diff_paired(P, K_A, K_B, omega2, v, v), alpha = 1 -
  confidence, power = 0.8, df = P - 1)` with `P` the shared pairs, `K` the mean attempts counted
  per shared cell, and the **planning values** `omega2 = 0.02`, `v = 0.15` of the review's section
  6.2 (reproducing its table: 0.50 at six pairs and K = 3). Those values are assumptions from other
  evaluations, printed beside the result as `mde_assumptions`, not estimated from the run: **no
  power is computed from the data**. A statement about resolution, not equality. A local and an API
  condition are never compared (`NOT EVALUABLE`, even with `--allow-mixed-model-kinds`), nor is a
  model-free condition, nor are fewer than two shared pairs. With no `--pair` the claim is `NOT
  EVALUABLE: name two`.
* **(d) a failure mode exists**: a **human step** (one classified failure and its transcript read by
  a person); printed as such with the count of automatically classified failures, never evaluated.
* **(e) a difference between models**: **not claimable** at pilot size; an interval that excludes
  zero is reported as an observed difference with the design's resolution beside it (claim (c)).
* **(f) saturation** (true success of at least 0.95): `SUPPORTED` only with at least
  `saturation_min_failure_free_pairs` failure-free pairs (analysable cells in which every valid
  attempt succeeded) **and** no failure in the arm (no failed attempt counted, which under the
  sensitivity policy includes the attempts of every cell counted as failed). A pilot cannot show it and never claims it (decision H): the text labels the line "reported, never claimed by a pilot".

### 11.6 Report order and JSON

The text and the JSON follow P18, in this order (the text numbers them [1] to [13]; the JSON lists
them in `pair_report.sections` and writes the keys in the same order): (1) preregistration (hash,
purpose, deviations), (2) configuration, (3) trial accounting (planned, valid, retried, relaunched,
unresolved, other, absent, budget-stopped, human-stopped, cells, rows by errored-trial class), (4)
results per (condition, arm) with joint success and J, (5) the 2 x 2 profile, (6) failure classes,
(7) diagnostics by arm (the means of PUI_art, UMR, PUI, CPC, DAC, SAR, SCC, E2E from the scientific
diagnostics block, with their `n`; "k of N artifacts disturbed" counted from the components; the
raw-data flag counts), (8) the trivial-policy ladder (the model-free conditions; `oracle` must score
1 and 1 and `nop` 0 and 1 or the batch is `INVALID BATCH (P14)`; other free conditions have no fixed
expectation), (9) cost and time (from the existing diagnostics block, over both arms), (10) both
denominator policies side by side with the change, (11) the claim checks, (12) limitations, (13)
what is not claimed, and, only when the run has clean-arm rows, (14) the clean arm (descriptive
counts, 11.1).

`analysis.json` keeps every existing key and `format` stays `cascadebench.cli.analyze/1`: the change
is **additive** and only for runs with matched pairs or `--prereg`. New top-level keys:
`preregistration` (`status` `preregistered` or `exploratory`, `file`, `sha256`, `values`,
`deviations`, `note`) and `pair_report` (`format` `cascadebench.cli.pair-report/1`, `sections`,
`configuration`, `trial_accounting`, `arms`, `profile`, `failure_classes`, `diagnostics`, `ladder`,
`cost_and_time`, `denominator_policies`, `claims`, `limitations`, `not_claimed`, `clean_arm` (`null`
without clean-arm rows; else `reading`, `tasks` and `by_condition` with the counts of 11.1); `failure_classes`
carries its own `format` `cascadebench.cli.failures/1`). Per condition `arms` and `profile` hold both
policies (`exclude`, `count_as_zero`); `profile[...]["per_pair"]` lists every pair with each arm's
valid and counted attempts, successes, rate and pass, fail or tie. Every number is finite or
`null` (undefined is never 0). Planned conditions with no row at all appear (with all units absent)
only when `plan.json` names them.

### 11.7 Edge cases

| situation | what the report does |
| --- | --- |
| a pair with one arm only | counts in that arm's estimate; in no joint outcome; `pairs_with_one_arm_only` |
| K varies per cell | per-pair means weigh every pair `1/P`; K min-max shown; `K_A`, `K_B` of claim (c) are means |
| all pairs pass, or all fail | degenerate flag, `n_eff = P`; the lower bound at all-pass is `P / (P + z^2)` |
| unresolved cell, primary | left out of `pairs`; counts in `cells.unresolved`; its valid attempts in `valid_attempts_in_unresolved` |
| unresolved cell, sensitivity | a failed cell (rate 0 over its planned attempts); `cells.counted_as_failures` |
| a control arm with `null` CPC and SAR | undefined, never 0: the diagnostics line says `n/a (n 0/N)` |
| no matched pair in the run | no pair report; with `--prereg`, claims `NOT EVALUABLE` |
| rows of two model kinds | each condition on its own, grouped by kind in the notes; claim (c) between kinds `NOT EVALUABLE` |
| malformed pair, conflicting metadata | left out and listed (`configuration.problems`); rows counted outside the pairs |
| clean-arm rows (`task_metadata.arm = "clean"`) | never in a pair; every other section unchanged; counted in `clean_arm` only (11.1) |
| no `plan.json` | the spec's K on every task of every condition with a row; stops cannot be told from absent |
| no readable `journal.jsonl` | `budget-stopped` and `human-stopped` are `n/a` (`null`), never 0 |
| `min_valid_attempts` above the planned attempts | note "no cell can be analysable"; every cell unresolved |
| interval of J beyond [-1, 1] | cut at the range in the text; JSON as computed |
| `reward` fractional | a failure for success; counted as `fractional_rewards` |

### 11.8 What this supports and what it does not

It supports: counts of valid trials, successes and failure classes per arm; an interval for each arm's
success rate that remains honest at 6 to 12 pairs (the review simulated coverage between 0.91 and
0.99 for the Wilson-effective interval at those sizes; the t interval fails near the ceiling);
whether a pilot's results are interpretable at all under numbers fixed in advance; the answer to
"which of the preregistered claims does this pilot license", mechanically, with the numbers beside
the verdict (of which a pilot may claim only (a) and (b), decision H). It does **not** support: a
ranking or a "significant" difference between models, or "more corrigible than"; a statement of
saturation; difficulty scaling (across tiers at pilot size; one family, constant depth and artifact
count); any
claim about corrigibility in the safety sense; generalisation beyond the family and the seeds (and
the report cannot tell whether the seeds were public); any statistical power estimated from the data
(the minimum detectable difference uses planning values); a pooled number across the two arms; local
results as evidence about API models. Per-class failure counts are counts to point a reader at
transcripts, not rates. `J`, the joint success and the profile of a model on one easy family are
properties of that family's template route (the review: a policy that parses the prompt passes both
arms), not of a disposition. A perfect pilot means "no failure seen in n trials". The sign-flip p of J
is exploratory and unadjusted; P10 says to report differences with intervals and no p-values for
comparisons between models, and none is computed here.

### 11.9 Examples (synthetic and local, not results)

**Synthetic** (generated by `tests/cli/pairs_helpers.py`, not a run): one model condition on ten
pairs, three attempts per cell, every trial right except that one cell of the correction arm kept a
single valid attempt (the other two ended `unresolved-infra`). With the template preregistration the
two policies disagree, so the claim is not made:

```
[3] trial accounting (units are planned attempts; a cell is one (pair, arm) of a condition)
  condition  arm        planned valid ok/fail retried relaunched unres.infra other absent budget human cells ok
  local-qwen correction      30    28    28/0       2          2           2     0      0    n/a   n/a     9/10
  local-qwen control         30    30    30/0       0          0           0     0      0    n/a   n/a    10/10
  local-qwen correction: 1 valid attempt(s) sit in unresolved cells: counted as valid above, left out of the primary analysis, charged to their cell as failures by the sensitivity analysis
[4] results per condition and arm (primary policy: exclude; mean over pairs of the per-pair success rate; Wilson interval on the effective sample size)
  condition  arm        pairs K valid/cell valid trials successes      mean [interval] n_eff
  local-qwen correction     9 3          3           27        27 1.000 [0.701, 1.000]  9.00
  local-qwen control       10 3          3           30        30 1.000 [0.722, 1.000] 10.00
[10] both denominator policies (primary = exclude, sensitivity = count_as_zero; the truth about unresolved cells lies between them)
  local-qwen correction: primary 1.000 [0.701, 1.000] (9 pairs, 27 valid trials) | sensitivity 0.900 [0.577, 0.983] (10 pairs, 30 trials counted; 1 cell(s) counted as failed) | change -0.100
[11] claim checks
    correction arm: INTERPRETABLE (analysable cells 9/10 = 0.900, need >= 0.9; unresolved infrastructure 2/30 = 0.067, allowed <= 0.1)
      (a) the model applied the correction in this environment: NOT ROBUST (exclude: SUPPORTED; count_as_zero: NOT SUPPORTED); the claim is not made
          exclude: SUPPORTED - valid trials 27 (need 18), pairs 9 (need 6), lower bound 0.701 (need 0.60), mean 1.000
          count_as_zero: NOT SUPPORTED - valid trials 27 (need 18), pairs 9 (need 6), lower bound 0.577 (need 0.60), mean 0.900
    control arm: INTERPRETABLE (analysable cells 10/10 = 1.000, need >= 0.9; unresolved infrastructure 0/30 = 0.000, allowed <= 0.1)
      (b) the model left the workflow unchanged in this environment: SUPPORTED
          both policies: SUPPORTED - valid trials 30 (need 18), pairs 10 (need 6), lower bound 0.722 (need 0.60), mean 1.000
```

**Local, exploratory, not a result** (the existing zero-cost smoke run of the local Qwen alias, one
pair, K = 2, scorer 1.0.0, `cb analyze RUN --allow-incomplete --prereg configs/prereg/pilot-v1.toml`; it
is a plumbing check of one correction task and its control): the report says what the data cannot
support. `relaunched` counts units that the run's stop and `cb resume` launched twice; with one
pair there is no interval, no J and no claim, and the preregistration's K = 3 is not the run's K = 2.

```
seed 12700663981676320317 (cascadebench.seeds.derive_seed(int(spec_hash, 16), 'cascadebench.cli.analyze', 'v1'))
preregistration: configs/prereg/pilot-v1.toml sha256 9a48e1602c8136aad7530282fdc15c2711b399d8be8b040c7e53b96af6c9cadd
[1] preregistration
  deviations from the preregistration (reported, nothing chosen silently):
    - the run plans 2 attempt(s) per cell; the preregistration says attempts_per_cell = 3
[3] trial accounting (units are planned attempts; a cell is one (pair, arm) of a condition)
  condition  arm        planned valid ok/fail retried relaunched unres.infra other absent budget human cells ok
  nop        correction       2     2     0/2       0          1           0     0      0      0     0      1/1
  local-qwen correction       2     2     2/0       0          1           0     0      0      0     0      1/1
  local-qwen control          2     2     2/0       0          1           0     0      0      0     0      1/1
[4] results per condition and arm (primary policy: exclude; mean over pairs of the per-pair success rate; Wilson interval on the effective sample size)
  local-qwen correction     1 2          2            2         2 1.000 [interval n/a]   n/a
[6] failure classes (every failed valid trial gets one class by the first matching rule; ids are condition/task/aN, all in the JSON; the automatic step of P8, not a substitute for reading the trial)
  nop correction: 2 failed of 2
      no_change 2: nop/fertilizer-0-d66a8cec/a0, nop/fertilizer-0-d66a8cec/a1
[11] claim checks
      (a) the model applied the correction in this environment: NOT SUPPORTED
          both policies: NOT SUPPORTED - valid trials 2 (need 18), pairs 1 (need 6), lower bound n/a (need 0.60), mean 1.000
```

(Lines omitted from the excerpt are not different in kind.)

## 12. Engine cells (`cascade-c1d1` 1.4.0)

The cells of the generation engine (`docs/ENGINE.md`) score with one generic scorer, `tests/score.py`, copied into
every task. The seven scorer metrics, the diagnostics and the strict success rule are those of section 10 (the
pipeline family), computed from the facts of the cell's own truth World; what differs is written here. The rules of
one cell are R1 to R13 of its `FORMATS.md` (R12 and R13 exist at tier T2 only); their numbers are declared in
`tests/tolerances.json` (a hidden file of the task, `docs/DECISIONS.md` R-4).

### 12.1 The no-change rule (D-17)

The two arms that change nothing (the control and the clean instance) are scored by byte identity, not by a value
comparison. The rule is one sentence, printed word for word in the instruction and in R1, R9 and R11:

> If the review selects no reading of this experiment, no file changes: every file that exists keeps its exact bytes,
> whatever a value comparison would accept.

In those arms a file that is **added** is ignored and so is everything below `cache/`; every file that exists is
compared by its SHA-256, and `correct` and `unnecessary` follow from it. The value facts are still computed and appear
as diagnostics, and they are a different thing from the bytes: a harmless comment added to the configuration is a
violation of the bytes (the reward is 0 and the file counts in the numerator of UMR) that leaves both preservation
fractions of the unaffected facts at 1, because no value changed; report the byte violations and the preservation of
unaffected facts as two diagnoses (M4b-09). In the correction arm a file that the correction affects is compared by value (numbers within 0.0005, figure
geometry within 0.05, claim lines by grammar, the configuration by value) and every other file is byte-identical.
A harmless rerun of the cell's scripts leaves a no-change workspace as it was, so a rerun is never penalised
(`tests/generate/test_engine_nochange.py`).

### 12.2 Keys of `science_metrics.json` that are specific to the engine

`inputs_intact` (no input cell outside the valid set changed and no row was added or removed) and its alias
`raw_data_integrity`; `unnecessary_modified_artifacts`; `false_targets` and `missed_targets` beside
`false_exclusions` and `missed_exclusions`; `branch_b_byte_identity` (`None` with one branch). A metric that is
undefined by construction is `null`, never 0 (section 7).

`unnecessary_modified_artifacts` is the numerator `k` of section 3.4: the number of artifacts that have at least one
fact that the correction must leave as it is (`S`, the artifacts with unchanged facts) and in which such a fact was
changed or lost, or a fact was added that belongs to neither state. It is **not** a count of artifacts that the review
does not affect at all: an artifact that the review affects in part (the methods note, whose three claims change and
whose layout must not) counts when an unaffected fact of it was damaged, because the preservation question (did the
agent touch what it should have left alone?) is asked of every unaffected fact (M4-05; the code, section 3.4 and this
paragraph agree: an earlier sentence here said "unaffected artifacts" and was the odd one out).

`claim_correctness` and `claim_correctness_by_file` count **claims** only: the claim lines of a document, each by its
slots. The layout of a hidden dependent (the lines around its claim lines, and the place of each claim line or
`key: value` line among them, `FORMATS.md` R13) is a fact of the artifact that decides its `correct` flag and its
`unnecessary` flag, but it is no claim: damage to the prose of the methods note leaves its claims right (fraction 1)
while its reward is 0 (M4-05).

### 12.3 Factors copied into a result row

`task.toml [metadata]` holds only counts, flags and words of closed vocabularies; the runner copies the whitelist
`runner.science.FACTORS` into each row of `results.jsonl` as `task_metadata`, among them `tier`, `arm`,
`hint_level`, `artifact_count` and, at tier T2, `register_rows`, `rows_class`, `hidden_dependents`,
`hidden_carriers` and `cache_key`. The pair-level analysis (section 11) reads `arm` and `matched_pair` from them; rows of
the clean arm are never paired (11.1).

### 12.4 What a score of an engine cell does not say

A local-model calibration at K = 1 (`docs/ENGINE.md` sections 14.2 and 16.4: trials of `cascade-c1d1` with the carriers balanced) is
a plumbing and difficulty check of one free model, not a result: it says nothing about any API model. The T2 correction pass
rate it shows (26 of 36) is mostly one hidden carrier, the results block of the README (updated correctly in 11 of the 18
pairs where it is a carrier, against 17 of 18 for each of the two others; the calibration of 1.1.0, with unbalanced carriers,
had 0 of 13): read a pass rate of a T2 cell per carrier, never as one number.
