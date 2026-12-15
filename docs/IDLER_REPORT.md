# CascadeBench: pilot-project report (Idler Fellowship)

Report date: 2026-12-13. Written against commit `344e13f`; the passages on the cell's version, the engine's later
reviews, the owner's setup and the pilot's plan were brought up to date on 2026-12-15, before the paid pilot. Author of
record: `[owner]`.

**About this report.** The specification asks for an "Idler Fellowship pilot project report"
(`docs/RESEARCH_SPECIFICATION.md` section 11). No description of the fellowship's required format was available when
this was written, so this is a plain pilot-project report. If the fellowship has a template, the content can be moved
into it.

**Who did the work.** The code and the documents, including this report, were written by AI agents under the owner's
direction. Every review so far was done by other AI agents. No human has reviewed any part of it
(`docs/METHODOLOGY.md` section 0; `docs/HUMAN_REVIEW_CHECKLIST.md`).

Every number below comes from a committed file or from a command run on 2026-12-13; the source is in parentheses. The
numbers in the passages brought up to date on 2026-12-15 come from the files named there, as they stood that day.

## 1. What the project set out to do

The question comes from the owner's specification. When an AI research agent learns that evidence behind a finished
computational workflow was wrong, does it update every file that depends on that evidence, and leave everything else
alone (`docs/RESEARCH_SPECIFICATION.md` section 1)?

The plan had four parts (`docs/RESEARCH_SPECIFICATION.md` sections 2 to 12):

- build a first environment: a synthetic plant-growth experiment with data, analysis code, statistics, a figure and
  written conclusions, plus a correction and hidden tests;
- grow it to 24 environments across eight kinds of correction, each with a matched case in which nothing is wrong;
- score everything with deterministic code, not with a language model acting as judge;
- run a small paid pilot under a hard ceiling of 17 US dollars, only after the free checks pass.

The specification also says what not to do: no fabricated results, citations, novelty claims or completed work
(section 11), and no treating passing infrastructure tests as proof that the science is valid (section 12).

The project's documents call the measured behaviour "correction propagation with preservation". The specification
calls the project "downstream epistemic corrigibility"; that term is kept only as the defined motivation of the
programme. The owner settled this on 2026-12-13 by answering "do whatever you recommend" to the assistant's
recommendation (checklist item E, recorded as a delegated yes in `docs/HUMAN_REVIEW_SIGNOFF.md`; the owner did not
read the review's reasoning; decision O-3). The benchmark does not test corrigibility in the safety sense: the
correction is given and is always valid, so no willingness to accept or resist it is measured
(`docs/THREATS_TO_VALIDITY.md` C1).

## 2. What was built

**Size of the work** (commands run on 2026-12-13):

| Item | Count | Source |
| --- | --- | --- |
| Commits | 18, the first on 2026-12-07 | `git log --oneline \| wc -l`; `git log --reverse` |
| Tracked files | 770 | `git ls-files \| wc -l` |
| Python source files under `src/` | 198 files, 90,492 lines | `git ls-files 'src/*.py'` with `wc -l` |
| Python test files under `tests/` | 318 files, 97,172 lines | `git ls-files 'tests/*.py'` with `wc -l` |
| Tests collected | 8,665 (8,457 outside the Docker marker) | `pytest --collect-only -q` |
| Markdown documents under `docs/` | 69 files, about 521,000 words | `git ls-files 'docs/*.md'` with `wc -w` |
| Acceptance gates in the catalogue | 75: 56 automatic and implemented, 7 automatic and not implemented, 6 need money, 6 need a person | `python -m cascadebench.validation catalogue` |
| Written reviews | 12 files in `docs/reviews/` | `git ls-files` |
| Git tags | 0 | `git tag -l` |

Line counts include blank lines and comments. The last full run of the non-Docker test suite that is on record gave
8,443 passed, 2 skipped, 12 expected failures and 0 failed (`docs/ENGINE.md` section 15.4). That run was not repeated
for this report.

**The parts, in plain words:**

- **Two early task families**, `fertilizer-measurements` and `fertilizer-pipeline`. Both turned out to be too easy: a
  free local model passed almost every trial and a short regex script passed the second family's whole sample
  (`docs/METHODOLOGY.md` sections 3.3 and 10). They are now frozen calibration rows (`docs/DECISIONS.md` D-03, D-05).
- **A generation engine** meant to produce a grid of 24 cells (3 data domains by 8 kinds of correction, each at three
  difficulty tiers), and its first cell, `cascade-c1d1` (version 1.4.0, committed 2026-12-13, named the pilot's cell on
  2026-12-14): invalid measurements in a plant-growth experiment, at tiers T1 and T2 (`docs/ENGINE.md` sections 1 and
  17; `docs/HUMAN_REVIEW_SIGNOFF.md`, sign-off K). Each pair of tasks comes in three versions from one
  random draw: a correction, a control with the same files where nothing should change, and a clean instance
  (`docs/ENGINE.md` section 3).
- **Tier T2** adds large data files (300 to 3,000 rows), scripts that silently reuse an old cached result unless told to
  refresh, and one or two files that state results but are missing from the published dependency graph. The agent has
  to find those files itself (`docs/ENGINE.md` section 12; decision D-19).
- **A scorer** that turns every file into typed facts and compares them with facts computed exactly from a hidden
  reference. Reward is 1 only if every file is exactly right. It writes the eleven metrics the specification asks for
  (`docs/METRICS.md` sections 3 to 5).
- **A runner, an errored-trial policy, a statistics package**, and a **spend-bounding gateway** for paid runs
  (`docs/RUNNER.md`, `docs/ERROR_POLICY.md`, `docs/STATISTICS.md`, `docs/GATEWAY.md`).
- **Documents**, from the methodology and a draft preregistration to a literature note and a draft paper
  (`docs/INDEX.md`; `docs/paper/DRAFT.md`).

## 3. What the independent reviews found, and what changed

Ten of the twelve reviews were written by an agent that had not built the unit; two by an agent that also built or fixed
it (`docs/INDEX.md`). The reviews changed the work more than any other input. The main ones:

- **Runner and budget** (2026-12-05): three critical defects, all fixed. One would have let an unattributed paid trial
  release its money reservation and be paid for again on resume (`docs/reviews/runner_budget_review.md`).
- **Statistics and validation** (2026-12-05): one critical defect fixed, one reported and still open: gate T06b can pass
  when no tamper trial produced a reward (`docs/reviews/stats_validation_review.md`).
- **Gateway, two reviews** (2026-12-07 and 2026-12-08): no critical defect; five major defects fixed after the first. The
  second found no path for requests through the gateway to book more than 17 dollars in the pilot's setup, under stated
  conditions about how the provider behaves. It also found a settings defect that would have made every paid trial fail
  at no cost; that was fixed (`docs/GATEWAY.md` section 16.3; `docs/DECISIONS.md` D-16).
- **The two early families**: a validity review judged the first fit only as a health check (`docs/METHODOLOGY.md`
  section 8.2). In the second, the sensor log gave away the answer in 600 of 600 correction tasks and a 130-line regex
  script passed all 36 sampled tasks (`docs/reviews/pipeline_final_review.md`). These findings are why the engine and
  the tiers exist.
- **First engine review** (version 1.0.0): 16 findings, 5 of them critical. A scan of the data found the faulty readings
  in 319 of 320 correction tasks without reading the review (`docs/ENGINE.md` section 13).
- **Second engine review** (version 1.1.0, 2026-12-08): one critical, seven major and three minor findings, and the
  verdict "hold the scientific pilot at T1 and T2" (`docs/reviews/engine_m4_review.md`).

The second engine review is the most instructive. The first fix had added two look-alike windows of readings so that the
data alone could not show which one was faulty. The reviewer showed that the faulty window was still generated under
extra conditions the look-alikes did not have. A reader of the three data files recovered the faulty readings in 92.0%
(T1) and 90.7% (T2) of correction tasks without opening the review. The builder's own checks had missed this because they
asked a narrower question.

Version 1.2.0 answered with decision D-20. All three windows are now drawn by the same procedure under the same
conditions, and the faulty one is picked afterwards by a random draw that reads nothing of the data. The data files are
then identical whichever window is the fault, so a data-only reader can be right about one time in three at best
(`docs/ENGINE.md` section 15.1). The reviewer's own strongest data reader now solves 21.0% (T1) and 23.3% (T2) of a fresh
sample (`docs/ENGINE.md` section 15.1).

One weakness is stated openly. The reviewer's test for its strongest reader now passes because that reader gives up: it
expects exactly one unexplained log entry and now finds three. That pass is hollow. The real evidence is a separate
statistical test of 63 features over 2,000 generated plans per tier, and the engine's own scan, which solves 33.6% (T1)
and 33.5% (T2) of corrections, close to the one in three the design predicts (`docs/ENGINE.md` section 15.1).

The same review also audited the free local-model calibration of 1.1.0. Twelve of its 13 failures came from one place: a
block of results in the README that the model never updated. Two rules in the task text also disagreed about which files
had to change. That led to decision D-19 (one stated rule, and each kind of hidden file present equally often) and to a
new, balanced calibration (`docs/reviews/engine_m4_review.md`; `docs/DECISIONS.md` D-19).

The 1.2.0 fixes were then reviewed independently, on 2026-12-13 (`docs/reviews/engine_m4b_review.md`, of commit
`c4cfe52`). That review judged the data-only leak closed at the tested scale: its best blind detectors identified the
exact set of faulty readings in 36.06% (T1) and 35.00% (T2) of corrections, both 95% intervals below the 50% limit. It
also made ten further findings (M4b-01 to M4b-10), fixed in version 1.3.0 (`docs/ENGINE.md` section 16). Another
independent review read 1.3.0 the same day (`docs/reviews/engine_m4c_review.md`); its eight findings (M4c-01 to M4c-08)
are fixed or answered in 1.4.0. Version 1.4.0 had an independent check of those fixes, not a full review
(`docs/ENGINE.md` section 17.6). These two reviews are later than commit `344e13f`, so the review counts of sections 2
and 3 do not include them.

## 4. The money

**Nothing has been spent on any paid model API.** No real provider has been contacted, no paid call has been made and
no budget ledger exists yet (`README.md`, status table; `docs/GATEWAY.md` header). The owner's setup
(`docs/OWNER_SETUP.md`; `docs/PILOT_RUNBOOK.md` phase 1) was carried out on 2026-12-13. The owner's attestation,
`ledger/console-record.txt` (git-ignored; it holds no secret), records a dedicated workspace with a monthly spend limit
of 17 US dollars and auto-reload off, the Start rate-limit tier, and an experiment key handed over through the private
card and stored at mode 600 on the Linux filesystem.

The specification authorises a hard total of **17 US dollars** for the paid pilot, out of 200 dollars of credits. The
other 183 dollars are not authorised. If the ceiling cannot be shown to hold, the pilot is not to run
(`docs/RESEARCH_SPECIFICATION.md` section 10).

How the 17 dollars is bounded (`docs/GATEWAY.md` sections 1 and 12; `docs/PREREGISTRATION.md` section 12):

1. Every paid request must pass through a local gateway that holds the key. Before forwarding a request it reserves the
   worst-case cost on a hash-chained ledger, and it refuses anything it cannot price. Recorded spend plus open
   reservations may never exceed the ceiling.
2. A per-trial cap and the runner's budget gate add further limits.
3. The provider account has a dedicated workspace with a spend limit of 17 dollars and auto-reload off (by the owner's
   attestation of 2026-12-13). This is the backstop that does not depend on the project's own code.
4. The plan's upper cost must be at most 15 dollars, so that a small supervised test run (the canary), a reserve for
   retries and a margin fit under 17. The upper cost is the "upper total" of the gateway's estimate for the frozen plan:
   every trial at a pessimistic token profile, plus 30% re-runs. If it is above 15, or the estimate says the plan is at
   risk, the plan is cut in a fixed order before the freeze, never after.

How the 17 dollars is to be spent was decided on 2026-12-13 by the owner's checklist answer I, a delegated acceptance of
the assistant's recommendation (the owner answered "do whatever you recommend" and did not read the review's reasoning;
`docs/HUMAN_REVIEW_SIGNOFF.md`). First a free local run; then the cheap model on the whole design (cell `cascade-c1d1`,
tiers T1 and T2, all three arms, 3 attempts); the dearer model only on a small subset sized from the canary's measured
cost; a reserve for retries. The money is bounded by the gateway and the provider's limit, not by this choice.

On 2026-12-15, before the freeze, the dearer model was dropped (the assistant's decision under the owner's delegation;
`docs/PREREGISTRATION.md` sections 2.4 and 12; `docs/DECISIONS.md` O-1). The pilot runs one paid model, Claude Haiku 5.5,
on the whole design: 36 tasks, 3 attempts each, 108 paid trials. The reasons: by arithmetic on a local token profile,
even the smallest subset of the dearer model that keeps the preregistration's floors left too little room beside it
under the 15-dollar sizing rule (the gateway's estimate is the check, `docs/PREREGISTRATION.md` 2.4), and the runner
runs every condition on every task of one experiment, so a subset for one model could not be expressed. Comparing
models was never claimable at this size, so what the pilot is for is unchanged.

All of this has been tested only against a fake provider. How the real provider counts tokens, reports usage and enforces
its limit is unknown until the canary (`docs/THREATS_TO_VALIDITY.md` O1). The provider's limit resets on the first of the
month, so the canary must start by about 27 December 2026 or the pilot moves to January (`docs/PILOT_RUNBOOK.md`,
calendar note).

Runs with the free local model cost nothing in API fees (`docs/METHODOLOGY.md` section 10).

## 5. What is done

- The first cell, `cascade-c1d1`, at tiers T1 and T2: 1.2.0 committed on 2026-12-13 (commit `c4cfe52`); 1.3.0 and 1.4.0
  followed two independent reviews, and 1.4.0 (commit `4bf72bc`) was named the pilot's cell at commit `bf11d3c` by sign-off K (`docs/ENGINE.md`
  sections 16 and 17).
- The automatic acceptance gates, including the Docker ones, give `pass-auto0` on all six instances of a T1 and a T2 trio
  (`docs/ENGINE.md` section 1). That verdict means "the automatic gates passed"; it is not acceptance, and it says nothing
  about scientific validity (`docs/METHODOLOGY.md` section 8.1).
- Free scripted agents give a scale: a do-nothing agent fails every correction; a script that only reads the instructions
  passes every T1 correction and no T2 correction (`docs/ENGINE.md` section 12.6).
- A calibration with one free, quantised local model at one attempt per task (84 trials). It passed 12 of 12 T1
  corrections, 36 of 36 T2 controls and 26 of 36 T2 corrections (72.2%; 95% interval 55.8% to 84.3%). Most failures were
  a missed README results block (`docs/ENGINE.md` section 14.2). **This is an engineering proxy. It says nothing about any
  paid or frontier model.**
- The gateway, the ledger, the preregistration (DRAFT 0.3 of 2026-12-15, to be frozen by a tag), the pilot runbook and the owner's setup page
  (`docs/PREREGISTRATION.md`; `docs/PILOT_RUNBOOK.md`; `docs/OWNER_SETUP.md`). The owner's setup in the provider's
  Console was carried out on 2026-12-13 (section 4); the ledger commands have not been typed.
- Drafts of the paper and of this report.

## 6. What is not done

- **The paid pilot.** Not run. The preregistration is a draft and binds nothing until a freeze tag exists; no tag exists
  (`docs/PREREGISTRATION.md` header; `git tag -l`). When it runs, it may claim only that a model can apply a stated
  correction and that it leaves the workflow alone when nothing is wrong; no ranking, no "more corrigible than", no
  difficulty scaling and no "saturated" (checklist answer H, a delegated yes of 2026-12-13 to the assistant's
  recommendation; `docs/HUMAN_REVIEW_SIGNOFF.md`).
- **An unaided human check.** The owner's checklist (about 105 minutes, rewritten on 2026-12-13 for this cell) is
  answered only by delegation: its decisions E to J (2026-12-13) and the look at a real pair and the sign-off, A to D
  and K (2026-12-14), are delegated yes answers to the assistant's recommendations, and the owner did not read the
  review's reasoning. The owner ran items 1 to 3 by hand (the T1 correction to reward 1, following commands from the
  chat); items 4 and 5, the T2 contract and the clean instance, were run and judged by the assistant alone
  (`docs/HUMAN_REVIEW_SIGNOFF.md`). The six human gates have never run (gate catalogue).
- **A further independent review.** Versions 1.2.0 and 1.3.0 had independent reviews (`docs/reviews/engine_m4b_review.md`,
  `docs/reviews/engine_m4c_review.md`) and 1.4.0 an independent check (`docs/ENGINE.md` section 17.6); no reviewer has
  read 1.4.0 as a whole since.
- **The other 23 cells.** They are design only (`README.md`, status table). The specification's target of 24 environments
  is far off; the decision log's interim target is a 12-cell minimum (`docs/DECISIONS.md` D-01).
- **Tier T3** (two interacting corrections, a bug in a shipped script, results that need recalculation). Design only.
- **A held-out task set.** None exists; the pilot uses public seeds only, and held-out seeds and any run folder holding a
  held-out answer file are never published before the held-out set is revealed (checklist answer J, 2026-12-13, a
  delegated acceptance of the assistant's recommendation; the rest of `docs/DECISIONS.md` D-10 is open).
- **Seven automatic gates** are not implemented, and the six paid gates have never run (gate catalogue).

## 7. Risks

- **T2 may be too easy for strong models.** A script that searches the files for old numbers passes about 92% of T2
  corrections, and the local model's pass rate rose from 45.8% to 72.2% once the rule was stated in one place
  (`docs/ENGINE.md` sections 12.6 and 14.2). A paid model may pass nearly everything, which would leave the pilot little
  to say.
- **Few corrections change a conclusion.** About one in seven. Raising that share would break the protection against
  data-only guessing (`docs/ENGINE.md` section 15.1).
- **Shared blind spots.** Builders and reviewers are all AI agents and may share misreadings of the same written rules
  (`docs/THREATS_TO_VALIDITY.md` C8 and I9).
- **Narrow scope.** Synthetic data, one domain, one kind of correction, one agent harness, one machine
  (`docs/THREATS_TO_VALIDITY.md` E1, E2, E4).
- **Money.** The ceiling is a design that has never met the real provider. The provider-side limit is the last backstop
  (`docs/THREATS_TO_VALIDITY.md` O1).
- **Public repository.** Every public task can be regenerated with its answer, and a mistaken commit of a key or ledger
  cannot be undone for people who already pulled it (`docs/THREATS_TO_VALIDITY.md` E3 and O2).
- **No licence.** There is no `LICENSE` file, while `pyproject.toml` carries an Apache-2.0 field that the owner did not
  choose (`docs/DECISIONS.md` O-2).

## 8. What the owner decides next

Only the owner can take these decisions (`docs/DECISIONS.md` section 3). On 2026-12-13 the owner answered checklist items
E to J, which settle O-1, O-3 and O-4, with "do whatever you recommend": delegated acceptances of the assistant's
recommendations, recorded in `docs/HUMAN_REVIEW_SIGNOFF.md`; the owner did not read the review's reasoning. O-2 and O-5
to O-7 are open:

| ID | Decision | Recommendation on record, or answer |
| --- | --- | --- |
| O-1 | Which paid models, if any, are in the pilot | answered 2026-12-13 by delegation (checklist I): a free local run first, the cheap model on the whole design, the dearer model only on a small subset sized from the canary's measured cost, a reserve for retries; the recommendation names Haiku 5.5 and Sonnet 5.5. Amended 2026-12-15 before the freeze: one paid model, Haiku 5.5; the dearer model dropped (section 4) |
| O-2 | Licence of the public repository | none made; remove the metadata field or add the matching licence file |
| O-3 | Construct name | answered 2026-12-13 by delegation (checklist E): "correction propagation with preservation"; the specification's term stays as motivation (section 1) |
| O-4 | The preregistration numbers marked as the owner's | answered 2026-12-13 by delegation (checklist G): the defaults in `configs/prereg/pilot-v1.toml` approved as proposed; they bind only once frozen |
| O-5 | Credentials and money: a dedicated key and workspace with a 17-dollar limit, and typing the ledger commands | `docs/OWNER_SETUP.md`; the workspace, the limit and the key were set up on 2026-12-13 (section 4); the ledger commands are not typed yet |
| O-6 | Human checks: a hand run of one task and the checklist | `docs/HUMAN_REVIEW_CHECKLIST.md` |
| O-7 | Whether to push after each validated milestone | already authorised for validated work |

Also the owner's (`docs/DECISIONS.md` section 2): the pilot's composition (D-14), answered on 2026-12-13 by checklist
answer I as above; and the held-out policy (D-10), whose part for the pilot (public seeds only; no held-out seed or
held-out run folder published before the reveal) was answered the same day by checklist answer J, also by delegation.
The rest of D-10 (who holds a secret master seed, a private catalogue, the reveal date) is open.

What is already behind the project: the independent reviews of versions 1.2.0 and 1.3.0 and the check of 1.4.0
(section 3); the owner's checklist, answered by delegation (decisions E to J on 2026-12-13; the look at a real pair, A
to D, and the sign-off K on 2026-12-14, after the owner ran items 1 to 3); the owner's Console setup (2026-12-13,
section 4). The order from here, as of 2026-12-15 (`docs/PREREGISTRATION.md` section 0; `docs/PILOT_RUNBOOK.md`): the
free local dress rehearsal of the pilot's 36 tasks, started on 2026-12-15, which gives the token profile and the
priced estimate; then the freeze of the preregistration (the tag `prereg-pilot-1`); then the supervised canary, one
short paid trial that tests the paid route; and only then, if the preflight passes and the calendar allows, the pilot
within 17 dollars.

## 9. What can be said today

The project has built a benchmark design with deterministic scoring, matched controls, one working cell at two tiers, a
spend-bounding route for paid runs, and a documented record of reviews that found serious defects and of the fixes. It has
no paid result, no ranking of models, no evidence about frontier models, and no validation on real data or by a human.
Whether the benchmark measures what it is meant to measure is not yet known.
