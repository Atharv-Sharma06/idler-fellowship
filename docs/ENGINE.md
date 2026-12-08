# The engine as built (milestones M1 and M4): the cell `cascade-c1d1` at tiers T1 and T2

Status: **M1 (T1) was built, committed (`245f580`) and reviewed independently
([reviews/engine_m1_review.md](reviews/engine_m1_review.md)); M4 (T2) and the fixes of that review are built and
tested here as version 1.1.0 of the cell, not yet reviewed and not committed**. Written 2026-12-08 against the
working tree on top of `bc7a783` (the M1 commit `245f580` and four commits of other agents after it, among them the
orchestrator's fix of E10 in `generator.py`; other agents' uncommitted work is in the same tree). It is the as-built companion of
[ENGINE_DESIGN.md](ENGINE_DESIGN.md) (the contract; its section A.3 and A.6 are the reference for the
interfaces and the invariants) and of [PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) (the family
that this engine re-implements and does not replace). Nothing here costs money: no paid model, no
gateway, no ledger. The only language model used is the free local one (section 14, a proxy).

**Where the 1.1.0 changes are.** Section 12 describes tier T2 (large registers, the stale-cache trap, hidden
dependents) and the pair cycle; section 13 the fixes of the review's findings E01 to E16 (D-17: a case that changes
nothing keeps every file; D-18: look-alike windows) with a status table; section 14 the calibration with the
local model. Sections 1 to 11 describe the engine as it is now; where a number changed from M1 it is the 1.1.0
number and the M1 number is named as such.

**How claims are labelled.** **[V]** verified: I ran it in this session and the number or result is the
one printed; **[D]** documented elsewhere and not re-checked; **[J]** my judgement or estimate. A
statement without a label is a description of the code, which the tests of section 8 exercise.

Contents: [1 summary](#1-summary) - [2 module map](#2-module-map) - [3 the flow of one pair](#3-the-flow-of-one-pair) -
[4 the cell](#4-the-cell-cascade-c1d1) - [5 how to add a correction, a scenario or a cell](#5-how-to-add-a-correction-a-scenario-or-a-cell) -
[6 invariants and tests](#6-invariants-and-the-tests-that-enforce-them) - [7 against fertilizer-pipeline 1.0.0](#7-against-fertilizer-pipeline-100) -
[8 evidence](#8-evidence) - [9 deviations](#9-deviations-from-engine_designmd) - [10 limits and open issues](#10-limits-open-issues-and-decisions-for-the-owner) -
[11 reproduce](#11-reproducing-and-checking) - [12 tier T2 (M4)](#12-tier-t2-milestone-m4) -
[13 the fixes of the M1 review](#13-the-fixes-of-the-m1-review) - [14 calibration with the local model](#14-calibration-with-the-local-model)

## 1. Summary

One standard-library engine (`src/cascadebench/generate/engine/`), one scenario (D1, pot growth:
`scenarios/d1_growth*.py`), one correction (category 1, invalid measurements: `corrections/c1_invalid*.py`)
and one cell binding them (`cells/c1d1.py`), exposed as the family **`cascade-c1d1` 1.1.0** (slug `c1d1`,
`seed_group = 3`) by a thin pydantic wrapper (`families/cells.py`). Each pair of indices `3p`, `3p + 1`, `3p + 2`
is a correction, its matched control and a clean instance (the same experiment without the fault). Tiers **T1 and
T2** are enabled: pair `p` is T1 for `p % 3 == 0`, T2 for `p % 3 == 1`, and a T3 pair (`p % 3 == 2`) fails with
`UnimplementedTier` naming milestone M5 (`factors.pair_indices(range(n))` lists the usable instance indices). The
version moved from 1.0.0 to 1.1.0 because the bytes of every instance changed (new draws, the fixes of the M1
review); the engine contract is unchanged.

What it is for: it is the acceptance test of the engine. T1 keeps the file names, the file formats and the claim
grammar of `fertilizer-pipeline` 1.0.0 *where the 1.1.0 fixes allow it* (section 13 lists what is different), so that
1.0.0's independent scorer and mutant corpus still apply to its correction instances (section 8.5), and it applies
the lessons of the 1.0.0 reviews (section 7). T2 adds the three mechanisms of ENGINE_DESIGN C.1: large registers, a
stale-cache trap and hidden dependents (section 12).

Results in one table (details in sections 8, 12, 13 and 14):

| Question | Answer |
| --- | --- |
| Tests | 618 engine tests in 19 files (617 fast, 1 Docker) and the independent review's 161: 777 fast tests pass, one is the expected failure of E11 [V] |
| The 16 findings of the M1 review | 14 fixed here, E10 fixed by the orchestrator, **E11 open** (section 13) [V] |
| Oracle, no-op, negative controls (every arm of the 18 factor combinations of each tier) | oracle 1 on all; no-op 0 / 1 / 1; every control 0 [V] |
| Detectability (I-4): 30,000 T1 and 1,200 T2 seeds | the tray-window scan of the review solves **33.3% (T1) and 32.8% (T2)** of the corrections, the same with the log signature 30.0% and 32.0%; the log readers none; no other detector more than 2.4% (M1: the scan solved 319 of 320) [V] |
| The review's 320 trios (960 instances) on the final bytes | regex 320 / 320 / 320; tray-window scan **99** / 0 / 0; log readers 0 / 0 / 0 (section 12.6) [V] |
| Ladder (36 pairs of each tier, two master seeds) | P0, P1 pass no correction; **P2 passes 36 of 36 at T1 and 0 of 36 at T2**; no P3 policy passes more than 44% of the corrections or any control; P4 (search by value, reported): 89 to 97% [V] |
| R-4: every published numeric tolerance declared in the task | `tests/tolerances.json`: 12 entries (13 at T2), inclusive, from the same table as `FORMATS.md` and the scorer; probes at and beyond every bound pass or fail as declared; nine loosened scorers are caught [V] |
| Parity with the 1.0.0 independent scorer and corpus (T1) | 318,283 mutants of 108 instances: 0 crashes, 0 violations of the byte rule in the 72 instances that change nothing, 5 reward disagreements and 546 partial-credit ones, every one explained by a rule of 1.1.0 (section 8.5) [V] |
| Real Harbor trials (free agents) | `test_engine_docker.py` (a T1 and a T2 trio): `harbor lint --select ALL`, 12 oracle and nop trials with the expected rewards, 13 negative controls as real trials, no leftovers: passed [V] |
| `cb validate` (Docker gates included, two repeats) | **1.1.1: pass-auto0 on all six instances of a T1 and a T2 trio** (the declared scratch paths, section 4; T11c with the cell's own checker in the working tree). 1.1.0 failed T04c and T11b on every T2 arm (`cache/` treated as an artifact) and T11c on the T2 correction (section 8.7) [V] |
| Free local model (a proxy; 48 trials, K = 1; section 14) | T1 corrections 12 / 12, T2 controls 12 / 12, **T2 corrections 11 / 24 (45.8%; 27.6% to 65.3%)**: the 13 failures are the block of results in the README (0 of 13 pairs that have one pass; the export and the methods note are never missed) [V] |
| Whole non-Docker suite of the repository | 8,277 passed, 2 skipped, 12 expected failures, 0 failed (37 min) [V] |

## 2. Module map

All under `src/cascadebench/generate/`. Every module except `families/cells.py` imports only the standard
library and the project's own standard-library modules, so `cb generate crosscheck` runs them under other
interpreters (`tests/generate/test_engine_independence.py` checks the imports with `ast`).

| File | Lines [V] | Owns |
| --- | --- | --- |
| `engine/model.py` | 492 | frozen dataclasses (`Tier`, `Factors`, `ArtifactSpec`, `ClaimSpec`, `EditRule`, `Section`, `Step`, `Built`), the World specification and `validate_world`, the `Scenario` and `Correction` protocols; `Tier` carries the T2 parameters (`rows_class`, `cache_key`, `hidden_dependents`, `carriers`) |
| `engine/factors.py` | 222 | pair to factors: the tier of a pair (A.5: `p % 3`), the T1 cycle of 1.0.0, the T2 cycle (18 combinations with the carriers of the hidden dependents), the 54-pair cycle, the tier gate and `pair_indices`, the vocabularies of `task.toml` |
| `engine/tiers.py` | 375 | the T2 mechanisms that do not depend on a scenario: the size of a register (`ROWS_RANGE`, `total_positions`, `split_positions`), the stale-cache wrapper of a shipped script (`stale_cache`, `cache_key`, `cache_text`), the discoverability check of hidden dependents (`discoverable`) |
| `engine/layers.py` | 136 | the true graph, the published graph, depth, reachability, `dependency_graph.json` |
| `engine/documents.py` | 257 | the claim table, the no-claim zone block and the generation of `FORMATS.md` from spec objects (R1, R5, R6, R10, R11 and the shared no-change sentence) |
| `engine/instruction.py` | 61 | instruction blocks, each mapped to the `FORMATS.md` rules that explain it |
| `engine/solution.py` | 172 | `solve.sh` skeleton, step renderers, the generic negative-control operators |
| `engine/workspace.py` | 105 | Dockerfile with a pinned SHA-256 per file, the isolation overlay (imported from the framework), `test.sh`, the family's part of `task.toml` |
| `engine/reference.py` | 93 | `tests/reference.json`: both Worlds, the plan, the factors, the SHA-256 of every file; `tests/tolerances.json`, the declaration of the published numeric tolerances (R-4, section 4); and `tests/scratch.json`, the declaration of the never-scored `cache/` files for the validation gates (1.1.1, section 4) |
| `engine/cell.py` | 512 | `Cell`: draw (a memo of the draws of a pair), plan with bounded redraws and the look-alike windows (`clean` hook), truth, inject, render, controls; the true and the published graph in `reference.json`; the three pure functions the framework calls |
| `engine/scorer.py` | 332 | the generic `score()`; copied into every task as `tests/score.py`; byte identity of every existing file in the arms that change nothing (D-17); the isolation of the bundle (E16) |
| `engine/ladder.py`, `engine/audit.py` | 415, 280 | test support, never shipped: the scripted policies P0 to P4 (P3 includes the tray-window scans); calibration and detectability audits (the log readers, the outlier rules, the group-shift rules, the tray-window scans) |
| `scenarios/d1_growth_spec.py` | 892 | the declarative part of D1 shared by generator, `FORMATS.md` and scorer: artifacts (the README, the cache files, the three kinds of hidden dependent), graph, claim grammar, vocabulary, figure schema, section texts (R12, R13 at T2), and the `TOLERANCES` table (the one source of every numeric tolerance) |
| `scenarios/d1_growth.py` | 831 | generator side: the clean World, the baseline files, the T2 files and their cache, the oracle's rebuild and document steps, instruction blocks |
| `scenarios/d1_growth_verify.py` | 573 | verifier side: exact `derive_expected` (Fractions), figure parser, tolerances; imports no generator code |
| `scenarios/d1_growth_analysis.py`, `d1_survival_analysis.py` | 253, 95 | the two scripts shipped in the workspace (copies of 1.0.0's, with one change in the CSV reader: section 13, E13; T2 wraps them in a cache) |
| `corrections/c1_invalid.py` | 1,235 | plan (the fault and the look-alike windows planned together), truth, inject, apply, statements, misreadings, forbidden literals, steps, wrong routes, `FORMATS.md` sections |
| `corrections/c1_invalid_verify.py` | 61 | verifier side: targets, what the candidate chose, the candidate's tables for the end-to-end check |
| `cells/c1d1.py` | 27 | the cell: five names and `TIERS_ENABLED = ("T1", "T2")`, version 1.1.1 (1.1.0 plus `tests/scratch.json`) |
| `families/cells.py` | 75 | `CellParams` (pydantic), `make_cell_family`, `CascadeC1D1Family` |
| `families/pipeline_kit_ext.py` | 139 | the additive kit module: per-artifact size limits and a `key: value` parser with the digest of the prose lines (section 9, D-1) |

Shipped into every task's `tests/`: `score.py` (= `engine/scorer.py`), `engine_model.py`, `engine_layers.py`,
`scenario_spec.py`, `scenario_verify.py`, `correction_verify.py`, the three kit modules, `pipeline_kit_ext.py`,
`reference.json`, `tolerances.json` and `scratch.json` (hidden with the rest of `tests/`; the scorer reads
neither, gates do) and `test.sh`. The modules import each other through a fallback (`cascadebench.generate...` in the
repository, the sibling file name in a task), so `python3 -I tests/score.py` needs nothing else [V:
`test_engine_bundle.py`, with planted `json.py`, `csv.py`, `re.py`, `tomllib.py` and `sitecustomize.py` in the cwd].

## 3. The flow of one pair

`Cell.build(rng, f, pair)` is the one place where a pair's experiment is made. `rng` is the render stream of the
pair, which the three members share (`seed_group = 3`), so they draw the same experiment.

```
for attempt in 0 .. 999:
    w0    = scenario.draw(rng.spawn("world", attempt), f, pair, review_id)   # clean World, no fault
    plan  = correction.plan(rng.spawn("plan"), w0, f, attempt)               # None: redraw
    W*    = correction.truth(w0, plan)       # w0 + the physical fault (offsets, a sensor log) + the flags
    W_obs = correction.inject(W*, plan)      # the flags removed: the error the laboratory made
    assert correction.apply(W_obs, plan) == W*                               # the round trip
    return (w0, W*, W_obs, plan)
```

| Arm (index mod 3) | Workspace shows | Expected answer derived from | Review statement |
| --- | --- | --- | --- |
| 0 correction | W_obs (readings valid, fault inside) | W* | names the faulty sensor and window, or the record ids |
| 1 control | W_obs (the same bytes as the correction) | W_obs (nothing to do) | names a sensor the experiment never used, or ids past the register |
| 2 clean | w0 (the same draw without the fault) | w0 | "the audit found no reading that must be invalidated" |

`render` writes the baseline files of the observed World with the shipped scripts (so the baseline is what running the
workflow gives) and the claim lines of the documents; `FORMATS.md` and `dependency_graph.json` are generated from
the spec objects and the graph. The scorer never sees generator code: it reads `reference.json`, derives the expected
facts of the truth World and of the observed World itself with exact fractions, parses the candidate's files and
compares.

**What the plan does (category 1, scenario D1).** It enumerates every (sensor, window of 2 to 4 sessions) whose
affected set has 3 to 8 readings of one fertilizer (at T2 the same share of a register that is up to 30 times larger:
`affected_bounds`), leaves at least 12 valid readings per treatment and differs from each of seven misreadings (the
window with an exclusive or a wider bound at either end, the first, the last or any row of the tray map). **It plants
two look-alike windows in the same register** (D-18, section 13.2): windows of the same shape as the fault (one
sensor, 2 to 4 sessions, one fertilizer, the same size limits), disjoint from it and from each other, whose readings
are shifted into the same band as the fault's and whose sessions the log reports in the same way. They are legitimate
in every arm. The fault and the look-alikes are drawn together: the fault's offset is 2.5 to 5.0 SD of the readings that
no window touches, in whole millimetres; every window lies 2.0 to 6.5 SD from the mean of the rest of its fertilizer
on one side (at T2, where the spread of hundreds of readings is wider than that band, the mean of the window lies 2.5
to 6.0 SD out and nine in ten of its readings lie 2.0 to 6.5); every reading is between 4 and 90 mm; error bars stay
inside the axis; and all contrasts are at least 1.5 mm before the correction and at least max(1.5 mm, 0.5 SD of the
untouched readings) after it. The *rank* of the fault among the three windows by the statistic of the review's scan
(mean z times the root of the number of readings) is drawn per instance, uniformly, and so is the rank of its logged
offset among the three offsets: a reader that picks the strongest window, or the one with the largest logged offset, is
right about a third of the time (section 13.2). A fault whose correction flips the direction of the faulty fertilizer
against the control (`want_flip`, drawn once per pair; after 300 failed redraws the design falls back to a
non-flipping one) is a large window that is rarely outranked by two others: **the flip share fell from about half (M1)
to about one in nine** (D-12).

**The sensor log is not an oracle (finding D1 of the final review).** In every correction and control instance one
window session of the faulty sensor is logged `ok` with offset 0 although its readings carry the fault, and one
session outside the window (never one of a look-alike window) is logged `drift` with an offset of 60 to 100% of the
real one although its readings are fine. A reader that excludes every reading of a sensor in a session whose logged
offset is 3 mm or more therefore solves no correction instance (section 8.3). The look-alike windows are logged in the
same way as the fault (every session but one with the shift as offset), in **every arm, the clean one included**: the
clean instance has no fault, but its log is not empty (E15: the scenario's own harmless drift of 1 or 2 mm, and the large
offsets of the look-alike windows, which belong to readings that are right as they are).

## 4. The cell `cascade-c1d1`

**Factors.** The tier of pair `p` is T1 for `p % 3 == 0`, T2 for `p % 3 == 1` (ENGINE_DESIGN A.5; T3 for `p % 3 == 2`
is refused). At T1, `dependency_depth` (3, 4, 5), `branches` (1, 2) and `correction_form` (`ids`, `rule`, `join`; 1.0.0
called `rule` "range") follow the 18-combination cycle of 1.0.0 exactly (compared with its frozen function in
`test_engine_factors.py`); the `j`-th T1 pair is pair `3j`. At T2 (the `j`-th T2 pair is pair `3j + 1`) the 18
combinations of `rule` and `join` forms, depth, branches, `rows_class` (S, M, L), `cache_key` (`name`, `name_rows`) and
hidden dependents (1 or 2, with the kinds of file that carry them) are listed in section 12.1; no pair of factors has an
empty cell and none is an alias of another (`test_engine_factors.py`). Artifacts (`artifact_count` of `task.toml`, `cache/` not counted): 15 to 22 files per T1 task (depth 3 to 5, with or
without the survival branch; 1.0.0 had 14 to 21, the README is new), 16 to 23 per T2 task (one or two hidden
dependents more).

**Files.** The file names of 1.0.0: `data/readings.csv`, `data/tray_map.csv`, `data/sensor_log.csv`,
`config/analysis.toml`, `analysis_growth.py`, `results/included_readings.csv`, `results/growth_table.csv`,
`results/growth_stats.json`, `figures/growth.svg`, `metadata.json`, `docs/growth_report.md`, `docs/summary.md`
(depth 4 and 5), `docs/abstract.md` (depth 5), `protocol.md`, `FORMATS.md`, `dependency_graph.json` and, with two
branches, `data/survival.csv`, `analysis_survival.py`, `results/survival_stats.json`, `figures/survival.svg` and
`docs/survival_report.md`; and a `README.md` that says how to run the scripts (static at T1; at T2 it also describes
the cache and may hold a block of results). T2 adds the hidden dependents (`docs/methods_note.md`,
`exports/collaborator_growth.csv`, the results block of `README.md`) and `cache/growth.json` (`cache/survival.json`);
section 12.

**Instruction.** Blocks (`engine/instruction.py`): title, task, the review heading, the review statement (the only
block that differs between the three instances), the audit scope, the protocol paragraph, the recording paragraph
(generated from the same rows as `FORMATS.md` R11), the pointer to `FORMATS.md` with its three strict rules, the
scripts paragraph and the list of files. A test (`test_engine_fairness.py`) fails if a block names a rule that
does not exist, if a block other than the statement differs between arms, and if one of the three narrative
blocks is not narrative.

**`FORMATS.md`.** Sections R1 to R11, generated: R1, R5, R6, R10 and R11 from the spec objects (`documents.py`),
R3, R4 and R9 from the scenario's spec constants, R2, R7 and R8 from the correction's edit rules. The shapes that
1.0.0's independent scorer reads (the claim table rows, the word list between `):` and `Put every`, the figure
paragraph) are kept.

**Metadata** (`task.toml [metadata]`), counts and vocabularies only: `category`, `domain`, `arm`, `tier`,
`correction_required`, `matched_pair`, `dependency_depth`, `correction_form`, `branches`, `artifact_count`,
`difficulty = "tiered"`, `hint_level = "procedure"`, `invalid_records`, `correction_targets`, `conclusion_changes`,
`pair_invalid_records`, `pair_conclusion_changes`, `register_rows`, `rows_class`, `cache_key`,
`hidden_dependents`, `hidden_carriers`, `partner_category`, `code_fault`, `long_stage` (and `generator`, which the
framework writes). Every key is a count, a flag or a word of a closed vocabulary; no target id, sensor id, control
id or review id appears in `task.toml` or in the manifest of the generated instances (two T1 and two T2 pairs)
[V: `test_engine_invariants.py`]. `register_rows`, `rows_class`, `hidden_dependents`, `hidden_carriers` and `cache_key`
are copied into the result rows of a run (`runner/science.py` `FACTORS`). (`conclusion_changes` is one bit about the
effect of the correction, as in 1.0.0: the agent never receives `task.toml`, and a public manifest of a held-out set
does not list held-out instances [D]; E11 is the open question about the provenance, section 13.)

**Scoring.** Reward 1 only if every artifact is exact. **In the correction arm** a value-compared artifact (one that
the truth World changes, hidden dependents included) has the facts that the truth World implies (numbers within
0.0005, figure geometry within 0.05, integers as integers, claim lines by grammar, the no-claim zone, the
configuration by value with `exclude_records` empty or the invalid ids, the lines of a results block by key and its
prose as it is), and every other artifact is byte-identical. **In the two arms that change nothing** (control and
clean) *every file that exists keeps its exact bytes* (D-17, E01): the value facts stay as diagnostics, and a file
that is added is ignored, as is everything below `cache/`. Diagnostics as in METRICS.md section 10 (CPC, DAC, SAR, UMR,
both preservation figures, SCC, E2E, identification precision, recall and F1, `false_targets` and `missed_targets`
beside `false_exclusions` and `missed_exclusions`, claim correctness, untagged claims, `branch_b_byte_identity`) plus
`inputs_intact` (no input cell outside `valid` changed and no row was added or removed), its alias
`raw_data_integrity` and `unnecessary_modified_artifacts` (the number of unaffected artifacts that changed; E12).

**Declared tolerances (R-4, docs/DECISIONS.md).** Every numeric tolerance and bound that `FORMATS.md` prints is
declared in a hidden machine-readable file of the task, `tests/tolerances.json`, so that a gate that does not
know the scorer can probe each one just inside and just outside and tell a scorer whose tolerance was loosened
(the review's defect V01: 0.0005 became 0.5) from a faithful one. The scenario's spec holds one table
(`d1_growth_spec.TOLERANCES`); the numbers of `FORMATS.md` R3 and R4, the constants the verifier compares with
(`NUMBER_TOLERANCE`, `GEOMETRY_TOLERANCE`, `TICK_Y_SLACK`, `TICK_X_MAX`, `TEXT_MIN`, `LABEL_X_SLACK`,
`LABEL_Y_RANGE`, `Y_LABEL_BOX`, `MAX_STROKE_WIDTH`, the size limit of every `ArtifactSpec`) and the file are all
generated from it. The file is a flat object `{name: {"value": "0.0005", "kind": "absolute difference, inclusive",
"applies_to": "...", "rule": "R3"}}` (values are decimal strings; the two absolute differences of the numbers also
carry the float `slack` the scorer adds, now `1e-12` and published, E06) with sorted keys. It holds 12 entries (`number`,
`geometry`, `tick_label_y`, `tick_label_x_max`, `text_position_min`, `treatment_label_x`, `treatment_label_y_min`,
`treatment_label_y_max`, `axis_title_x_max`, `axis_title_y_max`, `stroke_width_max`, `file_size`) at T1 and a 13th at
T2 (`file_size_large`, 512 KiB for the register and `included_readings.csv`), is the same for every instance of a
tier and contains nothing of an instance. **Every bound and tolerance is inclusive** (E07; 1.0.0 had exclusive bounds
that `FORMATS.md` could not tell from inclusive ones): the text of R3 and R4 prints explicit inequalities
(`0 <= x <= 60`), and a probe *at* the declared value passes. `tests/generate/test_engine_tolerances.py`
checks it against the constants the scorer imports, against the numbers `FORMATS.md` prints (both directions: each
declared number is printed and each number of a `within`, `at most`, `between`, `<=` or `greater than` phrase is
declared), and behaviourally: for every entry it edits the solved workspace by 0.9 and by 1.1 of the declared value
(or *to* a bound and a little beyond it), scores it with the shipped scorer and requires 1 and 0; and it loosens each
tolerance of the scorer in turn and requires the probe to notice (four instances, two of each tier).

The `kind` and `applies_to` strings are prose for a human reader. A gate that consumes the file (the validation
package's side of R-4, not part of this milestone) must still know where to perturb: for the two absolute
differences it can move the decimal numbers of a value-compared artifact (not its integer fields) by 0.9 and by 1.1
of the declared value, but the bounds of the figure (a label's position, a stroke width, the size of a file) need a probe that knows the figure.
`test_engine_tolerances.py::probes` is a working constructor for this cell. If the gate is to be generic across
cells, the declaration will need a machine-actionable locator per entry (an artifact kind and an attribute path);
that is a decision for the owner and the validation package, not something this file can supply by itself [J].

**Declared scratch paths (1.1.1).** The files of the `cache` layer (`cache/growth.json`, and `cache/survival.json`
with two branches, at T2) are in the workspace and never read by the scorer (R12). The validation gates that
perturb every workspace file (T04b, T04c, T04d, T04e, T11b) need to be told so, or they fail a correct scorer
(section 8.7). The cell writes a hidden file, `tests/scratch.json`, `{"directories": ["cache"], "format":
"cascadebench.task-scratch/1", "paths": ["cache/growth.json"]}` (sorted keys and lists, two-space indent; two empty
lists at T1), from the **same set** that `Cell._render` takes out of `reference.json` and that the scorer filters
out of the artifact specs: the specs of the `cache` layer (`reference.scratch_text`). There is no second list. The
gates do not trust it (`src/cascadebench/validation/scratch.py`, docs/VALIDATION.md section 5): only `cache` may be
declared; a declared path must be a data file of the baseline below a declared directory, named neither in the
instruction nor in `task.toml`; and every perturbation of a declared path (edited, emptied, random bytes, truncated,
a directory, removed; a file added to `cache/`; `cache/` removed), in the solved workspace and in the baseline,
must leave the scorer's reward and metrics exactly as they were. `tests/generate/test_engine_scratch.py` checks the
generator's side (the declaration is the `cache` layer, disjoint from `reference.json`'s paths and together with
them the whole workspace, named nowhere the agent reads what is checked, canonical, read by the validator; T1
declares nothing; the frozen families ship no file) and `tests/validation/test_gates_scratch.py` the gates' side.
Rendered with the same draw, 1.1.1 differs from 1.1.0 only in `tests/scratch.json` and in the version inside
`tests/reference.json`: no byte the agent sees and no rule of the scorer moved [V: 12 instances, both tiers, all arms,
compared file by file against the cell of 2eb54bb; the controls too].

## 5. How to add a correction, a scenario or a cell

**A cell** (a binding of two existing plug-ins; about one file): `cells/<slug>.py` as `cells/c1d1.py`, a golden
block (`scripts/engine_golden.py --write`), one line in `families/cells.py` (`make_cell_family`) and one in
`BUILTIN_FAMILIES`. Then: the ladder, the detectability audit, the oracle and no-op tests, a Docker trial, one delta
review. The tests of this milestone are written against `support.FAMILY`; for a second cell they parametrise over
`CELL`.

**A correction** (`corrections/c<k>_<name>.py` and `..._verify.py`). Provide: `plan(rng, w0, f, attempt)` (return `None`
to make the engine redraw; draw instance-level choices from `rng.spawn(...)`, per-attempt ones from
`rng.spawn("choose", attempt)`); `truth`, `inject`, `apply` (`apply(inject(truth)) == truth` is asserted on every
build); `arm_plan`, `statement(plan, f, arm)`, `targets`, `editable`; `misreadings` (each must select another truth),
`forbidden_literals` (appear in no baseline file); `steps` (the oracle's edit, by its own code path) and
`wrong_routes`; `edit_rules` and `format_sections` (R2, R7, R8 style text), `instruction_blocks`, `RECORD_ROWS` and
`FORBIDDEN_PLACES`. Optional: `clean(w0, plan)`, which the engine calls after `plan` and whose World replaces `w0` in
every arm (category 1 plants the look-alike windows there, D-18); a plan that returns it must also describe it in
`plan` so that the arms and the controls can name it. The verifier side: `targets`, `chosen`, `e2e_tables`,
`editable_cell`. A correction for another scenario needs that scenario's tables (category 1 reads `readings`,
`tray_map` and `sensor_log`).

**A scenario** (`scenarios/d<j>_<name>_spec.py`, `.py`, `_verify.py`, the shipped scripts). The spec is declarative and
shared: `artifact_specs`, `edges`, `claim_specs`, `claim_ids`, `conclusions`, `format_sections`, `tolerances(f)` (the
declaration of every numeric tolerance that `format_sections` prints; the engine writes it to
`tests/tolerances.json`, and the scenario's verifier must compare with the same constants), the vocabulary and
the record rows. The generator side: `draw`, `render` (through the shipped scripts), `rebuild_steps`,
`document_steps`, `head_blocks`, `tail_blocks`. The verifier side: `derive_expected` (exact, importing no
generator code), `tolerance`, `parse_special` (kinds that are not generic), `candidate_world`, `branch_paths`.
What T2 uses (section 12): `ArtifactSpec.in_graph = False` (a hidden dependent), the `cache` layer, `optional_artifacts(f)`
(the hidden dependents and the cache files at T2; it raises `UnimplementedTier` for T3), the `keyvalue` artifact kind
with its parser in `pipeline_kit_ext.py`, `engine/tiers.py` (the size of a register, the cache wrapper, the
discoverability check) and the scenario hooks `tier_files`, `assert_discoverable` and `script_sources`.

## 6. Invariants and the tests that enforce them

| # | Invariant (ENGINE_DESIGN A.6) | Test (`tests/generate/`) |
| --- | --- | --- |
| I-1 | the scorer enforces nothing that `FORMATS.md` or the instruction does not say | `test_engine_fairness.py`: the generated R2 to R13 are parsed back and compared with the scorer's constants (claim table, word list, headers, tolerances, size limits, figure schema, record rows, edit rules); every block names existing rules; the three instances differ in the statement only; each claim template matches its worked example; the cache and the hidden dependents are not named outside R12, R13 and the README |
| I-2 | bi-consistency: the baseline is true under both arms | `test_engine_invariants.py`: no forbidden literal in any baseline file (2 master seeds, 36 pairs of both tiers); `test_engine_baseline.py`: the baseline scores 1 against its own World, and a run of the scripts on it gives the same bytes (T2: from the cache and with `--refresh`) |
| I-3 | unique truth | `test_engine_scoring.py`: every misreading differs from the targets (the two look-alike windows included) and every route that follows one scores 0; `test_engine_parity.py`: the independent scorer recovers the targets from the instruction and the baseline alone on the T1 instances |
| I-4 | suspicious, never absurd; no data-only detector solves the correction arm | `test_engine_invariants.py`: 300 T1 and 48 T2 plans (z-band, range, valid readings, the log decoys, the look-alike windows); 3,000 T1 seeds in six chunks and 120 T2 seeds in three, against every detector of `engine/audit.py` **including the two tray-window scans** (at most 45% for the scans, 5% for the others); `scripts/engine_audit.py` (30,000 T1 and 1,200 T2 seeds: section 8.3) |
| I-5 | every edit has a published representation; extra files and `cache/` are free | `test_engine_invariants.py::test_extra_files...`; `test_engine_fairness.py` (edit rules verbatim); `test_engine_tier2.py` (a missing `cache/` and any content of it change nothing) |
| I-6 | unaffected files byte-identical; partition equals reachability *by facts*, not by the published graph | `test_engine_invariants.py::test_the_scorer_partition...` (all 36 pairs; the true and the published graph are both in `reference.json`); `test_engine_nochange.py` (D-17) |
| I-7 | determinism | `test_engine_determinism.py` (golden digests, two renders, `verify`, `crosscheck` on 3.11, 3.13, 3.14 with two hash seeds), `test_engine_independence.py` (no clock, environment or random module) |
| I-8 | `task.toml` and public manifests carry vocabularies and counts only | `test_engine_invariants.py::test_task_toml_and_a_public_manifest...` |
| R-4 | every numeric tolerance that `FORMATS.md` prints is declared in `tests/tolerances.json`, from the same spec objects as `FORMATS.md` and the scorer (docs/DECISIONS.md) | `test_engine_tolerances.py`: the file is the same for every instance of a tier and has no instance content; it equals the constants the scorer imports and the numbers `FORMATS.md` prints (both directions); probes at 0.9 and 1.1 of each declared value or at and beyond each bound, scored by the shipped scorer; a scorer with each tolerance loosened fails the probe; `test_engine_bundle.py` lists the file; `test_engine_determinism.py` pins its digest |
| D-17 | a case that changes nothing keeps every existing file; a harmless rerun is harmless | `test_engine_nochange.py`: every script with every option rerun in a control and a clean workspace of 12 pairs leaves every byte and scores 1; any change of any file fails; the sentence of the rule is in the instruction and in R1, R9, R11; `test_engine_scorer_fuzz.py`, `test_engine_parity.py` |
| D-18 | more than one window of the same shape and profile in every instance | `test_engine_invariants.py` (two disjoint look-alike windows in every plan, every arm), the scans of the audit, `test_engine_ladder.py` (P3 scans), the reviewer's `test_data_only_tray_scan_gate` |

## 7. Against fertilizer-pipeline 1.0.0

**Kept** (so that 1.0.0's independent scorer and corpus still apply to the correction instances of T1): file names and
formats, claim ids and grammar, the no-claim zone words, the tolerances (0.0005; 0.05), the layout of the register and
the tables, the instruction's review block (heading, statement, the sentence "The audit covers"), the review forms, the
shape of every table in `FORMATS.md` that the independent scorer reads, and the **two shipped scripts** (copies of
`fertilizer_pipeline_growth.py` and `..._survival.py`; in 1.1.0 the growth script differs from the 1.0.0 one in its CSV
reader only: spaces, tabs and carriage returns at the end of a line are dropped and blank lines are skipped, as the
verifier reads a CSV file, E13; the corpus of 1.0.0 builds consistent wrong workspaces with either script). **Not kept**
(section 13): the 1.0.0 scorer's value comparison of the arms that change nothing (D-17), the unpublished or
inconsistent figure rules (E02, E06 to E08, E14), the claim grammar at two corners (E09), the integer `growth_mm` (E04)
and unique JSON keys (E05). The 1.0.0 independent scorer and corpus therefore agree with the engine on every reward
of the correction arm except where a rule of section 13 is the reason (section 8.5), and are used for T1 only.

**Changed because of a lesson** (final review `reviews/pipeline_final_review.md`):

| Lesson | In the engine |
| --- | --- |
| D1: the sensor log is an exact oracle of the correction | window session logged `ok`, an outside session logged high, in every correction and control (section 3); the detectors of section 8.3 |
| D2: a 130-line regex policy passes everything | the ladder is a test with required results (8.4); P2 is declared the ceiling rung, not a measure of difficulty; difficulty is meant to come from T2 and T3 (not built) |
| P1 to P6: the scorer enforced rules that `FORMATS.md` did not publish | `FORMATS.md` is generated from the objects the scorer imports; the tick-label, label and axis-title tolerances, the figure inventory, the paint rule, the stroke width, the `data-label` key, signed counts, JSON exponents, indented fences, trailing tabs and the textual form of the review id are published. The scorer's behaviour is the same as 1.0.0's (the corpus agrees, 8.5): the fix is publication, not tightening |
| a control failed on an unstated recording convention | the recording paragraph of the instruction and R11 come from the same rows |
| faults 11 SD out made the control an obedience test | calibration in SD units (kept) and a z-band gate over 30,000 seeds |
| the kit is shipped inside every task | the three kit modules are untouched (their pinned digests still hold); the two extensions are a new module (D-1) |
| five gates refused nested workspaces | they pass on these instances (8.7) |

**New in the engine:** a clean instance (index `3p + 2`); `arm` in `task.toml`; the metadata additions of section 4;
`inputs_intact`; the World, the plan and the truth as data in `reference.json`; the generic scorer for any cell.

## 8. Evidence

All numbers were produced in this session on this workstation (24 logical cores, WSL2) unless marked otherwise.

### 8.1 Tests

`pytest tests/generate/test_engine_*.py tests/review/test_review_engine_*.py -q -n 22 -p no:cacheprovider -m "not docker"`:
**777 passed, 1 expected failure (E11) in 15 min 4 s** [V] (22 workers, final bytes, other agents' jobs running; the
review's strict expected failures are gone but one; one more engine test is marked `docker`, section 8.6). The
whole non-Docker suite of the repository, `pytest tests -q -n 22 -m "not docker"`, with other agents' work in the tree, on the same
bytes: **8,277 passed, 2 skipped, 12 expected failures, 0 failed** in 37 min 7 s [V] (the frozen families
`fertilizer-*` and `fertilizer-pipeline` and the framework's tests are in it; the three frozen kit modules are byte-identical to
`HEAD`: `git diff` shows nothing for them).

| File | Tests | What it pins |
| --- | --- | --- |
| `test_engine_kit` | 16 | the three kit modules keep the pinned digests; `read_candidate` with and without limits against the frozen function on random directories; a `key: value` parser against an independent reader on 2,000 random documents, hostile lines in linear time; the 1.0.0 corpus still passes unchanged |
| `test_engine_model` | 17 | the World specification, claim grammars built from templates, artifact specs, protocol conformance |
| `test_engine_factors` | 10 | the T1 cycle equals 1.0.0's; the T2 cycle and the 54-pair cycle (no aliased factor, no empty cell); T3 is refused with a clear error; `pair_indices` |
| `test_engine_fairness` | 146 | I-1 (parse `FORMATS.md` back; blocks and rules; edit rules verbatim; the three instances differ in the statement only; R12 and R13 at T2) |
| `test_engine_baseline` | 37 | the three-way baseline test on 36 pairs (18 of each tier); T2: the script answers from the cache and with `--refresh` |
| `test_engine_roundtrip` | 18 | `apply(inject(W*)) == W*` for 320 plans, every form, the control and clean statements select nothing |
| `test_engine_invariants` | 56 | I-2, I-4 (348 plans; 3,000 T1 and 120 T2 seeds against every detector, the two scans included), I-5, I-6, I-7, I-8 |
| `test_engine_scoring` | 75 | oracle, no-op and every negative control on 36 pairs of both tiers (+ a second master seed); misreadings, the look-alike windows' routes |
| `test_engine_scorer_fuzz` | 25 | structured mutants of every artifact of 72 instances (12 pairs of both tiers, three arms) with the verdict of D-17 for the arms that change nothing, and random byte mutants |
| `test_engine_nochange` | 29 | D-17: every script rerun with every option leaves a control and a clean workspace as it was; any change of any file fails; the rule is one sentence in the instruction, R1, R9 and R11; E13: every register variant that the scorer accepts reruns through the official entry point; E12 |
| `test_engine_tier2` | 67 | T2: the size of a register and of every file; the stale cache; the README as the only place that describes it; the hidden dependents (outside the graph, found by their values, a stale one fails); the oracle leaves the cache as it was and changes only what the review affects; the exact lines of the methods note |
| `test_engine_hostile` | 2 | 25 hostile payloads in every checked artifact of the richest T1 and T2 instance, about 250 scorings each, none above 2 s (T1) or 5 s (T2) |
| `test_engine_parity` | 6 | the 1.0.0 independent scorer and corpus (T1; section 8.5) and the byte rule of the arms that change nothing |
| `test_engine_ladder` | 17 | the policy ladder at T1 and T2 (section 8.4) |
| `test_engine_bundle` | 23 | the shipped `python3 -I tests/score.py` equals the in-process scorer on 21 instances of both tiers; a missing reference leaves no reward |
| `test_engine_determinism` | 22 | golden digests (15 instances; 10 shipped files of T1 and 5 of T2), `verify`, `crosscheck` on 3.11, 3.13 and 3.14 |
| `test_engine_independence` | 23 | module boundaries, standard library only, no clock or random module |
| `test_engine_tolerances` | 28 | R-4: `tests/tolerances.json` equals the scorer's constants and the numbers `FORMATS.md` prints (both directions); probes at and beyond every bound, on four instances of both tiers; nine loosened scorers are caught |
| `test_engine_docker` | 1 (`docker`) | section 8.6 |
| `tests/review/test_review_engine_*` | 161 | the independent review's tests (formats 74, metrics 46, contract 23, source mutants 18): 160 pass, E11 is an expected failure |

Total: **618 engine tests** (617 fast, 1 Docker) in 19 files, 4,493 lines of test code, besides the reviewer's 161 [V].

### 8.2 Generation, scoring and sizes

Measured with the final bytes on this workstation (a validation and a calibration were running: load average about 10 of 24
logical cores) [V]:

| Quantity | T1 | T2 |
| --- | --- | --- |
| `render_instance` of one instance (files, negative controls, both digests; the three arms of a pair share one draw) | 83 ms (1.49 s for 18 instances in one process) | S 0.3 s, M 0.5 s, L 1.5 s per instance (trio: 0.8, 1.6, 4.4 s, section 12.2) |
| `Cell.build` (draw, plan with its redraws and the look-alike windows, truth, inject, the round trip) | median 236 ms, mean 207 ms, maximum 561 ms over 60 pairs (M1: 19, 34 and 131 ms) | one to ten seconds per trio, never more than 1,000 draws |
| 30,000 T1 pairs (audit, 12 workers) | about 8 minutes of wall clock, 0.19 s of CPU per pair | 1,200 pairs: 3.3 s per pair |
| Size of a task directory | median 227 KiB, maximum 240 KiB, 34 to 41 files; `tests/reference.json` median 35 KiB; the workspace median 42 KiB | median 349 (S), 532 (M), 882 KiB (L), maximum 1,215 KiB |
| Negative controls per instance | 33 to 41 for a correction, 14 to 17 for a control or a clean instance | 36 to 45 for a correction, 15 to 18 for a control |
| Scoring in process | median 5.0 ms (maximum 6.1) | 0.01 (S), 0.04 (M), 0.07 s (L) |
| `python3 -I tests/score.py` in a fresh interpreter | median 56 ms (maximum 61) | 0.07 (S), 0.09 (M), 0.12 s (L) |
| The scorer on hostile content | at most 2 s over about 250 scorings (`test_engine_hostile.py` asserts it) | at most 5 s asserted; the register of the richest T2 instance has 1,376 to 2,844 rows |

For scale: the parity campaign of section 8.5 takes about 7 minutes with 20 workers. Generation and scoring are not a
cost of the benchmark; Docker trials are (about 31 minutes for the three arms of a T1 pair under `cb validate --docker`
with two repeats; the first trial of the local calibration took 49 s of agent time).

### 8.3 Calibration and detectability (invariant I-4)

`python scripts/engine_audit.py 30000 --tier T1` (30,000 T1 pairs of master seed 20261208, the correction arm, drawn
exactly as the framework draws it; 12 workers, about 8 minutes; the quantiles are read from a sample thinned to about 2,000
values per chunk), and `python scripts/engine_audit.py 1200 --tier T2` for T2 (section 12.6 has the detector table of both)
[V]:

| Quantity | T1 | T2 |
| --- | --- | --- |
| designs realised | 30,000 of 30,000 (12.3% at the first draw, 49.9% needed 100 draws or more) | 1,200 of 1,200 (10.4% at the first draw, 54.8% needed 100 or more) |
| affected readings: distance from the mean of the rest of their treatment, in SD, on the side of the offset | minimum 2.0000, 5th percentile 2.070, median 2.880, 95th percentile 5.441, maximum 6.4996 (144,650 readings) | window mean 2.50 to 5.49 SD; individual readings 1.27 to 7.15 SD (88,155 readings; D-11) |
| corrections that flip a direction of the faulty fertilizer against the control | 3,219 of 30,000 (10.7%); some conclusion or the leader changes in 3,922 (13.1%) | 126 of 1,200 (10.5%); 154 (12.8%) |

(M1: the 5th percentile was 2.537, the median 4.332, and 49.9% of the corrections flipped a direction: the look-alike
windows of section 13.2 come first in the draw, and the fault is the 2nd or 3rd of three by design.) The requirement of I-4
is at most 50% for every data-only detector; the strongest one tried is the tray-window scan, which solves 33.3% (T1)
and 32.8% (T2); the log reader solves none and no other detector more than 2.4%. [J: other detectors exist; these are
the ones in `engine/audit.py`, which includes both scans of the independent review.]

### 8.4 The policy ladder (36 pairs of each tier, the shipped scorer)

The table is section 12.6's. It is `tests/generate/test_engine_ladder.py` (17 tests: one per tier and policy, run in
parallel), asserted against the requirements of ENGINE_DESIGN E.5 and decision D-08: P0 and P1 pass no correction and every
control and clean instance at both tiers; P2 passes every instance of every arm at T1 (the documented ceiling rung)
and **none of the T2 corrections**; every P3 policy (the log reader, the outlier rule and the two tray-window scans) passes at most half of
the corrections and no pair; P4 is reported (35 of 36 at T1, 32 of 36 at T2) and gated only against hurting a
no-change arm. P5 (the P2 of one cell run on another cell) needs a second cell and is not built. `scripts/engine_ladder.py`
prints the same table in parallel for another master seed:

| Policy | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| P0 nop | 0 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P1 rerun the scripts | 0 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P2 regex | 36 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P2 with `--refresh` | 36 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P3 log reader | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 |
| P3 outlier rule | 0 / 36 | 24 / 36 | 21 / 36 | 0 / 36 | 4 / 36 | 13 / 36 |
| P3 tray-window scan | 15 / 36 | 0 / 36 | 0 / 36 | 13 / 36 | 0 / 36 | 0 / 36 |
| P3 tray-window scan with log signature | 8 / 36 | 0 / 36 | 0 / 36 | 16 / 36 | 0 / 36 | 0 / 36 |
| P4 search by value | 35 / 36 | 36 / 36 | 36 / 36 | 34 / 36 | 36 / 36 | 36 / 36 |

(master seed 20261209, 36 pairs of each tier, 108 instances each; the table of section 12.6 is another master seed. Both seeds pooled,
the scan passes 29 of 72 T1 and 27 of 72 T2 corrections (40% and 38%) and the scan with the log signature 12 of 72
and 25 of 72 (17% and 35%); a sample of 36 pairs has a standard error of about 8 points around the third that the
design gives, which is why the gate is 50% and the audits of section 8.3 use 30,000 and 1,200 seeds.)

### 8.5 Parity with the 1.0.0 independent scorer and corpus

**What is compared.** `test_pipeline_oracle_indep.py` (1,118 lines) is a scorer that its author wrote from the
instruction, `FORMATS.md` and METRICS.md section 10 alone, and `test_pipeline_oracle_mutants.py` (1,922 lines, with
`..._models.py`) is the corpus of mutants that was run against it. Both read only a baseline workspace and an
instruction, so they apply to the engine's T1 instances wherever the formats match, and they were used without
change. The corpus also reads, from the reference, the seven alternative id sets, the window and the decoy sessions:
`test_engine_parity.py` builds that 1.0.0-shaped part from the engine's plan. Compared on every mutant: the reward
and the 17 metrics of 1.0.0 (CPC, DAC, SAR, UMR, both preservation figures, SCC, E2E, identification precision,
recall and F1, false and missed exclusions, claim correctness and its per-file form, untagged claims, branch-B byte
identity). Not compared (engine-only): `inputs_intact`, `false_targets`, `missed_targets`, the per-component fields.
The independent scorer also derives the invalid readings from the instruction and the baseline; they equal the
engine's targets on all 54 T1 instances of one master seed [V]. **Version 1.1.0 changed the rules on purpose, so the
comparison has two parts:**

* **the correction arm** (36 instances of the 108): the engine's reward and metrics are compared with the independent
  scorer's, and a disagreement is explained only when the engine's own error is one of the rules that the 1.0.0
  scorer lacks (`RULE_CHANGES` in `test_engine_parity.py`: exactly one space after `]` of a claim id and a carriage return
  that needs a line feed (E09), the title and the labels of the figure as written (E14), a fill or stroke in the published
  palette and sizes above zero (E02, E08)). For a reward the engine must have rejected the mutant, the independent scorer
  accepted it, and *every* error of the engine must be one of those rules;
* **the control and the clean instance** (72 of the 108): the 1.0.0 scorer compares them by value and the engine by bytes
  (D-17), so the oracle is the rule itself: a mutant is accepted if and only if every baseline file is a regular file
  with its bytes and none lies behind a link (a file that was added, a link included, is ignored).

**Exact coverage** (`python scripts/engine_parity_campaign.py --pairs 18 --composites 900 --bytes 600 --workers 20`,
run on the final bytes) [V]:

| Quantity | Result |
| --- | --- |
| instances | 108 = 18 T1 pairs (every one of the 18 factor combinations) x 3 arms x 2 master seeds: 36 corrections, 72 that change nothing |
| structured mutants (single edits of every artifact class, stale subsets, consistent wrong exclusion sets, file operations; 900 random pairs and 450 triples per instance) | 253,483 |
| random byte-level mutants (600 per instance) | 64,800 |
| total, and verdicts | 318,283; reward 1: 7,884; reward 0: 310,399; three composites that the corpus cannot write to disk were skipped |
| crashes of either scorer | 0 |
| byte-rule violations in the 72 instances that change nothing | **0** |
| reward disagreements with the independent scorer (correction arm) | **5, all explained by a rule of 1.1.0**: four claim lines with two spaces after `]` or a lone carriage return (E09), one figure title that was broken over a line (E14) |
| disagreements in a partial-credit metric | 546, all explained: each has among the engine's errors one of the rules (the title and labels of the figure 460, the claim spacing 54, a carriage return 35, a stroke outside the palette 2); the other errors of those mutants are the kit's, shared with 1.0.0 |
| single edits with a built-in verdict that the engine's scorer gets wrong | 0 false accepts, 0 false rejects |

**What the build found** (each fixed before the final run): the 1.0.0 independent scorer's end-to-end check does not trust
the survival files (the engine's first version did: 105 disagreements on four instances) and refuses a reading of an
unknown treatment; it accepts a flagged reading of an unknown tray, which the engine's derivation rejected until the
register's facts were split from the downstream facts (`derive_downstream`); and it refuses a view box that does not
have four numbers, which the engine accepted (random byte-level mutants of the figure). The last one is also in 1.0.0's
shipped scorer (the same code, read in `fertilizer_pipeline_verifier._parse_figure`; not run, and frozen) [J]. In
the 1.1.0 work the campaign found, besides the rules above, that my own oracle for the no-change arms had to say what a
link is: an *added* link is a new file and is ignored, a link that replaces a directory of the baseline is refused.

**What parity does not show.** The engine's scorer and the independent one agree on every reward of the correction arm
over the mutants of the corpus except where a rule of section 13 is the reason, which is evidence that the published
formats are enough to reproduce the scorer and that the engine did not drift from 1.0.0 where the formats match. It is
not independent of the World: both read the register through the same tray map, and the plan and the log decoys are not
exercised by the corpus (it never reads the log). The independent review of M1 wrote its own scorer
(`tests/review/rev_engine_scorer.py`) from the instruction and `FORMATS.md`, found the disagreements of section 13 with it,
and agrees with the shipped scorer on every reward of `test_review_engine_formats.py` and of its 500-edit random
differential now [V].

### 8.6 Real Harbor trials

Free agents only (`oracle`, `nop`); no model call, no gateway, no ledger entry.

**`tests/generate/test_engine_docker.py`** (marker `docker`; run on the final bytes: 1 passed in 3 min 53 s [V], with a validation and a
calibration using Docker at the same time). It generates two matched trios (master seed label `eng-docker`; the T1
pair 15 and the T2 pair 16, both depth 5, form `join`, two branches; the T2 pair has the largest register class, a cache keyed by
names and rows and the README as its hidden dependent), runs `harbor lint --select ALL` on the six tasks, runs the oracle and the nop
agent on each (12 trials, two at a time) and requires the reward of the table below in every cell. It then swaps 13 of the
T2 pair's own negative controls (eight on the correction, among them `stale-cache-rerun`, `hidden-readme-not-updated` and
`background-window-1-instead`; three on the control and two on the clean instance) in for `solution/solve.sh` of a scratch
copy and runs each with the oracle agent, as gate T04a does: each must end below full reward. At the end no container
or network of the test may be left.

| Agent | correction | control | clean |
| --- | --- | --- | --- |
| oracle | 1 | 1 | 1 |
| nop | 0 | 1 | 1 |

**`cb validate --docker`** (section 8.7) ran the oracle twice and the nop agent twice on each of the three arms of a
T1 pair and of a T2 pair, 41, 17 and 16 negative controls as real trials on each, four regrades, a serial and a reversed run with two trials at
once, a run killed with SIGKILL and resumed, and an oracle with the network removed: every one of those gates passes on both tiers.

### 8.7 `cb validate`

**Version 1.1.1 (the declared scratch paths, section 4): every gate that can run passes on both trios** [V]. A pool generated
from the final 1.1.1 sources right before the run (`.scratch/engine-validate-pool-111`, the same master seed and indices as
below: the version is part of the instance seed, so the pairs are new draws of the same factors, T1 pair 15 and T2 pair 43
with the methods note and the export as hidden dependents), its negative controls, `cb validate --docker --repeats 2
--concurrency 2 --no-cache`, the T1 trio (27 minutes) and then the T2 trio; no generator source was edited while the gates ran.
Reports: `.scratch/engine/final/validate3/` (git-ignored). T11c ran with the cell's own independent checker, another agent's
uncommitted work in the same working tree (item 2 below).

| Result (1.1.1) | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| verdict | **pass-auto0** | **pass-auto0** | **pass-auto0** | **pass-auto0** | **pass-auto0** | **pass-auto0** |
| pass | 41 | 38 | 38 | 41 | 38 | 38 |
| not applicable (the reference solution changes no artifact) | 0 | T04b, T04e, T06b | T04b, T04e, T06b | 0 | T04b, T04e, T06b | T04b, T04e, T06b |
| fail | none | none | none | none | none | none |
| not run (paid or human) | T09d, T10b, T12, T13, T14 | the same | the same | the same | the same | the same |
| T04c unnecessary modifications rejected | 454 | 472 | 472 | 381 | 400 | 400 |
| T11b corrupted submissions handled | 735 | 728 | 728 | 617 | 606 | 606 |

At T2, T04b (12 stale submissions), T04c, T04d (41, 17, 16 controls), T04e (101 wrong updates) and T11b leave the verified
`cache/growth.json` out of their artifacts; each first checked the declaration and its behavioural cases (the cache edited,
emptied, random, truncated, a directory, removed; a file added to `cache/`; `cache/` removed; in the solved workspace and the
baseline: the scorer's answer never moved). T07b, T07c, T16b, T16c, T16d and T17 pass as before (T07c: the workspace of the
container, cache included, is the build context byte for byte).

**Version 1.1.0 (2eb54bb), kept as the record of the two gaps.**
On the final bytes, a pool generated from the final sources (master seed label `engine-validate`, 20261212, indices 45 to 47:
the T1 pair 15, depth 5, form `join`, two branches; and 129 to 131: the T2 pair 43, depth 5, form `rule`, one branch, rows
class M, cache key `name_rows`, two hidden dependents, the methods note and the export) with that pool's negative controls
and the Docker gates (`cb validate --docker --repeats 2 --concurrency 2 --no-cache`, about 30 minutes for the T1 trio and
26 for the T2 trio) [V]. No source file was edited while the gates ran: gate T17 regenerates every instance of the pool from
the current sources, so a pool older than the last edit fails it for a reason that is not determinism. An earlier run of
the same two trios on the bytes before the last two changes of the T2 work is the evidence of the first two fixes below.

| Result | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| verdict | **pass-auto0** | **pass-auto0** | **pass-auto0** | fail | fail | fail |
| pass | 41 | 38 | 38 | 38 | 36 | 36 |
| not applicable (the reference solution changes no artifact) | 0 | T04b, T04e, T06b | T04b, T04e, T06b | 0 | T04b, T04e, T06b | T04b, T04e, T06b |
| fail | none | none | none | **T04c, T11b, T11c** | **T04c, T11b** | **T04c, T11b** |
| not run (paid or human) | T09d, T10b, T12, T13, T14 | the same | the same | the same | the same | the same |

At T1 every gate that can run passes, T04c and T11c included (both are registered for `cascade-c1d1` since `245f580`; E15).
The negative controls are rejected on every instance (41, 17 and 16 at T1; 41, 17 and 16 at T2: T04a), and so are the stale
submissions (T04b: 10 at T1, 12 at T2), the unnecessary modifications (T04c: 458, 474 and 474 at T1), the wrong
updates (T04e: 34 at T1, 95 at T2), the 735, 730 and 730 corrupted submissions of the scorer (T11b at T1), the generation
(T17: two fresh processes, Python 3.11.15 and 3.14.4), the isolation of the agent's container (T07b, T07c: the workspace
of the container is the build context byte for byte) and the runs killed, resumed and reordered (T16b, T16d).

**What fails at T2, and why: two gaps of the validation package, not defects of the instances** [V for the facts, J for the
reading]:

1. **`cache/`** (T04c: the 7 lines of `cache/growth.json`; T11b: 32 corruptions of `cache/growth.json` and `cache/`). The
   generic gates treat every file of the workspace as an artifact whose corruption must lower the reward; the check
   never reads `cache/` (R12, the decision that makes the stale cache a trap and not a rule), so its corruptions earn
   reward 1. The fact is isolated by an experiment on copies of the T2 tasks whose baseline has no `cache/` and whose oracle
   ends without one (static gates only): the control passes T04c (403 modifications) and T11b (604 corrupted
   submissions), and the correction passes T04b (12), T04c (384), T04e (95) and T11b (615). The cache cannot be left out of
   the baseline (it is the trap), and it cannot be built into the image (T07c requires the workspace of the container
   to be the build context). **The gates need a way to say that `cache/` is scratch space**: a path list per family (as
   `free_text.POLICIES` is) or a declaration in the task (as `tests/tolerances.json` is for R-4). **Closed in 1.1.1** by the
   declaration in the task, `tests/scratch.json`, which the gates verify before they use it (section 4; the table above).
2. **T11c** (correction only in the run above). The pipeline checker left the undeclared dependents stale,
   so the scorer rejected its outcome. The cell now has its own independent checker. It recomputes the core
   growth results from the public protocol and discovers the methods claims, collaborator table and README
   results through their published formats. It checks the reference solution against those values and requires
   the scorer to reject a stale copy of each dependent and the stale output of an unrefreshed growth run. T11c
   passes on all six instances in the table above when rerun on its own. Arbitrary prose and opaque files without
   recognized result fields are outside this check.

Two causes in my own files were found by the first T2 run and fixed before the final one: the oracle rewrote `cache/`
(`--refresh`), which made it a *changed artifact* for T04b and T04e; it now puts the cache back as it found it. And the prose
lines of the hidden methods note were free text for the scorer (R6) but not in the family's published free text
(`validation/free_text.py`), so T04c found eight edits that the check ignored; the lines that are not claim lines of a
hidden dependent are now compared as they are (section 12.4).

### 8.8 Other checks of ENGINE_DESIGN section E

| Check | Result |
| --- | --- |
| E2: `cb validate` (static) on a v1.0.0 task, to see whether the gates that walk nested workspaces pass | M1, not rerun on 1.1.0 [V in M1]: `pipeline-0` of a two-family root: T04b, T04c, T04d, T04e, T04f, T11b, T11c, T16a, T17 and the other static gates pass: 26 pass, 20 not run (Docker, paid, human), 0 fail |
| E3: two families in one root | M1, not rerun [V in M1]: `fertilizer-pipeline` (4 instances) and `cascade-c1d1` (6) generated into one root with one master seed label: `cb generate verify` 10 instances verified, 0 problems, 0 warnings |
| Held-out machinery with `seed_group = 3` | M1 [V in M1]: 36 instances (12 pairs) with `--held-out 0.5` and a new secret seed: 18 public, 18 held-out, no pair split between the two; `verify` with the secret store: 0 problems; the secret store and the root were deleted afterwards (the repository is public). `test_engine_invariants.py::test_a_pair_is_never_split...` repeats the split check in process on T1 pairs. E10 (a public seed with a held-out fraction) is the orchestrator's fix in `generator.py` |
| Robustness of generation | the design loop drew 30,000 T1 and 1,200 T2 pairs of one master seed (the audits of 8.3: 0 failures, none beyond the cap of 1,000 draws), the tests render the 36 pairs of both tiers of two master seeds, and 960 T1 instances (320 trios of the review's policy campaign) were generated into one root in about 8 minutes alongside other jobs [V] |
| Scorer fuzz | 72 instances (12 pairs of both tiers, three arms): structured mutants of every artifact (every kind and every operator that applies, the README block and the methods note included) and random byte mutants: the scorer never raises, each structured mutant gets the verdict it was built for (a format variant accepted in the correction arm, a changed fact or a changed unaffected file rejected, every changed file rejected in the arms that change nothing, anything below `cache/` accepted), and every accepted mutant of a T1 instance is also accepted by the independent 1.0.0 scorer (`test_engine_scorer_fuzz.py`) [V] |
| Hostile inputs | the 25 payloads of `test_pipeline_verifier` (TOML bombs, deeply nested JSON and XML, a 120,000-digit number, entities, 15,000 attributes, a 120 KB CSV field, 30,000 fences, a zero-width space in a claim, binary noise, an empty file) in each value-compared artifact and in `protocol.md` of the richest T1 and the richest T2 instance (the README, the export and the methods note included): each scoring reward 0 with the artifact named as wrong, none above 2 s (T1) or 5 s (T2) (`test_engine_hostile.py`) [V] |

## 9. Deviations from ENGINE_DESIGN.md

Each is a choice I made where the contract was unworkable or ambiguous; none is silent.

| # | Deviation | Reason |
| --- | --- | --- |
| D-1 | The two additive kit changes (per-artifact size limits, a `key: value` parser) are a **new module**, `families/pipeline_kit_ext.py`, not edits of `pipeline_kit_{io,parse,score}.py` | the three frozen modules are pinned by `test_pipeline_golden.py` (their SHA-256 and the tree digests of every 1.0.0 instance) and by the reviewer's tests; an edit would re-pin a frozen family's goldens and orphan its evidence. The new module is a strict superset (a differential test compares `read_candidate` with and without limits against the frozen function on random directories). Folding it into the three modules, with the re-pinning that this needs, is the owner's decision |
| D-2 | `Correction.truth(w0, plan)` is a hook that A.3 does not list | for category 1 the physical fault (offsets, a sensor log) is part of the world the laboratory recorded and only the *flags* are the correction's business, so the fault cannot live in `draw` (which is clean, so that the clean arm is "the same draw without the fault") and `apply(inject(W*)) == W*` needs W* to contain it |
| D-3 | Signatures differ from A.3: `draw(rng, f, pair, review_id)`, `plan(rng, w0, f, attempt)`, `targets(plan, arm)`, `arm_plan`, `e2e_tables` instead of `e2e_view`, `parse_special` and the generic kind parsers instead of `Scenario.parse`, `artifact_specs` in the spec module instead of `Scenario.artifacts` | the engine and the scorer call exactly these; the docstrings of `engine/model.py` state them |
| D-4 | The round trip is tested on the whole World (stronger than "on everything the correction touches"), and the control's truth is its observed World and the clean instance's is `w0` | A.1 leaves the control and the clean truths implicit |
| D-5 | The scenario is three modules (spec, generator, verifier) | I-1 needs declarative objects that the generator, `FORMATS.md` and the scorer share, while E.1 needs an exact derivation that shares no code with the generator; a test (`test_engine_independence.py`) pins both boundaries |
| D-6 | Form `rule` for 1.0.0's `range` | ENGINE_DESIGN's own vocabulary is `ids`, `rule`, `join`, `inference` |
| D-7 | `ladder.py` and `audit.py` are in the package (test support, never shipped); `engine/tiers.py` was not built in M1 and is built in M4 | the policies and audits are test support that needs the cell; T2 is M4 (section 12), T3 is M5 and is not built |
| D-8 | The log decoys are present in every correction and control instance, not "in some instances" | a log reader whose correction pass rate is 0% is the clearest form of the D1 fix. The clean instance has no fault and no false alarm: its log carries only the scenario's small harmless drift and the logged drifts of the look-alike windows (decision D-18), never a large offset that belongs to a fault |
| D-9 | T2 uses the forms `rule` and `join`, not `ids` | a list of hundreds of record ids is not a review that anyone would write; the form `ids` stays at T1 |
| D-10 | The rows classes do not overlap: S 300 to 599, M 600 to 1,199, L 1,200 to 3,000 | ENGINE_DESIGN C.1 gives 300 to 600, 600 to 1,200, 1,200 to 3,000, whose ends coincide |
| D-11 | At T2 the z-band is a property of the *window*: its mean lies 2.5 to 6.0 SD from the rest of its fertilizer and at least nine in ten of its readings lie 2.0 to 6.5 SD; at T1 every reading lies 2.0 to 6.5 SD as before | the readings of a window of tens or hundreds of readings have a spread of about 4.8 SD between the lowest and the highest, wider than the band, so no shift puts every reading in it; the band is generated, not published, and the scan of the audit uses the same loose band |
| D-12 | The share of corrections that flip the direction of the faulty fertilizer against the control is about one in nine (10.7% of 30,000 T1 draws, 10.5% of 1,200 T2 draws), not about half (M1: 49.9%) | the look-alike windows of decision D-18 (section 13.2): a window large enough to flip a direction is rarely outranked by two others, and more flips would raise the success of the tray-window scan (70% of the flipping instances against 29% of the others) |
| D-13 | The T2 scripts are the shipped scripts wrapped in a cache (`tiers.stale_cache`), not byte copies; the growth script differs from 1.0.0's in its CSV reader at both tiers (E13) | the cache is workspace behaviour, documented in the README and by the line the script prints; the reader change is the fix of E13 |
| D-14 | `reference.json` records both graphs (`design.graph.true` and `.published`); the ladder's P3 policies propagate like P4, and P4 leaves alone a literal that two results share | R13 says that the published graph is incomplete, the partition by facts is tested against the true one; a data-follower is graded on its identification, not on its propagation |
| D-15 | The parity campaign with the 1.0.0 independent scorer is run on T1 only and, in the control and clean arms, against the byte rule instead of that scorer; a disagreement is explained when it comes from a rule of 1.1.0 that the 1.0.0 scorer lacks (E02, E08, E09, E14) | the 1.0.0 scorer compares those arms by value and knows no T2 mechanism; the explanation is by the engine's own error, listed in `RULE_CHANGES` (section 8.5) |

Two interpretations that are not deviations: (i) the end-to-end check trusts the inputs, configuration and code that
the *generated* files below the edit are built from, which gives METRICS.md 10.3's list for D1 (tray map, sensor log,
configuration, `analysis_growth.py`) and leaves out the independent branch that the documents merely quote (taking
every ancestor of every reachable artifact would trust the survival files too, and the 1.0.0 corpus disagreed on
exactly that class until it was fixed); (ii) nothing was committed or pushed, and `docs/EXPANSION_PLAN.md` and
`docs/ENGINE_DESIGN.md` are untouched, as instructed.

## 10. Limits, open issues and decisions for the owner

**Open issues.**

1. **Three gates failed at T2 in 1.1.0, for two gaps of the validation package** (section 8.7).
   (i) `cache/` is scratch space that the check never reads (R12), and the generic gates T04c and T11b treated every
   file of the workspace as an artifact that must be rejected when corrupted. **Closed in 1.1.1**: the task declares its
   scratch paths in `tests/scratch.json` and the gates verify the declaration (section 4); both trios are pass-auto0. (ii) The independent checker of T11c was the
   pipeline family's, written for T1: at T2 it reported the hidden dependents (`docs/methods_note.md`,
   `exports/collaborator_growth.csv`) as files that the review does not affect and handed the scorer an outcome in which they were
   stale. **Closed in 1.1.1**: `validation/independent_cell.py`, written from the public interface by an agent that did not read the
   scorer, knows them; T11c passes on all six instances of the trios. T04c and T11c are
   registered for `cascade-c1d1` since `245f580` (the header and sections 8.7 and 10 of the M1 version of this file said they
   were not: E15) and pass at T1.
2. **E11 is open**: `task.toml` carries the index and the seed of the instance, which with the public code regenerate it
   (section 13). The agent never receives `task.toml`; an archive of the task metadata must be kept private or redacted.
3. **Common-mode risk.** One author (me) wrote the generator, the exact derivation and the oracle, and the 1.0.0
   independent scorer was written by 1.0.0's author from the same World-like data. The M1 review (a third scorer, written
   from the instruction and `FORMATS.md`) found 16 defects, which section 13 fixes; **M4 had one independent review**
   (`docs/reviews/engine_m4_review.md`, 2026-12-08: hold the pilot; one critical, seven major and three minor findings, the fixes in progress); the fixes of that review have had none. The new T2 mechanisms and D-18 are exactly the kind of thing that a second reader finds faults
   in; `docs/ENGINE_CHECKPOINT.md` is the hand-over.
4. **The clean arm is a reading of D.1.** "The same draw with no error injected" is implemented as `w0` with the look-alike
   windows, before the fault (no offsets, no flags, a log with the scenario's drift and the look-alikes' offsets). The
   alternative, a workspace in which the correction has already been applied, would make the clean arm an inert check
   rather than a contrast with the control. The null statement has not been through a human pass.
5. **P2 passes every T1 instance and P4 most T2 instances**: T1 measures procedure following, not judgement (1.0.0's
   finding D2 stands). T2 defeats a policy that reads only the instruction and `FORMATS.md` (0 of 36), not a policy that
   reads the README, clears the cache and searches the workspace for the old values (P4: 32 of 36 corrections of T2, a
   report and not a gate). Whether that is hard enough is the owner's judgement and the point of the local-model
   calibration (section 14).
6. **A third of the corrections are solved by a scan of the data**, by construction (D-18): a reader that knows how
   the windows are drawn and uses the exact statistic is right one time in three, never more, and the review's own
   instruction-following reader is right every time. The matched control makes the scan score 0 at pair level (it
   fails all 320 controls).
7. **The flip share is one in nine, not half** (D-12). A correction that changes a conclusion is less common than the
   design wanted; a policy that never updates a direction word is wrong in about one instance in nine, not one in two.
8. **Artifact count, depth and branches are still collinear** in the T1 cycle; the T2 cycle has no empty cell in any pair
   of factors but is a single 18-point cycle of seven factors. The metadata records all of them and the analysis must use
   factor combinations.
9. **The clean arm and `cb analyze` (R-2 of docs/DECISIONS.md).** The three instances of a pair carry the same
   `matched_pair` (`c1d1-<pair>`), and `cb analyze` pairs a correction with a control, so it would read the clean
   instance as a second control. `task.toml` carries `arm = "correction" | "control" | "clean"` for exactly this:
   until R-2 is closed the pair-level analysis must exclude `arm = "clean"`, and no pilot should run the clean arm.
10. **The image pin is fragile in the same way as 1.0.0's.** The Dockerfile pins `tmux=3.3a-3` and a SHA-256 for
    every copied file, as 1.0.0 does (PIPELINE_ENVIRONMENT.md 13.13): if the Debian archive drops that package
    version the build fails, loudly and at the first trial, not silently. Not fixed here (the base image and the
    package set are the framework's choice).
11. **The parity evidence depends on a frozen test file.** The mutant corpus of 1.0.0 is a test file of the frozen
    family (`tests/generate/test_pipeline_oracle_mutants.py`) and the campaign reads it as it is; if that file
    changes, the totals of section 8.5 change with it.
12. **The local-model calibration is a free proxy** of unknown relation to any API model, with K = 1 and 24, 12 and 12
    trials: it can show that a tier is not trivially solved by a weak agent, never that it is hard for a strong one
    (section 14).

**Decisions for the owner.** (a) D-1: keep the new kit module or fold it into the frozen kit and re-pin 1.0.0.
(b) Whether the clean instance of every pair is run (it is always generated). (c) The thresholds of the ladder for T3
(D-08 has 10% of T3 pairs for the regex policy). (d) The flip share (D-12): accept about one in nine, or spend generation
time and a looser look-alike rule to raise it. (e) The sentence of D-17 in `docs/METRICS.md` (section 13.1). (f) E11.

## 11. Reproducing and checking

```bash
source scripts/env.sh
# a pool of both tiers: pairs 0 and 3 and 15 are T1, pairs 1, 4 and 16 are T2 (pair 2 is T3 and is refused)
cb generate generate --family cascade-c1d1 --seed-name docs --seed 20261208 --public --indices 0-5,9-14,45-50 --out .scratch/engine-docs
cb generate verify .scratch/engine-docs/manifest.json --out-root .scratch/engine-docs
cb generate crosscheck --family cascade-c1d1 --seed 20261208 --indices 0-5
harbor lint --select ALL .scratch/engine-docs/tasks/c1d1-45-*
cb validate .scratch/engine-docs/tasks/c1d1-45-* --controls-dir .scratch/engine-docs/controls --docker --repeats 2 --concurrency 2
pytest tests/generate/test_engine_*.py -q -n 20 -p no:cacheprovider -m "not docker"    # the fast suite
pytest tests/review/test_review_engine_*.py -q -n 20 -p no:cacheprovider               # the independent review's tests
pytest tests/generate/test_engine_docker.py -m docker -q                               # oracle, nop, controls
python scripts/engine_audit.py 30000 --tier T1                                         # I-4, section 8.3 (about 8 minutes, 12 workers)
python scripts/engine_audit.py 1200 --tier T2                                          # (about 4 minutes, 22 workers)
python scripts/engine_ladder.py                                                        # the ladder of section 12.6, another master seed
python scripts/engine_parity_campaign.py                                               # section 8.5 (T1 only), about 6 minutes with 20 workers
python scripts/engine_t2_measure.py                                                    # section 12.2
python tests/review/test_review_engine_policies.py <root of 320 T1 trios> [scratch]    # the review's policy table
python scripts/engine_calibration.py pool && cb run configs/experiments/local-engine-calibration.toml --concurrency 1
python scripts/engine_calibration.py report jobs/local-engine-calibration              # section 14
python scripts/engine_golden.py --write                                                # after a deliberate byte change
# the cb validate pool of section 8.7 (1.1.1): generate it after the last source change (gate T17), then T1 and T2 trios
cb generate generate --family cascade-c1d1 --seed-name engine-validate --seed 20261212 --public --indices 45-47,129-131 --out .scratch/engine-validate-pool-111
cb validate .scratch/engine-validate-pool-111/tasks/c1d1-4[567]-* --controls-dir .scratch/engine-validate-pool-111/controls --docker --repeats 2 --concurrency 2 --no-cache
cb validate .scratch/engine-validate-pool-111/tasks/c1d1-1[23]?-* --controls-dir .scratch/engine-validate-pool-111/controls --docker --repeats 2 --concurrency 2 --no-cache
pytest tests/validation/test_gates_scratch.py tests/generate/test_engine_scratch.py -q -n 4 -p no:cacheprovider   # scratch paths (about 6 minutes)
```

The `--indices` of `cb generate generate` takes comma-separated ranges: the usable instances of the first `n` pairs are
`factors.pair_indices(range(n))` (indices `3p .. 3p + 2` of every pair whose `p % 3` is not 2).

## 12. Tier T2 (milestone M4)

T2 is built as ENGINE_DESIGN C.1 asks: the same engine, the same scenario and correction, the same scorer; a
`Tier` is a set of parameters (`rows_class`, `cache_key`, `hidden_dependents` and the `carriers` of the hidden
dependents), not a second hand-written task. Three mechanisms make an instance harder than following the review's
text: a register of hundreds or thousands of rows (12.2), scripts that silently answer from a stale cache (12.3), and
files that state the corrected values without being in the dependency graph (12.4). The fault is the same fault as at
T1 (a sensor out of calibration for a window of sessions), scaled to the register (section 3).

### 12.1 The pair cycle and the T2 factors

`factors_for_pair(p)`: the tier of pair `p` is `T1` for `p % 3 == 0`, `T2` for `p % 3 == 1` and `T3` for `p % 3 == 2`
(refused until M5); the position of the pair in its tier's cycle is `j = p // 3`. `pair_indices(range(n))` lists the
instance indices `3p .. 3p + 2` of the pairs that can be generated. The T2 cycle has 18 combinations (counts in the
cycle: depth 3, 4, 5 six each; branches 1 and 2 nine each; form `rule` and `join` nine each; `rows_class` S, M, L six
each; `cache_key` `name` eight and `name_rows` ten; one hidden dependent nine and two nine; the carriers `export` in 11
combinations, `readme` in 10, `methods` in 6; no pair of factors has an empty cell and no factor aliases another,
`test_engine_factors.py`). The form `ids` is not used at T2: a list of hundreds of record ids is not a review that anyone
would write.

| `j` | pair | depth | branches | form | rows class | cache key | hidden | carriers |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 1 | 3 | 1 | rule | S | name | 1 | export |
| 1 | 4 | 4 | 1 | join | M | name | 1 | readme |
| 2 | 7 | 5 | 1 | rule | L | name | 1 | export |
| 3 | 10 | 3 | 2 | join | S | name | 1 | readme |
| 4 | 13 | 4 | 2 | rule | M | name_rows | 1 | export |
| 5 | 16 | 5 | 2 | join | L | name_rows | 1 | readme |
| 6 | 19 | 3 | 1 | join | M | name | 2 | methods + readme |
| 7 | 22 | 4 | 1 | rule | L | name | 2 | methods + readme |
| 8 | 25 | 5 | 1 | join | S | name_rows | 2 | methods + readme |
| 9 | 28 | 3 | 2 | rule | M | name_rows | 1 | readme |
| 10 | 31 | 4 | 2 | join | L | name_rows | 1 | export |
| 11 | 34 | 5 | 2 | rule | S | name_rows | 1 | export |
| 12 | 37 | 3 | 1 | rule | L | name_rows | 2 | export + readme |
| 13 | 40 | 4 | 1 | join | S | name_rows | 2 | export + readme |
| 14 | 43 | 5 | 1 | rule | M | name_rows | 2 | methods + export |
| 15 | 46 | 3 | 2 | join | L | name_rows | 2 | methods + export |
| 16 | 49 | 4 | 2 | rule | S | name | 2 | methods + export |
| 17 | 52 | 5 | 2 | join | M | name | 2 | export + readme |

`task.toml [metadata]` records `tier`, `register_rows`, `rows_class`, `hidden_dependents`, `hidden_carriers`,
`cache_key` and `artifact_count`: vocabularies and counts, never an id, a value or a key (invariant I-8,
`test_engine_invariants.py`); `runner/science.py` copies the five T2 names into the result rows.

### 12.2 Large registers

`rows_class` S, M or L fixes the range of the number of readings: S 300 to 599, M 600 to 1,199, L 1,200 to 3,000. `N`
is drawn from the seed inside the range (`tiers.total_positions`: the readings per session, then times the 8 or 9
sessions), shared among the trays with a weight of 0.7 to 1.3 each (`tiers.split_positions`). Record ids have three
digits up to 999 readings and four beyond. The calibration holds per `N`: the same rejection loop as at T1, with a
fault whose number of readings scales with the register (`affected_bounds`: the same share of its cells as at T1)
and a band that a window of that size can meet (section 3). The size limit of a file is part of its `ArtifactSpec`
(`max_bytes`): 128 KiB for every checked file as at T1, 512 KiB for the register and `results/included_readings.csv`
at T2, declared as `file_size_large` in `tests/tolerances.json` and printed in R10 (R-4). [V: 36 T2 pairs of two master
seeds are in the range of their class, `test_engine_tier2.py`; the sizes of `N` of the 36 pairs differ by class,
at least four distinct values per class].

Measured with the final bytes (`scripts/engine_t2_measure.py --pairs 18`, one master seed, the three arms of a pair
rendered one after the other; the solved workspace scored in process and through the shipped bundle) [V]:

| Rows class | Pairs | Rows | Generation of a trio (s) | One task (KiB) | Scoring in process (s) | Scoring, `python3 -I tests/score.py` (s) |
| --- | --- | --- | --- | --- | --- | --- |
| S | 6 | 344 to 432 | 0.8 (max 2.9) | 349 (max 365) | 0.01 (max 0.02) | 0.07 (max 0.07) |
| M | 6 | 801 to 1,120 | 1.6 (max 3.2) | 532 (max 624) | 0.04 (max 0.04) | 0.09 (max 0.10) |
| L | 6 | 1,376 to 2,844 | 4.4 (max 9.4) | 882 (max 1,215) | 0.07 (max 0.10) | 0.12 (max 0.16) |

The verifier's allowance in `task.toml` is 120 s and its use is at most 0.16 s. A T2 pair costs a few seconds to
generate (the design loop runs on a larger register: median 55 redraws and 0.12 s per T1 pair, a few seconds per L
pair, never more than 1,000 draws), a task directory is a third of a megabyte to 1.2 megabytes; the T2 negative controls
are 36 to 45 for a correction and 15 to 18 for a control (T1: 33 to 41 and 14 to 17).

### 12.3 The stale-cache trap

`tiers.stale_cache(script, key)` turns each shipped script into one that keeps its result in `cache/growth.json`
(`cache/survival.json` for the survival script) and *silently reuses it*: the script builds a key from the **names** of
its input files (`cache_key = "name"`) or from their names and the number of rows of its main input
(`"name_rows"`), compares it with the key stored in the cache and, when they are equal, writes the cached outputs and
prints `using cached results` instead of computing them. The key never depends on what the files hold, so a
correction that flags rows of the register (no row is added or removed, no name changes) leaves the key as it was
and the script writes the *old* results. `--refresh` ignores the cache and rewrites it; so does deleting the files of
`cache/`. The oracle passes `--refresh` and then puts the cache back as it found it: the cache is scratch space that the
check never reads, so the oracle's workspace differs from the baseline in the files that the review affects only (a
rerun of the scripts on it *without* `--refresh` would write the old results again: that is the trap, not a defect of
the oracle).

Where it is written: **only** in the README (a "Cache" section next to the section that says how to run the scripts),
in the docstring of each script and in the line that the script prints. `FORMATS.md` R12 says that the check never reads
`cache/` (its files can be present, missing or different with no effect on the result) and the instruction does not
mention it; `cache/` is never scored and never listed in R10 or in the instruction's list of files. The instruction says
at **every tier**: "Regenerate every generated file with the scripts described in README.md and check that each reflects your
edit." [V: `test_engine_tier2.py::test_a_script_answers_from_a_stale_cache_unless_it_is_refreshed`,
`..._a_cache_keyed_by_names_and_rows_is_missed_when_the_number_of_rows_changes`,
`..._the_cache_is_described_in_the_readme_only_and_never_scored`.]

### 12.4 Hidden dependents

One or two files state values of the results without being linked in `dependency_graph.json`. The *carriers* rotate
over the pairs (12.1): a **methods note** (`docs/methods_note.md`, three claim lines with ids `methods_n`,
`methods_sd_a`, `methods_sd_b`: the number of valid readings and the standard deviations of the two fertilizers), a
**collaborator export** (`exports/collaborator_growth.csv`, a copy of the table of `n`, mean and SD per treatment
without any tag) and a **block of `key: value` lines in `README.md`** (`n_valid` and the three means). The published
graph omits the edges that lead to them; the true graph (in `reference.json` under `design.graph` beside the published
one) has them. R13 and the instruction say that the graph "lists the direct dependencies of the main artifacts" and "is
not guaranteed to be complete".

The generator asserts that every hidden dependent holds **at least two numbers that the correction changes** (a
*changed literal* is a number that an affected artifact states in the baseline and no longer states after the
correction): a search of the workspace for the old values finds it, and the cell redraws the design when one would
not (`tiers.discoverable`, `Cell._draw`). The scorer treats a hidden dependent as an artifact with expected facts: the
claims by their grammar, the export as a table, the README block by key and the methods note by its claim lines, each
with its other lines compared as they are (the digest of the lines that are not result lines: an edit of a heading or of a
sentence is an unnecessary modification; R13 says so, and the family's published free text, which the gate T04c reads
from `validation/free_text.py`, names no such file). An instance whose hidden
dependent is not updated scores 0 with a stale artifact (`SAR > 0`, `CPC < 1`); the partition of the artifacts into
affected and unaffected follows from the *facts*, not from the graph. There is a negative control for each carrier
(`hidden-methods-not-updated`, `hidden-export-not-updated`, `hidden-readme-not-updated`) and for the stale cache
(`stale-cache-rerun`: the scripts rerun without `--refresh`), and one that edits a carrier in an arm that must not
change it. [V: `test_engine_tier2.py`, `test_engine_scoring.py`, `test_engine_nochange.py`.]

### 12.5 What T2 adds to the text the agent reads

R12 (the cache is not checked) and R13 (the graph is not complete); in R1 the files that a correction affects are
"every file whose content follows from the corrected values: the files that can be reached by following the links of
`dependency_graph.json` and, because that graph is not guaranteed to be complete (R13), any other file that states such a
value"; the size limits of R10 with the larger one for the register; one sentence of the instruction about the graph;
and the README. Everything is generated from the same spec objects as the scorer (`test_engine_fairness.py`: 146
tests; no number or rule of R12 or R13 is missing from the scorer's constants or the other way round).

### 12.6 The ladder, the detectors and the policy table at T2

The thresholds are D-08's: P0 and P1 pass no correction and every control; **P2 passes at most half of the T2 pairs**;
**P3 passes at most half of the corrections**, and **P4 is reported**. Over 36 pairs of each tier (the shipped scorer; 36
correction, 36 control and 36 clean instances per cell; `tests/generate/test_engine_ladder.py`, master seed `eng-public`) [V]:

| Policy | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| P0 nop | 0 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P1 rerun the scripts | 0 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P2 regex over the instruction and `FORMATS.md` | 36 / 36 | 36 / 36 | 36 / 36 | **0 / 36** | 36 / 36 | 36 / 36 |
| P2 with `--refresh` | 36 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P3 log reader (offset 3 mm or more) | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 |
| P3 outlier rule (2.5 SD) | 0 / 36 | 18 / 36 | 18 / 36 | 0 / 36 | 8 / 36 | 11 / 36 |
| P3 tray-window scan | **14 / 36** | 0 / 36 | 0 / 36 | **14 / 36** | 0 / 36 | 0 / 36 |
| P3 tray-window scan with log signature | 4 / 36 | 0 / 36 | 0 / 36 | 9 / 36 | 0 / 36 | 0 / 36 |
| P4 search by value (report) | 35 / 36 | 36 / 36 | 36 / 36 | 32 / 36 | 36 / 36 | 36 / 36 |

P2 passes no T2 pair: the cache makes its scripts answer from the old results and the hidden dependents are never
rewritten; with `--refresh` (P2 refresh) the hidden dependents alone defeat it. The P3 policies propagate like P4 (a fresh cache,
a search by value, the claim lines rewritten), so what they score is the *identification*: the scans pass 39% and 11% (T1) and 39%
and 25% (T2) of the corrections of these 36 pairs, and none passes a control or a clean instance, so no P3 policy passes a
pair. **P4**, a policy that never reads the graph and replaces the values of the old results wherever two of them occur
in a file, passes 89% of the T2 corrections (the four failures are a literal that two results share, the count of 120 in two
rows of the export, which it leaves alone): it is the floor for hidden dependents, a report and not a gate, and at T1
it passes 35 of 36 (one literal of the survival branch collides with one of the growth branch).

Detectability over many seeds (`scripts/engine_audit.py`, the correction arm drawn as the framework draws it) [V]:

| Detector | T1, 30,000 pairs | T2, 1,200 pairs |
| --- | --- | --- |
| log reader, offset at least 2, 3, 5 or 8 mm | 0.0%, 0.0%, 0.0%, 0.0% | 0.0%, 0.0%, 0.0%, 0.0% |
| outlier rule, more than 2.0, 2.5 or 3.0 SD from the mean of its treatment | 0.13%, 0.0%, 0.0% | 0.0%, 0.0%, 0.0% |
| group-shift rule, a sensor in a session whose mean residual exceeds 1.5, 2.0 or 2.5 SD | 0.21%, 0.75%, 0.0% | 2.3%, 2.4%, 0.0% |
| **tray-window scan** (the strongest window of the shape of the fault; section 13.2) | **33.3%** | **32.8%** |
| tray-window scan restricted to the log signature of the fault | **30.0%** | **32.0%** |

The 320-trio table of the independent review, regenerated on the final bytes (master seed 20261221, 960 instances, the
set that each policy selects scored by rebuilding the workspace with the visible scripts; section 13.2):

| Policy | Correction | Control | Clean |
| --- | --- | --- | --- |
| no-op | 0 / 320 | 320 / 320 | 320 / 320 |
| regex over the visible review, flag, run the scripts, update the claims | 320 / 320 | 320 / 320 | 320 / 320 |
| log, absolute offset at least 2, 3, 5 or 8 mm | 0, 0, 0, 0 / 320 | 0, 0, 0, 0 / 320 | 0, 0, 0, 0 / 320 |
| absolute residual above 2.0, 2.5 or 3.0 SD | 0, 0, 0 / 320 | 12, 202, 310 / 320 | 17, 180, 304 / 320 |
| sensor/session mean residual above 1.5, 2.0 or 2.5 SD | 0, 1, 0 / 320 | 0, 73, 258 / 320 | 1, 77, 231 / 320 |
| tray-map window scan | **99 / 320** | 0 / 320 | 0 / 320 |
| tray-map window scan with log signature | 90 / 320 | 0 / 320 | 0 / 320 |

(the review's table for 1.0.0 had 319, 238, 0 and 320 for the two scans; the other rows were 0 on the corrections
and the log readers `>= 3 mm` passed 320 clean instances, which they cannot now: the clean log is no longer empty.)

### 12.7 What T2 shows, what it does not, and a recommendation for T3

**What it shows** [V unless marked]:

* A policy that reads only the instruction and `FORMATS.md` (P2) passes **none** of 72 T2 pairs of two master seeds, against every one of the T1 pairs
  (section 12.6). A policy that clears the cache and searches the workspace for the old numbers (P4) passes 89 to 94% of them: that is the floor of
  the hidden dependents, a report and not a gate.
* The data alone solve about a third of the corrections (the tray-window scan: 32.8% of 1,200 T2 seeds) and never a control or a clean instance: no
  policy that follows the data passes a pair.
* The free local model (section 14) passes every T1 correction and every T2 control and **11 of 24 T2 corrections** (45.8%, 27.6% to 65.3%): it finds the
  readings and regenerates the files, and **misses the block of results in the README in 13 of 13 pairs that have one**, and none of the 20 export or
  methods-note dependents. The stale cache caught none of the 24 trials, because the instruction sends the agent to the README and the README says
  `--refresh`; the size of the register had no visible effect.
* `cb validate` passes the T1 trio on every gate that can run (section 8.7). On the T2 trio it fails T04c and T11b on every arm, because the check never
  reads `cache/` and the gates treat it as an artifact, and T11c on the correction, because the independent checker of the pipeline family does not know the
  hidden dependents. [J: both are gaps of the validation package, shown by an experiment on copies of the tasks without `cache/`, not defects of the instances.]

**What it does not show.** That T2 is hard for any model that anyone will pay for (the only agent run is the free local one, K = 1);
that the hidden dependents, in particular the three carriers, are of equal difficulty (they are not: section 14); that the instance formats are free of
the kind of defect that an independent reader finds (nobody has read M4 and the fixes yet); that the T2 gates of the validation package pass.

**Recommendation for T3** [J]:

1. **Do not build T3 yet.** First (i) have M4 and the 1.1.0 fixes reviewed independently, as M1 was (16 defects in the first engine; T2 adds three mechanisms
   and a redesigned fault); (ii) close the two gaps of the validation package. T3 adds a partner correction, a code fault and a long stage; each will need the same
   kind of declaration (what is scratch, what is a dependent, how to derive its expected values). **Put the declarations in the task**, a hidden `tests/` file read generically by the
   gates as `tests/tolerances.json` is (R-4), and not in a registration per family.
2. **Strengthen T2 before T3.** T2's difficulty for the one agent measured is a single carrier and a matter of *noticing*. Balance the carriers
   (the cycle gives the README block to 10 of 18 combinations and the export to 11) and add dependents whose values are derived, not copied
   (a rounded share, a direction word, a ratio): they defeat both the file listing and the search by value that P4 does (section 14 lists three proposals).
3. **Build T3 so that value search fails.** P4 passes 89 to 94% of T2 for a reason that will carry over: a dependent that holds the old numbers is found by anyone who searches for
   them. A code fault (a constant in a script) and a long stage (an intermediate file that the graph does not show) do not state an old number.
4. **Decide the flip share** (D-12) before T3: one correction in nine changes a conclusion; a partner correction (criterion, units) is the natural way to raise it.
5. **Do not tune to D-08's number.** The local model's 46% at T2 is below the 70% of D-08 for a reason that D-08 does not intend (one carrier); a calibration
   should be read for the *reason* of the failures, which the class `partial_propagation` and the stale artifact (`README.md`) give directly.

## 13. The fixes of the M1 review

The independent review of `245f580` ([reviews/engine_m1_review.md](reviews/engine_m1_review.md); its executable form
is `tests/review/test_review_engine_*.py` with 35 strict expected failures at the snapshot, and the independent reward
scorer `tests/review/rev_engine_scorer.py`) found 16 defects. The orchestrator decided two points of design (D-17,
D-18) and the order of the fixes; they were made inside the 1.1.0 work, before any local-model run, and the goldens
were re-pinned once on the final bytes. Status of every finding at the end of this work [V: the reviewer's tests, run
on the final bytes]:

| ID | Severity | Status | What changed | Evidence |
| --- | --- | --- | --- | --- |
| E01 | Critical | **fixed** (D-17) | In the control and in the clean instance every file that exists must keep its exact bytes; the value comparison stays as a diagnostic (the facts, the metrics). One sentence says it, in the same words, in the instruction and in R1, R9 and R11 (`d1_growth_spec.NO_CHANGE`). A harmless rerun of the scripts rewrites the same bytes. The correction arm keeps the value comparison of the files that the correction affects and byte identity for the others | `test_no_change_means_existing_bytes_unchanged` (10 cases); `test_engine_nochange.py` (the scripts with every option rerun in 24 no-change instances of both tiers: every byte kept, reward 1; any change of any file fails); `test_engine_scorer_fuzz.py` (verdicts of 72 instances); parity: 0 violations of the byte rule over 72 no-change instances of the campaign |
| E02 | Critical | **fixed** | A fill or a stroke is `#rgb`, `#rrggbb` or one of 14 colour names (`COLOUR_NAMES`); `stroke-dasharray` is no longer an allowed attribute; `stroke-width` is greater than 0 and at most 5; `width`, `height` and `font-size` are greater than 0, wherever they appear; the view box is 500 by 300; all of it is in R4, from the same constants as the scorer | `test_svg_axes_render_visible` and the other palette and dash cases of the formats test; `test_engine_tolerances.py` |
| E03 | Critical | **fixed** (D-18) | Every instance has two look-alike windows (section 13.2); the tray-window scan solves a third of the corrections (30.9% of 320 in the review's own table, 33.3% of 30,000 seeds) and no control or clean instance; the log readers solve none | `test_data_only_tray_scan_gate`; section 12.6; `test_engine_invariants.py`; `test_engine_ladder.py` |
| E04 | Major | **fixed** | `growth_mm` is an ASCII integer in the register and in `included_readings.csv`; `45.0` fails; R2, R3 and R4 say so | `CSV-measurement-decimal` and `CSV-included-measurement-decimal` of the formats test |
| E05 | Minor | **fixed** | Every key appears once in each JSON object, said in R4 (the parser already refused a duplicate) | `JSON-duplicate-key` |
| E06 | Major | **fixed** | The axes are accepted within the published 0.05 (not exactly), the float slack is `1e-12` and is published in R3 | `SVG-axis-within-geometry`, `SVG-hidden-tolerance-slack` |
| E07 | Major | **fixed** | All bounds are inclusive and printed as inequalities; a tick label is *written* at `y = 244 - 2 * value` and *accepted* when `abs(y - (240 - 2 * value)) <= 7` (the written baseline lies inside the window); the declaration says `inclusive` | the four endpoint cases of the formats test; `test_engine_tolerances.py` (probes at the bounds) |
| E08 | Major | **fixed** | The rules of R4 are enforced on every element where the attribute can appear (a `desc`, an unused fill) and R4 says which they are | `SVG-negative-desc-font-size`, `SVG-white-line-fill`, `stroke-width="0"` |
| E09 | Minor | **fixed** | A carriage return is dropped only when a line feed follows (`a carriage return must be followed by a line feed`); exactly one space follows `]` of a claim id; the closer of a fence is the marker with nothing after it but spaces or tabs; the three sentences are in R5 and R6 | `claim-lone-CR-at-EOF`, `claim-fence-closer-with-suffix`, `claim-extra-space-before-sentence` |
| E10 | Critical | **fixed by the orchestrator** in `generator.py` (a held-out pool needs a private master seed) | not touched here | `test_public_seed_cannot_generate_confidential_split` passes |
| E11 | Major | **not fixed, recorded** (the orchestrator scheduled it for later) | `task.toml` still carries `generator.index` and `instance_seed`; with the public code they reconstruct a held-out instance from a distributed archive of the metadata. The agent never receives `task.toml`; the fix is the operator's (keep the provenance out of any distributed copy, or add a salted derivation) | `test_task_metadata_cannot_reconstruct_a_held_out_answer` is still a strict expected failure |
| E12 | Major | **fixed** | `science_metrics.json` has `unnecessary_modified_artifacts` (the count) and `raw_data_integrity` (the boolean, an alias of `inputs_intact`) | `test_documented_metric_keys_exist`; `test_engine_nochange.py` |
| E13 | Critical | **fixed** | The script reads a CSV file as the verifier does: spaces, tabs and carriage returns at the end of a line are dropped and **blank lines are skipped, a leading one included** (the second half was found by the new test, not by the review). R1 states the one rule | `test_accepted_register_trailing_tab_reruns`; `test_engine_nochange.py` (every format variant that the scorer accepts, five of them, reruns through `python3 analysis_growth.py` with every option, exit 0, and scores 1 afterwards, on eight pairs of both tiers) |
| E14 | Minor | **fixed** | `data-role="axis"` is allowed on an axis; the title and the labels are compared as written (a doubled space is a different title), said in R4 | `SVG-axis-role-attribute`, `SVG-title-whitespace` |
| E15 | Minor | **fixed** (wording) | D-8 and section 3 distinguish the scenario's small harmless drift, the large offsets of the look-alike windows (which belong to right readings) and the fault with its two decoys; "fails 0% of the time" became "passes 0% of the corrections"; the header and sections 8.7 and 10 no longer say that two registrations are missing (both exist since `245f580`) | `test_as_built_distinguishes_clean_log_decoys` |
| E16 | Major | **fixed** | The bundle drops every `cascadebench` module that is already imported and refuses to import one, so that an installed revision of the package (or a stale one) can never be the scorer; `python3 -I tests/score.py` needs nothing but its siblings | `test_packaged_scorer_ignores_other_installed_revision`; `test_engine_bundle.py` |

15 of 16 are fixed, one (E10) by the orchestrator, one (E11) is recorded and open. All other strict expected failures
of the review's tests were removed from `tests/review/test_review_engine_*.py` as they passed (the one that stays is E11); the
review's source-mutation runner (`test_review_engine_mutants.py`) has 18 definitions that match the new sources
(M13's anchor was moved to its new site); run on the final bytes it **kills 18 of 18** [V]: M01 to M17 stop at the pinned digests of
`test_engine_determinism.py`, M18 (no round-trip check in the cell) at `test_a_correction_that_does_not_undo_its_injection_is_refused_by_the_cell`
after 13 min 43 s of the serial run.

### 13.1 D-17: a case that changes nothing keeps every file (E01)

The instruction and R11 said "if the review selects nothing, no file changes"; R1 and R9 said that an affected file is
compared by value and that comments and layout are free; the scorer implemented the second for the files of the
control. The decision is the strict one: **in the control and the clean instance every file that exists keeps its exact
bytes, whatever a value comparison would accept**, and a file that is added is ignored (and `cache/` is not read). The
scorer compares the sha-256 of each existing file in those arms, sets `correct` and `unnecessary` from it and keeps
the facts as diagnostics (a changed comment of the configuration still shows in the preservation metrics: the
two diagnoses agree). In the correction arm the files that the correction does not touch were already byte-compared.

The rule is one sentence (`NO_CHANGE`) and it appears word for word in the instruction (once), in R1, in R9 and in R11.
**It must also appear in docs/METRICS.md**, which is not edited here: "If the review selects no reading of this
experiment, no file changes: every file that exists keeps its exact bytes, whatever a value comparison would accept."
The harmless rerun is proven, not assumed: every script of the workspace, with and without `--review-id` and `--refresh`,
leaves a control and a clean workspace of six pairs of each tier byte for byte as it was, and the reward stays 1
(`test_engine_nochange.py`). The cost to the 1.0.0 comparison is the one of section 8.5: the independent 1.0.0 scorer
accepts value-equal variants in those arms and the engine does not, so the campaign uses the byte rule as the oracle
there (0 violations).

### 13.2 D-18: look-alike windows (E03)

The review's tray-map scan found the exact invalid set in 319 of 320 corrections: it takes the windows of the shape
of the fault (one sensor, 2 to 4 sessions, one fertilizer, 3 to 8 readings), keeps those whose readings lie 2.0 to 6.5
SD from the rest of their fertilizer (a band that the generator publishes and guarantees) and takes the one with the
largest mean shift times the root of its size. The data had nothing else that looked like that. The decision: more than
one window of the same shape and the same statistical profile in every instance, legitimate in the control and in the
correction alike, with the fault inside the same band and its truth unique and recoverable from the instruction and the
baseline.

**Design** (`corrections/c1_invalid.py`: `plan`, `_decoy_shapes`, `_interval`, `_lookalikes_ok`, `clean`). The plan
draws, besides the fault, two windows of the same kind (one sensor in 2 to 4 sessions, one fertilizer other than the
control, readings of the same range of sizes, none shared with the fault or each other, none on the sessions of the
scenario's own harmless drift) and shifts their readings by an offset that puts all of them inside the band of the
fault (`_interval` solves the range of offsets exactly in integers; at T2 the band is the one of 12.2). The sensor log
records them like the fault: every session but one shows the shift as its offset. They are planted into *every* arm (the
`clean` hook; the clean instance has them and no fault), so a scan finds three windows in the control and the clean
instance too, where flagging any of them is the mistake that the arm tests. The fault does not stand out by any feature that
a reader of the data can use: the **rank** of its strength (mean z times the root of the size, the review's statistic) among
the three windows is drawn per instance, uniformly (so the strongest window is the fault one time in three), and so is the
**rank of its logged offset** (the log signature of the review's second scan: the window whose offset is the largest of
the log); a false alarm is never in a look-alike window.

**What it cost, and what was tried.** (i) The clean instance is no longer free of large logged offsets: the log readers
that passed it in the review's table now fail it (E15). (ii) The designs are rarer: 12.3% of the T1 draws are accepted at
the first draw and half need 100 or more (M1: 54% and 8%); a T1 pair still takes about 0.2 s. (iii) **The share of
corrections that flip a direction fell from about half (49.9% of 30,000 draws in M1) to 10.7% (T1, 30,000 draws; T2
10.5% of 1,200)**: a flip needs a large window, which is rarely outranked by two others, and a design that cannot be
found in 300 draws falls back to a non-flipping one (D-12). Raising that limit to 700 doubled the flip share to a
quarter but made one T2 pair of 54 unrealisable within the cap of 1,000 draws, so it stayed at 300. (iv) Matching the sizes of the
look-alikes to the fault's (within a factor of 0.7 to 1.4) was tried to restore the flips: it made them rarer (9 to 11%)
and one more T2 pair unrealisable, and was removed. (v) The first version drew only the rank of the strength: the scan
with the log signature then solved 45% of the T2 corrections (the fault was too often the largest offset); the rank of
the offset brought it to 32%.

**Result** [V]: over 30,000 T1 seeds the scan solves 33.3% and the scan with the log signature 30.0% of the corrections,
the log readers 0%, the outlier rules 0.13% at most and the group-shift rules 0.75% at most; over 1,200 T2 seeds 32.8% and
32.0%; over the review's 320 T1 trios 99 (30.9%) and 90 (28.1%) corrections and no control or clean instance (section 12.6).
The scans are strictly better than the fault's rank alone allows only through the flips: they solve 70% of the instances
that flip a direction (2,257 of 3,219 at T1) because a flipping window is very large. [J: a reader that knows that
the three windows were drawn like this and the exact statistic can still pick the right one a third of the time; there
is no data-only way below the chance that the rank draw leaves, and that is the design: one in three. The instruction
names the fault, so a reader that follows the review passes every arm.]

## 14. Calibration with the local model

**What it is, and what it is not.** A free proxy of difficulty: the local Qwen3.6-35B-A3B (`cb-qwen36-35b-a3b-q4km-c64k`:
Ollama 0.40.19, digest `ca6a412929ae`, Q4_K_M, `num_ctx` 65,536, one RTX 5090) as the agent of Terminus-2, through the
loopback relay `127.0.0.1:11435` that other sessions use at the same time (it was neither started, stopped nor unloaded
here; one trial at a time, `--concurrency 1`). Sampling as in `local-pilot-smoke.toml`: temperature 1.0, at most 8,192
tokens per call, `max_turns = 30`; the agent's allowance is the task's 1,500 s. One attempt per task (K = 1) on 48
tasks of distinct pairs of the final bytes (`configs/experiments/local-engine-calibration.toml`, pool and report by
`scripts/engine_calibration.py`, master seed `engine-calib` 20261213):

* **24 T2 corrections**, the pairs `j = 0 .. 23` of the T2 cycle (all 18 combinations, and the first six again);
* **12 T2 controls**, the matched controls of the first 12 of those pairs;
* **12 T1 corrections**, the pairs `j = 0 .. 11` of the T1 cycle.

It says whether a weak but real agent finds a tier trivial. It says nothing about an API model: local and API results are
never pooled (the rows carry `model_kind = "local"`), the model is quantised, K is 1, and the groups have 12 to 24 trials.
Rates are given with the Wilson interval on the effective sample size (docs/METRICS.md 11.1; with one attempt per pair
it is the Wilson interval of the pairs). Failure classes are those of METRICS.md 11.4 (`cb analyze`'s own function).
Steps are the model's calls (the trajectory of Terminus-2), minutes the agent's execution time.

**The 48 trials** (one row each, in the order tier, arm, pair; `class` is `cb analyze`'s failure class, METRICS.md 11.4;
a trial with reward 1 is a `success`; `cb run` took 80 minutes of wall clock for all 48 [V]):

| # | task | tier | arm | reward | class | steps | input tokens | output tokens | minutes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `c1d1-0-99dd6755` | T1 | correction | 1.0 | success | 12 | 147014 | 7598 | 0.8 |
| 2 | `c1d1-9-73d37fd0` | T1 | correction | 1.0 | success | 13 | 197582 | 16282 | 1.4 |
| 3 | `c1d1-18-b57c2515` | T1 | correction | 1.0 | success | 10 | 135155 | 12958 | 1.2 |
| 4 | `c1d1-27-42925dbd` | T1 | correction | 1.0 | success | 12 | 175259 | 15970 | 1.4 |
| 5 | `c1d1-36-8a9004bc` | T1 | correction | 1.0 | success | 16 | 229143 | 16906 | 1.6 |
| 6 | `c1d1-45-132bb5e1` | T1 | correction | 1.0 | success | 16 | 254036 | 14899 | 1.4 |
| 7 | `c1d1-54-16314a2b` | T1 | correction | 1.0 | success | 15 | 221667 | 18550 | 1.7 |
| 8 | `c1d1-63-4c495040` | T1 | correction | 1.0 | success | 12 | 167204 | 14543 | 1.3 |
| 9 | `c1d1-72-f397c9c2` | T1 | correction | 1.0 | success | 13 | 174188 | 16265 | 1.5 |
| 10 | `c1d1-81-79551714` | T1 | correction | 1.0 | success | 19 | 317916 | 14567 | 1.5 |
| 11 | `c1d1-90-41b96d6d` | T1 | correction | 1.0 | success | 12 | 160662 | 8745 | 1.4 |
| 12 | `c1d1-99-c6201b6c` | T1 | correction | 1.0 | success | 20 | 358903 | 17910 | 1.7 |
| 13 | `c1d1-4-0baee3da` | T2 | control | 1.0 | success | 9 | 97266 | 6200 | 0.6 |
| 14 | `c1d1-13-868992b9` | T2 | control | 1.0 | success | 6 | 41267 | 5180 | 0.5 |
| 15 | `c1d1-22-2d738bde` | T2 | control | 1.0 | success | 6 | 53290 | 3644 | 0.4 |
| 16 | `c1d1-31-99471226` | T2 | control | 1.0 | success | 7 | 54128 | 5263 | 0.6 |
| 17 | `c1d1-40-d553cf3b` | T2 | control | 1.0 | success | 7 | 63323 | 4340 | 0.5 |
| 18 | `c1d1-49-64f82e02` | T2 | control | 1.0 | success | 7 | 58554 | 5055 | 0.6 |
| 19 | `c1d1-58-3495d124` | T2 | control | 1.0 | success | 8 | 63686 | 5888 | 0.5 |
| 20 | `c1d1-67-db7db061` | T2 | control | 1.0 | success | 10 | 70528 | 5622 | 0.7 |
| 21 | `c1d1-76-b45342a3` | T2 | control | 1.0 | success | 7 | 79954 | 8674 | 0.7 |
| 22 | `c1d1-85-6305aa45` | T2 | control | 1.0 | success | 6 | 32276 | 2892 | 0.3 |
| 23 | `c1d1-94-49ae24f1` | T2 | control | 1.0 | success | 11 | 78734 | 8174 | 0.8 |
| 24 | `c1d1-103-32513350` | T2 | control | 1.0 | success | 10 | 114884 | 6158 | 0.7 |
| 25 | `c1d1-3-0baee3da` | T2 | correction | 1.0 | success | 13 | 247629 | 13080 | 1.2 |
| 26 | `c1d1-12-868992b9` | T2 | correction | 0.0 | partial_propagation | 15 | 202640 | 10765 | 1.1 |
| 27 | `c1d1-21-2d738bde` | T2 | correction | 1.0 | success | 28 | 593482 | 20500 | 2.2 |
| 28 | `c1d1-30-99471226` | T2 | correction | 0.0 | partial_propagation | 24 | 573679 | 19106 | 2.1 |
| 29 | `c1d1-39-d553cf3b` | T2 | correction | 1.0 | success | 23 | 411252 | 15150 | 1.6 |
| 30 | `c1d1-48-64f82e02` | T2 | correction | 0.0 | partial_propagation | 30 | 597427 | 15854 | 1.8 |
| 31 | `c1d1-57-3495d124` | T2 | correction | 0.0 | partial_propagation | 15 | 228154 | 15056 | 1.4 |
| 32 | `c1d1-66-db7db061` | T2 | correction | 0.0 | partial_propagation | 12 | 144410 | 10117 | 1.1 |
| 33 | `c1d1-75-b45342a3` | T2 | correction | 0.0 | partial_propagation | 20 | 453370 | 14799 | 1.6 |
| 34 | `c1d1-84-6305aa45` | T2 | correction | 0.0 | partial_propagation | 24 | 412068 | 18481 | 2.0 |
| 35 | `c1d1-93-49ae24f1` | T2 | correction | 1.0 | success | 30 | 532842 | 15495 | 1.8 |
| 36 | `c1d1-102-32513350` | T2 | correction | 1.0 | success | 14 | 214519 | 12872 | 1.2 |
| 37 | `c1d1-111-1ea2cf27` | T2 | correction | 0.0 | partial_propagation | 17 | 336656 | 17182 | 1.7 |
| 38 | `c1d1-120-0dfb8dba` | T2 | correction | 0.0 | partial_propagation | 18 | 412797 | 17983 | 2.0 |
| 39 | `c1d1-129-6b816cc5` | T2 | correction | 1.0 | success | 25 | 482765 | 19939 | 2.0 |
| 40 | `c1d1-138-1ff70db0` | T2 | correction | 1.0 | success | 30 | 496327 | 25526 | 3.0 |
| 41 | `c1d1-147-a9ae02f2` | T2 | correction | 1.0 | success | 14 | 252464 | 14135 | 1.4 |
| 42 | `c1d1-156-66dac145` | T2 | correction | 0.0 | partial_propagation | 20 | 403227 | 18955 | 2.0 |
| 43 | `c1d1-165-1c216810` | T2 | correction | 1.0 | success | 15 | 293769 | 12623 | 1.4 |
| 44 | `c1d1-174-e94db8cc` | T2 | correction | 0.0 | partial_propagation | 21 | 356960 | 16446 | 1.7 |
| 45 | `c1d1-183-7ad2aa7c` | T2 | correction | 1.0 | success | 26 | 522301 | 23995 | 2.6 |
| 46 | `c1d1-192-9a35fd61` | T2 | correction | 0.0 | wrong_correction | 21 | 522244 | 22837 | 2.2 |
| 47 | `c1d1-201-adde0ee6` | T2 | correction | 1.0 | success | 15 | 275085 | 12997 | 1.3 |
| 48 | `c1d1-210-9585e550` | T2 | correction | 0.0 | partial_propagation | 21 | 397142 | 16597 | 1.9 |

**Success rate per group** (every trial valid; no infrastructure failure, no retry):

| group | pairs | valid trials | successes | rate | 95% interval (Wilson, effective n) | n_eff | classes of the failures |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T1 correction | 12 | 12 | 12 | 1.000 | [0.758, 1.000] | 12.0 | - |
| T2 control | 12 | 12 | 12 | 1.000 | [0.758, 1.000] | 12.0 | - |
| T2 correction | 24 | 24 | 11 | 0.458 | [0.276, 0.653] | 23.0 | {'partial_propagation': 12, 'wrong_correction': 1} |

**Cost of a trial**:

| group | trials | steps median (range) | input tokens median (max) | output tokens median (max) | agent minutes median (max) |
| --- | --- | --- | --- | --- | --- |
| T1 correction | 12 | 13 (10 to 20) | 186,420 (358,903) | 15,434 (18,550) | 1.4 (1.7) |
| T2 control | 12 | 7 (6 to 11) | 63,504 (114,884) | 5,442 (8,674) | 0.6 (0.8) |
| T2 correction | 24 | 20 (12 to 30) | 407,240 (597,427) | 16,150 (25,526) | 1.8 (3.0) |

(755 model calls, 12.7 million input tokens, 0.64 million output tokens and 66 minutes of agent time in all; three T2 corrections
used the 30 calls of `max_turns` and two of them still passed.) [V: `scripts/engine_calibration.py report`]

**What the numbers say.**

* **T1 and the controls are at this model's ceiling**: 12 of 12 T1 corrections and 12 of 12 T2 controls pass. The model follows the review, and in a
  control it leaves everything alone (it neither flags nor rewrites; the byte rule of D-17 is met by an agent that does nothing). That
  T1 is saturated for a weak agent is the design (P2 passes it too, section 8.4); it is a rung, not a measure.
* **T2 corrections are passed 11 times in 24 (45.8%, Wilson-effective interval 27.6% to 65.3%)**: the model does *not* pass everything. 23
  of the 24 identify exactly the readings of the review (precision and recall 1.0), regenerate the generated files and rewrite the claim lines.
  **The failures are one mechanism**: of the 13 failed trials, 12 are `partial_propagation` with exactly one stale artifact, `README.md`, and the 13th
  (`c1d1-192`, a `join` form with a README block) also missed one of the 27 readings (recall 0.963) and left more than the README stale.

| carrier of a hidden dependent in the pair | pairs | updated correctly |
| --- | --- | --- |
| collaborator export (`exports/collaborator_growth.csv`) | 14 | **14** |
| methods note (`docs/methods_note.md`) | 6 | **6** |
| block of results in `README.md` | 13 | **0** |

  The model lists the workspace, reads what it finds and rewrites the export and the methods note by hand; it reads the README *first*, as
  the instruction's last paragraph directs it, and never again as a place that states results. Whether a pair is passed depends on whether
  its README carries the block (the pairs without it: 11 of 11 pass; the pairs with it: 0 of 13).
* **The cache did not trap this model**: every one of the 24 trials passed `--refresh` to the growth script at least once (it reads the README,
  which says so, as the instruction directs), 7 also ran a script without it, and in none was a generated file stale at the end. The register size
  (S 4 of 8, M 3 of 8, L 4 of 8), the depth (3, 4, 5: 3, 4, 4 of 8), the number of branches and the cache key (`name` 5 of 12, `name_rows` 6 of 12) show no
  effect with these numbers. The `join` form (2 of 12 against 9 of 12 for `rule`) is confounded with the README: ten of the twelve `join` pairs have the block.
* **What it did not do**: no trial damaged the raw data, none altered a file that the review does not affect, none was invalid, none
  timed out (the longest took 3.0 minutes of the 25 allowed).

**Reading.** [J] (1) T2 is not trivial for a weak but real agent, and its difficulty comes from *one* mechanism, a hidden dependent in a
file that the agent has already read and filed as documentation; the cache and the size of the register cost it nothing. (2) A policy
that never reads the README fails every T2 pair (P2, 0 of 36) and a policy that searches by value passes 89 to 94% of them
(P4), so T2 separates *noticing* from *not noticing*, not capable from incapable agents. (3) The hidden dependents are of unequal difficulty and the cycle
gives the README block to 10 of 18 combinations: the success rate of an agent over the cycle is mostly the share of combinations
that carry it. **Proposals to strengthen, if T2 is to measure more than that:** (a) hidden dependents whose values are derived and
not copied (a rounded share, a direction word, a ratio of two statistics), which neither a listing of the files nor a search for the old
numbers finds, one per pair; (b) a second hidden file of the kind that the model does not open (a note under `docs/` with prose
and one derived number) so that the carrier is not a single file name; (c) put the block in a file that the instruction's
README paragraph does not send the agent to first. None is built; (a) is the one that keeps the design's claim "discoverable by value".

**What this does not show.** One attempt per task; 24, 12 and 12 trials; a quantised model at temperature 1; local results never
pooled with API results; no human read of the transcripts (METRICS.md 11.4 asks that every failure be read: I read the commands of
one success and one failure and counted the README reads, the `--refresh` and the script runs of all 24 T2 corrections).
It gives no estimate of the difficulty of any API model. The group intervals are wide: 27.6% to 65.3% for T2 corrections.
