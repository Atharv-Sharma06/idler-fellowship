# Validation reports

Reports written by `python -m cascadebench.validation` (see `docs/VALIDATION.md`
for the gate catalogue, the verdicts and the open decisions). Each report is a
Markdown page and a JSON file with the same data. `ladder-pilot-1.json` is not
such a report: it is the output of a script, not of the validation package
(section "The scripted policies on the instances of pilot-1").

| Report | Subject | Verdict |
| --- | --- | --- |
| [`hello-smoke.md`](hello-smoke.md) / `hello-smoke.json` | `tasks/smoke/hello-smoke` 1.1.0, every task gate | `pass-auto0` |
| [`smoke-set.md`](smoke-set.md) / `smoke-set.json` | the set `{hello-smoke}`, every benchmark gate | `pass-auto0` |

Regenerate (cached results are reused for an unchanged task; `--no-cache`
forces fresh Harbor runs):

```bash
source scripts/env.sh
python -m cascadebench.validation task tasks/smoke/hello-smoke --docker --report-dir docs/validation
python -m cascadebench.validation benchmark tasks/smoke/hello-smoke --with-task-gates --docker \
    --report-dir docs/validation --report-stem smoke-set
```

## Shakedown of the first real environment (2026-12-07)

**Shakedown, family may still change.** These reports ran the complete zero-cost suite, Docker
gates included, on instances of the `fertilizer-measurements` family while the family could still
change. They are not the final validation run, no digest in them is final, and a passing gate is
evidence about the infrastructure and the verifier, never about the scientific validity of the
tasks. Only the free `oracle` and `nop` agents ran (repeats 3, at most two trials at once, job
prefix `gates2`, no cache). Gate counts per report: 43 task gates (38 automatic), 16 set gates.

| Report | Subject | Verdict | pass / fail / n.a. / not run | Failing gates |
| --- | --- | --- | --- | --- |
| [`fertilizer-0-9be719e3.md`](fertilizer-0-9be719e3.md) | correction task, version 1.1.0, public seed `gates2-shakedown` | `pass-auto0` | 38 / 0 / 0 / 5 | none |
| [`fertilizer-1-9be719e3.md`](fertilizer-1-9be719e3.md) | its matched control | `pass-auto0` | 36 / 0 / 2 / 5 | none |
| [`fertilizer-v110-set.md`](fertilizer-v110-set.md) | that pair, benchmark gates | `pass-auto0` | 6 / 0 / 0 / 10 | none |
| [`fertilizer-0-d66a8cec.md`](fertilizer-0-d66a8cec.md) | correction task of the development set, version 1.0.0 | `fail` | 35 / 3 / 0 / 5 | T11a, T16a, T17 |
| [`fertilizer-1-7eb99782.md`](fertilizer-1-7eb99782.md) | its control | `fail` | 33 / 3 / 2 / 5 | T11a, T16a, T17 |
| [`fertilizer-dev-set.md`](fertilizer-dev-set.md) | the development pair, benchmark gates | `fail` | 5 / 1 / 0 / 10 | B02c (the task failures) |

Why the development pair fails (family 1.0.0; all three are addressed by 1.1.0): T11a, the
verifier writes its reward from a Python heredoc, which the static shell reader cannot see (a
documented limit of the gate, not a missing reward); T16a, nine workspace files in the build
context are not digest-checked (true positive); T17, the manifest needs family 1.0.0 and the code
is at 1.1.0, so the instances cannot be regenerated (true positive).
`not_run` is five gates per task that need money or a person (T09d, T10b, T12, T13, T14) and ten
set gates (human, paid, or not implemented). `not_applicable` on the control is T04b and T06b
(its solution changes nothing). The per-gate numbers, the reading of each failure and the
commands that reproduce the 1.1.0 reports are in `docs/VALIDATION.md` section 9.2; the review of the gate
code that produced them is [`gates2_review.md`](gates2_review.md). The first run of the dev
reports (before decision 13, the canary exemption for the generation framework's isolation
overlay) also failed T15a; the reports here are from the rerun. The two `*-set` reports were
evaluated once more over the stored task reports with the final gate code, which records
repository-relative paths in the evidence of B02b (it used to record the checkout's absolute
path); the task reports are the Docker runs themselves and were not touched.

## Second family and re-run of the first (gates3, 2026-12-08)

The third gate round: the host-level gates (T04b to T04d, T11b, T11c) walk workspaces with
sub-directories, T04e, T04f and T09e are new, and the second family (`fertilizer-pipeline`, 14 artifacts in
five directories) is validated for the first time with every free gate. Free agents only (`oracle`, `nop`),
repeats 3, two trials at a time, job prefix `gates3`, no cache. Details, the per-gate table and the reading of
every warning and failure are in `docs/VALIDATION.md` section 9.3; the instances are generated, not
committed (`cb generate generate --public`: the second family with `--family fertilizer-pipeline
--seed-name g3 --seed 20261212 --indices 0-5`, the first with `--family fertilizer --seed-name g3a --seed
20261213 --indices 0-1`; both made with the generation framework 1.1.0).

| Report | Subject | Verdict | pass / fail / n.a. / not run | Failing gates |
| --- | --- | --- | --- | --- |
| [`pipeline-0-7a9053ed.md`](pipeline-0-7a9053ed.md) | second family (fertilizer-pipeline 1.0.0), correction task (depth 3, ids) | `pass-auto0` | 41 / 0 / 0 / 5 | none |
| [`pipeline-1-7a9053ed.md`](pipeline-1-7a9053ed.md) | its matched control | `pass-auto0` | 38 / 0 / 3 / 5 | none |
| [`pipeline-pair-7a9053ed.md`](pipeline-pair-7a9053ed.md) | that pair, benchmark gates | `pass-auto0` | 6 / 0 / 0 / 10 | none |
| [`fertilizer-0-9a14b04d.md`](fertilizer-0-9a14b04d.md) | first family (fertilizer-measurements 1.2.0), correction task | `pass-auto0` | 41 / 0 / 0 / 5 | none |
| [`fertilizer-1-9a14b04d.md`](fertilizer-1-9a14b04d.md) | its matched control | `pass-auto0` | 38 / 0 / 3 / 5 | none |
| [`fertilizer-pair-9a14b04d.md`](fertilizer-pair-9a14b04d.md) | that pair, benchmark gates | `pass-auto0` | 6 / 0 / 0 / 10 | none |

Regenerate (the task directories and the controls come from `cb generate generate --out <root>`):

```bash
source scripts/env.sh
cb validate <root>/tasks/<correction task> <root>/tasks/<its control> --benchmark --repeats 3 \
    --concurrency 2 --job-prefix gates3 --no-cache --controls-dir <root>/controls \
    --report-dir docs/validation --report-stem <pair name>
```

`T09e` (collected artifacts and agent disk use bounded) passes: the isolation overlay of framework version
1.1.0 carries `ulimits: fsize` and `pids_limit`, so the container refuses the adversary's 1 GiB sparse file
(Harbor itself limits no disk, `docs/harbor/jobs.md` P11); it warns for a task that declares no file-size limit
and fails when a declared limit does not hold or `--set artifact_limits_enforced=true` is given. The set reports
show the benchmark gates; `B02c` there aggregates the task reports.

## The benchmark card gates and the environment record (card round, 2026-12-08)

The four benchmark gates that were "not implemented", B06 (held-out split and contamination plan), B07
(versioning and change control), B08 (reproducible environments, drift monitored) and B09 (standard run
protocol shipped), compare the benchmark card (`configs/benchmark/cascadebench.toml`) with the manifests, the
tasks, the changelog (`docs/CHANGELOG.md`), the golden pins, `uv.lock`, the Dockerfiles and the protocol files.
They are **consistency checks of a declaration with files**: a pass says that what the benchmark says about
itself agrees with what the repository holds, not that the declaration is a good one (`docs/VALIDATION.md`
section 5, "The benchmark card", and section 8 for what they cannot show).

| File | What it is |
| --- | --- |
| [`environment-fingerprint.json`](environment-fingerprint.json) | the committed drift record that B08 compares with the repository (the SHA-256 of `uv.lock`, the locked Harbor and LiteLLM versions, the base image digests and pinned packages the frozen families generate, the isolation overlay) and with the machine (Python, Harbor, LiteLLM, Docker, Compose, git, uv, the kernel release). Written on 2026-12-08 on the workstation; no user name, host name or path |
| [`card-gates-set.md`](card-gates-set.md) / `card-gates-set.json` | the set report of `cb validate --benchmark --static-only` over one correction task and its matched control of each frozen family: B06 to B09 pass, B02a, B02b and B04b pass, B02c, B04 and B05a are not run (no Docker gates were requested), the rest need a person, money or a decision. Verdict `incomplete`; `docs/VALIDATION.md` section 9.4 reads it |

Write the record again after a reviewed change of `uv.lock`, of a Dockerfile text or of the isolation overlay, and
check it before a pilot (exit status 0: agrees; 1: stale for the repository; 2: this machine has drifted):

```bash
source scripts/env.sh
python -m cascadebench.validation.fingerprint --write docs/validation/environment-fingerprint.json
python -m cascadebench.validation.fingerprint --check docs/validation/environment-fingerprint.json
```

Regenerate the set report (the pools are made again from the public seed, so the digests match unless the code
changed; the task reports of the same run go to the report directory too, keep only what you need):

```bash
source scripts/env.sh
SET=generated/card-gates-set
cb generate generate --family fertilizer-measurements --seed-name card-gates --seed 20261209 --public \
    --indices 0-1 --out $SET/anchor
cb generate generate --family fertilizer-pipeline --seed-name card-gates --seed 20261209 --public \
    --indices 0-1 --out $SET/pipeline
mkdir -p $SET/controls && cp -r $SET/anchor/controls/* $SET/pipeline/controls/* $SET/controls/
cb validate --benchmark --static-only --no-cache --controls-dir $SET/controls \
    --report-dir <dir> --report-stem card-gates-set $SET/anchor/tasks/* $SET/pipeline/tasks/*
```

## The scripted policies on the instances of pilot-1 (2026-12-15)

| File | What it is |
| --- | --- |
| [`ladder-pilot-1.json`](ladder-pilot-1.json) | the policy ladder of `cascade-c1d1` on the 36 instances of pilot-1: by tier, policy and arm, the number of the 6 instances that each scripted policy passes (`table`), and the reward of every arm of every pair (`per_pair`) |

This file is **not** a `cascadebench.validation` report: no gate ran, and it has no verdict. It is the output of
`scripts/engine_ladder.py`, which runs the scripted policies of `cascadebench.generate.engine.ladder` (P0 to P4:
`P0-nop`, `P1-rerun`, `P2-regex`, `P2-refresh`, `P3-log`, `P3-outlier`, `P3-window`, `P3-window+log`,
`P3-structural`, `P4-search`) on the instances of the public master seed `pilot-1` (value 20261215) and scores each
workspace with the shipped scorer. The pairs are those of the pilot: 0, 3, 6, 9, 12 and 15 at T1, and 1, 4, 7, 10, 13
and 16 at T2, three arms each (correction, control, clean). It is free and deterministic: no model and no Docker.
The seed is public, and the file holds the seed, the pair numbers, the counts and the rewards: no answer file and
nothing secret. It was written by

```bash
source scripts/env.sh
python scripts/engine_ladder.py --seed-name pilot-1 --master 20261215 \
    --pair-list 0,1,3,4,6,7,9,10,12,13,15,16 --out .scratch/pilot/ladder-pilot-1.json
```

and copied here unchanged. `docs/PREREGISTRATION.md` section 8 reads it (the ladder rows beside the paid model's rows,
and comparison (d) of section 5), and the freeze message hashes it under the role `ladder`, with
`scripts/engine_ladder.py` under the role `ladder-script`.

## Changes made to the smoke task to pass the gates (2026-12-05)

The first static run of the gates on `tasks/smoke/hello-smoke` 1.0.0 (Harbor
digest `sha256:a4773e580555ffe348fac9de9c60daa68a153136a3748360d8366d413d91b0d8`)
failed two gates and warned on one:

| Gate | Finding | Fix |
| --- | --- | --- |
| T01a | `harbor lint` rule `root-agent`: the agent ran as root | `[agent] user = "agent"`; the Dockerfile adds `RUN useradd --uid 10001 --create-home --shell /bin/bash agent && install -d -o agent -g agent /app` (the configuration verified in docs/harbor/tasks.md 10.1) |
| T15a | no canary line in any file | the project canary line added to `task.toml`, `instruction.md` (leading HTML comment, stripped by Harbor before the agent sees it), `README.md`, `environment/Dockerfile`, `tests/test.sh` and `solution/solve.sh` |
| T11a (warning) | `exit 2` before the reward write | marked `# verifier-broken`: it is the missing-fixture path, where writing no reward is deliberate |

`[task].version` went from 1.0.0 to 1.1.0, and `README.md` now records the
change. Behaviour is otherwise unchanged: same instruction text, same expected
bytes, same verifier logic, same limits. The new Harbor digest is
`sha256:8125c8e10e1a050c7c03ab7eaea1e1b2da71a444cf19027b633ac069bc688cfe`
(`hash_tree` digest `f30507c2a1a17d9ef090c6b4a45b1ba29d88a50cc26e3f7094b72cf9523f5892`).

The fixed task was first validated as a staged copy outside the repository's
task tree, then swapped in. Re-verification of the task in place with plain
Harbor runs, independently of the framework (`harbor run -p
tasks/smoke/hello-smoke -a oracle|nop -n 1 -y --quiet`, `TMPDIR` on disk):

| Agent | Reward | `reward_valid` | Exception | Task digest in `lock.json` |
| --- | --- | --- | --- | --- |
| oracle | 1.0 | true | none | `sha256:8125c8e1...` |
| nop | 0.0 | true | none | `sha256:8125c8e1...` |

The framework's own Docker gates then ran three oracle and three nop trials
(T02a, T03a), four negative controls (`controls/hello-smoke/`), two tamper
scripts, a network-less run and four regrades on the same digest; see
`hello-smoke.md`.

Note for other users of the smoke task: `docs/harbor/tasks.md` section 10
describes version 1.0.0 (root agent, digest `sha256:a4773e58...`); its recorded
runs remain valid for that version.
