# Harbor 0.28.0: jobs, trials, results, concurrency, resume, caching, Docker

Ground truth for the installed package `harbor==0.28.0`, established on 2026-12-05 on this
workstation (WSL2 Ubuntu, Docker Engine 29.9.2 via Docker Desktop, Compose v5.6.1, kernel
`6.6.87.2-microsoft-standard-WSL2`, 24 CPUs, 31 GiB).

**How to read the evidence tags**

- A pointer such as `job.py:172` is a line in the installed source. All paths are relative to
  `.venv/lib/python3.13/site-packages/harbor/`.
- **[ran E*n*]** means the behaviour was observed by running it. The commands and raw
  observations are in [section 9](#9-empirical-record). Only the `oracle` and `nop` agents were used.
- **[inferred]** means reasoning from verified facts, not a direct observation.
- No online documentation was consulted. Everything here comes from the installed source, the
  installed `--help` output, and experiments. Where the source ships its own prose
  (`models/README.md`, `server/README.md`) that is cited as source.

**Assumptions that do not hold in 0.28.0**

Older versions were not examined, so the left column is only "what you might expect", not a
statement about any earlier release.

| Assumption you may carry over | 0.28.0 fact |
| --- | --- |
| There are orchestrator types (`local`, ...) | None exist. One asyncio `TrialQueue`; the `orchestrator` config key is a v1 legacy that is migrated away (`models/job/config.py:364-410`, `trial/queue.py:19-48`). |
| The sample count is `n_attempts` | It is `n_samples` (`-k`); `--n-attempts` still works with a deprecation warning (`cli/utils.py:51-54`) **[ran E7]**. |
| `/logs` is bind-mounted from the trial directory | Not by default. Logs are copied out with `docker compose cp`; bind mounts need `--ek auto_mounting=true` (`environments/base.py:224,338-340`) **[ran E5]**. |
| Tasks default to 1 CPU / 2 GB | `cpus`, `memory_mb`, `storage_mb` default to `None`: no limits unless the task or an override sets them (`models/task/config.py:449-451`) **[ran E5]**. |
| Built images are tagged `hb__<task>` and cached | The image is named `<trial>__env-main` and is deleted after every trial; only BuildKit layers persist **[ran E1, E9]**. |
| A failed trial counts as reward 0 in the mean | Trials without a valid reward are dropped from the denominator ([section 8](#8-metrics)) **[ran E8]**. |
| Resume re-runs failed trials | Resume re-runs only cancelled, result-less and never-started trials unless told otherwise ([section 5](#5-resume-and-checkpointing)) **[ran E4]**. |

---

## 1. Launching

### 1.1 Commands

| Command | What it is | Source |
| --- | --- | --- |
| `harbor run [OPTIONS]` | Start a job. Alias for `harbor job start`; same function object. | `cli/main.py:186-190`, `cli/jobs.py:3364` |
| `harbor job start` | Same as above. | `cli/jobs.py:2093-2147` |
| `harbor job resume -p JOB_DIR` | Resume ([section 5](#5-resume-and-checkpointing)). | `cli/jobs.py:2481-2722` |
| `harbor job init [OUT] <run flags>` | Write a sparse config file instead of running (only the keys that were given, plus `schema_version: 2`). A bare filename is written under `configs/` of the current directory: `harbor job init bare-name.yaml` printed `wrote configs/bare-name.yaml` (`cli/config_init.py:57-59`) **[ran E17]**. | `cli/config_init.py:115-169` **[ran E12 with an explicit path]** |
| `harbor job schema` | Print the JobConfig JSON Schema. | `cli/config_init.py:102-112` **[ran]** |
| `harbor job upgrade FILE...` | Migrate a v1 config to v2 (`--write`, `--check`). | `cli/config_upgrade.py:117-207` **[ran E7]** |
| `harbor job regrade SRC -p TASKS` | New job that re-runs only verification of a recorded job. Needs separate-mode verifiers. | `cli/jobs.py:3004-3361` (not run) |
| `harbor job download / share` | Harbor Hub. Not allowed in this project. | `cli/jobs.py:2746-2936` |
| `harbor job summarize` | Removed shim; exits 1 and points at `harbor analyze` (which calls an LLM). | `cli/jobs.py:2725-2734` |
| `harbor trial start -p TASK` | One trial without a job ([section 6](#6-inspection-tools)). | `cli/trials.py:77-937` **[ran E12]** |

There is no `harbor job plan`, `harbor job diff` or `harbor job list` command: all three print
`No such command` **[ran: `harbor job plan --help`, exit 2]**. "Job plan" is the Python class
`JobPlan` plus `--dry-run`; "job diff" is the `--diff` flag of `harbor run` ([section 6](#6-inspection-tools)).

### 1.2 Every option of `harbor run` / `harbor job start`

From `harbor run --help` **[ran]** and `cli/jobs.py:417-1511`. "hidden" options are accepted but
not shown by `--help`.

**Config**

| Option | Meaning |
| --- | --- |
| `-c, --config TEXT` (repeatable) | YAML or JSON JobConfig file, or an http(s)/GitHub URL. Later files override earlier ones. |
| `--diff TEXT` (repeatable) | Source job directory or Hub job UUID to compare against; prints a reuse/regrade/rerun preview, then asks before running. |
| `--print-config` | Print the fully resolved JobConfig as JSON and exit. Runs nothing. |

**Job settings**

| Option | Default | Meaning |
| --- | --- | --- |
| `--job-name TEXT` | timestamp `%Y-%m-%d__%H-%M-%S` | Directory name under the jobs dir. |
| `-o, --jobs-dir PATH` | `jobs` | Parent directory of job directories. |
| `-k, --n-samples INT` | 1 | Trials per (task, agent). Deprecated alias `--n-attempts`. |
| `--timeout-multiplier FLOAT` | 1.0 | Scales all four timeouts. |
| `--agent-timeout-multiplier`, `--verifier-timeout-multiplier`, `--agent-setup-timeout-multiplier`, `--environment-build-timeout-multiplier` | unset | Per-phase multiplier; replaces (does not multiply with) `--timeout-multiplier` for that phase. |
| `-q, --quiet, --silent` | off | No per-trial progress rows. Part of the saved config. |
| `--debug` | off | Console log level DEBUG (the job log file is always DEBUG). |
| `-n, --n-concurrent INT` | 4 | Maximum trials in flight. |
| `--n-concurrent-agents INT` | unset | Cap on trials inside the agent phase, at most `-n`. |
| `-r, --max-retries INT` | 0 | Retries per trial. |
| `--retry-include TEXT` (repeatable) | unset | Only these exception types are retried (still subject to the exclude list). |
| `--retry-exclude TEXT` (repeatable) | 31 built-in names | **Replaces** the built-in exclusion list. |
| `-y, --yes` | off | Auto-confirm prompts (diff execution, host env var access, Hub sharing). Without it, a job whose tasks reference host environment variables (`${VAR}` or `${VAR:-default}` values in `[environment.env]`, `[verifier.env]` and, for oracle, `[solution.env]`) lists them and stops at `Proceed? (Y/n):`. With stdin at EOF that ends in `Aborted.`, exit 1; answering `n` exits **0** with nothing run. A referenced variable without a default that is unset aborts with `Missing Environment Variables`, exit 1, with or without `-y`. Each of these three leaves a job directory holding only `job.log`; a later run with the same `--job-name` treats it as a new job (`cli/jobs.py:153-316`) **[ran E17]**. |
| `--env-file PATH` | unset | `.env` file loaded into the process environment with override. `./.env.local` is always loaded first without override (`cli/jobs.py:1603-1610`). |
| `--install-only` | off | Set up the agent, then stop; implies no verification. |
| `--artifact TEXT` (repeatable) | none | Container path to copy out after each trial. |

**Agent**

| Option | Meaning |
| --- | --- |
| `-a, --agent NAME` | Built-in agent name, `module.path:Class`, or `acp:<agent>`. When no agent is given anywhere, the default agent is `oracle` (`models/trial/config.py:188-192`). |
| `-m, --model TEXT` (repeatable) | One agent entry per model. **Ignored unless `-a` is also given** (`cli/jobs.py:1676-1690`) **[ran E7]**. |
| `--ak, --agent-kwarg K=V` | Merged into `kwargs` of every agent entry. Values are parsed as JSON when possible (`cli/utils.py:167-207`). |
| `--effort TEXT` | Sets `kwargs.reasoning_effort`. |
| `--ae, --agent-env K=V` | Agent environment variable (literal string). |
| `--allow-agent-host TEXT` | Extra allowlist host during the agent phase. |
| `--resume-trajectory`, `--load-trajectory PATH` | Multi-step session handling. |
| `--mcp-config PATH`, `--skill, --skills TEXT` | MCP servers, skills. |
| `--skip-credential-checks` | Defer credential checks to run time. |
| hidden: `--agent-import-path` (deprecated), `--skip-model-parsing-and-provider-mapping` / `--sm`, `--agent-include-logs`, `--agent-exclude-logs` | |

**Model auth override:** `--base-url`, `--api-key-name`, `--api-format`.
**Simulated user:** `--user-agent`, `--user-model`, `--uk/--user-agent-kwarg`, `--user-persona-path`, `--user-prompt-template-path`, `--bridge`, `--bridge-prompt-path`, `--bk/--bridge-kwarg`.
(Agents, credentials and cost are documented by agent h3 in `docs/harbor/agents.md`.)

**Environment**

| Option | Default | Meaning |
| --- | --- | --- |
| `-e, --env TYPE` | `docker` | One of 38 built-in types or `module.path:Class`. |
| `--force-build / --no-force-build` | no | Build from the Dockerfile even when the task names a prebuilt `docker_image`. Does **not** disable the layer cache **[ran E9]**. |
| `--delete / --no-delete` | delete | Remove containers, networks and the built image after each trial. |
| `--cpus MODE`, `--memory MODE` | `auto` | Resource enforcement policy: `auto`, `limit`, `request`, `guarantee`, `ignore`. |
| `--override-cpus FLOAT`, `--override-memory-mb INT`, `--override-storage-mb INT`, `--override-gpus INT` | unset | Replace the task's values. |
| `--mounts JSON` (alias `--mounts-json`) | none | JSON array of Compose service volumes for the main container. |
| `--extra-docker-compose PATH` (repeatable) | none | Compose overlay files applied after the task's own compose file. |
| `--ek, --environment-kwarg K=V` | none | Provider options. For Docker: `auto_mounting`, `keep_containers` (`harbor environment schema docker`) **[ran]**. |
| `--allow-environment-host TEXT` | none | Extra allowlist host from environment start. |
| `--stream / --no-stream`, `--record` | off | SSH/VS Code streaming, workspace recording. Either one enables SSH (`environments/factory.py:435`). |
| hidden: `--environment-import-path` (deprecated), `--override-tpu` | | |

**Verifier:** `--ve/--verifier-env K=V`, `--allow-verifier-host`, `--verifier IMPORT_PATH`, `--verifier-kwarg K=V`, `--disable-verification / --enable-verification`; hidden `--verifier-include-logs`, `--verifier-exclude-logs`, `--verifier-import-path`.

**Dataset**

| Option | Meaning |
| --- | --- |
| `-p, --path PATH` | A task directory (becomes `tasks: [...]`) or a directory of task directories (becomes `datasets: [...]`). Decided by `Task.is_valid_dir` (`cli/jobs.py:1964-1988`). |
| `-d, --dataset NAME@VERSION` | Registry dataset; `org/name` means a Hub package. |
| `-t, --task ORG/NAME[@REF]` | One registry task. |
| `-i, --include-task-name GLOB`, `-x, --exclude-task-name GLOB`, `-l, --n-tasks INT` | Dataset filters, applied in that order: `fnmatch` include, `fnmatch` exclude, then keep the first `-l` (`models/job/config.py:126-160`). For a local dataset the name matched is the task **directory name**, not `[task].name` (`-i h2-sleep-00` selected the task named `h2/sleep-00`) **[ran E1]**. An include filter that matches nothing stops the run: `No tasks matched the filter(s) ['no-such-task']. There are 8 tasks available in this dataset. Example task names: [...]`, exit 1, no job directory **[ran E17, with `--dry-run`]**. The flags require `-p`, `-d` or `-t` on the same command line, even when the config file already has a dataset **[ran E7]**. |
| `--extra-instruction-path PATH`, `--extra-instruction TEXT` | Appended to every task instruction. |
| `--registry-path`, `--repo` | Registry sources. |
| hidden: `--task-git-url`, `--task-git-commit`, `--registry-url` | |

**Integrations:** `--plugin MODULE:CLASS` (or an entry-point name), `--pk/--plugin-kwarg`.
**Harbor Hub (do not use here):** `--upload`, `--launch`, `--use-static-ip`, `--credential-mode`, `--one-off-secret`, `--stored-secret`, `--no-secrets`, `--registry-secret`, `--public/--private`, `--share`, `--org`; hidden `--share-user`.
**Validation:** `--dry-run` (listed under the Hub panel) validates config, preflight and local task metadata and prints `Dry run OK — N trial(s); nothing was run.` **[ran E1]**.
**Rollout server:** `--server URL`, `--watch` ([section 6.6](#66-harbor-serve-a-persistent-queue)).
**Hidden trace export:** `--export-traces`, `--export-sharegpt`, `--export-episodes`, `--export-push`, `--export-repo`, `--export-instruction-metadata`, `--export-verifier-metadata`.

Cross-flag rules are enforced at the top of `build_job_config` (`cli/jobs.py:1512-1588`), for
example `--dry-run` and `--print-config` are mutually exclusive.

### 1.3 Config file format

- YAML (`.yaml`, `.yml`) or JSON (`.json`), chosen by file extension. Anything else fails:
  `Unsupported config file format: .toml` (`cli/config_sources.py:106-112`) **[ran E7]**.
- A local path or an `http(s)` URL. GitHub `blob` URLs are rewritten to raw; 30 s fetch timeout
  (`cli/config_sources.py:55-103`).
- The document is a `JobConfig` (`models/job/config.py:503-602`). `harbor job schema` prints the
  JSON Schema (27 top-level properties, none required) **[ran]**.
- **Unknown keys are silently ignored in a normal run and only rejected under `--dry-run`**
  (`cli/jobs.py:2069-2072`: `extra="forbid" if dry_run or server is not None`). A config with
  the typo `n_concurent_trials: 9` runs with the default 4; `--dry-run` reports
  `Extra inputs are not permitted` **[ran E7]**.
- A file without `schema_version` is treated as legacy v1 and upgraded in memory: `n_attempts`
  becomes `n_samples`, `orchestrator.{n_concurrent_trials,quiet,retry}` are lifted to the top
  level, `plugins` is dropped (`models/job/config.py:364-410`) **[ran E7]**. A file that declares
  `schema_version: 2` and still uses those keys is rejected (`models/job/config.py:413-435`).

### 1.4 Schema

`JobConfig` (`models/job/config.py:503-602`):

| Field | Type, default | Notes |
| --- | --- | --- |
| `schema_version` | `2` | |
| `job_name` | str, timestamp | |
| `jobs_dir` | path, `jobs` | Job directory is `jobs_dir/job_name` (`job.py:724-726`). |
| `n_samples` | int >= 1, `1` | |
| `install_only`, `skip_credential_checks` | bool, `false` | |
| `timeout_multiplier` | float, `1.0` | |
| `agent_timeout_multiplier`, `verifier_timeout_multiplier`, `agent_setup_timeout_multiplier`, `environment_build_timeout_multiplier` | float or null | |
| `debug`, `quiet` | bool, `false` | |
| `n_concurrent_trials` | int >= 1, `4` | |
| `retry` | `RetryConfig` | |
| `override_error_policy` | map exception name -> `{should_retry, should_grade, has_valid_reward}` | Each value optional; extra keys forbidden (`models/trial/error_policy.py:22-30`). |
| `environment` | `EnvironmentConfig` | Applies to every trial. |
| `verifier` | `VerifierConfig` | |
| `metrics` | list of `{type, kwargs}` | `type` in `sum, min, max, mean, uv-script` (`models/metric/type.py:4-9`). |
| `agents` | list of `AgentConfig`, default one `oracle` | |
| `user_agent` | `UserAgentConfig` or null | Simulated user. |
| `datasets` | list of `DatasetConfig` | |
| `tasks` | list of `TaskConfig` | |
| `artifacts` | list of str or `ArtifactConfig` | |
| `extra_instruction_paths`, `extra_instructions` | lists | |
| `source_jobs` | list of `{action: regrade or diff, type: local or hub, job_id, path}` | Set by `--diff` / `job regrade`. |

`RetryConfig` (`models/job/config.py:298-328`): `max_retries` 0, `include_exceptions` null,
`exclude_exceptions` (the 31 names with `should_retry=False`), `wait_multiplier` 1.0,
`min_wait_sec` 1.0, `max_wait_sec` 60.0.

`DatasetConfig` (`models/job/config.py:29-55`): `path`, `name`, `version`, `ref`, `registry_url`, `registry_path`,
`repo`, `overwrite`, `download_dir`, `task_names`, `exclude_task_names`, `n_tasks`. Exactly one of
`path` or `name` unless `repo` is set (`models/job/config.py:80-112`). A local dataset is every valid task directory
directly under `path`, sorted by path; each task gets `source = <dataset directory name>`
(`models/job/config.py:180-199`).

`TaskConfig` (`models/trial/config.py:408-418`): `path` or `name` (+`ref`), `git_url`,
`git_commit_id`, `overwrite`, `download_dir`, `source`.

`AgentConfig` (`models/trial/config.py:66-168`): `name`, `import_path`, `model_name`, `base_url`,
`model_api_key_name`, `model_api_format`, `skip_model_parsing`, `n_concurrent`,
`concurrency_group`, `skills`, `override_timeout_sec`, `override_setup_timeout_sec`,
`max_timeout_sec`, `resume_trajectory`, `load_trajectory`, `extra_allowed_hosts`, `include_logs`,
`exclude_logs`, `kwargs`, `env`, `mcp_servers`.

`EnvironmentConfig` (`models/trial/config.py:219-254`): `type`, `import_path`, `force_build`
false, `delete` true, `stream`, `record`, `cpu_enforcement_policy` auto,
`memory_enforcement_policy` auto, `override_cpus`, `override_memory_mb`, `override_storage_mb`,
`override_gpus`, `override_tpu`, `mounts`, `extra_docker_compose`, `env`, `kwargs`,
`extra_allowed_hosts`.

`VerifierConfig` (`models/trial/config.py:359-391`): `override_timeout_sec`, `max_timeout_sec`,
`include_logs`, `exclude_logs`, `env`, `import_path`, `kwargs`, `disable`, `extra_allowed_hosts`.

Several fields are omitted from saved JSON when empty (`exclude_if`): `env`, `include_logs`,
`exclude_logs` on agents; `env` on the environment; everything except the two timeouts and
`disable` on the verifier. Sensitive `env` values are replaced by `${VAR}` templates on
serialization (`models/trial/config.py:175-186`).

Note that `harbor run` has no flag for an absolute agent or verifier timeout. Those exist only
as config fields (`agents[].override_timeout_sec`, `verifier.override_timeout_sec`) and as
`harbor trial start --agent-timeout / --verifier-timeout`.

### 1.5 Precedence

All of the following was checked with `--print-config` **[ran E7]**.

1. **Config files merge in order** (`cli/config_sources.py:20-52,115-144`). Scalars: later wins.
   Mappings merge key by key. Seventeen list paths **append** instead of replacing
   (`cli/jobs.py:70-90`): `agents`, `datasets`, `tasks`, `metrics`, `extra_instruction_paths`,
   `extra_instructions`, `retry.include_exceptions`, `retry.exclude_exceptions`,
   `environment.extra_docker_compose`, `environment.extra_allowed_hosts`, `verifier.*_logs`,
   `verifier.extra_allowed_hosts`, and four `user_agent.*` lists. An empty list `[]` in a later
   file clears the list (`cli/config_sources.py:46-49`): a third file with `agents: []` and
   `retry.include_exceptions: []` printed both as empty lists, so `agents` ends up empty, not
   back at the `oracle` default **[ran E17]**.
   Observed: `-c base.yaml -c overlay.yaml` gave `agents: [oracle, nop]` (appended) and
   `n_concurrent_trials: 5` (overlay wins).
2. **Command-line flags override the merged files**, but only flags that were actually given
   (`cli/jobs.py:1640-1672`). Observed: `-c base.yaml -n 7 -k 1 --delete --max-retries 4
   --timeout-multiplier 0.5 --job-name from-flag` changed exactly those six values; the file's
   retry include list, agent kwargs, dataset `n_tasks` and environment kwargs were untouched.
3. **Agents:** `-a` replaces the whole `agents` list (one entry per `-m`), dropping kwargs from
   the file. `--ak`, `--ae`, `--n-concurrent-agents` are applied to every entry. `-m` without
   `-a` is silently ignored.
4. **Tasks:** `-p`, `-d`, `-t`, `--repo` replace both `tasks` and `datasets` from the files,
   including per-dataset settings such as `n_tasks`.
5. **Retry lists:** `--retry-exclude X` replaces the 31-name default with just `X`. Everything
   else then becomes retryable. `override_error_policy.<Name>.should_retry` edits the default
   list instead, but only when `retry.exclude_exceptions` was not set explicitly
   (`models/job/config.py:616-631`); a config printed by `--print-config` or saved as
   `config.json` always has it explicit (`models/README.md`, "Config output").

---

## 2. Execution model

### 2.1 Planning: which trials, in what order

```
for sample in range(n_samples):
    for task in tasks:          # config.tasks first, then each dataset's tasks sorted by path
        for agent in agents:
            TrialConfig(...)
```

(`job_plan.py:144-173`, task order `job_plan.py:127-141` and `models/job/config.py:186`.)
Number of trials = `n_samples * n_tasks * n_agents`. With `-k 2` on four tasks the observed start
order was 00, 01, 02, 03, 00, 01, 02, 03 **[ran E16]**.

There is **no seed and no shuffling** anywhere in job, plan, queue or trial code
(`grep -n -i "seed\|shuffle\|random" job.py job_plan.py trial/queue.py` finds nothing relevant)
**[ran]**. The only randomness is the trial name suffix: `<task dir name, max 32
chars>__<7 random characters>` (`models/trial/config.py:603-606`). Harbor passes no seed to
agents or tasks.

### 2.2 Scheduling and concurrency

- One process, one asyncio event loop. `Job.run()` creates one coroutine per remaining trial, in
  plan order, inside an `asyncio.TaskGroup` (`job.py:1339-1344`).
- Each coroutine waits on `asyncio.Semaphore(n_concurrent_trials)` and holds it for the whole
  trial including retries and backoff sleeps (`trial/queue.py:45,220-223`). Start order is FIFO
  **[ran E2: at `-n 1` trials started in sorted task order]**.
- `agents[].n_concurrent` (`--n-concurrent-agents`) is a second semaphore taken at the
  `agent-start` hook and released at `agent-end` (`trial/queue.py:90-98,134-164`). With `-n 8
  --n-concurrent-agents 2` eight containers were up at once but at most two trials were inside
  the agent phase; the wait is not attributed to any recorded phase **[ran E16]**.
  `concurrency_group` lets several agent entries share one pool.
- Everything Docker-related is a child process (`docker compose ...`), so trials are parallel in
  practice. One call blocks the event loop per trial: a synchronous `docker info` at environment
  start (`environments/docker/docker.py:158-170,1094`), which takes 0.20 s here
  **[ran: `time docker info --format '{{.OSType}}'`]**. Successive trials of one job entered
  `environment-start` 0.20 to 0.26 s apart **[ran E11]**, so start-up is serialized at roughly
  five trials per second. The synchronous task hashing in `Trial.create` probably adds to this
  **[inferred from source; not measured separately]**.
- There is no cross-process coordination. Two `harbor` processes do not share a concurrency
  budget, and nothing locks a job directory (`grep -n filelock job.py trial/trial.py
  trial/queue.py cli/jobs.py` is empty) **[ran]**.

### 2.3 Lifecycle of one trial

`Trial.run()` (`trial/trial.py:609-643`) for a single-step task (`trial/single_step.py:38-55`):

1. `Trial.create`: load the task, write `lock.json`, build agent and environment objects
   (`trial/trial.py:470-532,185-187`). **An exception here is not caught per trial: it aborts the
   whole job** ([pitfall P7](#pitfalls-observed)).
2. `run()`: write `config.json`, emit `start` (`trial/trial.py:1216-1235`).
3. Environment start, bounded by the build timeout (`trial/trial.py:1899-1910`); healthcheck; agent setup
   bounded by the setup timeout (`trial/trial.py:1926-1940`).
4. Agent phase bounded by the agent timeout (`trial/trial.py:716-816`). An exception is recorded and the trial
   **continues** (`trial/single_step.py:75-87`).
5. Copy agent logs out, collect artifacts.
6. Verifier, unless disabled or the recorded exception's policy says `should_grade=False`
   (`trial/single_step.py:89-114`).
7. `_finalize`: stop the environment, write `result.json`, emit `end` (`trial/trial.py:672-681`).

Only the **first** exception is kept in `exception_info`; later ones are logged at debug level
(`trial/trial.py:683-694`). A trial can therefore have both an exception and a reward.

The exact Docker commands of one oracle trial were traced **[ran E14]**: 20 `docker`
invocations per trial, of which the final `docker compose down --rmi local --volumes
--remove-orphans` took 3.6 s out of 7.4 s total. That teardown is not part of any recorded phase.

### 2.4 Timeouts

`effective = min(base, max or inf) * (phase multiplier if set else timeout_multiplier)`
(`trial/trial.py:696-706`).

| Phase | Base | Cap | Multiplier | Error on expiry | Source |
| --- | --- | --- | --- | --- | --- |
| Environment build/start | task `[environment].build_timeout_sec` (default 600) | none | `environment_build_timeout_multiplier` | `EnvironmentStartTimeoutError` | `trial/trial.py:1774-1778,1899-1910` |
| Agent setup | `agents[].override_setup_timeout_sec`, else the agent class default (360 for the base class) | none | `agent_setup_timeout_multiplier` | `AgentSetupTimeoutError` | `trial/trial.py:1763-1772`, `agents/base.py:65` |
| Agent run | `agents[].override_timeout_sec`, else task `[agent].timeout_sec` (default none = unlimited) | `agents[].max_timeout_sec` | `agent_timeout_multiplier` | `AgentTimeoutError` | `trial/trial.py:1740-1751,808-811` |
| Verifier | `verifier.override_timeout_sec`, else task `[verifier].timeout_sec` (default 600) | `verifier.max_timeout_sec` | `verifier_timeout_multiplier` | `VerifierTimeoutError` | `trial/trial.py:1753-1761,1006-1016` |

Agent and verifier timeouts also fire after host suspend: a watchdog polls `CLOCK_BOOTTIME`
every 5 s with 30 s tolerance (`trial/deadline.py:18-63`).

Observed: a task with `[agent].timeout_sec = 3` and a 30 s solution recorded
`AgentTimeoutError`, `agent_execution` of 3.00 s, then the verifier ran and its reward (0.0)
counted **[ran E8]**.

### 2.5 Error policy and retries

Every exception is classified by **class name** (`models/trial/error_policy.py:37-122`):

| should_retry | should_grade | has_valid_reward | Exception names |
| --- | --- | --- | --- |
| yes | no | no | `EnvironmentStartTimeoutError`, `SandboxBuildFailedError`, `AgentSetupTimeoutError`, `HealthcheckError`, `SandboxLikelyOutOfMemoryError`, `MemoryLimitExceededError`, `SSHAccessError`, `GKEExecStreamClosedError`, `GKEPodNotFoundError`, `RuntimeRequestError`, `AddTestsDirError`, `DownloadVerifierDirError` |
| yes | yes | no | `ApiError`, `ApiRateLimitError`, `ApiInternalServerError`, `ApiOverloadedError`, `ApiConnectionClosedError`, `ApiResponseStalledError`, `UnknownApiError`, `NetworkConnectionError`, `ApiConnectionError`, `ApiUsageLimitError`, `RateLimitError`, `InternalServerError`, `ServiceUnavailableError`, `APIConnectionError`, `APIError`, `Timeout` |
| no | yes | no | `UnsupportedModelParametersError`, `BadRequestError`, `UnprocessableEntityError`, `UnsupportedParamsError`, `APIResponseValidationError`, `BudgetExceededError`, `VerifierTimeoutError`, `RewardFileNotFoundError`, `RewardFileEmptyError`, `VerifierOutputParseError` |
| no | no | no | `AgentAuthenticationError`, `ModelNotFoundError`, `ApiProviderResourceNotFoundError`, `AgentVersionTooOldError`, `AuthenticationError`, `PermissionDeniedError`, `NotFoundError`, `ServiceOperationsUnsupportedError`, `VercelScopeError`, `DspyImportError`, `MissingExtraError`, `RegradeError`, `CancelledError` |
| no | yes | **yes** | `NonZeroAgentExitCodeError`, `AgentTimeoutError`, `ContextWindowExceededError`, `OutputTokenExceededError`, `ContextLengthExceededError`, `OutputLengthExceededError`, `AgentSafetyRefusalError`, `ContentPolicyViolationError` |
| **yes** | **yes** | **yes** | **anything not listed** (`UNKNOWN_ERROR_POLICY`, `models/trial/error_policy.py:33-35`), e.g. a plain `RuntimeError` from a failed `docker compose` command |

Retry loop (`trial/queue.py:172-218`):

- `max_retries` defaults to **0**. Attempts = `max_retries + 1`.
- A trial is retried only if **all** its recorded exceptions are retryable: not in
  `retry.exclude_exceptions`, and in `retry.include_exceptions` when that is set
  (`models/job/config.py:325-328`).
- Before a retry the whole trial directory is deleted (`trial/queue.py:203`) and the trial is
  re-created **with the same trial name**. Earlier attempts leave no files; only a debug line in
  `job.log`.
- Backoff: `min(min_wait_sec * wait_multiplier ** attempt, max_wait_sec)` with `attempt` starting
  at 0 (`trial/queue.py:83-88`). With the defaults (1.0, 1.0, 60.0) that is a **constant 1 s**, not
  exponential. The semaphore slot is held during the sleep.
- `stats.n_retries` counts replaced attempts (`job.py:797-808,1013-1019`).

Observed **[ran E6]**:

| Case | Result |
| --- | --- |
| Unbuildable Dockerfile, `--max-retries 2` | Three attempts, `Retrying in 1.00 seconds...` twice, final `RuntimeError`, `n_retries=2`, one trial directory. `harbor run` exit code **0**. |
| Solution fails on first attempt; config has `override_error_policy.NonZeroAgentExitCodeError.should_retry: true`, `min_wait_sec: 1.5`, `wait_multiplier: 2` | `Retrying in 1.50 seconds...`, second attempt passed, final reward 1.0, no exception, `n_retries=1`. Only the second attempt's files exist. |
| Same task, default policy, `--max-retries 2` | `Not retrying trial because an error is excluded by the retry policy`; reward 0.0 with `NonZeroAgentExitCodeError`. |

---

## 3. The Docker environment

Implementation: `environments/docker/docker.py` (`DockerEnvironment`), helpers in
`environments/docker/{__init__,docker_unix,compose_env,runtime,utils}.py`, shared logic in
`environments/base.py`. Everything goes through the `docker` CLI and Compose; there is no Docker
SDK use.

### 3.1 Compose project, names, files

- One Compose project per trial. Project name = `session_id = "<trial_name>__env"` lower-cased
  with characters outside `[a-z0-9_-]` replaced by `-` (`trial/trial.py:1514`,
  `environments/docker/docker.py:97-110,760-761`).
- Observed names for trial `h2-sleep-03__HDLjNDs` **[ran E3]**: project
  `h2-sleep-03__hdljnds__env`, container `h2-sleep-03__hdljnds__env-main-1`, network
  `h2-sleep-03__hdljnds__env_default`, image `h2-sleep-03__hdljnds__env-main:latest`.
- A separate verifier environment uses `<trial_name>__verifier__<key>` (`trial/trial.py:1185-1194`).
- Every command is `docker compose --project-name P --project-directory <task>/environment -f ...`
  with these files in order (`environments/docker/docker.py:403-477`) **[ran E14]**:
  1. `/tmp/tmpXXXX/<session>-docker-compose-resources.json` (CPU, memory, GPU)
  2. `docker-compose-build.yaml` or `docker-compose-prebuilt.yaml` from the package
  3. the task's `environment/docker-compose.yaml`, if any
  4. `--extra-docker-compose` files
  5. `/tmp/tmpXXXX/docker-compose-environment.json` (env vars)
  6. `/tmp/tmpXXXX/docker-compose-mounts.json` (volumes)
  7. egress-control overlays, SSH overlay, when enabled
- The three `/tmp/tmpXXXX` directories of a trial are `tempfile.TemporaryDirectory()` objects
  (`environments/docker/docker.py:564,571,616`), removed when the trial ends normally. They
  follow `TMPDIR`: with `TMPDIR` set to a directory on disk, all 18 Compose invocations of a
  trial used `-f <TMPDIR>/tmpXXXXXXXX/...` and the directory was empty afterwards
  **[ran E17]**. This matters on this machine because `/tmp` is a 16 GB tmpfs shared by
  everything. While another process had filled it, `docker compose build` failed with `write
  /tmp/.tmp-compose-build-metadataFile-...json: no space left on device`; the trial ended as a
  `RuntimeError` without a reward and the job still exited 0. The same task then succeeded with
  `TMPDIR` on disk while `/tmp` was still 100% full **[ran E17]**.
- The main service is always called `main`; its command is `sh -c "sleep infinity"`. Commands
  run as `docker compose exec main bash -c ...`, so the image needs `bash`
  (`environments/docker/docker_unix.py:306-309`).
- Compose labels on the container identify the trial exactly, including the original-case trial
  name in `com.docker.compose.project.config_files` and the task's `environment/` directory in
  `com.docker.compose.project.working_dir` **[ran E3]**. These labels are the reliable handle for
  cleanup.

### 3.2 Build or pull

- **Task has `environment/Dockerfile` (no `docker_image`):** every trial runs `docker compose
  build` (`pull_policy: build`), guarded by an in-process lock per task name
  (`environments/docker/docker.py:1101-1108`) **[ran E14]**. The base image does not have to be
  in the local image list: after `docker rmi debian:bookworm-slim`, Dockerfile builds still
  succeeded in the usual time and no `debian` image was listed afterwards **[ran E17]**. BuildKit
  still held the base layer in its cache then, so a completely cold base-image pull through
  BuildKit was not timed.
- **Task sets `[environment].docker_image`:** no build; the service uses `image:
  ${PREBUILT_IMAGE_NAME}` **[ran E2]**. A missing image is pulled by `docker compose up` inside
  `environment_setup`, the phase bounded by the build timeout: with the image removed first,
  `docker events` showed `pull debian@sha256:e67e...` and `environment_setup` took 2.5 s instead
  of about 1.5 s. The pulled image stays after the trial (listed as `debian:<none>`); `down --rmi
  local` does not remove it **[ran E17]**.
  `--force-build` switches to building only if a Dockerfile also exists
  (`environments/definition.py:26-36`).
- Prebuilt-only tasks get their `environment/` directory uploaded into the working directory
  after start (`environments/base.py:1157-1173`).
- `[environment].workdir` must exist in the image. Otherwise every `docker compose exec -w`
  fails with `chdir to cwd ("/app") ... no such file or directory`, the log directories are never
  created (that `exec` is not checked), and the trial ends with a `RuntimeError` in the verifier
  **[ran E1]**.

### 3.3 Caching, between trials and between jobs

What is cached **[ran E9]**:

| Thing | Lifetime | Evidence |
| --- | --- | --- |
| BuildKit layer cache | Persists across trials and jobs until someone prunes the builder | Fresh 6 s `RUN` layer: first trial `environment_setup` 8.5 s; a later job with the same Dockerfile 1.8 s. |
| The built image tag `<trial>__env-main` | Deleted at the end of each trial by `down --rmi local` | `docker events`: `tag` at build, `untag` + `delete` at teardown **[ran E1]**. |
| Image tags with `--no-delete` | Kept forever, **one per trial**, never reused (names contain the random trial suffix) | Two `--no-delete` runs left two images. |
| A prebuilt `docker_image` | Never removed by Harbor, whether it was already local or Harbor's own `compose up` pulled it | `debian:bookworm-slim` still present after 32 prebuilt trials **[ran E2]**; an image pulled during a trial was still listed afterwards **[ran E17]**. |
| Per-task build lock | In-process only | Two samples of one task started together: both show 8.5-8.7 s `environment_setup` (the second waits for the first, then hits the cache). |

`--force-build` does not bypass the layer cache: 1.9 s with a warm cache. There is no flag for
`docker compose build --no-cache`.

`MAIN_IMAGE_NAME=hb__<content hash>` is exported to Compose
(`environments/docker/docker.py:317`) but `docker-compose-build.yaml` has no `image:` key, so the
name is unused for local Docker builds. Every trial logs `Skipping image OS validation for
hb__...: docker inspect returned 1` **[ran E1]**.

Other caches: `~/.cache/harbor/` holds `notifications.json` (created by the first `harbor run`
on this machine **[ran E1]**), downloaded git/registry tasks under `tasks/`, and
`docker_build/` for the egress-control sidecar (`constants.py:7-11`,
`environments/docker/utils.py:16-18`). Local tasks are used in place, not copied
(`tasks/client.py:494-513`).

### 3.4 Teardown flags

`DockerEnvironment.stop(delete)` (`environments/docker/docker.py:1230-1278`) **[ran E5]**:

| Setting | Command | Left behind after the trial |
| --- | --- | --- |
| default (`--delete`) | `down --rmi local --volumes --remove-orphans` | nothing |
| `--no-delete` | `down` | the image `<trial>__env-main` |
| `--ek keep_containers=true` (wins over `--delete`) | `stop` | stopped container (`Exited (137)`), network, image |

Before starting, Harbor also runs `down --remove-orphans` on the same project name to clear
stale containers (`environments/docker/docker.py:1119-1123`). That only helps when a trial name is reused.

### 3.5 CPU, memory, storage

Resource values come from the task's `[environment]` (`cpus`, `memory_mb`, `storage_mb`, `gpus`),
replaced by `--override-*` when given (`environments/base.py:468-481`). The policy decides how
they are applied (`environments/base.py:563-578`, `environments/docker/docker.py:598-611`,
`environments/docker/__init__.py:36-74`):

| Policy | Docker effect |
| --- | --- |
| `auto` (default) | Same as `limit` for Docker. |
| `limit` | `services.main.cpus` and `mem_limit` (hard caps). Requires a value. |
| `request` | Rejected: `docker environment does not support CPU resource requests.` |
| `guarantee` | Rejected for the same reason (needs request support). |
| `ignore` | No limits. |

Observed with `cpus = 1.5`, `memory_mb = 256`, `storage_mb = 1024` in `task.toml` **[ran E5]**:

| Run | `docker inspect` HostConfig | cgroup files in the container |
| --- | --- | --- |
| default | `NanoCpus=1500000000`, `Memory=268435456`, `MemorySwap=536870912`, `MemoryReservation=0`, `StorageOpt=null` | `cpu.max = 150000 100000`, `memory.max = 268435456`, `memory.swap.max = 268435456` |
| `--cpus ignore --memory ignore` | `NanoCpus=0`, `Memory=0` | `cpu.max = max`, `memory.max = max` |
| `--override-cpus 2 --override-memory-mb 512 --override-storage-mb 2048` | `NanoCpus=2000000000`, `Memory=536870912`, `StorageOpt=null` | `cpu.max = 200000 100000` |
| task with no `cpus`/`memory_mb` | `NanoCpus=0`, `Memory=0` | unlimited |

Consequences:

- **Storage is never enforced** by the Docker environment: `df` inside shows the whole Docker
  disk. `storage_mb` is recorded and ignored.
- Memory-limited containers may also use an equal amount of **swap** (Docker's default when only
  `mem_limit` is set).
- The CPU limit is a CFS quota, not a cpuset: `nproc` inside still reports 24.
- `--cpus limit` on a task without a `cpus` value fails with `CPU resource mode 'limit' requires
  a task value or numeric override.` This is raised during trial construction, so the **job
  aborts** with exit code 1, and `--dry-run` does not catch it. `--cpus request` is caught by
  preflight and by `--dry-run` **[ran E5, E15]**.
- GPUs become a Compose `nvidia` device reservation; `gpu_types` is ignored with a warning
  (`environments/docker/__init__.py:62-65`, `environments/docker/docker.py:272-277`) (not run).

### 3.6 Mounts and log directories

- **Default: no bind mounts.** `Mounts: []` on the container **[ran E5]**. Harbor creates
  `/logs/agent`, `/logs/verifier`, `/logs/artifacts` inside the container (mode 777) with an
  `exec` (`environments/docker/docker.py:1141`) and copies files out with `docker compose cp`:
  agent logs after the agent phase, `/logs/artifacts` into `artifacts/logs/artifacts/`, the
  verifier directory after the test script (`trial/trial.py:818-863`,
  `verifier/verifier.py:274-297`).
  Consequence: if the Harbor process dies mid-trial, whatever the agent wrote under `/logs` is
  still only inside the container.
- `--ek auto_mounting=true` binds the three directories from the trial directory instead
  (`<trial>/agent -> /logs/agent`, `<trial>/verifier -> /logs/verifier`,
  `<trial>/artifacts/logs/artifacts -> /logs/artifacts`, all `rw,z`) **[ran E5]**. On teardown
  Harbor then `chown`s them back to the host user (`environments/docker/docker.py:1214-1228`).
- `--mounts '[{"type":"bind","source":"/abs/host","target":"/state"}]'` adds user mounts to the
  main container only **[ran E5, E6]**. They are not propagated to a separate verifier
  environment (`trial/trial.py:108-135`).
- The reward is read from `/logs/verifier/reward.json` if present, else `reward.txt`
  (`verifier/verifier.py:299-308`).

### 3.7 Network modes

- Default task policy is `public` (`models/task/config.py:253-256`). The container joins a
  per-project bridge network `<project>_default` **[ran E5]**.
- `no-network` and `allowlist` are implemented only through an egress-control sidecar that needs
  the kernel option `CONFIG_NFT_FIB_INET`. Harbor probes for it by running
  `alpine:3.23.4@sha256:5b10f4...` once per process
  (`environments/docker/docker.py:135-141,1022-1054`).
- **On this workstation the probe fails**: the WSL2 kernel has `CONFIG_NFT_FIB=m` and
  `CONFIG_NFT_FIB_IPV4=m` but no `CONFIG_NFT_FIB_INET` **[ran E15]**. A task with
  `network_mode = "no-network"` aborts the whole job with `ValueError: network_mode='no-network'
  is not supported by EnvironmentType.DOCKER environment.` `--dry-run` reports OK for the same
  task.
- Working alternative on this machine: `--extra-docker-compose overlay.yaml` with
  `services: {main: {network_mode: none}}`. The container then has `NetworkMode: none`, the
  oracle trial passes, and the overlay's SHA-256 is recorded in `lock.json` **[ran E15]**. Harbor
  still believes the policy is `public`.

### 3.8 Cleanup, and what Ctrl-C or a crash leaves behind

**[ran E3]**, eight 6-second tasks, `-n 2`, signal sent when two trials were done and two were
in the agent phase:

| Signal | Exit code | Exit after | Trial directories | Docker leftovers |
| --- | --- | --- | --- | --- |
| SIGINT to the process | 130 | 4.3 s | 2 done; 2 with `result.json` = `CancelledError`; 4 never created | none |
| SIGINT to the process group (terminal Ctrl-C) | 130 | 4.3 s | same | none |
| SIGTERM | 130 | 4.3 s | same | none |
| SIGINT twice, 1 s apart | 130 | 1.2 s | 2 with `CancelledError` results | **2 running containers, 2 networks, 2 images** |
| SIGKILL | -9 | 0.1 s | 2 done; 2 with only `config.json`, `lock.json`, `trial.log` | **2 running containers, 2 networks, 2 images, 6 dirs in `/tmp`** |

- SIGTERM is converted to `KeyboardInterrupt` (`cli/jobs.py:413-414,2446`); cancelled trials
  record `CancelledError`, try to copy outputs, and tear down their environment under
  `asyncio.shield` (`trial/trial.py:618-628,2085-2099`).
- A second signal kills the process before the shielded `down` finishes. The results on disk
  look like ordinary cancellations, so nothing tells you containers were orphaned.
- Orphaned containers run `sleep infinity` and **never exit on their own**. `harbor job resume`
  does not clean them: resumed trials get new names, hence new project names. They were still
  running after the resume finished.
- The job-level `result.json` after SIGKILL still says `n_running_trials: 2`.
- Temp dirs after SIGKILL: three per in-flight trial under `/tmp` (`tmpXXXXXXXX/...compose...json`).

**Safe cleanup** (verified; removes only what belongs to the given project) **[ran E3]**:

```bash
# 1. find projects whose task lives under OUR tasks root and whose name is a Harbor session id
docker ps -a --format '{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.working_dir"}}' \
  | awk -F '\t' -v root="/abs/path/to/our/tasks" \
      '$1 ~ /__[a-z0-9]{7}__(env|verifier__.*)$/ && index($2, root "/") == 1 { print $1 }' | sort -u
# 2. for each such project (only while no Harbor job using those tasks is running):
docker compose -p "$project" down --rmi local --volumes --remove-orphans
```

`docker compose -p NAME down --rmi local` needs no compose files: it removed the container, the
network and the image built for that project in about 3.5 s. Images kept by `--no-delete` have no
container; remove them by name (`docker rmi <trial lower-case>__env-main`).

`harbor cache clean` is **not** a substitute and is unsafe on a shared machine: it deletes
`~/.cache/harbor` wholesale and runs `docker rmi -f` on every image named `alexgshaw/*`, `hb__*`
or `sb__*` (`cli/cache.py:48,66-72,121-136`). It does not match the images Harbor 0.28.0 builds
locally: with a kept `h2-fast-00__lluetwt__env-main` image present, `harbor cache clean --dry`
said `No matching Docker images found` **[ran E12]**.

---

## 4. Results on disk

### 4.1 Layout

Observed after `harbor run -p .scratch/h2/tasks/sleep8 -i h2-sleep-00 -a oracle -o
.scratch/h2/jobs --job-name smoke-1 -n 1` **[ran E1]**:

```
smoke-1/                          job directory = jobs_dir/job_name
├── config.json                   JobConfig, fully resolved, defaults included      (job.py:1134)
├── lock.json                     JobLock: resolved inputs, one TrialLock per trial (job.py:973-1005)
├── result.json                   JobResult without trial_results; rewritten on every
│                                 trial start, cancel and end                        (job.py:810-826)
├── job.log                       DEBUG log of the whole job; appended on resume     (job.py:269-284)
└── h2-sleep-00__MgkaC6M/         one directory per trial = trial_name
    ├── config.json               TrialConfig                                        (trial/trial.py:1218)
    ├── lock.json                 TrialLock, written when the Trial object is built  (trial/trial.py:1237-1246)
    ├── result.json               TrialResult, written once, at the very end         (trial/trial.py:678)
    ├── trial.log                 DEBUG log of this trial
    ├── exception.txt             traceback; only if an exception was recorded       (trial/trial.py:694)
    ├── agent/                    copied from /logs/agent (oracle: oracle.txt; exit-code.txt on failure)
    ├── verifier/                 copied from /logs/verifier: reward.txt or reward.json, test-stdout.txt
    └── artifacts/
        ├── manifest.json         list of {source, destination, type, status, service, exclude}
        └── logs/artifacts/       copied from /logs/artifacts
```

Path helpers: `models/trial/paths.py:85-350`. Multi-step tasks use `steps/<step>/{agent,verifier,
artifacts}` instead. `--record` adds `workspace/`. Agents that produce an ATIF trajectory write
`agent/trajectory.json`.

Notes:

- `result.json` is the completion marker. All three JSON writes are plain `write_text`, not
  atomic renames **[inferred from `job.py:818`, `trial/trial.py:678`]**; a reader polling a
  running job should tolerate a truncated file.
- A trial whose construction failed leaves a directory with `lock.json` and `trial.log` but no
  `config.json` and no `result.json` **[ran E15]**.
- Eight oracle trials occupy about 480 KB on ext4 (mostly directory blocks) **[ran E2]**.
- Do not put your own directories inside a job directory: resume deletes any subdirectory that
  has no `result.json` ([section 5](#5-resume-and-checkpointing)).

### 4.2 Job `result.json` (`JobResult`, `models/job/result.py:273-287`)

```json
{
    "schema_version": 1,
    "id": "2a972c77-3862-4954-a80e-e57316a8e9e5",
    "started_at": "2026-12-05T16:05:50.039836",
    "updated_at": "2026-12-05T16:06:03.025130",
    "finished_at": "2026-12-05T16:06:03.025130",
    "n_total_trials": 1,
    "stats": {
        "n_completed_trials": 1, "n_errored_trials": 0, "n_running_trials": 0,
        "n_pending_trials": 0, "n_cancelled_trials": 0, "n_retries": 0,
        "evals": {
            "oracle__sleep8": {
                "n_trials": 1, "n_errors": 0,
                "metrics": [{"mean": 1.0}],
                "pass_at_k": {},
                "reward_stats": {"reward": {"1.0": ["h2-sleep-00__MgkaC6M"]}},
                "exception_stats": {}
            }
        },
        "n_input_tokens": null, "n_cache_tokens": null, "n_output_tokens": null, "cost_usd": null
    }
}
```

| Field | Meaning |
| --- | --- |
| `id` | Job UUID; kept across resumes (`job.py:105-109`). |
| `started_at`, `finished_at` | **Naive local time** (`datetime.now()`, `job.py:1113,1239`). `started_at` is the first launch; `finished_at` is rewritten by every resume. `finished_at` is `null` while running and after an interruption (`job.py:1247-1255`). |
| `updated_at` | UTC with `Z` while the job runs (hook timestamps), naive local once finished. Mixed conventions in one file **[ran E3]**. |
| `n_total_trials` | Planned trials. |
| `stats.n_completed_trials` | Trials that have a result, **including errored and cancelled ones**. |
| `stats.n_errored_trials` | Trials with any recorded exception, including those with a valid reward (e.g. `AgentTimeoutError`). |
| `stats.n_running_trials`, `n_pending_trials` | Live counters; stale after a hard kill. |
| `stats.n_cancelled_trials` | Trials whose exception is `CancelledError`. |
| `stats.n_retries` | Attempts replaced by a retry in this job. Re-runs on resume do not count **[ran E4]**. |
| `stats.evals` | Keyed `"<agent>__<dataset>"` or `"<agent>__<model>__<dataset>"`; dataset is the dataset directory name, or `adhoc` for `-p <task>` (`models/job/result.py:59-66`). |
| `evals[*].n_trials` | Trials with a **valid reward** (not all trials). |
| `evals[*].n_errors` | Trials with an exception. |
| `evals[*].metrics` | One object per configured metric ([section 8](#8-metrics)). |
| `evals[*].pass_at_k` | `{"2": 1.0, ...}`; only for 0/1 single-key rewards and >= 2 samples. |
| `evals[*].reward_stats` | `{reward_key: {value_as_string: [trial names]}}`. Integer and float rewards give different keys (`"1"` vs `"1.0"`) **[ran E11]**. |
| `evals[*].exception_stats` | `{exception_type: [trial names]}`. |
| `n_input_tokens`, `n_cache_tokens`, `n_output_tokens`, `cost_usd` | Sums over trials, counting retried attempts too (`models/job/result.py:176-260`). `null` for oracle/nop. |

`trial_results` exists on the in-memory `JobResult` returned by `Job.run()` but is **never
written** to the file: every write passes `exclude_trial_results=True` (`job.py:1019,1026,1063,
1137,1242`) **[ran E11]**.

### 4.3 Trial `result.json` (`TrialResult`, `models/trial/result.py:93-191`)

Successful oracle trial, `config` elided **[ran E1]**:

```json
{
  "schema_version": 1,
  "id": "62c391e2-6042-4c44-bc96-0aab54108e61",
  "task_name": "h2/sleep-00",
  "trial_name": "h2-sleep-00__MgkaC6M",
  "trial_uri": "file:///home/.../.scratch/h2/jobs/smoke-1/h2-sleep-00__MgkaC6M",
  "task_id": {"path": ".scratch/h2/tasks/sleep8/h2-sleep-00"},
  "source": "sleep8",
  "task_checksum": "3d18a11836eaa1ef696001e2d68a9ac2f692441256aef5ecebaee0e747ccb02b",
  "config": { "...": "the TrialConfig, identical to config.json" },
  "agent_info": {"name": "oracle", "version": "1.0.0", "model_info": null},
  "agent_result": {"n_input_tokens": null, "n_cache_tokens": null, "n_output_tokens": null,
                   "cost_usd": null, "model_usage": null, "rollout_details": null, "metadata": null},
  "verifier_result": {"rewards": {"reward": 1.0}},
  "verifier_environment_mode": "shared",
  "exception_info": null,
  "started_at": "2026-12-05T21:05:50.055245Z",
  "finished_at": "2026-12-05T21:06:03.023138Z",
  "environment_setup": {"started_at": "...50.092026Z", "finished_at": "...52.641986Z"},
  "agent_setup":       {"started_at": "...52.642032Z", "finished_at": "...52.642079Z"},
  "agent_execution":   {"started_at": "...52.642148Z", "finished_at": "...58.906147Z"},
  "verifier":          {"started_at": "...59.129463Z", "finished_at": "...59.463003Z"},
  "step_results": null,
  "reward_valid": true
}
```

| Field | Meaning |
| --- | --- |
| `task_name` | `[task].name` from `task.toml` if present, else the task directory name (`models/task/task.py:79-82`). **Not** the same string as the trial-name prefix, which is always the directory name. |
| `trial_uri` | Absolute `file://` URI at run time; stale if the jobs directory is moved. |
| `source` | Dataset name or `null` for ad-hoc tasks. |
| `task_checksum` | Deprecated directory hash; use `lock.json` `task.digest`. |
| `agent_info.model_info` | `{name, provider}` or `null`. |
| `agent_result` | `AgentContext` (`models/agent/context.py:21-55`): token counts (`n_input_tokens` includes cache tokens), `cost_usd`, `model_usage` per model name (`{n_input_tokens, n_cache_tokens, n_output_tokens, cost_usd}`, backfilled from `agent/trajectory.json` when the agent does not report it, `trial/trial.py:1203-1209`), `rollout_details`, `metadata`. |
| `verifier_result.rewards` | `{"reward": x}` from `reward.txt`, or the whole object from `reward.json`. `null` if the verifier did not run or failed. |
| `exception_info` | `{exception_type, exception_message, exception_traceback, occurred_at, policy{should_retry, should_grade, has_valid_reward}}` plus `policy_override` when one applied. First exception only. |
| `started_at` ... `verifier` | **UTC, timezone-aware** (`trial/trial.py:259-260`). A phase that never started is `null`. |
| `reward_valid` | Computed: rewards present and every recorded exception has `has_valid_reward` (`models/trial/result.py:142-150`). This is the flag metrics use. It and `exception_info.policy` are pydantic computed fields (`models/trial/result.py:56-59`): they are written to the file, but `TrialResult.model_validate_json` ignores the stored values and recomputes them from `exception_type` with the loading Harbor's policy table (stored values flipped in a copy of the JSON loaded back unchanged) **[ran E11]**. Raw-JSON readers see the values as written. |
| `step_results` | Multi-step tasks: per-step `agent_result`, `verifier_result`, `exception_info`, timings. |

Timing caveats **[ran E2, E14, E16]**:

- The four phases do not add up to `finished_at - started_at`. For a 6 s oracle task: environment
  1.9 s + agent 6.3 s + verifier 0.3 s = 8.5 s of a 12.4 s trial. The other 3.8 s is log and
  artifact copying plus the 3.6 s `docker compose down`.
- Waiting for the trial semaphore happens before `started_at`. Waiting for an
  `--n-concurrent-agents` permit happens between `agent_setup.finished_at` and
  `agent_execution.started_at`.
- With retries, only the last attempt's timings exist.

Examples of error results **[ran E3, E8]**:

| Situation | `exception_type` | `verifier_result` | `reward_valid` | policy |
| --- | --- | --- | --- | --- |
| Interrupted during the agent phase | `CancelledError` (message empty) | `null` | false | no retry, no grade |
| Test script wrote no reward file | `RewardFileNotFoundError` | `null` | false | no retry |
| Solution exited 3 | `NonZeroAgentExitCodeError` | `{"reward": 0.0}` | **true** | no retry, graded |
| Agent timeout | `AgentTimeoutError` | `{"reward": 0.0}` | **true** | no retry, graded |
| `docker compose` failure | `RuntimeError` | `null` | false | retry |

### 4.4 `config.json` (job and trial)

- **Job `config.json`** is the `JobConfig` of [section 1.4](#14-schema), serialized with every
  default filled in (so `retry.exclude_exceptions` is the explicit 31-name list) and with
  `jobs_dir` exactly as given on the command line (relative paths stay relative)
  (`job.py:1134`) **[ran E1, E11]**. It is rewritten on every run and resume.
- **Trial `config.json`** is a `TrialConfig` (`models/trial/config.py:498-556`): `schema_version`
  1, `task {path | name+ref, git_url, git_commit_id, overwrite, download_dir, source}`,
  `trial_name`, `trials_dir` (the job directory), `install_only`, `timeout_multiplier` and the
  four per-phase multipliers, `agent` (one `AgentConfig`), `user_agent`, `environment`,
  `verifier`, `override_error_policy`, `artifacts`, `extra_instruction_paths`,
  `extra_instructions`, `job_id`, `source_trial`. The same object is embedded as `config` in the
  trial's `result.json` (checked equal) **[ran E11]**. `harbor trial schema` prints its JSON
  Schema.
- Two `TrialConfig`s are "the same trial" for resume purposes when everything except
  `trial_name` and `job_id` is equal (`models/trial/config.py:562-569`).

### 4.5 `lock.json`

Job lock (`JobLock`, `models/job/lock.py:272-295`): `schema_version` 3, `created_at` (UTC),
`harbor: {version: "0.28.0", is_editable: false}`, `n_concurrent_trials`, `retry`, and `trials`, a
list of `TrialLock`.

Trial lock (`TrialLock`, `models/job/lock.py:176-250`): `schema_version` 2, `task: {name,
version, type, digest, source, path, git_url, git_commit_id}`, `install_only`,
`timeout_multiplier` and the four per-phase multipliers, `agent`, `user_agent`, `environment`,
`verifier` (the `VerifierConfig` plus the resolved `environment_mode`), `artifacts`,
`override_error_policy`, `skills`, `bridge_inputs`, `source_trial`, and digests of optional
inputs (`extra_instructions`, `extra_docker_compose`, `user_persona`, `user_prompt_template`,
`bridge_prompt`). Both lock files are written with `exclude_none=True` (`job.py:1003-1004`,
`trial/trial.py:1237-1246`), so unset fields are absent. An oracle trial's lock has exactly
`schema_version`, `task`, `install_only`, `timeout_multiplier`, `agent`, `environment`,
`verifier`, `artifacts`, `override_error_policy`, `skills`, `bridge_inputs` **[ran E1]**.

- `task.digest` is `sha256:` over `task.toml`, `instruction.md`, `README.md`, `trajectory.json`
  and everything under `environment/`, `tests/`, `solution/`, `steps/`
  (`publisher/packager.py:29-100`). Other files in the task directory are not hashed, nor are
  files matched by the task's `.gitignore` (without one: `__pycache__/`, `*.pyc`, `.DS_Store`,
  `*.swp`, `*.swo`, `*~`).
- `task.name` in the lock is the **directory name**; `task.version` is `[task].version`.
- Lock equality (`models/job/lock.py:207-250,289-295`) compares the lock `schema_version`,
  **`n_concurrent_trials`, `retry`**, and the trial locks as an unordered collection. A trial
  lock compares the task **digest only** (`models/job/lock.py:88-89`, not name or path), the
  multipliers, and the agent, environment, verifier, artifact and error-policy settings.
  `created_at` and the `harbor` version block are not compared (source only; resuming under a
  different Harbor version was not tried). Resume depends on this.

### 4.6 Logs

- `job.log`: every Harbor logger message at DEBUG, all trials interleaved, no timestamps
  (`job.py:269-284`). Retry decisions appear only here.
- `trial.log`: the same messages for one trial.
- `agent/oracle.txt`: combined stdout/stderr of `solve.sh`. `verifier/test-stdout.txt`: combined
  output of `test.sh`.
- Secret scrubbing (`trial/trial.py:1267-1357`, `utils/env.py:7-9`): after `result.json` is
  written and before `end` hooks run, Harbor rewrites every text file in the trial directory,
  replacing the values of env variables whose **name** contains `KEY`, `SECRET`, `TOKEN` (not
  `TOKENS`), `PASSWORD`, `CREDENTIAL` or `AUTH`, case-insensitively; boolean-looking values such
  as `1` or `true` are skipped. The values are collected from the agent's extra env, the
  task's `[verifier.env]` and the job's `verifier.env` (plus the agent's model API key and MCP
  header credentials); the task's `[environment.env]` is not among the sources. Observed: a
  verifier that echoed its `H2_API_KEY` left `H2_API_KEY=[REDACTED]` in
  `verifier/test-stdout.txt` and the value appeared in no file of the job directory, while a
  variable named `H2_PLAIN` was left readable **[ran E17]**. Task env templates are not copied
  into `config.json`, `lock.json` or `result.json`; they exist only in `task.toml`. What the
  scrubber misses (including `job.log`) is covered in `docs/harbor/agents.md`, section 7.3.
- Console: results tables go to stdout. `harbor run` exits **0 even when trials errored**
  **[ran E6, E8]**; 130 after SIGINT/SIGTERM; 1 when the job aborts.
- With the virtualenv inside a git repository that has no commits, every Harbor process prints
  `fatal: bad revision 'HEAD'` to stderr. It comes from `scantree/_version.py` running `git
  describe`, and is harmless **[ran E1, with `GIT_TRACE=1`]**.

### 4.7 Trajectory format

Not produced by `oracle` or `nop`, so this is from source only. Agents that support it write
`agent/trajectory.json` in ATIF, `schema_version` `"ATIF-v1.0"` to `"ATIF-v1.8"`
(`models/trajectories/trajectory.py:12-107`):

- root: `schema_version`, `session_id`, `trajectory_id`, `agent {name, version, model_name,
  tool_definitions, extra}`, `steps[]` (at least one, `step_id` sequential from 1), `notes`,
  `final_metrics {total_prompt_tokens, total_completion_tokens, total_cached_tokens,
  total_cost_usd, total_steps, extra}`, `continued_trajectory_ref`, `extra`,
  `subagent_trajectories[]`.
- step (`models/trajectories/step.py:14-91`): `step_id`, `timestamp`, `source` (`system`, `user`,
  `agent`), `model_name`, `reasoning_effort`, `message` (string or content parts),
  `reasoning_content`, `tool_calls[] {tool_call_id, function_name, arguments, extra}`,
  `observation {results[] {source_call_id, content, subagent_trajectory_ref, extra}}`, `metrics
  {prompt_tokens, completion_tokens, cached_tokens, cost_usd, prompt_token_ids,
  completion_token_ids, logprobs, extra}`, `is_copied_context`, `llm_call_count`, `extra`.
- Extra keys are forbidden at every level (`model_config = {"extra": "forbid"}`).

---

## 5. Resume and checkpointing

### 5.1 The mechanism

`harbor job resume -p JOB_DIR [-f ERROR_TYPE ...]` (`cli/jobs.py:2481-2722`):

1. Requires `JOB_DIR` and `JOB_DIR/config.json` (`cli/jobs.py:2601-2608`).
2. **Filter step** (`cli/jobs.py:2610-2656`): deletes every trial directory whose **trial-level**
   `exception_info.exception_type` is in the filter set. Default set: `["CancelledError"]`
   (`cli/jobs.py:2500`). Passing `-f` **replaces** the default.
3. Loads `config.json`, overrides `jobs_dir`/`job_name` with the path given (`cli/jobs.py:2658-2662`). There
   is no option to change anything else.
4. `Job.create(config)` then, in `Job.__init__` (`job.py:296-383`):
   - `config.json` on disk must equal the config (everything except `job_name` and `debug`,
     `models/job/config.py:677-684`), else `FileExistsError: ... cannot be resumed with a
     different config`. Locations are rebound first (`jobs_dir` at `job.py:309-312`, each trial's
     `trials_dir` at `job.py:360-362`), so a job directory may be renamed, moved or addressed by
     a different path: a copy placed under another parent directory and resumed by absolute path
     ran nothing, kept every trial `result.json` byte-identical, and had its `config.json`
     rewritten with the new `jobs_dir` and `job_name` **[ran E17]**. Relative task paths are
     still resolved against the current working directory.
   - **Every subdirectory without `result.json` is deleted** (`job.py:320-328`).
   - Each remaining trial is loaded from its `result.json` and `config.json`.
5. Planned trials are matched one-to-one against existing ones by `TrialConfig` equality, which
   ignores `trial_name` and `job_id` (`job.py:398-428`, `models/trial/config.py:562-569`).
   Unmatched planned trials are the ones to run. An existing trial that matches nothing raises
   `ValueError: Existing trial config does not match planned job config.`
6. `Job.run()` rewrites `config.json`, then requires the freshly computed lock to equal
   `lock.json` (`job.py:989-1002`), else `FileExistsError: ... lock.json that does not match the
   resolved job lock`.

`harbor run` with the name of an existing job directory goes through steps 4-6 as well, without
the filter step. So **re-running the identical `harbor run --job-name X` command is itself a
resume**, and any difference in the command is an error **[ran E4]**.

### 5.2 What is kept and what is re-run

Verified matrix **[ran E3, E4]**:

| State of a trial before resume | `harbor job resume` (default filter) | Result directory afterwards |
| --- | --- | --- |
| Finished with a reward | kept, `result.json` byte-identical | same name |
| Finished with an error other than `CancelledError` (timeout, no reward, non-zero exit, `RuntimeError`, ...) | **kept, not re-run** | same name |
| `CancelledError` result (SIGINT/SIGTERM) | directory deleted, re-run | **new trial name** |
| Directory without `result.json` (SIGKILL) | directory deleted (silently), re-run | new trial name |
| Never started | run | new trial name |
| Error type named with `-f` | directory deleted, re-run | new trial name |

- After SIGINT at 2 done / 2 running / 4 pending: resume printed `Removing trial directory with
  CancelledError: ...` twice and ran 6 trials; the 2 finished trials were byte-identical.
- After SIGKILL in the same state: resume ran 6 trials; the two result-less directories vanished
  without a message.
- `-f AgentTimeoutError -f RewardFileNotFoundError` on a finished job re-ran exactly those two
  trials (and reproduced the same errors). `n_retries` stayed 0.
- **`-f AgentTimeoutError` alone left a `CancelledError` trial in place.** The job then reported
  complete with 3 valid trials and 1 exception. Always include `-f CancelledError` when passing
  any `-f`.
- A directory `my-analysis/` created inside the job directory was **deleted by resume**; a loose
  file survived.
- Job id and `started_at` are preserved; `finished_at` is replaced; `job.log` is appended.

### 5.3 What must be unchanged

| Change between first run and resume | Outcome **[ran E4]** |
| --- | --- |
| Nothing | Works. |
| `-n` different (via `harbor run`) | `FileExistsError: ... different config` |
| `--timeout-multiplier` different | same error |
| `--quiet` present vs absent | same error (`quiet` is part of the comparison) |
| `--debug` present vs absent | allowed |
| `config.json` edited: `n_concurrent_trials` 2 -> 6 | `FileExistsError: ... lock.json that does not match` |
| `config.json` **and** `lock.json` edited: `n_concurrent_trials` 2 -> 6 | Works; the resumed part ran 6 at a time. Unsupported hack. |
| A task file edited, even for a trial that already finished | lock mismatch error (digest changed). Reverting the edit makes resume work again. |
| A task directory added to the dataset | lock mismatch error |
| A task directory removed from the dataset | `ValueError: Existing trial config does not match planned job config.` |

A job is therefore pinned to an exact set of task contents, agents, environment settings,
retry settings and concurrency.

### 5.4 Is resume idempotent?

- **Trial data: yes.** Resuming a finished job runs nothing (0.9 s); every trial `result.json`
  stays byte-identical, and the job-level `config.json`, `lock.json` and `job.log` are unchanged
  **[ran E4, compared by SHA-256]**.
- **Job-level `result.json`: no.** `finished_at` and `updated_at` are rewritten each time, so
  `finished_at - started_at` grows. A job whose trials took 27 s showed `Total runtime: 8m 58s`
  after a later no-op resume.
- Errored trials are stable under repeated default resumes (never re-run).
- **A damaged trial `result.json` is survivable but leaves debris** (`job.py:330-355`)
  **[ran E17]**. With one `result.json` of a finished job truncated to half its size, resume
  printed `Skipping existing trial directory ... because result.json could not be parsed`,
  re-ran that task under a new trial name and finished with 4 valid trials, exit 0. The damaged
  directory **stayed in place** with its unparsable file, and a second resume ran nothing and
  left it there again. Any reader of a job directory must therefore tolerate trial directories
  whose `result.json` does not parse (a raw `json.loads` loop crashed on it).
- A trial directory with `result.json` but no `config.json` makes resume crash with
  `FileNotFoundError: ... config.json`, exit 1 (`job.py:357-359`) **[ran E17]**.

### 5.5 Similar features

- **Retries** inside one run ([section 2.5](#25-error-policy-and-retries)).
- **`--diff SOURCE_JOB`**: start a new job that reuses, regrades or reruns relative to an older
  job ([section 6.4](#64-job-diff)).
- **`harbor job regrade` / `harbor trial regrade`**: re-run verification only, from recorded
  artifacts, into a new job. Requires separate-mode verifiers (not run).
- **`harbor serve`**: a persistent queue with pause, resume, cancel and per-rollout retry
  ([section 6.6](#66-harbor-serve-a-persistent-queue)).
- **`harbor trial handoff`**: reopen an agent session interactively. Not a checkpoint mechanism.

---

## 6. Inspection tools

### 6.1 `harbor job`

Subcommands **[ran: `harbor job --help`]**: `start`, `resume`, `regrade`, `schema`, `upgrade`,
`init`, `share`, `download`, `summarize` (removed). See [section 1.1](#11-commands).

### 6.2 `harbor trial`

Subcommands **[ran: `harbor trial --help`]**: `start`, `schema`, `init`, `regrade`, `handoff`,
`download`, `summarize` (removed).

`harbor trial start -p TASK -a oracle --trials-dir DIR` runs one trial with no job around it and
writes a standalone trial directory (same layout, no job files) **[ran E12]**. It accepts
`-c` TrialConfig files and has `--agent-timeout`, `--agent-setup-timeout`, `--verifier-timeout`,
which `harbor run` lacks. No retries, no resume, default `--trials-dir trials`.

### 6.3 `harbor view`

`harbor view FOLDER [--port 8080-8089] [--host 127.0.0.1] [--jobs|--tasks] [--no-build]
[--server URL]` (`cli/view.py:170-312`). Serves a FastAPI app plus a bundled web UI. A folder is
treated as jobs if a subdirectory has `config.json`, as tasks if one has `task.toml`.

Read-only endpoints that returned 200 **[ran E12]**: `/api/health`, `/api/config`,
`/api/jobs?page_size=N`, `/api/jobs/{job}`, `/api/jobs/{job}/config`, `/api/jobs/{job}/trials`,
`/api/jobs/{job}/trials/{trial}`, `.../files`, `.../verifier-output`, `.../trajectory`,
`/openapi.json`.

**The viewer is not read-only.** Its OpenAPI document lists 16 mutating endpoints, including
`POST /api/run` (launches a detached `harbor run`, `viewer/server.py:1140-1195`), `DELETE
/api/jobs/{job_name}` (`viewer/server.py:1720`), `POST /api/jobs/{job}/summarize` and `.../trials/{trial}/
summarize` (LLM calls, `viewer/server.py:1556,2376`) and `POST /api/jobs/{job}/upload` (Harbor Hub, `viewer/server.py:1648`).
Keep it on `127.0.0.1` and do not use those buttons in this project. None of them was called.

### 6.4 Job diff

`harbor run ... --diff SOURCE_JOB_DIR [--dry-run] [-y]` (`cli/jobs.py:2278-2368`,
`job_diff.py`). For every planned trial it looks for a source trial with the same task name and
identical non-task inputs (`job_diff.py:369-370`), then decides by the task's `[task].version`
(`job_diff.py:352-366`):

| Source vs target version | Action |
| --- | --- |
| same version (digest must also be equal) | `reuse` |
| patch differs | `reuse` |
| minor differs | `regrade`; downgraded to `rerun` if the task has a shared-mode verifier |
| major differs, or pre-release/build differs | `rerun` |
| target task has no `[task].version` | `rerun` |
| source trial failed or is incomplete | `rerun` |
| non-task inputs differ (e.g. timeout multiplier) | `rerun` |

Observed **[ran E10]**: identical tasks gave `Reuse: 4/4`. With versions bumped to 1.0.1, 1.1.0,
2.0.0 the preview showed reuse, rerun (regrade impossible: shared verifier), rerun. Executing it
with `-y` created a new job containing **only the two rerun trials** (`n_total_trials: 2`) with
`source_jobs: [{action: diff, type: local, job_id, path}]` in its config. Reused results are not
copied; an analysis must read both job directories. Changing a task without bumping its version
is an error: `has version 1.0.0 in both source and target locks, but the digests differ`.

### 6.5 Job plan

- CLI: `--dry-run` prints the trial count and writes nothing; `--print-config` prints the
  resolved config **[ran E1, E7]**. `--dry-run` rejects unknown config keys. It does **not**
  construct environments, so it misses errors raised at trial construction
  ([P7](#pitfalls-observed)) **[ran E15]**.
- Python: `await JobPlan.from_config(config)` returns `task_configs`, `trial_configs`,
  `trial_locks` (with digests), `metrics`, without creating the job directory. `plan.aggregate(
  trial_results)` recomputes a `JobResult` offline and reproduced the on-disk stats
  (`job_plan.py:36-95,337-399`) **[ran E11]**.

### 6.6 `harbor serve`: a persistent queue

`harbor serve --host 127.0.0.1 --port 8390 --data-dir .harbor --max-concurrent N`
(`cli/serve.py:11-52`, `server/README.md`). A single-process server with a SQLite database that
accepts jobs (`harbor run --server URL -c job.json`, or the Python client `harbor.Harbor`),
schedules rollouts (= trials), and exposes pause/resume/cancel per job and rollout, retry per
rollout, read-only SQL views, and MCP tools. Its telemetry honours `HARBOR_TELEMETRY=0`
(`server/telemetry.py:374,731`).

Observed with the oracle agent **[ran E13]**:

- `--max-concurrent 2` is a global cap: a job with `n_concurrent_trials: 4` never had more than 2
  rollouts running. Per-job concurrency is the job's own value (`server/database.py:693`).
- Results live under `DATA_DIR/files/rollouts/<rollout uuid>/<trial name>/` with the normal
  trial layout; plus `files/jobs/<job id>/lock.json`, `harbor.sqlite3`, `secrets.key`.
- After `kill -9` of the server with 2 finished, 2 running, 4 queued: on restart the job was
  `paused`; the two interrupted rollouts were `finished` with `RuntimeError: Service
  interrupted; inspect provider resources before retrying.`; the four queued ones were `paused`.
  Nothing restarted by itself (matches `server/service.py:917-949`).
- `client.jobs.resume(job_id)` plus `client.rollouts.retry(rollout_id)` for the two interrupted
  rollouts finished the job: 10 rollouts, 8 with `is_latest_attempt`, mean reward 1.0 over 8.
- Retries keep the **same trial name**, so the retry's own `down --remove-orphans` removed the
  containers orphaned by the kill. No leftovers at the end.
- Task paths in a submitted config are resolved on the server's filesystem; `--path` needs
  `--repo` in server mode (`cli/jobs.py:1533-1538`).

### 6.7 `harbor cache`

Only `harbor cache clean [-f] [--dry] [--no-docker] [--no-cache-dir]` (`cli/cache.py:15-151`).
See the warning in [section 3.8](#38-cleanup-and-what-ctrl-c-or-a-crash-leaves-behind). `--dry`
is safe **[ran E12]**.

### 6.8 `harbor plugins`

Only `harbor plugins list`: lists entry points in the group `harbor.plugins`. Here: `No Harbor
plugins installed.` **[ran]**. A plugin is any class with `async on_job_start(job)` and `async
on_job_end(job_result)` (`models/job/plugin.py:11-26`), attached with `--plugin module:Class`
and `--pk key=value` on `run` and `resume` (`cli/job_plugins.py:25-103`). `on_job_start` receives
the `Job`, so a plugin can register trial hooks. `on_job_end` receives the in-memory `JobResult`
after the summary tables are printed, and only when `job.run()` returned normally
(`cli/jobs.py:2392-2424`); an exception inside it is logged, not raised
(`cli/job_plugins.py:94-103`).

Verified with a small plugin module on `PYTHONPATH` **[ran E17]**: `--plugin h2plugin:Recorder
--pk out=FILE --pk tag=demo` constructed `Recorder(out=FILE, tag="demo")`; its log shows
`on_job_start` (1 trial, `is_resuming=False`), then the trial `end` hook the plugin registered,
then `on_job_end` with `trial_results` of length 1. The plugin is **not recorded** in
`config.json` or `lock.json`, so it has to be passed again to `harbor job resume`. Plugins are a
CLI feature: `Job` itself has no plugin code, so the Python API uses `job.add_hook` directly. The
interrupted path (no `on_job_end`) is from source, not run.

### 6.9 Other commands in this area

- `harbor environment list`, `harbor environment schema docker` **[ran]**.
- `harbor analyze`, `harbor check`: LLM-backed (default agent `claude-code`). Never run here.
- Hidden: `harbor sweeps run` (repeated jobs dropping solved tasks), `harbor traces export`
  (Hugging Face / OTel export) (`cli/main.py:163-169`). Not run.

---

## 7. The Python API

`__init__.py:97-173` lazily exports `Job`, `JobPlan`, `JobConfig`, `RetryConfig`,
`DatasetConfig`, `JobResult`, `JobStats`, `TrialResult`, `TrialConfig`, `TrialPaths`,
`TrialEvent`, `TrialHookEvent`, `TrialQueue`, `Trial`, `Harbor`, `AsyncHarbor` and more. Two name
traps: `harbor.AgentConfig`, `harbor.EnvironmentConfig`, `harbor.VerifierConfig` and
`harbor.TaskConfig` are the **task-file** models. The run-time ones are
`harbor.TrialAgentConfig`, `TrialEnvironmentConfig`, `TrialVerifierConfig`, `TrialTaskConfig` (or
import from `harbor.models.trial.config`).

### 7.1 Launch a job **[ran E11]**

```python
import asyncio
from pathlib import Path
from harbor import DatasetConfig, Job, JobConfig, TrialEvent, TrialHookEvent
from harbor.models.trial.config import AgentConfig

async def main() -> None:
    config = JobConfig(
        job_name="api-doc-snippet",
        jobs_dir=Path(".scratch/h2/jobs"),
        n_concurrent_trials=4,
        quiet=True,
        agents=[AgentConfig(name="oracle")],
        datasets=[DatasetConfig(path=Path(".scratch/h2/tasks/sleep8"), n_tasks=4)],
    )
    job = await Job.create(config)          # Job(config) directly raises: use create()
    print(len(job), job.id, job.job_dir, job.is_resuming)

    async def on_event(event: TrialHookEvent) -> None:
        print(event.event.value, event.trial_name)
    for trial_event in TrialEvent:          # start, environment-start, agent-start, agent-end,
        job.add_hook(trial_event, on_event) # verification-start, end, cancel

    result = await job.run()                # JobResult; result.trial_results is populated here
    for trial in result.trial_results:
        print(trial.trial_name, trial.verifier_result.rewards, trial.reward_valid)

asyncio.run(main())
```

Output: `len(job)=4`, four trials with `rewards={'reward': 1.0}`, hook events in the order start,
environment-start, agent-start, agent-end, verification-start, end for each trial, and
`len(result.trial_results)=4` while the file on disk has no `trial_results` key.

- `Job.create` (`job.py:171-230`) does the same validation and task resolution as the CLI, minus
  the CLI's Docker preflight and its interactive prompts.
- Hooks are `async def (TrialHookEvent)`; the event carries `config`, `result`, `lock`,
  `timestamp` (`trial/hooks.py:17-56`). Hooks are awaited in line: a slow hook slows the trial,
  and an exception in a hook propagates.
- `Job.run()` adds a console log handler and prints a progress bar even with `quiet=True`.
- The CLI wraps its coroutine in `run_async` (`cli/utils.py:147-164`), which adds cleanup for
  shared HTTP clients. Plain `asyncio.run` worked for local Docker.
- SIGINT handling is the caller's: `asyncio.run` turns Ctrl-C into cancellation, which Harbor
  handles as in [section 3.8](#38-cleanup-and-what-ctrl-c-or-a-crash-leaves-behind). The SIGTERM
  handler is installed only by the CLI (`cli/jobs.py:2446`).

### 7.2 Plan without running, and resume **[ran E11]**

```python
from harbor import JobPlan
plan = await JobPlan.from_config(config)          # no job directory is created
for trial_config, trial_lock in zip(plan.trial_configs, plan.trial_locks, strict=True):
    print(trial_config.trial_name, trial_config.agent.name, trial_lock.task.digest)
```

Resume through the API is `Job.create` on a config whose `jobs_dir/job_name` already exists. It
does **not** apply the CLI's filter, so remove unwanted trials first:

```python
import shutil
from harbor import Job, JobConfig, TrialResult
from harbor.models.trial.paths import TrialPaths

for trial_dir in (p for p in job_dir.iterdir() if p.is_dir()):
    path = TrialPaths(trial_dir).result_path
    if path.exists():
        r = TrialResult.model_validate_json(path.read_text())
        if r.exception_info and r.exception_info.exception_type in {"CancelledError"}:
            shutil.rmtree(trial_dir)
config = JobConfig.model_validate_json((job_dir / "config.json").read_text())
config.jobs_dir, config.job_name = job_dir.parent, job_dir.name
job = await Job.create(config)                    # job.is_resuming is True
result = await job.run()
```

Without the removal the cancelled trial was kept and the job finished with `n_errored=1`; with
it, the trial was re-run and the job finished clean.

### 7.3 Load results **[ran E11]**

There is no dedicated loader; the supported route is the pydantic models:

```python
from harbor.models.job.config import JobConfig
from harbor.models.job.lock import JobLock, TrialLock
from harbor.models.job.result import JobResult
from harbor.models.trial.config import TrialConfig
from harbor.models.trial.paths import TrialPaths
from harbor.models.trial.result import TrialResult

job = JobResult.model_validate_json((job_dir / "result.json").read_text())   # trial_results == []
cfg = JobConfig.model_validate_json((job_dir / "config.json").read_text())
lock = JobLock.model_validate_json((job_dir / "lock.json").read_text())
for trial_dir in sorted(p for p in job_dir.iterdir() if p.is_dir()):
    paths = TrialPaths(trial_dir)
    if not paths.result_path.exists():
        continue                                   # running, killed, or not a trial
    trial = TrialResult.model_validate_json(paths.result_path.read_text())
    rewards = trial.verifier_result.rewards if trial.verifier_result else None
    errors = [e.exception_type for e in trial.recorded_exceptions()]
    n_in, n_cache, n_out, cost = trial.compute_token_cost_totals()
```

Checked on two job directories: every key in every JSON file is a declared model field (no
undeclared keys), and dumping the loaded models reproduces the files, with one exception: an
integer reward key `"1"` in `reward_stats` comes back as `"1.0"`.

`harbor.viewer.scanner.JobScanner(jobs_dir)` (`viewer/scanner.py:39-116`) offers `list_jobs()`,
`list_trials(job)`, `get_job_result(job)`, `get_trial_result(job, trial)`; it returns `None`
instead of raising on unparsable files. It is internal to the viewer but worked.

Raw JSON is equally workable and avoids importing Harbor in analysis code. Remember the two
time conventions (job: naive local; trial: UTC).

### 7.4 Lower level

- `Trial.create(TrialConfig)` + `await trial.run()` runs one trial (`trial/trial.py:470-532,
  609-643`); `harbor trial start` does exactly this.
- `TrialQueue(n_concurrent, retry_config).submit(trial_config)` returns a coroutine with the
  semaphore and retry logic but no job files (`trial/queue.py:225-241`). Not run directly.
- `harbor.Harbor` / `AsyncHarbor` are HTTP clients for `harbor serve` (`client.py:165-392`)
  **[ran E13]**.

---

## 8. Metrics

Job-level metrics are computed per `evals` key (agent, model, dataset) from trial rewards
(`job.py:1195-1234`, live version `job.py:779-795`).

1. **Which trials count.** Only trials with `reward_valid == True`: a rewards object exists and
   no recorded exception has `has_valid_reward=False` (`job.py:1209-1215`,
   `models/trial/result.py:142-150`). Everything else is **left out of the list**, not counted
   as zero.
2. **Which metrics.** `config.metrics` (types `sum`, `min`, `max`, `mean`, `uv-script`); if a
   dataset ends up with none, a single `Mean` is used (`job.py:855-857`). Registry and package
   datasets can add their own.
3. **How a metric aggregates** (`metrics/base.py:14-35`):
   - If all rewards share one key (or there are none), the result is `{"<metric>": value}`,
     e.g. `{"mean": 0.75}`, using each trial's single value.
   - If more than one distinct key appears across trials, the result has one entry per key, and
     a trial lacking a key contributes **0** for it.
4. `uv-script` writes the rewards as JSON lines and runs `uv run script.py -i in -o out`
   (`metrics/uv_script.py:10-48`) (not run).
5. `pass_at_k` (`utils/pass_at_k.py:31-94`): only when every valid reward has exactly one key
   with value 0 or 1; grouped by `task_name`; `k` in {2, 4, 8, ...} and {5, 10, ...} up to the
   minimum number of valid samples per task; unbiased estimator `1 - C(n-c, k)/C(n, k)`.
6. The dataset is recovered by splitting the evals key on `"__"` and taking the last part
   (`job.py:1227`, `job_plan.py:391-394`). **A dataset directory whose name contains `__` gets
   no metrics at all, silently**: a job on a dataset directory named `und__score` finished with
   reward 1.0, exit 0 and `evals["oracle__und__score"] = {n_trials: 1, metrics: [], reward_stats:
   {"reward": {"1.0": [...]}}}`, and the summary table had no metric column; `JobPlan.aggregate`
   gives the same empty list **[ran E17]**. The lookup key becomes `score`, which is missing
   from a `defaultdict(list)` (`job.py:833`).

Worked example **[ran E8]**: five oracle trials in one dataset.

| Trial | Exception | Rewards | Counted |
| --- | --- | --- | --- |
| `h2-ok` | none | `{"reward": 1.0}` | yes |
| `h2-fail-solve` | `NonZeroAgentExitCodeError` | `{"reward": 0.0}` | yes |
| `h2-timeout` | `AgentTimeoutError` | `{"reward": 0.0}` | yes |
| `h2-reward-json` | none | `{"correctness": 1, "style": 0.5}` | yes |
| `h2-fail-noreward` | `RewardFileNotFoundError` | none | **no** |

Harbor reported `n_trials: 4`, `n_errors: 3`, `metrics: [{"correctness": 0.25, "reward": 0.25,
"style": 0.125}]`: each key averaged over the 4 counted trials with missing keys as 0. The trial
without a reward is absent from the denominator. Had it been counted as 0, `reward` would be
0.2.

The CLI summary column "Trials" is `n_trials` (valid rewards), not the number of trials run.

---

## 9. Empirical record

All commands were run as
`wsl.exe -d Ubuntu --cd /home/atharv/projects/CascadeBench -e bash -lc 'source scripts/env.sh && ...'`.
Helper scripts are in `.scratch/h2/` (gitignored); tasks in `.scratch/h2/tasks/`, jobs in
`.scratch/h2/jobs/`. Times are UTC unless stated.

### Tasks

Generated by `.scratch/h2/make_tasks.py`, except `cache` (written by `cache_test.sh`), `nonet`
(made by hand) and `hostenv` (written by `extra_checks.sh`). Every task except `broken` (whose
Dockerfile says `FROM localhost:1/h2-does-not-exist:nope`) uses one base image pinned by digest:
`debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e`.

| Dataset | Tasks | Content |
| --- | --- | --- |
| `sleep8` | `h2-sleep-00` .. `07` | `environment/Dockerfile` = `FROM <digest>` + `WORKDIR /app`. `solution/solve.sh` sleeps 6 s and writes `/app/result.txt`. `tests/test.sh` writes 1 or 0 to `/logs/verifier/reward.txt`. `task.toml` has `[task] name = "h2/sleep-NN"`, `version = "1.0.0"`, agent timeout 120 s. |
| `prebuilt8` | `h2-pre-00` .. `07` | Same scripts, but no Dockerfile and no `[task]` table: `[environment] docker_image = "<digest>"`. |
| `fast4` | `h2-fast-00` .. `03` | Like `sleep8` with a 1 s sleep. Copies made by the test scripts: `fast4v2` (versions 1.0.0, 1.0.1, 1.1.0, 2.0.0, each bump with a small edit), `fast4v3` (one instruction edited, version unchanged), `mut4` (an instruction edited and reverted, E4), `grow4` (a task added, then two removed, E4). |
| `misc` | 5 tasks, no `[task]` table | ok; no reward file; solution exits 3; agent timeout 3 s vs 30 s sleep; multi-key `reward.json`. |
| `limits`, `broken`, `flaky`, `cache`, `nonet` | 1 each, no `[task]` table | `cpus=1.5, memory_mb=256, storage_mb=1024`; unbuildable `FROM`; fails once then passes (state in a host mount); slow unique `RUN` layer; `network_mode = "no-network"`. |
| `hostenv` | `h2-hostenv` | Copy of `h2-fast-00` plus `[verifier.env] H2_API_KEY = "${H2_HOST_API_KEY}"`, `H2_PLAIN = "${H2_HOST_PLAIN:-plain-default}"`; `test.sh` also echoes both values (E17). |

### E1. Smoke

```
harbor run -p .scratch/h2/tasks/sleep8 -a oracle -o .scratch/h2/jobs --job-name smoke-dry -n 2 --dry-run
  -> "Dry run OK — 8 trial(s); nothing was run."  (no job directory created)
harbor run -p .scratch/h2/tasks/sleep8 -i h2-sleep-00 -a oracle -o .scratch/h2/jobs --job-name smoke-1 -n 1
  -> exit 0, "Total runtime: 12s", reward 1.0; /usr/bin/time: 13.9 s wall, max RSS 121 MB
docker events --since 30m --filter type=image
  -> 21:05:51 tag h2-sleep-00__mgkac6m__env-main:latest ; 21:06:02 untag + delete
GIT_TRACE=1 harbor run ... -> "git describe --tags --dirty --always --long ..." then "fatal: bad revision 'HEAD'"
```

A first prebuilt-image attempt with `workdir = "/app"` (absent in the image) failed as described
in [section 3.2](#32-build-or-pull); the `prebuilt8` tasks were regenerated without `workdir`.

### E2. Concurrency sweep

`.scratch/h2/sweep.sh` runs, for each level,
`harbor run -p .scratch/h2/tasks/<dataset> -a oracle -n <c> -o .scratch/h2/jobs --job-name
sweep-<dataset>-c<c>-<rep> --quiet` under `.scratch/h2/run_measured.py`, which records wall-clock
and samples every 0.2 s the summed RSS of the Harbor process and all its descendants (the
`docker`, `docker-compose`, `docker-buildx` CLI processes). Container memory is the sum of
`docker stats` for containers named `h2-*`. All runs: 8 trials, 8 rewards of 1.0, exit 0, no
leftover containers, networks or images.

| Dataset | `-n` | Rep | Wall (s) | Trials/min | Peak process-tree RSS (MB) | Peak procs | Peak containers | Peak container mem (MB) | Mean trial (s) | env / agent / verifier / other (s) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sleep8 (build) | 1 | a | 99.9 | 4.8 | 243 | 7 | 1 | 3.1 | 12.4 | 1.9 / 6.3 / 0.3 / 3.8 |
| sleep8 | 1 | b | 108.9 | 4.4 | 336 | 12 | 1 | 2.0 | 13.5 | 2.3 / 6.4 / 0.6 / 4.2 |
| sleep8 | 2 | a | 51.2 | 9.4 | 306 | 7 | 2 | 3.2 | 12.5 | 2.0 / 6.3 / 0.3 / 3.9 |
| sleep8 | 2 | b | 56.0 | 8.6 | 342 | 10 | 2 | 3.2 | 13.6 | 2.5 / 6.5 / 0.5 / 4.2 |
| sleep8 | 4 | a | 27.6 | 17.4 | 478 | 13 | 4 | 6.5 | 13.1 | 2.1 / 6.3 / 0.4 / 4.4 |
| sleep8 | 4 | b | 28.0 | 17.1 | 517 | 13 | 4 | 6.5 | 13.4 | 2.1 / 6.3 / 0.4 / 4.6 |
| sleep8 | 8 | a | 17.6 | 27.2 | 888 | 24 | 8 | 12.5 | 15.6 | 3.0 / 6.3 / 0.4 / 5.8 |
| sleep8 | 8 | b | 17.9 | 26.8 | 943 | 25 | 8 | 12.9 | 16.2 | 3.1 / 6.3 / 0.5 / 6.2 |
| prebuilt8 (no build) | 1 | a | 98.0 | 4.9 | 280 | 5 | 1 | 2.3 | 12.1 | 1.5 / 6.4 / 0.4 / 3.9 |
| prebuilt8 | 2 | a | 48.9 | 9.8 | 308 | 10 | 2 | 3.4 | 11.9 | 1.3 / 6.3 / 0.4 / 4.0 |
| prebuilt8 | 4 | a | 26.7 | 18.0 | 431 | 15 | 4 | 6.8 | 12.6 | 1.6 / 6.3 / 0.4 / 4.3 |
| prebuilt8 | 8 | a | 16.0 | 30.0 | 528 | 17 | 8 | 12.5 | 14.0 | 1.8 / 6.3 / 0.4 / 5.4 |
| sleep8, `-k 2` (16 trials) | 16 | - | 21.8 | 44.0 | 1483 | 43 | 16 | 24.1 | 18.6 | 4.3 / 6.4 / 0.5 / 7.3 |

Reading:

- Speed-up over `-n 1` (sleep8, mean of reps): 1.95x at 2, 3.75x at 4, 5.9x at 8. The agent phase
  stays at 6.3 s; fixed overhead per trial grows from about 6 s to about 10 s at `-n 8` and 12 s
  at `-n 16`. The largest single item is the teardown (`down` took 3.6 s for a lone trial, E14).
- Host-side memory is dominated by Docker CLI processes, not Python. Harbor itself peaked at
  121 MB (max RSS in E1). Each additional concurrent trial added about 85 to 95 MB of peak
  process-tree RSS when images are built (888 to 943 MB at `-n 8`, 1483 MB at `-n 16`) and about
  35 MB with prebuilt images (528 MB at `-n 8`). RSS sums count shared pages more than once, so
  these are upper bounds.
- The trivial containers used 1.5 MB each. Real workloads will dominate everything here.
- Not measured: memory of the Docker daemon and BuildKit (they live in the Docker Desktop VM
  namespace). System-wide "used" memory was recorded but is unusable: other agents were running
  Docker workloads at the same time (deltas ranged from 0.2 to 6.1 GB with no relation to `-n`).
  Rep b at `-n 1` and `-n 2` was visibly slowed by that; rep a is the cleaner series.
- Job-level `finished_at - started_at` matched wall-clock minus about 1 s, except for the two jobs
  that were later resumed in E4, which then showed 541 s and 509 s.

### E3. Interrupt and resume

`.scratch/h2/interrupt_test.sh <label> <INT|TERM|KILL> <proc|group> 2` starts
`harbor run -p .scratch/h2/tasks/sleep8 -a oracle -n 2 -o .scratch/h2/jobs --job-name int-<label>
--quiet` in its own session, sends the signal once two trials have a `result.json` and a
running trial is at least 3 s old (16.3-16.5 s after launch; the two running trials were 2.7 and
3.0 s old, both inside the agent's `sleep`), snapshots the job directory and
Docker, waits 25 s, runs `harbor job resume -p .scratch/h2/jobs/int-<label>`, and snapshots
again.

| Label | Signal sent after | Exit code, delay | After signal: done / cancelled result / no result / not started | Docker after signal (t+0 and t+25 s) | Resume: wall, kept identical, removed, created | Docker after resume |
| --- | --- | --- | --- | --- | --- | --- |
| `sigint-group` | 16.4 s | 130, 4.3 s | 2 / 2 / 0 / 4 | nothing | 39.3 s, 2, 2, 6 | nothing |
| `sigint-proc` | 16.3 s | 130, 4.3 s | 2 / 2 / 0 / 4 | nothing | 38.6 s, 2, 2, 6 | nothing |
| `sigterm-proc` | 16.5 s | 130, 4.3 s | 2 / 2 / 0 / 4 | nothing | 38.9 s, 2, 2, 6 | nothing |
| `sigkill-proc` | 16.3 s | -9, 0.1 s | 2 / 0 / 2 / 4 | 2 containers `Up`, 2 networks, 2 images, both times | 39.5 s, 2, 2, 6 | **the same 2 containers, 2 networks, 2 images** |

In every case the final job had 8 trials, 8 rewards of 1.0, one result per task, the original job
id and `started_at`, and unchanged `config.json` and `lock.json`. Job stats right after SIGINT:
`n_completed_trials=4, n_errored_trials=2, n_cancelled_trials=2, n_pending_trials=4,
finished_at=null`. After SIGKILL: `n_completed_trials=2, n_running_trials=2, n_pending_trials=4`.

The SIGKILL orphans were then removed with `docker compose -p h2-sleep-02__pxmrjos__env down
--rmi local --volumes --remove-orphans` (3.5 s, removed container, network, image) and
`.scratch/h2/cleanup_orphans.sh /home/atharv/projects/CascadeBench/.scratch/h2/tasks --apply`
(the label-based rule in [section 3.8](#38-cleanup-and-what-ctrl-c-or-a-crash-leaves-behind)).

Double SIGINT (`.scratch/h2/double_sigint.py`): first signal at 4.8 s, second 1 s later; exit 130
after 1.2 s; two `CancelledError` results; two containers `Up`, two networks, two images left.
Cleaned with the same script.

### E4. Resume cases

`.scratch/h2/resume_cases.sh`. Results are in [sections 5.2-5.4](#52-what-is-kept-and-what-is-re-run).
Commands, in order:

```
harbor job resume -p .scratch/h2/jobs/sweep-sleep8-c8-a          # twice; finished job
harbor run -p .scratch/h2/tasks/sleep8 -a oracle -n 4 -o .scratch/h2/jobs --job-name sweep-sleep8-c4-a --quiet        # same command again
harbor run ... -n 2 ... --job-name sweep-sleep8-c4-a --quiet     # FileExistsError
harbor run ... -n 4 --timeout-multiplier 2 ...                   # FileExistsError
harbor run ... -n 4 ... --quiet --debug                          # exit 0
harbor run ... -n 4 ...            (no --quiet)                  # FileExistsError
harbor run -p .scratch/h2/tasks/misc -a oracle -n 5 -o .scratch/h2/jobs --job-name misc-oracle --quiet
harbor job resume -p .scratch/h2/jobs/misc-oracle                # nothing re-run
harbor job resume -p .scratch/h2/jobs/misc-oracle -f AgentTimeoutError -f RewardFileNotFoundError   # 2 re-run
harbor job resume -p .scratch/h2/jobs/int-filter-replace -f AgentTimeoutError    # cancelled trial kept
harbor job resume -p .scratch/h2/jobs/int-filter-replace                         # cancelled trial re-run
mkdir .scratch/h2/jobs/extradir/my-analysis; harbor job resume -p .scratch/h2/jobs/extradir    # directory deleted
(edit n_concurrent_trials in config.json)             harbor job resume -p .scratch/h2/jobs/int-editconc   # lock mismatch
(edit it in lock.json too)                            harbor job resume -p .scratch/h2/jobs/int-editconc   # ok, max overlap 6
(append a line to mut4/h2-fast-00/instruction.md)     harbor job resume -p .scratch/h2/jobs/taskchanged    # lock mismatch
(add / remove a task directory in grow4)              harbor job resume -p .scratch/h2/jobs/taskadded      # lock mismatch / ValueError
```

### E5. Container inspection

`.scratch/h2/inspect_running.sh <label> .scratch/h2/tasks/limits [flags]` starts a one-trial job,
runs `docker inspect` and reads `/sys/fs/cgroup/{cpu.max,memory.max,memory.swap.max}` in the
running container, then lists `h2-*` Docker resources after the job. Flags tried: none; `--cpus
ignore --memory ignore`; `--override-cpus 2 --override-memory-mb 512 --override-storage-mb 2048`;
`--ek auto_mounting=true`; `--ek keep_containers=true`; `--no-delete`; `--force-build`;
`--mounts '[{"type":"bind","source":".../state-mount","target":"/state"}]'`. Results in
[sections 3.4-3.6](#34-teardown-flags). Also:

```
harbor run -p .scratch/h2/tasks/limits ... --cpus request       -> ValueError: docker environment does not support CPU resource requests.   (exit 1, no job dir)
harbor run -p .scratch/h2/tasks/limits ... --memory guarantee   -> ValueError: docker environment does not support memory resource requests.
harbor run -p .scratch/h2/tasks/sleep8/h2-sleep-00 ... --cpus limit -> ValueError: CPU resource mode 'limit' requires a task value or numeric override.  (exit 1; job dir with pending=1)
harbor run -p .scratch/h2/tasks/limits ... --ek no_such_option=1 -> Invalid kwargs for environment 'docker': Unknown option 'no_such_option'.
```

### E6. Retries

`.scratch/h2/retry_cases.sh`:

```
harbor run -p .scratch/h2/tasks/broken -a oracle -n 1 --max-retries 2 --debug -o .scratch/h2/jobs --job-name retry-broken --quiet
  -> 1m35s; "failed with exception RuntimeError. Retrying in 1.00 seconds..." x2; "Not retrying trial because the maximum number of retries has been reached"; n_retries=2; exit 0
harbor run -c .scratch/h2/configs/retry_flaky.yaml --quiet
  -> "failed with exception NonZeroAgentExitCodeError. Retrying in 1.50 seconds..."; attempts counter on host = 2; reward 1.0; n_retries=1; n_errored_trials=0
harbor run -p .scratch/h2/tasks/flaky/h2-flaky -a oracle -n 1 --max-retries 2 --debug --mounts '[...]' ... --job-name retry-flaky-default --quiet
  -> "Not retrying trial because an error is excluded by the retry policy"; attempts counter = 1; reward 0.0
```

### E7. Config precedence

`.scratch/h2/precedence.sh` runs `harbor run ... --print-config` for fifteen flag/file
combinations ([section 1.5](#15-precedence)). Also `harbor job upgrade
.scratch/h2/configs/legacy_v1.yaml` (prints the v2 form) and `harbor job upgrade --check` (exit 1,
`needs upgrade: ... (unversioned (v1) -> v2)`).

### E8. Failure modes and metrics

`harbor run -p .scratch/h2/tasks/misc -a oracle -n 5 -o .scratch/h2/jobs --job-name misc-oracle
--quiet` -> exit 0; table "Trials 4, Exceptions 3, Correctness 0.250, Reward 0.250, Style 0.125"
([section 8](#8-metrics)).

### E9. Caching

`.scratch/h2/cache_test.sh` (Dockerfile: `FROM <digest>`, `RUN sleep 6 && echo <nonce> >
/built-marker`, `WORKDIR /app`):

| Job | Flags | `environment_setup` | Images left |
| --- | --- | --- | --- |
| A | `-n 2 -k 2` (same task twice, concurrently) | 8.51 s and 8.66 s | none |
| B | `-n 1` | 1.81 s | none |
| C | `-n 1 --force-build` | 1.88 s | none |
| D1 | `-n 1 --no-delete` | 1.80 s | `h2-cache__8cp6wkf__env-main` |
| D2 | `-n 1 --no-delete` | 1.89 s | the above plus `h2-cache__4aaziqo__env-main` |

### E10. Diff

`.scratch/h2/diff_cases.sh`, source job `.scratch/h2/jobs/extradir` (fast4 at 1.0.0):

```
harbor run -p .scratch/h2/tasks/fast4 -a oracle -n 4 ... --diff .scratch/h2/jobs/extradir --dry-run     -> Reuse 4/4
harbor run -p .scratch/h2/tasks/fast4v2 ... --diff .scratch/h2/jobs/extradir --dry-run                  -> Reuse 2/4, Regrade 0/4, Rerun 2/4
harbor run -p .scratch/h2/tasks/fast4v2 ... --job-name diff-v2 --diff .scratch/h2/jobs/extradir -y      -> job with 2 trials
harbor run -p .scratch/h2/tasks/fast4v3 ... --diff ... --dry-run   (content changed, same version)     -> Error: ... digests differ (exit 1)
harbor run -p .scratch/h2/tasks/misc ... --diff .scratch/h2/jobs/misc-oracle --dry-run                  -> Rerun 5/5 "target task has no semantic version"
harbor run -p .scratch/h2/tasks/fast4 ... --timeout-multiplier 2 --diff ... --dry-run                   -> Rerun 4/4 "non-task trial inputs differ"
```

### E11. Python API

The snippets in [section 7](#7-the-python-api) were run exactly as printed, from
`.scratch/h2/doc_snippets_check.py` (`launch`, `plan`, `resume <job_dir>`, `load <job_dir>`):

```
python .scratch/h2/doc_snippets_check.py launch
  -> "4 a55009fd-... .scratch/h2/jobs/api-doc-snippet False"; 24 hook lines; 4 x "{'reward': 1.0} True"
python .scratch/h2/doc_snippets_check.py plan
  -> 4 lines "h2-fast-0N__xxxxxxx oracle sha256:..."; "job dir exists: False"
python .scratch/h2/doc_snippets_check.py resume .scratch/h2/jobs/int-doc-snippet    (job interrupted with SIGINT first)
  -> "is_resuming: True | completed: 4 | errored: 0 | trial_results: 4"
python .scratch/h2/doc_snippets_check.py load .scratch/h2/jobs/int-doc-snippet
  -> 4 trials with {'reward': 1.0}, no errors, tokens (None, None, None, None); job.trial_results has length 0
```

Longer variants with more output: `.scratch/h2/api_run.py api-run-1 4 4` (hook timing, shows
trial starts 0.20-0.26 s apart), `.scratch/h2/api_load.py <job_dir>` on `api-run-1` and
`misc-oracle` (undeclared-key and round-trip checks), `.scratch/h2/api_plan_resume.py plan`
(16 planned trials for 4 tasks x 2 agents x 2 samples), `.scratch/h2/api_plan_resume.py resume
.scratch/h2/jobs/int-api-resume [CancelledError]` (with and without removing the cancelled
trial), `.scratch/h2/api_aggregate.py <job_dir>` (`JobPlan.aggregate` equals the on-disk stats),
`.scratch/h2/computed_check.py .scratch/h2/jobs/misc-oracle` (flips `reward_valid` and
`exception_info.policy` in an in-memory copy of each trial `result.json`; all five trials loaded
with the original values, i.e. the stored computed fields are ignored on load).

### E12. Viewer, single trial, cache, init

```
harbor view .scratch/h2/jobs --port 8097 --host 127.0.0.1 --no-build   (GET requests only, then SIGINT; exit 0)
harbor trial start -p .scratch/h2/tasks/fast4/h2-fast-00 -a oracle --trials-dir .scratch/h2/trials   -> "Rewards: {'reward': 1.0}"
harbor cache clean --dry                    -> lists ~/.cache/harbor (0.00 MB), "No matching Docker images found"
harbor cache clean --dry --no-cache-dir     (with a kept h2-fast-00__lluetwt__env-main image) -> "No matching Docker images found"
harbor job init .scratch/h2/configs/init-example.yaml -p .scratch/h2/tasks/fast4 -a oracle -n 3 --max-retries 1 --force
```

### E13. `harbor serve`

`.scratch/h2/serve_test.py`: `harbor serve --host 127.0.0.1 --port 8391 --data-dir
.scratch/h2/serve-data --max-concurrent 2`; submit `{"n_concurrent_trials": 4, "agents":
[{"name": "oracle"}], "datasets": [{"path": "<abs>/sleep8"}]}` with `Harbor(url).jobs.submit`;
`kill -9` the server; restart; `jobs.resume`; `rollouts.retry` x2; `query_sql`. Observations in
[section 6.6](#66-harbor-serve-a-persistent-queue).

### E14. Docker command trace of one trial

A logging shim named `docker` placed first on `PATH` recorded every invocation during
`harbor run -p .scratch/h2/tasks/fast4/h2-fast-00 -a oracle -n 1 ... --job-name trace-one --quiet`
(1 s solution, trial total 7.42 s):

| # | Duration (s) | Command (compose arguments abbreviated) |
| --- | --- | --- |
| 1 | 0.17 | `docker info` (job preflight) |
| 2 | 0.17 | `docker info --format {{.OSType}}` |
| 3 | 0.37 | `compose build` |
| 4 | 0.05 | `docker inspect --format {{.Os}} hb__8b93...` (exit 1) |
| 5 | 0.06 | `compose down --remove-orphans` |
| 6 | 1.06 | `compose up --detach --wait` |
| 7 | 0.08 | `compose exec -u root main bash -c "mkdir -p /logs/verifier /logs/agent /logs/artifacts && chmod 777 ..."` |
| 8 | 0.06 | `compose cp <task>/solution/. main:/solution` |
| 9 | 0.08 | `compose exec -u root main bash -c "chmod +x /solution/solve.sh"` |
| 10 | 1.09 | `compose exec -e DEBIAN_FRONTEND=noninteractive main bash -c "(/solution/solve.sh) > /logs/agent/oracle.txt 2>&1"` |
| 11-13 | 0.16 | `compose cp` oracle.txt out, `/logs/agent/.` out, agent dir back in |
| 14-15 | 0.13 | `test -d /logs/artifacts`, `compose cp main:/logs/artifacts/. ...` |
| 16 | 0.08 | `compose exec -u root main bash -c "rm -f -- /logs/verifier/reward.txt /logs/verifier/reward.json"` |
| 17-18 | 0.14 | `compose cp <task>/tests/. main:/tests`, `chmod +x /tests/test.sh` |
| 19 | 0.08 | `compose exec main bash -c "(/tests/test.sh) > /logs/verifier/test-stdout.txt 2>&1"` |
| 20 | 0.05 | `compose cp main:/logs/verifier/. <trial>/verifier` |
| 21 | **3.57** | `compose down --rmi local --volumes --remove-orphans` |

### E15. Network

```
docker container run --rm alpine:3.23.4@sha256:5b10f4... sh -c '<Harbor probe script>; zcat /proc/config.gz | grep NFT_FIB'
  -> CONFIG_NFT_FIB=m, CONFIG_NFT_FIB_IPV4=m, no CONFIG_NFT_FIB_INET; probe exit 1
harbor run -p .scratch/h2/tasks/nonet -a oracle -n 1 ... --job-name nonet --quiet
  -> ValueError: network_mode='no-network' is not supported by EnvironmentType.DOCKER environment. (exit 1)
harbor run -p .scratch/h2/tasks/nonet -a oracle --dry-run         -> "Dry run OK — 1 trial(s)"
harbor run -p .scratch/h2/tasks/limits ... --extra-docker-compose .scratch/h2/configs/no-net.yaml
  -> container NetworkMode "none", reward 1.0, lock.json records the overlay digest
```

### E16. Samples and per-agent cap

```
harbor run -p .scratch/h2/tasks/fast4 -a oracle -n 2 -k 2 ... --job-name nsamples-k2 --quiet
  -> 8 trials; start order 00,01,02,03,00,01,02,03; pass_at_k {"2": 1.0}
harbor run -p .scratch/h2/tasks/sleep8 -a oracle -n 8 --n-concurrent-agents 2 ... --job-name agentcap-n8-a2 --quiet
  -> 34.0 s wall; max overlap: environment_setup 8, agent_execution 2
```

### E17. Prompts, plugins, damaged job directories, image pull, TMPDIR, dataset names

`.scratch/h2/extra_checks.sh <check>...`; raw output in `.scratch/h2/logs/extra_checks_*.log`.
These ran after the first cleanup, so the `debian` image was absent from `docker images`.
Job directories of these runs are `x3-plugin`, `x4-*`, `x5-corrupt`, `x6-pull`, `x8-dunder` and
`x10-tmpdir` under `.scratch/h2/jobs/`, plus `.scratch/h2/moved/extradir-moved`.

```
harbor run -p .scratch/h2/tasks/sleep8 -i no-such-task -a oracle -o .scratch/h2/jobs --job-name x1-nomatch --dry-run
  -> "Dry run failed: No tasks matched the filter(s) ['no-such-task']. There are 8 tasks available in this dataset. Example task names: ['h2-sleep-00', ...]"; exit 1; no job dir
(cd .scratch/h2/initcwd && harbor job init bare-name.yaml -p ../tasks/fast4 -a oracle -n 3)
  -> "wrote configs/bare-name.yaml"; file holds n_concurrent_trials: 3, agents: [{name: oracle}], datasets: [{path: ../tasks/fast4}], schema_version: 2

# task hostenv: [verifier.env] H2_API_KEY = "${H2_HOST_API_KEY}", H2_PLAIN = "${H2_HOST_PLAIN:-plain-default}"
harbor run -p .scratch/h2/tasks/hostenv -a oracle -n 1 ... --job-name x4-missing --quiet < /dev/null          (variable unset)
  -> table "Missing Environment Variables: H2_HOST_API_KEY [verifier.env]", "Export them in your shell or pass --env-file."; exit 1; job dir with only job.log
H2_HOST_API_KEY=<value> harbor run ... --job-name x4-prompt-eof --quiet < /dev/null
  -> table "Environment Variables" (both names), "Tasks in this run will load these from your environment. Proceed? (Y/n):", "Aborted."; exit 1; job dir with only job.log
echo n | H2_HOST_API_KEY=<value> harbor run ... --job-name x4-prompt-no --quiet
  -> same prompt; exit 0; nothing run; job dir with only job.log
H2_HOST_API_KEY=<value> harbor run ... --job-name x4-prompt-eof --quiet -y < /dev/null        (same name as the aborted run)
  -> no prompt; reward 1.0; exit 0; test-stdout.txt: "verifier sees H2_API_KEY=[REDACTED] H2_PLAIN=plain-default";
     grep -r <value> over the job dir: no file; the variable names occur in no JSON file

PYTHONPATH=.scratch/h2/plugins harbor run -p .scratch/h2/tasks/fast4/h2-fast-00 -a oracle -n 1 ... --job-name x3-plugin --quiet \
    --plugin h2plugin:Recorder --pk out=.scratch/h2/plugins/events.log --pk tag=demo
  -> events.log: "on_job_start trials=1 job_dir=.scratch/h2/jobs/x3-plugin is_resuming=False kwargs={'tag': 'demo'}",
     "trial_end h2-fast-00__DYVCLK8 reward_valid=True", "on_job_end completed=1 errored=0 trial_results=1";
     "h2plugin" occurs 0 times in config.json and lock.json

cp -r .scratch/h2/jobs/extradir .scratch/h2/jobs/x5-corrupt; truncate h2-fast-01__QBRE8Vk/result.json from 4042 to 2021 bytes
harbor job resume -p .scratch/h2/jobs/x5-corrupt
  -> "Skipping existing trial directory ... because result.json could not be parsed: ... Invalid JSON: EOF while parsing";
     new trial h2-fast-01__wrq6aCX run; exit 0; n_completed_trials=4, mean 1.0; damaged directory still present
harbor job resume -p .scratch/h2/jobs/x5-corrupt      (again)   -> exit 0, nothing run, damaged directory still present
(move h2-fast-02__QEitvuc/config.json away) harbor job resume -p .scratch/h2/jobs/x5-corrupt
  -> FileNotFoundError: ... h2-fast-02__QEitvuc/config.json; exit 1

cp -r .scratch/h2/jobs/extradir .scratch/h2/moved/extradir-moved
harbor job resume -p /home/atharv/projects/CascadeBench/.scratch/h2/moved/extradir-moved
  -> exit 0, nothing run, 4 trial result.json files byte-identical;
     config.json jobs_dir/job_name: ".scratch/h2/jobs extradir" -> "/home/.../.scratch/h2/moved extradir-moved"

harbor run -p .scratch/h2/tasks/prebuilt8 -i h2-pre-00 -a oracle -n 1 ... --job-name x6-pull --quiet      (image absent)
  -> reward 1.0; docker events: "pull debian@sha256:e67eeead..."; environment_setup 2.47 s, trial 12.92 s;
     afterwards "debian:<none> e67eeead736f 116MB" is listed; removed with docker rmi debian:bookworm-slim@sha256:e67eeead...

harbor run -c .scratch/h2/configs/base.yaml -c .scratch/h2/configs/overlay.yaml -c .scratch/h2/configs/clear.yaml --print-config
  (clear.yaml: "agents: []", "retry: {include_exceptions: []}")  -> agents: [], retry.include_exceptions: [], n_concurrent_trials: 5

# dataset directory .scratch/h2/tasks/und__score holding a copy of h2-fast-00
harbor run -p .scratch/h2/tasks/und__score -a oracle -n 1 ... --job-name x8-dunder --quiet
  -> RuntimeError after 2 s: "write /tmp/.tmp-compose-build-metadataFile-<uuid>.json...: no space left on device"; exit 0;
     evals: {"oracle__und__score": n_trials 0}.  Cause: /tmp (tmpfs, 16G) was 100% full with a 16.6 GB
     /tmp/tmp_rgxbhgd/events.jsonl written by another agent's script (.scratch/core/stress_eventlog.py). Not touched.
TMPDIR=$PWD/.scratch/h2/tmp PATH=$PWD/.scratch/h2/shim:$PATH H2_DOCKER_SHIM_LOG=... \
    harbor run -p .scratch/h2/tasks/und__score -a oracle -n 1 ... --job-name x10-tmpdir --quiet       (/tmp still 100% full, 3.0M free)
  -> reward 1.0; exit 0; 18 compose invocations, each with -f $TMPDIR/tmpXXXXXXXX/{docker-compose-environment.json,
     docker-compose-mounts.json,<trial>__env-docker-compose-resources.json}; TMPDIR empty afterwards;
     evals: {"oracle__und__score": n_trials 1, metrics [], reward_stats {"reward": {"1.0": [trial]}}}
python .scratch/h2/dunder_check.py .scratch/h2/jobs/x3-plugin/h2-fast-00__DYVCLK8/result.json     (offline, JobPlan.aggregate)
  -> source "fast4": metrics [{'mean': 1.0}];  source "und__score": metrics []
```

The Dockerfile-based runs above (`x4-prompt-eof`, `x3-plugin`, the re-run in `x5-corrupt`,
`x10-tmpdir`) built normally although no `debian` image was listed, and listed none afterwards.
`x10-tmpdir` took 12 s instead of the usual 7 to 8 s. At that moment `free -m` showed 2.3 GB of
memory available: another agent's stress script was running (15 GB RSS a minute earlier) and the
tmpfs held 16 GB.

### Cleanup performed

Every container, network and image created by these experiments was removed: orphans with the
label-based `docker compose -p ... down --rmi local` from [section 3.8](#38-cleanup-and-what-ctrl-c-or-a-crash-leaves-behind),
kept images with `docker rmi <name>`, and the pulled base image with `docker rmi
debian:bookworm-slim` (and once more by digest after E17 pulled it again). Final check, taken
after the last run of E17: no container, network, image or volume whose name starts with `h2-`;
no container of any kind; the image list holds only images these experiments did not create;
the 32 volume names are identical to the snapshot taken before the first experiment; no
`/tmp/tmp*` directory exists (those left by the SIGKILL experiments were deleted) and the
`TMPDIR` used in E17 is empty.

Not removed:

- BuildKit cache records created by the builds: one 113.6 MB record (the Debian base layer) and
  about 100 KB of small ones. Removing them selectively needs `docker buildx prune`, which was
  not run on a builder shared with other projects. E17 added no records (109 before and after).
- `~/.cache/harbor/notifications.json` (36 bytes), written by the first `harbor run`.
- `.scratch/h2/` (about 22 MB of scripts, tasks, job directories and logs).

Left alone because these experiments did not create them: the images `ubuntu` and
`h1probe-m4-main`, the `hello-smoke__*` resources, the 16.6 GB `/tmp/tmp_rgxbhgd/events.jsonl`
described in E17 (its owner had removed it by the final check), and the image
`alpine@sha256:5b10f4...`. That last one is Harbor's
egress-control probe image; `docker events` shows it pulled at 21:06:31 UTC, when the only
experiments run so far here were two public-network smoke trials, and Harbor runs the probe
only for a restricted network mode (`environments/docker/docker.py:240-247`). So it was pulled
by another agent's run; E15 later reused it.

---

## 10. Implications for a checkpointed, concurrency-configurable experiment runner

### Delegate to Harbor

1. **Running one trial end to end**: environment lifecycle, agent, verifier, artifact copy,
   `result.json`. Nothing here needs re-implementing.
2. **Concurrency inside a batch**: `n_concurrent_trials`, plus `agents[].n_concurrent` to cap
   only the agent phase (useful as an API rate limit while environments still build in parallel).
3. **Graceful stop**: one SIGINT or SIGTERM. Harbor tears down every environment and marks
   in-flight trials `CancelledError` in about 4 s for small containers.
4. **Resume inside an unchanged batch**: `harbor job resume` (or re-running the identical
   `harbor run --job-name` command). The job directory may be renamed or moved in between.
5. **Provenance**: `lock.json` task digests, the fully resolved `config.json`, the Harbor version.
6. **Browsing**: `harbor view` on the jobs directory, read-only by convention.
7. **Per-trial callbacks without wrapping the API**: a job plugin (`--plugin module:Class`,
   [section 6.8](#68-harbor-plugins)) or `job.add_hook` in Python. Both give the trial result at
   `end`. A plugin must be passed again on resume and gets no `on_job_end` after an interrupt.
8. **Keeping secrets out of logs**: values of sensitively named agent/verifier env variables are
   replaced by `[REDACTED]` in trial files ([section 4.6](#46-logs)).

### Add around it

1. **Make the batch the unit of immutability.** One Harbor job = one fixed set of task contents
   + one fixed config (including `n_concurrent_trials`, `quiet`, retry settings). Generate tasks
   into a content-addressed or versioned directory that is never edited once a job has used it.
   Editing any task, or adding or removing one, makes the job un-resumable.
2. **Make concurrency a per-batch decision.** Harbor cannot change concurrency of an existing
   job. Split an experiment into many batches (jobs) and choose `-n` when each batch is launched;
   to change concurrency mid-experiment, stop gracefully and launch the remaining batches with the
   new value. Within a started batch the only way is editing `n_concurrent_trials` in both
   `config.json` and `lock.json`, which worked but is unsupported. Keep batches small enough that
   this is never tempting.
3. **Keep your own ledger keyed by content, not by trial name.** Key = (task digest from
   `lock.json`, agent config, sample index). Trial names change whenever a trial is re-run by
   resume, and `task_name` is not the directory name when `[task].name` is set.
4. **Treat `result.json` existence as the checkpoint**, and classify each trial yourself:
   - valid reward, no exception: done;
   - exception with `reward_valid` true (`AgentTimeoutError`, `NonZeroAgentExitCodeError`, ...):
     done, a genuine outcome;
   - exception without a valid reward: infrastructure or verifier failure. Decide per type
     whether to re-run, and pass the list explicitly: `harbor job resume -p JOB -f CancelledError
     -f <Type> ...`. Always include `CancelledError`.
   - no `result.json`: killed; resume re-runs it;
   - `result.json` that does not parse: treat as not done. Harbor re-runs the task under a new
     name and leaves the damaged directory behind, so readers must skip it rather than crash.
5. **Never trust the exit code or the job-level numbers alone.** Exit 0 can hide errored trials
   and also a run that was declined at the env-var prompt; `n_completed_trials` includes errors;
   `n_running_trials` is stale after a kill; `finished_at` moves on every resume. Compute status
   from trial files, and count a job as started only when it has `config.json`.
6. **Compute metrics yourself** from trial results with explicit denominators. Harbor's mean
   silently excludes trials without a valid reward and fills missing keys with 0. Report "no
   reward" counts separately.
7. **Own the process lifecycle.**
   - Start Harbor in its own session/process group, always with `--job-name`, `-o`, `-n`, `-y`,
     `--quiet`, and with stdin from `/dev/null`. Without `-y`, a task that references host
     environment variables makes Harbor stop at a prompt (exit 1 at EOF). Export every
     referenced variable first: a missing one aborts the run even with `-y`.
   - Set `TMPDIR` for the Harbor process to a directory on disk that the runner owns. Harbor
     and Compose put their per-trial files there; the default `/tmp` is a 16 GB RAM-backed
     tmpfs that any process can fill, which fails every build. A private `TMPDIR` also makes
     the leftovers of a killed run easy to find and delete.
   - Stop with exactly one SIGINT/SIGTERM and wait; allow well over the teardown time. Never
     send a second signal; escalate to SIGKILL only as a last resort.
   - After any abnormal exit (or always, before a resume), sweep orphaned Compose projects by
     label ([section 3.8](#38-cleanup-and-what-ctrl-c-or-a-crash-leaves-behind)) and stale
     `/tmp/tmp*/*compose*.json` directories. Do this only while no job using those tasks runs.
   - Use a lock file of your own per job directory: Harbor has none, and two processes on one
     job directory would both delete and re-run trials.
8. **Validate before launch**, because several mistakes are silent or fatal:
   - `harbor run -c cfg --dry-run` to catch unknown keys;
   - a one-trial oracle run per new task family to catch construction-time errors that
     `--dry-run` misses and that abort a whole job (unsupported network mode, `limit` policy
     without a value, bad `workdir`).
9. **Set resources deliberately.** Put `cpus` and `memory_mb` in every `task.toml` (they become
   hard limits under the default policy) and size `-n` so that `n * cpus <= 24` and `n *
   memory_mb` fits in 31 GiB with headroom for about 0.1 GB of Docker CLI processes per trial.
   Remember: storage is not limited, swap equal to the memory limit is allowed, and `nproc` inside
   the container reports all 24 CPUs.
10. **Record timings yourself where they matter.** Phase timings omit teardown (3-6 s per trial
    here) and semaphore waits; job times are naive local, trial times are UTC.
11. **Keep job directories pure.** Write analysis output elsewhere; resume deletes foreign
    subdirectories.
12. **Network isolation needs a workaround on this machine.** Harbor's `no-network` and
    `allowlist` modes are unavailable under the WSL2 kernel. If isolation is required, use a
    Compose overlay with `network_mode: none` (which also blocks any in-container agent from
    reaching a model API), or run on a kernel with `CONFIG_NFT_FIB_INET`.
13. **Consider `harbor serve` instead of writing a queue.** It already provides a persistent
    SQLite queue, a global concurrency cap, pause/resume, per-rollout retry that reuses the trial
    name (so it cleans up after itself), a conservative crash policy (interrupted work is marked
    failed and the job paused, never silently repeated), and SQL views over results. Costs: a
    long-running process, a different on-disk layout, paths resolved on the server, and the
    global cap is fixed at server start. It was exercised only briefly here.

### Pitfalls observed

| # | Pitfall | Evidence |
| --- | --- | --- |
| P1 | `harbor run` exits 0 when trials fail. | E6, E8 |
| P2 | Metric denominators exclude trials without a valid reward. | E8 |
| P3 | Default `max_retries` is 0; default backoff is a constant 1 s; retried attempts leave no files. | E6, `trial/queue.py:83-88,203` |
| P4 | `--retry-exclude` and `-f` replace their defaults instead of adding to them. | E7, E4 |
| P5 | `-m` without `-a` is ignored; unknown config keys are ignored outside `--dry-run`. | E7 |
| P6 | Resume keeps errored trials; deletes foreign subdirectories; renames re-run trials; refuses any config, concurrency or task change. | E4 |
| P7 | An error while constructing a trial aborts the whole job, and `--dry-run` does not predict it. | E5, E15, `trial/queue.py:179` |
| P8 | SIGKILL or a second Ctrl-C orphans containers that run forever; resume does not remove them. | E3 |
| P9 | `--no-delete` accumulates one image per trial; `harbor cache clean` neither finds them nor is safe to run. | E9, E12, `cli/cache.py:66-72` |
| P10 | No bind mounts by default: outputs exist on the host only after Harbor copies them. | E5 |
| P11 | `storage_mb` is not enforced; memory limits allow equal swap; CPU limits do not change `nproc`. | E5 |
| P12 | `no-network` / `allowlist` tasks cannot run on this machine's kernel. | E15 |
| P13 | Job timestamps are naive local time and `finished_at` changes on resume; trial timestamps are UTC. `updated_at` mixes both. | E1, E3, E4 |
| P14 | Phase timings do not include teardown or permit waits. | E2, E14, E16 |
| P15 | `task_name` (from `[task].name`), the lock's `task.name` (directory) and the trial-name prefix (directory, max 32 chars) are three different strings. | E1 |
| P16 | The viewer can launch runs, delete jobs, upload and call an LLM. | E12 |
| P17 | Trial starts are serialized by a blocking 0.2 s `docker info`; at high `-n` the ramp-up is `0.2 s * n`. | E2, E11 |
| P18 | `harbor job init NAME.yaml` with a bare filename writes into `configs/` in the current directory. | E17, `cli/config_init.py:57-59` |
| P19 | Without `-y`, tasks that reference host env variables trigger a prompt: exit 1 at EOF, exit **0** on `n`, and a job directory with only `job.log` either way. A missing variable aborts even with `-y`. | E17 |
| P20 | A trial `result.json` that does not parse is re-run under a new name while the damaged directory stays forever; a missing trial `config.json` makes resume crash. | E17 |
| P21 | Prebuilt images pulled during a trial are never removed by Harbor; only locally built `<trial>__env-main` images are. | E2, E17 |
| P22 | Job plugins are not stored in `config.json` or `lock.json`; resume builds its plugin list from its own `--plugin` flags only, so a resume without them runs without plugins. | E17 (not stored), `cli/jobs.py:2599` (resume without the flag was not run) |
| P23 | `reward_valid` and `exception_info.policy` in `result.json` are recomputed on model load from the loading Harbor's policy table; raw-JSON readers see the stored values. | E11 |
| P24 | A dataset directory name containing `__` silently yields `metrics: []` for its evals entry. | E17, `job.py:1227` |
| P25 | Harbor and Compose need free space in `TMPDIR` (default `/tmp`, here a shared 16 GB tmpfs). When it is full, builds fail and trials end as `RuntimeError` without reward, with exit 0. | E17 |
| P26 | `agents: []` in a later config file empties the agent list instead of restoring the `oracle` default. | E17 |
