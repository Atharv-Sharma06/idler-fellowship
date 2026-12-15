# CascadeBench

CascadeBench is a benchmark, built on the Harbor evaluation framework (the Python package `harbor`, pinned at
0.28.0; notes in [docs/harbor/](docs/harbor/)), of one narrow question: when an AI research agent is told that
evidence behind a finished computational workflow was wrong, does it update every artifact that depends on that
evidence, and leave everything else alone? The workflow is executable (data, analysis code, statistics, a figure, written
conclusions), and the answer is scored by deterministic code that parses the agent's files into facts. No
language model judges anything.

The behaviour measured is called **correction propagation with preservation**. The project's specification
calls the project "downstream epistemic corrigibility"; that term is kept only as the defined motivation of the
programme (the owner's checklist answer E of 2026-12-13, a delegated acceptance of the assistant's recommendation,
`docs/HUMAN_REVIEW_SIGNOFF.md`), and the documents explain why they use the descriptive name
([docs/METHODOLOGY.md](docs/METHODOLOGY.md) section 1).

## What this project is not

- It is **not a measure of corrigibility** in the safety sense. The correction is authoritative and instructed;
  no willingness to accept or resist it is tested.
- It is **not a ranking of models** and has produced no result about any paid or frontier model.
- It is **not validated on real data or real workflows**. The data are synthetic.
- It **does not claim that the idea, the metrics or the name are new**
  ([docs/research/related_work.md](docs/research/related_work.md) Part 3).
- It is **not complete**: 24 environments are planned, two frozen task families and one engine cell (two tiers) exist, and the
  engine that would build the rest is still being written.

## Status on 2026-12-08

| Part | State |
| --- | --- |
| Easy anchor family `fertilizer-measurements` 1.2.0 | built; reviewed by AI agents; passed by a small free local model almost every time (a ceiling effect) |
| Graded family `fertilizer-pipeline` 1.0.0 | built; reviewed by AI agents; a 130-line regex policy solves all of a 36-instance sample |
| Engine for 24 cells (3 domains x 8 correction categories x 3 difficulty tiers) | milestones M1 and M4 built: the engine and its first cell `cascade-c1d1` (invalid measurements, growth data, tiers T1 and T2). 1.1.1 was committed and passes every free acceptance gate on both trios; its independent review (`docs/reviews/engine_m4_review.md`) said to hold the pilot: a data-only reader recovered the fault in 91% of the corrections, the rules for hand-maintained results disagreed, and the scorer accepted some malformed charts. Version 1.2.0 (`docs/ENGINE.md` section 15) fixed those engine findings (D-19, D-20); its independent review (`docs/reviews/engine_m4b_review.md`) found the data-only leak closed at the tested scale (best blind detector 36.1% of T1 and 35.0% of T2 target sets against the 50% gate) and asked to hold the pilot for ten smaller findings. Version 1.3.0 (`docs/ENGINE.md` section 16, D-21 to D-23) fixed them; its independent review (`docs/reviews/engine_m4c_review.md`) said to proceed after eight smaller fixes. Version 1.4.0 (`docs/ENGINE.md` section 17, D-24 to D-26) makes them; an independent check of 1.4.0 found further gaps in the figure rules, the line-ending wording, the launch preflight and the validation gate T04c, and 1.4.0 was amended for them before it was committed (section 17.6); the amended 1.4.0 passes every automatic gate in Docker on a T1 and a T2 trio; the owner's review steps were answered on 2026-12-14 (delegated, `docs/HUMAN_REVIEW_SIGNOFF.md`); the paid pilot (Haiku 5.5, 108 trials, `docs/PREREGISTRATION.md`) waits for its freeze and canary; tier T3 and the other 23 cells are design only |
| Acceptance gates | 75 in the catalogue; 56 automatic ones implemented (B06 to B09 on 2026-12-08); paid and human ones never run |
| Spend-bounding gateway and budget ledger | built and reviewed against a fake provider; no real provider has ever been contacted |
| Paid pilot (hard ceiling 17 US dollars) | not run; the preregistration's numbers are approved (checklist answer G) but not frozen; how the money is spent and what the pilot may claim were accepted on 2026-12-13 by delegation (checklist answers I and H, `docs/HUMAN_REVIEW_SIGNOFF.md`); on 2026-12-15 the dearer model was dropped before the freeze, so the pilot is one paid model, Claude Haiku 5.5, on 36 tasks with 3 attempts each (`docs/PREREGISTRATION.md` 2.4) |
| Human review | none; every builder and reviewer so far was an AI agent |

The families, kits, runner, gateway, validation gates and documents described here are committed to this
repository (`git log` shows when); the non-Docker test suite passes on a clean checkout of the commit that
introduced them (6,014 passed, 2 skipped, 11 expected failures that record open review findings). No git tag exists
and nothing is frozen. How to reproduce what exists is in [docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md); the
limits of what any result could show are in [docs/THREATS_TO_VALIDITY.md](docs/THREATS_TO_VALIDITY.md).

## Repository layout

```
src/cascadebench/
  generate/     task generation: framework, families/ (anchor, pipeline, kits, toy), engine/, scenarios/, corrections/, cells/
  validation/   the acceptance gates (python -m cascadebench.validation, cb validate)
  runner/       experiment runner: batches, journal, resume, retries, paid-route rails
  harbor/       the Harbor layer: launching, reading trials, the errored-trial policy
  budget/       the budget ledger         gateway/   the spend-bounding gateway
  stats/        statistics                cli/       the `cb` command and the pair-level analysis
  profiling/    concurrency profiler      isolation.py, hardware.py, seeds.py, hashing.py
tests/          unit, review and Docker tests, one directory per package
configs/        default settings, experiment specs, price table, preregistration template
controls/       negative controls for the smoke task      tasks/   smoke and profiling tasks
scripts/        shell environment, diagnostics, local-model relay, pilot preflight
docs/           all documentation; start with docs/INDEX.md
```

## Quick start

CascadeBench was built and run on one Windows 11 workstation through WSL2 (Ubuntu) and Docker Desktop. Nothing
else has been tried. Commands are for a WSL2 shell, in a checkout on the Linux file system.

```bash
source scripts/env.sh        # puts uv and the virtualenv on PATH; turns Harbor telemetry off
uv sync                      # installs CPython 3.13 and the locked dependencies (Harbor 0.28.0)
cb doctor                    # Docker, pinned Harbor, shell variables, free space, leftovers
cb generate generate --family fertilizer-measurements --seed-name try --seed 20261210 --public \
    --indices 0-1 --out .scratch/try                 # a correction task and its matched control
cb generate verify .scratch/try/manifest.json --out-root .scratch/try
```

Every command is free unless its help says otherwise. Installing, the full command reference and what to expect
are in [docs/SETUP.md](docs/SETUP.md), [docs/CLI.md](docs/CLI.md) and
[docs/REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md).

## Documentation map

[docs/INDEX.md](docs/INDEX.md) lists every file in `docs/` with its audience and status. By purpose:

**Specification and decisions**
- [RESEARCH_SPECIFICATION.md](docs/RESEARCH_SPECIFICATION.md): the binding specification.
- [DECISIONS.md](docs/DECISIONS.md): what was decided, by whom, and what is the owner's.
- [HUMAN_REVIEW_CHECKLIST.md](docs/HUMAN_REVIEW_CHECKLIST.md) and [OWNER_SETUP.md](docs/OWNER_SETUP.md): what a person must do.

**Design**
- [METHODOLOGY.md](docs/METHODOLOGY.md): the benchmark's method, with what is built and what is planned.
- [EXPANSION_PLAN.md](docs/EXPANSION_PLAN.md), [ENGINE_DESIGN.md](docs/ENGINE_DESIGN.md): the 24-cell grid and the engine.
- [FIRST_ENVIRONMENT.md](docs/FIRST_ENVIRONMENT.md), [PIPELINE_ENVIRONMENT.md](docs/PIPELINE_ENVIRONMENT.md): the two families.
- [SANDBOX.md](docs/SANDBOX.md), [GENERATION.md](docs/GENERATION.md): scoring agent-written code; deterministic generation.

**Methods and metrics**
- [METRICS.md](docs/METRICS.md): the eleven metrics, exactly. [STATISTICS.md](docs/STATISTICS.md): the analysis.
- [ERROR_POLICY.md](docs/ERROR_POLICY.md): infrastructure failures versus agent failures.
- [PREREGISTRATION.md](docs/PREREGISTRATION.md): the pilot's draft preregistration.

**Validation, reviews and limits**
- [VALIDATION.md](docs/VALIDATION.md): the gates and the acceptance matrix; [validation/](docs/validation/): reports.
- [reviews/](docs/reviews/): the independent reviews and their findings.
- [THREATS_TO_VALIDITY.md](docs/THREATS_TO_VALIDITY.md): threats, evidence, what is left.

**Running and budget**
- [SETUP.md](docs/SETUP.md), [CLI.md](docs/CLI.md), [RUNNER.md](docs/RUNNER.md), [REPRODUCIBILITY.md](docs/REPRODUCIBILITY.md).
- [ISOLATION.md](docs/ISOLATION.md), [GATEWAY.md](docs/GATEWAY.md), [PILOT_RUNBOOK.md](docs/PILOT_RUNBOOK.md): network and spend control.
- [LOCAL_MODELS.md](docs/LOCAL_MODELS.md), [PROFILING.md](docs/PROFILING.md), [HARDWARE.md](docs/HARDWARE.md), [harbor/](docs/harbor/): local models, concurrency, hardware, Harbor 0.28.0 notes.

**Research and literature**
- [research/related_work.md](docs/research/related_work.md) and [related_work.bib](docs/research/related_work.bib): the literature search and a conservative positioning.
- [research/benchmark_rigor.md](docs/research/benchmark_rigor.md), [research/eval_statistics.md](docs/research/eval_statistics.md), [research/api_costs.md](docs/research/api_costs.md).

## What is deliberately not published

The generator, the scorers and the oracle writers are public, so every instance made from a public seed can be
regenerated with its answer. Some things are kept out of the repository on purpose and must never be committed:

- **Held-out seeds** and any run folder that contains a held-out answer, never before the held-out set is revealed;
  the pilot uses public seeds only (the owner's checklist answer J of 2026-12-13, a delegated acceptance of the
  assistant's recommendation). No held-out set exists yet.
- **API keys and the experiment key file.** The pilot's key exists since 2026-12-13 and lives outside the
  repository, in the owner's private configuration folder (mode 600); it has not been used.
- **The budget ledger** (it holds the owner's name and approval texts), gateway tokens and request logs.
- **Raw transcripts** of paid runs and model weights.

`.gitignore` covers these. Result reports must say which seeds were public.

## Licence

The owner has not chosen a licence yet ([docs/DECISIONS.md](docs/DECISIONS.md) item O-2), and there is no
`LICENSE` file; that document notes that without one all rights are reserved. `pyproject.toml` carries the
package-metadata field `license = "Apache-2.0"`, which disagrees with the decision log; this README does not
settle that. Do not read either as a grant.
