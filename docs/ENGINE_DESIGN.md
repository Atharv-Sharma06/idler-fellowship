# CascadeBench engine design: 24 cells x 3 tiers from one engine

Status: **design only**, written 2026-12-08 against the working tree of HEAD `790d6c2` plus other agents'
uncommitted work. Nothing described here is built, and no file other than this one was changed. It is the
contract for the builders and independent reviewers of the next phase; section H lists what only the
project owner can decide. Companion documents: [EXPANSION_PLAN.md](EXPANSION_PLAN.md) (the grid and the
tiers), [PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) (the one family that exists),
[SANDBOX.md](SANDBOX.md), [GENERATION.md](GENERATION.md), [VALIDATION.md](VALIDATION.md),
[METRICS.md](METRICS.md), [reviews/scientific_validity_review.md](reviews/scientific_validity_review.md),
[reviews/pipeline_final_review.md](reviews/pipeline_final_review.md).

**How claims are labelled.** **[V]** verified in this session (I read the code or ran a free command);
**[D]** documented in a repository document, not re-checked; **[J]** my judgement or estimate; **[E]** an
experiment that would settle it (free and cheap). What I ran: `wc`, `ls`, `grep`, `git status`, `nproc`,
`free`, and one generation of 36 pipeline instances into a temporary directory that I deleted. No Docker,
no model, no paid call. When I read it, `reviews/pipeline_final_review.md` still held unfilled placeholders
(`<<T1>>`, `<<MUTATION>>`, `<<RECONCILE>>`) [V], so I used its findings D1, D2 and P1 to P6 as they stood. This
public document names no secret, held-out seed or answer-bearing value; the numbers in worked examples are
labelled illustrative.

Contents: [0 summary](#0-summary) - [1 starting point](#1-starting-point) - [A architecture](#a-architecture) -
[B the 24 cells](#b-the-24-cells) - [C tiers](#c-tiers) - [D controls and metrics](#d-controls-and-metrics) -
[E verification at scale](#e-verification-at-scale) - [F migration and risk](#f-migration-and-risk) -
[G staged plan](#g-staged-plan) - [H decisions needed](#h-decisions-needed)

## 0. Summary

**Recommendation.** Build one standard-library-only **engine** (`generate/engine/`), three **scenario**
plug-ins (D1 growth, D2 assay, D3 germination) and eight **correction** plug-ins (categories 1 to 8), and
register one thin family per cell: 24 families, each a three-line pure module that binds one scenario to one
correction. A cell is a value, not a program. Tiers T1 to T3 are parameters of the same generator, assigned
by a fixed balanced function of the pair index. Ground truth is always recomputed from a **corrected world**
by verifier-side exact code that shares nothing with the shipped scripts or the generator. Independent
verification scales with the number of scenarios and corrections (3 + 8 = 11 independent implementations),
not with the number of cells (24), because an independent scorer is the composition of an independent
scenario reader/renderer and an independent correction transformation over a normalised world. Keep
`fertilizer-pipeline` 1.0.0 and the anchor frozen and unchanged; build C1D1 at T1 in the engine as its
acceptance test (v1.0.0's independent scorers and 183,026-mutant corpus become the regression oracle), then
retire v1.0.0 from the benchmark set, never from the repository.

**Why not 23 more families.** The pipeline family is 3,862 lines of family code and 8,444 lines of tests [V]:
about two fifths generic (the 638-line kit is part of that), two fifths specific to D1 and a fifth to
category 1 [J]. Repeating it 23 times is about 280k lines [J] and 23 separate review stacks; the engine plan
is about 32k lines [J] and about 14 review units.

**Unchanged by this design:** deterministic facts parsed from artifacts, no language-model judge anywhere, byte
identity for every artifact the correction cannot reach, candidate code executed only inside the reviewed sandbox
kit and only in code mode, reward 1 only if every artifact is exact (and the behaviour check passes in code mode),
and a scorer fault is a verifier error, never a score [D].

**Three riskiest assumptions.**
1. *Independence by composition is as strong as whole-cell independence.* It is independent in code and
   author, but every author shares the written World specification (A.1); a misreading of it is common-mode [J].
2. *T2 and T3 will lower the success of capable agents.* The evidence is one free 35B model passing 23 of 24
   T1 trials and a 130-line regex policy passing 36 of 36 instances of v1.0.0 [D]. Only [E] experiments with the
   local model can show headroom, and they are a proxy, not evidence about frontier models.
3. *Every cell can be made bi-consistent* (the shared baseline workspace true under both the correction and the
   control) while anomalies stay "suspicious, never absurd". About a dozen rows of the EXPANSION_PLAN grid as
   written (C2D1, C2D3, C3, C4, C5, C8D3) put the truth in the workspace or make the anomaly absurd; section B
   proposes replacements that keep each cell's idea. An unforeseen cell may still force a pair that does not
   share its workspace, which would change the matched-control design.

**Minimum credible benchmark** (details and claims in G.3): D1 x all 8 categories plus D2 x categories
{1, 2, 5, 7}, each at T1 to T3 = **12 cells**, 18 pairs per cell. It covers all eight categories, all three
verification modes and two domains. It would support descriptive, pair-level claims and tier-level model
differences of about 0.1; it would not support any claim about "24 environments", D3, single-cell rankings or
frontier saturation.

## 1. Starting point

**What exists [V].** The anchor `fertilizer-measurements` 1.2.0 (flat workspace, calibration only) and
`fertilizer-pipeline` 1.0.0 (cell C1D1 at T1, nested workspace, 14 to 21 files), plus the verifier kit
`pipeline_kit_{io,parse,score}.py` (638 lines, stdlib only, copied into every task's `tests/`) and the
sandbox kit `pipeline_sandbox*.py` (2,295 + 383 lines; reviewed independently; no benchmark task uses it yet [D]).

| Component | Lines [V] | Generic engine [J] | D1 scenario [J] | Category 1 [J] |
| --- | --- | --- | --- | --- |
| `fertilizer_pipeline_core.py` | 1,959 | about 35%: factors, workspace and Dockerfile assembly, instruction, FORMATS.md and solution skeletons, negative-control operators, render glue | about 35%: design and SD calibration, files, sentences, protocol, graph, claim table | about 30%: layout with sensor windows, tray-map join, misreading alternatives, review paragraph, rule solution, wrong routes |
| `..._growth.py`, `..._survival.py` | 250 + 95 | | the shipped scripts | |
| `..._verifier.py` | 874 | about 20%: `score()` assembly | about 55%: exact `derive`, figure parser, claim table | about 25%: register flags, identification, config route |
| kit io, parse, score | 83 + 339 + 216 | all | | |
| `fertilizer_pipeline.py` | 46 | all (becomes the cell factory) | | |
| tests `test_pipeline_*`, review tests | 6,321 + 2,123 | the mutation operators, gate checks and fairness tests are mostly generic | | |

The split is my reading of the function index (every `def` and its line range), not a measurement; M1 re-measures.

**What v1.0.0 and its reviews teach the engine** (each becomes a rule below):

| Lesson [D] | Rule in this design |
| --- | --- |
| D1: the sensor log is an exact oracle of the correction arm (600 of 600 pairs); only the control catches a log-reader | I-4: every cell has a *data-only detectability gate*; side signals must not equal the truth |
| D2: a 130-line regex policy passes 36 of 36; depth and branches add almost nothing to do | the *policy ladder* is a per-cell gate (E.5); difficulty comes from tiers, not factors |
| P1 to P6: the scorer enforced rules that FORMATS.md did not publish | I-1: FORMATS.md and the scorer are generated from the same spec objects |
| faults 11 SD out made controls obedience tests; calibration in SD units fixed it | I-4: a z-band gate for every correction type, not only category 1 |
| a control failure came from an unstated recording convention | the engine generates the "what is recorded where" paragraph from `editable` and edit rules |
| the kit is shipped inside every task, so a kit change changes every digest | freeze kit bytes before the first cell releases (G, M1) |
| artifact count, depth and branches are collinear | record all; analyse by factor combination; no effect claims for the three separately |
| five gates refused nested workspaces (PIPELINE_ENVIRONMENT 13.6) | the working tree now has `_flat_files` accepting trees and `tests/validation/test_gates_nested.py` [V, uncommitted, not run by me]; confirm with [E2] |

**Measured today [V]** (36 `pipeline` instances, this workstation): generation 0.51 s in all (14 ms each);
`python3 -I tests/score.py` on a baseline workspace 51 ms per run (5 runs in 0.255 s, interpreter start
included); one task directory 192 KiB, workspace 16 files, register 82 lines (2,894 bytes). Workstation: 24
logical cores; the WSL VM shows 39 GiB of memory [V] (the host has 64 GB; the WSL cap is 40 GiB [D]).

## A. Architecture

### A.1 The world and the corrected world

Everything the agent can see is a deterministic function of a **World**, a plain JSON-like value whose
specification is part of this contract (independent implementers write against this text, not against code):

```
World = {
  "tables":    { <table>: [ {<col>: int | str | bool | decimal-string} ... ] },  # registers, maps, logs, sheets
  "constants": { "<file>#<key path>": int | str | bool | decimal-string },       # config and metadata values scripts read
  "impl":      { "<statistic>": "<variant>" },                                    # which estimator each script implements
  "notes":     { <note>: [ line ... ] }                                           # sources for `inference` corrections
}
```

For an instance the engine holds three worlds and one plan:

| Object | Meaning | Where it lives |
| --- | --- | --- |
| **W*** (truth) | what the laboratory should have: every record valid, labels right, units consistent, metadata and constants right, the right estimator | `tests/reference.json` (hidden) |
| **plan** | the correction: targets, parameters, edit rules, form, partner; plain data | `reference.json`; its *statement* is the instruction's review paragraph |
| **W_obs** | W* with the error injected: `inject(W*, plan)`; what the baseline workspace shows | `reference.json`; rendered into `environment/workspace/` |
| **W_corr** | `apply(W_obs, plan)`; must equal W* on everything the correction touches (round trip, tested for every plan) | recomputed in tests |

```
 seed -> draw -> W* --plan(rng,W*,tier,form)--> plan --inject--> W_obs --render--> environment/workspace (baseline)
                  |                                                     \--> baseline files == script output == verifier baseline facts (3-way test)
                  \--> derive_expected(W*)  [verifier side, exact, no shared code] --> expected facts of EVERY artifact
 candidate workspace --parse--> facts --compare with baseline and expected--> components --> metrics --> reward
```

`render(W_obs)` is the generator-side derivation (the same code path as the shipped scripts at T1). The
expected facts come from `derive_expected(W*)`, run in the verifier with exact fractions, and *never* from the
shipped scripts, the generator or the candidate. This is the existing split of `growth.derive` against
`fertilizer_pipeline_verifier.derive` [V], made into a rule. `reference.json` stores both worlds as data, so the
verifier needs no generator code.

**Worked example, a cell that does not exist yet (C2D2, illustrative arithmetic, not scorer output).** Standards
batch B2 should read 10, 20, 40 ug/mL (W*). The plan says: batch B2 was entered in uM, labelled ug/mL, molecular
weight 400 g/mol, so factor 0.4. W_obs holds 25, 50, 100 in `data/standards.csv` and the baseline
`results/calibration.json` is the fit through two inconsistent standard sets. `derive_expected(W*)` gives the
fit through 10, 20, 40 and the six other standards; the concentrations, fold changes, `figures/calibration.svg`
and the claim lines of `docs/*.md` follow. The edit rule published in FORMATS.md is "replace each value v of
batch B2 by v x 0.4; no other cell changes", exact at the stored precision (the generator rejects plans whose
conversion would need rounding).

### A.2 Module map

All under `src/cascadebench/generate/`; every module below except `families/cells.py` (the pydantic wrapper)
imports only the standard library, `cascadebench.seeds` and the kit, so `cb generate crosscheck` still runs
them under other interpreters [D]. The new packages' `__init__.py` stay empty (the framework's `__init__` is
lazy already [V]). New directories keep the work clear of the framework files that other agents are editing.

| File | Owns |
| --- | --- |
| `engine/model.py` | frozen dataclasses: `Tier`, `Factors`, `ArtifactSpec`, `ClaimSpec`, `EditRule`, `Step`; the World spec |
| `engine/factors.py` | `factors_for_pair(cell, pair)`: tier, depth, form, branches, within-tier factors; the metadata dict |
| `engine/layers.py` | the true dependency graph, the published graph, reachability, depth, `dependency_graph.json` |
| `engine/documents.py` | claim registry, document renderers, the no-claim zone vocabulary, **FORMATS.md generation** from the same objects the scorer uses |
| `engine/workspace.py` | workspace assembly, protocol and README text, Dockerfile with pinned SHA-256 per file, compose overlay, `test.sh` |
| `engine/instruction.py` | instruction blocks, tier blocks, the paragraph-to-rule map used by the fairness test |
| `engine/solution.py` | `solve.sh` skeleton, step renderers, the **generic negative-control operators** (stale file, foreign edit, branch edit, deleted or drifted claim, untagged digit, extra column or file, ...) |
| `engine/reference.py` | writes `reference.json`: both worlds, plan data, tier parameters, behaviour probes |
| `engine/tiers.py` | T2 and T3 mechanisms (section C): `scale_rows`, `stale_cache`, `hidden_dependents`, `inference_note`, `code_fault`, `long_stage` (the composition of two corrections is `corrections/composite.py`) |
| `engine/cell.py` | `Cell`: binds a scenario and a correction; orchestrates draw, plan (with redraws), inject, render, controls; exposes the three pure functions |
| `engine/scorer.py` | the generic `score()`: components, metrics, `science_metrics.json`; copied into `tests/` like the kit |
| `engine/ladder.py` | scripted policies for the ladder gate (test support, not shipped) |
| `scenarios/d{1,2,3}_*.py` and `..._verify.py` | one scenario: data model and generator, scripts, figure, claims, exact `derive_expected`, parsers |
| `corrections/c{1..8}_*.py`, `relative_criterion.py`, `composite.py` | one correction each, with its verifier-side hooks |
| `cells/c{k}d{j}.py` | three lines each (A.5) |
| `families/cells.py` | one pydantic wrapper and a factory that yields the 24 family classes; 24 lines added to `BUILTIN_FAMILIES` |

The kit stays at `families/pipeline_kit_*.py` (tests and tasks import it there) [V]. Two **additive** kit
changes, both before the first release: per-artifact size limits (`read_candidate` reads every path with the
128 KiB default today [V]; T2 registers need about 0.5 MiB) and a small `key: value` parser for hidden
dependents. Each needs a pass of the differential campaign [D].

### A.3 Interfaces

```python
# engine/model.py (excerpt) -- pure stdlib
World = dict[str, Any]

@dataclass(frozen=True)
class Tier:                          # a fixed function of the pair index, never of the seed
    name: Literal["T1", "T2", "T3"]; rows_class: Literal["-", "S", "M", "L"]
    cache_key: Literal["-", "name", "name_rows"]; hidden_dependents: int      # 0 at T1
    partner: Literal["-", "criterion", "units"]; code_fault: Literal["-", "lite", "full"]; long_stage: bool

@dataclass(frozen=True)
class Factors:
    tier: Tier; depth: int; branches: int; form: Literal["ids", "rule", "join", "inference"]

@dataclass(frozen=True)
class ArtifactSpec:
    path: str
    kind: str          # register | csv | json | toml | svg | claims | keyvalue | script | bytes
    layer: Literal["input", "config", "code", "generated", "manual", "static", "cache"]
    producer: str | None = None; max_bytes: int = 128 * 1024
    claims: tuple[str, ...] = (); in_graph: bool = True      # in_graph=False: a hidden dependent

class Scenario(Protocol):
    slug: str
    def draw(self, rng, f: Factors) -> World: ...                  # W*, calibrated in SD units
    def artifacts(self, f: Factors) -> list[ArtifactSpec]: ...
    def edges(self, f: Factors) -> list[tuple[str, str, str]]: ...  # TRUE graph: (src, dst, "generated"|"manual")
    def render(self, w: World, f: Factors) -> dict[str, str]: ...   # generator-side derivation of every artifact
    def scripts(self, f: Factors, fault: str | None) -> dict[str, str]: ...
    def claim_specs(self) -> dict[str, ClaimSpec]: ...
    def conclusions(self, f: Factors) -> list[tuple[str, tuple]]: ...   # facts counted by SCC
    def derive_expected(self, w: World, f: Factors) -> dict[str, dict]: ...  # verifier side, exact, path -> facts
    def parse(self, path: str, content: bytes) -> Parsed: ...                # verifier side, via the kit

class Correction(Protocol):
    slug: str; category: int; mode: Literal["data", "value", "code"]
    def plan(self, rng, truth: World, f: Factors) -> dict | None: ...  # None: the engine redraws (bounded)
    def inject(self, truth: World, plan: dict) -> World: ...
    def apply(self, obs: World, plan: dict) -> World: ...
    def statement(self, plan: dict, f: Factors, *, control: bool) -> str: ...  # the ONLY paragraph that differs per arm
    def edit_rules(self, plan: dict) -> list[str]: ...        # published verbatim in FORMATS.md
    def targets(self, plan: dict) -> frozenset[str]: ...      # ground-truth identification set
    def editable(self, plan: dict) -> frozenset[tuple]: ...   # the only input cells that may change
    def misreadings(self, plan: dict, truth: World) -> list[dict]: ...   # each must select another truth
    def forbidden_literals(self, plan: dict) -> list[str]: ...           # may appear in no baseline file
    def steps(self, plan: dict, f: Factors) -> list[Step]: ...           # the oracle (own code path)
    def wrong_routes(self, plan: dict, f: Factors) -> dict[str, list[Step]]: ...
    def chosen(self, parsed: dict, reference: dict) -> frozenset[str]: ...     # verifier side
    def e2e_view(self, parsed: dict, reference: dict) -> World | None: ...     # candidate's own inputs for E2E
```

### A.4 Who owns what

| Concern | Engine | Scenario | Correction |
| --- | --- | --- | --- |
| Layering and graph | layers L0 input, L1 config and metadata, L2 code, L3 generated, L4 to L6 manual documents; builds both graphs; depth; reachability | which artifacts exist per depth and branch; the edges | which input artifacts it edits (`editable`) |
| Workspace | assembly, protocol and README text, Dockerfile pins, compose, `FORMATS.md` | file contents via `render`; scripts; figure | none (writes nothing into the workspace except through `inject`) |
| Documents | claim registry, renderers, zone words, tagged claim lines | sentence grammars, report text, conclusions | none |
| Dependency graph | the published graph = true graph minus hidden edges | true edges | none |
| Figure | schema machinery (kit `parse_svg` allow-lists) | draw and parse (bars, error bars, calibration scatter and line, interval bars) | none |
| Instruction | blocks, tier blocks, recording paragraph from `editable` and edit rules | domain wording of the task paragraph | the review paragraph (`statement`) |
| Solution and controls | skeleton, step renderers, generic operators | script names and flags | steps and named wrong routes |
| Data model and generator | rejection-sampling loop, bounded redraws | `draw`: tables, SD calibration, contrasts, second branch | `plan` calibration and uniqueness checks |
| Statistics and expected answer | exact-fraction helpers | `derive_expected`, parsers | `chosen`, `e2e_view` |
| Ground-truth recomputation | `reference.json`, 3-way baseline test | the derivation | `apply` and the round-trip test |
| Decoys for the control | the generic z-band gate and the detectability gate | natural batch and site effects, decoy sensors or wells | the control statement (selects nothing) and `forbidden_literals` |
| Second branch | the independence rule (a branch reads no corrected input, except a shared constant at C8) and the byte-identity partition | its data, statistic, figure and report (survival, replicate precision, vigour) | none |
| Discoverability | hidden dependents must contain at least two literals equal to affected baseline values; the graph may omit edges only at T2 and T3 | which records or batches exist to be found | the form (`ids`, `rule`, `join`, `inference`) and the misreading catalogue |
| Verifier kit usage | copies the kit and the generic scorer into `tests/`; per-artifact size limits; the sandbox recipe for code mode | parsers built from kit functions | none |
| Manifests and metadata | `spec.metadata` from the factors (D.3); the framework writes `task.toml`, digests and the manifest [D] | none | the count of targets only |
| Metrics | all of them (D.2) | `conclusions` | `chosen`, `e2e_view`, `editable` |

### A.5 A cell, its family, its version

```python
# cells/c2d1.py -- the whole file
from cascadebench.generate.engine.cell import Cell
from cascadebench.generate.scenarios import d1_growth
from cascadebench.generate.corrections import c2_units
CELL = Cell(slug="c2d1", scenario=d1_growth.SCENARIO, correction=c2_units.CORRECTION, version="1.0.0")
sample_params, render, negative_controls = CELL.sample_params, CELL.render, CELL.negative_controls
```

* **Why one family per cell, not one family with a `cell` parameter.** The family name and version are inside
  every instance seed [V: `derive_seed(master, family, version, index // seed_group)`], so a single family re-rolls
  all cells whenever any cell's bytes change, and cannot name the cell in `<slug>-<index>-<hash>`. Per-cell families
  give per-cell versions, goldens, manifests and review units (`c2d1-37-1a2b3c4d`).
* **Version policy.** `MAJOR` is the engine contract; a cell's `MINOR.PATCH` changes only when *its* bytes change.
  A golden digest table per cell (master seed label, index, tree digest) fails on any refactor that moves a byte,
  so engine changes must be byte-preserving for released cells or bump them. The code hash stays informational [D].
* **Index convention.** `seed_group = 3`: indices `3p` (correction), `3p + 1` (control), `3p + 2` (clean, D.1). A
  run that does not want the clean arm generates indices 0 and 1 only. A pair never straddles public and held-out [D].
* **Factors, a fixed function of the pair `p` [J, extends `factors_for_pair` [V]]:** `tier = (T1, T2, T3)[p % 3]`
  and `j = p // 3` is the within-tier index. Within a tier, `(depth, branches, form)` follow today's 6-cycle and
  18-combination cycle [D], with the form list per tier (T1: ids, rule, join; T2: rule, join; T3: join,
  inference) mapped so every form of a tier is equally frequent over six consecutive within-tier pairs. The
  T2 and T3 factors (`rows_class`, `cache_key`, `hidden_dependents`) are assigned by further fixed cycles whose
  formulas live in `factors.py`; the requirement is that no two recorded factors are aliased and every pairwise
  cross-tab has no empty margin over a **54-pair cycle** (18 per tier), which a test computes (a cache key
  assigned as `j % 2` would be aliased with `branches`, so the test is not a formality). `code_fault`
  and `partner` are fixed by tier and category. Over the 18 pairs of the MCB (6 per tier) only the marginals are
  balanced: effects of individual within-tier factors are not separable at that size (G.3). Everything that is
  not a factor (which records, which values, which wording variant) comes from the seed.

### A.6 Invariants, each with the test that enforces it

| # | Invariant | Test |
| --- | --- | --- |
| I-1 | Everything the scorer enforces is in the instruction or FORMATS.md; both are generated from the spec objects the scorer imports | the pipeline fairness test generalised: parse the generated tables and compare with the scorer's constants; every instruction paragraph maps to a rule id |
| I-2 | **Bi-consistency**: the baseline workspace is true under both arms' truths; the corrected value, the swapped label, the method name and any assertion that the targets are wrong appear *only* in the statement (the target records themselves are of course in the register) | `forbidden_literals(plan)` found in no baseline file; the untouched baseline scores exact against `derive_expected(W_obs)` |
| I-3 | Unique truth: every misreading selects a different truth (generator rejects ties); a plan needing rounding is rejected; composites are order-sensitive | `misreadings` loop; swapped-order check; the independent parse recovers the targets from instruction plus baseline alone |
| I-4 | Suspicious, never absurd: the anomaly lies 2.0 to 6.5 SD from the unaffected distribution of its kind; data-only detectors (log reader, outlier rule, scale detector, duplicate-key finder, label-consistency check) do not solve the correction arm in more than half of the instances | z-band test over 300 plans per correction; detectability simulation over 30,000 seeds [E7] |
| I-5 | Every edit has a published representation; extra files are ignored; `cache/` is never scored | FORMATS rule ids R7 (edits), R11 (what is recorded where), R12 (cache) |
| I-6 | Unaffected artifacts are byte-identical; a branch is independent *relative to the correction* (a shared constant at C8 can reach both) | scorer partition equals graph reachability for every factor combination |
| I-7 | Determinism: no constants seed any content; tier and factors depend on the pair only; pure stdlib | golden digests, `crosscheck` on 3.11, 3.13, 3.14 with two hash seeds [D] |
| I-8 | `task.toml` and public manifests carry only factor vocabularies and counts | the existing answer-bearing-design test, generalised |

### A.7 Abstractions that pay for themselves, and the ones I did not build

| Abstraction | Pays because |
| --- | --- |
| World (tables, constants, impl, notes) | 24 cells, 11 independent implementations and the round-trip test all speak one data shape; every category is a small transformation of it |
| `Scenario` and `Correction` protocols | 3 and 8 plug-ins give 24 cells; a protocol method exists only if the engine or a test calls it for every cell |
| `ArtifactSpec` | one object feeds the graph, the scorer's parsers, FORMATS.md, the Dockerfile pins and the partition test |
| Generic scorer and mutation operators over artifact kinds | the pipeline's 874-line verifier and 1,922-line corpus are mostly kind-driven; each cell would otherwise carry its own |
| The ladder | one set of policies exercises all 24 cells and the transfer check |
| **Not built:** a data-generation DSL, a statistics library, a figure toolkit, a plug-in registry beyond one dict | the three scenarios hand-write their own data model, exact statistics and SVG; abstracting three instances would cost more than it saves |
| **Not moved:** the kit (`pipeline_kit_*.py`) and the sandbox kit | tests, docs and every task import them where they are; their bytes are frozen by design |

## B. The 24 cells

Notation. **R** input data edited (register, sheet, standards); **V** config or metadata value edited; **S** script
code edited; **G** generated files rebuilt (tables, JSON, figure, `metadata.json`); **H** hand-maintained
documents (claim lines); **X** hidden dependents (T2 and up). Modes: *data* = scorer reads artifacts; *value* =
scorer reads artifacts; *code* = artifacts **and** the candidate script run on hidden probes in the sandbox kit.
A *form* says how the target is given: **ids** (named), **rule** (a property of the rows or batch), **join** (a
rule that needs a second sheet), **inference** (T3: derived from a note against a stated tolerance).

**Three corrections to the plan's rows (owner decision H.4).** (a) *Absurd scale.* "Inches labelled mm" (x25.4)
and "packs of 25" make a control contradict its own review at a glance (the anchor's defect, section 1). Use a
factor in [1.8, 3.0]: C2D1 *inches labelled cm* (2.54); C2D3 *counts recorded per half-tray* (2); C2D2 uM labelled
ug/mL at MW 400 (2.5). (b) *Bi-consistency.* C8D3 as written ("the protocol says 10") puts the truth in the
workspace, contradicting the control; the protocol must give no value and the statement carries it. The same holds
for C5 (the protocol names no estimator) and C3 (no randomisation log in the workspace). (c) *Duplicates* are keyed
re-measurements (copies differ by a re-measurement or an operator column), never byte-identical rows; the statement
defines the key; the control's key selects nothing.

### B.1 Category 1, invalid or corrupted measurements (mode data; targets = record ids)
Edit: `valid=false` on exactly the target rows, nothing else. T3 partner: criterion (an outlier rule computed after the exclusion).

| Cell | Told, and what is wrong in the world | Must change | Control decoy | Ambiguity risk and how it is removed |
| --- | --- | --- | --- | --- |
| C1D1 (exists) | sensor S2 out of calibration in sessions 2 to 5; offsets of 2.5 to 5 SD on 3 to 8 readings of one treatment | R flags; G included, table, stats, figure, `metadata.review_id`; H report, summary, abstract; survival branch unchanged | rule names an unused sensor (or ids past the register); decoy sensor drifting 1 to 2 mm; **new**: one window session logged `ok` and one outside session logged high, so the log is no oracle (D1 finding) | inclusive bounds and the tray-map join are published; 11 misreadings each select another set (600 of 600 pairs [D]) |
| C1D2 | plate-reader lamp faulted for wells in columns 11 and 12 during run 3 (rule; join through `plate_map.csv`, which re-plates between runs); offsets of 2.5 to 5 SD of the well's replicate group, standards hit in about half the pairs | R; G blank-corrected, calibration (if a standard is hit), concentrations, fold change, `calibration.svg`; H assay report, summary, abstract; precision branch (a separate QC plate) unchanged | rule names a run or columns that do not exist; a legitimately high well elsewhere | "columns 11 and 12", "run 3" and the per-run map rows are stated inclusive; misreadings (column 11 only, 10 to 12, adjacent run, ignoring re-plating) must differ |
| C1D3 | trays on bench 2 contaminated by mould, counts invalid (rule; join through `bench_map.csv`, trays move on stated days) | R; G proportions, Wilson table, stats, figure, metadata; H; vigour branch unchanged | rule names a bench that does not exist; a low-count tray on another bench | "bench on the count day", inclusive from and to days; misreadings: bench at sowing, exclusive days, never-moved trays |

### B.2 Category 2, units and conversions (mode value; targets = the re-expressed batches)
Edit: replace each recorded value v of the target batch by v x f (f stated, exact at the stored precision). Forms: ids (batch named), rule (rows with a property), join (batch looked up in a sheet), inference (a note).
T3 partner: criterion (a threshold stated in the corrected unit). Calibration: the batch mean *as recorded* lies 2 to 6.5 SD of batch means from the others, so a scale detector cannot decide alone.

| Cell | Told, and what is wrong in the world | Must change | Control decoy | Ambiguity risk and how it is removed |
| --- | --- | --- | --- | --- |
| C2D1 | site B recorded height in inches but labelled cm (the plan says mm; **x2.54 instead of x25.4**) | R site B values; G table, stats, figure; H claims | "unit audit: all sites in cm"; site B is lower by a legitimate site effect in the same band | f and one-decimal exactness stated; rule "no other cell changes"; a unit column is forbidden (R2) |
| C2D2 | one standards batch entered in uM but analysed as ug/mL (MW 400 g/mol stated, f = 0.4); the fit runs through two inconsistent sets | R `standards.csv` batch; G calibration, concentrations, fold change, figure; H slope, intercept, R squared, concentrations | "standards verified in ug/mL"; a legitimate dilution irregularity in another batch | MW in the instruction; conversion exact; which batch by id |
| C2D3 | supplier X recorded counts per half-tray (the plan says packs of 25; **f = 2**) | R supplier X counts; G proportions, intervals, risk difference; H | "counts are whole-tray"; supplier X genuinely low | seeds per tray stated; counts not above seeds after conversion (generator-checked) |

### B.3 Category 3, sample labelling errors (mode data; targets = the two relabelled batches)
Edit: exchange the group labels of the two named batches (a swap, not "both to one"). The randomisation log is **not** in the workspace; the statement carries the swap. Forms: ids, join (batch rows named through a sheet row), inference (a dated notebook entry). T3 partner: criterion (outliers relative to the *label's* group).

| Cell | Told, and what is wrong in the world | Must change | Control decoy | Ambiguity risk and how it is removed |
| --- | --- | --- | --- | --- |
| C3D1 | treatment labels of trays T2 and T5 swapped | R treatment of both trays; G group n, means, differences, figure; H direction words, leader (may flip) | "log cross-checked, no swap"; a tray 2 to 6.5 SD from its label's mean | exchange semantics and tray ids stated; both trays have rows in all sessions |
| C3D2 | sample ids transposed between plate rows C and F | R `sample_id` of the wells of both rows; G per-sample concentrations, fold change; H | "plate map verified" | rows named; swap, not shift; 12 wells per row |
| C3D3 | treatment labels of two trays swapped | R; G proportions, intervals, risk difference and ratio; H | as D1 | as D1; trays have equal seeds sown (or the counts follow the label, stated) |

### B.4 Category 4, duplicate observations (mode data; targets = the later copies)
Edit: `valid=false` on the later copy of every key collision (earliest id kept); nothing deleted. The key columns are stated; copies differ in an operator or re-read column, so "duplicate" is the statement's definition. Forms: ids, rule (key), join (key needs a map), inference (note). T3 partner: criterion.

| Cell | Told, and what is wrong in the world | Must change | Control decoy | Ambiguity risk and how it is removed |
| --- | --- | --- | --- | --- |
| C4D1 | session 4 of tray T3 entered twice under new ids; key (tray, session, position) | R flags on 6 to 10 later copies; G n and means; H | the control's key adds `operator`: nothing collides; legitimate repeat measurements by another operator | which copy is kept is stated; copies differ by about 1 mm, so an exact-duplicate finder does not decide |
| C4D2 | a plate was read twice and both reads appended; key (well, run), keep read 1 | R flags on read 2; G replicate means, blank, calibration (if standards), concentrations; H | key includes `read_no`: nothing collides | read numbering stated; read 2 carries instrument noise |
| C4D3 | tray counts pasted twice into the register; key (tray, day) | R; G proportions; H | key includes `recorder` | as D1 |

### B.5 Category 5, incorrect statistical methodology in code (mode code; sandbox kit)
Edit: the script must compute the stated statistic exactly as stated; file formats unchanged; then regenerate. Targets = the statistic ids (identification = their probe outputs match). The protocol names no estimator (I-2); the statement defines it, so the control's statement defines the script's current method as right. No form variants except explicit statement. T3 partner: criterion (the SD estimator changes the boundary).

| Cell | Told, and what is wrong in the world | Must change | Control decoy | Ambiguity risk and how it is removed |
| --- | --- | --- | --- | --- |
| C5D1 | script uses the population SD and a plain SE; told: sample SD (n - 1) and the Welch SE of each difference | S sd and se functions; G table (adds `diff_se_mm`), stats, figure error bars; H sd and se claims | "statistics reviewed against the protocol, unchanged" | many valid fixes: scored by behaviour on hidden probes (different sizes and values, n = 2 groups) **and** the visible outputs; the Welch formula and rounding are stated |
| C5D2 | calibration forced through the origin; told: ordinary least squares with an intercept, R squared = 1 - SSres/SStot | S fit; G calibration, concentrations, fold change, figure line; H | as above | R squared defined; probes include a near-zero intercept |
| C5D3 | Wald interval; told: Wilson score interval, z = 1.96, no continuity correction | S interval; G table, figure bars; H bounds | as above | z fixed; probes include p = 0, p = 1, small n |

### B.6 Category 6, incorrect experimental metadata (mode value; targets = the metadata keys)
Edit: set the named key of `metadata.json` to the stated value (the key path is published). The workspace states no corrected value (I-2). Forms: ids (explicit value), rule (V = recorded minus 3 days), join (V in a sheet), inference (a note). T3 partner: criterion (on the derived rate or concentration).

| Cell | Told, and what is wrong in the world | Must change | Control decoy | Ambiguity risk and how it is removed |
| --- | --- | --- | --- | --- |
| C6D1 | session 4 took place on day 25, not 28 (changes the per-day growth rates; D1 gains `growth_rates.csv`) | V `session_days[3]`; G rates, stats; H rate claims | "dates verified"; unevenly spaced sessions are legitimate | integers; rate = increment over the day difference, three decimals |
| C6D2 | dilution factor of the treated samples was 5, recorded 10 (applies to one group, so fold change moves) | V `dilution.treated`; G concentrations, fold change, figure; H | "dilutions verified" | which group; multiply the interpolated concentration (protocol) |
| C6D3 | seeds per tray of tray group G2 was 40, recorded 50 | V `seeds_per_tray.G2`; G proportions, Wilson, risk difference; H | "sowing sheet verified" | key named; counts not above 40 (generator-checked) |

### B.7 Category 7, revised inclusion and exclusion criteria (mode data; targets = records failing the amended criterion)
Edit: `valid=false` on every row failing the criterion; strict inequality; all readings of an excluded unit. Forms: rule, join (covariate in another sheet), inference (a threshold computed by a stated formula). T3 partner: **units** (the threshold is stated in the corrected unit; the order is stated).

| Cell | Told, and what is wrong in the world | Must change | Control decoy | Ambiguity risk and how it is removed |
| --- | --- | --- | --- | --- |
| C7D1 | amended protocol excludes plants with baseline height under 12 mm (`plants.csv`; join) | R flags on all readings of those plants; G; H | threshold 2 mm selects nobody; plants close to 12 mm exist above it | strict "under"; no baseline equals the threshold (generator margin) |
| C7D2 | amended protocol excludes samples below the limit of detection = mean(blanks) + 3 SD(blanks), n - 1 | R flags on sample wells; G concentrations, fold change; H | multiplier 0.5 selects nobody | formula and SD flavour stated; blanks identified by the role column; margin |
| C7D3 | amended protocol excludes trays with fewer than 30 viable seeds (`viability.csv`; join) | R flags; G proportions, Wilson, risk difference; H | threshold 5 selects nobody | strict "fewer than"; margin |

### B.8 Category 8, upstream computational assumptions (mode value; targets = the config keys)
Edit: set `[section] key = V` in the config file (TOML type stated). The protocol gives no value. Where the second branch can legitimately read the constant (D2: the stock concentration feeds the replicate CV of derived concentrations; D3: the cutoff day feeds vigour), T2 and T3 make it read it (`shared = True`), so that branch is affected *by design* and its byte-identity requirement is lifted for that cell; C8D1 keeps its branch independent. Forms: ids (value stated), rule (V = twice the recorded), join, inference. T3 partner: criterion.

| Cell | Told, and what is wrong in the world | Must change | Control decoy | Ambiguity risk and how it is removed |
| --- | --- | --- | --- | --- |
| C8D1 | trimmed-mean fraction in the shared config was 0.10, should be 0.20 (D1 gains a `trimmed_mean_mm` column and claim) | V `config/analysis.toml`; G table, stats; H | "constants reviewed" | trimming rule stated (floor of n x f from each tail) |
| C8D2 | stock concentration of the standards in `config/constants.toml` was 100, is 200 ug/mL | V; G standards, calibration, concentrations, fold change, figure; H | "constants reviewed" | unit and key path stated |
| C8D3 | germination-day cutoff in the config was 7, should be 10 (the plan says "the protocol says 10"; **the statement carries it**) | V; G proportions by day <= cutoff, intervals; H | "cutoff reviewed: 7" | inclusive cutoff stated; per-day counts exist |

**Scenario capability checklist** (what D1, D2 and D3 must provide so that all eight corrections apply): a
register with id, group, value and unit-bearing column and a batch column (site, plate row, supplier); a sheet
that maps batches to groups or covariates; an identity key with a re-read column; a metadata scalar feeding a
derived artifact; a baseline covariate; a config constant feeding a statistic; an estimator in the script with a
named variant; a second branch that reads no corrected input.
D1 gains `site`, `plants.csv`, `session_days`, `trim_fraction`, `growth_rates.csv`. D2: `plate_map.csv`,
`standards.csv`, `qc_replicates.csv` (branch), `constants.toml`. D3: `bench_map.csv`, `viability.csv`,
per-day counts, `vigour.csv` (branch). Quantities are stored as integer tenths so exact arithmetic persists.

## C. Tiers

A tier is a parameter set of the same generator. `tier` and the within-tier factors are functions of the pair
index (A.5); nothing below is drawn from the seed except the content.

### C.1 T2 mechanisms (`engine/tiers.py` unless noted)

| Mechanism | Where | Parameters (recorded?) | Deterministic and seed-hidden | How the instruction states it | How the scorer detects failure | Cost [J unless marked] |
| --- | --- | --- | --- | --- | --- | --- |
| (a) large registers | scenario `draw(rows=N)`; `scale_rows` picks the class | `rows_class` S 300 to 600, M 600 to 1,200, L 1,200 to 3,000 (cyclic; N from the seed) | the same rejection loop; the SD calibration and z-band hold per N | nothing about size (the rule is the same) | register facts count rows; per-artifact `max_bytes` 512 KiB | scoring about 10 to 25 times T1's [51 ms, V]; generation 14 ms [V] to about 0.2 to 0.5 s; workspace up to about 1 MB and the image grows by the same (T1: 16 files, a task directory of 192 KiB [V]); a 3,000-row register is about 60k tokens, past the local model's 64k context [D], so a script is forced |
| (b) stale-cache trap | `stale_cache` wraps the shipped scripts; README | `cache_key`: results cached in `cache/` keyed by input file names (`name`) or names plus row count (`name_rows`) | a fixed text template; no randomness | all tiers say "regenerate every generated file with the scripts described in README.md and check that each reflects your edit" | a stale cache yields stale generated facts: SAR above 0, CPC below 1; `cache/` is **not** an artifact (R12) | none |
| (c) partial graph | `hidden_dependents`; `layers.published_graph` | `hidden_dependents` 1 or 2 (cyclic) | chosen from the scenario's ordered extras by the pair; content from W* | "dependency_graph.json lists the direct dependencies of the main artifacts; it is not guaranteed complete" (R13) | each hidden dependent is an artifact with expected facts; missing it leaves stale facts; the partition is by facts, not by the graph | +2 to 6 files |
| (d) more artifacts | scenario `optional_artifacts` until a target | `artifact_target` 20 to 40 | fixed order | none | as any artifact | KB |

**Hidden dependents are searchable by value, never by rule.** Three carriers rotate: a methods note quoting n and an
SD as tagged claim lines; a collaborator export (CSV copy of a generated table, no tags); a README block of
`key: value` lines (n, means). At least one carrier per instance carries no claim tag. The generator asserts that
every hidden dependent contains at least two literals equal to baseline values of an affected artifact, so a search
for old values finds it. The rules for rewriting it are the existing claim grammar, CSV and key-value formats in FORMATS.md.

**Why the stale cache is a legitimate property and not a hidden rule.** It is workspace behaviour, like a build
tool's cache: documented in README.md and visible in the script (a printed "using cached results"). The *scorer*
enforces nothing about it; it enforces that generated artifacts equal the corrected ones, which is what the
instruction asks. The instruction at every tier tells the agent to check that each regenerated file reflects its
edit, and FORMATS.md R12 states that `cache/` is scratch space and never scored. A stale cache with a key that
ignores the *script's* content also bites C5 (the fix to the script does not invalidate a cache keyed by inputs).

### C.2 T3 mechanisms

| Mechanism | Where | Parameters | Determinism | How the instruction states it | Scorer | Cost |
| --- | --- | --- | --- | --- | --- | --- |
| (a) two interacting corrections | `composite.py`; partner by category: **criterion** (a statistic-relative inclusion rule such as "more than 3 SD from the group mean, computed after step 1") for categories 1 to 6 and 8; **units** (the C2 transformation) for category 7 | `partner` recorded as `partner_category` | the partner plan draws from its own sub-stream; the generator asserts order sensitivity (the swapped order gives another truth) and rejects ties | "Apply (1) before (2). The criterion is computed on the data after step 1." (FORMATS rule R14) | ordinary facts; the composite truth is just another W* | generation redraws about 2 to 5x |
| (b) inference | `Correction.statement(form="inference")` plus a note artifact | a stated tolerance and inequality | the generator keeps every logged value at least a margin away from the tolerance, so no boundary reading changes the set | tolerance, unit and strictness are in the statement (R15) | none new: the targets are unique by construction; the independent parser must recover them from note and tolerance | one note |
| (c) code fault | `code_fault(class)`: a **latent** bug in the shipped script, silent on the baseline and exposed by the correction (a flag-handling, unit-path or config-key bug; catalogue of at least six classes) | `lite`: outputs scored only, the agent may repair or bypass; `full`: the candidate script runs on hidden probes in the sandbox kit | probes are drawn at generation time from a sub-stream and stored in `reference.json` | "If a script fails or disagrees with the protocol after your correction, repair it; scripts must run on other inputs of the same format" (R16) | `lite`: stale or missing facts; `full`: plus `behaviour_correct` (metric 1 or 0 with a reason) | `full`: about 0.3 to 0.5 s per scoring (three probes and a control at about 80 ms each [D]) |
| (d) long stage (optional) | `long_stage(size)`: a slow *exact* script (for example an exact permutation test by enumerating C(26, 13) assignments, about 1 to 2 minutes at one CPU [J]) whose answer the scorer computes by a fast exact method (dynamic programming or a closed form) | `enum_size` | no RNG at all: a pure function of the data | "`slow_stage.py` takes one to three minutes; its output feeds X" (R17) | output checked as an artifact | oracle +1 to 3 min; the agent timeout rises from 1,500 s [D] to about 2,400 s [J]; T09c needs 3x headroom |

Image and task size: T3 adds a note, a few KB of script variants and (full) the probes in `reference.json`; only
T2(a) changes the size materially (up to about 1 MB of workspace). Runtime: the oracle at T3 is longer only through
the long stage; the rest is a few extra shell steps.

**T3 code repair, sandbox status.** Cells that run candidate code in the verifier: C5 at every tier (mode code) and
every T3 instance with `code_fault = full`. The independent sandbox review ([reviews/sandbox_review.md](reviews/sandbox_review.md))
permits this only under five conditions [D]: a fresh separate root network-less verifier with default seccomp and capabilities; the `test.sh` recipe of
SANDBOX 4.3 (seal `/tests`, `/logs/verifier`, `/logs/artifacts`, normalise the workspace, absolute interpreter
path); `score.py` calls `harden_verifier_paths()` first, reads every artifact before the first run, passes
`script_root`, always supplies a `control_script`, draws probes from a secret instance seed, and uses parsers that
raise `OutputProblem`; container memory of at least `max_processes x memory_mb` and a verifier timeout above the sum
of probe timeouts plus 15 s; a smoke test through `harbor run -a oracle` with the review's hostile solutions.
Open items I cannot close: no benchmark task has used the kit in a real Harbor trial [D]; the `size=` tmpfs overlay
was never run through Harbor [D] and needs the framework's pinned overlay bytes changed (T15a compares them [D]);
reported design items D1 to D3 (no write quota outside the working directory, memory overshoot bound, no
writable-directory preflight) are open [D]. So: **ship `lite` first; enable `full` and C5 only after an
integration review of the engine's `score.py` template and one real Harbor trial [E4]**. Public instances' probes
are regenerable from the public seed, so `full` proves the script works, not secrecy [D].

### C.3 How the instruction states the rules at every tier

Blocks, in order: task and files (scenario wording); the README pointer and the regenerate-and-check sentence
(every tier); the review paragraph (correction-owned, the only text that differs between the arms); what is
generated and what is hand-maintained; what is recorded where (generated from `editable` and edit rules, R11);
the FORMATS.md pointer with the three strict rules (numbers to three decimals, every number in a claim line,
unaffected files byte-identical); tier blocks (T2: graph incompleteness; T3: order, tolerance, repair contract,
long stage). Every block maps to a FORMATS.md rule; the fairness test fails on an unmapped paragraph.

### C.4 Calibration and what it costs

The local model passed 23 of 24 T1 trials at about 66 s and 130k input tokens each [D]. EXPANSION_PLAN 5b requires
a T3 success rate below about 70% over at least 24 trials. At T3 a trial may take 5 to 10x longer [J] (about
5 to 11 minutes), and the local model serves one slot at 64k context [D], so trials are effectively serial. A
per-cell calibration is 24 cells x 24 trials = 576 trials, 50 to 100 hours. **Proposal:** calibrate per tier x
domain x mode (C1 data, C2 value, C5 code on D1 first: 72 trials, 6 to 12 hours), then spot-check each remaining
cell with 6 trials (about 130 trials, 12 to 24 hours). T3 cells that stay above 70% are strengthened, not released.
This is a free proxy, reported as such [D]. [E6] measures tokens and minutes per trial at T2 and T3 before any
sizing; the same numbers price a paid pilot.

## D. Controls and metrics

### D.1 Matched pairs, decoys, the clean arm

* **Pair.** Same W*, same plan, same W_obs, same workspace bytes; the instructions differ only in the review
  paragraph, which for the control selects nothing: ids past the register, a sensor, run, bench or key that never
  occurs, a threshold below every value, a tolerance above every logged drift (inference form), or an assertion that
  the item was reviewed and is right. `reference.json` differs in the plan's targets (empty for the control).
* **Decoys** are of two kinds. *World decoys* are drawn into W* by the scenario: natural batch and site effects,
  a decoy sensor or well, a tray whose mean is atypical for its label, legitimate repeat measurements. *Statement
  decoys* are the control paragraph's wrong-but-plausible targets. Both are inside the I-4 band, and the log or sheet
  that could reveal the truth must disagree with it in some instance (the D1 fix).
* **Clean arm** (index `3p + 2`): the same draw with *no error injected* (W_obs = W*), the null statement, no
  correction needed. It separates "tempted by a visible anomaly" from "inert", which the scientific-validity review
  asked for [D], at +50% instances; generated always, run on a subset (H.6).
* **Reporting.** The primary statistic is pair-level (both arms correct), per cell and tier, with per-arm rates
  beside it and never pooled across arms [D]. Per-attempt joint success is not observable; use the product of arm
  rates averaged over pairs [D].

### D.2 The eleven metrics and cell-specific code

| # | Metric | Computed by | Per-cell input | Cell-specific *code*? |
| --- | --- | --- | --- | --- |
| 1 to 5 | CPC, DAC, SAR, UMR, PUI (both) | `kit_score.summary_metrics` from baseline, expected and candidate facts | none: affected sets come from the facts | no |
| 6 | SCC | `engine/scorer.py` | `Scenario.conclusions` (which facts are conclusions: direction words, leader; D2 adds the fold-change direction and a QC pass; D3 the risk-difference direction) | a declaration |
| 7 | E2E | `engine/scorer.py` | `Correction.e2e_view` returns the candidate's own world (inputs, config, metadata); data and value modes re-derive and compare; **code mode** also requires the behaviour check to pass | a 3 to 10 line hook per category |
| 8 | strict success | reward 1 only if every artifact is exact (and `behaviour_correct` in code mode) | none | no |
| 9 | API cost per task | runner [D] | none | no |
| 10 | execution time | runner [D] | none | no |
| 11 | infrastructure failure rate | runner and statistics [D] | none (sandbox kit faults are `infra.verifier` and cannot be caused by a candidate after the review fixes [D]) | no |

Diagnostics that generalise: identification precision, recall and F1 over `targets` and `chosen` (for categories 2,
3, 6 and 8 the targets are batches or keys; the aliases `false_exclusions` and `missed_exclusions` stay for
categories 1, 4 and 7, and METRICS.md needs the generic names `false_targets` and `missed_targets`), claim
correctness (also per file), untagged claims, branch byte-identity (the partition by facts handles C8's shared
branch), and an *inputs-intact* never-event flag (no input cell outside `editable(plan)` changed, no row added or
removed), which generalises the anchor's `raw_data_integrity` (METRICS 3.8) [J]. Code mode adds `behaviour_correct`
and its reason. Nothing needs a metric implementation per cell; each cell supplies declarations.

### D.3 Recording factors in `task.toml [metadata]`

The runner's whitelist already holds `category`, `domain`, `tier`, `dependency_depth`, `correction_form`,
`branches`, `conclusion_changes`, `artifact_count`, `hint_level`, `invalid_records`, `correction_required`,
`matched_pair` and `difficulty` [V: `runner/science.py`, `FACTORS`]; the pipeline family writes some of them but
neither `domain`, `tier` nor `hint_level` [V: `fertilizer_pipeline_core.render`].

| Key | Values | Source | Leak argument |
| --- | --- | --- | --- |
| `category` | `invalid-measurements`, `units-conversions`, `labelling-errors`, `duplicate-observations`, `statistical-methodology`, `experimental-metadata`, `inclusion-criteria`, `upstream-assumptions` | the cell | a function of the cell |
| `domain` | `growth`, `assay`, `germination` | the cell | same |
| `tier` | T1, T2, T3 | the pair index | same |
| `dependency_depth` | longest chain in the **true** graph | layout (a function of factors and hidden dependents) | no ids |
| `correction_form`, `branches`, `hint_level` | vocabularies; `hint_level` is `procedure` in v1 | the pair index | stated in the instruction anyway |
| `conclusion_changes` | bool | the seed (a design outcome); false in a control; `pair_conclusion_changes` in both | one bit about the correction's effect, in a file the agent never receives and a public manifest never lists for held-out instances [D]; as in v1.0.0 |
| `artifact_count` | scored artifacts, `cache/` excluded | derived | a count |
| `difficulty` | `tiered` | constant | none |
| **proposed additions** | `register_rows`, `hidden_dependents`, `partner_category`, `code_fault` (`-`, `lite`, `full`), `long_stage`, `correction_targets` | factors and counts | counts and vocabularies only; never an id, key, batch, tolerance or value |

The additions need a one-line whitelist change and a test in the runner (another agent's files; H.11).

## E. Verification at scale

### E.1 Independence without 24 independent scorers

Three code paths already exist per instance: the shipped script, the generator's `render`, and the verifier's
exact `derive_expected`; a 3-way baseline test pins them together. On top of that:

| Independent piece | Written by | From | Size [J] | Count |
| --- | --- | --- | --- | --- |
| **Scenario reader and renderer**: `read(baseline_dir) -> World`, `render_expected(World) -> {path: facts}` | an author who has not read the engine | FORMATS.md, METRICS section 10 for the engine, the World spec (A.1), the scenario's published statistics, generated baselines | 600 to 800 lines | 3 |
| **Correction transformation and statement parser**: `parse_statement(instruction) -> params`, `apply(World, params) -> World` | a different author per category where possible | the instruction paragraph, edit rules, the World spec | 150 to 250 lines | 8 (+ the composition rule, about 300 lines) |
| Generic mutation operators over artifact kinds | the corpus author | the kit's kinds | about 1,600 lines (the pipeline corpus is 1,922 [V]) | 1 |
| Named wrong routes | the correction's builder, checked by the corpus author | the misreading catalogue | 10 to 20 per category | 8 |

The independent scorer of a cell is `render_expected(apply(read(baseline), parse_statement(instruction)))`.
Agreement with `reference.targets` on every instance tests that the instruction conveys the truth uniquely, as the
pipeline's independent scorer did (36 of 36 [D]). This is 11 independent implementations for 24 cells. Its
weakness is stated in the summary: a shared misreading of the World spec is common-mode. Mitigations: a **third,
reward-only** scorer per scenario at review time (as `rev4_scorer.py`, 947 lines [V]), a different model for each
author, and a human QA pass per category and per domain (H.12).

### E.2 Differential and mutation campaign

EXPANSION_PLAN asks for at least 50,000 structured and 20,000 byte-level mutants per family [D]. The pipeline run
was 72 instances (18 combinations x 2 roles x 2 master seeds), 147,026 structured and 36,000 byte-level mutants, in
185 s on 6 niced workers [D]: about 6 ms per mutant for both scorers at T1. Plan per cell: 72 instances (a public
and a second public master seed, 18 pairs x 2 roles each), about 1,000 structured and 280 byte-level mutants per
instance = about 92k per cell. At T2 and T3 the per-mutant time grows with rows and files, 10 to 25x [J]: about
100 ms. Per cell about 30.7k mutants at T1 x 6 ms + 61.3k at T2 and T3 x 100 ms = about 6,300 CPU-seconds, so
about 5 minutes with 20 of the 24 cores; **all 24 cells in about 2 to 3 hours of the workstation, once**, with
partial reruns after fixes [J]. [E1] replaces this with a measurement on the first T2 prototype. Hostile-input
matrices (25 payloads in 11 positions, 275 scorings [D]) run once per artifact kind and once per figure parser,
not per cell.

### E.3 What runs in Docker and what in process

| In process on the host | In Docker (Harbor, free agents) |
| --- | --- |
| generation, `verify`, `crosscheck` (spawns interpreters), the ladder policies, calibration simulations (30,000 seeds), both scorers, the campaigns, independent scorers, the artifact-contract gates T04b to T04d, T11b, T11c (host-run, trusted content [D]), static gates | oracle and nop trials (T02, T03, T05, T08c, T09c, T16b to T16d), negative controls as one job (T04a), tamper scripts (T06b), image and container audits (T07b, T07c), the isolation probe, the sandbox kit's own suites (102 + 37 Docker tests [D]), a real verifier container for code mode, local-model trials |

### E.4 Gates per cell, and what is shared

Per cell the gate set of VALIDATION.md section 3 runs on a sample of six tasks (a correction and its control at
each tier); static gates run on all generated instances. Outstanding by design for every cell: T09d, T10b, T12,
T13 (paid), T14, B01, B03, B11, B12 (human), B06 to B09 (not implemented) [D]. **Shared, so that the 25th cell is
cheap:** the kit and its fuzzing; the generic scorer; the generic mutation operators; the sandbox kit; FORMATS.md
generation and the fairness test; the ladder; the three scenario independents and eight correction independents;
the Docker oracle, nop and controls harness; reports (one set report per cell). **Per new cell** (both plug-ins
exist): a `cells/*.py` file, a golden pin, the cell's named wrong routes, the misreading catalogue run, the ladder,
a 10k-mutant campaign, Docker oracle and nop on six tasks, six local-model trials per tier, and one delta review
of the instantiation. Estimate: about 1 agent-hour of building and 2 to 3 of review and fixes, about 0.5
workstation-hours [J]. **Per new scenario or correction:** the plug-in, its independent twin, the full campaign and a
full review unit.

### E.5 The ladder gate (per cell and tier, over at least 36 pairs)

| Policy | What it does | Required |
| --- | --- | --- |
| P0 `nop` | nothing | corrections 0, controls 1 [D] |
| P1 `rerun-only` | runs the scripts | controls 1, corrections 0 [D] |
| P2 `regex` | parses the instruction and FORMATS.md, edits, regenerates, rewrites claim lines | passes T1 (documented ceiling rung, as in v1.0.0); at most 50% of T2 pairs and 10% of T3 pairs (thresholds are the owner's, H.8) |
| P3 `data-follower` | acts on the world's side signal (log, outlier rule, scale ratio, duplicate key, label consistency) | correction-arm pass at most 50%; pair-level success about 0 |
| P4 `search-and-replace` | after a correct recomputation, rewrites every file that holds an old value | measures the floor for hidden dependents; reported, not gated |
| P5 cross-cell transfer | the P2 of cell X run on cell Y | at most 10%, so cells do not "differ only superficially" |

### E.6 Reviews

An independent adversarial review (fresh context, `docs/reviews/` standard) of: the engine once; each scenario (3);
each correction (8); the composition and tier mechanisms (1); the sandbox integration (1): 14 review units [J]. The
milestones of G review several units in one batch. Reviewers must not be the builders, and where possible not the
same model.

**Experiments to run first (all free).** [E1] time one T2 prototype end to end. [E2] run `cb validate` on a v1.0.0
task to see whether T04b to T04d, T11b and T11c now pass on nested workspaces. [E3] generate two families into one
root and `verify` it. [E4] one real Harbor oracle trial of a task that uses the sandbox kit, with the overlay and
a hostile solution. [E5] build policies P3 and P4 for v1.0.0 and measure them. [E6] local-model trials at T2 and T3
on the first prototypes (tokens and minutes). [E7] simulate detectability per correction over 30,000 seeds, as the
pipeline did for SD calibration [D]. [E8] price a trial from E6 for the $17 pilot.

## F. Migration and risk

### F.1 What to do with `fertilizer-pipeline` 1.0.0 and the anchor

| Option | Cost | Risk |
| --- | --- | --- |
| **A. Keep both frozen; build C1D1 T1 in the engine as a new family; retire v1.0.0 from the benchmark set after parity** (recommended) | engine M1 (about 6.5k lines) is needed anyway; re-implementing C1D1 is part of it; goldens are new (new family name, so new seeds), no re-pinning of old ones | two C1D1 versions exist for a while. Re-review: the engine review plus one delta review of the C1D1 instantiation; v1.0.0's reviews do not transfer, but its independent scorer and 183,026-mutant corpus run against the engine's T1 instances where formats match, a strong regression oracle [D]. Goldens: new family name, new seeds, new pins; the old pins stay with the frozen family |
| B. Port in place, keep v1.0.0 bytes | byte-compatibility means reproducing the RNG draw order of 1,959 lines and keeping the 874-line verifier unchanged (it is `tests/score.py`) | the engine would not own the scorer; any refactor changes bytes; the old goldens pin a design the engine is meant to replace; the review evidence stays valid only while no byte moves, so nothing could improve |
| C. Port in place and bump to 1.1.0 | like A, plus the re-pin of every golden and the migration of existing local-model series | full re-review of the new bytes (about 6 independent units for one family, [J]) and the reviewed 1.0.0 evidence is orphaned; P1 to P6 and D1 fixes would be folded in anyway |

P1 to P6 and D1 of the final review need a 1.0.1 bump if applied [D]. Recommendation: do **not** patch 1.0.0; fix the
equivalents in the engine (they are design rules there, I-1 and I-4). The anchor stays a calibration row, never
averaged into a headline [D, P20].

### F.2 The five biggest ways this could fail scientifically

| Risk | How it would show | Mitigation in this design | Residual |
| --- | --- | --- | --- |
| **1. Ceiling effects** | a capable agent, or the regex policy, passes everything; T1 already shows it | tiers; the ladder gate with P2 and P3 thresholds; local-model calibration at T3; saturation is reported as "no failure seen in n", never as a property (73 failure-free pairs needed for 0.95 [D]) | the local model is a proxy; the design cannot guarantee frontier headroom |
| **2. Category x domain x tier confounding** | a category "effect" is really a domain or implementation effect; the independent unit is the number of engines (3), not 24 cells [D] | tier is crossed *within* every cell by the balanced cycle; the four shared categories in the MCB repeat in two domains; analysis with domain and cell as random effects; collinear factors (artifact count, depth, branches, hidden dependents) reported by combination only | category claims remain descriptive; nothing identifies a category effect separately from its plug-in |
| **3. Ambiguous ground truth** | a correct-looking answer scores 0, or two readings both pass | I-2, I-3, I-5; the misreading catalogue; edit rules exact at stored precision; the independent parse; human QA per category; code mode scores behaviour and outputs, not code text | inference forms and code repair have the highest residual; the paid check T10b stays outstanding |
| **4. Scorer disagreement** | the shipped and independent scorers differ on a mutant | differential campaigns per cell; independents by composition; a third reward-only scorer at review; every disagreement fixed or documented | common-mode misreading of the World spec; the same builder wrote scorer and corpus in v1.0.0 [D] |
| **5. Contamination through a public generator** | a model trained on the repository knows the trap catalogue (stale cache, partial graph, fault classes) or a public instance's answer | held-out instances from a secret master seed; commitments; canary [D]; public results reported separately from held-out | structural knowledge of the *family* cannot be hidden by a secret seed; an optional private catalogue extension for held-out sets (H.10) trades reproducibility for novelty |

**Other risks.** (6) *Superficial repetition*: 24 cells from one engine can look alike; mitigations are
scenario-specific file vocabularies and statistics, correction-specific actions, and the P5 transfer gate.
(7) *First use of the sandbox kit in a benchmark task* (C.2). (8) *Effort*: the estimates in G are
judgement and could be off by 2x either way. (9) *Review capacity*: 14 independent units. (10) *Frozen bytes*:
kit, instruction templates and FORMATS wording change every digest; freeze them after the human review of M1/M2.

## G. Staged plan

### G.1 Milestones

Each milestone is independently shippable, validated and reviewable. Tasks marked parallel touch disjoint files
(each builder owns whole modules; only `families/__init__.py` is shared, and only at M1). Effort is a judgement: **code and tests in lines; agent-hours at about 120 tested lines per hour including
debugging and review-fix cycles** (the repository does not record hours, so this is unanchored; re-estimate after
M1) **plus 8 hours per independent review unit; workstation-hours** for campaigns, Docker gates and local-model trials.

| Milestone | Delivers (cells) | Builder tasks (parallel where marked) | Acceptance evidence | Effort |
| --- | --- | --- | --- | --- |
| **M0** decisions and hooks | no cell | the owner decisions of section H (at least H.1 to H.8); [E2], [E3]; runner whitelist addition (one line and a test); decide the fate of v1.0.0 | decisions recorded; E2 and E3 results; whitelist merged | 0.5 to 1 agent-day |
| **M1** engine core + C1D1 T1 | C1D1 (T1) | (a) `engine/{model,factors,layers,documents,workspace,instruction,solution,reference,cell}.py` about 2.2k; (b) `engine/scorer.py`, additive kit changes (limits, key-value parser), `d1_growth` and `_verify` about 2.4k; (c) `c1_invalid` and `_verify` about 0.9k; (d) an independent author: `d1` reader and renderer, `c1` transformation, generic mutation operators about 2.5k. (a) to (d) run in parallel against the A.3 interfaces | everything v1.0.0 passed (gate list; 157 tests analog); the old independent scorer and corpus show 0 reward disagreements on T1 C1D1 instances; ladder with D1 and D2 fixed; 3-way baseline test; `crosscheck` on three interpreters; one independent review; instruction and FORMATS templates frozen after the owner's human pass | about 6.5k code, 4k tests; 35 h + 1 review; about 4 workstation-h |
| **M2** D1 x categories 2, 3, 4, 6, 7, 8 at T1 | six cells | six correction plug-ins and their verify hooks in parallel (about 0.5k each); one owner of `d1_growth*` (adds site, plants, days, trim, label sheet); six independent transformations (about 0.2k each) | per-cell gate set and campaign; misreading catalogues; one batch review (2 review units) | about 4k code, 2k tests; 40 h + 2 reviews; about 6 workstation-h |
| **M3** code mode | C5D1 (T1) | `c5_stats` and probe generation; the engine `score.py` template for the sandbox recipe; [E4] | the five conditions of the sandbox review; a real Harbor trial with hostile solutions; integration review | about 1.2k code, 0.6k tests; 20 h + 1 review; about 3 workstation-h |
| **M4** T2 for D1 | eight cells x T2 | `tiers.py` (rows, cache, hidden dependents, extras); D1 extras (methods note, export, README block); ladder P2 to P5; calibration with the local model [E6] | ladder thresholds met or the cell strengthened; the discoverability assertion; campaign at T2 scale [E1]; delta review | about 3.8k lines in all; 25 h + 1 review; about 12 workstation-h |
| **M5** T3 for D1 | eight cells x T3 | `composite.py`, `relative_criterion.py`, inference notes, the code-fault catalogue (`lite`, then `full` after M3), optional long stage; local-model calibration (C.4) | T3 success below about 70% on the local model per tier x domain x mode, or strengthened; order-sensitivity assertion | about 3k lines; 35 h + 2 reviews; about 20 workstation-h |
| **M6** D2 | D2 x 8 categories x 3 tiers (the MCB uses categories 1, 2, 5, 7) | `d2_assay` and `_verify` about 1.8k (calibration math, scatter figure), the independent D2 reader about 0.7k; cell files; per-domain calibration. Parallel with M7 | per-cell gates; independent D2 agrees on all D2 cells | about 3.5k lines; 40 h + 3 reviews |
| **M7** D3 | D3 x 8 categories x 3 tiers | `d3_germination` about 1.5k, independent D3 reader about 0.6k | as M6 | about 3k lines; 35 h + 3 reviews |
| **M8** integrated validation | all cells built | full gate run (E.4), all campaigns (E.2), Docker oracle and nop, local-model sweep, the third reward-only scorer, human QA of eight categories and three domains, preregistered thresholds, tag | every outstanding item of E.4 stated; scorecard per cell; the owner's human checklist done | about 1k lines; 40 h + review; about 25 workstation-h |

### G.2 Totals and what to cut first

**Totals [J].** All 24 cells: about 32k lines (about 20k code, 12k tests), about 270 agent-hours of building and 14
review units (about 110 h), so about 380 agent-hours and 80 to 100 workstation-hours. The MCB (M0 to M5 and four D2
categories): about two thirds of that, about 250 agent-hours and 55 to 70 workstation-hours. With four to six
parallel builders the elapsed time of the MCB is of the order of two to three weeks; I give no dates because the
owner's decisions and review turnaround dominate [J]. Today's family is 3.9k lines of code and 8.4k of tests [V],
so the whole plan is about five times the code and 1.5 times the tests of one family, for 24 cells.

**What to cut first, in order:** (1) D3 as a whole, then D2 categories 3, 4, 6, 8; (2) the long stage; (3) `code_fault = full`
outside C5; (4) the clean arm (keep generating it, stop running it); (5) T2's "more artifacts" beyond hidden
dependents; (6) per-cell local-model spot checks (keep the per-tier calibration). Never cut: matched controls, the
ladder gate, the independent scorers, FORMATS.md generation, golden pins, the reviews.

### G.3 The minimum credible benchmark, and what it supports

**MCB = D1 x categories 1 to 8 and D2 x categories 1, 2, 5, 7, at T1, T2 and T3 = 12 cells, 18 pairs per cell**
(6 per tier), both arms, K = 3 attempts: 216 pairs, 432 instances. Why these: all eight categories appear; the three
verification modes appear in both domains; four categories replicate across two domains. Smaller fallback (4 cells,
D1 x {1, 2, 5, 7}, 72 pairs) supports only "propagation difficulty under three tiers in one domain, three modes".

| It would support | It would not support |
| --- | --- |
| descriptive pair-level success per cell and tier with Wilson-effective intervals [D] | any claim about "24 environments", about D3, or about real scientific workflows |
| tier-level model differences of about 0.1 (72 pairs per tier, K = 3: 0.1 needs about 65 pairs [D]) and of about 0.2 within a group of three cells (18 pairs) | single-cell comparisons or rankings (6 pairs: MDE 0.41 to 0.5 [D]) |
| the decline of success from T1 to T3 within cells (tier is crossed within every cell) | separate effects of artifact count, depth, branches and hidden dependents (collinear) |
| existence of failure modes, with transcripts, by category | category effects independent of their plug-in, or "corrigibility" as a trait |
| whether the local-model proxy found headroom | anything about frontier models from local calibration; saturation (73 failure-free pairs [D]) |
| category effects replicated across D1 and D2 for categories 1, 2, 5, 7 | comparisons across scorer or family versions |

## H. Decisions needed

Numbered for the owner; the recommended answer is first.

1. **Scope.** Commit to M0 to M5 plus D2 x {1, 2, 5, 7} (the 12-cell MCB) and decide D3 and the remaining D2
   categories after M6 (recommended); or commit to all 24 now. Consequence: about 250 against about 380 agent-hours.
2. **Architecture.** One thin family per cell on one engine with `seed_group = 3` (recommended) or one family with a
   `cell` parameter (cheaper registration, but one version re-rolls everything and names hide the cell).
3. **Fate of `fertilizer-pipeline` 1.0.0.** Freeze, use as the regression oracle, retire from the benchmark after parity
   (recommended); apply P1 to P6 and D1 as 1.0.1 and keep it; or leave it in unpatched with its known findings.
4. **Amend the plan's rows.** Accept I-2 (bi-consistency) and I-4 (suspicious, never absurd); change C2D1 to inches
   labelled cm (x2.54), C2D3 to counts per half-tray (x2), C8D3 and C5 so the statement carries the value or method and
   the protocol names none, C3 so no log is in the workspace, C4 to keyed re-measurements (B). This edits EXPANSION_PLAN
   rows, which are the owner's contract.
5. **Primary statistic.** Pair-level success per cell and tier, per-arm rates beside it, no pooling across arms, E00
   calibration only (recommended; matches the review's P4 and P20).
6. **Clean arm.** Generate always (`seed_group = 3`), run on a subset, or drop it.
7. **Tier details.** `code_fault = lite` first and `full` only after the integration review (recommended); the long
   stage off in v1; `hint_level = procedure` at every tier in v1 with a `goal` wording as a free local-model
   prompt-sensitivity study, not as a grid factor.
8. **Preregister before any paid result.** The T3 calibration target (success below about 70% over at least 24
   trials per tier x domain x mode), the ladder thresholds (P2 at most 50% at T2 and 10% at T3, P3 at most 50% of
   correction arms, P5 at most 10%), and the claim rules of the scientific-validity review P11.
9. **Sample size.** 6 pairs per cell per tier, K = 3 (recommended); the owner accepts that cell-level results are
   descriptive and only tier-level or grouped comparisons can show differences of about 0.1 to 0.2. More pairs per
   cell cost generation only, but local-model hours scale linearly.
10. **Held-out policy.** Who holds the secret master seed and its backup; whether held-out sets may use a private
    catalogue extension (new decoys and fault classes) that the public repository lacks; the reveal date.
11. **Changes in files that are not mine** (owners to schedule): runner whitelist additions (D.3); the validation
    framework walking trees (probably done in the working tree, [E2]); the framework's pinned compose bytes if the
    sandbox verifier needs a `size=` tmpfs; `families/__init__.py` registration of 24 names; METRICS.md generic
    identification names for non-flag categories.
12. **Review resources.** Independent reviewers per unit (about 14), ideally a different model per author; the
    owner's human time: the template pass after M1 or M2, about one hour per category and per domain (T14, B03).
13. **Claims.** Accept the "supports / does not support" table of G.3 as the limit of what the MCB may be said to show,
    and the "exploratory, not evidence about frontier models" wording for every local-model result.
14. **Paid pilot.** The $17 pilot is not planned here. Its composition (which cells, which tiers) should wait for
    [E6] and [E8]; at T1 a trial uses about 111k input tokens [D] and T2 and T3 will use more.
