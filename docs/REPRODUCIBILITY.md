# Reproducibility

How a third party reproduces CascadeBench's work, what is deterministic, what is not, what is secret, and what
to do when a number differs. The method is described in [METHODOLOGY.md](METHODOLOGY.md); the weaknesses in
[THREATS_TO_VALIDITY.md](THREATS_TO_VALIDITY.md).

Written 2026-12-08. Labels: **verified** (checked on that date by reading a file or running a free command; no
paid call, no model), **documented** (a repository document says so; not re-checked), **judgement**,
**planned** (not built). Every command below was checked to exist with `--help`; those marked **verified** were
also run. Nothing here was run with money, and the paid steps cannot be reproduced from this repository (section 5).

## 0. Read this first: the state of the repository

- **History of this section.** When this document was first written (2026-12-08, 07:00 UTC) the public remote
  held only the toy family (HEAD `790d6c2`, 397 tracked files) and everything else existed only in the working
  tree of the workstation. The work was committed and pushed the same day (see `git log`); this section describes
  the state after that.
- **A clean checkout reproduces the non-Docker suite.** The suite was run on a detached worktree of commit
  `955885b` (646 tracked files, nothing untracked, the package imported from the checkout): 6,014 passed, 2 skipped,
  11 expected failures (the open review findings recorded as strict expected failures), 0 failed, 8 minutes
  **verified**. Docker gates and any model run were not repeated on a second machine **not run**.
- **No git tag exists and nothing is frozen.** The freeze tag `prereg-pilot-1` is made only after the owner has
  approved the preregistration (`docs/PILOT_RUNBOOK.md` 0.11) **verified** (`git tag` is empty).
- Other agents may still be editing the tree (the engine's next milestone). Digests and counts below can change
  when those files do; section 7 says how to tell.
- The paths in the commands are relative to the repository root. The repository must live on the Linux file
  system of WSL2, not under `/mnt/c`; drvfs is slow, loses executable bits and invites CRLF
  ([SETUP.md](SETUP.md) section 2.2) **documented**.

## 1. What can be reproduced, and by whom

| Level | What | Needs | Same result for everyone? |
| --- | --- | --- | --- |
| 1 | Tools, diagnostics, unit tests | Linux or WSL2, `uv`, Python 3.13 | yes, apart from timing |
| 2 | Generating tasks from public seeds; verifying digests; the cross-interpreter check | the above plus `python3.11` and `python3.14` for the cross-check | yes: bytes are identical on every platform |
| 3 | Scoring a workspace with the hidden scorer on the host | level 2 | yes |
| 4 | Static validation gates | level 2 | yes |
| 5 | Docker gates and free `oracle` / `nop` trials | Docker Desktop (or a Docker Engine) with Compose | rewards yes; timings no |
| 6 | Local-model trials | an installed Ollama and the Qwen model, a relay, a GPU | **no**: model outputs and speed differ |
| 7 | Analysis of a run directory | the run's `results.jsonl` and, for a claim check, the preregistration file | yes: given the same rows and seed |
| 8 | Paid trials | a provider key, a ledger, the owner | **not reproducible from this repository** |

## 2. The environment

| Component | Version used | How it is fixed | Basis |
| --- | --- | --- | --- |
| Host | Windows 11 Home build 26300, WSL 2.5.9.0, kernel 6.6.87.2-microsoft-standard-WSL2, Ubuntu 26.04 LTS | not fixed; recorded | **verified** (kernel, distribution), **documented** ([SETUP.md](SETUP.md)) |
| Hardware | Intel Core Ultra 9 285K (24 threads), RTX 5090 (32 GiB), 64 GiB RAM; WSL memory cap 40 GiB (39.17 GiB visible) | not fixed; recorded by `scripts/diagnose.sh` | **verified** |
| Docker | Docker Desktop 4.97.0, Engine 29.9.2, Compose 5.6.1 | not fixed; `cb doctor` checks it answers | **verified** |
| Python | CPython 3.13.18; `requires-python >=3.13,<3.14`; `.python-version` is `3.13` | `uv sync` | **verified** |
| Python packages | all pinned in `uv.lock` | `uv sync` installs exactly the lock | **documented** ([SETUP.md](SETUP.md) section 2.3) |
| uv | 0.13.13 | not pinned | **verified** |
| Harbor | 0.28.0 | `harbor==0.28.0` in `pyproject.toml`; `cb doctor` fails on any other version | **verified** (version), **documented** (reason: its trial and result semantics are part of the experimental record) |
| LiteLLM | 1.112.2 | through `uv.lock` | **documented** ([GATEWAY.md](GATEWAY.md)) |
| Other interpreters (cross-check only) | Python 3.11.15 and 3.14.4 | system packages, not pinned | **verified** |
| Container images | base images pinned by digest; `tmux` pinned by version in the Dockerfile | per-task `Dockerfile` | **documented** ([FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) limitation 6: if the Debian archive drops that `tmux` version the image no longer builds; inferred, not observed) |
| Local model (optional) | Qwen3.6-35B-A3B, Q4_K_M, served by Ollama 0.40.19 at a 64k context | not pinned; the runtime updates itself and a registry tag has moved | **documented** ([LOCAL_MODELS.md](LOCAL_MODELS.md) section 0) |

**Hardware-dependent**: all wall-clock times, how many trials fit at once (the memory bound on this machine is
7 concurrent trials, **verified** by `scripts/diagnose.sh`; the default is 4), the throughput of the local model,
and whether the local server uses the GPU or falls back to Vulkan or CPU. **Not hardware-dependent**: generated
bytes, scores, and the statistics computed from a fixed set of result rows.

Environment variables that matter: `scripts/env.sh` sets `HARBOR_TELEMETRY=0` (otherwise Harbor reports agent and
model names, token totals, cost and mean reward to a telemetry service) and `LITELLM_LOCAL_MODEL_COST_MAP=True`
(otherwise naming a model makes LiteLLM download a price table). `cb doctor` checks both **verified**.

## 3. The commands, in order

Run every command from the repository root after `source scripts/env.sh`. A `.scratch/` directory is git-ignored;
use it for anything you generate.

### 3.1 Install

```bash
# once, inside WSL2 (documented, not re-run here)
curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 INSTALLER_NO_MODIFY_PATH=1 sh
source scripts/env.sh
uv sync                  # creates .venv with CPython 3.13 and the locked dependencies
harbor --version         # expect: 0.28.0   (verified)
```

Docker Desktop does not start by itself on the reference machine; start it, then check from Ubuntu:
`docker info --format '{{.ServerVersion}}'`.

### 3.2 Diagnostics

```bash
cb doctor                # verified on 2026-12-08: 0 fail, 3 warn, 13 ok (the warnings are about leftovers)
bash scripts/diagnose.sh # verified: hardware and software report; 0 fail, 2 warn, 16 ok that day
cb diagnose --help       # the same report through the CLI (pass-through)
```

`cb doctor` takes about a second. On the reference machine today it warns about one orphaned Compose project and
stale temporary directories left by other agents' tests, and about a directory nested beyond the path limit;
`cb cleanup --dry-run` lists them. The runbook records that `cb doctor` once crashed on such a directory and
that `--no-leftovers` works around it ([PILOT_RUNBOOK.md](PILOT_RUNBOOK.md) section 11 item 1); the run on
2026-12-08 did not crash **verified**.

### 3.3 Tests

```bash
pytest -q -n 6 -m "not docker"     # everything that needs no container
pytest -q -m docker                # the Docker tests; run them one after the other, they share the engine
ruff check src tests
```

On 2026-12-08, `pytest --collect-only` found **6,102 tests, 5,895 without the `docker` marker** (**verified**;
the tree was changing, so treat the number as a snapshot). I ran the byte-pinning tests of the two real families
and the pair-seed tests: `pytest -q -n 4 -m "not docker" tests/generate/test_pipeline_golden.py
tests/generate/test_fertilizer_golden.py tests/generate/test_generate_seed_group.py` gave **32 passed** in under a
second **verified**. I did not run the whole suite. Documented times: `pytest tests/generate -q` takes about four
minutes ([FIRST_ENVIRONMENT.md](FIRST_ENVIRONMENT.md) section 12) **documented**.

### 3.4 Generate tasks from public seeds and verify their digests

```bash
cb generate families
cb generate generate --family fertilizer-measurements --seed-name docs-check --seed 20261210 --public \
    --indices 0-1 --out .scratch/repro/anchor
cb generate generate --family fertilizer-pipeline    --seed-name docs-check --seed 20261210 --public \
    --indices 0-1 --out .scratch/repro/pipeline
cb generate verify .scratch/repro/anchor/manifest.json   --out-root .scratch/repro/anchor
cb generate verify .scratch/repro/pipeline/manifest.json --out-root .scratch/repro/pipeline
cb generate crosscheck --family fertilizer-pipeline --seed 20261210 --indices 0-1
```

`--family` accepts the family name or its slug (`fertilizer`, `pipeline`). An instance is a pure function of
(family, family version, master seed, index); indices `2k` and `2k+1` are a correction task and its control.
What I got on 2026-12-08 (framework version 1.1.0, default configuration) **verified**; a third party with the
same bytes gets the same:

| Output | Value |
| --- | --- |
| `cb generate families` | `c1d1` 1.0.0 (draft engine cell, `cascade-c1d1`), `example-only` 1.0.0 (toy), `fertilizer` 1.2.0, `pipeline` 1.0.0 |
| anchor tasks | `fertilizer-0-dd813a62`, `fertilizer-1-dd813a62`; tree digests start `e1b6d1a35dfe`, `6202653db70a`; manifest digest starts `3e7c956d` |
| pipeline tasks | `pipeline-0-594a5354`, `pipeline-1-594a5354`; tree digests start `0151a362bc1a`, `3a1566978a3d`; manifest digest starts `ece04641` |
| `verify` | `2 instance(s) verified, 0 with problems, 0 manifest problem(s), 0 warning(s); Harbor's digest function compared` |
| `crosscheck` | `match` on Python 3.13.18 (in process), and `identical` on 3.11.15 and 3.14.4, each with hash seeds 0 and 4242 |

These digests change if any byte of the family or the framework changes (the framework version, the
configuration, the canary line and the family version are part of every instance). That is the point of
the digest: a differing digest says the code differs. Never regenerate an instance that has been used
(`mark-used`; the framework refuses). `cb generate public MANIFEST OUT` writes the publishable view of a
manifest (public instances, the count and commitment of held-out ones, no secret seed) **verified**.

### 3.5 Score a workspace with the hidden scorer, on the host

```bash
for t in .scratch/repro/anchor/tasks/*; do
  w=$(mktemp -d); cp -r "$t/environment/workspace/." "$w"            # a copy: "do nothing"
  echo "$(basename "$t"): reward $(python -I "$t/tests/score.py" "$w" | python -c 'import json,sys; print(json.load(sys.stdin)["reward"])')"
done
```

Expected, **verified** for both families: index 0 (the correction task) scores **0** and index 1 (the control)
scores **1** for the do-nothing agent. The scorer also writes the seven diagnostic metrics to its JSON output.
The oracle's solution is `solution/solve.sh` of each task (it runs in Docker, section 3.7).

### 3.6 Validation gates

```bash
cb validate --static-only --no-cache --work-dir .scratch/repro/work \
    --controls-dir .scratch/repro/anchor/controls --report-dir .scratch/repro/reports \
    .scratch/repro/anchor/tasks/*
cb validate .scratch/repro/anchor/tasks/*              # adds the Docker gates (oracle and nop agents: free)
cb validate --benchmark --report-dir .scratch/repro/reports TASK_DIRS...   # also the set gates over a pair
python -m cascadebench.validation catalogue --detailed # every gate, what and how
```

Static run, **verified** on 2026-12-08 on a fresh anchor pair and a fresh pipeline pair: on each correction task
26 gates pass and 20 are not run (15 Docker, 4 paid, 1 human); on each control 24 pass, 2 are not applicable
(T04b, T06b) and 20 are not run; none fail. The command exits **2** ("incomplete") by design, because gates that
need Docker, money or a person did not run. Wall clock 64 s for the two anchor tasks and 138 s for the two
pipeline tasks. The Docker gates take about five minutes per task with three oracle and three nop repeats
(301 s and 279 s in the 2026-12-07 shakedown, **documented**, [VALIDATION.md](VALIDATION.md) section 9.2). Exit
codes: 0 all evaluable gates passed, 1 a gate failed, 2 incomplete, 64 usage error. A verdict `pass-auto0` is not
acceptance.

### 3.7 Free oracle and `nop` trials through the runner

```bash
cb run configs/experiments/smoke-free.toml --dry-run   # verified: 16 units, concurrency 4, zero cost, writes nothing
cb run configs/experiments/smoke-free.toml             # documented: about two minutes
cb status jobs/smoke-free
cb analyze jobs/smoke-free --pair oracle:nop
```

`smoke-free` runs the smoke and profiling tasks, not benchmark tasks; it checks the plumbing (expected oracle mean
1, `nop` mean 0). To run benchmark tasks, copy the spec and point `tasks` at directories you generated. Every unit
(task, condition, attempt) is journalled; after Ctrl-C, `cb stop`, a crash or a reboot, `cb resume jobs/NAME`
recovers open batches and continues. A health row to check in every real batch: `oracle` must score 1
everywhere, and `nop` must score 0 on correction tasks and 1 on controls, or the batch is invalid
([PREREGISTRATION.md](PREREGISTRATION.md) section 8) **documented**.

### 3.8 Local-model trials (optional, separate path)

```bash
scripts/local_llm/relay.sh start                       # loopback relay on 127.0.0.1:11435
cb run configs/experiments/local-pilot-smoke.toml --dry-run
cb run configs/experiments/local-pilot-smoke.toml --concurrency 2
scripts/local_llm/relay.sh stop
```

Needs the Windows-side Ollama with the derived model alias `cb-qwen36-35b-a3b-q4km-c64k` and a GPU
([LOCAL_MODELS.md](LOCAL_MODELS.md) section 6). The route cannot spend money: it accepts only a loopback
endpoint, an allow-listed alias and a literal dummy key. `local-pilot-smoke.toml` names two task directories
under the git-ignored `.scratch/fertilizer-dev/`; point `tasks` at tasks you generated. **Not run by me.**
Documented cost: about 66 s and 130k input tokens per pipeline trial. Label every such result with its full
condition (model build, quantisation, runtime version, context, sampling) and never place it beside an API row.

### 3.9 Analysis, with a preregistration file

```bash
cb analyze jobs/NAME --pair A:B --invalid-policy exclude --out analysis.json
cb analyze jobs/NAME --prereg configs/prereg/pilot-v1.toml      # pair-level report and claim checks
# pilot-1, the preregistered analysis: one run per tier
cb analyze jobs/pilot-1 --prereg configs/prereg/pilot-v1.toml --tier T1 --out jobs/pilot-1/analysis-T1.json
cb analyze jobs/pilot-1 --prereg configs/prereg/pilot-v1.toml --tier T2 --out jobs/pilot-1/analysis-T2.json
```

`cb analyze` reads `results.jsonl`, uses a random seed derived from the run's spec hash (recorded in the output;
`--seed` overrides it), reports both denominator policies, and with `--prereg` prints the SHA-256 of the file it was
given and evaluates the claim rules mechanically (SUPPORTED, NOT SUPPORTED, NOT EVALUABLE). Without `--prereg` the
report says it is exploratory and prints no claim check. `--tier` keeps only the tasks whose task metadata gives that
tier, so every figure, interval, infrastructure count and claim check is that tier's, and it records the subset in
the analysis JSON (`subset`). The claims of pilot-1 are per cell and tier, so its preregistered analysis is the two
runs above; a run without `--tier` pools both tiers and is not used for claims
([PREREGISTRATION.md](PREREGISTRATION.md) section 5). The shipped `pilot-v1.toml` is decided (checklist answer G)
but not frozen. `cb analyze --help` lists the options **verified** (`--tier` included, checked on 2026-12-15).

## 4. What is deterministic and what is not

| Thing | Deterministic? | Why |
| --- | --- | --- |
| Instance bytes (generation) | yes | a pure function of (family, version, master seed, index); standard-library core; purity guard; golden tests; cross-interpreter check on Python 3.11, 3.13, 3.14 |
| Instance names and digests | yes | content-derived; the manifest is tamper-evident |
| Scoring a given workspace | yes | exact fractions, no clock, no randomness, no model; a scorer fault is never a score |
| Statistics of fixed rows | yes | `cb analyze` seeds its generator from the spec hash; no hidden randomness |
| The oracle's reward | yes | gate T05b requires identical rewards across the repeats; T02a requires full reward each time |
| A language model's output | **no** | provider sampling is unseeded by design; local servers are not bit-stable across batch shapes or runtime versions |
| Wall-clock times, throughput, concurrency capacity | **no** | hardware and load; another agent's job shares the Docker engine |
| Container image builds | mostly | base images are pinned by digest; package installs at build time can drift |
| The local runtime and model | **no** | self-updating runtime; a moved registry tag; GPU versus CPU fallback |

## 5. What is secret, and therefore not reproducible from this repository

- **Held-out seeds.** The generator is public, so held-out protection rests only on a master seed that is never
  committed (a git-ignored `.key` file written by `SecretStore`). No held-out set exists yet and the owner has not
  decided who holds the seed (DECISIONS D-10). Until then only public seeds are used.
- **The provider key and the dedicated workspace.** The experiment key lives only in a mode 0600 file outside the
  repository and is read only by the gateway. The owner's setup was carried out on 2026-12-13: the owner's
  attestation `ledger/console-record.txt` (git-ignored; it holds no secret) records a dedicated workspace with a
  monthly spend limit of 17 US dollars, the Start rate-limit tier, and the key handed over by the private card and
  stored at mode 600 on the Linux filesystem **documented** (an attestation; the key file was not opened to write
  this). No paid call has been made.
- **The budget ledger.** It holds the owner's name and approval texts and is git-ignored (`/ledger/*`); none
  exists **verified** (checked again on 2026-12-15: `ledger/` holds only the owner's console record). Publishing it
  or its head is the owner's deliberate decision.
- **Raw transcripts and held-out run folders.** A run folder of held-out tasks contains their answers and is as
  secret as the set.
- **The console figures** the ledger is reconciled against.

A paid result can therefore be checked only for internal consistency (its frozen design, its row counts, its
analysis from `results.jsonl`), not rerun. That is a limit of the design, stated in
[THREATS_TO_VALIDITY.md](THREATS_TO_VALIDITY.md) O1 and E3.

## 6. Verifying that a result belongs to a given frozen design

The procedure is [PILOT_RUNBOOK.md](PILOT_RUNBOOK.md) step 0.11 (**documented**; rehearsed in a throw-away
repository, not on this one). **No freeze tag exists** **verified** (`git tag -l` is empty), so none of this
can be checked yet **planned**.

1. The design (preregistration TOML, experiment spec, gateway configuration, gateway plan, price table,
   sign-off, family code, every task's scorer and tree digest) is committed, then recorded as hashes in an
   **annotated** git tag `prereg-pilot-1`, made with `scripts/pilot_preflight.sh --make-freeze-message`. For pilot-1
   the message also hashes, by `--extra ROLE=PATH`, the prose preregistration (`design`), the ladder file and its
   program (`ladder`, `ladder-script`) and the canary's spec, gateway configuration and plan; the command refuses
   while any of these files still holds `TBD-ESTIMATE` or `<<FILL`. Lines that start with `note ` (the estimate's
   expected and upper totals, any descope) are appended before the tag is made; the preflight reads only the
   `file`, `tree` and `value` lines ([PREREGISTRATION.md](PREREGISTRATION.md) section 12).
2. `scripts/pilot_preflight.sh --stage design ...` must show `prereg.schema`, `prereg.file`, `prereg.freeze` and
   `prereg.hashes` as PASS (documented: "14 recorded hashes match the working tree and the spec hash"). A tag on a
   commit that is not an ancestor of HEAD fails; a lightweight tag is refused; any listed file changed since the
   freeze fails.
3. The SHA-256 that `cb analyze --prereg` prints must equal the `file preregistration ... sha256:` line of the tag.
4. The spec hash (first 12 characters in `cb run --dry-run`, full in each run's `manifest.json`) is quoted in the
   report. The family version, the generator code hash and the tree digest of each task are in the generation
   manifest; gate T17 regenerates an instance in fresh processes and compares.
5. A change to the design after the freeze is a new preregistration with a new tag. A budget-only amendment is tagged
   `prereg-pilot-1-a1` (then `-a2` and so on), for example when the prices are read again on the day of a canary or
   launch that is later than the freeze; later preflights name the tag in force with `--freeze-tag`. Whether to push
   the tag is the owner's decision.

## 7. Expected run times

| Step | Time | Basis |
| --- | --- | --- |
| `cb doctor` | about 1 s | **documented** ([CLI.md](CLI.md)); ran without noticeable delay |
| `scripts/diagnose.sh` | about 5 s | **verified** (5.0 s) |
| generating 36 pipeline instances | 0.5 s | **documented** ([ENGINE_DESIGN.md](ENGINE_DESIGN.md) section 1) |
| scoring one workspace on the host | about 50 ms | **documented**, same |
| static gates, two tasks | 64 s (anchor) and 138 s (pipeline) | **verified** |
| Docker gates, one task, three repeats | about 5 minutes | **documented** ([VALIDATION.md](VALIDATION.md) section 9.2) |
| `pytest tests/generate -q` | about 4 minutes | **documented** |
| `smoke-free`, 16 trials | about 2 minutes | **documented** ([SETUP.md](SETUP.md) section 11) |
| a mutation campaign of 183,026 mutants | 185 s on 6 niced workers | **documented** ([ENGINE_DESIGN.md](ENGINE_DESIGN.md) E.2) |
| one local-model pipeline trial | about 66 s | **documented** ([PIPELINE_ENVIRONMENT.md](PIPELINE_ENVIRONMENT.md) section 11) |
| profiling sweep | throughput 2.97 trials/min at concurrency 1, 10.6 at 4, 23.8 at 12 on synthetic tasks | **documented** ([SETUP.md](SETUP.md) section 13; not the cost of real tasks) |

## 8. When a number differs

Work down this list and stop at the first step that explains it.

1. **Environment.** Run `cb doctor`. A Harbor that is not 0.28.0, an unset `HARBOR_TELEMETRY`, or a different
   Python makes every later comparison meaningless. Compare `uv.lock`, or run
   `python -m cascadebench.validation.fingerprint --check docs/validation/environment-fingerprint.json`: it
   compares the lock, the base image digests and this machine's tool versions with the committed record and names
   every difference (exit 1: the record is stale for the repository; exit 2: this machine has drifted).
2. **Bytes.** Regenerate with the same family, version, seed and indices and compare the manifest digest and each
   tree digest (section 3.4). A different digest means different code: compare `git rev-parse HEAD`, `git status`
   and the family `version` in `cb generate families`. A changed generator code hash with unchanged output is a
   warning; with changed output it means "bump the family version".
3. **Golden pins.** Run the golden tests of section 3.3. They fail on any change of generated bytes.
4. **Interpreters.** Run `cb generate crosscheck`; a mismatch under Python 3.11 or 3.14 means non-determinism in the
   pure core.
5. **Scoring.** Run a nop copy as in section 3.5; it must give 0 on a correction and 1 on a control. Rerun the
   host gates (section 3.6).
6. **Task age.** A task generated before the framework's isolation overlay of version 1.1.0 carries an older
   `docker-compose.yaml` (network only, no process, file or swap limits). The failing anchor reports in
   `docs/validation/` written on 2026-12-08 (T15a and T17 fail, T09e warns) cover such a task (**verified** that
   its overlay is the older one; that this is the cause is an inference, **judgement**). Regenerate old tasks
   and compare again.
7. **Image drift.** A Docker build that fails on `tmux` means the pinned package version left the Debian archive
   (gate B08 checks that packages are pinned, not that they can still be downloaded).
8. **Timing.** Differences in seconds, throughput or the number of trials that fit at once are expected.
9. **Model results.** A language model's output is not reproducible. Compare rates with their intervals, not
   individual trials; check that the local runtime and model digest are the labelled ones.
10. **Statistics.** Check that the same rows and the same `--seed` (default derived from the spec hash) were used,
    and that `--invalid-policy` and `--min-valid-attempts` match. `cb analyze` prints both denominator policies.

Do not regenerate with `--regenerate` an instance that has been used, do not edit a frozen file to make a hash
match, and do not drop a trial to make a number agree. Record the difference and report it as a deviation
([PREREGISTRATION.md](PREREGISTRATION.md) section 14).

## 9. Known gaps in reproducibility

- The repository state (section 0): the benchmark is committed (pushed 2026-12-08) but untagged and unfrozen.
- Several documents are stale in places: [GENERATION.md](GENERATION.md) and [SETUP.md](SETUP.md) section 10 say
  that the only family is a toy, while `cb generate families` lists four; [HARDWARE.md](HARDWARE.md) shows the
  WSL memory before the 40 GiB cap; [validation/README.md](validation/README.md) does not list the newest
  reports. Trust the commands over the prose.
- `configs/experiments/local-pilot-smoke.toml` names tasks in a git-ignored scratch directory, from a family
  version (1.0.0 of the anchor) that can no longer be regenerated by the current code (gate T17 reported this).
- Reproducing a paid result is impossible by design (section 5).
- Reproduction was tested on one host. A second host reproducing the gates and one pair of tasks would be the
  first real test **planned**.
