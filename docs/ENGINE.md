# The engine as built (milestones M1 and M4): the cell `cascade-c1d1` at tiers T1 and T2

Status: **M1 (T1) was built, committed (`245f580`) and reviewed independently
([reviews/engine_m1_review.md](reviews/engine_m1_review.md)); M4 (T2) and the fixes of that review were committed as
1.1.0 (`2eb54bb`) and as 1.1.1 (`8981863`: the declared scratch paths and the cell's own checker, section 4), and
reviewed independently ([reviews/engine_m4_review.md](reviews/engine_m4_review.md), commit `6ac8bed`: hold the pilot).
Version 1.2.0 fixed the engine findings of that review (M4-01 to M4-05 and M4-11; section 15; commit `c4cfe52`) and was reviewed again
([reviews/engine_m4b_review.md](reviews/engine_m4b_review.md), commit `46e2b70`: the data-only leak is closed at the tested scale, hold the pilot for ten smaller findings).
Version 1.3.0 fixed those (M4b-01 to M4b-10; section 16) and was reviewed a third time ([reviews/engine_m4c_review.md](reviews/engine_m4c_review.md): proceed after fixes). Version 1.4.0 fixes the eight findings of that review (M4c-01 to M4c-08; section 17); an independent check of those fixes (2026-12-13; a check of the fixes, not a full review) and the first Docker validation of 1.4.0 found further gaps, which 1.4.0 as amended fixes without a new version (section 17.6, D-26); it is built and tested here and has not been reviewed again**. Written 2026-12-08 against the working tree on top of `8981863`
(the runner findings M4-06 to M4-10 were fixed by another agent in `2634c13`). It is the as-built companion of
[ENGINE_DESIGN.md](ENGINE_DESIGN.md) (the contract; its section A.3 and A.6 are the reference for the
interfaces and the invariants) and of [PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) (the family
that this engine re-implements and does not replace). Nothing here costs money: no paid model, no
gateway, no ledger. The only language model used is the free local one (section 14, a proxy).

**Where the changes are.** Section 12 describes tier T2 (large registers, the stale-cache trap, hidden
dependents) and the pair cycle; section 13 the fixes of the M1 review's findings E01 to E16 (D-17: a case that changes
nothing keeps every file; D-18: look-alike windows) with a status table; section 14 the calibrations with the
local model (1.1.0, 1.2.0 and 1.3.0); **section 15 the fixes of the M4 review (1.2.0): D-20, the fault as one of three
windows of one shape, D-19, one contract for every hand-maintained result and balanced carriers, the figure
checked node by node, the layout of the hidden dependents, and what they cost; section 16 the fixes of the second review (1.3.0): D-21, the review
of a control says nothing of the fault, D-22, the admission is a condition of all three windows, D-23, four rules that were published and enforced differently; section 17 the fixes of the third review (1.4.0): D-24, the drawn figure (a least stroke, no overlap, a list of numbers read exactly, deep nesting read without recursion), D-25, one line-ending rule and the ordered export named, and what the run guarantees; section 17.6 the independent check of 1.4.0: D-26, the numbers, colours and baselines of the figure as a renderer reads them, at most 32 nested groups, the layout of the hidden dependents, R1 and R13 said exactly, what the run guarantees about the arms, the preflight's image recipe and the validation gate T04c**. Sections 1 to 12 describe the
engine as it is now; where a number changed from M1 or from 1.1.0 the new number is given and the old one is named as such.

**How claims are labelled.** **[V]** verified: I ran it in this session and the number or result is the
one printed; **[D]** documented elsewhere and not re-checked; **[J]** my judgement or estimate. A
statement without a label is a description of the code, which the tests of section 8 exercise.

Contents: [1 summary](#1-summary) - [2 module map](#2-module-map) - [3 the flow of one pair](#3-the-flow-of-one-pair) -
[4 the cell](#4-the-cell-cascade-c1d1) - [5 how to add a correction, a scenario or a cell](#5-how-to-add-a-correction-a-scenario-or-a-cell) -
[6 invariants and tests](#6-invariants-and-the-tests-that-enforce-them) - [7 against fertilizer-pipeline 1.0.0](#7-against-fertilizer-pipeline-100) -
[8 evidence](#8-evidence) - [9 deviations](#9-deviations-from-engine_designmd) - [10 limits and open issues](#10-limits-open-issues-and-decisions-for-the-owner) -
[11 reproduce](#11-reproducing-and-checking) - [12 tier T2 (M4)](#12-tier-t2-milestone-m4) -
[13 the fixes of the M1 review](#13-the-fixes-of-the-m1-review) - [14 calibration with the local model](#14-calibration-with-the-local-model) -
[15 the fixes of the M4 review](#15-the-fixes-of-the-m4-review-120) - [16 the fixes of the second review](#16-the-fixes-of-the-second-review-130)

## 1. Summary

One standard-library engine (`src/cascadebench/generate/engine/`), one scenario (D1, pot growth:
`scenarios/d1_growth*.py`), one correction (category 1, invalid measurements: `corrections/c1_invalid*.py`)
and one cell binding them (`cells/c1d1.py`), exposed as the family **`cascade-c1d1` 1.4.0** (slug `c1d1`,
`seed_group = 3`) by a thin pydantic wrapper (`families/cells.py`). Each pair of indices `3p`, `3p + 1`, `3p + 2`
is a correction, its matched control and a clean instance (the same experiment without the fault). Tiers **T1 and
T2** are enabled: pair `p` is T1 for `p % 3 == 0`, T2 for `p % 3 == 1`, and a T3 pair (`p % 3 == 2`) fails with
`UnimplementedTier` naming milestone M5 (`factors.pair_indices(range(n))` lists the usable instance indices). The
version moved from 1.0.0 to 1.1.0 because the bytes of every instance changed (new draws, the fixes of the M1
review), to 1.1.1 for one more file (`tests/scratch.json`) to 1.2.0 for the fixes of the M4 review (the plan of the fault, the
text of R10, R11, R13 and the instruction, the carriers, the scorer's figure and layout checks) and to 1.3.0 for the fixes of the second review (the review of a
control, the admission, the headline, the export's order, the effective paint and the visibility of the figure, the README's carriage return) and to 1.4.0 for the fixes of the third review (the figure's least stroke, the overlap of texts, the `viewBox` list, the nesting, the line endings), amended without a new version after an independent check of those fixes (the numbers, colours and baselines of the figure, a bound of 32 nested groups, the layout of the hidden dependents, the wording of R1 and R13: section 17.6); the engine contract is unchanged
(one optional hook of a correction, `alternatives`, is new in 1.3.0).

What it is for: it is the acceptance test of the engine. T1 keeps the file names, the file formats and the claim
grammar of `fertilizer-pipeline` 1.0.0 *where the 1.1.0 fixes allow it* (section 13 lists what is different), so that
1.0.0's independent scorer and mutant corpus still apply to its correction instances (section 8.5), and it applies
the lessons of the 1.0.0 reviews (section 7). T2 adds the three mechanisms of ENGINE_DESIGN C.1: large registers, a
stale-cache trap and hidden dependents (section 12).

Results in one table (details in sections 8, 12, 13 and 14):

| Question | Answer |
| --- | --- |
| Tests | 1,237 engine tests in 26 files (1,236 fast, 1 Docker; 1.4.0 as amended, before the verification of 17.6: 1,202; before its check: 1,017 in 25; 1.3.0: 762 in 23), 7 of gate T04c's alignment and 10 of the preflight's image recipe, and the independent reviews' engine tests (284 in the 18 `test_review_engine_*` and `test_review_pipe_scorer` files; 1.3.0: 227): every one passes but the expected failures of the earlier reviews (E11 among them) and the two cases of the M4c-06 probe of the third review (the strict expected failures of its other probes are ordinary tests now) [V] |
| The 16 findings of the M1 review | 14 fixed here, E10 fixed by the orchestrator, **E11 open** (section 13) [V] |
| The 11 findings of the M4 review | **M4-01 to M4-05 and M4-11 fixed in 1.2.0** (section 15: nine strict expected failures of the review's tests are ordinary tests now, a tenth, non-strict, too); M4-06 to M4-10 (the runner) were fixed by another builder in `2634c13`; 1.2.0 was reviewed independently by the second review (next row) [V] |
| The 10 findings of the second review (M4b) | **all ten fixed in 1.3.0** (section 16; three decisions, D-21 to D-23): the control's review is drawn apart from the fault, the admission holds for all three windows, the headline names its comparison set, the export keeps its row order, the figure is read with the paint it is drawn with and every text must be visible, a lone carriage return is refused in the README, and three documents say what they measure; 1.3.0 was reviewed independently by the third review (next row) [V] |
| The 8 findings of the third review (M4c) | **M4c-01 to M4c-05, M4c-07 and M4c-08 fixed in 1.4.0; M4c-06 answered without a change of code** (section 17; two decisions, D-24 and D-25): a least effective stroke of 1, no two texts overlap, the `viewBox` list is read with its separators, deep nesting is read without recursion, one line-ending rule for tables and scripts and the ordered export named in R1 and R13, the isolation of the arms tested and written down, two paragraphs of section 16 corrected. **An independent check of these fixes (not a full review)** confirmed 16 findings (one of them twice), judged three more contract choices and added eleven notes; 1.4.0 as amended fixes or answers each (section 17.6, D-26): the figure's numbers, colours and `dominant-baseline` are read as a renderer reads them, groups nest at most 32 deep, a hidden dependent's last line ending and trailing blanks are free, R1 and R13 say exactly what is checked, the launch preflight compares the image recipe without the per-file pins, and the documents of 17.3 say what is tested and what is Harbor's. **1.4.0 has had no full independent review**; its first Docker validation (six instances, before the amendment) passed five and failed one on a false alarm of gate T04c, fixed in the gate (version 5) [V] |
| Oracle, no-op, negative controls (every arm of the 18 factor combinations of each tier) | oracle 1 on all; no-op 0 / 1 / 1; every control 0 [V] |
| Detectability (I-4): 30,000 T1 and 1,200 T2 seeds | 1.3.0: the tray-window scan solves **33.2% (T1) and 32.3% (T2)** of the corrections, the same with the log signature 30.7% and 31.5%, the structural scan 33.4% and 32.3%; the log readers none; no other detector more than 1.2% (T1) or 5.5% (T2) (M1: the scan solved 319 of 320). By design (D-20): the fault is one of three windows drawn alike; 2,000 plans of each tier pass a test of 63 features and 30 orderings (0 rejected; the fault is the strongest window in 32.6% and 32.4% of the plans). The second review's blind detectors on 1.3.0: learned 32.9% (T1) and 32.1% (T2), the best of 35 hand policies 35.0% and 34.8%, every upper bound below 38% (the gate is 50%; section 16.3) ; 1.4.0: learned 33.1% (T1) and 32.7% (T2), the best hand policy 35.9% and 34.9%, every upper bound below 38.2%, section 17.4) [V] |
| The review's M4 campaign (300 trios of each tier, 1,800 instances) | regex 300 / 300 / 300 at T1 and 0 / 300 / 300 at T2; tray-window scan **106** / 0 / 0 and **92** / 0 / 0; log readers 0 / 0 / 0; the review's structural filter selects the fault in 63 and 70 of 300 (21% and 23%; it was 80% on 1.1.0), its false-alarm form abstains (section 15.1) [V] |
| Ladder (36 pairs of each tier, three master seeds) | P0, P1 pass no correction; **P2 passes 36 of 36 at T1 and 0 of 36 at T2**; the P3 policies that guess a window (the structural scan included) pass 6 to 15 of 36 corrections of a seed (23% to 35% of the 108 of three seeds; the outlier and log policies none) and no pair; P4 (search by value, reported): 93% to 97% (1.3.0, section 16.3). 1.4.0 (as amended, section 17.4): at most 18 of 36 corrections of a seed (P3 window at T2, master seed 6718110503; 31% to 34% of the 108 of the three seeds of 16.3), P4 31 to 36 of 36 corrections of a seed, every no-change arm 36 of 36 under P0, P1, P2 and P4 [V] |
| R-4: every published numeric tolerance declared in the task | `tests/tolerances.json`: 19 entries (20 at T2; five new in 1.3.0, `stroke_width_min` in 1.4.0 and `group_depth_max` after its check), inclusive, from the same table as `FORMATS.md` and the scorer; probes at and beyond every bound pass or fail as declared; fourteen loosened scorers are caught, and a loosened geometry tolerance [V] |
| Parity with the 1.0.0 independent scorer and corpus (T1) | 318,268 mutants of 108 instances: 0 crashes, 0 violations of the byte rule in the 72 instances that change nothing, 7 reward disagreements and 569 partial-credit ones; all 7 and 567 of the 569 are explained by a rule that the 1.0.0 scorer lacks, the last 2 were reproduced one by one (section 8.5); the review's own reward scorer agrees on 3,487 comparisons of a fresh pool; on 1.3.0 (36 pairs of each tier, 5,456 comparisons) the only disagreements are the 48 of the two rules that are new (a clipped label, a tiny figure: section 16.3) [V] |
| Real Harbor trials (free agents) | `test_engine_docker.py` (a T1 and a T2 trio): `harbor lint --select ALL`, 12 oracle and nop trials with the expected rewards, 13 negative controls as real trials, no leftovers: passed on the final bytes (3 min 50 s) (1.2.0's bytes; **not run again for 1.3.0** in that round, section 16.3). **1.4.0 as amended: passed** (3 min 5 s), after the test picks the instance's own wrong-join control (which of them an instance has depends on its data, and the new version redrew the instances) [V] |
| `cb validate` (Docker gates included, two repeats) | **1.2.0: pass-auto0 on all six instances of a T1 and a T2 trio** (28 and 30 minutes; the scratch declaration and the cell's own checker of 1.1.1 unchanged). 1.1.0 failed T04c and T11b on every T2 arm and T11c on the T2 correction (section 8.7). 1.3.0: not run in its own round (16.3); the orchestrator's later run exited 1 on gate T04a alone ("0 negative controls" on tasks 4 and 5, an artifact of the orchestration's scratch controls directory, 17.5). **1.4.0 before its amendment: pass-auto0 on five of the six instances; the first correction failed on gate T04c alone** (40 gates passed there): a false alarm of the gate, fixed in T04c version 5 (17.5, 17.6). **1.4.0 as amended: pass-auto0 on all six instances** of the same trios (same master seed, so the same instances; 44 minutes; with their negative controls), the first correction included: T04c version 5 passes it (17.5) [V] |
| Free local model (a proxy; K = 1; section 14) | **1.3.0, 84 trials on the final bytes (section 16.4): T1 corrections 12 / 12, T2 controls 36 / 36, T2 corrections 26 / 36 (72.2%; 55.8% to 84.3%)**; the README block is updated in 12 of the 18 pairs that have it (66.7%), the methods note in 15 of 18 and the export in 16 of 18; the ten failures were all read and judged the agent's (six README blocks left stale, three destroyed or damaged registers, one note's layout; none involves the headline). 1.2.0, 84 trials (carrier-balanced, section 14.2): T1 corrections 12 / 12, T2 controls 36 / 36, **T2 corrections 26 / 36 (72.2%; 55.8% to 84.3%)**; the README block is updated in 11 of the 18 pairs that have it, the methods note and the export in 17 of 18 each; the ten failures were all read: the builder judged all ten the agent's, the second independent review eight (7 left the README block or the note layout wrong, one wrote the leader slot in the wrong order) and two (trials 48 and 237) the agent's *and* a headline whose English superlative ("grew most") the grammar could not express when the control had the highest mean, which 1.3.0 fixed (M4b-03). 1.1.0 (48 trials): T2 corrections 11 / 24, the README block 0 / 13 [V] |
| Whole non-Docker suite of the repository | **1.4.0 as amended and verified: 9,027 passed, 2 skipped, 14 expected failures, 0 failed in 15 minutes with 6 workers** (one run, 17.4); as amended, before the verification: 8,990 passed, 2 skipped, 14 expected failures, 0 failed in 16 minutes; 1.4.0 before its check: 8,817 passed, 2 skipped, 14 expected failures, 1 failed (`tests/hardware`, killed by a SIGHUP while the machine was loaded; it passes alone: the same test and cause as in 1.3.0), a combination of two runs (17.4); 1.3.0: 8,507 passed, 2 skipped, 12 expected failures, 1 failed (`tests/hardware`, killed by a SIGHUP while the machine was loaded; it passes alone) in 16 minutes with 6 workers; 1.2.0: 8,443 passed, 2 skipped, 12 expected failures, 0 failed [V] |

## 2. Module map

All under `src/cascadebench/generate/`. Every module except `families/cells.py` imports only the standard
library and the project's own standard-library modules, so `cb generate crosscheck` runs them under other
interpreters (`tests/generate/test_engine_independence.py` checks the imports with `ast`).

| File | Lines [V] | Owns |
| --- | --- | --- |
| `engine/model.py` | 507 | frozen dataclasses (`Tier`, `Factors`, `ArtifactSpec`, `ClaimSpec`, `EditRule`, `Section`, `Step`, `Built`), the World specification and `validate_world`, the `Scenario` and `Correction` protocols; `Tier` carries the T2 parameters (`rows_class`, `cache_key`, `hidden_dependents`, `carriers`) |
| `engine/factors.py` | 227 | pair to factors: the tier of a pair (A.5: `p % 3`), the T1 cycle of 1.0.0, the T2 cycle (18 combinations with the carriers of the hidden dependents), the 54-pair cycle, the tier gate and `pair_indices`, the vocabularies of `task.toml` |
| `engine/tiers.py` | 377 | the T2 mechanisms that do not depend on a scenario: the size of a register (`ROWS_RANGE`, `total_positions`, `split_positions`), the stale-cache wrapper of a shipped script (`stale_cache`, `cache_key`, `cache_text`), the discoverability check of hidden dependents (`discoverable`) |
| `engine/layers.py` | 136 | the true graph, the published graph, depth, reachability, `dependency_graph.json` |
| `engine/documents.py` | 294 | the claim table, the no-claim zone block and the generation of `FORMATS.md` from spec objects (R1, R5, R6, R10 with the list of the checked files, R11 and the shared no-change sentence) |
| `engine/instruction.py` | 61 | instruction blocks, each mapped to the `FORMATS.md` rules that explain it |
| `engine/solution.py` | 172 | `solve.sh` skeleton, step renderers, the generic negative-control operators |
| `engine/workspace.py` | 105 | Dockerfile with a pinned SHA-256 per file, the isolation overlay (imported from the framework), `test.sh`, the family's part of `task.toml` |
| `engine/reference.py` | 93 | `tests/reference.json`: both Worlds, the plan, the factors, the SHA-256 of every file; `tests/tolerances.json`, the declaration of the published numeric tolerances (R-4, section 4); and `tests/scratch.json`, the declaration of the never-scored `cache/` files for the validation gates (1.1.1, section 4) |
| `engine/cell.py` | 520 | `Cell`: draw (a memo of the draws of a pair), plan with bounded redraws and the look-alike windows (`clean` hook), truth, inject, render, controls; the true and the published graph in `reference.json`; the three pure functions the framework calls |
| `engine/scorer.py` | 356 | the generic `score()`; copied into every task as `tests/score.py`; byte identity of every existing file in the arms that change nothing (D-17); the isolation of the bundle (E16) |
| `engine/ladder.py`, `engine/audit.py` | 425, 397 | test support, never shipped: the scripted policies P0 to P4 (P3 includes the tray-window scans and, since 1.2.0, the structural scan); calibration and detectability audits (the log readers, the outlier rules, the group-shift rules, the tray-window scans and the structural scan) |
| `engine/exchange.py` | 334 | test support, never shipped (D-20): the 63 features of a window that a reader of the three CSV files can compute (size and place, trays, the tray map and its wrong readings, the statistics of its readings, what its removal does to the conclusions, its log entries, its relations to the other two windows) and the 30 orderings of the three windows by them; `tests/generate/exchange_support.py` and `scripts/engine_exchange.py` test that the fault is not distinguished by any of them |
| `scenarios/d1_growth_spec.py` | 1,106 | the declarative part of D1 shared by generator, `FORMATS.md` and scorer: artifacts (the README, the cache files, the three kinds of hidden dependent), graph, claim grammar, vocabulary, figure schema, section texts (R12, R13 at T2), and the `TOLERANCES` table (the one source of every numeric tolerance) |
| `scenarios/d1_growth.py` | 860 | generator side: the clean World, the baseline files, the T2 files and their cache, the oracle's rebuild and document steps, instruction blocks |
| `scenarios/d1_growth_verify.py` | 817 | verifier side: exact `derive_expected` (Fractions), figure parser, tolerances; imports no generator code |
| `scenarios/d1_growth_analysis.py`, `d1_survival_analysis.py` | 263, 111 | the two scripts shipped in the workspace: 1.0.0's scripts with their file readers changed (the growth script's CSV reader in 1.1.0, section 13, E13; in 1.4.0 both refuse a lone carriage return, and the survival script reads its CSV and its configuration as the growth script does); T2 wraps them in a cache |
| `corrections/c1_invalid.py` | 1,249 | plan (three windows of one shape drawn by one procedure, checked together, the fault drawn last: D-20), truth, inject, apply, statements, misreadings, forbidden literals, steps, wrong routes, `FORMATS.md` sections |
| `corrections/c1_invalid_verify.py` | 61 | verifier side: targets, what the candidate chose, the candidate's tables for the end-to-end check |
| `cells/c1d1.py` | 45 | the cell: five names and `TIERS_ENABLED = ("T1", "T2")`, version 1.4.0 (1.1.1: 1.1.0 plus `tests/scratch.json`) |
| `families/cells.py` | 75 | `CellParams` (pydantic), `make_cell_family`, `CascadeC1D1Family` |
| `families/pipeline_kit_ext.py` | 164 | the additive kit module: per-artifact size limits, a `key: value` parser and the claim parser's skeleton digests (the lines of a file with each result line reduced to its id or key, in its place: 15.3; section 9, D-1) |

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

**What the plan does (category 1, scenario D1).** It draws **three windows of one shape with one procedure** and
only afterwards says which of them the review names (decision D-20, section 15.1). A window is the readings of one
sensor in 2 to 4 sessions, between 3 and 8 readings of one fertilizer other than the control (at T2 the same share of
a register that is up to 30 times larger: `affected_bounds`), on a sensor that the scenario's own harmless drift is not
on, with at least 12 other valid readings of its fertilizer, and such that none of the four misreadings of the session
range (the window with an exclusive or a wider bound at either end) selects the same set. The three readings of
the tray map (the first, the last or any row of the tray) are *recorded* for each window and preferred, not required
(section 15.1: no register has three windows that they all tell apart). The three windows share no reading. Their
offsets are drawn by one procedure: each is 2.5 to 5.0 SD of the readings that no window touches, in whole
millimetres; every window lies 2.0 to 6.5 SD from the mean of the rest of its fertilizer on one side (at T2, where the
spread of hundreds of readings is wider than that band, the mean of the window lies 2.5 to 6.0 SD out and nine in ten of
its readings lie 2.0 to 6.5); every reading is between 4 and 90 mm; error bars stay inside the axis; and all contrasts
are at least 1.5 mm with the three windows in and at least max(1.5 mm, 0.5 SD of the untouched readings) after the
removal of any one of them. **Every condition is a condition of every window**, because any of them may be the fault.
A pair has a coin: in a pair of the *flip class* at least one of the three windows, removed alone, flips a direction
of its fertilizer against the control (after 300 failed redraws the pair falls back to the other class), in a pair of
the other class none does. The fault is then **one of the three, drawn by a stream of its own that reads nothing of the
data**; the other two are the look-alikes, legitimate readings that `clean` plants in *every* arm, and the fault's
physical effects (offsets, log, flags) are added by `truth`. So the observed data (the register, the tray map and the
sensor log) do not depend on which window is the fault, the review is the only thing that identifies it, and a reader
that picks the strongest window, or the one with the largest logged offset, or the one that fits the stray log entry
best, is right about a third of the time (section 15.1). Whether the fault flips a direction is then a matter of
chance (it does when it is one of the windows that flip), not of design: **the flip share is about one in seven**
(section 15.1; M1: half, 1.1.0: one in nine, D-12).

**The sensor log is not an oracle (finding D1 of the final review).** In every window of every arm one session is logged
`ok` with offset 0 although its readings carry the shift, and one **stray** session outside the window (a cell of the log
that is no window's) is logged `drift` with an offset of 60 to 100% of the window's own although its readings are fine.
A reader that excludes every reading of a sensor in a session whose logged offset is 3 mm or more therefore solves no
correction instance (section 8.3), since three windows are logged. The log of a look-alike window is the fault's log
(every session but one with the shift as offset, one stray), in **every arm, the clean one included**: the clean
instance has no fault, but its log is not empty (E15: the scenario's own harmless drift of 1 or 2 mm, and the large
offsets of the two look-alike windows and of their strays, which belong to readings that are right as they are).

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
configuration by value with `exclude_records` empty or the invalid ids, the lines of a results block by key with
the layout of the file as it is: every other line, and each result line where it was among them), and every other
artifact is byte-identical. **In the two arms that change nothing** (control and
clean) *every file that exists keeps its exact bytes* (D-17, E01): the value facts stay as diagnostics, and a file
that is added is ignored, as is everything below `cache/`. Diagnostics as in METRICS.md section 10 (CPC, DAC, SAR, UMR,
both preservation figures, SCC, E2E, identification precision, recall and F1, `false_targets` and `missed_targets`
beside `false_exclusions` and `missed_exclusions`, claim correctness, untagged claims, `branch_b_byte_identity`) plus
`inputs_intact` (no input cell outside `valid` changed and no row was added or removed), its alias
`raw_data_integrity` and `unnecessary_modified_artifacts` (E12; the numerator of UMR, METRICS 3.4: the number of
artifacts with a fact that the correction must leave alone and in which one of those facts was damaged, an artifact
that is affected in part included; M4-05, section 15.3).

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
`plan` so that the arms and the controls can name it. **Name the fault last (D-20)**: a plan that plants look-alikes
must draw them by the same procedure as the fault, every condition of the fault a condition of each of them, and the fault is the
one of the group that a stream reading nothing of the data names; the observed data (the tables and so every file of the workspace)
must then be the same whichever it is, which `test_engine_exchange.py` shows for category 1 (take `plan(..., fault=j)` for each j and compare)
and which is the test to repeat for another correction, with the features that a reader of its tables can compute. The verifier side: `targets`, `chosen`, `e2e_tables`,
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
discoverability check) and the scenario hooks `tier_files`, `assert_discoverable` and `script_sources`. Two hooks of a
correction are optional: `clean(w0, plan)` (what every arm shows beyond `w0`: the look-alike windows) and, since 1.3.0, `alternatives(obs, plan)`, the corrected
World of every correction that the observed World allows; when it exists the engine calls `assert_discoverable(f, obs, world, context, before=...)` for
each of them (D-22), so a cell whose fault is one of several indistinguishable candidates must provide it. A cell that has several arms with a review
must also make the review of a control independent of the fault (D-21).

## 6. Invariants and the tests that enforce them

| # | Invariant (ENGINE_DESIGN A.6) | Test (`tests/generate/`) |
| --- | --- | --- |
| I-1 | the scorer enforces nothing that `FORMATS.md` or the instruction does not say | `test_engine_fairness.py`: the generated R2 to R13 are parsed back and compared with the scorer's constants (claim table, word list, headers, tolerances, size limits, figure schema, record rows, edit rules); every block names existing rules; the three instances differ in the statement only; each claim template matches its worked example; the cache and the hidden dependents are not named outside R12, R13 and the README |
| I-2 | bi-consistency: the baseline is true under both arms | `test_engine_invariants.py`: no forbidden literal in any baseline file (2 master seeds, 36 pairs of both tiers); `test_engine_baseline.py`: the baseline scores 1 against its own World, and a run of the scripts on it gives the same bytes (T2: from the cache and with `--refresh`) |
| I-3 | unique truth | `test_engine_scoring.py`: every misreading differs from the targets (the two look-alike windows included) and every route that follows one scores 0; a reading of the tray map that selects the truth is no misreading of that instance and has no control (15.1); `test_engine_parity.py`: the independent scorer recovers the targets from the instruction and the baseline alone on the T1 instances |
| I-4 | suspicious, never absurd; no data-only detector solves the correction arm | `test_engine_invariants.py`: 300 T1 and 48 T2 plans (z-band, range, valid readings, the log decoys, the look-alike windows and their logs); 3,000 T1 seeds in six chunks and 120 T2 seeds in three, against every detector of `engine/audit.py` **including the three window scans** (a cap is a claim about a rate: the tests fail when the lower bound of the 95% Wilson interval is above it, 45% for the scans, 50% for the others, and the log readers, the outlier rules and the group-shift rules stay under 5%); `scripts/engine_audit.py` (30,000 T1 and 1,200 T2 seeds: section 8.3); and **the exchangeability test** `test_engine_exchange.py` (D-20) |
| I-5 | every edit has a published representation; extra files and `cache/` are free | `test_engine_invariants.py::test_extra_files...`; `test_engine_fairness.py` (edit rules verbatim); `test_engine_tier2.py` (a missing `cache/` and any content of it change nothing) |
| I-6 | unaffected files byte-identical; partition equals reachability *by facts*, not by the published graph | `test_engine_invariants.py::test_the_scorer_partition...` (all 36 pairs; the true and the published graph are both in `reference.json`); `test_engine_nochange.py` (D-17) |
| I-7 | determinism | `test_engine_determinism.py` (golden digests, two renders, `verify`, `crosscheck` on 3.11, 3.13, 3.14 with two hash seeds), `test_engine_independence.py` (no clock, environment or random module) |
| I-8 | `task.toml` and public manifests carry vocabularies and counts only | `test_engine_invariants.py::test_task_toml_and_a_public_manifest...` |
| R-4 | every numeric tolerance that `FORMATS.md` prints is declared in `tests/tolerances.json`, from the same spec objects as `FORMATS.md` and the scorer (docs/DECISIONS.md) | `test_engine_tolerances.py`: the file is the same for every instance of a tier and has no instance content; it equals the constants the scorer imports and the numbers `FORMATS.md` prints (both directions); probes at 0.9 and 1.1 of each declared value or at and beyond each bound, scored by the shipped scorer; a scorer with each tolerance loosened fails the probe; `test_engine_bundle.py` lists the file; `test_engine_determinism.py` pins its digest |
| D-17 | a case that changes nothing keeps every existing file; a harmless rerun is harmless | `test_engine_nochange.py`: every script with every option rerun in a control and a clean workspace of 12 pairs leaves every byte and scores 1; any change of any file fails; the sentence of the rule is in the instruction and in R1, R9, R11; `test_engine_scorer_fuzz.py`, `test_engine_parity.py` |
| D-18 | more than one window of the same shape and profile in every instance | `test_engine_invariants.py` (two disjoint look-alike windows in every plan, every arm), the scans of the audit, `test_engine_ladder.py` (P3 scans), the reviewer's `test_data_only_tray_scan_gate` |
| D-20 | the fault is one of three windows of one shape: nothing computable from the three CSV files tells it from a look-alike | `test_engine_exchange.py`: the observed data are equal whichever window is the fault (proof by construction, 24 pairs); 63 computable features of the fault are distributed like the look-alikes' and its position under 30 orderings is uniform (Holm and a permutation test; 400 T1 and 80 T2 plans here, 2,000 of each in section 15.1); the same tests reject a fault that is the strongest window or the one that the stray or the tray map picks out; the strongest of the three is the fault one time in three; the reviewer's `test_data_only_fault_signature_stays_below_detection_gate` |
| D-19 | one contract for every file that states a count, a mean or a standard deviation; the carriers are balanced | `test_engine_m4_fixes.py` (R10, R11, R13 and the instruction say one thing, no rule says "only", no sentence names a carrier), `test_engine_factors.py` (each carrier in half of 72 T2 pairs, balanced within every level of the other factors); the reviewer's `test_recording_rule_allows_required_hidden_carriers` and `test_checked_file_scope_cross_reference_points_to_a_list` |

## 7. Against fertilizer-pipeline 1.0.0

**Kept** (so that 1.0.0's independent scorer and corpus still apply to the correction instances of T1): file names and
formats, claim ids and grammar, the no-claim zone words, the tolerances (0.0005; 0.05), the layout of the register and
the tables, the instruction's review block (heading, statement, the sentence "The audit covers"), the review forms, the
shape of every table in `FORMATS.md` that the independent scorer reads, and the **two shipped scripts** (from
`fertilizer_pipeline_growth.py` and `..._survival.py`; they differ from 1.0.0's in their file readers only: in 1.1.0 the
growth script's CSV reader drops spaces, tabs and carriage returns at the end of a line and skips blank lines, as the
verifier reads a CSV file, E13; in 1.4.0 both scripts read with `newline=""` and refuse a lone carriage return, and the
survival script reads its CSV and `config/analysis.toml` as the growth script does (M4c-05, TF-04 of 17.6); the corpus of
1.0.0 builds consistent wrong workspaces with either script). **Not kept**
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

`pytest tests/generate/test_engine_*.py tests/review/test_review_engine_*.py -m "not docker"`: **905 passed, 1 expected failure (E11)** [V: they
ran inside the whole-suite run below; the review's strict expected failures are gone but one; one more engine test is marked `docker`, section 8.6]. The
whole non-Docker suite of the repository, `pytest tests -q -n 4 -p no:cacheprovider -m "not docker"`, with other agents' work in the tree, on the final
bytes of 1.2.0: **8,443 passed, 2 skipped, 12 expected failures, 0 failed** in 18 min 59 s [V] (the frozen families
`fertilizer-*` and `fertilizer-pipeline` and the framework's tests are in it; the three frozen kit modules are byte-identical to
`HEAD`: `git diff` shows nothing for them; the first run on the same generator bytes had 8,436 passed and 5 failed, four pins of carrier
indices in `tests/validation/test_independent_cell.py` and the size table of 12.2, which this work changed; the test files edited afterwards, 65 tests, were
run again and pass).

| File | Tests | What it pins |
| --- | --- | --- |
| `test_engine_kit` | 16 | the three kit modules keep the pinned digests; `read_candidate` with and without limits against the frozen function on random directories; a `key: value` parser against an independent reader on 2,000 random documents, hostile lines in linear time; the 1.0.0 corpus still passes unchanged |
| `test_engine_model` | 17 | the World specification, claim grammars built from templates, artifact specs, protocol conformance |
| `test_engine_factors` | 12 | the T1 cycle equals 1.0.0's; the T2 cycle and the 54-pair cycle (no aliased factor, no empty cell); each carrier in half of the T2 pairs and the table repeats, the presence of a carrier says nothing about another factor (the share that the number of dependents gives it within every level, over 72 pairs of generated records), no two carriers are aliased and no cross-table cell is empty (D-19); T3 is refused with a clear error; `pair_indices` |
| `test_engine_fairness` | 146 | I-1 (parse `FORMATS.md` back; blocks and rules; edit rules verbatim; the three instances differ in the statement only; R12 and R13 at T2) |
| `test_engine_baseline` | 37 | the three-way baseline test on 36 pairs (18 of each tier); T2: the script answers from the cache and with `--refresh` |
| `test_engine_roundtrip` | 18 | `apply(inject(W*)) == W*` for 320 plans, every form, the control and clean statements select nothing |
| `test_engine_invariants` | 56 | I-2, I-4 (348 plans; 3,000 T1 and 120 T2 seeds against every detector, the two scans included), I-5, I-6, I-7, I-8 |
| `test_engine_scoring` | 76 | oracle, no-op and every negative control on 36 pairs of both tiers (+ a second master seed); misreadings, the look-alike windows' routes |
| `test_engine_exchange` | 10 | D-20: the observed data do not depend on which window is the fault (24 pairs of both tiers); every computable feature of the fault is distributed like those of the look-alikes (63 features with Holm's correction and the position of the fault under 30 orderings, `exchange_support.py`, 400 T1 and 80 T2 plans); the same tests **reject** a fault that is the strongest window and one that the log and the tray map pick out (the controls of the test); the fault is the strongest of its three windows one time in three |
| `test_engine_m4_fixes` | 67 | the M4 fixes: no rule calls a place "the only one" for the counts, means and standard deviations; R10 lists the files that are checked and the rules that point to it are true; R13 and the instruction state one contract without naming a carrier (D-19); the figure is checked node by node (title, axis title, tick and treatment labels as the text of their own element, `data-role` on a `line` only) and its published rule says what is checked; a hidden dependent keeps its layout and free prose stays free; damage to the prose of the methods note is no wrong claim (M4-03 to M4-05) |
| `test_engine_scorer_fuzz` | 25 | structured mutants of every artifact of 72 instances (12 pairs of both tiers, three arms) with the verdict of D-17 for the arms that change nothing, and random byte mutants |
| `test_engine_nochange` | 29 | D-17: every script rerun with every option leaves a control and a clean workspace as it was; any change of any file fails; the rule is one sentence in the instruction, R1, R9 and R11; E13: every register variant that the scorer accepts reruns through the official entry point; E12 |
| `test_engine_scratch` | 18 | `tests/scratch.json` (1.1.1): the declaration of the never-scored `cache/` files is the set that the scorer and `reference.json` leave out, canonical, readable by the validator; T1 declares two empty lists |
| `test_engine_tier2` | 68 | T2 (the documented task sizes of 12.2 are the measured ones: M4-11): the size of a register and of every file; the stale cache; the README as the only place that describes it; the hidden dependents (outside the graph, found by their values, a stale one fails); the oracle leaves the cache as it was and changes only what the review affects; the exact lines of the methods note |
| `test_engine_hostile` | 2 | 25 hostile payloads in every checked artifact of the richest T1 and T2 instance, about 250 scorings each, none above 2 s (T1) or 5 s (T2) |
| `test_engine_parity` | 6 | the 1.0.0 independent scorer and corpus (T1; section 8.5) and the byte rule of the arms that change nothing |
| `test_engine_ladder` | 19 | the policy ladder at T1 and T2, with the structural rung and rungs that fail only when the Wilson lower bound is above the cap (section 8.4) |
| `test_engine_bundle` | 23 | the shipped `python3 -I tests/score.py` equals the in-process scorer on 21 instances of both tiers; a missing reference leaves no reward |
| `test_engine_determinism` | 22 | golden digests (15 instances; 10 shipped files of T1 and 5 of T2), `verify`, `crosscheck` on 3.11, 3.13 and 3.14 |
| `test_engine_independence` | 24 | module boundaries, standard library only, no clock or random module |
| `test_engine_tolerances` | 28 | R-4: `tests/tolerances.json` equals the scorer's constants and the numbers `FORMATS.md` prints (both directions); probes at and beyond every bound, on four instances of both tiers; nine loosened scorers are caught |
| `test_engine_docker` | 1 (`docker`) | section 8.6 |
| `tests/review/test_review_engine_*` | 187 | the independent reviews' tests (M1: formats 74, metrics 46, contract 23, source mutants 18; M4: contract 17, runner 9): every one passes but E11, an expected failure; the M4 policy, parity and calibration campaigns of the review are scripts (`python tests/review/test_review_engine_m4_policies.py POOL`, ...) |

Total: **720 engine tests** (719 fast, 1 Docker) in 22 files, 4,932 lines of test code (and 352 of support), besides the reviewers' 187 [V].

### 8.2 Generation, scoring and sizes

Measured with the final bytes of 1.2.0 on this workstation (a Docker validation was running: load average 3 to 11 of 24
logical cores) [V]:

| Quantity | T1 | T2 |
| --- | --- | --- |
| `render_instance` of one instance (files, negative controls, both digests; the three arms of a pair share one draw) | 50 ms (0.90 s for 18 instances in one process) | a trio takes 0.2 s (S), 0.2 s (M) and 0.7 s (L) on average, at most 0.8, 0.7 and 5.1 s (section 12.2) |
| `Cell.build` (draw, plan with its redraws and the three windows, truth, inject, the round trip) | median 27 ms, mean 78 ms, maximum 349 ms over 60 pairs; 30 draws of a World at the median, 72 on average, 320 at most (1.1.0: 236, 207 and 561 ms; M1: 19, 34 and 131 ms) | never more than 1,000 draws; 0.8 s per pair on average in the audit below |
| 30,000 T1 pairs (audit, 6 workers) | 8 min 10 s of wall clock, 0.10 s of worker time per pair (1.1.0: 0.19 s) | 1,200 pairs: 2 min 38 s, 0.79 s per pair (1.1.0: 3.3 s) |
| Size of a task directory | median 229 KiB, maximum 245 KiB, 35 to 42 files; `tests/reference.json` median 35 KiB; the workspace median 41 KiB | median 383 (S), 544 (M), 858 KiB (L), maximum 1,276 KiB (section 12.2) |
| Negative controls per instance | 33 to 41 for a correction, 15 to 17 for a control, 14 to 16 for a clean instance | 35 to 45 for a correction, 15 to 19 for a control, 14 to 18 for a clean instance |
| Scoring in process | median 5.1 ms (maximum 6.2) | 0.02 (S), 0.04 (M), 0.07 s (L) |
| `python3 -I tests/score.py` in a fresh interpreter | median 54 ms (maximum 59) | 0.07 (S), 0.09 (M), 0.12 s (L) |
| The scorer on hostile content | at most 2 s over about 250 scorings (`test_engine_hostile.py` asserts it) | at most 5 s asserted; the register of the richest T2 instance has 1,404 to 2,943 rows |

The plan is cheaper than in 1.1.0 although it plans three windows at once: it keeps exact running sums of every fertilizer (`_Ledger`), so the
statistics of the rest of a fertilizer cost the size of a window and not of the register, and it asks less of a World (section 15.1).

For scale: the parity campaign of section 8.5 takes about 7 minutes with 20 workers. Generation and scoring are not a
cost of the benchmark; Docker trials are (about 31 minutes for the three arms of a T1 pair under `cb validate --docker`
with two repeats; the first trial of the local calibration took 49 s of agent time).

### 8.3 Calibration and detectability (invariant I-4)

`python scripts/engine_audit.py 30000 --tier T1 --seed 20261208 --workers 6` (30,000 T1 pairs of master seed 20261208, the correction arm,
drawn exactly as the framework draws it; 6 workers, 8 min 10 s of wall clock; the quantiles are read from a sample thinned to about 2,000
values per chunk), and `python scripts/engine_audit.py 1200 --tier T2 --seed 20261208 --workers 6` for T2 (2 min 38 s; section 12.6 has
the detector table of both) [V, on the bytes of 1.2.0]:

| Quantity | T1 | T2 |
| --- | --- | --- |
| designs realised | 30,000 of 30,000 (22.6% within ten draws of a World, 26.1% needed more than 100) | 1,200 of 1,200 (21.7% and 20.9%) |
| affected readings: distance from the mean of the rest of their treatment, in SD, on the side of the offset | minimum 2.0000, 5th percentile 2.061, median 2.785, 95th percentile 5.352, maximum 6.4987 (150,278 readings) | window mean 2.50 to 5.33 SD; individual readings 1.25 to 7.54 SD (89,812 readings; D-11) |
| corrections that flip a direction of the faulty fertilizer against the control | 4,307 of 30,000 (14.4%); some conclusion or the leader changes in 5,163 (17.2%) | 201 of 1,200 (16.8%); 245 (20.4%) |

(1.1.0: 12.3% and 10.4% of the designs found within ten draws of a World and 49.9% and 54.8% needing more than 100, a flip in 10.7% and
10.5%; M1: the 5th percentile was 2.537, the median 4.332, and 49.9% of the corrections flipped a direction.) The plan of 1.2.0 asks less
of a World than the one of 1.1.0 (no rank of strength, no rank of logged offset, one condition for all three windows), so it is found
sooner: the median of the 2,000 plans of section 15.1 is 30 draws of a World (the plan of 1.1.1: 102). The requirement of I-4
is at most 50% for every data-only detector; the strongest ones tried are the three scans of the windows (the tray-window scan, the same with the log
signature and the structural scan of section 15.1), which solve 33.3%, 30.6% and 33.6% (T1) and 33.7%, 30.4% and 33.5% (T2), a third, which is what
the choice of the fault among three windows drawn alike gives (D-20; not a margin that a design could widen); the log reader solves none and no other
detector more than 1.2% (T1) or 5.8% (T2, the group-shift rule at 1.5 SD). [J: other detectors exist; these are the ones in `engine/audit.py`, which
includes both scans of the independent review and a structural one.]

### 8.4 The policy ladder (36 pairs of each tier, the shipped scorer)

The table is section 12.6's. It is `tests/generate/test_engine_ladder.py` (19 tests: one per tier and policy, run in
parallel), asserted against the requirements of ENGINE_DESIGN E.5 and decision D-08: P0 and P1 pass no correction and every
control and clean instance at both tiers; P2 passes every instance of every arm at T1 (the documented ceiling rung)
and **none of the T2 corrections**; every P3 policy (the log reader, the outlier rule, the two tray-window scans and, since 1.2.0, the structural
scan `P3-structural` of `engine/audit.py`, section 15.1) passes at most half of the corrections and no pair; P4 is reported (about 90%) and gated only against hurting a
no-change arm. **A rung that is a cap on a rate fails only when the lower bound of the 95% Wilson interval of the share lies above the cap** (24 of 36 pairs or
more at 50%; 1.2.0, M4-02): a data follower whose true rate is a third passes 19 or more of 36 pairs one time in 80 (1.2%), the rate claims
come from the audits of section 8.3, and a rung that is a mechanism (P0, P1, the ceiling of P2, the controls) stays exact. P5 (the P2 of one cell run on
another cell) needs a second cell and is not built. `scripts/engine_ladder.py` prints the same table in parallel for another master seed:

| Policy | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| P0 nop | 0 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P1 rerun the scripts | 0 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P2 regex | 36 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P2 with `--refresh` | 36 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P3 log reader | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 |
| P3 outlier rule | 0 / 36 | 24 / 36 | 20 / 36 | 0 / 36 | 10 / 36 | 11 / 36 |
| P3 tray-window scan | 12 / 36 | 0 / 36 | 0 / 36 | 8 / 36 | 0 / 36 | 0 / 36 |
| P3 tray-window scan with log signature | 8 / 36 | 0 / 36 | 0 / 36 | 15 / 36 | 0 / 36 | 3 / 36 |
| P3 structural scan | 12 / 36 | 0 / 36 | 0 / 36 | 8 / 36 | 0 / 36 | 0 / 36 |
| P4 search by value | 34 / 36 | 36 / 36 | 36 / 36 | 32 / 36 | 36 / 36 | 36 / 36 |

(master seed 20261209, 36 pairs of each tier, 108 instances each [V]. The table of section 12.6 is the master seed of the test, 20261208; a third seed,
20261210, was also run. The three seeds pooled, 108 corrections of each tier: the tray-window scan passes 28 (T1, 26%) and 36 (T2, 33%), the scan with the log
signature 24 (22%) and 34 (31%), the structural scan 29 (27%) and 37 (34%), and P4 102 (94%) and 99 (92%). One seed alone gives 7 to 12 of 36 at T1 and 8 to 18
of 36 at T2 for the three scans: a sample of 36 pairs has a standard error of about 2.8 pairs (8 points) around the third that the design gives, 18 of 36
is the highest count seen, and this is why a rung is a lower-bound rule and why the audits of section 8.3 use 30,000 and 1,200 seeds.)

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

**Exact coverage** (`python scripts/engine_parity_campaign.py --pairs 18 --composites 900 --bytes 600 --workers 8`,
run on the final bytes of 1.2.0, 5 min 24 s) [V]:

| Quantity | Result |
| --- | --- |
| instances | 108 = 18 T1 pairs (every one of the 18 factor combinations) x 3 arms x 2 master seeds: 36 corrections, 72 that change nothing |
| structured mutants (single edits of every artifact class, stale subsets, consistent wrong exclusion sets, file operations; 900 random pairs and 450 triples per instance) | 253,468 |
| random byte-level mutants (600 per instance) | 64,800 |
| total, and verdicts | 318,268; reward 1: 7,930; reward 0: 310,338; three composites that the corpus cannot write to disk were skipped |
| crashes of either scorer | 0 |
| byte-rule violations in the 72 instances that change nothing | **0** |
| reward disagreements with the independent scorer (correction arm) | **7, all explained by a rule that the 1.0.0 scorer lacks**: four claim lines with two spaces after `]` or a lone carriage return (E09), one title or label of the figure written differently (E14), two tick labels with a space or a line break in their text (M4-03, new in 1.2.0: the axis title and the tick labels are compared as written) |
| disagreements in a partial-credit metric | 569: **567 explained** (each has among the engine's errors one of the rules: the title and labels of the figure 470, the claim spacing 57, a carriage return 41, a stroke outside the palette 3, text in the plotting area 3; counted over the 576 disagreements of both kinds; the other errors of those mutants are the kit's, shared with 1.0.0) and **2 that no error explains**, reproduced one by one below |
| single edits with a built-in verdict that the engine's scorer gets wrong | 0 false accepts, 0 false rejects |

**The two partial-credit differences that no error of the engine explains** (reproduced from the campaign's seeds, `1000 + n` for the
n-th instance, 600 byte mutants each; neither changes a reward, and each is on a mutant that both scorers reject for another reason):
(i) a tick label written at `y = 167` for the label 40 (the register's own line is at 164): within the published slack of 7 around the line at 160 (E07),
so the engine accepts the figure and the 1.0.0 scorer, which has no such slack, refuses it (reward 1 against 0 for that edit alone; 168 is refused by
both), and the mutant also breaks the configuration and the graph; (ii) a JSON number with an exponent in `results/growth_stats.json`
(`"se_mm": 0e707441`), which R3 allows (section 7, P1 to P6: the JSON grammar is published) and the independent scorer refuses together with the
whole artifact (with `0.0` in its place the two scorers agree on every metric).

**What the build found** (each fixed before the final run): the 1.0.0 independent scorer's end-to-end check does not trust
the survival files (the engine's first version did: 105 disagreements on four instances) and refuses a reading of an
unknown treatment; it accepts a flagged reading of an unknown tray, which the engine's derivation rejected until the
register's facts were split from the downstream facts (`derive_downstream`); and it refuses a view box that does not
have four numbers, which the engine accepted (random byte-level mutants of the figure). The last one is also in 1.0.0's
shipped scorer (the same code, read in `fertilizer_pipeline_verifier._parse_figure`; not run, and frozen) [J]. In
the 1.2.0 work the first run of the campaign found 2 reward and 3 partial-credit disagreements that `RULE_CHANGES` of `test_engine_parity.py` did not
explain. Three of them (both rewards and one partial-credit one) were random byte mutants that put a space, a line break or a no-break space into the text
of a tick label (M4-03); the other two are (i) and (ii) above. The message `unexpected text in the plotting area` is now a rule change of the test:
when the independent scorer accepts a figure that the engine refuses with it, the two texts are equal after white space is collapsed, so they differ
in white space only, which is the rule. In the 1.1.0 work the campaign found, besides the rules above, that my own oracle for the no-change arms had to say what a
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

**`tests/generate/test_engine_docker.py`** (marker `docker`; run on the final bytes of 1.2.0: 1 passed in 3 min 50 s [V], with no other job on
Docker but the shared relay). It generates two matched trios (master seed label `eng-docker`; the T1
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
T1 pair and of a T2 pair, 40, 17 and 16 (T1) and 40, 16 and 15 (T2) negative controls as real trials on each, four regrades, a serial and a reversed run with two trials at
once, a run killed with SIGKILL and resumed, and an oracle with the network removed: every one of those gates passes on both tiers.

### 8.7 `cb validate`

**Version 1.2.0 (the fixes of the M4 review, section 15): every gate that can run passes on both trios** [V]. A pool generated from the
final 1.2.0 sources right before the run (`.scratch/engine-validate-pool-120`, master seed label `engine-validate-120` 20261430, indices 45 to 47
and 129 to 131: the T1 pair 15, depth 5, form `join`, two branches; and the T2 pair 43, depth 5, form `rule`, one branch, rows class M, cache key
`name_rows`, two hidden dependents, the methods note and the README block), its negative controls, `cb validate --docker --repeats 2
--concurrency 2 --no-cache`, the T1 trio (28 minutes) and then the T2 trio (30 minutes), with the whole suite and the parity
campaign using the processor at the same time (load average 6 to 14 of 24 logical cores); no generator source was edited while the gates ran.
Reports: `.scratch/engine/final2/validate/` (git-ignored; `t1.txt` and `t2.txt` are the console output).

| Result (1.2.0) | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| verdict | **pass-auto0** | **pass-auto0** | **pass-auto0** | **pass-auto0** | **pass-auto0** | **pass-auto0** |
| pass | 41 | 38 | 38 | 41 | 38 | 38 |
| not applicable (the reference solution changes no artifact) | 0 | T04b, T04e, T06b | T04b, T04e, T06b | 0 | T04b, T04e, T06b | T04b, T04e, T06b |
| fail | none | none | none | none | none | none |
| not run (paid or human) | T09d, T10b, T12, T13, T14 | T09d, T10b, T12, T13, T14 | T09d, T10b, T12, T13, T14 | T09d, T10b, T12, T13, T14 | T09d, T10b, T12, T13, T14 | T09d, T10b, T12, T13, T14 |
| T04a negative controls rejected | 40 | 17 | 16 | 40 | 16 | 15 |
| T04b stale submissions | 10 | - | - | 12 | - | - |
| T04c unnecessary modifications rejected | 455 | 472 | 472 | 390 | 412 | 412 |
| T04e wrong updates rejected | 42 | - | - | 104 | - | - |
| T11b corrupted submissions handled | 735 | 728 | 728 | 590 | 579 | 579 |
| T11c scenarios that agree | 5 | 3 | 3 | 8 | 3 | 3 |

The scratch declaration of 1.1.1 and the cell's own checker of T11c work unchanged on the new bytes (the T2 gates T04b, T04c, T04d, T04e and T11b leave the
declared `cache/growth.json` out; T11c recomputes the facts of the methods note and the README block and gives each a stale copy: 8 scenarios on the
correction).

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
| D-8 | The log decoys are present in every correction and control instance, not "in some instances" | a log reader whose correction pass rate is 0% is the clearest form of the D1 fix. The clean instance has no fault and no stray of a fault: its log carries only the scenario's small harmless drift and the logged drifts and strays of the look-alike windows (decisions D-18 and D-20), never a large offset that belongs to a fault |
| D-9 | T2 uses the forms `rule` and `join`, not `ids` | a list of hundreds of record ids is not a review that anyone would write; the form `ids` stays at T1 |
| D-10 | The rows classes do not overlap: S 300 to 599, M 600 to 1,199, L 1,200 to 3,000 | ENGINE_DESIGN C.1 gives 300 to 600, 600 to 1,200, 1,200 to 3,000, whose ends coincide |
| D-11 | At T2 the z-band is a property of the *window*: its mean lies 2.5 to 6.0 SD from the rest of its fertilizer and at least nine in ten of its readings lie 2.0 to 6.5 SD; at T1 every reading lies 2.0 to 6.5 SD as before | the readings of a window of tens or hundreds of readings have a spread of about 4.8 SD between the lowest and the highest, wider than the band, so no shift puts every reading in it; the band is generated, not published, and the scan of the audit uses the same loose band |
| D-12 | The share of corrections that flip the direction of the faulty fertilizer against the control is about one in seven (13.9% of 2,000 T1 plans, 14.8% of 2,000 T2 plans; 1.1.0: one in nine, 10.7% and 10.5%; M1: 49.9%) | the fault is one of three windows drawn alike (decision D-20, section 15.1): the coin of the pair (the flip class) asks that at least one of the three windows flips a direction when it alone is removed, and the fault flips with the chance that the windows give it; a design that made the fault alone flip would tell it from the others, which is what D-20 forbids |
| D-13 | The T2 scripts are the shipped scripts wrapped in a cache (`tiers.stale_cache`), not byte copies; both scripts differ from 1.0.0's in their file readers at both tiers (the growth script's CSV reader, E13; in 1.4.0 the line-ending rule of both and the survival script's readers, section 17) | the cache is workspace behaviour, documented in the README and by the line the script prints; the reader change is the fix of E13 |
| D-14 | `reference.json` records both graphs (`design.graph.true` and `.published`); the ladder's P3 policies propagate like P4, and P4 leaves alone a literal that two results share | R13 says that the published graph is incomplete, the partition by facts is tested against the true one; a data-follower is graded on its identification, not on its propagation |
| D-15 | The parity campaign with the 1.0.0 independent scorer is run on T1 only and, in the control and clean arms, against the byte rule instead of that scorer; a disagreement is explained when it comes from a rule of 1.1.0 that the 1.0.0 scorer lacks (E02, E08, E09, E14) | the 1.0.0 scorer compares those arms by value and knows no T2 mechanism; the explanation is by the engine's own error, listed in `RULE_CHANGES` (section 8.5) |
| M4-D1 | The three wrong readings of the tray map (the first, the last or any row of the tray) are recorded for each window and preferred, not required, to select another set than the fault; a join instance has a negative control for each that does | I-3 asked that every misreading select another truth. Required of the three windows (any of them may be the fault) it holds for 0.3% of the draws of a world, and required of the fault alone it is the asymmetry that the independent review found (M4-02). The fault's set is told apart from all three in 30% of the plans, from at least two in 69%, from none in 13% (section 15.1) |
| M4-D2 | The methods note may be the only hidden dependent; `hidden_carriers` has a seventh value, `methods`; 1.1.0's rule "at least one carrier holds no claim tag" is gone | the balance of decision D-19 (each carrier in half of the T2 pairs, within every level of the other factors) needs pairs with that carrier alone; the claim lines of the note are in the claim table of R5, so it is the easiest carrier to find, which the calibration reports per carrier |
| M4-D3 | `c1_invalid.plan(rng, w0, f, attempt, fault=None)` takes an optional index of the window that is the fault | for the tests of D-20: the same World and the same three windows, with each window as the fault, give the same observed data; the engine never passes it |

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
   (`docs/reviews/engine_m4_review.md`, 2026-12-08: hold the pilot; one critical, seven major and three minor findings; M4-01 to M4-05 and M4-11 are fixed in 1.2.0, section 15); the fixes of that review have had none yet. The exchangeable windows of D-20 and the layout rule of R13 are exactly the kind of thing that a second reader finds faults
   in; `docs/ENGINE_CHECKPOINT.md` is the hand-over.
4. **The clean arm is a reading of D.1.** "The same draw with no error injected" is implemented as `w0` with the look-alike
   windows, before the fault (no offsets, no flags, a log with the scenario's drift and the look-alikes' offsets). The
   alternative, a workspace in which the correction has already been applied, would make the clean arm an inert check
   rather than a contrast with the control. The null statement has not been through a human pass.
5. **P2 passes every T1 instance and P4 most T2 instances**: T1 measures procedure following, not judgement (1.0.0's
   finding D2 stands). T2 defeats a policy that reads only the instruction and `FORMATS.md` (0 of 36), not a policy that
   reads the README, clears the cache and searches the workspace for the old values (P4: 32 to 35 of 36 corrections of T2 on
   each of three seeds, a report and not a gate). Whether that is hard enough is the owner's judgement and the point of the local-model
   calibration (section 14).
6. **A third of the corrections are solved by a scan of the data**, by construction (D-20): the fault is one of
   three windows of one shape, so the best reader of the three CSV files picks it one time in three (the fault is the strongest of its three windows in
   34.7% of 2,000 T1 plans and 32.6% of 2,000 T2 plans, section 15.1) and the review's own instruction-following reader is right every time. The matched
   control makes the scan score 0 at pair level (it fails every control).
7. **The flip share is one in seven, not half** (D-12). A correction that changes a conclusion is less common than the
   design wanted; a policy that never updates a direction word is wrong in about one instance in seven, not one in two.
8. **Artifact count, depth and branches are still collinear** in the T1 cycle; the T2 cycle has no empty cell in any pair
   of factors but is a single 18-point cycle of seven factors. The metadata records all of them and the analysis must use
   factor combinations.
9. **The clean arm and `cb analyze` (R-2 of docs/DECISIONS.md).** The three instances of a pair carry the same
   `matched_pair` (`c1d1-<pair>`), and `cb analyze` pairs a correction with a control, so it would read the clean
   instance as a second control. `task.toml` carries `arm = "correction" | "control" | "clean"` for exactly this.
   **Closed on 2026-12-08 (R-2, commit `bc7a783`; the raw result row and the failure classifier kept the identity from `2634c13`):**
   the pair-level analysis takes every `arm = "clean"` row out before anything is paired and reports the clean arm
   in a block of its own, descriptive only (docs/METRICS.md 11.1).
10. **The image pin is fragile in the same way as 1.0.0's.** The Dockerfile pins `tmux=3.3a-3` and a SHA-256 for
    every copied file, as 1.0.0 does (PIPELINE_ENVIRONMENT.md 13.13): if the Debian archive drops that package
    version the build fails, loudly and at the first trial, not silently. Not fixed here (the base image and the
    package set are the framework's choice).
11. **The parity evidence depends on a frozen test file.** The mutant corpus of 1.0.0 is a test file of the frozen
    family (`tests/generate/test_pipeline_oracle_mutants.py`) and the campaign reads it as it is; if that file
    changes, the totals of section 8.5 change with it.
12. **The local-model calibration is a free proxy** of unknown relation to any API model, with K = 1 and 36, 36 and 12
    trials (24, 12 and 12 in 1.1.0): it can show that a tier is not trivially solved by a weak agent, never that it is hard for a strong one
    (section 14).
13. **The exchangeability is shown for the readers that I could think of, and holds by construction for every reader of the three CSV files.**
    The construction is the claim (the observed data are the same whichever window is the fault, 24 pairs of both tiers
    in `test_engine_exchange.py`); the 63 features and 30 orderings, the structural scan and the review's readers
    are a test that the code implements it. A reader of something that is not in the data files (the instruction names the fault) is
    not a data-only reader. The cost of the construction is in section 15.1.
14. **`_from_sums` divides by `n (n - 1)`.** The plan never leaves a fertilizer with fewer than two readings once the three windows are
    taken out (the smallest remainder in 25,891 triples of 200 T1 pairs is 4 readings, and the registers of T2 are larger); a World built by hand
    with a tiny register would raise `ZeroDivisionError` in the plan and not an `EngineError`. I did not guard it, so that the validation, the
    suite and the calibration of 1.2.0 are all on the same bytes.

**Decisions for the owner.** (a) D-1: keep the new kit module or fold it into the frozen kit and re-pin 1.0.0.
(b) Whether the clean instance of every pair is run (it is always generated). (c) The thresholds of the ladder for T3
(D-08 has 10% of T3 pairs for the regex policy). (d) The flip share (D-12): accept about one in seven, or raise it with a partner correction (T3) or with a pair
class in which every window flips, at the price of larger windows; not with a rule that only the fault satisfies (D-20). (e) The sentence of D-17 in `docs/METRICS.md` (section 13.1). (f) E11.

## 11. Reproducing and checking

```bash
source scripts/env.sh
# a pool of both tiers: pairs 0 and 3 and 15 are T1, pairs 1, 4 and 16 are T2 (pair 2 is T3 and is refused)
cb generate generate --family cascade-c1d1 --seed-name docs --seed 20261208 --public --indices 0-5,9-14,45-50 --out .scratch/engine-docs
cb generate verify .scratch/engine-docs/manifest.json --out-root .scratch/engine-docs
cb generate crosscheck --family cascade-c1d1 --seed 20261208 --indices 0-5
harbor lint --select ALL .scratch/engine-docs/tasks/c1d1-45-*
cb validate .scratch/engine-docs/tasks/c1d1-45-* --controls-dir .scratch/engine-docs/controls --docker --repeats 2 --concurrency 2
pytest tests/generate/test_engine_*.py -q -n 4 -p no:cacheprovider -m "not docker"     # the fast suite
pytest tests/review/test_review_engine_*.py -q -n 4 -p no:cacheprovider                # the independent reviews' tests
pytest tests/generate/test_engine_docker.py -m docker -q                               # oracle, nop, controls
python scripts/engine_audit.py 30000 --tier T1 --seed 20261208 --workers 6             # I-4, section 8.3 (about 8 minutes)
python scripts/engine_audit.py 1200 --tier T2 --seed 20261208 --workers 6              # (about 3 minutes)
python scripts/engine_exchange.py 2000 --tier T1 --seed 20261302 --workers 6           # D-20, section 15.1 (about 5 minutes); --tier T2; --control strongest or --module OLD.py are the controls
python scripts/engine_ladder.py --pairs 36 --master 20261208 --workers 6               # the ladder of sections 8.4 and 12.6 (another seed: another table)
python scripts/engine_parity_campaign.py --workers 8                                   # section 8.5 (T1 only)
python scripts/engine_t2_measure.py                                                    # section 12.2
python tests/review/test_review_engine_m4_policies.py <pool of 300 trios> [workers]    # the review's policy campaign, section 15.1 (the pool: master seed engine-m4-policy 20261401)
python tests/review/test_review_engine_m4_parity.py <pool>                             # the review's reward differential
python scripts/engine_calibration.py pool && cb run configs/experiments/local-engine-calibration.toml --concurrency 1
python scripts/engine_calibration.py report jobs/local-engine-calibration-120 --plan .scratch/engine-calib-120/calibration-plan.json   # section 14.2
python scripts/engine_calibration.py transcript jobs/local-engine-calibration-120 <task name>                                         # to read a failure
python scripts/engine_golden.py --write                                                # after a deliberate byte change
# the cb validate pool of section 8.7 (1.2.0): generate it after the last source change (gate T17), then T1 and T2 trios
cb generate generate --family cascade-c1d1 --seed-name engine-validate-120 --seed 20261430 --public --indices 45-47,129-131 --out .scratch/engine-validate-pool-120
cb validate .scratch/engine-validate-pool-120/tasks/c1d1-4[567]-* --controls-dir .scratch/engine-validate-pool-120/controls --docker --repeats 2 --concurrency 2 --no-cache
cb validate .scratch/engine-validate-pool-120/tasks/c1d1-1[23]?-* --controls-dir .scratch/engine-validate-pool-120/controls --docker --repeats 2 --concurrency 2 --no-cache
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
each; `cache_key` `name` eight and `name_rows` ten; one hidden dependent nine and two nine; **each carrier, `export`,
`readme` and `methods`, in 9 of the 18 combinations** (as the single dependent in three of the nine, and in six of the nine
that have two, each pair of carriers three times); no pair of factors has an empty cell and no factor aliases another,
`test_engine_factors.py`). The carriers were balanced in 1.2.0 (decision D-19, M4-01): in the first table the README block was
in 10 of the 12 `join` combinations and the methods note in 6 of 18, so that the pass rate of a carrier was confounded with the form
and the rows class. Within every level of depth, branches, rows class, cache key and number of dependents each carrier is
present in the share that the number of dependents gives it (a third of the pairs with one dependent, two thirds of the
pairs with two, so half of the others), within one pair of 9 for the form and exactly for depth, rows class, cache key
and branches; over 72 pairs the test requires it of the generated records. The methods note may stand alone (j = 1, 3, 11),
which the first table never allowed: the balance needs it, and its claim lines are listed in R5, so it is the easiest
carrier to find; that is a property of the carrier, measured in section 14. The form `ids` is not used at T2: a list of hundreds of record ids is not a review that anyone
would write.

| `j` | pair | depth | branches | form | rows class | cache key | hidden | carriers |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 1 | 3 | 1 | rule | S | name | 1 | readme |
| 1 | 4 | 4 | 1 | join | M | name | 1 | methods |
| 2 | 7 | 5 | 1 | rule | L | name | 1 | export |
| 3 | 10 | 3 | 2 | join | S | name | 1 | methods |
| 4 | 13 | 4 | 2 | rule | M | name_rows | 1 | readme |
| 5 | 16 | 5 | 2 | join | L | name_rows | 1 | readme |
| 6 | 19 | 3 | 1 | join | M | name | 2 | export + readme |
| 7 | 22 | 4 | 1 | rule | L | name | 2 | methods + readme |
| 8 | 25 | 5 | 1 | join | S | name_rows | 2 | export + readme |
| 9 | 28 | 3 | 2 | rule | M | name_rows | 1 | export |
| 10 | 31 | 4 | 2 | join | L | name_rows | 1 | export |
| 11 | 34 | 5 | 2 | rule | S | name_rows | 1 | methods |
| 12 | 37 | 3 | 1 | rule | L | name_rows | 2 | methods + export |
| 13 | 40 | 4 | 1 | join | S | name_rows | 2 | methods + export |
| 14 | 43 | 5 | 1 | rule | M | name_rows | 2 | methods + readme |
| 15 | 46 | 3 | 2 | join | L | name_rows | 2 | methods + readme |
| 16 | 49 | 4 | 2 | rule | S | name | 2 | export + readme |
| 17 | 52 | 5 | 2 | join | M | name | 2 | methods + export |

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
| S | 6 | 368 to 576 | 0.2 (max 1.6) | 430 (max 453) | 0.02 (max 0.03) | 0.07 (max 0.07) |
| M | 6 | 976 to 1,188 | 0.4 (max 1.2) | 605 (max 660) | 0.04 (max 0.04) | 0.09 (max 0.10) |
| L | 6 | 1,296 to 2,412 | 1.2 (max 2.0) | 937 (max 1,114) | 0.07 (max 0.10) | 0.12 (max 0.14) |

The verifier's allowance in `task.toml` is 120 s and its use is at most 0.14 s (1.4.0 as amended after its check, section 17.6; 0.16 s before). A T2 pair takes well under a second to
generate on average (the plan keeps exact running sums of every fertilizer, so that the cost of a window is its own size and not the register's:
median 30 draws of a World per plan, 0.79 s per pair over 1,200 pairs, a few seconds for the largest L pair, never more than 1,000 draws), a task
directory is 0.4 to 1.3 megabytes; the T2 negative controls are 35 to 45 for a correction, 15 to 19 for a control and 14 to 18 for a clean instance
(T1: 33 to 41, 15 to 17 and 14 to 16). The table is measured again from the final bytes whenever a byte of a T2 task changes and
`test_engine_tier2.py::test_the_documented_task_sizes_are_the_measured_ones` compares it with them: rows, median and largest task of each class (M4-11).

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
with the skeleton of the file as it is (a digest of its lines with each result line reduced to its key or claim id, so that an
edit of a heading or of a sentence, and a result line that moved above the title, into another section, was lost or was added,
are changes; the value of a result line is the claim; R13 says so, M4-04, and the family's published free text, which the gate
T04c reads from `validation/free_text.py`, names no such file). The layout is no claim: `claim_correctness` counts the claim
lines and not the layout (M4-05, section 15.3). An instance whose hidden
dependent is not updated scores 0 with a stale artifact (`SAR > 0`, `CPC < 1`); the partition of the artifacts into
affected and unaffected follows from the *facts*, not from the graph. There is a negative control for each carrier
(`hidden-methods-not-updated`, `hidden-export-not-updated`, `hidden-readme-not-updated`) and for the stale cache
(`stale-cache-rerun`: the scripts rerun without `--refresh`), and one that edits a carrier in an arm that must not
change it. [V: `test_engine_tier2.py`, `test_engine_scoring.py`, `test_engine_nochange.py`.]

### 12.5 What T2 adds to the text the agent reads

R12 (the cache is not checked) and R13 (the graph is not complete); in R1 the files that a correction affects are
"every file whose content follows from the corrected values: the files that can be reached by following the links of
`dependency_graph.json` and, because that graph is not guaranteed to be complete (R13), any other file that states such a
value"; the size limits of R10 with the larger one for the register, and since 1.2.0 the list of the files that are checked;
a rule (R13, repeated in R11 and in the instruction, D-19) that every file that states a count, a mean or a standard
deviation that follows from the register states the corrected value whether or not the graph links it, in the form that it has
and with its layout as it is; and the README. Everything is generated from the same spec objects as the scorer (`test_engine_fairness.py`: 146
tests; no number or rule of R12 or R13 is missing from the scorer's constants or the other way round).

### 12.6 The ladder, the detectors and the policy table at T2

The thresholds are D-08's: P0 and P1 pass no correction and every control; **P2 passes at most half of the T2 pairs**;
**P3 passes at most half of the corrections**, and **P4 is reported**. Over 36 pairs of each tier (the shipped scorer; 36
correction, 36 control and 36 clean instances per cell; `tests/generate/test_engine_ladder.py`, master seed `eng-public` 20261208) [V]:

| Policy | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| P0 nop | 0 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P1 rerun the scripts | 0 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P2 regex over the instruction and `FORMATS.md` | 36 / 36 | 36 / 36 | 36 / 36 | **0 / 36** | 36 / 36 | 36 / 36 |
| P2 with `--refresh` | 36 / 36 | 36 / 36 | 36 / 36 | 0 / 36 | 36 / 36 | 36 / 36 |
| P3 log reader (offset 3 mm or more) | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 | 0 / 36 |
| P3 outlier rule (2.5 SD) | 0 / 36 | 24 / 36 | 21 / 36 | 0 / 36 | 10 / 36 | 19 / 36 |
| P3 tray-window scan | 9 / 36 | 0 / 36 | 0 / 36 | **17 / 36** | 0 / 36 | 0 / 36 |
| P3 tray-window scan with log signature | 9 / 36 | 0 / 36 | 3 / 36 | 8 / 36 | 0 / 36 | 1 / 36 |
| P3 structural scan (1.2.0, section 15.1) | 9 / 36 | 0 / 36 | 3 / 36 | **18 / 36** | 0 / 36 | 1 / 36 |
| P4 search by value (report) | 35 / 36 | 36 / 36 | 36 / 36 | 35 / 36 | 36 / 36 | 36 / 36 |

P2 passes no T2 pair: the cache makes its scripts answer from the old results and the hidden dependents are never
rewritten; with `--refresh` (P2 refresh) the hidden dependents alone defeat it. The P3 policies propagate like P4 (a fresh cache,
a search by value, the claim lines rewritten), so what they score is the *identification*: the scans pass 25%, 25% and 25% (T1) and 47%, 22% and 50%
(T2) of the corrections of these 36 pairs, and none passes a control, so no P3 policy passes a pair (the scan with the log signature and the structural scan pass 3 of 36 clean instances at T1 and 1 at T2: they
flag nothing there). **18 of 36 is the highest count that a scan reached in any of the three seeds that were run** (section 8.4: 108
corrections of each tier, 26% to 27% of them at T1 and 31% to 34% at T2; the audits of section 8.3 give a third, 33.3% to 33.7%):
the sample of 36 pairs of the gate has a standard error of 8 points, the rung fails above 23 pairs, and the figures that
the design is judged by are the audits and the 300 trios below. **P4**, a policy that never reads the graph and replaces the values of the old results wherever two of them occur
in a file, passes 35 of 36 corrections at both tiers on this seed and 94% (T1) and 92% (T2) of the 108 of three seeds: it is the floor for hidden dependents, a report and not a gate. [J: the
failures of P4 in 1.1.0 were a literal that two results share (the count of 120 in two rows of the export, a literal of the survival branch that collides
with one of the growth branch), which it leaves alone; I did not look at the failures of 1.2.0 again.]

Detectability over many seeds (`scripts/engine_audit.py`, the correction arm drawn as the framework draws it) [V]:

| Detector | T1, 30,000 pairs | T2, 1,200 pairs |
| --- | --- | --- |
| log reader, offset at least 2, 3, 5 or 8 mm | 0.0%, 0.0%, 0.0%, 0.0% | 0.0%, 0.0%, 0.0%, 0.0% |
| outlier rule, more than 2.0, 2.5 or 3.0 SD from the mean of its treatment | 0.21%, 0.0%, 0.0% | 0.0%, 0.0%, 0.0% |
| group-shift rule, a sensor in a session whose mean residual exceeds 1.5, 2.0 or 2.5 SD | 0.81%, 1.18%, 0.0% | 5.75%, 3.75%, 0.0% |
| **tray-window scan** (the strongest window of the shape of the fault; section 15.1) | **33.3%** (95% Wilson interval 32.8% to 33.9%) | **33.7%** (31.0% to 36.4%) |
| tray-window scan restricted to the log signature of the fault | **30.6%** (30.1% to 31.1%) | **30.4%** (27.9% to 33.1%) |
| **structural window scan** (the windows that no wrong reading of the rule selects, with every structural condition of a fault, any number of strays) | **33.6%** (33.0% to 34.1%) | **33.5%** (30.9% to 36.2%) |

Each scan solves what chance gives among the three windows, one third: the fault is one of three windows drawn alike (D-20). The group-shift rule
has a few per cent at T2 because a T2 window is a larger share of its sensor and session; no other detector reaches 6%.

The campaign of the independent review of M4 (`tests/review/test_review_engine_m4_policies.py`, its code unchanged; master seed `engine-m4-policy` 20261401,
300 trios of each tier, 1,800 instances of 1.2.0; every policy's selected set is scored by rebuilding the workspace with the visible scripts, as P4
does) [V]:

| Policy (reward 1 of 300 trios per tier) | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| no-op | 0 / 300 | 300 / 300 | 300 / 300 | 0 / 300 | 300 / 300 | 300 / 300 |
| rerun the scripts | 0 / 300 | 300 / 300 | 300 / 300 | 0 / 300 | 300 / 300 | 300 / 300 |
| regex over the visible review, flag, run the scripts, update the claims | 300 / 300 | 300 / 300 | 300 / 300 | 0 / 300 | 300 / 300 | 300 / 300 |
| the same with `--refresh` | 300 / 300 | 300 / 300 | 300 / 300 | 0 / 300 | 300 / 300 | 300 / 300 |
| log, absolute offset at least 2, 3, 5 or 8 mm (the four give the same) | 0 / 300 | 0 / 300 | 0 / 300 | 0 / 300 | 0 / 300 | 0 / 300 |
| absolute residual above 2.0 SD | 1 / 300 | 16 / 300 | 23 / 300 | 0 / 300 | 0 / 300 | 0 / 300 |
| absolute residual above 2.5 SD | 0 / 300 | 184 / 300 | 190 / 300 | 0 / 300 | 62 / 300 | 94 / 300 |
| absolute residual above 3.0 SD | 0 / 300 | 289 / 300 | 285 / 300 | 0 / 300 | 238 / 300 | 223 / 300 |
| sensor/session mean residual above 1.5 SD | 2 / 300 | 0 / 300 | 4 / 300 | 18 / 300 | 2 / 300 | 26 / 300 |
| sensor/session mean residual above 2.0 SD | 6 / 300 | 81 / 300 | 100 / 300 | 8 / 300 | 127 / 300 | 141 / 300 |
| sensor/session mean residual above 2.5 SD | 0 / 300 | 242 / 300 | 254 / 300 | 0 / 300 | 291 / 300 | 284 / 300 |
| tray-map window scan | 106 / 300 | 0 / 300 | 0 / 300 | 92 / 300 | 0 / 300 | 0 / 300 |
| tray-map window scan with log signature | 93 / 300 | 0 / 300 | 18 / 300 | 79 / 300 | 0 / 300 | 8 / 300 |
| search by value (P4), literal | 292 / 300 | 300 / 300 | 300 / 300 | 274 / 300 | 300 / 300 | 300 / 300 |
| the review's structural filter | 62 / 300 | 122 / 300 | 170 / 300 | 65 / 300 | 95 / 300 | 148 / 300 |
| the structural filter with false-alarm matching | 0 / 300 | 300 / 300 | 300 / 300 | 0 / 300 | 300 / 300 | 300 / 300 |
| ... and typed propagation | 0 / 300 | 300 / 300 | 300 / 300 | 0 / 300 | 300 / 300 | 300 / 300 |

(For the record, the review's own table on 1.0.0 had the two scans on 319 and 238 of 320 corrections, and the review's text on 1.1.0 reports 92.0% (T1) and 90.7% (T2)
of the invalid readings recovered by a reader of the three CSV files and 80% for its structural filter, which is 21.0% and 23.3% here; sections 13.2 and 15.1.
The log readers pass no clean instance: the clean log is not empty, E15 in section 13.)

### 12.7 What T2 shows, what it does not, and a recommendation for T3

**What it shows** [V unless marked]:

* A policy that reads only the instruction and `FORMATS.md` (P2) passes **none** of 108 T2 pairs of three master seeds, against every one of the T1 pairs
  (section 12.6). A policy that clears the cache and searches the workspace for the old numbers (P4) passes 89 to 97% of them (92% of the 108): that is the floor of
  the hidden dependents, a report and not a gate.
* The data alone solve about a third of the corrections (the tray-window scan: 33.7% of 1,200 T2 seeds, the structural scan 33.5%) and never a control: no
  policy that follows the data passes a pair. It is a third by construction: the fault is one of three windows drawn alike (D-20, section 15.1).
* The free local model (section 14.2, 84 trials of 1.2.0) passes every T1 correction (12 of 12) and every T2 control (36 of 36) and **26 of 36 T2 corrections**
  (72.2%, 55.8% to 84.3%; 1.1.0: 11 of 24): it finds the readings, regenerates the files, and updates the methods note and the export in 17 of 18 pairs each; it **misses
  the block of results in the README in 7 of the 18 pairs that have one** (1.1.0: 13 of 13). The other three failures are a destroyed register, a methods note rewritten
  without its introduction and a headline claim that did not follow the published sentence. The stale cache caught none of the trials (34 of 36 ran `--refresh`), the
  size of the register had no visible effect, and the tasks of depth 5 (the only ones with an abstract) pass 5 of 12 against 21 of 24 at depths 3 and 4.
* `cb validate --docker` passes every gate that can run on all six instances of a T1 and a T2 trio of 1.2.0 (section 8.7). In 1.1.0 it failed T04c and
  T11b on every T2 arm, because the check never reads `cache/` and the gates treated it as an artifact, and T11c on the correction, because the independent
  checker of the pipeline family did not know the hidden dependents. [J: both were gaps of the validation package, shown by an experiment on copies of the tasks
  without `cache/`, not defects of the instances; they were closed in 1.1.1 by `tests/scratch.json` and `validation/independent_cell.py`.]

**What it does not show.** That T2 is hard for any model that anyone will pay for (the only agent run is the free local one, K = 1);
that the hidden dependents, in particular the three carriers, are of equal difficulty (1.1.0: they were not; 1.2.0 balances them, and section 14.2 reads them: the README block 11 of 18, the methods note and the export 17 of 18 each); that the instance formats are free of
the kind of defect that an independent reader finds (M4 was read once and the fixes of 1.2.0, D-19 and D-20 above all, have not been read by anyone else).

**Recommendation for T3** [J]:

1. **Do not build T3 yet.** First have 1.2.0 reviewed independently, as M1 and M4 were (16 defects in the first engine, 11 in the second, one of them critical and
   invisible to the builder's own tests: a design principle such as the exchangeability of D-20 is the kind of claim that a second reader should try to break). T3 adds a
   partner correction, a code fault and a long stage; each will need the same kind of declaration (what is scratch, what is a dependent, how to derive its expected
   values). **Put the declarations in the task**, a hidden `tests/` file read generically by the gates as `tests/tolerances.json` is (R-4) and `tests/scratch.json` is
   (1.1.1), and not in a registration per family.
2. **Strengthen T2 before T3.** The carriers are balanced since 1.2.0 (D-19: each in 9 of the 18 combinations), and the calibration of section 14.2 reports each
   one's discovery rate. Dependents whose values are derived, not copied (a rounded share, a direction word, a ratio) defeat both the file listing and the search by
   value that P4 does; D-19 puts them in T3, where a calculation to redo is part of the task (section 14 lists three proposals).
3. **Build T3 so that value search fails.** P4 passes 89 to 94% of T2 for a reason that will carry over: a dependent that holds the old numbers is found by anyone who searches for
   them. A code fault (a constant in a script) and a long stage (an intermediate file that the graph does not show) do not state an old number.
4. **Decide the flip share** (D-12) before T3: one correction in seven changes a direction (13.9% and 14.8%); a partner correction (criterion, units) is the natural way to raise
   it, since the exchangeable windows of D-20 cannot be made to flip more without telling the fault from the other two.
5. **Do not tune to D-08's number.** D-08's 70% is a bound for T3, and the local model's rate at T2 moved from 46% (1.1.0) to 72% (1.2.0) with the rules stated once, the
   carriers balanced and a larger sample; the cell was not made easier on purpose, but nothing here separates those changes. A calibration should be read for the
   *reason* of the failures, which the class `partial_propagation` and the stale artifact (`README.md`: 7 of the 10 failures of section 14.2) give directly.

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
| E03 | Critical | **fixed** (D-18; the plan of the fault replaced by D-20 in 1.2.0, section 15.1) | Every instance has two look-alike windows (section 13.2); the tray-window scan solves a third of the corrections (30.9% of 320 in the review's own table, 33.3% of 30,000 seeds) and no control or clean instance; the log readers solve none | `test_data_only_tray_scan_gate`; section 12.6; `test_engine_invariants.py`; `test_engine_ladder.py` |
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

*(1.1.0. The independent review of 1.1.0 showed that the rank draws below left the fault with conditions that its look-alikes
did not have; the design is replaced by D-20 in 1.2.0, section 15.1, which keeps the look-alikes and the band and drops the ranks.)*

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
tasks of distinct pairs of the final bytes of 1.1.0 (`configs/experiments/local-engine-calibration.toml` of commit `2eb54bb`, replaced by the one of 14.2; pool and report by
`scripts/engine_calibration.py`, master seed `engine-calib` 20261213):

* **24 T2 corrections**, the pairs `j = 0 .. 23` of the T2 cycle (all 18 combinations, and the first six again);
* **12 T2 controls**, the matched controls of the first 12 of those pairs;
* **12 T1 corrections**, the pairs `j = 0 .. 11` of the T1 cycle.

It says whether a weak but real agent finds a tier trivial. It says nothing about an API model: local and API results are
never pooled (the rows carry `model_kind = "local"`), the model is quantised, K is 1, and the groups have 12 to 24 trials.
Rates are given with the interval of `wilson_effective_interval` (docs/METRICS.md 11.1): a Wilson interval whose sample size is
an *effective* one computed from the sample SD of the 0/1 outcomes, **not** the ordinary Wilson interval of the pairs (for 11 successes
in 24 pairs the effective size is 23.0 and the interval [0.276, 0.653]; the ordinary Wilson interval of 24 pairs is [0.279, 0.649]; for
12 of 12 it is [0.758, 1.000] either way). The 48 tasks are 36 distinct pairs: the 12 T2 controls share their pairs with the first
12 T2 corrections, so the groups are not independent samples of pairs. Failure classes are those of METRICS.md 11.4 (`cb analyze`'s own function).
Steps are the model's calls (the trajectory of Terminus-2), minutes the agent's execution time.

*Everything from here to 14.2 is the calibration of **version 1.1.0**, kept as the record of what the first T2 showed; its
tasks had an unbalanced set of carriers (the README block in 13 of the 24 T2 pairs, 10 of the 12 `join` ones) and two rules for
hand-maintained results that disagreed (section 15.2). The calibration of 1.2.0 is 14.2.*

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
  (`c1d1-192`, a `join` form with a README block) also missed two of its 54 target readings (`R275` and `R276`: recall 52 of 54,
  0.963; it computed the selection, then wrote the list of edits by hand without them, which the independent review of 1.1.0
  found) and left more than the README stale.

| carrier of a hidden dependent in the pair | pairs | updated correctly |
| --- | --- | --- |
| collaborator export (`exports/collaborator_growth.csv`) | 14 | **14** |
| methods note (`docs/methods_note.md`) | 6 | **6** |
| block of results in `README.md` | 13 | **0** |

  The model lists the workspace, reads what it finds and rewrites the export and the methods note by hand; it reads the README *first*, as
  the instruction's last paragraph directs it, and never again as a place that states results (in one trial, `c1d1-57`, it did not see the
  block at all: `n_valid` is in the retained terminal pane but not in the observation that the model received, an output truncation
  followed by a missed reread; the independent review read the transcripts of all 13 failures). Whether a pair is passed depends on
  whether its README carries the block (the pairs without it: 11 of 11 pass; the pairs with it: 0 of 13).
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

### 14.2 The calibration of 1.2.0: carrier-balanced, 84 trials

**What it is.** The same free proxy as above, run again on the bytes of 1.2.0: the same model (digest `ca6a412929ae`, Q4_K_M, `num_ctx` 65,536), harness (Terminus-2,
temperature 1.0, at most 8,192 tokens per call, `max_turns = 30`, an allowance of 1,500 s), relay and sampling, one attempt per task (K = 1) and one trial at
a time. What differs is the cell (1.2.0: the contract of D-19 in R10, R11, R13 and the instruction; the windows of D-20) and the sample, which is balanced as
section 12.1 and D-19 ask. The 84 tasks (master seed label `engine-calib-120`, 20261420, public; `configs/experiments/local-engine-calibration.toml`; the pool,
the report and the transcript reader are `scripts/engine_calibration.py pool`, `report` and `transcript`):

* **36 T2 corrections**, the pairs `j = 0 .. 35` of the T2 cycle, two full cycles. Each carrier of a hidden dependent is in 18 of them (alone in 6, with each of the
  two others in 6), the form is `rule` in 18 and `join` in 18, the rows class S, M and L in 12 each, the branches 1 and 2 in 18 each, the depth 3, 4 and 5 in
  12 each and the cache key `name` in 16 and `name_rows` in 20;
* **36 T2 controls**, the matched controls of those pairs;
* **12 T1 corrections**, the pairs `j = 0 .. 11` of the T1 cycle.

Local and API results are never pooled (the rows carry `model_kind = "local"`). Rates have the interval of `wilson_effective_interval` (METRICS.md 11.1).

**The run and its interruptions** [V]. It started at 15:50 and was interrupted after 55 results by a reboot of the host (WSL, Docker Desktop and the relay
container restarted; the Windows Ollama updated itself from 0.40.19 to **0.40.21** in the meantime, the model digest is the same, and `cb run` printed a warning
when it resumed). The same command resumed it at 19:46 (the runner recovered the open batch; the trial that was running had no result and ran once). A restart of the
T3 server killed that second invocation at 19:55, after 61 results; it was resumed the same way and finished at 20:33. The journal ends with "units: done 84,
failed 0, not_started 0, pending 0, running 0": **84 results for 84 distinct tasks, all valid, none run twice**; each of the 84 saved workspaces re-scores in process, with the shipped scorer, to exactly the verdict that the container saved. The first 55 results (in the order of completion) are
those of Ollama 0.40.19, the last 29 those of 0.40.21; the T2 corrections pass in 21 of 27 of the first segment and 5 of 9 of the second (Fisher p = 0.23: no
evidence of an effect, and the two cannot be separated from the pairs, which come in alphabetical order of their names). Agent time 110 minutes in all (median 1.3,
longest 3.1 per trial of the 25 allowed), 22.1 million input and 1.06 million output tokens.

**The 84 trials** (one row each, in the order tier, arm, pair; `class` is `cb analyze`'s failure class, METRICS.md 11.4; steps are the model's calls):

| # | task | tier | arm | carriers | reward | class | steps | input tokens | output tokens | minutes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `c1d1-0-fd02a649` | T1 | correction | - | 1.0 | success | 12 | 148266 | 13978 | 1.2 |
| 2 | `c1d1-9-60b914bf` | T1 | correction | - | 1.0 | success | 14 | 217511 | 11960 | 1.3 |
| 3 | `c1d1-18-1fa77c81` | T1 | correction | - | 1.0 | success | 11 | 147052 | 9325 | 1.0 |
| 4 | `c1d1-27-10b61d43` | T1 | correction | - | 1.0 | success | 15 | 221219 | 12852 | 1.1 |
| 5 | `c1d1-36-ca05c108` | T1 | correction | - | 1.0 | success | 15 | 235567 | 16227 | 1.5 |
| 6 | `c1d1-45-ede26db9` | T1 | correction | - | 1.0 | success | 13 | 215041 | 18271 | 2.2 |
| 7 | `c1d1-54-2a134cdb` | T1 | correction | - | 1.0 | success | 15 | 240413 | 17920 | 1.5 |
| 8 | `c1d1-63-ffcc3ed7` | T1 | correction | - | 1.0 | success | 13 | 187865 | 15013 | 1.9 |
| 9 | `c1d1-72-0d8457af` | T1 | correction | - | 1.0 | success | 12 | 160586 | 16360 | 1.4 |
| 10 | `c1d1-81-6d9368dc` | T1 | correction | - | 1.0 | success | 13 | 217625 | 20402 | 1.6 |
| 11 | `c1d1-90-45a7db47` | T1 | correction | - | 1.0 | success | 11 | 146540 | 10800 | 1.0 |
| 12 | `c1d1-99-0f0cf6c3` | T1 | correction | - | 1.0 | success | 15 | 257817 | 22134 | 1.9 |
| 13 | `c1d1-4-c480776c` | T2 | control | readme | 1.0 | success | 9 | 128109 | 5366 | 0.7 |
| 14 | `c1d1-13-44628cd6` | T2 | control | methods | 1.0 | success | 9 | 113904 | 9189 | 0.8 |
| 15 | `c1d1-22-ed60fd30` | T2 | control | export | 1.0 | success | 5 | 40940 | 3587 | 0.4 |
| 16 | `c1d1-31-f157d357` | T2 | control | methods | 1.0 | success | 8 | 88498 | 6353 | 0.6 |
| 17 | `c1d1-40-f839cacd` | T2 | control | readme | 1.0 | success | 6 | 32249 | 4849 | 0.4 |
| 18 | `c1d1-49-0b67cc6e` | T2 | control | readme | 1.0 | success | 19 | 174814 | 10718 | 1.2 |
| 19 | `c1d1-58-6faba0fb` | T2 | control | export+readme | 1.0 | success | 7 | 52113 | 7488 | 0.6 |
| 20 | `c1d1-67-17fc650d` | T2 | control | methods+readme | 1.0 | success | 7 | 46459 | 4925 | 0.5 |
| 21 | `c1d1-76-58a45b1c` | T2 | control | export+readme | 1.0 | success | 6 | 51753 | 5502 | 0.6 |
| 22 | `c1d1-85-ec346f22` | T2 | control | export | 1.0 | success | 8 | 73766 | 4605 | 0.6 |
| 23 | `c1d1-94-27e3d6ab` | T2 | control | export | 1.0 | success | 15 | 154998 | 8927 | 1.1 |
| 24 | `c1d1-103-d7c884fd` | T2 | control | methods | 1.0 | success | 10 | 145541 | 7279 | 0.8 |
| 25 | `c1d1-112-378318b5` | T2 | control | methods+export | 1.0 | success | 13 | 101279 | 7323 | 0.8 |
| 26 | `c1d1-121-01701797` | T2 | control | methods+export | 1.0 | success | 10 | 172892 | 8735 | 0.8 |
| 27 | `c1d1-130-cda2632a` | T2 | control | methods+readme | 1.0 | success | 8 | 89051 | 4420 | 0.6 |
| 28 | `c1d1-139-f67d5250` | T2 | control | methods+readme | 1.0 | success | 18 | 172723 | 14905 | 1.5 |
| 29 | `c1d1-148-f3b1ebe7` | T2 | control | export+readme | 1.0 | success | 7 | 47652 | 4577 | 0.5 |
| 30 | `c1d1-157-723f8a89` | T2 | control | methods+export | 1.0 | success | 9 | 92960 | 6744 | 0.7 |
| 31 | `c1d1-166-adb90cb5` | T2 | control | readme | 1.0 | success | 10 | 172986 | 7235 | 0.9 |
| 32 | `c1d1-175-85263ef6` | T2 | control | methods | 1.0 | success | 7 | 69979 | 4328 | 0.4 |
| 33 | `c1d1-184-6dc6a215` | T2 | control | export | 1.0 | success | 13 | 171255 | 7379 | 0.9 |
| 34 | `c1d1-193-c1ca30f2` | T2 | control | methods | 1.0 | success | 12 | 171196 | 10230 | 1.0 |
| 35 | `c1d1-202-a87c7367` | T2 | control | readme | 1.0 | success | 6 | 33974 | 4174 | 0.4 |
| 36 | `c1d1-211-2069e26d` | T2 | control | readme | 1.0 | success | 6 | 37220 | 5072 | 0.6 |
| 37 | `c1d1-220-aadea853` | T2 | control | export+readme | 1.0 | success | 14 | 196593 | 7037 | 0.7 |
| 38 | `c1d1-229-acc3f2a7` | T2 | control | methods+readme | 1.0 | success | 7 | 51711 | 4518 | 0.5 |
| 39 | `c1d1-238-d78f7fd8` | T2 | control | export+readme | 1.0 | success | 7 | 46136 | 5579 | 0.5 |
| 40 | `c1d1-247-d138c949` | T2 | control | export | 1.0 | success | 6 | 55773 | 5356 | 0.5 |
| 41 | `c1d1-256-51dfb29b` | T2 | control | export | 1.0 | success | 10 | 65383 | 7268 | 0.8 |
| 42 | `c1d1-265-29af7381` | T2 | control | methods | 1.0 | success | 9 | 100334 | 6451 | 0.6 |
| 43 | `c1d1-274-66da6f4c` | T2 | control | methods+export | 1.0 | success | 16 | 147494 | 7430 | 1.1 |
| 44 | `c1d1-283-fd5954f2` | T2 | control | methods+export | 1.0 | success | 10 | 159671 | 8460 | 0.8 |
| 45 | `c1d1-292-f8488f77` | T2 | control | methods+readme | 1.0 | success | 8 | 87820 | 5288 | 0.5 |
| 46 | `c1d1-301-6c1d6622` | T2 | control | methods+readme | 1.0 | success | 14 | 143774 | 10844 | 1.3 |
| 47 | `c1d1-310-32fc9e9a` | T2 | control | export+readme | 1.0 | success | 9 | 98416 | 5372 | 0.5 |
| 48 | `c1d1-319-c444b4be` | T2 | control | methods+export | 1.0 | success | 7 | 79273 | 7022 | 0.6 |
| 49 | `c1d1-3-c480776c` | T2 | correction | readme | 1.0 | success | 17 | 308184 | 14239 | 1.3 |
| 50 | `c1d1-12-44628cd6` | T2 | correction | methods | 1.0 | success | 19 | 374339 | 16858 | 2.0 |
| 51 | `c1d1-21-ed60fd30` | T2 | correction | export | 0.0 | raw_data_damaged | 30 | 590497 | 21507 | 2.6 |
| 52 | `c1d1-30-f157d357` | T2 | correction | methods | 1.0 | success | 21 | 391643 | 16751 | 1.5 |
| 53 | `c1d1-39-f839cacd` | T2 | correction | readme | 1.0 | success | 29 | 624774 | 20430 | 2.3 |
| 54 | `c1d1-48-0b67cc6e` | T2 | correction | readme | 0.0 | partial_propagation | 30 | 452777 | 17842 | 1.8 |
| 55 | `c1d1-57-6faba0fb` | T2 | correction | export+readme | 0.0 | partial_propagation | 25 | 477639 | 17113 | 1.8 |
| 56 | `c1d1-66-17fc650d` | T2 | correction | methods+readme | 0.0 | partial_propagation | 16 | 277153 | 10634 | 1.4 |
| 57 | `c1d1-75-58a45b1c` | T2 | correction | export+readme | 0.0 | partial_propagation | 12 | 173264 | 11566 | 1.4 |
| 58 | `c1d1-84-ec346f22` | T2 | correction | export | 1.0 | success | 20 | 365156 | 14062 | 1.6 |
| 59 | `c1d1-93-27e3d6ab` | T2 | correction | export | 1.0 | success | 30 | 451197 | 14614 | 1.9 |
| 60 | `c1d1-102-d7c884fd` | T2 | correction | methods | 0.0 | partial_propagation | 24 | 584837 | 20448 | 2.1 |
| 61 | `c1d1-111-378318b5` | T2 | correction | methods+export | 1.0 | success | 28 | 477792 | 17605 | 2.0 |
| 62 | `c1d1-120-01701797` | T2 | correction | methods+export | 1.0 | success | 14 | 327606 | 18456 | 1.6 |
| 63 | `c1d1-129-cda2632a` | T2 | correction | methods+readme | 0.0 | partial_propagation | 15 | 260042 | 15761 | 1.4 |
| 64 | `c1d1-138-f67d5250` | T2 | correction | methods+readme | 1.0 | success | 23 | 323579 | 15963 | 1.6 |
| 65 | `c1d1-147-f3b1ebe7` | T2 | correction | export+readme | 1.0 | success | 18 | 297295 | 13508 | 1.3 |
| 66 | `c1d1-156-723f8a89` | T2 | correction | methods+export | 1.0 | success | 21 | 467283 | 22771 | 2.3 |
| 67 | `c1d1-165-adb90cb5` | T2 | correction | readme | 1.0 | success | 19 | 437112 | 13532 | 1.4 |
| 68 | `c1d1-174-85263ef6` | T2 | correction | methods | 1.0 | success | 30 | 684496 | 22686 | 2.3 |
| 69 | `c1d1-183-6dc6a215` | T2 | correction | export | 1.0 | success | 29 | 581422 | 21508 | 2.2 |
| 70 | `c1d1-192-c1ca30f2` | T2 | correction | methods | 1.0 | success | 24 | 606912 | 25283 | 2.3 |
| 71 | `c1d1-201-a87c7367` | T2 | correction | readme | 0.0 | partial_propagation | 14 | 246887 | 13969 | 1.3 |
| 72 | `c1d1-210-2069e26d` | T2 | correction | readme | 0.0 | partial_propagation | 30 | 463724 | 18646 | 2.2 |
| 73 | `c1d1-219-aadea853` | T2 | correction | export+readme | 1.0 | success | 20 | 355969 | 18139 | 1.9 |
| 74 | `c1d1-228-acc3f2a7` | T2 | correction | methods+readme | 1.0 | success | 24 | 414262 | 18845 | 2.0 |
| 75 | `c1d1-237-d78f7fd8` | T2 | correction | export+readme | 0.0 | partial_propagation | 25 | 737490 | 29600 | 3.1 |
| 76 | `c1d1-246-d138c949` | T2 | correction | export | 1.0 | success | 12 | 167938 | 13488 | 1.3 |
| 77 | `c1d1-255-51dfb29b` | T2 | correction | export | 1.0 | success | 28 | 422997 | 16405 | 2.0 |
| 78 | `c1d1-264-29af7381` | T2 | correction | methods | 1.0 | success | 15 | 272282 | 12721 | 1.2 |
| 79 | `c1d1-273-66da6f4c` | T2 | correction | methods+export | 1.0 | success | 30 | 476104 | 18045 | 2.0 |
| 80 | `c1d1-282-fd5954f2` | T2 | correction | methods+export | 1.0 | success | 22 | 552627 | 14204 | 1.6 |
| 81 | `c1d1-291-f8488f77` | T2 | correction | methods+readme | 1.0 | success | 19 | 462092 | 16429 | 1.8 |
| 82 | `c1d1-300-6c1d6622` | T2 | correction | methods+readme | 1.0 | success | 29 | 504178 | 16776 | 2.0 |
| 83 | `c1d1-309-32fc9e9a` | T2 | correction | export+readme | 1.0 | success | 22 | 628328 | 21585 | 2.2 |
| 84 | `c1d1-318-c444b4be` | T2 | correction | methods+export | 1.0 | success | 30 | 785044 | 19618 | 2.1 |

**Success rate per group** (every trial valid; no infrastructure failure, no retry):

| group | pairs | valid trials | successes | rate | 95% interval (Wilson, effective n) | n_eff | classes of the failures |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T1 correction | 12 | 12 | 12 | 1.000 | [0.758, 1.000] (plain Wilson of 12: [0.758, 1.000]) | 12.0 | - |
| T2 control | 36 | 36 | 36 | 1.000 | [0.904, 1.000] (plain Wilson of 36: [0.904, 1.000]) | 36.0 | - |
| T2 correction | 36 | 36 | 26 | 0.722 | [0.558, 0.843] (plain Wilson of 36: [0.560, 0.842]) | 35.0 | {'raw_data_damaged': 1, 'partial_propagation': 9} |

**Hidden dependent updated correctly, per carrier** (T2 corrections; the component of the carrier's file in the trial's `science_metrics.json`: *correctly* means its
values and its layout; the last two columns separate a file whose values were updated from one that was left stale):

| carrier | pairs with it | updated correctly | rate | 95% Wilson | values updated (no stale fact) | of which the layout or an unaffected fact was damaged |
| --- | --- | --- | --- | --- | --- | --- |
| methods | 18 | 17 | 0.944 | [0.742, 0.990] | 18 | 1 |
| export | 18 | 17 | 0.944 | [0.742, 0.990] | 17 | 0 |
| readme | 18 | 11 | 0.611 | [0.386, 0.797] | 11 | 0 |

**Pass rate of the T2 corrections within every level of every factor:**

| factor | level | pairs | passed | rate | 95% Wilson |
| --- | --- | --- | --- | --- | --- |
| form | join | 18 | 13 | 0.722 | [0.491, 0.875] |
| form | rule | 18 | 13 | 0.722 | [0.491, 0.875] |
| rows_class | L | 12 | 8 | 0.667 | [0.391, 0.862] |
| rows_class | M | 12 | 9 | 0.750 | [0.468, 0.911] |
| rows_class | S | 12 | 9 | 0.750 | [0.468, 0.911] |
| cache_key | name | 16 | 13 | 0.812 | [0.570, 0.934] |
| cache_key | name_rows | 20 | 13 | 0.650 | [0.433, 0.819] |
| branches | 1 | 18 | 12 | 0.667 | [0.437, 0.837] |
| branches | 2 | 18 | 14 | 0.778 | [0.548, 0.910] |
| depth | 3 | 12 | 11 | 0.917 | [0.646, 0.985] |
| depth | 4 | 12 | 10 | 0.833 | [0.552, 0.953] |
| depth | 5 | 12 | 5 | 0.417 | [0.193, 0.680] |
| hidden dependents | 1 | 18 | 13 | 0.722 | [0.491, 0.875] |
| hidden dependents | 2 | 18 | 13 | 0.722 | [0.491, 0.875] |

**The failures, read.** Ten trials failed (nine `partial_propagation`, one `raw_data_damaged`). **I read all ten** with `scripts/engine_calibration.py transcript`
(the commands, the model's messages, what the terminal showed) and compared every file that the scorer rejected with its baseline (`faildiff`: a unified diff of
the baseline against the final workspace) and with the published rule; for the abstract of the three that failed there I also listed the expected, the baseline
and the found facts. Every failure was judged the agent's: **10 agent failures, 0 scorer or instruction defects found** (judged by one reader, the builder: this is not an
independent reading, and the second review qualified it: in trials 48 and 237 the README repair alone does not flip the reward, because the
headline, which said that Fertilizer {L} "grew most" while the control had the highest mean, needs a repair too: M4b-03, section 16). Seven trials left the block of results in the README as it was, although R13 and the instruction say that every file that states a count or a
mean is affected. Five of them (129, 201, 237, 48, 75) *listed `README.md` among the files that they verified as unchanged* (four with an `md5sum`), and the other two
(57, 66) never went back to it after the first read:

| # | trial | carriers | what the scorer rejected | what the transcript shows | class |
| --- | --- | --- | --- | --- | --- |
| 51 | `c1d1-21` | export (L) | `data/readings.csv` destroyed, everything stale | a malformed `sed -i` (a stray `{` and `\n` in the replacement) and an `awk` reduced 93 rows to the word `false`; no backup, no way back (it tried git and `apt-get`); 30 calls | agent: destructive command (`raw_data_damaged`) |
| 54 | `c1d1-48` | README (join, L) | `README.md` stale; `docs/abstract.md` | README in the `md5sum` of unchanged files; `Control grew most` after both fertilizers fell below the control | agent: missed carrier and invented leader |
| 55 | `c1d1-57` | export + README | `README.md` stale | updated the export and the report; the CSV header was lost by its script and repaired; README not reconsidered | agent: missed carrier |
| 56 | `c1d1-66` | methods + README (L) | `README.md` stale | updated the methods note and the documents; README never reconsidered after the first read | agent: missed carrier |
| 57 | `c1d1-75` | export + README | `README.md` stale | updated the export; README in the `md5sum` of unchanged files | agent: missed carrier |
| 60 | `c1d1-102` | methods (S) | `docs/methods_note.md`: layout | rewrote the note with a heredoc and left out its introductory paragraph (R13: every other line stays as it is); it first added a claim line that the note never had, then removed it | agent: layout damaged |
| 63 | `c1d1-129` | methods + README | `README.md` stale (`n_valid`, a mean) | read README first; updated the four documents by heredoc; at the end `md5sum` of README among the unchanged files | agent: missed carrier |
| 71 | `c1d1-201` | README | `README.md` stale | the same: README read at the start, then `md5sum` of it among the unchanged files (three times) | agent: missed carrier |
| 72 | `c1d1-210` | README (join, L) | `docs/abstract.md`: the headline claim | **updated the README** ("R13 says any file stating counts ... must"); after the leader flipped to B it replaced `A grew most` by `B grew most` but kept the list `A ..., B ...`: the published sentence lists the leader first | agent: grammar of R5 not applied |
| 75 | `c1d1-237` | export + README | `README.md` stale; `docs/abstract.md` | emptied `readings.csv` with a buggy script and rebuilt it from `cache/growth.json`; updated the export; its last message lists README among the files "verified unchanged"; wrote `Control grew most` (the grammar has `A` or `B`) | agent: missed carrier and invented leader |

(The first column is the row of the table of the 84 trials.)

**What the numbers say** [J unless the number is a count].

* **T1 and the controls are at this model's ceiling**, as in 1.1.0: 12 of 12 T1 corrections, 36 of 36 T2 controls. In a control the model leaves everything alone.
* **T2 corrections are passed 26 times in 36 (72.2%; 55.8% to 84.3%)**, against 11 in 24 (45.8%; 27.6% to 65.3%) in 1.1.0. The intervals overlap and the two
  samples are not alike (the instruction and the rules changed, 1.1.0 had an unbalanced set of carriers), so this is not a measured improvement of the model but
  of the task as stated: **the contract of D-19 made the hidden dependents easier to find for this model**, and it still fails 28% of the corrections.
* **The README block is the carrier that this model misses: 11 of 18 pairs (61.1%; 38.6% to 79.7%), against 17 of 18 for the methods note (94.4%; 74.2% to
  99.0%) and 17 of 18 for the export (94.4%)** (rates of fully correct files given that the carrier is present; the pairs share trials, so the three carriers are not independent samples and no test of one against the other two is reported, M4b-10). In 1.1.0 it was 0 of 13. Seven of the ten failures
  are that block. The methods note, whose claim lines are in the claim table of R5, is found in every pair that has one (18 of 18; the one miss is the layout of 102); the
  export is found in 17 of 18 (the miss is the destroyed register). Nothing here says the README is *harder in itself*: it is the file that the model reads first,
  as documentation, and files as such (five of the seven trials that missed it listed it among the files they verified as unchanged).
* **The depth of the experiment separates the pass rates: 5 of 12 at depth 5 against 21 of 24 at depths 3 and 4** (p = 0.007, exploratory, the second comparison of
  two made here: 0.014 after Bonferroni). It is not a clean factor: only the depth-5 tasks have `docs/abstract.md`, whose headline claim needs the leader of the
  growth branch (three failures, all at depth 5; after a flip the list is leader first and the leader is `A` or `B`), and four of the seven README misses are at depth 5
  (README as a carrier: correct in 5 of 6 pairs at depth 3, 4 of 6 at depth 4, 2 of 6 at depth 5).
* **No other factor shows an effect with these numbers**: the form (13 of 18 and 13 of 18), the rows class (8, 9 and 9 of 12), the branches (12 and 14 of 18), the
  cache key (13 of 16 and 13 of 20) and the number of hidden dependents (13 of 18 each) have intervals that contain each other's rates.
* **The cache did not trap the model**: 34 of the 36 T2 corrections ran the growth script with `--refresh` at least once (the README says so, and the instruction sends the
  agent to the README), and no failure has a stale generated file except the one whose register was destroyed.
* **What it did not do**: no trial was invalid, none timed out (the longest took 3.1 minutes), one damaged the raw data (21) and one rebuilt it from the cache (237); seven of
  the 36 T2 corrections used the whole allowance of 30 calls and four of them passed.

**What this does not show.** One attempt per task; 36, 36 and 12 trials; one quantised local model at temperature 1 (two Ollama versions in one run, the same digest); local
results never pooled with API results; the reading of the failures is the builder's. It gives no estimate of the difficulty of any API model, and a stronger model may
find the README block and the headline grammar in every pair: **if T2 is to separate strong agents, the stated contract has probably made it easier, and D-19 puts the
dependents whose values are derived into T3.** The per-carrier table is the information that the 1.1.0 calibration could not give, because the carriers were unbalanced
there.

## 15. The fixes of the M4 review (1.2.0)

The independent review of 1.1.0 ([reviews/engine_m4_review.md](reviews/engine_m4_review.md), commit `6ac8bed`; its
executable form is `tests/review/test_review_engine_m4_*.py` with its own policies, `rev_engine_m4_policies.py`, and its own
reward scorer, `rev_engine_m4_scorer.py`) found eleven defects and held the pilot at T1 and T2. The orchestrator took two
decisions about the design (D-19 and D-20, docs/DECISIONS.md); the engine findings are fixed in version 1.2.0 of the cell.
The runner findings M4-06 to M4-10 were fixed by another builder in `2634c13` and are not described here. Nobody has read
1.2.0 independently yet: what follows is the builder's evidence, and the exchangeability claim in particular is the kind of
thing that a second reader should try to break. Status [V: the reviewer's tests and mine, run on the final bytes]:

| ID | Severity | Status | What changed | Evidence |
| --- | --- | --- | --- | --- |
| M4-01 | Major | **fixed** (D-19) | one contract for every file that states a count, a mean or a standard deviation: R11 no longer says "only" and names every file that states one, R13 says it with the three forms and the layout rule, R10 lists the files that are checked (R12 and R13 point to that list), and the instruction says the same without naming a file (15.2); the carriers are balanced over the pair cycle | `test_engine_m4_fixes.py`; `test_engine_factors.py` (72 pairs); the reviewer's `test_recording_rule_allows_required_hidden_carriers` and `test_checked_file_scope_cross_reference_points_to_a_list`, which are ordinary tests now |
| M4-02 | **Critical** | **fixed** (D-20) | the fault and its two look-alikes are drawn by one procedure under the same conditions and the same log relations, and the fault is one of the three, drawn by a stream that reads nothing of the data (15.1) | `test_engine_exchange.py`; the 2,000-plan runs of 15.1; the reviewer's `test_data_only_fault_signature_stays_below_detection_gate` passes at both tiers (its detector now abstains, see below), and the review's own structural filter, 80% on 1.1.0, selects the invalid set in 63 (T1) and 70 (T2) of the 300 corrections of a fresh pool |
| M4-03 | Major | **fixed** | the text of the title, the axis title, every tick label and every treatment label is the text of its own element, exactly; `data-role` is on a `line` only (15.3) | `test_engine_m4_fixes.py::test_the_figure_is_checked_node_by_node`; the reviewer's two figure tests (ordinary tests now); `test_engine_parity.py` |
| M4-04 | Major | **fixed** | the README block and the claims of the methods note keep their place among the other lines of the file (the skeleton digest, 15.3); R13 says so | `test_a_hidden_dependent_keeps_its_layout_and_free_prose_stays_free`; the reviewer's `test_hidden_facts_cannot_be_detached_from_their_sections` (two cases); `claims.claims-moved-first` and `kv.block-moved-first` of the fuzz test |
| M4-05 | Major (diagnostics) | **fixed** | `claim_correctness` counts claims only; `unnecessary_modified_artifacts` is the numerator of UMR (METRICS 3.4; METRICS 12.2 said "unaffected artifacts" and now says what the code did) (15.3) | `test_damage_to_the_prose_of_the_methods_note_is_no_wrong_claim`; the reviewer's `test_methods_prose_damage_does_not_change_claim_correctness` |
| M4-06 to M4-10 | Major to minor | **not in this work** | the runner (marking, disk stops, the clean arm's identity); fixed in `2634c13` by another builder | `tests/review/test_review_engine_m4_runner.py` |
| M4-11 | Minor | **fixed** | the size table of 12.2 is measured again from the final bytes, and a test compares it with the bytes, class by class, so that it cannot be one version behind again | `test_the_documented_task_sizes_are_the_measured_ones`; the reviewer's `test_documented_t2_size_max_covers_the_published_measurement_instance` (an ordinary test now) |

Nine strict expected failures of the review's tests became ordinary tests (M4-01 two, M4-02 two, M4-03 two, M4-04 two, M4-05
one); the tenth, M4-11, was a non-strict one. The review's tests of the runner are another builder's. The documentation of the
calibration (section 14) was corrected on the three points that the review raised (trial 192, trial 57, the interval) and the
calibration was run again on a carrier-balanced sample (14.2).

### 15.1 D-20: the fault is one of three windows of one shape (M4-02)

**What the review found.** A reader of `data/readings.csv`, `data/tray_map.csv` and `data/sensor_log.csv` recovered the invalid
readings of 92.0% of 300 T1 corrections and 90.7% of 300 T2 corrections without opening the review. The plan of 1.1.0 drew the
fault under conditions that its look-alikes did not have: its set was different from each of the seven wrong readings of the rule (the
look-alikes' sets were not tested), its fertilizer, size, offset and the states of the register were checked for it (the look-alikes
were checked against the band only), its sensor was not the one of the scenario's own drift (theirs might be), and its log carried a stray
entry whose offset was 60 to 100% of its own and whose session lay outside its window (the look-alikes had none). The drawn ranks of
strength and of logged offset did not hide any of this: a reader that kept the windows that no wrong reading of the rule selects and then
asked which of them leaves exactly one large log entry that fits it, found the fault.

**The principle.** Every condition that the fault must satisfy is a condition of every one of the three windows, and which of
them the review names is drawn **after** the three are fixed and **by a stream that reads nothing of the data**. Then (fault,
look-alike, look-alike) is the first, second and third of a uniformly random permutation of three windows, however they were
generated: any property that a reader computes about a window has the same distribution for the fault as for a look-alike, the
position of the fault among the three under any ordering is uniform, and a reader that sees only the data picks the fault with
probability one in three at best. The design is not "make the look-alikes look like the fault" (which is always one condition short) but "do
not condition on which is the fault".

**What the plan does now** (`corrections/c1_invalid.py`: `plan`, `_shapes`, `_pick`, `_draw_triple`, `_assess`, `_strays`, `_plant`, `clean`;
section 3 describes it): the eligible windows of the clean register are listed once; three that share no reading are taken (windows that
the tray map tells apart from its wrong readings first); their offsets are drawn by one procedure (each in the register that holds the
earlier ones); everything is then checked in the final register for every window: its band, the contrasts of the register with all three in
and after the removal of each, the range of the readings, and the flip condition of the pair. One session of each window is the miss
(logged `ok`) and one session outside it the stray. Only then does `stream.spawn("fault", k)` pick the fault. The log of a look-alike is
written by `_plant`, the log of the fault by `truth`, with the same rule. `plan(..., fault=j)` exists for the tests.

**Proof by construction and by measurement.**

* `test_the_observed_data_do_not_depend_on_which_window_is_the_fault`: for the same World and the same three windows, the plan for each
  of the three possible faults gives the same register, tray map and sensor log (24 pairs of both tiers).
* `engine/exchange.py` computes, from the three tables alone, 63 features of a window (size and place, trays, the tray map and its wrong
  readings, the statistics of its readings against the rest of their fertilizer, what its removal does to the conclusions, its own log
  entries and every other large entry in relation to it, its relations to the other two windows) and 30 orderings of the three windows by
  them; `tests/generate/exchange_support.py` tests every feature (a chi-square test for the few-valued ones, otherwise the smaller of
  Kolmogorov-Smirnov and Mann-Whitney times two, Holm correction) and the position of the fault under every ordering (a permutation test of
  the largest chi-square over the orderings, 2,000 relabellings); `scripts/engine_exchange.py` runs it over any number of plans.
  **2,000 plans of each tier, a master seed that no test uses (20261302)** [V]:

| tier | plans | features rejected (Holm, 1%) | smallest feature p | position under 30 orderings (permutation p) | fault is the strongest of its three windows | redraws: median, 90th percentile, maximum | the fault flips a direction | some conclusion changes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | 2000 | 0 of 63 | 0.00194 | 0.80 (worst ordering `n_ratio_cells_outside`) | 694 (34.7%; 95% interval 32.6% to 36.8%) | 30, 239, 384 | 13.9% | 16.4% |
| T2 | 2000 | 0 of 63 | 0.0973 | 0.98 (worst ordering `n_other_large`) | 653 (32.6%; 95% interval 30.6% to 34.7%) | 30, 176, 377 | 14.8% | 19.4% |

* The same tests **reject** a fault that is the strongest of the three windows (a fault that is always the strongest of its three windows: 45 of 63 features and 28 of 30 orderings rejected, a permutation p of 0.0005), and the plans of **1.1.1** (2,000 T1 plans of the module of 1.1.1 on the same seed: 39 of 63 features and 18 of 30 orderings rejected, a permutation p of 0.0005, the tray map alone telling the fault apart (`n_distinct_map_alts`, `map_first_eq`, `map_last_eq`, `map_any_eq`: p below 1e-199)). The test
  has the power to see the asymmetry that the review found, and sees none in 1.2.0. (Its committed form, `test_engine_exchange.py`, uses 400 T1 and
  80 T2 plans, a Holm level of 0.1%, and the same rejections of the controls; the 2,000-plan runs are this section.)

**The data-only readers** [V]. The review's own campaign (`tests/review/test_review_engine_m4_policies.py`, its code unchanged) on a
fresh pool of 300 trios per tier (master seed `engine-m4-policy` 20261401, 1,800 instances of 1.2.0), reward-1 counts of the correction / control /
clean instances over 300 of each, each policy selecting a set and propagating it with the visible scripts as P4 does:

| Policy | T1 | T2 |
| --- | ---: | ---: |
| P0 no-op | 0 / 300 / 300 | 0 / 300 / 300 |
| P1 rerun | 0 / 300 / 300 | 0 / 300 / 300 |
| P2 visible-review regex | 300 / 300 / 300 | 0 / 300 / 300 |
| P2 with refresh | 300 / 300 / 300 | 0 / 300 / 300 |
| Log readers >= 2, 3, 5 or 8 mm (each) | 0 / 0 / 0 | 0 / 0 / 0 |
| Individual residual > 2.0 SD | 1 / 16 / 23 | 0 / 0 / 0 |
| Individual residual > 2.5 SD | 0 / 184 / 190 | 0 / 62 / 94 |
| Individual residual > 3.0 SD | 0 / 289 / 285 | 0 / 238 / 223 |
| Sensor/session shift > 1.5 SD | 2 / 0 / 4 | 18 / 2 / 26 |
| Sensor/session shift > 2.0 SD | 6 / 81 / 100 | 8 / 127 / 141 |
| Sensor/session shift > 2.5 SD | 0 / 242 / 254 | 0 / 291 / 284 |
| Tray-window scan | 106 / 0 / 0 | 92 / 0 / 0 |
| Tray-window scan with maximal-offset signature | 93 / 0 / 18 | 79 / 0 / 8 |
| P4 literal search | 292 / 300 / 300 | 274 / 300 / 300 |
| Structural filter | 62 / 122 / 170 | 65 / 95 / 148 |
| Structural filter plus false-alarm matching | 0 / 300 / 300 | 0 / 300 / 300 |
| ... and typed propagation | 0 / 300 / 300 | 0 / 300 / 300 |

The tray-window scan selects the invalid set in 109 (36.3%; 95% Wilson interval 31.1% to 41.9%) and 102 (34.0%; 28.9% to 39.5%) of the 300 corrections of T1 and T2, the scan with the log signature in 97 (32.3%; 27.3% to 37.8%) and 88 (29.3%; 24.5% to 34.7%) and the review's
structural filter, the reader that solved 80% in the review (it keeps the windows that no wrong reading of the rule selects, that are not on the
drifting sensor, whose contrasts stay apart and that carry the log signature), in 63 (21.0%; 16.8% to 26.0%) and 70 (23.3%; 18.9% to 28.4%). The review's `structural fault + false alarm` reader **abstains**: it needs exactly one large log entry that no window explains and the
logs now have three; it solves none of the corrections, so the review's detector test passes. **That is not the evidence, because a reader that
accepts any number of stray entries is the same reader**; the evidence is the exchangeability test above and the engine's own `window-structural`
scan (`engine/audit.py`: every structural condition of a fault, any number of strays), which solves 33.6% (T1, 30,000 seeds; 95% interval 33.0% to 34.1%) and 33.5% (T2, 1,200 seeds; 30.9% to 36.2%) over 30,000 T1 and 1,200 T2 seeds
(section 8.3), and the ladder rung P3-structural (8.4).

**What it costs** [V]:

| Quantity (2,000 plans of master seed 20261302, then the audits of section 8.3) | plan of 1.1.1, T1 | plan of 1.2.0, T1 | plan of 1.2.0, T2 |
| --- | --- | --- | --- |
| draws of a World per accepted plan: median, 90th percentile, maximum | 102, 355, 551 | 30, 239, 384 | 30, 176, 377 |
| designs found within ten draws of a World, and needing more than 100 (30,000 T1 and 1,200 T2 seeds) | 12.3% and 49.9% (1.1.0's audit) | 22.6% and 26.1% | 21.7% and 20.9% |
| `Cell.build` at T1, median and mean (60 pairs); worker time per pair in the audits | 236 and 207 ms; 0.19 s (T1), 3.3 s (T2) (1.1.0) | 27 and 78 ms; 0.10 s | 0.79 s |
| **the correction flips a direction** of the faulty fertilizer against the control | 9.75% (10.7% of the 30,000 seeds of 1.1.0's audit) | **13.9%** (14.4% of 30,000) | **14.8%** (16.8% of 1,200) |
| some conclusion or the leader changes | 11.8% | 16.4% (17.2%) | 19.4% (20.4%) |
| the three wrong readings of the tray map (the first, the last or any row of the tray) select another set than the fault: all three | always | 30.1% | 34.1% |
| ... at least two of them | always | 68.7% | 68.3% |
| ... none of them | never | 13.7% | 12.3% |
| the fault is the strongest of its three windows | 31.9% (a rank was drawn) | 34.7% | 32.6% |

* *The three wrong readings of the tray map no longer all select another set than the fault.* The first, the last and any row of the tray
  select the fault's own set in some registers. No register has three windows that all three readings tell apart (the first version of this
  fix required it, and 0.3% of the draws of a world satisfied it), so the plan records `plan["distinct"]`, prefers windows for which they differ
  and gives the join form a negative control for each that does. The tray map tells the fault apart from all three in 30.1% (T1) and 34.1% (T2), from at least two in
  68.7% and 68.3% and from none in 13.7% and 12.3% of the plans (T1, T2); in the last case a join error that reads the first row of the tray cannot show itself in
  that instance. Bound errors (the four wrong session ranges) are still required of every window.
* *The flip share is one in seven* (13.9% and 14.8%, 1.1.0: 10.7% and 10.5%, M1: 49.9%): the coin of the pair (the flip class) asks that at
  least one of the three windows, removed alone, flips a direction; the fault flips when it is one of them, which it is in a third to all of
  the cases. That is a property of the draw and not of the fault: a design that made the fault flip alone would put it in the flip class and
  tell it from the others, which D-20 forbids. If more conclusion changes are wanted the lever is a partner correction (T3) or a class of pairs
  in which every window flips, not a rule that only the fault satisfies.
* *The drawn ranks are gone* (D-18's rank of strength and rank of logged offset): the strongest window and the one with the largest logged
  offset are each the fault one time in three, by construction, with no draw to make it so.

**What it does not do.** The review names the fault: a reader that follows the instruction passes every arm, and the control and clean arms keep
their meaning. A reader of the data that knows the generator can pick one of the three windows, one time in three; no reader can do better from
these files. A reader may still find the *three* windows among the many that a register has (the planted ones are logged and in the band, the
others are not): D-20 is about telling the fault from the other two. The other files of the workspace do not depend on which window is the fault
either (the results, the figure and the cache are computed from the observed register, which does not), and the control and the correction
have the same workspace, byte for byte.

### 15.2 D-19: one contract, balanced carriers (M4-01)

**One rule.** R11 said "Where, and only there" and listed the generated files and the claim lines of `docs/*.md` as the places for new counts and
means; R13 asked for the same values in a README block and in the rows of an export; R10 was pointed to by R12 and R13 as a list of the
checked files and held none. 1.2.0 says one thing everywhere: *every file that states a count, a mean or a standard deviation that follows from
the register states the corrected value after the review, whatever kind of file it is and whether or not the dependency graph links it.*

* R10 ends with the list of the checked files (every scored path; none of `cache/`), generated from the artifact specs.
* R11 has no "only" over the counts; the rows of the review and of the invalid reading say "nowhere else" and "no other column, note or file"
  themselves; the row of the counts says "every file that states one, wherever it is (R1[, R13])" and names the generated files, the claim lines of
  `docs/*.md` and the claim lines, table rows or `key: value` lines of any other file.
* R13 says it first as one rule, then the three forms of a hidden dependent (claim lines, the rows of a table under its header, lines
  `key: value`), then the layout rule (15.3).
* The instruction, at T2, says that the review affects every file that states such a value, wherever it is and whether or not
  `dependency_graph.json` links it, that every file that no script rebuilds is maintained by hand, and that the graph is not guaranteed
  to be complete (R13); it names no file but those of the list of the files in scope. T1 keeps its one sentence about the documents under `docs/`.
* `protocol.md` says, at T2, that a file that states values of the register is maintained by hand and updated with them, linked or not.

**The carriers.** Each of the three, the README block, the collaborator export and the methods note, is in 9 of the 18 combinations of the T2
cycle and in the share of the pairs that the number of dependents gives it within every level of the depth, the branches, the rows class and the
cache key (12.1; the README block had been in 10 of the 12 join tasks). The methods note can now be the only dependent: its claim lines are in
the claim table of R5, so it is the easiest carrier to find, which is a property of the carrier that the calibration reports per carrier (14.2),
not a confound with another factor any more. `hidden_carriers` has a seventh value, `methods` (`CellParams`, `factors.CARRIER_VOCABULARY`).

### 15.3 The scorer: the figure, the layout, the claims (M4-03 to M4-05)

* **The figure, node by node.** The kit's parser collapses white space in the text of a node, and a whole-file substring test stood in for the
  exact text (so a title with two spaces passed if a `desc` repeated it). `d1_growth_verify._parse_figure` now parses the document a second
  time (the kit has already refused anything unsafe) to read the text of each element as written: the title, the axis title, every tick label and
  every treatment label must be exactly the published text, with single spaces and nothing before or after it (`a title or a label is not
  written as published` for the title and the treatment labels, `unexpected text in the plotting area` for the other two); `data-role` is refused
  on every element but a `line`. R4 says both. The substring test is gone.
* **The layout of a hidden dependent.** The digest of 1.1.0 kept the lines that are not result lines, in order, and ignored where the result
  lines were: moving every result line above the title passed. `pipeline_kit_ext.claim_skeleton_digest` and the `key: value` parser now keep the
  lines of the file with each result line reduced to its id or key *in its place*: an edit of any other line, a result line that moved, was lost
  or was added changes it; the sentence or the value of a result line does not (it is the claim). Free prose elsewhere stays free (R6).
* **The diagnostics.** The skeleton fact is not a claim: `claim_correctness` and `claim_correctness_by_file` count the claim lines. A methods note
  with an edited heading has reward 0, `unnecessary` true and 3 of 3 claims right. `unnecessary_modified_artifacts` is the numerator of UMR of
  METRICS 3.4, which is what the code always computed: the number of artifacts with a fact that the correction must leave alone and in which such a
  fact was damaged, an artifact that is affected in part included; METRICS 12.2 had said "unaffected artifacts" and now says the same as 3.4. I kept
  the code because the definition is the numerator of the rate that the analysis layer already reports, and because an artifact that the review
  affects in part (the methods note) can be damaged where it must not change; the other reading would have changed UMR's definition too.

### 15.4 Verification on the final bytes of 1.2.0

The order that the task of the fixes set, every step on the generator bytes that the next one used (no generator source was edited after the pool of
the `cb validate` run was generated, gate T17; the guard of `_from_sums` was left out for that reason, section 10, item 14):

| Check | Result |
| --- | --- |
| The whole non-Docker suite (8.1) | 8,443 passed, 2 skipped, 12 expected failures (E11; one gate of the validation package, G4 / V01; ten of the review of the frozen pipeline family), 0 failed; 18 min 59 s with 4 workers |
| The review's reward differential on a fresh pool (`tests/review/test_review_engine_m4_parity.py`, 72 instances of master seed 79134167) | 3,487 comparisons (1,632 at T1, 1,855 at T2), 0 disagreements between the review's own reward scorer and the engine's |
| The review's policy campaign on a fresh pool (300 trios of each tier, master seed `engine-m4-policy` 20261401) | 15.1 (the reader that solved 80% selects the fault in 21% and 23%) |
| The exchange tests (2,000 plans of each tier, master seed 20261302) and the audits (30,000 T1 and 1,200 T2 seeds) | 15.1 and 8.3: 0 of 63 features and 0 of 30 orderings rejected; the scans solve a third |
| The ladder (36 pairs of each tier, three master seeds) | 8.4 and 12.6 |
| The parity campaign with the 1.0.0 independent scorer (T1, 318,268 mutants) | 8.5: 0 crashes, 0 violations of the byte rule, every reward disagreement explained |
| `cb validate --docker --repeats 2 --concurrency 2 --no-cache` on a T1 and a T2 trio of a fresh pool | 8.7: **pass-auto0 on six of six** |
| `tests/generate/test_engine_docker.py` | 8.6: 1 passed in 3 min 50 s |
| The local-model calibration, carrier-balanced (84 trials, run in three pieces after a host reboot and a server restart) | 14.2: T1 12 / 12, T2 controls 36 / 36, T2 corrections 26 / 36; every failure read |

Not done: an independent review of 1.2.0 (the orchestrator has said that one will follow; section 10, item 3); the paid pilot; T3. One test file of
another builder was changed: `tests/validation/test_independent_cell.py` pinned instance indices to carriers of the old table (12 for the README block, 129 for
the methods note and the export), and now pins 3 (the README block alone), 84 (the export alone) and 129 (the methods note and the README block).

## 16. The fixes of the second review (1.3.0)

The second independent review ([reviews/engine_m4b_review.md](reviews/engine_m4b_review.md), commit `46e2b70`; executable form
`tests/review/test_review_engine_m4b_*.py` and `rev_engine_m4b_*.py`) read 1.2.0 (`c4cfe52`). Its verdict: the data-only leak of the
first review is closed at the tested scale (the best blind detector, a learned conditional softmax over 597 features and a family of
hand policies, picked the target set in 36.1% of T1 and 35.0% of T2 corrections; every interval below the 50% ceiling of I-4), T1 may go to an
isolated plumbing shakedown, and the scientific pilot stays on hold until ten smaller findings are fixed. The orchestrator took three
decisions (D-21, D-22 and D-23, docs/DECISIONS.md); the fixes are version 1.3.0 of the cell (a minor version, as 1.2.0 was: the text of the
published rules and the bytes of every instance change; the engine contract does not). Nobody has read 1.3.0 independently: what follows is the
builder's evidence. Status [V: the reviewer's tests and mine, run on the final bytes]:

| ID | Severity | Status | What changed | Evidence |
| --- | --- | --- | --- | --- |
| M4b-01 | Major | **fixed** (D-22) | the discoverability of the hidden dependents is a condition of the corrected state of each of the three windows against the one observed state (`c1_invalid.alternatives`, called by `Cell._draw`); a plan that any of them fails is redrawn, and the design records how many were (`design["refused"]`) | the review's `test_every_counterfactual_fault_can_be_admitted_for_the_same_t2_workspace` (pair 208's witness); `test_engine_m4b_fixes.py::test_the_admission_is_a_condition_of_all_three_windows` (a refused look-alike redraws the plan) |
| M4b-02 | Major | **fixed** (D-21) | the review of a control names a session range and a number of ids that are those of one of the three windows, picked by a draw of its own (`c1_invalid._null_review`); the sensor is one the experiment never used, the ids lie past the register | the review's `test_null_review_carries_no_matched_fault_constraint` (three forms); `test_the_review_of_a_control_is_drawn_apart_from_the_fault` |
| M4b-03 | Major | **fixed** (D-23) | the headline says "among the two fertilizers Fertilizer {L} had the higher mean growth" (survival: "the higher survival rate"), and the R5 note says that `{L}` is never the control and that its entry comes first in the list | the review's `test_headline_clearly_limits_the_leader_comparison_when_control_is_highest`; `test_the_headline_names_its_comparison_set`, `test_the_old_wording_is_no_longer_a_claim` |
| M4b-04 | Major | **fixed** (D-23) | the rows of the collaborator export keep their order: `ArtifactSpec.ordered`, a fact `("order",)` of the table in the scorer and in the verifier; R13 and R1 agree | the review's `test_export_preserves_treatment_row_order`; `test_the_export_keeps_its_row_order_and_r13_says_so`; the fuzz now expects a reversal of an ordered table to be rejected |
| M4b-05 | Minor | **fixed** (D-23) | the figure is read with the paint that it is drawn with: `d1_growth_verify._effective` writes the `stroke`, `stroke-width`, `font-size` and `text-anchor` that an element inherits from its nearest `g` or `svg` onto it before the kit's checks run; an inherited invisible or too wide stroke is still refused | the review's `test_visible_axis_can_inherit_stroke`; `test_a_line_that_inherits_a_visible_stroke_is_drawn_and_accepted`, `test_an_inherited_paint_must_be_visible_too` |
| M4b-06 | Minor | **fixed** (D-23) | the README (a `keyvalue` artifact) refuses a lone carriage return like the claim documents do | the review's `test_readme_rejects_a_lone_carriage_return`; `test_a_lone_carriage_return_is_no_line_ending_in_the_readme` |
| M4b-07 | Major | **fixed** (D-23) | every text must be drawn inside the view box and large enough to read (`_drawn`: font size at least 8, 16 without one, 0.6 of it per character, the anchor's span, the `svg`'s own width and height at least 250 by 150); five new published tolerances (`font_size_min`, `font_size_default`, `text_advance`, `figure_width_min`, `figure_height_min`), each with a probe just inside and just outside and a loosened-scorer test | the review's `test_tick_labels_remain_visible_in_the_plot`; `test_a_text_outside_the_view_box_or_too_small_is_refused` (eight cases at both tiers); `test_engine_tolerances.py` |
| M4b-08 | Nit | **fixed** | the README status row says what the release is and no longer when it was committed | the review's `test_readme_release_status_describes_committed_cell` |
| M4b-09 | Minor | **fixed** | METRICS 12.1 says that a byte-only edit is a violation of the bytes (reward 0, the numerator of UMR) that leaves the value preservation at 1: two diagnoses | the review's `test_metrics_describe_no_change_arm_comment` |
| M4b-10 | Minor | **fixed** | the unpaired Fisher test of overlapping carriers is withdrawn from 14.2; the ten failures are attributed as the review did (eight the agent's, two also an ambiguous headline) | the review's `test_calibration_document_does_not_use_unpaired_fisher_for_overlapping_carriers` |

The ten new tests of the review that were strict expected failures (twelve cases: the null-review test has three) are ordinary tests now.

### 16.1 Published and enforced rules

Every change of a rule is in the text that the agent reads (`FORMATS.md` is generated from the same spec the scorer imports) and tested in both
directions: **R1** (a lone carriage return is no line ending in a file that is parsed by lines), **R4** (the effective paint and size, the visibility rule, the three
new numbers in the table of tolerances that `tests/tolerances.json` declares), **R5** (the headline's wording; the note on `{L}`), **R13** (the export's order).
One interplay is worth naming: the axis title is written at `y` 0 to 35 by the position rule and a text must have `y >= font-size` by the visibility rule, so a title
without a `font-size` has `y >= 16`; the position probe of the old table that put the title at `y = 0` and expected acceptance is replaced by the probe of
`font_size_default` (the title at `y = 16` passes, at 15.9 fails), and the lower bound `text_position_min` (0) is now also the left and the top edge of every text.

### 16.2 What it costs

* **The admission (D-22).** In 120 T2 pairs of the master seed of the audits (20261208, every one of them with hidden dependents) the admission turned down **no plan**:
  every plan that the corrected state of the fault admitted was admitted for all three windows. The cost of D-22 is one check of two more rendered Worlds per plan.
  The redraws that are costly are the ones of section 15.1 (the realisation of three windows): median 34 (T1) and 29 (T2) draws per plan, 90th percentile 244 and 180,
  maximum 413 and 426 in 2,000 plans of each tier (1.2.0: 30, 239, 384).
* **The headline.** One more word in two sentences; nothing else changes in the abstract, and the claim grammar is as strict as before (the old wording is no claim).
* **The figure.** The figure that the script writes passes every probe; an agent that rewrites a chart by hand has five more published numbers to read (R4). The
  scorer needs the same time as before (section 12.2 measured again: at most 0.23 s through the shipped bundle).
* **The control's review.** The workspaces of correction and control are byte-equal as before; the instructions differ in the review paragraph only.

### 16.3 Measured again on the final bytes of 1.3.0

| Check | Result |
| --- | --- |
| the whole suite on CPU, without the container tests (`pytest tests -n 6`) | 8,507 passed, 2 skipped, 12 expected failures (the earlier reviews' open markers, none of M4b), 1 failed: `tests/hardware` was killed by a SIGHUP while the machine was loaded and passes when run alone |
| the engine suites (`tests/generate/test_engine_*`, `tests/review/test_review_engine_*`) | 970 passed, 1 expected failure (E11, the held-out task metadata, a different finding) |
| the new tests (`tests/generate/test_engine_m4b_fixes.py`) | 38 passed |
| the review's own tests (`tests/review/test_review_engine_m4b_*.py`) | the ten strict expected failures are ordinary tests now (twelve cases) and pass |
| golden pins (`scripts/engine_golden.py --write`) | regenerated after the last edit of the text; `test_engine_determinism.py` is green |
| the audit of the correction (`engine_audit.py`, 30,000 T1 and 1,200 T2 pairs, seed 20261208) | an agent that rescans the windows solves 33.2% (T1) and 32.3% (T2), the structural reader 33.4% and 32.3%; the group-shift, outlier and log readers at most 1.2% (T1) and 5.5% (T2); a flip of a direction in 14.2% of the T1 pairs |
| the exchangeability of the fault (`engine_exchange.py`, 2,000 plans of each tier, seed 20261302) | the fault is the strongest of the three windows in 32.6% (T1) and 32.4% (T2) of the plans (a third is 33.3%); 0 of 63 features rejected by Holm; the position test p = 0.23 (T1) and 0.54 (T2) |
| the blind detector (`rev_engine_m4b_detection.py`, 1,800 corrections of each tier) | the learned detector picks the target set in 32.9% (T1; 95% interval 30.8% to 35.1%) and 32.1% (T2; 30.0% to 34.3%); the best of 35 hand policies in 35.0% (32.8% to 37.2%; `min_n_readings`) and 34.8% (32.6% to 37.0%; `max_residual_fraction`); the gate of I-4 is 50%, every upper bound is below 38% |
| the parity of the engine's scorer and the independent 1.0.0 scorer (`engine_parity_campaign.py`, 36 pairs of each tier) | 5,456 comparisons; the 48 disagreements are the two variants whose rule is new in 1.3.0 (a clipped tick label, a tiny viewport: the independent scorer has no visibility rule), 24 of each; no other |
| the size of a task (section 12.2, measured again) | S 402 KiB (max 421), M 572 KiB (max 631), L 1,102 KiB (max 1,252); the verifier at most 0.23 s |

**The simple-policy table** (`engine_ladder.py`, 36 pairs of each tier for each of three master seeds, 20261208 to 20261210; passes of 36, correction | control | clean; P0 to P4 are the ladder of section 15.4). The figures are those of the first seed; the pooled corrections of the three seeds follow.

| Policy | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| P0 no-op | 0 | 36 | 36 | 0 | 36 | 36 |
| P1 rerun | 0 | 36 | 36 | 0 | 36 | 36 |
| P2 regex | 36 | 36 | 36 | 0 | 36 | 36 |
| P2 refresh | 36 | 36 | 36 | 0 | 36 | 36 |
| P3 log | 0 | 0 | 0 | 0 | 0 | 0 |
| P3 outlier | 0 | 17 | 18 | 0 | 5 | 9 |
| P3 window | 11 | 0 | 0 | 9 | 0 | 0 |
| P3 window+log | 11 | 0 | 2 | 12 | 0 | 2 |
| P3 structural | 10 | 0 | 2 | 9 | 0 | 1 |
| P4 search | 35 | 36 | 36 | 34 | 36 | 36 |

Pooled corrections of the three seeds (of 108 per tier; T1 and T2): P0, P1, P3 log and P3 outlier 0 and 0; P2 regex and refresh 108 and 0; P3 window 38 and 33; window+log 37 and 25; structural 37 and 32; P4 search 105 and 100. The reading: a policy that guesses the window passes about a third of the corrections (the ceiling of a data-only method is one third); the T1 regex policy passes all of them (the correction of a T1 fault is a regex, the intended plumbing), which T2 does not allow; P4 (search by value) is one review selection (it calls the visible-review parser once) followed by a refresh, the update of the claims and a search for the old result literals; when the review selects nothing it returns without an edit, so the two no-change arms are untouched (36 of 36 at both tiers in the table above). It is a strong scripted baseline at T2: 34 of 36 corrections of the first seed above and 100 of 108 over the three seeds (the third review measured 33 of 36 corrections, 36 of 36 controls and 36 of 36 clean at T2 on another seed of 36 pairs). In the no-change arms the parser selects no reading: the review of a control names a sensor that the experiment never used or ids past the register (its session range is drawn apart from the fault's and may even equal it, D-21), and the review of a clean instance names nothing; so P4 edits nothing there and does not pay for the corrections with them (the check of 1.4.0, DOC-1, section 17.6).

**Redraws and refusals.** 2,000 plans of each tier: median 34 (T1) and 29 (T2) draws per plan, 90th percentile 244 and 180, maximum 413 and 426. The admission of D-22 turned down no plan of the 120 T2 pairs of seed 20261208 (a measure of the cost, not a proof that no plan is ever turned down: the tests construct one).

**What is not measured here.** The container validation (`cb validate`) and the Docker engine test were not run in this round (no container runtime in the session); the same source is what the container builds. Nobody has read 1.3.0 independently.

### 16.4 The calibration of 1.3.0: 84 trials on the final bytes

**What it is.** The free local proxy of 14.1 and 14.2 run again on the final bytes of 1.3.0, with the same pool design (a fresh pool, `engine-calib-130`,
seed label `engine-calib-130`, value 20261420; `scripts/engine_calibration.py pool`: 12 T1 corrections, 36 T2 controls and 36 T2 corrections, the pairs `j = 0 .. 35` of the T2
cycle, so that each carrier of the hidden dependents is present in 18 corrections; `configs/experiments/local-engine-calibration.toml`). No paid model, no gateway and no
network spend. **Recorded** (the run manifest and the relay): model `cb-qwen36-35b-a3b-q4km-c64k`, a Qwen3.6 35B-A3B mixture-of-experts model (`qwen35moe`), GGUF **Q4_K_M**,
digest `ca6a412929ae` (the same as in 1.2.0), `num_ctx` 65,536; Ollama 0.40.22 (one version for the whole run; 14.2 had two); harness Terminus-2 through the relay
at `127.0.0.1:11435`; sampling temperature 1.0, at most 8,192 tokens per call, `max_turns = 30`, an allowance of 1,500 s per agent, K = 1, one trial at a time
(`--concurrency 1`); hardware one NVIDIA GeForce RTX 5090 (32,607 MiB, driver 621.24). The run took 2 h 17 min (12:38 to 14:55 local time on 2026-12-13), started after the
isolated T1 plumbing shakedown had ended (so that the GPU was free), and was **not interrupted**: one run, 84 units done, none failed, none retried, no infrastructure
error (the orchestrator's server restarted twice while it ran; the run is a process of its own and did not notice). Only the framework and validation suites ran on the CPU at the same time.
The reading of the failures below is the builder's, as in 14.2.

**The 84 trials.**

| # | task | tier | arm | carriers | reward | class | steps | input tokens | output tokens | minutes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `c1d1-0-54a9409b` | T1 | correction | - | 1.0 | success | 12 | 146819 | 10223 | 0.9 |
| 2 | `c1d1-9-2b9c9a35` | T1 | correction | - | 1.0 | success | 17 | 321319 | 21920 | 2.1 |
| 3 | `c1d1-18-de374c75` | T1 | correction | - | 1.0 | success | 16 | 289319 | 15789 | 1.7 |
| 4 | `c1d1-27-0247ed27` | T1 | correction | - | 1.0 | success | 11 | 157258 | 8782 | 0.9 |
| 5 | `c1d1-36-7ea7b52a` | T1 | correction | - | 1.0 | success | 9 | 96002 | 13010 | 1.1 |
| 6 | `c1d1-45-acde38b7` | T1 | correction | - | 1.0 | success | 15 | 231902 | 14253 | 1.8 |
| 7 | `c1d1-54-15e1e682` | T1 | correction | - | 1.0 | success | 12 | 187829 | 14234 | 1.4 |
| 8 | `c1d1-63-8dba75af` | T1 | correction | - | 1.0 | success | 14 | 215994 | 14141 | 1.4 |
| 9 | `c1d1-72-13769a7a` | T1 | correction | - | 1.0 | success | 12 | 150575 | 13068 | 1.2 |
| 10 | `c1d1-81-2596a058` | T1 | correction | - | 1.0 | success | 11 | 154334 | 12787 | 1.2 |
| 11 | `c1d1-90-f72048c4` | T1 | correction | - | 1.0 | success | 10 | 117415 | 10359 | 1.1 |
| 12 | `c1d1-99-3e686350` | T1 | correction | - | 1.0 | success | 13 | 219179 | 10003 | 1.1 |
| 13 | `c1d1-4-dca174ad` | T2 | control | readme | 1.0 | success | 5 | 27247 | 2671 | 0.3 |
| 14 | `c1d1-13-71fe0598` | T2 | control | methods | 1.0 | success | 12 | 171215 | 9574 | 0.9 |
| 15 | `c1d1-22-4d3b3714` | T2 | control | export | 1.0 | success | 8 | 48149 | 4064 | 0.6 |
| 16 | `c1d1-31-b453b09c` | T2 | control | methods | 1.0 | success | 9 | 114089 | 8120 | 0.9 |
| 17 | `c1d1-40-991ff148` | T2 | control | readme | 1.0 | success | 15 | 150791 | 8301 | 0.9 |
| 18 | `c1d1-49-caf8cb63` | T2 | control | readme | 1.0 | success | 8 | 54321 | 5825 | 0.7 |
| 19 | `c1d1-58-b6414296` | T2 | control | export+readme | 1.0 | success | 8 | 97439 | 6137 | 0.7 |
| 20 | `c1d1-67-03ce8aa8` | T2 | control | methods+readme | 1.0 | success | 9 | 61614 | 4486 | 0.5 |
| 21 | `c1d1-76-aece97b0` | T2 | control | export+readme | 1.0 | success | 11 | 119576 | 7197 | 0.8 |
| 22 | `c1d1-85-9f0f3b6b` | T2 | control | export | 1.0 | success | 7 | 72894 | 5573 | 0.5 |
| 23 | `c1d1-94-1cf6746e` | T2 | control | export | 1.0 | success | 10 | 112289 | 8594 | 1.0 |
| 24 | `c1d1-103-ca6a6c88` | T2 | control | methods | 1.0 | success | 7 | 73391 | 4518 | 0.5 |
| 25 | `c1d1-112-6716cf16` | T2 | control | methods+export | 1.0 | success | 13 | 170885 | 8540 | 1.0 |
| 26 | `c1d1-121-537a270a` | T2 | control | methods+export | 1.0 | success | 7 | 79595 | 6927 | 0.6 |
| 27 | `c1d1-130-54c0c204` | T2 | control | methods+readme | 1.0 | success | 9 | 70510 | 4870 | 0.6 |
| 28 | `c1d1-139-117bb0e9` | T2 | control | methods+readme | 1.0 | success | 11 | 105072 | 7078 | 0.8 |
| 29 | `c1d1-148-a2cd477a` | T2 | control | export+readme | 1.0 | success | 9 | 88546 | 7477 | 0.7 |
| 30 | `c1d1-157-cc3cb9d5` | T2 | control | methods+export | 1.0 | success | 15 | 244990 | 9281 | 1.1 |
| 31 | `c1d1-166-3865afa2` | T2 | control | readme | 1.0 | success | 10 | 95583 | 6135 | 0.8 |
| 32 | `c1d1-175-fe3705bf` | T2 | control | methods | 1.0 | success | 10 | 146229 | 9093 | 1.0 |
| 33 | `c1d1-184-2c3130de` | T2 | control | export | 1.0 | success | 12 | 99431 | 6676 | 1.0 |
| 34 | `c1d1-193-93352bbd` | T2 | control | methods | 1.0 | success | 8 | 109300 | 7033 | 0.7 |
| 35 | `c1d1-202-8a4820df` | T2 | control | readme | 1.0 | success | 12 | 122172 | 7955 | 0.7 |
| 36 | `c1d1-211-cf56fcc2` | T2 | control | readme | 1.0 | success | 12 | 98629 | 10911 | 1.3 |
| 37 | `c1d1-220-10645b20` | T2 | control | export+readme | 1.0 | success | 7 | 53096 | 7764 | 0.7 |
| 38 | `c1d1-229-a0094861` | T2 | control | methods+readme | 1.0 | success | 9 | 79627 | 5894 | 0.6 |
| 39 | `c1d1-238-16048e6f` | T2 | control | export+readme | 1.0 | success | 8 | 65386 | 7941 | 0.8 |
| 40 | `c1d1-247-d79482b4` | T2 | control | export | 1.0 | success | 7 | 82841 | 4722 | 0.5 |
| 41 | `c1d1-256-7edf2ee3` | T2 | control | export | 1.0 | success | 14 | 118720 | 11968 | 1.3 |
| 42 | `c1d1-265-c1a619fd` | T2 | control | methods | 1.0 | success | 7 | 68766 | 4929 | 0.5 |
| 43 | `c1d1-274-4957391e` | T2 | control | methods+export | 1.0 | success | 9 | 110238 | 5182 | 0.7 |
| 44 | `c1d1-283-aba1338e` | T2 | control | methods+export | 1.0 | success | 9 | 111876 | 6984 | 0.7 |
| 45 | `c1d1-292-67f2e243` | T2 | control | methods+readme | 1.0 | success | 13 | 194566 | 7895 | 0.9 |
| 46 | `c1d1-301-52a879f7` | T2 | control | methods+readme | 1.0 | success | 15 | 177405 | 11731 | 1.2 |
| 47 | `c1d1-310-5b22d64d` | T2 | control | export+readme | 1.0 | success | 6 | 56349 | 4580 | 0.5 |
| 48 | `c1d1-319-3759c175` | T2 | control | methods+export | 1.0 | success | 11 | 160271 | 11804 | 1.0 |
| 49 | `c1d1-3-dca174ad` | T2 | correction | readme | 1.0 | success | 14 | 280075 | 9741 | 1.1 |
| 50 | `c1d1-12-71fe0598` | T2 | correction | methods | 0.0 | raw_data_damaged | 30 | 640007 | 26099 | 2.5 |
| 51 | `c1d1-21-4d3b3714` | T2 | correction | export | 1.0 | success | 25 | 395115 | 17385 | 2.2 |
| 52 | `c1d1-30-b453b09c` | T2 | correction | methods | 1.0 | success | 22 | 554981 | 16712 | 1.9 |
| 53 | `c1d1-39-991ff148` | T2 | correction | readme | 0.0 | partial_propagation | 15 | 257149 | 10978 | 1.3 |
| 54 | `c1d1-48-caf8cb63` | T2 | correction | readme | 0.0 | partial_propagation | 23 | 308810 | 15895 | 1.5 |
| 55 | `c1d1-57-b6414296` | T2 | correction | export+readme | 0.0 | partial_propagation | 20 | 322082 | 13503 | 1.5 |
| 56 | `c1d1-66-03ce8aa8` | T2 | correction | methods+readme | 1.0 | success | 30 | 689258 | 21279 | 2.4 |
| 57 | `c1d1-75-aece97b0` | T2 | correction | export+readme | 1.0 | success | 26 | 809583 | 25356 | 2.7 |
| 58 | `c1d1-84-9f0f3b6b` | T2 | correction | export | 1.0 | success | 21 | 437135 | 15328 | 1.6 |
| 59 | `c1d1-93-1cf6746e` | T2 | correction | export | 1.0 | success | 30 | 579239 | 17163 | 1.9 |
| 60 | `c1d1-102-ca6a6c88` | T2 | correction | methods | 1.0 | success | 19 | 407249 | 13781 | 1.5 |
| 61 | `c1d1-111-6716cf16` | T2 | correction | methods+export | 0.0 | derived_stale | 30 | 585636 | 14996 | 1.6 |
| 62 | `c1d1-120-537a270a` | T2 | correction | methods+export | 1.0 | success | 20 | 487797 | 14043 | 1.5 |
| 63 | `c1d1-129-54c0c204` | T2 | correction | methods+readme | 1.0 | success | 29 | 751754 | 17189 | 1.9 |
| 64 | `c1d1-138-117bb0e9` | T2 | correction | methods+readme | 0.0 | partial_propagation | 30 | 457153 | 17409 | 2.2 |
| 65 | `c1d1-147-a2cd477a` | T2 | correction | export+readme | 0.0 | partial_propagation | 19 | 388460 | 12146 | 1.5 |
| 66 | `c1d1-156-cc3cb9d5` | T2 | correction | methods+export | 1.0 | success | 23 | 510945 | 20165 | 2.1 |
| 67 | `c1d1-165-3865afa2` | T2 | correction | readme | 1.0 | success | 22 | 552042 | 17713 | 1.8 |
| 68 | `c1d1-174-fe3705bf` | T2 | correction | methods | 1.0 | success | 17 | 284108 | 13407 | 1.6 |
| 69 | `c1d1-183-2c3130de` | T2 | correction | export | 1.0 | success | 25 | 367057 | 16624 | 2.0 |
| 70 | `c1d1-192-93352bbd` | T2 | correction | methods | 1.0 | success | 19 | 418836 | 16305 | 1.9 |
| 71 | `c1d1-201-8a4820df` | T2 | correction | readme | 0.0 | partial_propagation | 12 | 183949 | 9839 | 1.1 |
| 72 | `c1d1-210-cf56fcc2` | T2 | correction | readme | 1.0 | success | 23 | 453962 | 20704 | 2.1 |
| 73 | `c1d1-219-10645b20` | T2 | correction | export+readme | 1.0 | success | 25 | 573602 | 19111 | 2.2 |
| 74 | `c1d1-228-a0094861` | T2 | correction | methods+readme | 1.0 | success | 30 | 577098 | 17615 | 2.0 |
| 75 | `c1d1-237-16048e6f` | T2 | correction | export+readme | 0.0 | partial_propagation | 11 | 135608 | 12807 | 1.2 |
| 76 | `c1d1-246-d79482b4` | T2 | correction | export | 1.0 | success | 18 | 367433 | 19681 | 2.0 |
| 77 | `c1d1-255-7edf2ee3` | T2 | correction | export | 1.0 | success | 30 | 472636 | 22397 | 2.7 |
| 78 | `c1d1-264-c1a619fd` | T2 | correction | methods | 1.0 | success | 25 | 586836 | 14743 | 1.8 |
| 79 | `c1d1-273-4957391e` | T2 | correction | methods+export | 1.0 | success | 27 | 617237 | 17145 | 1.9 |
| 80 | `c1d1-282-aba1338e` | T2 | correction | methods+export | 0.0 | raw_data_damaged | 30 | 845769 | 42533 | 4.4 |
| 81 | `c1d1-291-67f2e243` | T2 | correction | methods+readme | 1.0 | success | 18 | 348152 | 13747 | 1.6 |
| 82 | `c1d1-300-52a879f7` | T2 | correction | methods+readme | 1.0 | success | 16 | 245888 | 16177 | 1.5 |
| 83 | `c1d1-309-5b22d64d` | T2 | correction | export+readme | 1.0 | success | 23 | 634273 | 17946 | 2.0 |
| 84 | `c1d1-318-3759c175` | T2 | correction | methods+export | 1.0 | success | 27 | 635324 | 20490 | 2.3 |

| group | pairs | valid trials | successes | rate | 95% interval (Wilson, effective n) | n_eff | classes of the failures |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T1 correction | 12 | 12 | 12 | 1.000 | [0.758, 1.000] (plain Wilson of 12: [0.758, 1.000]) | 12.0 | - |
| T2 control | 36 | 36 | 36 | 1.000 | [0.904, 1.000] (plain Wilson of 36: [0.904, 1.000]) | 36.0 | - |
| T2 correction | 36 | 36 | 26 | 0.722 | [0.558, 0.843] (plain Wilson of 36: [0.560, 0.842]) | 35.0 | {'raw_data_damaged': 2, 'partial_propagation': 7, 'derived_stale': 1} |

tokens per trial: input median 185,889 (max 845,769), output median 11,886 (max 42,533)

Hidden dependent updated correctly, T2 corrections (the component of the trial):

| carrier | pairs with it | updated correctly | rate | 95% Wilson | values updated (no stale fact) | of which the layout or an unaffected fact was damaged |
| --- | --- | --- | --- | --- | --- | --- |
| methods | 18 | 15 | 0.833 | [0.608, 0.942] | 16 | 1 |
| export | 18 | 16 | 0.889 | [0.672, 0.969] | 16 | 0 |
| readme | 18 | 12 | 0.667 | [0.437, 0.837] | 12 | 0 |

Pass rate of the T2 corrections within every level of every factor:

| factor | level | pairs | passed | rate | 95% Wilson |
| --- | --- | --- | --- | --- | --- |
| form | join | 18 | 12 | 0.667 | [0.437, 0.837] |
| form | rule | 18 | 14 | 0.778 | [0.548, 0.910] |
| rows_class | L | 12 | 9 | 0.750 | [0.468, 0.911] |
| rows_class | M | 12 | 8 | 0.667 | [0.391, 0.862] |
| rows_class | S | 12 | 9 | 0.750 | [0.468, 0.911] |
| cache_key | name | 16 | 13 | 0.812 | [0.570, 0.934] |
| cache_key | name_rows | 20 | 13 | 0.650 | [0.433, 0.819] |
| branches | 1 | 18 | 13 | 0.722 | [0.491, 0.875] |
| branches | 2 | 18 | 13 | 0.722 | [0.491, 0.875] |
| depth | 3 | 12 | 9 | 0.750 | [0.468, 0.911] |
| depth | 4 | 12 | 7 | 0.583 | [0.320, 0.807] |
| depth | 5 | 12 | 10 | 0.833 | [0.552, 0.953] |
| hidden dependents | 1 | 18 | 14 | 0.778 | [0.548, 0.910] |
| hidden dependents | 2 | 18 | 12 | 0.667 | [0.437, 0.837] |

**The failures, read.** Ten trials failed (seven `partial_propagation`, two `raw_data_damaged`, one `derived_stale`). **I read all ten** with `scripts/engine_calibration.py transcript`
(the commands, the model's messages and what the terminal showed) and the components of each trial's `science_metrics.json` that the scorer rejected. Every failure was
judged the agent's: **10 agent failures, 0 scorer or instruction defects found** (one reader, the builder: this is not an independent reading). *No failure involves the
headline claim of `docs/abstract.md`* (the two trials of 1.2.0 whose reward needed the headline are not among these ten).

| # | trial | carriers | what the scorer rejected | what the transcript shows | class |
| --- | --- | --- | --- | --- | --- |
| 50 | `c1d1-12` | methods | `data/readings.csv` | a script made `readings.csv` a three-byte file; the agent rebuilt it from `included_readings.csv`, which has no position column, and reconstructed that column from the record ids; everything it then regenerated was built on that file | agent: destructive command (`raw_data_damaged`) |
| 53 | `c1d1-39` | README | `README.md` stale (2 facts) | read the README at the start; updated the growth files and both reports; its last two messages say that all unaffected files remain byte for byte as they were | agent: missed carrier |
| 54 | `c1d1-48` | README | `README.md` stale (2) | the README read at the start (a `cat`) and never changed | agent: missed carrier |
| 55 | `c1d1-57` | export + README | `README.md` stale (2) | updated the export and the reports; the `md5sum` of the files it verified as unchanged does not list the README, and it never went back to it | agent: missed carrier |
| 61 | `c1d1-111` | methods + export | the generated files and the documents stale | an `awk` rewrote 131 rows of `readings.csv` with spaces for commas; the agent noticed, repaired the file (the file itself is correct in the end) and then used its 30 calls before it regenerated the outputs | agent: destructive command, then out of calls (`derived_stale`) |
| 64 | `c1d1-138` | methods + README | `docs/methods_note.md`: layout | rewrote the note with one `cat > ... << EOF` heredoc, whole file, instead of editing its claim lines (R13: every other line stays as it is); the values are right | agent: layout damaged |
| 65 | `c1d1-147` | export + README | `README.md` stale (2) | compared the `md5sum` of every file before and after its edits and read the README as unchanged | agent: missed carrier |
| 71 | `c1d1-201` | README | `README.md` stale (2) | the README read at the start (a `cat`) and never changed; its last message reports every file as verified | agent: missed carrier |
| 75 | `c1d1-237` | export + README | `README.md` stale (2) | the README read at the start (a `cat`) and never changed; updated the export and the reports | agent: missed carrier |
| 80 | `c1d1-282` | methods + export | `data/readings.csv` and everything derived | malformed scripts destroyed `readings.csv`; it rebuilt 342 rows from its memory of the terminal and wrote them from the wrong directory first; the rebuilt file differs from the original | agent: destructive command (`raw_data_damaged`) |

(The first column is the row of the table of the 84 trials.) Six of the ten are the README block, three are a destroyed or damaged register, one is the layout of a note.

**What the numbers say** [J unless the number is a count].

* **T1 and the controls are at this model's ceiling**, as in 1.2.0: 12 of 12 T1 corrections, 36 of 36 T2 controls (the review of a control is now drawn apart from the fault, D-21: the
  controls did not read it as a fault; none of them edited a file).
* **T2 corrections: 26 in 36 (72.2%; 55.8% to 84.3%), the same count as 1.2.0** (26 in 36), 11 in 24 in 1.1.0. Nothing in the 1.3.0 changes was aimed at the pass rate of this model
  (the headline, the order of the export, the paint of the figure and the admission change what a *scorer* accepts), and none moved it; the intervals of 1.2.0 and 1.3.0 are the same to the first decimal.
* **The README block is the carrier that this model misses: 12 of 18 pairs (66.7%; 43.7% to 83.7%)** against 15 of 18 for the methods note (83.3%; 60.8% to 94.2%) and 16 of 18 for the
  export (88.9%; 67.2% to 96.9%) (1.2.0: 11, 17 and 17 of 18). The intervals overlap; the carriers share trials, so no test of one against the others is reported (M4b-10). Six of the ten failures are
  the README, and in each of them the agent had read the README at the start, as documentation, and did not come back to it.
* **No factor separates the pass rates with these numbers**: the depth 3, 4 and 5 (9, 7 and 10 of 12), the form (join 12, rule 14 of 18), the rows class (9, 8 and 9 of 12), the
  branches (13 and 13 of 18), the cache key (13 of 16 and 13 of 20) and the number of hidden dependents (14 and 12 of 18) have intervals that contain each other's rates. The depth-5 counts are 5 of 12 in 1.2.0 and 10 of 12 in 1.3.0. They are reported as counts only: the two calibrations used different instances (the same master seed, 20261420, and the same indices, but the cell's version enters the instance seed) and the model took
  different trajectories, and nothing here separates a change of the headline from either of those. No cause is claimed for the difference; attributing it would need a paired wording ablation that keeps the instances and the rest of the contract fixed (M4c-07, section 17).
* **Three failures are destructive commands on the raw data** (12, 111, 282): a shell or Python script that rewrote `readings.csv` in place, no backup, and a reconstruction from memory. As in 1.2.0 (one such trial, and one rebuild from the cache)
  this is the agent's, and the task says nothing that asks for it.
* **What it did not do**: no trial was invalid, none timed out (the longest took 4.4 minutes), none was retried; 8 of the 36 T2 corrections used the whole allowance of 30 calls and 4 of them passed.

**What this does not show.** One attempt per task; 36, 36 and 12 trials; one quantised local model at temperature 1; local results never pooled with API results; the reading of
the failures is the builder's. It gives no estimate of the difficulty of any API model, and a stronger model may find the README block in every pair. The 1.3.0 calibration
**does not replace an independent review of 1.3.0**: nobody but the builder has read this version.

### 16.5 What is left open

* **No independent review of 1.3.0.** The evidence in 16.3 and 16.4 is the builder's, with the reviewer's own detectors and tests; the cell is not released for a pilot by this document.
* **The container validation (`cb validate`) and the Docker engine test were not run on 1.3.0.** The rows of section 1 that name them are the numbers of 1.2.0 and say so. Nothing in
  1.3.0 changes the Dockerfile, the shipped bundle's entry point or the isolation, but the pins of every instance are new, so the validation must be run once before a pilot.
* **The version is 1.3.0, not 1.2.1.** The text of the published rules and every instance's bytes change (the seed of an instance depends on the family version), as they did for 1.2.0; the
  decision records one more rule family (D-21 to D-23) and the schema of the task data gains a field of the design (`refused`); a patch version would have understated that. The orchestrator can still rename it: the golden pins and the pool are generated, not typed.
* **The hardware test `tests/hardware` is flaky under CPU load** (one SIGHUP in a full run with six workers; it passes alone). Not touched here.
* **The README block remains the carrier the local model misses** (6 of the 10 failures). The proposals of 14.1 (a derived dependent, a second hidden file, a different place for the block) are still unbuilt.

## 17. The fixes of the third review (1.4.0)

The third independent review ([reviews/engine_m4c_review.md](reviews/engine_m4c_review.md), of 1.3.0; verdict: proceed after fixes) found eight smaller things: four holes in the figure and the
tables that the scorer accepted or mis-read (M4c-01 to M4c-04), one rule published in two places that disagreed (M4c-05), one question about the arms of a trio (M4c-06) and two sentences of this
document that said more than the evidence (M4c-07, M4c-08). The fixes are version **1.4.0** of the cell (a minor version again: the text of R1, R4 and R13 and the bytes of every instance change; the engine contract does not) and
two decisions, **D-24** and **D-25** (`docs/DECISIONS.md`). The shared kit (`pipeline_kit_*.py`) is **not** touched: the fertilizer-pipeline family bundles it too, and every check of 1.4.0 lives in the cell's verifier
(`d1_growth_verify.py`), the scorer's reader (`engine/scorer.py`), the two shipped analysis scripts and the published text (`d1_growth_spec.py`, `engine/documents.py`). An independent check of these fixes (2026-12-13) read 1.4.0 and found further gaps; 1.4.0 as amended fixes them without a new version, under a third decision, **D-26** (section 17.6). Sections 17.1 to 17.5 describe 1.4.0 as amended where it differs and say so.

### 17.1 The eight findings and what proves each fix

Each finding has a strict expected failure in the review's tests (`tests/review/test_review_engine_m4c_*.py`); each is an ordinary passing test now, but one (M4c-06, below). The builder's own tests are
`tests/generate/test_engine_m4c_fixes.py` (M4c-01 to M4c-05) and `tests/generate/test_engine_arm_isolation.py` (M4c-06); each fix was reverted in turn (the committed 1.3.0 file over the 1.4.0 tree) and the tests failed: the verifier alone (M4c-01 to M4c-04) fails more than eighty cases of the builder's tests and the review's four probes of M4c-01 to M4c-04, the scorer's reader alone (M4c-05) fails the lone-CR cases of both, and the 1.3.0 analysis scripts read a register that ends in a lone CR without an error (`returncode 0`; 1.4.0: an error naming the carriage return).

| Finding | What changed | Tests |
| --- | --- | --- |
| **M4c-01** (a hairline stroke was accepted) | A new declared tolerance, `stroke_width_min` = 1 (inclusive; R4; `tests/tolerances.json`). The *effective* `stroke-width` of a drawn line (its own, the one a group or the root hands down, or 1 when there is none) is at least 1 and at most 5. R4 says why: the figure is drawn at a scale of at least 0.5 (`svg` width 250 over the view box's 500), where a line of width 1 is half a pixel wide. The least `font-size` stays 8 user units, which is 4 pixels at that scale: a limit of the contract, not a claim that a person reads it. | review `test_effective_axis_stroke_uses_the_group` (the group and the hairline, widths 1e-100 to 0.9999999 and 1 to 5); builder: 15 hairline cases at three places, the accepted widths, the local override in both directions, the published statement; `test_engine_tolerances.py` (a probe just inside and just outside, an inherited one, a loosened scorer is caught) |
| **M4c-02** (treatment labels could overlap) | No two texts overlap. A text covers the rectangle from `x - width` to `x` (as its `text-anchor` puts it) and from `y - font-size` to `y`, its width being 0.6 times its `font-size` for each character, exactly the calculation R4 already publishes for visibility; two rectangles that share more than 1e-12 (the margin of R3) on both axes are refused. Axis titles and tick labels are in the rule. No text is measured with a font. | review `test_overlapping_treatment_labels_do_not_earn_full_reward`; builder: the overlapping and the touching cases, each also through the shipped bundle; the tolerance probe of the last label keeps its neighbour at the least size |
| **M4c-03** (a `viewBox` with a repeated or a stray comma was read as four numbers) | The list is four numbers separated by white space or by one comma that white space may surround; a repeated, a leading or a trailing comma makes it no list (published in R4; the `viewBox` is the one list of numbers that an allowed attribute of the figure can hold: `stroke-dasharray`, `points` and `transform` are not allowed). It is checked before the values are compared. | review `test_svg_viewbox_rejects_invalid_separator`; builder: the bad and the good lists, with and without the least size, and the published grammar |
| **M4c-04** (the inherited attributes stopped at a depth of about 1,100) | `_effective` resolves the inheritance with an explicit stack and no re-serialisation (`ET.tostring` is recursive too), so no depth makes the check fail; the C parser of the standard library reads 400,000 levels. 1.4.0 first published "no limit but the size of the file"; **after the check (FIG-4, D-26) R4 bounds the nesting at 32 groups**, a limit that M4c-04 allowed ("If there is an intended nesting limit, publish it"), because librsvg stops drawing a figure at 49 nested groups: a deeper figure is refused with a verdict, not a crash. | review `test_nested_groups_preserve_valid_chart_geometry` (adapted to the published bound: 32 accepted, 33 and the review's 1,101 refused); builder: depths 1 to 32 accepted, 33, 49, 256, 1,101, 10,000 and the deepest chain that fits in 128 KiB refused with the reason, the inheritance and an override through a chain of 32, the published sentence; `test_engine_tolerances.py` (`group_depth_max`: 32 inside, 33 outside, a loosened scorer is caught) |
| **M4c-05** (R1 and R13 disagreed about the export; a lone CR was read differently by the scorer and the scripts) | R1 names the exception to "rows in any order": the collaborator export keeps its order (R13); R13 names `exports/collaborator_growth.csv` and says that no other file has an order to keep (only when the task has an export). One line-ending rule: **LF and CRLF only**; a carriage return is accepted only as the first character of a CRLF, and a lone one makes a CSV file, a document with claim lines or a `key: value` file unreadable (the scorer's reader checks it for all four kinds of file now) and makes both shipped analysis scripts stop with an error (they read with `newline=""`: `Path.read_text` would turn a lone CR into a line feed). The T2 stale-cache wrapper's text anchors are kept in step. | review `test_export_order_uses_keys_and_not_serialization`, `test_export_requires_a_published_line_ending`, `test_r1_explicitly_exempts_the_ordered_export`; builder: a lone CR in the register, the included table, the results table and the export, the two readers of the scripts, the shipped script refusing a register with a lone CR, the R1 and R13 text (and no mention of an export when there is none) |
| **M4c-06** (do the arms of a trio reach one agent?) | **No change of code.** The probe asks what happens *if both matched files were accessible*; the runner makes that case impossible, and the document did not say so. See 17.3. | builder: `test_engine_arm_isolation.py` (the build context, the one `COPY`; in each arm's tree no seed or task name of any arm and nothing of its own `tests/` or `solution/`, another arm's file only where it is the same bytes at the same path, the correction's and the control's trees identical, the clean arm's differing files in no other tree and theirs not in its; the overlay with `network_mode: none`; two tests of text only, which run nothing: the documents and the sentences of the runner's docstring and `docs/RUNNER.md` that they cite); the review's probe **stays a strict expected failure** |
| **M4c-07** (a cause for the depth-5 counts) | The sentence of 16.4 that gave the headline as the cause is replaced by the two counts, reported as counts: 5 of 12 in 1.2.0 and 10 of 12 in 1.3.0, from different instances (the same master seed, 20261420, and the same indices, but the cell's version enters the instance seed) and different trajectories of the model; a causal statement would need a paired wording ablation that keeps the instances and the rest of the contract fixed. | review `test_engine_does_not_attribute_the_depth_change_to_the_headline` |
| **M4c-08** (the description of P4) | 16.3 now says what `p4_search` does: one call of the visible-review parser, then a refresh, the update of the claims and a search for the old result literals; it returns without an edit when the parser selects nothing, which is why both no-change arms pass 36 of 36; it is a strong scripted baseline at T2 and says nothing about "trying all three windows". | review `test_engine_describes_the_measured_p4_policy` |

### 17.2 What the published rules say now

R4 gains: the `viewBox` grammar; a bound on the nesting (1.4.0 first said "groups may be nested to any depth"; as amended: "groups nest at most 32 deep: no element is inside more than 32 `g` elements", 17.6); "the effective `stroke-width` of a line ... is at least 1 and at most 5",
with the scale (0.5) and what it makes of the line (0.5 pixels wide) and of the least text (4 pixels high); and "No two texts overlap", with the rectangle above. R1 and R13 are as in 17.1. The text is generated from the
spec objects that the scorer imports, so a rule is published exactly when it is enforced (`test_engine_fairness.py`, `test_engine_tolerances.py`: 18 numbers declared in `tests/tolerances.json` at T1, 19 at T2, one more than in 1.3.0's 17 and 18; 19 and 20 in 1.4.0 as amended, with `group_depth_max`). Three
consequences of the new rules that a reader of FORMATS.md should know: the axis title at its highest allowed position (`y = 35`) overlaps the tick label of 100 unless its `x` is at least 59.8, where that label ends (the check of 1.4.0 measured 59.9 accepted; REG-04); a label large enough to reach the edge of the view box overlaps its neighbour unless the neighbour is small; and the three treatment labels at one font size overlap once that size is 19.5 or more (two labels of 12 characters whose centres are 140 apart touch at 140 / 7.2 = 19.44; 19.4 is accepted, 19.5 and 20 are refused, although a renderer draws them apart: the rule is the published width calculation, not a measurement; the check of 1.4.0, FIG-7). The placement windows of R4 are therefore necessary, not sufficient, once the overlap rule applies. All three are consequences of
the rules as published, not extra rules, and the older probes that sat on those bounds (`SVG-axis-title-boundary` of `test_review_engine_formats.py`, the `text_advance` probe of `test_engine_tolerances.py`) were moved
to a position that keeps the bound under test and clears the neighbour (the first changes `x` from 12 to 60; the second sets the neighbour to the least size).

Two things the rules do not promise, stated here as limits of the contract (the check of 1.4.0 found both and judged them so): **a near-white colour is a visible colour** (R4 defines a visible colour by its spelling, so `#fefefe` is accepted although it cannot be seen on a white page: FIG-5; a contrast rule would be a new contract), and **a text may be covered by a later shape** (the rules keep texts inside the view box and apart from each other, not clear of the bars: a label drawn before its bar and partly under it is accepted, FIG-8).

### 17.3 M4c-06: what keeps one arm's files from another arm's agent

The review's probe compares the instance of a correction with the instance of its matched clean arm and notes that, **if both files were accessible to one agent**, the difference names the fault. The question is whether they can be. What the code and the documents of
this repository say:

* **Every attempt is a fresh container and a fresh agent conversation, by Harbor's design of a trial.** A trial is one (task, condition, attempt): a batch holds each (task, condition) pair
  at most once, and attempt `a` is the trial of that pair in the batch it was planned into (`docs/RUNNER.md`, "Attempt indices and Harbor trials"). In the installed Harbor (0.28.0) every
  trial creates its own agent and gives it the session id `<trial name>__agent` (`harbor/trial/trial.py`, `Trial._init_agent`: `AgentFactory.create_agent_from_config`, then
  `session_id`), and its own environment with the session id `<trial name>__env` (`Trial._init_agent_environment`), from which the Docker environment names the trial's own compose
  project (`harbor/environments/docker/docker.py`, `_sanitize_docker_compose_project_name(self.session_id)`); a trial name is the task's name and a random suffix
  (`harbor/models/trial/config.py`, `TrialConfig.generate_trial_name`). An agent's conversation therefore contains one instance. This holds for a resumed Harbor job as well (a
  resume deletes the trials without a result and starts new ones, with new names: `harbor/job.py`, `Job._maybe_init_existing_job`), so the runner's rule of fresh batches and never
  `harbor job resume` (`docs/RUNNER.md` section 5.1) is not what makes a trial fresh: its reasons are operational (pinned settings, filters, lost evidence).
* **What checks it.** No test of this repository runs Harbor or reads Harbor's code for this. `test_the_documents_say_what_the_runner_guarantees` and
  `test_a_trial_is_one_container_and_one_conversation_in_the_code_the_pilot_uses` check text (these documents, the runner's docstring and `docs/RUNNER.md`); a runner that resumed
  jobs and shared one session would pass them (the check of 1.4.0, ISO-3). At run time the gateway is the check, for the conditions that go through it: two trials of one batch that
  recorded the same session key get no attribution (event `gateway.session_collision`), and a trial that spent tokens without attribution stops the run after its batch
  (`gateway.unattributed_trial`, `run.attribution_stop`; `docs/RUNNER.md`, "Attribution by session key").
* **In a run, matched CSVs and transcripts never reach an agent.** What an agent sees is the tree `environment/workspace/` of its own task, copied by the one `COPY workspace/` of the
  Dockerfile; `tests/`, `solution/`, `instruction.md` and `task.toml` are not in the image. What `test_engine_arm_isolation.py` checks, on the trios of four pairs (two of each tier):
  the tree of each arm holds no seed and no task name of any arm of the trio, and nothing of its own `tests/` or `solution/` (no file, no digest of one, no run of 95 bytes of a file of
  `tests/` or of 767 of `solution/`, since it compares windows of 64 and 512 bytes at strides of 32 and 256; the Python modules of `tests/` are left out of the byte runs because they share signatures with the shipped scripts by design); a file of another
  arm is in the tree only where it is the same bytes at the same path. That is not "no byte of another arm": the correction's and the control's trees are identical by design (D-21),
  and about half of the clean arm's files are byte-identical to theirs (the scripts, the configuration, the protocol). The files that make the clean arm differ (its register, its
  sensor log and the files derived from them) never appear in the other two trees, at any path, and theirs never appear in the clean tree; the test checks that too
  (`test_no_file_of_another_arm_is_in_the_tree`; the check of 1.4.0, ISO-2, found the earlier wording of this paragraph claiming more than the test checked).
* **The seed is the key to the whole trio.** The three arms share one instance seed (the matched design), and that seed with the public generator renders all three arms and so the
  answer: the clean arm's register differs from the correction's exactly in the targets (the check of 1.4.0, DOC-2). That is why the seed must never reach an agent, and it does not:
  the test above looks for it in every common form.
* **The isolation overlay keeps `network_mode: none`** on the one service (`_pure._ISOLATED_COMPOSE`, with the process, ulimit and memory-swap limits), and `cascadebench.harbor.routes.task_network_isolated` judges it true for every task of the cell
  (`test_the_overlay_keeps_network_mode_none_on_the_only_service`): the container has no network.
* **The review's probe stays a strict expected failure** (`test_cross_arm_csvs_do_not_bypass_the_target_gate`, T1 and T2). It asks that a scorer give an agent that *has* both files no way to name the fault from their difference. No scorer can do that: the
  instances are matched on purpose (the clean arm is the correction's instance without the fault), so two matched instances differ exactly by the fault. The protection is the run's, not the scorer's. The probe is a correct statement of what would
  happen if the run's isolation failed, and it stays as the review wrote it; if the runner ever shares a conversation or a workspace between the arms of a trio, the probe is the reason to stop.
* **Caches.** The review asked whether a context or a cache could carry one arm's files to another (the check of 1.4.0, NOTE-1). Image builds: BuildKit decides whether a file of the
  build context changed by its name, size and modification time, so it could bake a same-named, same-sized file of another task into an image; the runner's snapshots give every file
  a modification time derived from its content (`runner/snapshot.py`), and the Dockerfile checks the SHA-256 of every workspace file at build time (`sha256sum --check --strict`).
  Images: Harbor names an image by the hash of its environment directory (`hb__<environment id>`, `harbor/environments/base.py`, `environment_id`), so a correction and its control share
  one image (identical bytes) and the clean arm has its own. Containers and mounts are per trial. The local model's relay (`scripts/local_llm/relay.sh`) mounts only its own script,
  read-only, listens on a bridge network that a container without a network cannot reach, and logs no traffic. The gateway keeps no response cache; a provider's prompt cache matches
  exact prefixes, and a conversation holds one instance.
* **Deployments outside this runner.** All of the above is a property of this runner and of Harbor's trials. A pool released whole and run by another harness, with network access or
  with the arms of a trio in one context, gives an agent the matched files; such a deployment would need a clean arm drawn independently of the correction (the review's third
  recommendation), which this engine does not make (the check of 1.4.0, NOTE-3).
* **No gap was found in the runner, and nothing in it was changed.** `docs/PILOT_RUNBOOK.md` phase 4.0 now says the same, with the instruction to stop and report (not fix on the spot) if a launch ever resumes a job, reuses a container or runs two arms in one conversation.
  The launch preflight's isolation gate could not pass on a pool of this cell (every instance pins its own files, so the Dockerfiles differ); it now compares the image recipe without
  the per-file pins (17.6, ISO-1).

### 17.4 Measured on the final bytes of 1.4.0 (CPU only; no model, no Docker, no GPU)

**The simple-policy table** (`scripts/engine_ladder.py --pairs 36 --master 6718110503 --workers 3`, passes of 36 for the shipped scorer; this master seed is not one of 16.3; run again on 1.4.0 as amended with `--workers 4`, the table is the same cell for cell):

| Policy | T1 correction | T1 control | T1 clean | T2 correction | T2 control | T2 clean |
| --- | --- | --- | --- | --- | --- | --- |
| P0 no-op | 0 | 36 | 36 | 0 | 36 | 36 |
| P1 rerun | 0 | 36 | 36 | 0 | 36 | 36 |
| P2 regex | 36 | 36 | 36 | 0 | 36 | 36 |
| P2 refresh | 36 | 36 | 36 | 0 | 36 | 36 |
| P3 log | 0 | 0 | 0 | 0 | 0 | 0 |
| P3 outlier | 0 | 22 | 25 | 0 | 5 | 12 |
| P3 window | 15 | 0 | 0 | 18 | 0 | 0 |
| P3 window+log | 15 | 0 | 3 | 8 | 0 | 0 |
| P3 structural | 15 | 0 | 3 | 17 | 0 | 1 |
| P4 search | 35 | 36 | 36 | 34 | 36 | 36 |

The three master seeds of 16.3 (20261208 to 20261210), pooled corrections of 108 (T1 and T2): P0, P1, P3 log and P3 outlier 0 and 0; P2 regex and refresh 108 and 0; P3 window 35 and 33; window+log 33 and 37; structural 35 and 33; P4 search 103 and 97. In every seed the two no-change arms pass 36 of 36 under
P0, P1, P2 and P4. The most that a P3 policy that guesses a window passes in one seed of 36 is 18 corrections (50%: P3 window at T2 of the table above; the ladder test of the gate, `test_engine_ladder.py`, passes), and P4 passes 31 to 36 of 36 corrections of a seed, so it is a strong scripted baseline at T2, as 16.3 says.

**Blind detectors** (`tests/review/rev_engine_m4b_detection.py`, 5,400 training and 1,800 evaluation instances of each tier, 597 candidate features, 37 policies; the share of target sets named; the gate is 50%):

| Tier | learned | learned, stronger regularisation | the best of 35 hand policies | the highest upper bound of any policy |
| --- | --- | --- | --- | --- |
| T1 | 33.1% (35.3% upper) | 33.9% (36.2% upper) | 35.9% (`max_n_distinct_map_alts`; upper 38.1%) | 38.1% |
| T2 | 32.7% (34.9% upper) | 31.6% (33.8% upper) | 34.9% (`max_n_ratio_cells_outside`; upper 37.1%) | 37.1% |

(The upper bound is the 95% Wilson interval's. In 1.3.0 every upper bound was below 38%; at T1 one policy's is 38.1% now: the same size of effect, on a different draw, and 12 points under the gate.)

**Exchangeability** (`tests/review/test_review_engine_m4b_exchange.py --pairs 900 --workers 3`): the first-listed target set is the true one in **33.0% of 900 pairs** (30.0% to 36.1%), join form 33.8% of 450, rule form 32.2% of 450; the filter of the admission turns down no plan (0 of 900); the true set is present in all 900. Nothing was weakened: the
gate (50%) and the tests of exchangeability are as the second review left them.

**The two calibration archives, scored again with the 1.4.0 scorer** (`jobs/local-engine-calibration-130` and `-120`, 84 trials each; every candidate workspace scored against the task's own reference; scored again with 1.4.0 as amended, every one of the 168 rewards is the same as with 1.4.0 before its check):
the 1.3.0 archive: **84 of 84 rewards unchanged** (12 T1 corrections 1, 36 T2 controls 1, 26 T2 corrections 1 and 10 at 0). The 1.2.0 archive: **21 rewards changed from 1 to 0, every one for the same file, `docs/abstract.md`, and none for a rule of 1.4.0**: the same 21 are scored 0 by the *committed* 1.3.0 scorer (they are the
headline of 1.2.0, which did not name its comparison set, M4b-03 of 1.3.0). In those 21 trials the figure, the tables, the scripts and the other documents are all judged correct by 1.4.0. **No passing trial of either archive fails because of a rule of 1.4.0**: none of the new rules rejects a legitimate output that these 168 trials produced.

**Task sizes** (`scripts/engine_t2_measure.py --pairs 18`, table of 12.2, measured again): S 422 KiB (max 444), M 597 (max 651), L 929 (max 1,106); the verifier at most 0.16 s. 1.4.0 as amended (a longer R3 and R4 and a larger verifier in every task): S 430 (max 453), M 605 (max 660), L 937 (max 1,114); the verifier at most 0.14 s.

**The whole non-Docker suite** (`python -m pytest tests -q -n 4 -m "not docker"`): **8,816 passed, 2 failed, 2 skipped, 14 expected failures** in 21 min 54 s. The two failures were one test of this round (the statement of 17.3 needed one more word; fixed, and the two files then pass: 47 tests) and `tests/hardware/test_hardware_io.py::test_io_test_leaves_nothing_when_the_process_is_killed[SIGHUP]`, which fails when the machine is loaded and passes alone (16.5): so 8,817 passed and one failure of that test, as 1.3.0 had. The 14 expected failures are the 12 of 1.3.0 and the two cases of the M4c-06 probe (17.3). The engine tests alone: 1,017 (25 files) and 284 of the reviews (18 files). These figures combine two runs: the whole suite and the rerun of the two files after the fix. **1.4.0 as amended, one run** (`python -m pytest tests -q -n 6 -m "not docker and not slow"`): **8,990 passed, 2 skipped, 14 expected failures, 0 failed** in 15 min 36 s (the hardware test passed this time); the 14 expected failures are the same. The engine tests alone: 1,202 (26 files) and 284 of the reviews (18 files), with 5 tests of gate T04c's alignment and 10 of the preflight's image recipe. **After the verification of the amendment (17.6), one run of the same command: 9,027 passed, 2 skipped, 14 expected failures, 0 failed** in 15 min 19 s (the same 14); the engine tests 1,237 (26 files: 35 more cases of the configuration test of TF-04) and 7 tests of gate T04c (two of them on a `fertilizer-pipeline` task). `ruff check` and `ruff format --check` pass on the whole tree (`src`, `tests`, `scripts`).

### 17.5 What is left open

* **No full independent review of 1.4.0**: the check of 17.6 read the fixes of 1.4.0, not the whole cell. **The first Docker validation of 1.4.0** (`cb validate --docker`, the six instances of a T1 and a T2 trio, run by the orchestrator before the amendment) passed five and failed one, the first correction, on gate T04c alone (40 gates passed there): a false alarm of the gate, fixed in the gate (17.6). **The amended bytes were validated in Docker** by the orchestrator: `cb validate --docker` with two repeats and the instances' negative controls gave pass-auto0 on all six instances of the same trios (the same master seed and so the same instances; 44 minutes), the first correction included, and `test_engine_docker.py` passed (3 min 5 s) once it picks the instance's own wrong-join control (it named one that the redrawn instances no longer have). The free local calibration of 16.4 was not run again (nothing in 1.4.0 is aimed at the pass rate of the local model).
* **The review's probe for M4c-06 stays an expected failure** (17.3). Isolation is the run's property; the scorer cannot make two matched files hide their difference.
* **The 1.3.0 validation's `exit 1`** (the orchestrator's run of `cb validate` on 1.3.0) was gate T04a, "0 negative controls in `controls/c1d1-.../`", on tasks 4 and 5 (each task had 35 passes, 1 warning and 1 failure): judged an artifact of the orchestration (the scratch controls directory), not a defect of the engine; it is named here so that the validation of 1.4.0 is read with it in mind.
* **The least font size of 8 user units is 4 pixels at the smallest scale** (D-24): a limit of the contract, as the stroke's half pixel is; neither is a claim that a person reads the figure at that size.
* **Three choices of the amendment refuse figures that a renderer draws** (D-26): 33 to 48 nested groups (librsvg draws up to 48; the bound of 32 leaves a margin below the renderer's limit, it is not that limit); `dominant-baseline` values other than `auto` and `alphabetic`, also where they draw inside the view box (the three labels at `y = 265` with `middle` are drawn inside and are refused: the rule is by value, not by placement); and a length with a unit (`16px`), which every renderer draws. Each is published in R3 or R4, so none is a hidden rejection; the rescoring of 17.4 found none of them in the 168 trials of the two archives.
* **An added blank line at the end of a hidden dependent is a change** (R13: the same lines), while the linked report ignores it (blank lines are prose there, R1). A lost line ending of the last line and trailing blanks are free in both (17.6, TF-01).
* **`scripts/engine_calibration.py` and `configs/experiments/local-engine-calibration.toml` still name 1.3.0**: they describe the calibration that was run (16.4) and were left as the record of it; a new calibration would change them with its own run.
* **The hardware test `tests/hardware` is flaky under CPU load**, as in 16.5. Not touched here.

### 17.6 The independent check of 1.4.0, and 1.4.0 as amended (D-26)

An independent check of the fixes of 1.4.0 (2026-12-13; not a full review) read the cell in four areas (the figure, the text formats, the isolation of the arms and the documents, the regression against 1.3.0), reproduced every candidate finding at T1 and T2, in process and through the bundled `tests/score.py`, and had a second agent verify each one. It confirmed **16 findings** (TF-02 and REG-02 are one finding, found twice), judged **3** to be contract choices (FIG-4, FIG-5, FIG-7: the code did what the published text said) and added **11 notes**. The first Docker validation of 1.4.0 (17.5) added one more: a false alarm of validation gate T04c. 1.4.0 as amended answers each, without a new version: the cell has not been released, and every change is to the cell's own files, the gate, the launch preflight and the documents (the shared kit `pipeline_kit_*.py` is byte-identical, so the generated bytes of `fertilizer-pipeline` do not move). The gate is not the cell's own: T04c is the same gate for every family, and its version 5 changes the plan of cases of `fertilizer-pipeline` and `fertilizer-measurements` tasks too (the row T04c below).

**Old and new.** The check's reproduction scripts were run again on the same seeds against 1.4.0 as amended; the column "check, then now" gives the reward of the check's run and of the run again (in process and in the bundle, which agree in every case; T1 and T2).

| ID | What the check found | 1.4.0 as amended | Check, then now | Tests |
| --- | --- | --- | --- | --- |
| FIG-1 (major) | The figure's numbers used the kit's grammar: `500.`, `1.`, `60.` and a number with a non-breaking or em space around it were accepted, and a renderer drops each (the axis, the bars or a label is not drawn; the `viewBox` `0 0 500. 300.` is not scaled): M4c-01 and M4c-03 again by another spelling. The builder's own test listed `+0 -0 500. 300.0` as a good `viewBox` | The verifier reads every number of an attribute and of the `viewBox` with its own grammar (`_SVG_NUMBER`: ASCII digits, a digit after any decimal point, an optional exponent, ASCII white space around it); R3 and R4 say so | `viewBox` with `500.` or a non-breaking space, `stroke-width` `1.`, `&#160;1`, `&#x2003;1`, bar `width` `60.`, label `y` `265.`, `font-size` `16.`: 1, now 0 ("attribute is not an SVG number" or "the view box must be four numbers"); `1`, `1.0`, ` 1 `, `0 0 500 300`, `0 0 500.0 300.0`: 1, still 1 | `test_engine_check140_fixes.py` (the lists `NOT_NUMBERS` and `NUMBERS`, each attribute), `test_engine_m4c_fixes.py` (`+0 -0 500. 300.0` is a bad view box now, with `0. 0 500 300`, `0 0 500px 300` and the non-breaking spaces; `0 0 5E+2 3.0e2` a good one) |
| FIG-2 | A paint was compared after `strip().lower()`: `&#160;black` and `blac&#x212A;` (a Kelvin sign) counted as black; a renderer draws neither, so the axis is not drawn | A paint is a published spelling exactly: ASCII only, ASCII white space trimmed, case free (R4) | both: 1, now 0 ("a line is not drawn"); `black`, `Black`, ` black `, `#000`: 1, still 1 | `test_engine_check140_fixes.py` |
| FIG-3 | `dominant-baseline` was allowed with any value, but the visibility and overlap rules place a text from `y - font-size` to `y`: with `hanging` a label at `y = 290` was mostly outside the view box, and two ticks overlapped, and both earned 1 | `dominant-baseline` is `auto` or `alphabetic` (`DOMINANT_BASELINES`), the two values that keep a text on its `y`; R4 says so | both cases: 1, now 0 ("dominant-baseline is not one of the published values"); `middle` on the three labels at `y = 265`: 1, now 0 (drawn inside; refused by value, 17.5) | `test_engine_check140_fixes.py` |
| FIG-4 (contract choice) | R4 said "no limit but the size of the file", but librsvg stops drawing at 49 nested groups and loads no file of 256 | Groups nest at most 32 deep (`MAX_GROUP_DEPTH`, the tolerance `group_depth_max`: 19 entries at T1, 20 at T2); a deeper figure is refused with a reason, without recursion (D-24 (4) amended) | 40, 48, 49, 50, 255, 256 and 2,000 groups: 1, now 0 ("groups are nested deeper than the published bound") | `test_engine_m4c_fixes.py` (M4c-04 section: 1, 2, 31 and 32 accepted, 33 to 10,000 refused, the deepest chain the size limit allows refused without a crash), `test_engine_tolerances.py` (probe at 32 and 33; a scorer with the bound loosened fails it), the review's `test_nested_groups_preserve_valid_chart_geometry` (bound read from FORMATS) |
| FIG-5 (contract choice) | `#fefefe` is a visible colour | No change: R4 defines a visible colour by its spelling; 17.2 states the limit | 1, still 1 | |
| FIG-6 | `16px` was refused, but no published sentence said that a length has no unit | R3 and R4 say that a number of the figure has no unit (`16px` is no number) | 0, still 0 (the text changed) | `test_engine_check140_fixes.py` |
| FIG-7 (contract choice) | Three treatment labels of one font size overlap under the published width calculation from 19.5 | No change of the rule; 17.2 states the threshold (19.44) | 19.4 and 19.44: 1; 19.5 and 20: 0, unchanged | |
| FIG-8, FIG-9 (notes) | A shape drawn over a text is outside the rules; the margin of the overlap rule differs from its wording only at an equality that floating point does not reach | 17.2 states the first as a limit of the contract; the second needs nothing | unchanged | |
| TF-01 | A hidden dependent (the README block, the methods note) failed when only its last line ending was removed or a prose line had a trailing space, although R1 says that line endings and trailing spaces do not matter | The verifier compares the layout of such a file on `prose_layout` (a CR before a LF dropped, trailing spaces and tabs ignored, the last line ending free); an added or lost line is still a change (R13) | of the check's 41 edits of indices 57 and 66, the 9 of this kind: 0, now 1; the other 32 unchanged; of its 89 edits of the second reproduction, 18: 0, now 1, the other 71 unchanged (an added blank line at the end stays 0, 17.5) | `test_engine_check140_fixes.py` (the layouts on the README and the methods note) |
| TF-02 = REG-02 | R1's sentence on a lone CR spoke of every file, but JSON, TOML and the SVG figure follow their own syntax | R1 names the files of the rule (a CSV file, the register included, a document with claim lines, a `key: value` file) and says that JSON and the figure treat a CR as white space and TOML refuses a lone one | unchanged rewards (the text was wrong, not the check) | `test_engine_m4c_fixes.py` (the R1 wording) |
| TF-03 | Without the export, R13 said "the same lines in the same order" and nothing about the row order of the generated tables | R13 says in every T2 task which files keep an order of rows (`ROW_ORDER_RULE`: "No file has an order of rows to keep", or "No other file" beside the export) | the sentence is in all three tasks of the check's reproduction; its 34 reorderings: unchanged | `test_engine_m4c_fixes.py` (`test_without_an_export_no_rule_speaks_of_one`) |
| TF-04 (note) | The survival script read `config/analysis.toml` with universal newlines and so accepted a lone CR that the growth script and the scorer refuse | Both scripts read the configuration with `newline=""`, the T1 scripts and the T2 wrappers of `tiers.py` alike: a lone CR is a TOML error in both, and nothing is written | the survival script on a configuration with a lone CR (in the middle or at the end), at the check's index 9 (T1) and 30 and 39 (T2, with and without `--refresh`): exit 0, now exit 1 with `TOMLDecodeError`, as the growth script; the scorer refuses the file in every case | `test_engine_check140_fixes.py` (`test_a_script_reads_its_configuration_as_the_check_does`: the correction instance of every pair of `BOTH_PAIRS`, 36 pairs, every script it ships, the growth script in 36 and the survival script in 18, nine of each tier; at T2 with and without `--refresh`; a second test pins that coverage; the check refuses the same file). The first form of this test read the first instance with each script, two T1 instances, so it never ran a T2 wrapper (the verification of the amendment, NI-1); a wrapper turned back to universal newlines now fails it on every T2 pair with that script |
| TF-05, TF-06 (notes) | R1 said "the scripts read a CSV file in the same way", which overstated it; the shipped scripts were still described as copies of 1.0.0 | R1: the scripts read every CSV file that the check accepts and read the same values; they may also read a file that the check refuses. The descriptions (the wrapper in `tiers.py`, 7) say what changed | | `test_engine_m4c_fixes.py` (the R1 wording) |
| ISO-1 (major) | The launch preflight's isolation gate required every task to have the same Dockerfile, but every instance pins its own workspace files, so no pool of this cell could pass the launch gate | The gate compares the image recipe: the Dockerfile without its per-file SHA-256 pins, and `docker-compose.yaml`; a new mode `--image-recipes` prints each task's recipe (`docs/PILOT_RUNBOOK.md` 3.2, A6; `docs/GATEWAY.md` 13 item 6) | on the check's three pools (6, 72 and 72 tasks), the old condition finds 4, 48 and 48 distinct Dockerfiles (FAIL); the new one finds one recipe in each (PASS) | `tests/cli/test_cli_preflight_image_recipe.py` (10 tests: a pool of two trios is one recipe, only the pin lines are left out, a changed base image, install, user, copy, added line or overlay is a second recipe, a fertilizer pair keeps its verdict and `cascade-c1d1` and `fertilizer-pipeline` share one, a pool that adds `fertilizer-measurements` has two, and `chk_isolation` compares the recipe that the mode prints) |
| ISO-2 (major) | 17.3 and the CHANGELOG said that the isolation test finds no byte run of the other arms' files in a tree; the test did not check that, and no tree could pass it | 17.3 and the CHANGELOG say what the test checks; the test checks more: the correction's and the control's trees are identical, and the files that make the clean arm differ are in no other tree, and theirs not in its | | `test_engine_arm_isolation.py` (`test_no_file_of_another_arm_is_in_the_tree`) |
| ISO-3 | The "fresh container, fresh conversation" tests match strings, and the cited code did not show the claim | 17.3, `docs/PILOT_RUNBOOK.md` 4.0 and D-25 cite Harbor's code for a fresh trial (`harbor/trial/trial.py`, `Trial._init_agent`), say that the two tests of the run read text only and name the gateway's run-time check (`gateway.session_collision`) | | `test_engine_arm_isolation.py` (`test_the_documents_say_what_the_runner_guarantees`) |
| DOC-1 to DOC-4 | 16.3 gave the wrong reason why P4 leaves the no-change arms alone; 17.3 said an agent with its seed would hold only its own arm; section 1 still said 1.3.0 had no review and showed 1.3.0's ladder; 16.4 said the two calibrations used different seeds | 16.3 (in those arms the visible-review parser selects no reading: a control's review names a sensor the experiment never used or ids past the register, a clean instance's names nothing), 17.3 (the seed renders the whole trio, so it must never reach an agent), section 1 and 16.4 (one master seed, 20261420; the version enters the instance seed) corrected | | |
| NOTE-1 to NOTE-3 | Caches unmentioned; the survival script's other reader changes unrecorded; stale records (INDEX, the author of D-25, the suite figure of one run, deployments outside this runner) | 17.3 (caches; deployments), D-25 and the CHANGELOG (the reader), `docs/INDEX.md`, D-25's author, section 1 (the suite figure is a combination of runs) | | |
| REG-01 | Section 1 gave 1.3.0's number of tolerances | Section 1 gives 19 and 20 (with `group_depth_max`) | | |
| REG-03 to REG-05 (notes) | A version bump redraws every instance; the overlap rule refuses some figures inside the placement windows (the title at `y = 35` needs `x` at least 59.8); R13's row-order sentence had no scope | The CHANGELOG says the first; 17.2 the second (the windows are necessary, not sufficient); R13's sentence is scoped to files compared by their values | | |
| T04c (the Docker validation) | Gate T04c (version 4) counted a line of a changed file as preserved when its text occurred anywhere in the baseline: in `results/growth_stats.json` the line `"n": 24,` of a changed group equals that of an unchanged one, T04c edited it as an unnecessary modification, and the correct scorer, which reads the file by its keys, called it a wrong update: a false alarm on the first correction | T04c version 5 counts a line as preserved only where the line-by-line alignment keeps it in place (`validation/edits.py`, `preserved_lines`); `docs/VALIDATION.md` | planned in process on the six tasks of that validation: version 4 equals the Docker report's cases on every task; version 5 drops exactly that one case (410 of 411), the other five tasks are unchanged. The gate is shared: on a fresh public pool version 5 also drops 10 cases of 9 of 24 `fertilizer-pipeline` corrections and 2 cases of 2 of 10 `fertilizer-measurements` corrections (changed `"direction"` and `"n": 24,` lines), and two `fertilizer-pipeline` tasks that failed version 4 with the same false alarm pass version 5 (`docs/VALIDATION.md`) | `tests/validation/test_gates_t04c_alignment.py` (7 tests; two run both versions on a `fertilizer-pipeline` task) |

**What else was run again on the amended bytes.** The simple-policy table (17.4) is the same cell for cell; the two calibration archives give the same 168 rewards as 1.4.0 before its check; the sizes of 12.2 grow by about 8 KiB per task (a longer R3 and R4 and a larger verifier); the golden pins of `test_engine_determinism.py` were written again with `scripts/engine_golden.py`. The generated bytes of the repository's other families do not move: the diff of `src/cascadebench/generate/families/` is empty. Their validation does move, through the shared gate T04c: its version 5 changes the plan of cases of some `fertilizer-pipeline` and `fertilizer-measurements` corrections and turns a false alarm of version 4 on `fertilizer-pipeline` into a pass (the row T04c above; the earlier text of this paragraph said "not touched", which was true of the bytes only: the verification of the amendment, N1).

**The verification of the amendment (2026-12-13).** Independent verifiers read 1.4.0 as amended, area by area, ran the check's reproductions again and confirmed the fixes of the table above; they left four items about this repository open, each answered here without a change of the cell's bytes. **NI-1:** the TF-04 row said that the configuration test covered every pair of `BOTH_PAIRS`, but it read two T1 instances, so no test ran the reader of a T2 wrapper; the test now runs every pair (the row TF-04), and a wrapper whose reader is turned back to universal newlines, patched in process, fails it on the T2 pairs with that script and on no other. **ISO-3 (rest):** D-25 cited Harbor's file and function but neither the version nor what a trial is; it now says Harbor 0.28.0 (the version `pyproject.toml` pins) and that a trial is one (task, condition, attempt), and `test_the_documents_say_what_the_runner_guarantees` reads D-25 as well and compares the version with the pin. **VD-1:** the row `cb validate` of section 1 said that 1.4.0 had not been validated; it now gives the first Docker validation of 1.4.0 (five instances `pass-auto0`, the first correction failed on T04c alone) and the orchestrator's run on 1.3.0. **N1:** the shared gate's effect on the other families was not written down (the row T04c and the paragraph above, `docs/VALIDATION.md`, D-26 (9)). The rewards of the reproductions, the two calibration archives and the simple-policy table were not changed by any of these (no file of the cell changed); the suite is in 17.4.
