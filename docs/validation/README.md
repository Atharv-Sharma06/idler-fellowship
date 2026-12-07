# Validation reports

Reports written by `python -m cascadebench.validation` (see `docs/VALIDATION.md`
for the gate catalogue, the verdicts and the open decisions). Each report is a
Markdown page and a JSON file with the same data.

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
