# The engine as built (milestone M1): the cell `cascade-c1d1` at tier T1

Status: **built and tested, not reviewed**. Written 2026-12-08 against the working tree at `152ac5c` (other
agents' uncommitted work included; nothing of this milestone is committed). It is the as-built companion of
[ENGINE_DESIGN.md](ENGINE_DESIGN.md) (the contract; its section A.3 and A.6 are the reference for the
interfaces and the invariants) and of [PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) (the family
that this engine re-implements and does not replace). Nothing here costs money: no paid model, no
gateway, no ledger; the local language model was not used.

**How claims are labelled.** **[V]** verified: I ran it in this session and the number or result is the
one printed; **[D]** documented elsewhere and not re-checked; **[J]** my judgement or estimate. A
statement without a label is a description of the code, which the tests of section 8 exercise.

Contents: [1 summary](#1-summary) - [2 module map](#2-module-map) - [3 the flow of one pair](#3-the-flow-of-one-pair) -
[4 the cell](#4-the-cell-cascade-c1d1) - [5 how to add a correction, a scenario or a cell](#5-how-to-add-a-correction-a-scenario-or-a-cell) -
[6 invariants and tests](#6-invariants-and-the-tests-that-enforce-them) - [7 against fertilizer-pipeline 1.0.0](#7-against-fertilizer-pipeline-100) -
[8 evidence](#8-evidence) - [9 deviations](#9-deviations-from-engine_designmd) - [10 limits and open issues](#10-limits-open-issues-and-decisions-for-the-owner) -
[11 reproduce](#11-reproducing-and-checking)

## 1. Summary

One standard-library engine (`src/cascadebench/generate/engine/`), one scenario (D1, pot growth:
`scenarios/d1_growth*.py`), one correction (category 1, invalid measurements: `corrections/c1_invalid*.py`)
and one cell binding them (`cells/c1d1.py`), exposed as the family **`cascade-c1d1` 1.0.0** (slug `c1d1`,
`seed_group = 3`) by a thin pydantic wrapper (`families/cells.py`). Each pair of indices `3p`, `3p + 1`, `3p + 2`
is a correction, its matched control and a clean instance (the same experiment without the fault). Only
tier **T1** is enabled; a cell asked for T2 or T3 fails with `UnimplementedTier` naming the milestone.

What it is for: it is the acceptance test of the engine. It keeps the file names, the file formats and the
claim grammar of `fertilizer-pipeline` 1.0.0, so that 1.0.0's independent scorer and mutant corpus run
unchanged against its instances (section 8.5), and it applies the lessons of the 1.0.0 reviews (section 7).

Results in one table (details in section 8):

| Question | Answer |
| --- | --- |
| New tests | 319 in 17 files: 318 fast tests pass in 120 s (six workers), 1 Docker test (section 8.6) [V] |
| Oracle, no-op, negative controls (every arm of 18 factor combinations) | oracle 1 on all; no-op 0 / 1 / 1; every control 0 [V] |
| Round trip `apply(inject(W*)) == W*` | 320 plans, two master seeds [V] |
| Detectability (I-4), 30,000 seeds | no data-only detector solves more than 10.0% of correction arms [V] |
| Ladder (36 pairs) | P0, P1 fail every correction; P2 passes 36 of 36 per arm; P3 passes 0 of 36 corrections [V] |
| R-4: every published numeric tolerance declared in the task | `tests/tolerances.json`, 12 entries from the same table as `FORMATS.md` and the scorer; 52 probes just inside and outside pass or fail as declared; nine loosened scorers are caught (section 4, `test_engine_tolerances.py`) [V] |
| Parity with the 1.0.0 independent scorer and corpus | 316,708 mutants of 108 instances: 0 reward disagreements, 0 crashes, 1 documented partial-credit difference (section 8.5) [V] |
| Real Harbor trials (free agents) | `test_engine_docker.py`: `harbor lint --select ALL` on 6 tasks, 12 oracle and nop trials with the expected rewards, 8 negative controls as real trials, no leftovers; `cb validate --docker`: oracle and nop twice on each arm, every Docker gate passes [V] |
| `cb validate` | correction 39 pass, control 36, clean 36; one fail (T04c) and one not run (T11c) on each arm, both for want of a registry entry in files I may not edit (they pass with an in-process registration); paid and human gates outstanding [V] |

## 2. Module map

All under `src/cascadebench/generate/`. Every module except `families/cells.py` imports only the standard
library and the project's own standard-library modules, so `cb generate crosscheck` runs them under other
interpreters (`tests/generate/test_engine_independence.py` checks the imports with `ast`).

| File | Lines [V] | Owns |
| --- | --- | --- |
| `engine/model.py` | 487 | frozen dataclasses (`Tier`, `Factors`, `ArtifactSpec`, `ClaimSpec`, `EditRule`, `Section`, `Step`, `Built`), the World specification and `validate_world`, the `Scenario` and `Correction` protocols |
| `engine/factors.py` | 167 | pair to factors (the T1 cycle of 1.0.0 and the 54-pair cycle), the tier gate, the vocabularies of `task.toml` |
| `engine/layers.py` | 136 | the true graph, the published graph, depth, reachability, `dependency_graph.json` |
| `engine/documents.py` | 225 | the claim table, the no-claim zone block and the generation of `FORMATS.md` from spec objects |
| `engine/instruction.py` | 61 | instruction blocks, each mapped to the `FORMATS.md` rules that explain it |
| `engine/solution.py` | 172 | `solve.sh` skeleton, step renderers, the generic negative-control operators |
| `engine/workspace.py` | 105 | Dockerfile with a pinned SHA-256 per file, the isolation overlay (imported from the framework), `test.sh`, the family's part of `task.toml` |
| `engine/reference.py` | 65 | `tests/reference.json`: both Worlds, the plan, the factors, the SHA-256 of every file; and `tests/tolerances.json`, the declaration of the published numeric tolerances (R-4, section 4) |
| `engine/cell.py` | 454 | `Cell`: draw, plan with bounded redraws, truth, inject, render, controls; the three pure functions the framework calls |
| `engine/scorer.py` | 306 | the generic `score()`; copied into every task as `tests/score.py` |
| `engine/ladder.py`, `engine/audit.py` | 237, 144 | test support, never shipped: the scripted policies P0 to P3; calibration and detectability audits |
| `scenarios/d1_growth_spec.py` | 675 | the declarative part of D1 shared by generator, `FORMATS.md` and scorer: artifacts, graph, claim grammar, vocabulary, figure schema, section texts, and the `TOLERANCES` table (the one source of every numeric tolerance) |
| `scenarios/d1_growth.py` | 642 | generator side: the clean World, the baseline files, the oracle's rebuild and document steps, instruction blocks |
| `scenarios/d1_growth_verify.py` | 496 | verifier side: exact `derive_expected` (Fractions), figure parser, tolerances; imports no generator code |
| `scenarios/d1_growth_analysis.py`, `d1_survival_analysis.py` | 250, 95 | the two scripts shipped in the workspace (byte copies of 1.0.0's, section 7) |
| `corrections/c1_invalid.py` | 789 | plan, truth, inject, apply, statements, misreadings, forbidden literals, steps, wrong routes, `FORMATS.md` sections |
| `corrections/c1_invalid_verify.py` | 61 | verifier side: targets, what the candidate chose, the candidate's tables for the end-to-end check |
| `cells/c1d1.py` | 22 | the cell: five names and `TIERS_ENABLED = ("T1",)` |
| `families/cells.py` | 72 | `CellParams` (pydantic), `make_cell_family`, `CascadeC1D1Family` |
| `families/pipeline_kit_ext.py` | 125 | the additive kit module: per-artifact size limits and a `key: value` parser (section 9, D-1) |

Shipped into every task's `tests/`: `score.py` (= `engine/scorer.py`), `engine_model.py`, `engine_layers.py`,
`scenario_spec.py`, `scenario_verify.py`, `correction_verify.py`, the three kit modules, `pipeline_kit_ext.py`,
`reference.json`, `tolerances.json` (hidden with the rest of `tests/`; the scorer does not read it, a gate does)
and `test.sh`. The modules import each other through a fallback (`cascadebench.generate...` in the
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
affected set has 3 to 8 readings of one fertilizer, leaves at least 12 valid readings per treatment and differs from
each of seven misreadings (the window with an exclusive or a wider bound at either end, the first, the last or any
row of the tray map); it draws the fault in standard-deviation units (2.5 to 5.0 SD of the valid readings of the
faulty fertilizer, rounded to whole millimetres) and keeps it only if every affected reading, offset included, lies
2.0 to 6.5 SD from the valid mean of its treatment on the side of the offset, every reading is between 4 and 90 mm,
error bars stay inside the axis, and all contrasts are at least 1.5 mm before the correction and at least
max(1.5 mm, 0.5 pooled SD) after it. About half of the instances are designed so that the fault flips the direction
of the faulty fertilizer against the control (`want_flip`, drawn once per pair; after 300 failed redraws the design
falls back to a non-flipping one).

**The sensor log is not an oracle (finding D1 of the final review).** In every correction and control instance one
window session of the faulty sensor is logged `ok` with offset 0 although its readings carry the fault, and one
session outside the window is logged `drift` with an offset of 60 to 100% of the real one although its readings are
fine. A reader that excludes every reading of a sensor in a session logged with an offset of 3 mm or more therefore
solves no correction instance (section 8.3). The clean instance has neither entry; it keeps the scenario's own
harmless decoy (one sensor drifts by 1 or 2 mm for one or two sessions and says so).

## 4. The cell `cascade-c1d1`

**Factors.** `tier` is T1 for every pair. `dependency_depth` (3, 4, 5), `branches` (1, 2) and `correction_form`
(`ids`, `rule`, `join`; 1.0.0 called `rule` "range") follow the 18-combination cycle of 1.0.0 exactly (compared
with its frozen function in `test_engine_factors.py`). Artifacts: 14 to 21 files per task (depth 3 to 5, with or
without the survival branch).

**Files.** The file names of 1.0.0: `data/readings.csv`, `data/tray_map.csv`, `data/sensor_log.csv`,
`config/analysis.toml`, `analysis_growth.py`, `results/included_readings.csv`, `results/growth_table.csv`,
`results/growth_stats.json`, `figures/growth.svg`, `metadata.json`, `docs/growth_report.md`, `docs/summary.md`
(depth 4 and 5), `docs/abstract.md` (depth 5), `protocol.md`, `FORMATS.md`, `dependency_graph.json` and, with two
branches, `data/survival.csv`, `analysis_survival.py`, `results/survival_stats.json`, `figures/survival.svg` and
`docs/survival_report.md`.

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
`hidden_dependents`, `partner_category`, `code_fault`, `long_stage` (and `generator`, which the framework writes). Every key is a count, a flag or a word of a
closed vocabulary; no target id, sensor id, control id or review id appears in `task.toml` or in the manifest of 12
generated instances [V: `test_engine_invariants.py`]. (`conclusion_changes` is one bit about the effect of the
correction, as in 1.0.0: the agent never receives `task.toml`, and a public manifest of a held-out set does not list
held-out instances [D].)

**Scoring.** Reward 1 only if every artifact is exact: a value-compared artifact has the facts that the truth World
implies (numbers within 0.0005, figure geometry within 0.05, integers as integers, claim lines by grammar, the
no-claim zone, the configuration by value with `exclude_records` empty or the invalid ids), and every other
artifact is byte-identical. Diagnostics as in METRICS.md section 10 (CPC, DAC, SAR, UMR, both preservation figures,
SCC, E2E, identification precision, recall and F1, `false_targets` and `missed_targets` beside
`false_exclusions` and `missed_exclusions`, claim correctness, untagged claims, `branch_b_byte_identity`) plus
`inputs_intact` (no input cell outside `valid` changed and no row was added or removed).

**Declared tolerances (R-4, docs/DECISIONS.md).** Every numeric tolerance and bound that `FORMATS.md` prints is
declared in a hidden machine-readable file of the task, `tests/tolerances.json`, so that a gate that does not
know the scorer can probe each one just inside and just outside and tell a scorer whose tolerance was loosened
(the review's defect V01: 0.0005 became 0.5) from a faithful one. The scenario's spec holds one table
(`d1_growth_spec.TOLERANCES`); the numbers of `FORMATS.md` R3 and R4, the constants the verifier compares with
(`NUMBER_TOLERANCE`, `GEOMETRY_TOLERANCE`, `TICK_Y_SLACK`, `TICK_X_MAX`, `TEXT_MIN`, `LABEL_X_SLACK`,
`LABEL_Y_RANGE`, `Y_LABEL_BOX`, `MAX_STROKE_WIDTH`, the size limit of every `ArtifactSpec`) and the file are all
generated from it. The file is a flat object `{name: {"value": "0.0005", "kind": "absolute difference, inclusive",
"applies_to": "...", "rule": "R3"}}` (values are decimal strings; the two absolute differences of the numbers also
carry the float `slack` the scorer adds) with sorted keys. It holds 12 entries (`number`, `geometry`,
`tick_label_y`, `tick_label_x_max`, `text_position_min`, `treatment_label_x`, `treatment_label_y_min`,
`treatment_label_y_max`, `axis_title_x_max`, `axis_title_y_max`, `stroke_width_max`, `file_size`), is the same for
every instance of the cell and contains nothing of an instance. `tests/generate/test_engine_tolerances.py`
checks it against the constants the scorer imports, against the numbers `FORMATS.md` prints (both directions: each
declared number is printed and each number of a `within`, `at most` or `between` phrase is declared), and
behaviourally: for every entry it edits the solved workspace by 0.9 and by 1.1 of the declared value (or by
one step inside or outside a bound), scores it with the shipped scorer and requires 1 and 0; and it loosens each
tolerance of the scorer in turn and requires the probe to notice.

The `kind` and `applies_to` strings are prose for a human reader. A gate that consumes the file (the validation
package's side of R-4, not part of this milestone) must still know where to perturb: for the two absolute
differences it can move the decimal numbers of a value-compared artifact (not its integer fields) by 0.9 and by 1.1
of the declared value, but the bounds of the figure (a label's position, a stroke width, the size of a file) need a probe that knows the figure.
`test_engine_tolerances.py::probes` is a working constructor for this cell. If the gate is to be generic across
cells, the declaration will need a machine-actionable locator per entry (an artifact kind and an attribute path);
that is a decision for the owner and the validation package, not something this file can supply by itself [J].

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
`FORBIDDEN_PLACES`. The verifier side: `targets`, `chosen`, `e2e_tables`, `editable_cell`. A correction for another
scenario needs that scenario's tables (category 1 reads `readings`, `tray_map` and `sensor_log`).

**A scenario** (`scenarios/d<j>_<name>_spec.py`, `.py`, `_verify.py`, the shipped scripts). The spec is declarative and
shared: `artifact_specs`, `edges`, `claim_specs`, `claim_ids`, `conclusions`, `format_sections`, `tolerances(f)` (the
declaration of every numeric tolerance that `format_sections` prints; the engine writes it to
`tests/tolerances.json`, and the scenario's verifier must compare with the same constants), the vocabulary and
the record rows. The generator side: `draw`, `render` (through the shipped scripts), `rebuild_steps`,
`document_steps`, `head_blocks`, `tail_blocks`. The verifier side: `derive_expected` (exact, importing no
generator code), `tolerance`, `parse_special` (kinds that are not generic), `candidate_world`, `branch_paths`.
Extension points for T2 and T3 that already exist: `ArtifactSpec.in_graph = False` (a hidden dependent),
the `cache` layer, `optional_artifacts(f)` (raises `UnimplementedTier` today) and the `keyvalue` artifact kind with its
parser in `pipeline_kit_ext.py`.

## 6. Invariants and the tests that enforce them

| # | Invariant (ENGINE_DESIGN A.6) | Test (`tests/generate/`) |
| --- | --- | --- |
| I-1 | the scorer enforces nothing that `FORMATS.md` or the instruction does not say | `test_engine_fairness.py`: the generated R2 to R11 are parsed back and compared with the scorer's constants (claim table, word list, headers, tolerances, size limit, figure schema, record rows, edit rules); every block names existing rules; the three instances differ in the statement only; each claim template matches its worked example |
| I-2 | bi-consistency: the baseline is true under both arms | `test_engine_invariants.py`: no forbidden literal in any baseline file (2 master seeds, 54 instances each); `test_engine_baseline.py`: the baseline scores 1 against its own World |
| I-3 | unique truth | `test_engine_scoring.py`: every misreading differs from the targets and every route that follows one scores 0; `test_engine_parity.py`: the independent scorer recovers the targets from the instruction and the baseline alone on all 54 instances |
| I-4 | suspicious, never absurd; no data-only detector solves the correction arm | `test_engine_invariants.py` (300 plans: z-band, range, valid readings, the log decoys; 3,000 seeds in six chunks), `scripts/engine_audit.py` (30,000 seeds) |
| I-5 | every edit has a published representation; extra files and `cache/` are free | `test_engine_invariants.py::test_extra_files...`; `test_engine_fairness.py` (edit rules verbatim) |
| I-6 | unaffected files byte-identical; partition equals reachability | `test_engine_invariants.py::test_the_scorer_partition...` (all 18 combinations) |
| I-7 | determinism | `test_engine_determinism.py` (golden digests, two renders, `verify`, `crosscheck` on 3.11, 3.13, 3.14 with two hash seeds), `test_engine_independence.py` (no clock, environment or random module) |
| I-8 | `task.toml` and public manifests carry vocabularies and counts only | `test_engine_invariants.py::test_task_toml_and_a_public_manifest...` |
| R-4 | every numeric tolerance that `FORMATS.md` prints is declared in `tests/tolerances.json`, from the same spec objects as `FORMATS.md` and the scorer (docs/DECISIONS.md) | `test_engine_tolerances.py`: the file is the same for every instance and has no instance content; it equals the constants the scorer imports and the numbers `FORMATS.md` prints (both directions); probes 0.9 and 1.1 of each declared value, scored by the shipped scorer; a scorer with each tolerance loosened fails the probe; `test_engine_bundle.py` lists the file; `test_engine_determinism.py` pins its digest |

## 7. Against fertilizer-pipeline 1.0.0

**Kept** (so that 1.0.0's independent scorer and corpus apply): file names and formats, claim ids and grammar, the
no-claim zone words, the tolerances (0.0005; 0.05), the layout of the register and the tables, the instruction's
review block (heading, statement, the sentence "The audit covers"), the review forms, the shape of every table in
`FORMATS.md` that the independent scorer reads, and the **two shipped scripts, byte for byte** (they are copies of
`fertilizer_pipeline_growth.py` and `..._survival.py`: no lesson of the reviews required a behaviour change, and the
corpus of 1.0.0 builds consistent wrong workspaces with the 1.0.0 script).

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

`pytest tests/generate/test_engine_*.py -q -n 6 -p no:cacheprovider -m "not docker"`: **318 passed in 120 s** [V]
(six workers, final bytes, other agents' jobs running; one more test is marked `docker`, section 8.6).
The frozen families and the framework were rerun on the same bytes: `pytest tests/generate/test_pipeline_*.py
tests/generate/test_generate_*.py -q -n 6 -m "not docker"`: **400 passed, 1 skipped** in 75 s (the skipped test is
1.0.0's campaign-totals recorder, which runs only with its environment variables) [V]. The three frozen kit
modules are byte-identical to the repository's `HEAD` (`git diff` shows nothing for them or for the two frozen
families) [V]. The whole repository, `pytest tests -q -n 6 -m "not docker"`, with other agents' work in the tree:
**6,360 passed, 2 skipped, 11 expected failures, 0 failed** in 6 min 25 s [V] (an earlier run of the same command, before
the last two byte changes of this milestone, had 9 failures in `tests/gateway/test_cancellation.py` and
`tests/review/test_review_gateway_secrets.py`, files of another agent's in-flight work, which pass now).

| File | Tests | What it pins |
| --- | --- | --- |
| `test_engine_kit` | 16 | the three kit modules keep the pinned digests; `read_candidate` with and without limits against the frozen function on random directories; a `key: value` parser against an independent reader on 2,000 random documents, hostile lines in linear time; the 1.0.0 corpus still passes unchanged |
| `test_engine_model` | 17 | the World specification, claim grammars built from templates, artifact specs, protocol conformance |
| `test_engine_factors` | 8 | the T1 cycle equals 1.0.0's; the 54-pair cycle (no aliased factor, no empty cell); T2 and T3 are refused with a clear error |
| `test_engine_fairness` | 74 | I-1 (parse `FORMATS.md` back; blocks and rules; edit rules verbatim; the three instances differ in the statement only) |
| `test_engine_baseline` | 19 | the three-way baseline test on 54 instances |
| `test_engine_roundtrip` | 10 | `apply(inject(W*)) == W*` for 320 plans, every form, the control and clean statements select nothing |
| `test_engine_invariants` | 33 | I-2, I-4 (300 plans; 3,000 seeds), I-5, I-6, I-7, I-8 |
| `test_engine_scoring` | 39 | oracle, no-op and every negative control on 54 instances (+ a second master seed); misreadings |
| `test_engine_scorer_fuzz` | 25 | 8,460 structured mutants of 630 artifacts of 36 instances and 2,160 random byte mutants |
| `test_engine_hostile` | 1 | 25 hostile payloads in every checked artifact, 275 scorings, none above 2 s |
| `test_engine_parity` | 5 | the 1.0.0 independent scorer and corpus (section 8.5) |
| `test_engine_ladder` | 1 | the policy ladder (section 8.4) |
| `test_engine_bundle` | 10 | the shipped `python3 -I tests/score.py` equals the in-process scorer; a missing reference leaves no reward |
| `test_engine_determinism` | 17 | golden digests (11 instances, 9 shipped programs and `tests/tolerances.json`), `verify`, `crosscheck` on 3.11, 3.13 and 3.14 |
| `test_engine_independence` | 22 | module boundaries, standard library only, no clock or random module |
| `test_engine_tolerances` | 21 | R-4: `tests/tolerances.json` equals the scorer's constants and the numbers `FORMATS.md` prints (both directions); 52 probes (0.9 and 1.1 of each declared value, or one step inside and outside a bound) pass or fail as declared on two instances; nine loosened scorers (every tolerance of the table) are caught |
| `test_engine_docker` | 1 (`docker`) | section 8.6 |

Total: **319 tests** (318 fast, 1 Docker) in 17 files, 3,426 lines of test code [V].

### 8.2 Generation, scoring and sizes

Measured with the final bytes on this workstation (load average about 3 of 24 logical cores: other agents' jobs
were running) [V]:

| Quantity | Result |
| --- | --- |
| `render_instance` of one instance (files, negative controls, both digests; 54 instances in one process) | 84 ms (4.53 s for 54) |
| `Cell.build` (draw, plan with its redraws, truth, inject, the round trip) | median 19 ms, mean 34 ms, maximum 131 ms over 60 pairs |
| 900 pairs = 2,700 instances of another master seed (four workers) | 52 s wall, 203 s of CPU, 75 ms of CPU per instance |
| Size of a task directory | median 201 KiB, maximum 220 KiB, 33 to 40 files; `tests/reference.json` median 31 KiB; the workspace median 38 KiB |
| Negative controls per instance | 13 to 36 |
| Scoring in process (depth 5, two branches, 21 artifacts) | 3.5 ms |
| `python3 -I tests/score.py` in a fresh interpreter | 47 ms (44 ms at depth 3 with one branch, 14 artifacts) |
| The scorer on hostile content | at most 2 s over 275 scorings (`test_engine_hostile.py` asserts it) |

For scale: the 30,000-pair audit of section 8.3 takes 2 min 54 s with six workers and the parity campaign of
section 8.5 takes 5 min 49 s. Generation and scoring are not a cost of the benchmark; Docker trials are (24 min for
the three arms of one pair under `cb validate --docker`, 2 min 43 s for the Docker test).

### 8.3 Calibration and detectability (invariant I-4)

`python scripts/engine_audit.py 30000` (30,000 pairs of master seed 20261208, the correction arm, drawn exactly as
the framework draws it; 6 workers, 2 min 54 s, run twice: once before and once after the last byte change. Every
count is identical in the two runs; only the quantiles, which are read from a sample thinned to about 2,000 values
per chunk, differ, in the third decimal. The figures below are those of the run on the final bytes):

| Quantity | Result [V] |
| --- | --- |
| designs realised | 30,000 of 30,000 (no failure; 53.7% on the first attempt, 8.0% needed 100 or more) |
| affected readings: distance from the valid mean of their treatment, in valid SD, on the side of the offset | minimum 2.000, 5th percentile 2.537, median 4.332, 95th percentile 6.015, maximum 6.500 (173,583 readings) |
| conclusions that the correction flips (a direction of the faulty fertilizer against the control) | 14,981 of 30,000 (49.9%); some conclusion or the leader changes in 15,453 (51.5%) |

Share of correction instances that a *data-only* detector solves (its set equals the invalid set exactly):

| Detector | Share |
| --- | --- |
| log reader, offset at least 2, 3, 5 or 8 mm | 0.0%, 0.0%, 0.0%, 0.0% |
| outlier rule, more than 2.0, 2.5 or 3.0 SD from the mean of its treatment | 0.34%, 0.0%, 0.0% |
| group-shift rule, a sensor in a session whose mean residual exceeds 1.5, 2.0 or 2.5 SD | 10.0%, 2.6%, 0.0% |

The requirement of I-4 is at most 50%; the strongest detector tried solves 10.0%. [J: other detectors exist; these
are the ones in `engine/audit.py`.]

### 8.4 The policy ladder (36 pairs, 108 instances, the shipped scorer)

| Policy | Corrections passed | Controls passed | Clean passed |
| --- | --- | --- | --- |
| P0 nop (18 pairs) | 0 of 18 | 18 of 18 | 18 of 18 |
| P1 rerun the scripts (18 pairs) | 0 of 18 | 18 of 18 | 18 of 18 |
| P2 regex over the instruction and `FORMATS.md` | 36 of 36 | 36 of 36 | 36 of 36 |
| P3 log reader | 0 of 36 | 0 of 36 | 36 of 36 (it finds nothing to follow) |
| P3 outlier rule (2.5 SD) | 0 of 36 | 28 of 36 | 34 of 36 |

P2 passes every instance: it is the documented ceiling rung of T1, as in 1.0.0. P3 passes no correction and (log
reader) no control, so its pair-level success is 0. P4 (search and replace: a floor for hidden dependents, reported and
not gated) and P5 (the P2 of one cell run on another cell) are not built: P4 has nothing to measure before T2 adds
hidden dependents, and P5 needs a second cell. The ladder is the test `test_engine_ladder.py`. It asserts the
requirements of ENGINE_DESIGN E.5 (P0 and P1 pass no correction and every control and clean instance, P2 passes
every instance of 36 pairs, P3 passes at most half of the corrections and no pair) and writes the table; the exact
counts of P3 on controls and clean instances (28 of 36 and 34 of 36 for the outlier rule) are recorded by it, not
asserted.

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
engine's targets on all 54 instances of one master seed [V].

**Exact coverage** (`python scripts/engine_parity_campaign.py --pairs 18 --composites 900 --bytes 600 --workers 6`,
run on the final bytes, 5 min 49 s wall, 31 min 41 s of CPU) [V]:

| Quantity | Result |
| --- | --- |
| instances | 108 = 18 pairs (every one of the 18 factor combinations) x 3 arms x 2 master seeds |
| structured mutants (single edits of every artifact class, stale subsets, consistent wrong exclusion sets, file operations; 900 random pairs and 450 triples per instance) | 251,908 |
| random byte-level mutants (600 per instance) | 64,800 |
| total, and verdicts | 316,708; reward 1: 21,938; reward 0: 294,770; two composites that the corpus cannot write to disk were skipped |
| crashes of either scorer | 0 |
| reward disagreements | **0** |
| single edits with a built-in verdict that the engine's scorer gets wrong | 0 false accepts, 0 false rejects |
| disagreements in a partial-credit metric | **1** (below) |

**The one disagreement** is a composite of three edits (the claim lines of the report reversed, a byte order mark
in the summary, and a number of 5,000 digits in a claim line). Both scorers give reward 0. The independent scorer
reads the number with exact decimals and keeps the claim's direction word; the kit (shared with 1.0.0) cannot read it
as a float, so the whole line is an extra line and its direction word does not count as a right conclusion: SCC is
6 of 9 against 7 of 9, and UMR and both preservation figures differ with it. It is listed in `DOCUMENTED` of the test
(a documented partial-credit difference, never a reward) [V].

**What the build found** (each fixed before the final run): the independent scorer's end-to-end check does not trust
the survival files (the engine's first version did: 105 disagreements on four instances) and refuses a reading of an
unknown treatment; it accepts a flagged reading of an unknown tray, which the engine's derivation rejected until the
register's facts were split from the downstream facts (`derive_downstream`); and it refuses a view box that does not
have four numbers, which the engine accepted (random byte-level mutants of the figure). The last one is also in 1.0.0's
shipped scorer (the same code, read in `fertilizer_pipeline_verifier._parse_figure`; not run, and frozen) [J].

**What parity does not show.** The engine's scorer and the independent one agree on every reward over 316,708
mutants, which is evidence that the published formats are enough to reproduce the scorer and that the engine did not
drift from 1.0.0 where the formats match. It is not independent of the World: both read the register through the same
tray map, and the plan and the log decoys are not exercised by the corpus (it never reads the log). The independent
author of ENGINE_DESIGN E.1 would test the engine's own plan and `FORMATS.md` against a reader that never saw 1.0.0.

### 8.6 Real Harbor trials

Free agents only (`oracle`, `nop`); no model call, no gateway, no ledger entry.

**`tests/generate/test_engine_docker.py`** (marker `docker`; run on the final bytes: 1 passed in 2 min 43 s [V]). It generates
two matched trios (master seed label `eng-docker`; pair 2: form `rule`, depth 5, one branch; pair 5: form `join`,
depth 5, two branches), runs `harbor lint --select ALL` on the six tasks, runs the oracle and the nop agent on each
(12 trials, two at a time) and requires the reward of the table below in every cell. It then swaps eight of the
instance's own negative controls (five on the correction, two on the control, one on the clean instance of pair 5)
in for `solution/solve.sh` of a scratch copy and runs each with the oracle agent, as gate T04a does: each must end
below full reward. At the end no container or network of the test may be left.

| Agent | correction | control | clean |
| --- | --- | --- | --- |
| oracle | 1 | 1 | 1 |
| nop | 0 | 1 | 1 |

**`cb validate --docker`** (section 8.7) ran the oracle twice and the nop agent twice on each of the three arms of a
pair, 36, 16 and 15 negative controls as real trials, four regrades, a serial and a reversed run with two trials at
once, a run killed with SIGKILL and resumed, and an oracle with the network removed: every one of those gates passes.

### 8.7 `cb validate`

`cb validate` on the correction (`c1d1-15-ec2a9d2d`), the control (`-16-`) and the clean instance (`-17-`) of one
pair, taken from a pool generated on the final bytes (master seed label `engine-validate`, 20261211, indices 12 to
17) with that pool's negative controls, with the Docker gates (`--docker --repeats 2 --concurrency 2`, 24 min 2 s; a
static run without Docker takes 4 min 28 s) [V]. No source file was edited while the gates ran: gate T17
regenerates every instance of the pool from the current sources, so a pool older than the last edit fails it for a
reason that is not determinism (three earlier runs of mine failed T17 for exactly that reason, one of them on a
v1.0.0 task whose root also held instances of this family from older sources).

| Result | Correction | Control | Clean |
| --- | --- | --- | --- |
| pass | 39 | 36 | 36 |
| not applicable (the reference solution changes no artifact) | 0 | T04b, T04e, T06b | T04b, T04e, T06b |
| fail | T04c | T04c | T04c |
| not run | T09d, T10b, T11c, T12, T13, T14 | the same | the same |

Every gate that ran passes except **T04c**, and **T11c** did not run: the 15 Docker gates (T02a, T02b, T03a, T04a,
T05a, T05b, T06b, T07b, T07c, T08c, T09c, T09e, T16b, T16c, T16d) and 24 static ones pass on the correction. The
gates that the task named:

| Gate | Result |
| --- | --- |
| T04b stale downstream artifacts | pass on the correction (10 stale submissions earned no credit and moved a staleness metric) |
| T04c unnecessary modifications | **fail on all three**: 17 of 465, 481 and 481 modifications not detected and explained (below) |
| T04d negative controls | pass (36, 16 and 15 controls earned no credit and moved the metric that matches them) |
| T04e wrong updates | pass on the correction (42 wrong updates earned no credit and moved a correctness metric) |
| T04f control and tamper names | pass |
| T11b scoring function fuzzed | pass (714, 705 and 705 corrupted submissions of 21 artifacts rejected or survived) |
| T11c independent recomputation | **not run on all three**: no independent checker is registered for the family |
| T09e collected artifacts and disk use | pass (the container refused the sparse file the adversary tried to grow) |
| T07b, T07c, T15a, T16a, T16c | pass (8 saved layers and 5,119 files without leakage; nothing private in the container; canary; build contexts; fresh containers) |
| T17 regeneration | pass (two fresh processes and Python 3.11.15 and 3.14.4) |
| T04a, T02a, T03a | pass (36, 16 and 15 controls rejected, kill rate 1.0; oracle 1.0 on 2 of 2; nop 0.0 on the correction and 1.0 on the control and the clean instance) |

**T04c and T11c are registrations, not defects I could remove.** T04c reads the family's published free text from
`validation/free_text.py` (`POLICIES`, keyed by the family name; an unknown family is strict) and T11c reads an
independent checker from `validation/independent.py` (`CHECKERS`). The 17 lines that T04c lists on the correction
are 2 comment lines of `config/analysis.toml`, 7 headings and 8 digit-free prose lines of the three documents:
exactly the text that `FORMATS.md` R6 and R9 publish as free (a line without a digit or a listed word is not
examined; headings and comments are exempt), so a one-letter edit there earns reward 1 and moves no metric.
With the family registered in a scratch process (`POLICIES["cascade-c1d1"] = POLICIES["fertilizer-pipeline"]`,
`CHECKERS["cascade-c1d1"] = CHECKERS["fertilizer-pipeline"]`, nothing edited on disk) T04c **passes** on all three
arms (456, 472 and 472 unnecessary modifications earned no credit and moved a preservation metric; 9 lines of
published free text skipped) and T11c **passes** (3 recomputed facts and 7 scenarios agree with the verifier's
ground truth on the correction, 3 and 3 on the control and the clean instance) [V]. Whether the 17 lines are a scorer
weakness or a missing policy is a judgement [J]: the behaviour is the behaviour of 1.0.0, which its registered
policy treats as free.

### 8.8 Other checks of ENGINE_DESIGN section E

| Check | Result [V] |
| --- | --- |
| E2: `cb validate` (static) on a v1.0.0 task, to see whether the gates that walk nested workspaces pass | `pipeline-0` of a two-family root: T04b, T04c, T04d, T04e, T04f, T11b, T11c, T16a, T17 and the other static gates pass: 26 pass, 20 not run (Docker, paid, human), 0 fail |
| E3: two families in one root | `fertilizer-pipeline` (4 instances) and `cascade-c1d1` (6) generated into one root with one master seed label: `cb generate verify` 10 instances verified, 0 problems, 0 warnings |
| Held-out machinery with `seed_group = 3` | 36 instances (12 pairs) with `--held-out 0.5` and a new secret seed: 18 public, 18 held-out, no pair split between the two; `verify` with the secret store: 0 problems. The secret store and the root were deleted afterwards (the repository is public). `test_engine_invariants.py::test_a_pair_is_never_split...` repeats the split check in process |
| Robustness of generation | 900 pairs (2,700 instances) of a second master seed rendered with files, controls and digests: 0 failures, 52 s wall with four workers, 75 ms of CPU per instance |
| Scorer fuzz | 36 instances, 630 artifacts: 8,460 structured mutants (every kind of artifact, every operator that applies) and 2,160 random byte mutants: the scorer never raises, each structured mutant gets the verdict it was built for (a format variant accepted, a changed fact or a changed unaffected file rejected), and every accepted mutant is also accepted by the independent 1.0.0 scorer (`test_engine_scorer_fuzz.py`) |
| Hostile inputs | the 25 payloads of `test_pipeline_verifier` (TOML bombs, deeply nested JSON and XML, a 120,000-digit number, entities, 15,000 attributes, a 120 KB CSV field, 30,000 fences, a zero-width space in a claim, binary noise, an empty file) in each of the 10 value-compared artifacts and in `protocol.md` of the richest instance: 275 scorings, each reward 0 with the artifact named as wrong, none above 2 s (`test_engine_hostile.py`) |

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
| D-7 | `engine/tiers.py` is not built; `ladder.py` and `audit.py` are in the package | T2 and T3 are M4 and M5; the policies and audits are test support that needs the cell |
| D-8 | The log decoys are present in every correction and control instance, not "in some instances" | a log reader that fails 0% of the time is the clearest form of the D1 fix; the clean instance has none (it has no fault) |

Two interpretations that are not deviations: (i) the end-to-end check trusts the inputs, configuration and code that
the *generated* files below the edit are built from, which gives METRICS.md 10.3's list for D1 (tray map, sensor log,
configuration, `analysis_growth.py`) and leaves out the independent branch that the documents merely quote (taking
every ancestor of every reachable artifact would trust the survival files too, and the 1.0.0 corpus disagreed on
exactly that class until it was fixed); (ii) nothing was committed or pushed, and `docs/EXPANSION_PLAN.md` and
`docs/ENGINE_DESIGN.md` are untouched, as instructed.

## 10. Limits, open issues and decisions for the owner

**Open issues.**

1. **T04c fails and T11c does not run, for want of two registry entries in files I may not edit** (the details and
   the numbers are in section 8.7). Gate T04c reads a family's published free text from `validation/free_text.py`
   (`POLICIES`, keyed by family name; an unknown family is strict) and T11c an independent checker from
   `validation/independent.py` (`CHECKERS`); `cascade-c1d1` is in neither. The fix is two lines:
   `"cascade-c1d1": _pipeline` in `POLICIES` and `"cascade-c1d1": check_pipeline` in `CHECKERS` (the instance formats
   are those of 1.0.0, so the 1.0.0 policy and checker apply). Tested in a scratch process without touching the
   files: both gates then pass on all three arms [V]. A registry keyed by family name means every new cell needs the
   same two lines; a declaration inside the task, as R-4 does for the tolerances (here: the lines that `FORMATS.md`
   publishes as free), would not [J].
2. **Common-mode risk.** One author (me) wrote the generator, the exact derivation and the oracle, and the 1.0.0
   independent scorer was written by 1.0.0's author from the same World-like data; the independent author of
   ENGINE_DESIGN E.1 (M1 task (d)) is the answer, and `docs/ENGINE_CHECKPOINT.md` is the hand-over.
3. **The clean arm is a reading of D.1.** "The same draw with no error injected" is implemented as `w0`, the World
   before the fault (no offsets, no flags, a log without the decoys). The alternative, a workspace in which the
   correction has already been applied, would make the clean arm an inert check rather than a contrast with the
   control. The null statement has not been through a human pass.
4. **The workspace is small** (48 to 108 register rows): a model can read both tables and join them by eye. T2's
   large registers are the design's answer and are not built.
5. **P2 passes everything**: T1 measures procedure following, not judgement (1.0.0's finding D2 stands).
6. **Artifact count, depth and branches are still collinear** in the T1 cycle; the metadata records all of them and
   the analysis must use factor combinations.
7. **Reviews.** No independent review of the engine has happened; nothing here has been run with a model.
8. **The clean arm and `cb analyze` (R-2 of docs/DECISIONS.md).** The three instances of a pair carry the same
   `matched_pair` (`c1d1-<pair>`), and `cb analyze` pairs a correction with a control, so it would read the clean
   instance as a second control. `task.toml` carries `arm = "correction" | "control" | "clean"` for exactly this:
   until R-2 is closed the pair-level analysis must exclude `arm = "clean"`, and no pilot should run the clean arm.
9. **The image pin is fragile in the same way as 1.0.0's.** The Dockerfile pins `tmux=3.3a-3` and a SHA-256 for
   every copied file, as 1.0.0 does (PIPELINE_ENVIRONMENT.md 13.13): if the Debian archive drops that package
   version the build fails, loudly and at the first trial, not silently. Not fixed here (the base image and the
   package set are the framework's choice).
10. **The parity evidence depends on a frozen test file.** The mutant corpus of 1.0.0 is a test file of the frozen
   family (`tests/generate/test_pipeline_oracle_mutants.py`) and the campaign reads it as it is; if that file
   changes, the totals of section 8.5 change with it.

**Decisions for the owner.** (a) D-1: keep the new kit module or fold it into the frozen kit and re-pin 1.0.0.
(b) Register `cascade-c1d1` in `validation/free_text.py` and `validation/independent.py` (issue 1). (c) Whether the
clean instance of every pair is run (it is always generated). (d) The thresholds of the ladder for T2 and T3.

## 11. Reproducing and checking

```bash
source scripts/env.sh
cb generate generate --family cascade-c1d1 --seed-name docs --seed 20261208 --public --indices 0-53 --out .scratch/engine-docs
cb generate verify .scratch/engine-docs/manifest.json --out-root .scratch/engine-docs
cb generate crosscheck --family cascade-c1d1 --seed 20261208 --indices 0-8
harbor lint --select ALL .scratch/engine-docs/tasks/c1d1-15-*
cb validate .scratch/engine-docs/tasks/c1d1-15-* --controls-dir .scratch/engine-docs/controls
pytest tests/generate/test_engine_*.py -q -n 6 -p no:cacheprovider -m "not docker"   # the fast suite
pytest tests/generate/test_engine_tolerances.py -q                                    # R-4: tests/tolerances.json
pytest tests/generate/test_engine_docker.py -m docker -q                              # oracle, nop, controls
python scripts/engine_audit.py 30000                                                  # I-4, section 8.3
python scripts/engine_parity_campaign.py                                              # section 8.5, about 6 minutes with six workers
python scripts/engine_golden.py --write                                               # after a deliberate byte change
```
