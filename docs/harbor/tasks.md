# Harbor 0.28.0: authoring tasks

Verified ground truth about how tasks are written for Harbor **0.28.0**, the version pinned in `pyproject.toml`. Established on 2026-12-05 by reading the installed source, reading the installed CLI's `--help`, and running things on this workstation. Nothing here is taken from memory of older Harbor versions.

Scope: tasks only. Jobs, trials, results, concurrency and resume, and agents, credentials, telemetry and cost, are covered by the other references in `docs/harbor/`.

## How to read this document

**Source pointers** look like `models/task/config.py:853-879`. They are relative to the installed package, `.venv/lib/python3.13/site-packages/harbor/`.

**Evidence markers** say how each claim was established:

| Marker | Meaning |
| --- | --- |
| (src) | Read in the installed source at the pointer given. |
| (help) | Printed by the installed CLI with `--help`. |
| (run: NAME) | Demonstrated on this workstation. NAME is a job directory under `.scratch/h1/jobs/` or a script or output file under `.scratch/h1/`. That directory is gitignored: it is local evidence, and the essential output is quoted here. |
| (inferred) | A conclusion drawn from the above but not demonstrated directly. |

Every run used only the free local agents `oracle` and `nop`, with `HARBOR_TELEMETRY=0`. No LLM was called and nothing was uploaded or published. What could not be checked this way is listed in [section 11](#11-what-was-not-verified); the rules that follow from everything else close the document in [section 12](#12-rules-for-reproducible-deterministic-tasks).

**Test bed.** Harbor 0.28.0 on CPython 3.13.18, inside WSL2 Ubuntu 26.04 (kernel `6.6.87.2-microsoft-standard-WSL2`), Docker Engine 29.9.2 from Docker Desktop (storage driver `overlayfs`, cgroup v2), Docker Compose v5.6.1, buildx v0.38.1. (run: `docker version`, `docker compose version`, `docker buildx version`, `docker info`)

## The short version: what will surprise you

If your picture of Harbor comes from an older release, these are the points most likely to be wrong. Each is detailed, with evidence, in the section named.

1. **The verifier can run in its own container**, and Harbor's linter treats the old behaviour (tests run inside the agent's container) as a defect. A process left behind by the agent phase changed a recorded reward from 0 to 1 in shared mode; the same behaviour had no effect against a separate verifier. See [6.2](#62-shared-versus-separate-verifier).
2. **A task.toml with no `environment_mode` still gets a shared verifier.** Only `harbor init` writes `environment_mode = "separate"`. See [2.4](#24-verifier).
3. **Log directories are not bind-mounted from the host any more.** `/logs/agent`, `/logs/verifier` and `/logs/artifacts` live inside the container and are copied out afterwards. See [4.8](#48-log-directories-and-mounts).
4. **`allow_internet` is deprecated in favour of `network_mode`, and on this workstation Harbor cannot enforce `no-network` or `allowlist` at all.** The Docker implementation needs a kernel feature this WSL2 kernel lacks, and a task that declares such a policy aborts the *entire job*, not just its own trial. See [4.5](#45-network-and-internet-access).
5. **Docker can silently bake one task's file into another task's image.** Harbor always names build contexts `environment` and `tests`; BuildKit re-sends a context file only when its name, size or mtime changed; this filesystem's mtime resolution is 4 ms. Two tasks generated back to back with a same-named, same-sized file hit this, and the oracle was graded 0 as a result. See [4.3](#43-stale-build-context).
6. **`[agent].timeout_sec` has no default.** Omit it and the agent phase is unbounded. See [2.3](#23-agent).
7. **Unknown keys in task.toml are ignored without warning at run time.** A typo such as `timout_sec` silently does nothing. Only `harbor lint` catches it. See [2.9](#29-validation-behaviour).
8. **A missing or unparsable reward is an error, not a zero**, and a trial without a reward is left out of the job's mean rather than counted as 0. See [6.5](#65-reward-files).
9. **There is no `harbor compile` command.** Compilation is a library used by `harbor exec`. `harbor task check` and `harbor task debug` are gone too. See [9](#9-harbor-exec-and-the-compile-library).
10. **`harbor lint` is new, static and free. `harbor check` runs a paid LLM agent.** See [7](#7-scaffolding-and-static-checks).
11. **A task that reads host environment variables makes `harbor run` stop and ask for confirmation**, which aborts a non-interactive run unless `-y` is passed. See [4.6](#46-environment-variables).
12. **In a multi-step task a step does not inherit the task-level verifier timeout**, and a step whose verifier crashes is dropped from the mean instead of counting as 0. See [6.8](#68-multi-step-tasks).

## 1. Task directory layout

A task is a directory. The class that knows the layout is `TaskPaths` (`models/task/paths.py:14-243`); the class that decides whether a directory is a usable task is `Task` (`models/task/task.py:34-273`). (src)

```
<task>/
├── task.toml                     required
├── instruction.md                required for a single-step task
├── environment/                  required unless [environment].docker_image is set
│   ├── Dockerfile                one of Dockerfile, docker-compose.yaml or docker_image is required
│   ├── docker-compose.yaml       optional overlay: extra services, overrides for `main`
│   └── ...                       build context (or, for a prebuilt image, files uploaded to the workdir)
├── tests/
│   ├── test.sh                   required, unless the verifier image bundles its own tests
│   ├── Dockerfile                optional: turns tests/ into the build context of a verifier image
│   ├── docker-compose.yaml       optional: same, with compose
│   ├── .harborignore             optional: gitignore-style exclusions for the upload
│   └── ...                       fixtures; uploaded to /tests
├── solution/
│   ├── solve.sh                  optional; needed only by the oracle agent
│   ├── .harborignore             optional
│   └── ...                       uploaded to /solution by the oracle agent only
├── steps/<step-name>/            multi-step tasks only; replaces root instruction.md
│   ├── instruction.md            required per step
│   ├── tests/                    step test script, or fall back to the root tests/
│   ├── solution/                 step solution for the oracle
│   ├── workdir/                  files copied into the working directory before the step
│   │   └── setup.sh              optional; run with bash before the step's agent phase
│   └── trajectory.json           optional prior context (first step only is used)
├── trajectory.json               optional: ATIF trajectory seeded into the agent's session
├── README.md                     optional; human documentation
└── .gitignore                    optional; also filters what is hashed into the task digest
```

| Path | Status | Evidence |
| --- | --- | --- |
| `task.toml` | Required. A directory without it is not a task. | `models/task/task.py:111-113` (src) |
| `instruction.md` | Required for single-step tasks: `Task directory ... is missing instruction.md.` Multi-step tasks use `steps/<name>/instruction.md` instead, and the root instruction is ignored. | `models/task/task.py:86-91`, `:168-172`, `:188-194` (src) |
| `environment/` | Required unless `[environment].docker_image` is set. | `models/task/task.py:117-121` (src) |
| An environment definition | One of `[environment].docker_image`, `environment/Dockerfile`, `environment/docker-compose.yaml` (or a run-level `--extra-docker-compose`). Otherwise: `... has no environment definition.` | `environments/definition.py:11-23`, `:56-73` (src) |
| `tests/test.sh` | Required on Linux tasks (`test.bat` on Windows tasks), unless the verifier is separate **and** its image is built from `tests/` or named by `[verifier.environment].docker_image`; then the image is expected to contain `/tests/test.sh` itself. | `models/task/task.py:159-186`, `models/task/verifier_mode.py:89-140` (src) |
| `solution/solve.sh` | Optional. The oracle agent fails with `Solution script not found` without it. | `agents/oracle.py:97-98` (src) |
| `tests/Dockerfile`, `tests/docker-compose.yaml` | Optional. Their presence selects `tests/` as the verifier image's build context when the verifier is separate. | `models/task/verifier_mode.py:117-125` (src) |
| `.harborignore` | Optional, honoured only inside `tests/`, `solution/`, `steps/*/tests/`, `steps/*/solution/`. Git ignore syntax. The file itself is never uploaded. | `models/task/file_filter.py:10-69` (src); excluded file absent from `/tests` and `/solution` (run: `probes-oracle`, task `probe-shared`) |
| `trajectory.json` | Optional ATIF document used to seed an agent's session. Skipped for `oracle` and `nop`. | `models/task/paths.py:36-39`, `trial/trial.py:1388-1411` (src; not run) |
| `README.md`, `.gitignore` | Optional. `README.md` is part of the task digest; `.gitignore` is not, but controls what is. | `publisher/packager.py:28-76` (src); (run: `digest_probe.py`) |
| Anything else in the task root | Ignored by Harbor: not uploaded, not hashed. | (run: `digest_probe.py`, variant "extra root-level files") |

Script discovery is by extension and target OS: `.sh` for `[environment].os = "linux"`, `.bat` for `"windows"`. (`utils/scripts.py:23-25`, `:86-114`, src)

Every path under `tests/`, `solution/` and `steps/` must resolve inside the task directory; symlinks that escape it or form cycles are rejected. (`models/task/task.py:141-157`, `utils/path_safety.py:5-31`, src)

**Fixed paths inside the container** (`models/trial/paths.py:39-48`, src):

| Path | Purpose |
| --- | --- |
| `/logs/agent` | Agent logs. The oracle writes `oracle.txt` here. |
| `/logs/verifier` | Verifier output: `reward.txt` or `reward.json`, `test-stdout.txt`, anything else the tests write. |
| `/logs/artifacts` | The "convention directory": whatever is left here is always collected. |
| `/tests` | Where `tests/` is uploaded (or baked into a verifier image). |
| `/solution` | Where the oracle agent uploads `solution/`. |
| `/runtime/skills` | Default location for injected agent skills. |

Windows tasks use the same layout under `C:/`. (`models/trial/paths.py:50-81`, src; not run)

## 2. task.toml

The schema is the Pydantic model `TaskConfig` (`models/task/config.py:853-1061`). `harbor task schema` prints it as JSON Schema (`cli/tasks.py:62-65`). (run: `harbor task schema`, saved as `.scratch/h1/task_schema.json`)

An **empty file is a valid task.toml**: every field has a default. (run: `schema_probe.py`, case "empty file")

The parser is `tomllib` followed by `TaskConfig.model_validate` (`models/task/config.py:978-981`). Types below are TOML types.

### 2.1 Top level

`TaskConfig`, `models/task/config.py:853-879`. (src)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `schema_version` | string | `"1.4"` | Format marker. See [2.8](#28-schema-versions-and-deprecated-fields). |
| `artifacts` | array of strings or tables | `[]` | Container paths to collect after the agent phase. See [6.3](#63-artifacts-how-agent-output-reaches-a-separate-verifier). |
| `multi_step_reward_strategy` | `"mean"` or `"final"` | unset (behaves as `"mean"`) | How per-step rewards become the trial reward. Multi-step only. |
| `source` | string | unset | Free-form provenance label. A search of the package found no runtime code that reads it. (inferred) |
| `[task]` | table | absent | Package identity, see 2.2. |
| `[metadata]` | table | `{}` | Free-form. Harbor itself reads `metadata.harbor.lint` (lint settings, `cli/lint.py:71-77`) and, in the results viewer, `difficulty`, `category` and `tags` as filters (`viewer/server.py:682-687`). (src) |
| `[agent]` | table | defaults | See 2.3. |
| `[verifier]` | table | defaults | See 2.4. |
| `[environment]` | table | defaults | See 2.5. |
| `[solution]` | table | defaults | See 2.6. |
| `[[steps]]` | array of tables | absent | Presence makes the task multi-step. See 2.7. |

In TOML, bare keys such as `artifacts = [...]` must appear before the first `[table]` header, otherwise they become keys of that table.

### 2.2 `[task]`

`PackageInfo`, `models/task/config.py:289-336`. Optional. (src)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `name` | string | required if the table exists | `org/name`. Pattern `^[a-zA-Z0-9][a-zA-Z0-9._-]*/[a-zA-Z0-9][a-zA-Z0-9._-]*$`, no `..` (`constants.py:30`). A bare `hello` is rejected. (run: `schema_probe.py`) |
| `version` | string | unset | Any non-empty string. |
| `description` | string | `""` | |
| `authors` | array of `{ name, email? }` | `[]` | `Author`, `models/task/config.py:282-286`. |
| `keywords` | array of strings | `[]` | |

What the name is used for:

- It is the task's **identity in results**: `Task.name` is `[task].name` when the table exists, otherwise the directory name (`models/task/task.py:79-82`). In the smoke runs `result.json` records `"task_name": "cascadebench/hello-smoke"` while the trial directory is `hello-smoke__<id>`. The trial's `lock.json` is the exception: for a task given by path its `task.name` is the directory name, `"hello-smoke"` (`models/task/id.py:48-49`, used by `models/job/lock.py:610-611`). So join `result.json` and `lock.json` by trial, not by task name. (run: `smoke-oracle-1`)
- Two task directories that share a name are treated as repeated attempts of one task: a job over two directories both named `cascadebench/hello-smoke` reported `Pass@2`. Keep names unique. (run: `registry-oracle`)
- It is required before a task can be listed in a `dataset.toml` (see [8.2](#82-datasettoml-the-package-manifest)).

### 2.3 `[agent]`

`AgentConfig`, `models/task/config.py:343-348`, plus the network fields of `PhaseNetworkPolicyConfig`, `:222-247`. (src)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `timeout_sec` | float | **unset: no limit** | Wall-clock limit for the agent phase. With no value, `wait_for_real_time` simply awaits the agent (`trial/deadline.py:33-34`, `trial/trial.py:1740-1751`). |
| `user` | string or int | unset | User name or UID that agent commands run as. Unset means the image's default user, normally root. |
| `network_mode` | `"no-network"`, `"public"`, `"allowlist"` | unset | Overrides the environment's policy for the agent phase only. Needs an environment that can switch policy at run time. See [4.5](#45-network-and-internet-access). |
| `allowed_hosts` | array of strings | unset | Only valid with `network_mode = "allowlist"`. |

Facts about the agent timeout:

- The effective value is `min(task value or run override, run max) x multiplier` (`trial/trial.py:696-706`, `:1740-1751`). The run-level knobs are `--timeout-multiplier` and `--agent-timeout-multiplier`. (help: `harbor run`)
- On expiry the trial records `AgentTimeoutError`, **and the verifier still runs and its reward counts**: `AgentTimeoutError: Agent execution timed out after 5.0 seconds` together with `rewards={'reward': 1.0} reward_valid=True`. (`models/trial/error_policy.py:100-110`, src; run: `probes-oracle`, task `probe-agent-timeout`)
- Agent *setup* (installing an agent into the container) has its own timeout, 360 s by default, that the task cannot set (`agents/base.py:65`, `trial/trial.py:1763-1772`). (src)

### 2.4 `[verifier]`

`VerifierConfig`, `models/task/config.py:580-629`. (src)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `timeout_sec` | float | `600.0` | Wall-clock limit for one verification pass. |
| `env` | table of strings | `{}` | Environment variables for the test script. Values may be host templates, see [4.6](#46-environment-variables). |
| `user` | string or int | unset | User the test script runs as. Unset means the container's default user. |
| `environment_mode` | `"shared"` or `"separate"` | unset | Where the tests run. Resolution below. |
| `[verifier.environment]` | table, same schema as `[environment]` | unset | Definition of the separate verifier container. |
| `[[verifier.collect]]` | array of tables | `[]` | Commands run in compose services after the agent phase, before artifact collection. `VerifierCollectConfig`, `models/task/config.py:778-809`: `command` (required), `service` (`"main"`), `timeout_sec` (`60.0`), `user`. |
| `network_mode`, `allowed_hosts` | as in `[agent]` | unset | Phase override for verification. |

**How the mode is resolved** (`models/task/verifier_mode.py:15-31`, src):

1. `environment_mode` if written.
2. Otherwise `"separate"` if a `[verifier.environment]` table exists.
3. Otherwise **`"shared"`**.

`environment_mode = "shared"` together with `[verifier.environment]` is a validation error (`models/task/config.py:618-629`). (run: `schema_probe.py`)

A `tests/Dockerfile` alone does **not** make the verifier separate. `harbor init` writes `environment_mode = "separate"` explicitly, which is why its `--help` says "default: separate". (`cli/init.py:134-140`, src; run: `init_probe.sh`)

### 2.5 `[environment]`

`EnvironmentConfig`, `models/task/config.py:435-570`, plus the network baseline fields of `BaselineNetworkPolicyConfig`, `:250-272`. (src)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `build_timeout_sec` | float | `600.0` | Limit for starting an environment: image build or pull, container start, initial upload. Applies separately to the agent container and to a separate verifier container (`trial/trial.py:1899-1910`, `:1151-1164`). |
| `docker_image` | string | unset | Prebuilt image to run instead of building. See [4.2](#42-three-ways-to-define-the-image). |
| `os` | `"linux"` or `"windows"` | `"linux"` | Case-insensitive. Selects script extensions and path roots. |
| `cpus` | integer or float | unset: unlimited | A whole float such as `2.0` is stored as `2` (`models/task/config.py:425-432`). |
| `memory_mb` | integer | unset: unlimited | |
| `storage_mb` | integer | unset | **Not applied by the local Docker environment**, see [4.4](#44-cpu-memory-storage-gpu). |
| `gpus` | integer | unset | Number of GPUs. |
| `gpu_types` | array of strings | unset | Acceptable GPU models. Ignored by Docker. |
| `[environment.tpu]` | `{ type, topology }` | unset | GKE only (`models/task/config.py:382-422`). (src; not run) |
| `network_mode` | `"no-network"`, `"public"`, `"allowlist"` | `"public"` | Baseline network policy. |
| `allowed_hosts` | array of strings | unset | Only with `"allowlist"`. |
| `[environment.env]` | table of strings | `{}` | Variables set in the container. See [4.6](#46-environment-variables). |
| `[environment.healthcheck]` | table | unset | See [4.7](#47-healthchecks). |
| `workdir` | string | unset | Working directory for every command. Unset means the image's `WORKDIR`. |
| `skills_dir` | string | unset | Path in the container holding agent skills. |
| `[[environment.mcp_servers]]` | array of tables | `[]` | MCP servers offered to the agent. `MCPServerConfig`, `models/task/config.py:635-680`: `name`, `transport` (`"sse"` default, `"stdio"`, `"streamable-http"`; `"http"` is accepted as an alias), `url`, `command`, `args`, `headers`. Ignored by `oracle` and `nop` (`trial/trial.py:1809-1830`). (src; not run) |

### 2.6 `[solution]`

`SolutionConfig`, `models/task/config.py:339-340`. One key: `[solution.env]`, a table of strings (default `{}`) exported to the oracle's `solve.sh`. See [5](#5-the-solution-and-the-oracle-agent).

### 2.7 `[[steps]]`

`StepConfig`, `models/task/config.py:812-843`. (src)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `name` | string | required | Directory name under `steps/`. Must be portable (no separators, control characters or Windows device names) and unique ignoring case and Unicode normalisation (`models/task/step_name.py:10-31`, `models/task/config.py:881-895`). |
| `[steps.agent]` | `[agent]` schema | defaults | Per-step override. An unset `timeout_sec` or `user` falls back to the task level (`trial/multi_step.py:415-434`). |
| `[steps.verifier]` | `[verifier]` schema | defaults | Per-step override. **Its `timeout_sec` defaults to 600 and never falls back to the task level**, see [6.8](#68-multi-step-tasks). |
| `min_reward` | float, or table of key to float | unset | Abort the remaining steps when this step's reward is below the threshold. A float gates the `reward` key. |
| `[steps.healthcheck]` | healthcheck schema | unset | Run after the step's setup, before its agent phase. |
| `artifacts` | array | `[]` | Extra artifacts for this step, added to the task-level list. |

### 2.8 Schema versions and deprecated fields

- `schema_version` defaults to `"1.4"` and **is not validated**: `"9.9"` loads without complaint, and only a non-string is rejected. There is no migration machinery for task configs, unlike job configs. (`models/task/config.py:855`, `models/README.md:9-12` and its table row "Task config", src; run: `schema_probe.py`)
- A top-level `version` key is the legacy spelling. It is renamed to `schema_version` on load when `schema_version` is absent (`models/task/config.py:897-902`). (run: `schema_probe.py`: `version = "1.0"` loads as `schema_version='1.0'`)
- `harbor init` and `harbor task update` write `"1.4"` (`cli/tasks.py:616`). The adapter template in the package still says `"1.0"` (`cli/template-adapter/task-template/task.toml:3`). Nothing in the runtime branches on the value. (src)

Deprecated keys, all still accepted (`models/task/config.py:484-570`, `:925-976`; run: `schema_probe.py`):

| Deprecated | Replacement | Behaviour |
| --- | --- | --- |
| `[environment].memory = "2G"` | `memory_mb` | Parsed (`G`, `M`, `K` suffixes) with a `DeprecationWarning`. Conflicting `memory_mb` is an error. |
| `[environment].storage = "10G"` | `storage_mb` | Same. |
| `[environment].allow_internet = false` | `network_mode = "no-network"` | Mapped with a `DeprecationWarning`. An explicit `network_mode` or `allowed_hosts` wins. `true` maps to `"public"`. |
| top-level `version` | `schema_version` | Renamed silently. |

So a legacy task with `allow_internet = false` now means `no-network`, which this workstation cannot enforce: such a task aborts the job here. See [4.5](#45-network-and-internet-access).

### 2.9 Validation behaviour

- **Unknown keys are ignored.** None of the task models forbids extra fields. `[agent] timout_sec = 5` and a misspelt `[enviroment]` table load cleanly and do nothing. (run: `schema_probe.py`, case "unknown fields are ignored at load time", and its dump showing `extra=ignore` for every model)
- `harbor lint` reports them: `[unknown-config-field] Unknown field 'agent.timout_sec'; remove or correct it. Did you mean 'timeout_sec'?` (run: `.scratch/h1/lint/zoo.txt`)
- Values are type-checked, and cross-field rules are enforced: `allowed_hosts` without `network_mode = "allowlist"`, URLs or ports in `allowed_hosts`, relative sidecar artifact sources, `..` in artifact sources, absolute artifact destinations, duplicate step names. (run: `schema_probe.py`)
- Zero and negative timeouts are **not** rejected by the model. (run: `schema_probe.py`)

## 3. The instruction

- **File name:** `instruction.md` in the task root, or `steps/<name>/instruction.md` per step (`models/task/paths.py:55-58`, `:179-181`). (src)
- **Format:** free text. Harbor does not parse Markdown; the file's text is the instruction string handed to the agent's `run()` (`trial/single_step.py:75-83`). (src)
- **No templating by Harbor.** `{{ ... }}`, `${...}` and `{...}` pass through untouched. (run: `batch5.sh`, part 3, which printed the loaded instruction with those sequences intact)
- **Canary stripping.** Leading lines that are an HTML comment or a `#` comment containing the word `canary` (any case) are removed, together with the blank lines that follow (`models/task/task.py:11-31`). `harbor init --include-canary-strings` inserts such a line. A genuine first-line heading that happens to contain the word is stripped as well: `strip_canary("# Canary deployment task\n\nDo it.\n")` returns `'Do it.\n'`. (src; run: `batch5.sh`, part 3, and a direct call of `strip_canary`)
- **Run-level additions.** `--extra-instruction-path FILE` and `--extra-instruction TEXT` are appended, files first, each separated by a blank line (`models/task/task.py:221-232`). (help: `harbor run`; run: `batch5.sh`, part 3)
- **Agent-side wrapping** exists (an installed agent can be given a Jinja2 `prompt_template_path` that must contain `{{ instruction }}`, `utils/templating.py:20-74`), but that is a property of the agent run, not of the task. (src)
- An instruction that is empty after canary stripping fails lint: `[invalid-task-files] Instruction is empty; describe the agent's task.` (run: `.scratch/h1/lint/zoo.txt`)

The agent receives the instruction as a string. The file itself is not copied into the container.

## 4. The environment

Only the local Docker environment (`-e docker`, the default) was exercised. Harbor lists 37 other environment types (`models/environment_type.py`); they are out of scope here.

### 4.1 What Harbor does with a Docker environment

Each environment is one Docker Compose project. The agent's service is always called **`main`** (`constants.py:31-33`). (src)

Start-up sequence, `environments/docker/docker.py:1056-1145` (src):

1. Generate compose override files in temporary directories: mounts, startup environment variables, resource limits (`environments/docker/docker.py:561-618`).
2. Decide between building and using a prebuilt image (`environments/docker/docker.py:1087-1091`).
3. `docker compose build`, serialised per task name within the process (`environments/docker/docker.py:1101-1108`).
4. `docker compose down --remove-orphans`, to clear leftovers of the same project name (`environments/docker/docker.py:1119-1123`).
5. `docker compose up --detach --wait` (`environments/docker/docker.py:1134`, `environments/docker/runtime.py:37-41`).
6. For a prebuilt image without a Dockerfile, upload `environment/` to the working directory (`environments/docker/docker.py:1140`).
7. Create the log directories inside the container with `mkdir -p` and `chmod 777` (`environments/docker/docker.py:1141`, `environments/base.py:781-803`).

The compose files are layered in this order (`environments/docker/docker.py:402-477`): generated resources, Harbor's `docker-compose-build.yaml` or `docker-compose-prebuilt.yaml`, the task's `environment/docker-compose.yaml`, run-level `--extra-docker-compose` files, generated environment variables, generated mounts, then (when needed) the egress-control sidecar. The full command line is visible in `trial.log` when a compose call fails. (run: `nop-1`)

Harbor's own base file is tiny (`environments/docker/docker-compose-build.yaml`, src):

```yaml
services:
  main:
    build:
      context: ${CONTEXT_DIR}
    pull_policy: build
    command: [ "sh", "-c", "sleep infinity" ]
```

Consequences:

- **The container is kept alive by `sleep infinity`**, and every command Harbor runs is a `docker compose exec ... main bash -c "<command>"` (`environments/docker/docker.py:1447-1489`, `environments/docker/docker_unix.py:306-309`). (src)
- **The image must contain `bash`**, plus `sh`, `sleep`, `mkdir`, `chmod`, `rm`, `test` and `find`, which Harbor uses for its own housekeeping (`environments/base.py:752-842`, `verifier/verifier.py:167-189`). With an Alpine image that has no bash, nothing fails at start-up: the log directories are silently never created, and the trial ends with `NonZeroAgentExitCodeError: Oracle solution exited with code 127` and no reward. (run: `nobash-oracle`)
- The compose `command` replaces the image's `CMD`. An image `ENTRYPOINT` would still run, with `sh -c "sleep infinity"` as its arguments. (inferred from Compose semantics; not tested)
- Project names are the lower-cased session id: `<trial_name>__env` for the agent container and `<trial_name>__verifier__trial` (or `__verifier__<step>`) for a separate verifier (`trial/trial.py:1514`, `:1185-1194`, `environments/docker/docker.py:97-110`). (src; run: visible in `trial.log` of `nop-1`)

Tear-down, `environments/docker/docker.py:1230-1278` (src):

- By default (`--delete`) Harbor runs `docker compose down --rmi local --volumes --remove-orphans`. The image built for the trial is **removed after every trial**; only BuildKit's layer cache makes the next build fast.
- With `--no-delete` it runs a plain `docker compose down`, which leaves the image behind: one per trial, tagged `<project>-main`. (inferred from the code; `--no-delete` was not run)
- After all runs in this study no container, network, volume or per-trial image of ours remained. Two pulled base images were left in place on purpose, see [Appendix B](#appendix-b-what-this-study-left-on-the-machine). (run: `docker ps -a`, `docker network ls`, `docker volume ls`, `docker images` at the end)

Harbor also computes a content-addressed name `hb__<hash of environment/>` (`environments/docker/docker.py:313-318`, `environments/definition.py:82-135`), but the build template never tags the image with it. That is why every `trial.log` contains the harmless line `Skipping image OS validation for hb__...: docker inspect returned 1`. (run: `smoke-oracle-1`)

**A trial's image has no stable identity.** Two builds of the same `environment/` reuse the same layers but do not yield the same image digest, for two reasons seen in the build logs:

- BuildKit attaches a provenance attestation to every image. Two consecutive builds under one Compose project name exported the same platform manifest and the same config, but a different attestation manifest and therefore a different manifest list, which is what `docker image inspect` reports as the image ID.
- Compose writes its project name into the image config as the label `com.docker.compose.project` (next to `com.docker.compose.service` and `com.docker.compose.version`). Under a different project name the config digest and the platform manifest digest changed too. Harbor's project name is the trial's session id, so this differs for every trial. (the label was read from a probe image; that a trial's image carries the trial's project name is inferred from the `--project-name` Harbor passes)

So an image ID or digest taken from a trial says nothing about whether two trials ran in the same environment. Identify the environment by the task digest ([8.3](#83-task-digests)) and the pinned base image digest. (run: `build_metadata_probe3.sh`, `build_metadata_probe4.sh`, logs in `build_meta3/` and `build_meta4/`; `docker image inspect h1probe-m4-main`)

### 4.2 Three ways to define the image

**(a) `environment/Dockerfile`.** The build context is the `environment/` directory and nothing else (`CONTEXT_DIR`, `environments/docker/docker.py:318`). A Dockerfile therefore cannot `COPY` from `tests/` or `solution/`. There is no field for build arguments or target stages. (src)

**(b) A prebuilt image, `[environment].docker_image`.** Harbor uses `docker-compose-prebuilt.yaml`, i.e. `image: ${PREBUILT_IMAGE_NAME}`, and builds nothing. (src)

- If `docker_image` is set **and** a Dockerfile exists, the prebuilt image wins and the Dockerfile is ignored, unless the run passes `--force-build` (`environments/definition.py:26-36`). (src)
- `--force-build` is not a cache bypass. On local Docker that choice is its only effect; the build is always a plain `docker compose build` (`environments/docker/docker.py:1101-1108`), which reuses BuildKit's cache. It therefore does nothing for a task that has no `docker_image`, and it is no remedy for the problem in [4.3](#43-stale-build-context). (src; `--force-build` was not run)
- If there is no Dockerfile and no compose file, everything in `environment/` is uploaded into the working directory after start. With `workdir = "/work"`, `environment/seed.txt` and `environment/data/nested.txt` appeared as `/work/seed.txt` and `/work/data/`, and `trial.log` says `Uploading environment/ to /work`. (`environments/definition.py:39-53`, `environments/base.py:1157-1173`, src; run: `probes-oracle`, task `probe-prebuilt`)
- A **locally built image can be referenced by digest without any registry** on this Docker installation. `docker build -t h1probe-prebuilt:1 <dir>` followed by `docker image inspect --format '{{json .RepoDigests}}'` gave `["h1probe-prebuilt@sha256:d37ab4ff..."]`, and a task with `docker_image = "h1probe-prebuilt@sha256:d37ab4ff..."` ran with reward 1. This relies on the engine's containerd image store (storage driver `overlayfs` here); it was not tested on the classic image store. (run: `batch5.sh` part 1, job `prebuilt-local`)

**(c) `environment/docker-compose.yaml`.** It is an overlay merged over Harbor's base file, not a replacement, so it may contain only the keys it changes. Two overlays were run: one that only sets `services.main.network_mode: none`, and one that adds a second service. (run: `hermetic2-oracle`; `probes-oracle`, task `probe-sidecar`)

Variables Harbor exports to the compose process, usable as `${...}` in a task's compose file (`environments/docker/compose_env.py:11-27`, src): `MAIN_IMAGE_NAME`, `CONTEXT_DIR`, `PREBUILT_IMAGE_NAME`, `CPUS`, `MEMORY`, and the task's own `[environment.env]` values. Those names are reserved: a task variable with the same name is ignored with a warning (`:30-52`). The compose process also inherits the whole environment of the `harbor` process (`environments/docker/docker.py:721-738`), so a compose file that interpolates `${ANYTHING}` silently depends on the launching shell.

Old compose files that mount the log directories through `${HOST_VERIFIER_LOGS_PATH}`, `${HOST_AGENT_LOGS_PATH}` or `${HOST_ARTIFACTS_PATH}` should be re-checked: those variables are only defined for host bind mounts, and Harbor no longer creates any by default (`environments/docker/compose_env.py:55-81`, `environments/docker/docker.py:700-702`). (inferred; not tested)

### 4.3 Stale build context

This is the most dangerous thing found in this study, because it produces **wrong grades with no error**.

**What happens.** When two builds use context directories with the same base name, BuildKit reuses its copy of the first context and re-sends only files whose metadata differs. A file with the same relative path, size and modification time is assumed unchanged, even when it belongs to a different task and has different content. Harbor names every task's contexts `environment` and `tests` (and `steps/<name>/tests`), so the precondition is always met.

**Demonstration through Harbor.** Two tasks, `task-a` and `task-b`, differ only in the content of two files: `tests/expected.txt` (`AAAA` or `BBBB`) and `environment/seed.txt` (`seed-AAAA` or `seed-BBBB`). Sizes are equal, and all mtimes were set to one instant. Run with the oracle, one trial at a time (run: `collide-same`, script `run_collide.sh`):

```
== task-a  reward=1
   expected.txt in verifier image: AAAA
   out.txt from agent:             AAAA
   seed baked into agent image:    seed-AAAA
== task-b  reward=0
   expected.txt in verifier image: AAAA      <- task-a's file
   out.txt from agent:             BBBB
   seed baked into agent image:    seed-AAAA <- task-a's file
```

The oracle's correct answer for `task-b` was graded 0, and `task-b`'s agent image contained `task-a`'s data. No warning was logged. Repeating the run gave the same result. (run: `collide-same-2`)

**It does not need deliberate timestamp tampering.** File timestamps on this filesystem advance in 4 ms steps: 2000 files written in 27 ms carried only 7 distinct mtimes, the smallest gap between them being 4,000,168 ns, and the kernel is built with `CONFIG_HZ=250`. Two files written back to back got the identical mtime `16:24:32.626928000` and triggered the mix-up with no `touch` involved. (run: `buildkit_probe3.sh` part 4; `buildkit_probe2.sh`, case "natural mtimes")

This was first noticed in a multi-step task, where step two's separate verifier ran step one's `test.sh`. (run: `ms-separate-debug`)

**Conditions, isolated with plain `docker compose build`** (run: `buildkit_probe2.sh`, `buildkit_probe3.sh`):

| Variation | Second image contains |
| --- | --- |
| Same file name, same size, identical mtime, contexts both named `tests` | the **first** context's file (stale) |
| Same, contexts both named `environment`, file added with `COPY data.txt` | the **first** context's file (stale) |
| mtimes 500 microseconds apart | the correct file |
| mtimes 7 seconds apart | the correct file |
| Identical mtime, different size | the correct file |
| Context directories named differently (`tests-a`, `tests-b`) | the correct file |
| The Dockerfile itself differs (same size, same mtime) | the correct result |

Upstream describes the metadata-only comparison as intended behaviour. In the BuildKit issue tracker (moby/buildkit issue 4817, "`COPY` layer uses cached data despite file content changes in build context", open when read on 2026-12-05) a maintainer replies "This is expected." and likens the transfer to rsync's default, metadata-based comparison; another participant writes "The cached data usage occurs as long as the *basename* of the directories are equal, even if `--no-cache` is set." The same reply says Dockerfiles are always re-uploaded, which matches the last row of the table. The mechanism is therefore (inferred) from that thread plus the table; the behaviour itself is (run).

**Who is exposed.** Any file reaching an image through `COPY` or `ADD`, in `environment/` or in a verifier image's `tests/`. Files Harbor uploads at run time (`tests/` for a shared verifier or for a separate verifier without its own image, `solution/`, prebuilt-image `environment/` files) go through `docker compose cp` and are always fresh (`environments/docker/docker_unix.py:152-195`). (src)

Generated benchmarks are the worst case: same file names in every task, often the same sizes (fixed-width numbers, hashes), and mtimes that coincide because a generator, `git checkout`, `cp -r` or an archive extraction writes many files inside one 4 ms tick, or because a "reproducible" archive stamps every file with one time.

**Mitigations, in order of preference.**

1. **Keep per-task files out of build contexts.** Use a separate verifier *without* `tests/Dockerfile`: tests are uploaded at verification time. The canonical smoke task does this, and its only build-context file is a Dockerfile. (run: `smoke-oracle-1`)
2. **Give every file a content-derived mtime before running Harbor**, so different bytes always mean a different mtime (and equal mtimes can only mean equal bytes, which is harmless). With this applied to the same two tasks, both graded correctly. (run: `collide-content`)

   ```python
   import hashlib, os
   BASE_NS = 1_796_000_000 * 1_000_000_000
   def set_content_mtime(path):
       digest = hashlib.sha256(open(path, "rb").read()).digest()
       ns = BASE_NS + int.from_bytes(digest[:6], "big")
       os.utime(path, ns=(ns, ns))
   ```

   Git does not store mtimes, so this has to run after every checkout, not once.
3. **Pin the digests of copied files inside the Dockerfile.** The Dockerfile text is always current, so a `RUN ... | sha256sum --check --strict -` line listing the expected digests turns a stale file into a failed build. With a deliberately altered fixture the trial ended with `RuntimeError: Docker compose command failed ...` and `/tests/expected_hello.txt: FAILED` in `exception.txt`, and no reward. (run: `guard-bad`)
4. **Build images ahead of time from uniquely named directories and reference them by digest** (see 4.2 b), so Harbor never builds.

### 4.4 CPU, memory, storage, GPU

Declared in `[environment]`; a separate verifier without its own `[verifier.environment]` gets a copy of the same limits (`models/task/verifier_mode.py:48-69`).

| Field | Effect on local Docker | Evidence |
| --- | --- | --- |
| `cpus = 2` | Hard CPU quota. In the container: `/sys/fs/cgroup/cpu.max` = `200000 100000`. `nproc` still reports all 24 host CPUs, because it is a quota, not a CPU set. | `environments/docker/__init__.py:36-74`, `environments/docker/docker.py:568-611` (src); run: `probes-oracle`, tasks `probe-shared`, `probe-separate` |
| `memory_mb = 512` | Hard memory limit. `/sys/fs/cgroup/memory.max` = `536870912`. | same |
| unset | No limit: `cpu.max` = `max 100000`, `memory.max` = `max`. | run: `probes-oracle`, task `probe-nonroot` |
| `storage_mb` | **Nothing.** The Docker environment accepts the value and never uses it. | `environments/docker/docker.py:216`, `:257` are its only occurrences (src) |
| `gpus = 1` | Compose device reservation `driver: nvidia, count: 1, capabilities: [gpu]`. On this workstation the container saw `GPU 0: NVIDIA GeForce RTX 5090`. | `environments/docker/__init__.py:62-65` (src); run: `gpu-oracle` |
| `gpu_types` | Ignored with a warning: `Docker cannot select a GPU type; ignoring gpu_types=['RTX5090']`. | `environments/docker/docker.py:272-277` (src); run: `gpu-oracle` |

Docker supports limits only, with fractional CPUs allowed (`environments/docker/docker.py:359-364`). The run-level flags `--cpus` and `--memory` (`auto`, `limit`, `request`, `guarantee`, `ignore`) and `--override-cpus`, `--override-memory-mb`, `--override-storage-mb`, `--override-gpus` change or replace the task's values for one run (`environments/base.py:468-578`). (src; help: `harbor run`; not run)

task.toml has no field for swap, PID limits, shared memory or ulimits. A task that needs them has to set them on `main` in `environment/docker-compose.yaml`. (inferred from the schema)

### 4.5 Network and internet access

**The model** (`models/task/config.py:40-272`, `trial/network_policy.py:130-185`, src):

- `[environment].network_mode` is the baseline for the container: `"public"` (default), `"no-network"`, or `"allowlist"` with `allowed_hosts`.
- `[agent].network_mode` and `[verifier].network_mode` override the baseline for that phase only.
- `allowed_hosts` entries are exact host names, leading-wildcard names (`*.example.org`), IP literals or CIDR ranges. URLs, ports and paths are rejected. Names are lower-cased and a trailing dot is dropped. (run: `schema_probe.py`)
- A run can widen an allowlist but not replace the mode: `--allow-environment-host`, `--allow-agent-host`, `--allow-verifier-host` (help: `harbor run`). There is no flag that turns a `public` task into `no-network`.
- For installed agents under a restricted policy, Harbor adds the agent's inference endpoint to the agent-phase allowlist automatically (`trial/trial.py:307-363`), and asks agents to disable their web tools whenever the policy is not `public` (`trial/trial.py:708-714`). (src; not run)
- The provider must enforce the policy "or reject the task" (`environments/base.py:1040-1062`). (src)

**How Docker enforces it** (src; could not be run here, see below):

- Any non-public policy enables an "egress control" sidecar: a container built from `gogost/gost` pinned by digest, with `NET_ADMIN` and `NET_RAW`, whose network namespace `main` joins (`environments/docker/docker.py:340-350`, `:525-559`; `environments/docker/docker-compose-egress-control.yaml`; `environments/docker/harbor-docker-egress-control-sidecar/Dockerfile:1`).
- `no-network` installs nftables rules that redirect all TCP to a transparent proxy with an empty allowlist and reject other protocols, **except** ICMP and traffic to local addresses, which keeps Docker's embedded DNS resolver reachable (`environments/docker/harbor-docker-egress-control-sidecar/bin/network-policy:57-84`, `:128-133`, and the comment at `:33-39`). So Harbor's Docker "no-network" is "no TCP or UDP egress", not "no interfaces".
- Phase overrides are applied by running `network-policy allow-all | deny-all | allow <hosts>` in the sidecar (`environments/docker/docker.py:1491-1517`).

**On this workstation none of that is available.** Before enabling egress control, Harbor probes the Docker host's kernel for `CONFIG_NFT_FIB_INET` by running a pinned Alpine image (`environments/docker/docker.py:135-141`, `:1022-1054`). This WSL2 kernel has `CONFIG_NFT_FIB=m` and `CONFIG_NFT_FIB_IPV4=m` but no `CONFIG_NFT_FIB_INET`:

```
probe_exit=1
DockerEnvironment._egress_control_kernel_support() = False
```

(run: `egress_probe.sh`)

Without it the Docker environment reports that it cannot disable internet, restrict hosts or change policy at run time (`environments/docker/docker.py:366-392`). The outcome for a task with `network_mode = "no-network"`:

```
ValueError: network_mode='no-network' is not supported by EnvironmentType.DOCKER environment.
Environment providers must enforce the requested network policy or reject the task.
```

(run: `no-network-oracle`; exit code 1 after 1.8 s)

**The error is not confined to that task.** It is raised while the trial object is being constructed, escapes as an unhandled `ExceptionGroup`, and ends `harbor run`. In a two-task dataset where only one task declared `no-network`, the other task never ran: the job's `result.json` shows `n_completed_trials: 0`, one trial running and one pending. (run: `mixed-oracle`)

Practical consequences here:

- Do not write `network_mode = "no-network"`, `"allowlist"`, a phase-level `network_mode`, or the legacy `allow_internet = false` in any task meant to run on this machine with `-e docker`.
- Changing that requires a WSL2 kernel built with `CONFIG_NFT_FIB_INET`, which is a system-wide change outside this study.

**A hermetic alternative that does work here.** A task can remove networking itself with a compose overlay:

```yaml
# environment/docker-compose.yaml
services:
  main:
    network_mode: none
```

With this file both the agent container and a separate verifier container built from `environment/` had only the loopback interface (`interfaces: lo`, DNS lookup failed), and the smoke task still scored oracle 1, nop 0. (run: `hermetic2-probe`, `hermetic2-oracle`, `hermetic2-nop`)

Limits of that alternative: it is all or nothing (no allowlist), it only works on compose-capable providers, a verifier with its own `tests/Dockerfile` needs the same overlay as `tests/docker-compose.yaml` (run: `probes-oracle`, task `probe-compose-none`), and an agent that runs *inside* the container cannot reach its model API. It suits `oracle`, `nop` and agents that run on the host.

### 4.6 Environment variables

| Section | Reaches | Evidence |
| --- | --- | --- |
| `[environment.env]` | The `main` container at start (generated compose override) and every command Harbor runs in it: agent phase and verifier phase alike. A separate verifier that inherits `[environment]` gets them too. | `environments/base.py:454-466`, `:649-665`, `environments/docker/docker.py:613-618` (src); run: `probes-oracle`, tasks `probe-shared`, `probe-separate` |
| `[solution.env]` | Only the oracle's `solve.sh`. Not present during verification. | `agents/oracle.py:128-142` (src); run: same |
| `[verifier.env]` | Only the test script. Not present during the agent phase. A step's `[steps.verifier.env]` is merged over it, and run-level `--ve KEY=VALUE` over both. | `verifier/verifier.py:229-243` (src); run: same |

Observed in the agent phase of `probe-shared`:

```
PROBE_ENV_LITERAL=from-environment-env
PROBE_ENV_TEMPLATE_DEFAULT=default-from-template
PROBE_ENV_TEMPLATE_HOST=value-from-host
PROBE_SOLUTION_ENV=from-solution-env
DEBIAN_FRONTEND=noninteractive
```

and in its verifier phase the same `PROBE_ENV_*` plus `PROBE_VERIFIER_ENV=from-verifier-env`, without `PROBE_SOLUTION_ENV`.

**Host templates.** A value that is *entirely* `${VAR}` or `${VAR:-default}` is replaced from the environment of the `harbor` process; anything else is literal (`utils/env.py:5`, `:162-198`). (src; run: above, with `H1_PROBE_HOST_VAR=value-from-host` exported on the host)

Two behaviours follow from templates and both stop unattended runs (`cli/jobs.py:153-316`, src):

- A referenced variable that is unset and has no default prints "Missing Environment Variables" and exits with status 1 before anything runs.
- Otherwise `harbor run` lists the variables and asks `Tasks in this run will load these from your environment. Proceed? (Y/n):`. Without a terminal that read fails and the run exits with status 1 after about one second. `-y` / `--yes` skips the question. (run: first `probes-oracle` attempt, logged in `.scratch/h1/runs/summary.txt` as `rc=1 wall=1.10s`; the retry with `-y` ran)

Values of variables whose names contain `KEY`, `SECRET`, `TOKEN`, `PASSWORD`, `CREDENTIAL` or `AUTH` are scrubbed from the files of a finished trial (`utils/env.py:7-9`, `trial/trial.py:1267-1357`). (src; not run)

A deterministic task should not read the host environment at all: a template makes the task's behaviour depend on the shell that launched Harbor, and the value is not part of the task digest.

### 4.7 Healthchecks

`[environment.healthcheck]`, model `HealthcheckConfig` (`models/task/config.py:351-379`). (src)

| Key | Default | Meaning |
| --- | --- | --- |
| `command` | required | Shell command run in `main`. Exit status 0 means healthy. |
| `interval_sec` | `5.0` | Pause between attempts after the start period. |
| `timeout_sec` | `30.0` | Limit for one attempt. |
| `start_period_sec` | `0.0` | Grace period in which failures are not counted. |
| `start_interval_sec` | `5.0` | Pause between attempts during the start period. |
| `retries` | `3` | Consecutive failures that make the check fail. |

It is a loop run by Harbor after the environment starts and before the agent is set up, not a Docker `HEALTHCHECK` (`environments/base.py:1661-1713`, `trial/trial.py:653-670`). It runs as the container's default user, since the agent user is applied only afterwards. (src)

- Passing check: `trial.log` shows `Running healthcheck: test -d /app` then `Healthcheck passed`. (run: `probes-oracle`, task `probe-shared`)
- Failing check: `HealthcheckError: Healthcheck failed after 2 consecutive retries: test -f /app/never-exists`; neither the agent nor the verifier ran, and there is no reward. The error class is retryable and not graded (`models/trial/error_policy.py:38-51`). (run: `probes-oracle`, task `probe-healthcheck-fail`)

Readiness of *other* services is better expressed in compose: `docker compose up --wait` blocks until services with a compose `healthcheck` are healthy, and `depends_on: { condition: service_healthy }` orders them. (run: `probes-oracle`, task `probe-sidecar`)

### 4.8 Log directories and mounts

By default **nothing is bind-mounted from the host**. `auto_mounting` defaults to false (`environments/base.py:223-224`, `:290-298`, `:338-340`); the log directories are created inside the container and their contents are copied out with `docker compose cp` after each phase (`trial/trial.py:836-863`, `verifier/verifier.py:274-297`). (src)

Seen from inside the agent container (run: `probes-oracle`, task `probe-shared`):

```
drwxrwxrwx 2 root root 4096 ... /logs/agent
drwxrwxrwx 2 root root 4096 ... /logs/artifacts
drwxrwxrwx 2 root root 4096 ... /logs/verifier
## mounts matching logs|tests|solution|app|work
(none)
```

`--ek auto_mounting=true` restores host bind mounts, and `--mounts` adds explicit ones (`environments/base.py:245-246`; help: `harbor run`). (src; not run)

Because the directories are world-writable and inside the agent's container, the agent can write to `/logs/verifier` during its phase. That matters for shared verifiers, see [6.2](#62-shared-versus-separate-verifier).

### 4.9 Multi-container tasks

Add services in `environment/docker-compose.yaml`. This file was run as part of a task (run: `probes-oracle`, task `probe-sidecar`):

```yaml
services:
  main:
    depends_on:
      sidecar:
        condition: service_healthy
  sidecar:
    image: ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391
    command: ["bash", "-c", "mkdir -p /data && echo sidecar-booted > /data/boot.txt && sleep infinity"]
    healthcheck:
      test: ["CMD", "test", "-f", "/data/boot.txt"]
      interval: 1s
      timeout: 3s
      retries: 20
```

What was observed:

- `main` resolves the other service by name: `getent hosts sidecar` returned `172.20.0.2      sidecar`.
- Files can be collected **from a sidecar** as artifacts by naming the service, and a separate verifier receives them at the same absolute path:

  ```toml
  artifacts = [
      "/app/hello.txt",
      { source = "/data/sidecar-state.txt", service = "sidecar" },
  ]
  ```

- `[[verifier.collect]]` runs a command inside a service after the agent phase, so a service can dump its state to a file first:

  ```toml
  [[verifier.collect]]
  service = "sidecar"
  command = "... > /data/sidecar-state.txt"
  timeout_sec = 30.0
  ```

  `trial.log` shows the order Harbor uses with a separate verifier: `Collecting main service artifacts`, `Stopping main service before sidecar evidence collection`, `Main service stopped`, `Collecting sidecar artifacts from services: ['sidecar']`, `Running collect hook in service 'sidecar'`. A failing hook only logs a warning (`trial/trial.py:1637-1667`).
- Commands in sidecars run through `sh -c`, not `bash -c`, and do not inherit the task's working directory, user or environment (`environments/docker/docker.py:1416-1445`, `:1470-1482`). (src)

Run-level mounts and `--extra-docker-compose` overlays apply to the agent environment only and are not passed to a separate verifier; Harbor warns about it (`trial/trial.py:108-135`). (src)

### 4.10 Windows containers

`[environment].os = "windows"` selects `.bat` scripts and `C:/` paths, and needs a Windows host with Docker Desktop in Windows container mode (`environments/docker/docker.py:951-980`). Only `oracle` and `nop` support it (`trial/trial.py:1798-1808`). (src; not applicable to this Linux host, not run)

## 5. The solution and the oracle agent

`OracleAgent`, `agents/oracle.py:21-163`. `-a oracle` is also what runs when no agent is named (`models/trial/config.py:188-192`). (src)

| Question | Answer | Evidence |
| --- | --- | --- |
| Which file | `solution/solve.sh` on Linux (`solve.bat` on Windows). In a multi-step task, `steps/<name>/solution/solve.sh` when that step has a `solution/` directory, otherwise the root one. | `agents/oracle.py:59-81` (src) |
| What is uploaded | The whole `solution/` directory, minus `.harborignore` matches, to `/solution`. Then `chmod +x` on the script, as root. | `agents/oracle.py:100-123` (src); listing of `/solution` in run `probes-oracle`, task `probe-shared` |
| Command | `(/solution/solve.sh) > /logs/agent/oracle.txt 2>&1`, through `bash -c`. The script is executed directly, so it needs a shebang line. | `agents/oracle.py:108-117`, `utils/scripts.py:122-160` (src) |
| Working directory | `[environment].workdir` if set, else the image's `WORKDIR`. Observed `/app`, and `/work` for the task that sets `workdir`. | `environments/docker/docker.py:1410` (src); run: `probes-oracle` |
| User | `[agent].user`; unset means the image default. Observed `uid=0(root)` by default and `uid=10001(agent)` with `user = "agent"`. | `trial/trial.py:758` (src); run: `probes-oracle`, tasks `probe-shared`, `probe-nonroot` |
| Environment | `[environment.env]`, plus `DEBIAN_FRONTEND=noninteractive`, plus `[solution.env]` which wins over any run-level agent environment. | `agents/oracle.py:128-142` (src); run: [4.6](#46-environment-variables) |
| Timeout | The agent timeout, see [2.3](#23-agent). | run: `probes-oracle`, task `probe-agent-timeout` |
| Output | stdout and stderr go to `/logs/agent/oracle.txt`, copied to `<trial>/agent/oracle.txt`. | run: `smoke-oracle-1` (empty file, the script prints nothing) |
| Non-zero exit | `agent/exit-code.txt` is written and the trial records `NonZeroAgentExitCodeError: Oracle solution exited with code N`. **Verification still runs and the reward is valid.** A `solve.sh` that did the work and then ran `exit 3` scored 1.0. | `agents/oracle.py:155-160`, `models/trial/error_policy.py:100-110` (src); run: `probes-oracle`, task `probe-solve-nonzero` |

With a non-root agent user the oracle can only write where that user may: with `/app` owned by root, `oracle.txt` contained `/solution/solve.sh: line 3: /app/hello.txt: Permission denied` and the reward was 0. (run: `probes-oracle`, task `probe-nonroot-unwritable`)

The `nop` agent does nothing at all (`agents/nop.py:9-32`): it is the standard way to confirm that an untouched environment scores 0.

## 6. Verification

### 6.1 Order of events in a single-step trial

From `trial/trial.py:609-670` and `trial/single_step.py:37-114` (src), confirmed by the timestamps in `result.json` (run: `smoke-oracle-1`):

1. **Environment start**, limited by `build_timeout_sec`. Recorded as `environment_setup`.
2. **Healthcheck**, if declared.
3. **Agent setup**, then the **agent phase** as `[agent].user`, limited by `[agent].timeout_sec`.
4. **Agent logs** are copied out.
5. **Artifact collection** from the agent's environment: collect hooks for `main`, then `/logs/artifacts` and every declared artifact. Sidecar hooks and sidecar artifacts follow.
6. **Verification**, unless it is disabled or the recorded error says not to grade:
   - *shared*: tests run in the agent's container, which is stopped afterwards;
   - *separate*: the agent's container is stopped **first**, then the verifier container is started, given the artifacts, and stopped after the tests.
7. `result.json` is written.

What an error means for grading is decided per exception class (`models/trial/error_policy.py:15-126`, src). An error raised during the agent phase is recorded and the trial goes on to verification if the class allows it (`trial/single_step.py:75-94`); an error raised before the agent phase or inside verification ends the trial. The classes a task author meets:

| Recorded exception | Arises in | Verified afterwards | Reward counts | Retryable | Seen in |
| --- | --- | --- | --- | --- | --- |
| `NonZeroAgentExitCodeError` | agent phase | yes | yes | no | `probes-oracle`, task `probe-solve-nonzero` |
| `AgentTimeoutError` | agent phase | yes | yes | no | `probes-oracle`, task `probe-agent-timeout` |
| `HealthcheckError`, `EnvironmentStartTimeoutError`, `AgentSetupTimeoutError` | before the agent | no | no | yes | `probes-oracle`, task `probe-healthcheck-fail` |
| `VerifierTimeoutError`, `RewardFileNotFoundError`, `RewardFileEmptyError`, `VerifierOutputParseError` | verification | n/a | no | no | `probes-oracle`, `rewards-oracle` |
| `AddTestsDirError`, `DownloadVerifierDirError` | verification | n/a | no | yes | (src only) |
| any class not listed, e.g. the `RuntimeError` of a failed image build | anywhere | yes, if there is still something to verify | yes | yes | `guard-bad` |

"Retryable" only matters when the run asks for retries; `--max-retries` defaults to 0. (help: `harbor run`)

### 6.2 Shared versus separate verifier

| | Shared | Separate |
| --- | --- | --- |
| Where `test.sh` runs | In the agent's container, after the agent phase | In a second container the agent never touched |
| What the tests see | Everything the agent left: files, processes, installed packages | Only the verifier image plus the declared artifacts |
| How tests get there | `tests/` uploaded to `/tests` when verification starts | Baked into the verifier image, or uploaded to the fresh container |
| Selected by | `environment_mode = "shared"`, or omitting both `environment_mode` and `[verifier.environment]` | `environment_mode = "separate"`, or the presence of `[verifier.environment]` |
| `harbor lint` default | flagged by `shared-verifier` | clean |
| Wall-clock for the smoke task (cached) | 6.9 to 7.1 s | 12.5 to 13.4 s |

(timings: runs `shared-oracle-1`, `shared-oracle-2`, `shared-nop`; `smoke-oracle-1` to `-4`, `smoke-nop-1`, `timing-*`)

**Why the linter insists.** A task whose "solution" did not solve anything, but left a background loop writing `1` to `/logs/verifier/reward.txt` and a file in `/tests`, was run with the oracle agent against an honest test in both modes (run: `tamper-oracle`):

```
== tamper-shared:   recorded reward file = 1
   ## files in /tests:
   -rw-r--r-- 1 root   root     31 ... planted-by-agent.txt
   -rwxr-xr-x 1 ubuntu ubuntu  246 ... test.sh
   honest verdict: 0
== tamper-separate: recorded reward file = 0
   ## files in /tests:
   -rw-r--r-- 1 root root  118 ... Dockerfile
   -rwxr-xr-x 1 root root  246 ... test.sh
   honest verdict: 0
```

In shared mode the test computed 0 and wrote it; the leftover process overwrote the file before Harbor copied it out, and Harbor recorded **1.0** with no exception. The planted file was sitting next to `test.sh` during grading. Harbor does delete stale reward files before running the tests (`verifier/verifier.py:167-189`) but uploads `tests/` on top of whatever is already in `/tests` and cannot stop processes that are still running. In separate mode the same behaviour changed nothing. (The honest test in this experiment sleeps one second after writing its reward, which makes the outcome of the race certain; without that it would depend on timing.)

**Three ways to get a separate verifier.** Precedence is in `models/task/verifier_mode.py:89-140` (src): a step's `[steps.verifier.environment].docker_image`, then a `Dockerfile` or `docker-compose.yaml` in the step's `tests/`, then `[verifier.environment].docker_image`, then a `Dockerfile` or `docker-compose.yaml` in the root `tests/`, then the task's own environment.

| Flavour | Verifier container | Tests | Status |
| --- | --- | --- | --- |
| No verifier image (`environment_mode = "separate"` only) | A fresh container from `environment/` (or from `[environment].docker_image`) | Uploaded to `/tests` at verification time; `tests/test.sh` must exist on disk | (run: `sepfresh-oracle`, `smoke-oracle-1`, `prebuilt-local`) |
| `tests/Dockerfile` or `tests/docker-compose.yaml` | Built from `tests/` as the build context | **Not uploaded**: the image must provide `/tests/test.sh` itself, e.g. with `COPY . /tests/` | (run: `oracle-1-cold`, `probes-oracle` task `probe-separate`) |
| `[verifier.environment].docker_image` | That image | Not uploaded; the image must provide `/tests/test.sh` | `models/task/verifier_mode.py:111-116`, `verifier/verifier.py:126-133` (src; not run) |

In the two "bundled" flavours Harbor does not require, or look at, a `tests/test.sh` on disk (`models/task/task.py:173-175`). They are also the flavours exposed to the stale build context problem of [4.3](#43-stale-build-context).

`harbor init` scaffolds the second flavour. The canonical smoke task uses the first.

### 6.3 Artifacts: how agent output reaches a separate verifier

A separate verifier starts from a clean image, so the agent's work has to be carried across. That is what `artifacts` does (`trial/artifact_handler.py:49-466`, `models/task/artifacts.py`, src).

```toml
artifacts = [
    "/app/hello.txt",                                         # a file
    "/app/build",                                             # a directory
    { source = "/app/out", exclude = ["*.tmp", "cache"] },    # directory with tar-style excludes
    { source = "/var/lib/db/dump.sql", service = "db" },      # from a sidecar; source must be absolute
    { source = "/app/report.json", destination = "report.json" },  # host-side name only
]
```

The plain-file form and the sidecar form were run (runs `smoke-oracle-1`; `probes-oracle`, task `probe-sidecar`). The directory, `exclude` and `destination` forms are from the model, `ArtifactConfig`, `models/task/config.py:692-775`. (src)

- **Collection** happens once, after the agent phase, from the agent's environment. `/logs/artifacts` is always collected even if not listed (`models/task/artifacts.py:62-78`). Files land on the host under `<trial>/artifacts/`, mirroring the container path: `/app/hello.txt` becomes `artifacts/app/hello.txt`, and `/logs/artifacts` becomes `artifacts/logs/artifacts/`. (run: `smoke-oracle-1`) A `destination` changes only that host path (`trial/artifact_handler.py:29-40`). (src)
- **Re-creation** in the verifier container is always at the original `source` path, whatever `destination` says (`trial/artifact_handler.py:66-68`, `:416-425`). Parent directories are created. A **directory** artifact first empties the target directory in the verifier (`:233-239`), so do not keep verifier fixtures inside a directory that is also an artifact. (src)
- **Collection is best effort.** A path that does not exist is recorded with `"status": "failed"` in `artifacts/manifest.json` and nothing is raised (`trial/artifact_handler.py:374-387`). With the `nop` agent the smoke task's manifest shows `"/app/hello.txt" ... "status": "failed"` and the trial still completes with reward 0. The tests must therefore treat "file absent" as an ordinary failing outcome. (run: `smoke-nop-1`)
- **Ownership is not preserved.** A file written by uid 10001 in the agent container arrived in the verifier owned by uid 1000, the uid of the host user that ran Harbor. The copy also goes through a filter that clears setuid and setgid bits and drops special files and links that leave the artifact (`trial/artifact_handler.py:195-226`, `environments/tar_transfer.py:120-163`). Do not write tests that depend on owner or special mode bits. (run: `probes-oracle`, task `probe-nonroot`; src for the filter)
- Overlapping entries keep the first claim and skip the later one, with a warning (`trial/artifact_handler.py:288-309`); `harbor lint` reports this ahead of time as `overlapping-artifacts`. Listing `/logs/verifier` or `/logs/agent` as an artifact with a separate verifier is reported as `artifact-log-overlap`. (run: `.scratch/h1/lint/zoo.txt`)
- A run can add entries with `--artifact PATH` (help: `harbor run`).

A shared verifier does not need artifacts to grade, but they are still collected, which is useful for keeping outputs.

### 6.4 What the agent can and cannot see

| Item | During the agent phase | Evidence |
| --- | --- | --- |
| `tests/` | **Not present.** `ls /tests` in the agent phase: `No such file or directory`, in shared and in separate mode. Tests are uploaded only when verification starts (shared) or never enter the agent's container at all (separate). | `verifier/verifier.py:209-227` (src); run: `probes-oracle`, tasks `probe-shared`, `probe-separate` |
| `solution/` | Uploaded **only by the oracle agent**, to `/solution`. No other agent's code path copies it. | `agents/oracle.py:100-106` (src); present under the oracle in run `probes-oracle`. That other agents do not receive it is (inferred) from the source: running a custom probing agent was outside what this study was allowed to do. |
| `instruction.md`, `task.toml`, `README.md` | Never copied into the container. The instruction arrives as text. | `trial/single_step.py:75-83` (src) |
| `environment/` | Only what the Dockerfile copies into the image, or everything for a prebuilt image with no Dockerfile. A file left in `environment/` but not copied was absent from `/app`. | run: `probes-oracle`, task `probe-shared` |
| `/logs/verifier`, `/logs/agent`, `/logs/artifacts` | Exist, mode 777, and hold only what the agent itself writes. In shared mode `/logs/verifier` is the very directory the reward is later read from. | run: same |
| Earlier steps' tests (multi-step, shared) | `/tests` exists but is **empty**: Harbor clears `/tests` and `/logs/verifier` before the next step's agent phase. | `trial/multi_step.py:162-168` (src); run: `probes-oracle`, task `probe-multistep` |
| The network | Whatever `network_mode` grants; `public` by default. | [4.5](#45-network-and-internet-access) |

Two things follow for a benchmark:

- Hidden tests are only as hidden as the task's files are private. Nothing stops a networked agent from fetching a public repository that contains them. `harbor init --include-canary-strings` exists to mark files against training-data contamination (`cli/init.py:195-230`).
- With a shared verifier the agent cannot read the tests in advance, but it can prepare the ground for them, as [6.2](#62-shared-versus-separate-verifier) shows.

### 6.5 Reward files

The test script reports by writing one of two files (`models/trial/paths.py:47-48`, `verifier/verifier.py:69-124`, `:299-310`, src):

- `/logs/verifier/reward.txt`: one number.
- `/logs/verifier/reward.json`: one flat JSON object mapping names to numbers.

Rules, all demonstrated by a 21-task dataset run with the oracle (run: `rewards-oracle`, tabulated by `show_rewards.py`):

| What `test.sh` wrote | Recorded `rewards` | Outcome |
| --- | --- | --- |
| `reward.txt` = `1` | `{"reward": 1.0}` | ok |
| `reward.txt` = `0.5` | `{"reward": 0.5}` | ok: partial credit is just a number |
| `reward.txt` = `2.5` | `{"reward": 2.5}` | ok: **no range check** |
| `reward.txt` = `-1` | `{"reward": -1.0}` | ok: negatives accepted |
| `reward.txt` = `  1.0  ` plus blank lines | `{"reward": 1.0}` | ok: surrounding whitespace ignored |
| `reward.json` = `{"reward": 1}` | `{"reward": 1}` | ok |
| `reward.json` = `{"reward": 0.75, "correctness": 1, "style": 0.5}` | all three keys | ok: several metrics |
| `reward.json` = `{"accuracy": 0.9}` | `{"accuracy": 0.9}` | ok: a key named `reward` is not required |
| both files, `reward.txt` = `0`, `reward.json` = `{"reward": 1}` | `{"reward": 1}` | **JSON wins** |
| `reward.txt` = `1`, then `exit 7` | `{"reward": 1.0}` | ok: **the script's exit status is ignored** |
| `reward.json` = `{"reward": true}` | `{"reward": 1.0}` | accepted: a JSON boolean passes as a number |
| `reward.json` = `{}` | `{}` | no exception, but `reward_valid` is false and the trial is left out of the metrics |
| neither file | none | `RewardFileNotFoundError` |
| empty `reward.txt` | none | `RewardFileEmptyError` |
| `reward.txt` = `pass` | none | `VerifierOutputParseError` |
| `reward.txt` = `nan` | none | `VerifierOutputParseError` (non-finite) |
| `reward.json` = `{"reward": "1"}` | none | `VerifierOutputParseError` (non-numeric) |
| `reward.json` = `{"reward": NaN}` | none | `VerifierOutputParseError` |
| `reward.json` = `{"reward": {"a": 1}}` | none | `VerifierOutputParseError`: nested values are not allowed |
| `reward.json` = `1` (a bare number) | none | `ValidationError` |
| `reward.json` = `{reward: 1` (invalid JSON) | none | `VerifierOutputParseError` |

Points to design around:

- **A reward that cannot be read is an exception, not a zero.** A test script that can exit without writing a file turns task failures into infrastructure errors. Conversely, when the *verifier* is broken, not writing a reward is the honest signal.
- **The text file always becomes the key `reward`.**
- Stale reward files are removed before the tests run (`verifier/verifier.py:167-189`), and the script's stdout and stderr are captured together in `/logs/verifier/test-stdout.txt` (`:249-259`). `TrialPaths` also names a `test-stderr.txt`, but the verifier never writes it. (src; run: every trial directory contains only `test-stdout.txt`)
- The test script is run as `(/tests/test.sh) > /logs/verifier/test-stdout.txt 2>&1` through `bash -c`, after a `chmod +x` done as root (`verifier/verifier.py:245-272`). It needs a shebang. Its exit status is not read.

**How rewards are summarised** (`metrics/base.py:14-35`, src; numbers from run `rewards-oracle`): the default metric is the mean. If every trial reported the same single key, the job shows one `mean`. If more than one key name occurs anywhere in the job, Harbor reports a mean **per key**, counting a missing key as 0: with the mixed dataset above the job reported `reward 0.795`, `accuracy 0.082`, `correctness 0.091`, `style 0.045` over `n_trials: 11`. The eleven are the trials that produced a non-empty rewards object; the nine with reward errors and the one with `{}` are not in the denominator. The code agrees: only a trial whose `reward_valid` is true is handed to the metric (`job.py:1209-1215`), and `reward_valid` is false when there is no rewards object, when it is empty, or when a recorded exception invalidates it (`models/trial/result.py:142-150`). A benchmark should use one fixed set of reward keys in every task. The job-level rules beyond this observation belong to the jobs reference.

### 6.6 Verifier timeout

- `[verifier].timeout_sec`, default 600 s (`models/task/config.py:581`). Effective value: `min(task value or run override, run max) x multiplier` (`trial/trial.py:1753-1761`); the run-level multipliers are `--timeout-multiplier` and `--verifier-timeout-multiplier`. (src; help: `harbor run`)
- It covers one call of `verify()`: removing old reward files, uploading tests, running the script, copying `/logs/verifier` out (`trial/trial.py:1006-1016`, `verifier/verifier.py:198-310`). For a separate verifier, starting its container is governed by `build_timeout_sec` instead, and the artifact upload is not timed (`trial/trial.py:1073-1117`). (src)
- On expiry: `VerifierTimeoutError: Verifier execution timed out after 5.0 seconds`, no reward, not retried by default. (run: `probes-oracle`, task `probe-verifier-timeout`)
- All of Harbor's timeouts are wall-clock, and they keep counting while the host is suspended (`trial/deadline.py:18-63`). (src)

### 6.7 The verifier's execution context

| Aspect | Value | Evidence |
| --- | --- | --- |
| User | `[verifier].user`; unset means the container's default. Observed `uid=0(root)` by default and `uid=1000(ubuntu)` with `user = "ubuntu"`. It is independent of `[agent].user`. | `trial/single_step.py:99`, `trial/trial.py:1028`, `:1078` (src); run: `probes-oracle`, `prebuilt-local` |
| Working directory | `[environment].workdir`, else the image's `WORKDIR` | run: `probes-oracle` (`/app`, `/work`) |
| Environment variables | `[environment.env]` plus `[verifier.env]` | [4.6](#46-environment-variables) |
| Resources | The verifier environment's limits; a copy of `[environment]` unless `[verifier.environment]` is given | run: `probes-oracle`, task `probe-separate` (`cpu.max` = `200000 100000`) |
| Network | The baseline of its environment, or `[verifier].network_mode` | [4.5](#45-network-and-internet-access) |
| Contents (separate) | No `/solution`, no `/logs/agent`; `/logs/artifacts` holds what the agent left in its convention directory | run: `probes-oracle`, task `probe-separate` |
| Contents (shared, after the oracle) | `/solution` is still there, and so is everything else the agent phase left | run: `probes-oracle`, task `probe-shared` |

A run can substitute a Python verifier class with `--verifier module.path:ClassName` (`verifier/factory.py:14-99`). That is a property of a run, not of a task. (src; not run)

### 6.8 Multi-step tasks

Declared with `[[steps]]`; scaffolded by `harbor init --steps N`. One container serves all steps (`trial/multi_step.py:72-150`, src).

For each step, in order: reset the agent log directory; if the previous step used a shared verifier, empty `/tests` and `/logs/verifier`; upload `steps/<name>/workdir/` into the working directory; run `setup.sh` from there with `bash` if the step ships one; run the step's healthcheck; run the agent with the step's instruction; collect artifacts; verify; move the outputs to `<trial>/steps/<name>/{agent,verifier,artifacts}/`. (`trial/multi_step.py:103-173`, `:290-385`, src)

Verified behaviour:

- **Trial reward.** With the default `mean` strategy, a step scoring 1 and a step scoring 0 give `{"reward": 0.5}`. (`trial/trial.py:944-978`, src; run: `probes-oracle`, task `probe-multistep`)
- **`min_reward` gating.** `min_reward = 1.0` on a first step that scored 0.25 stopped the trial: the second step never ran. With `multi_step_reward_strategy = "final"` the trial reward is the last *executed* step's, here 0.25. (`trial/multi_step.py:200-247`, src; run: `multistep2-oracle`, task `ms-gate`)
- **A step whose verifier fails is dropped from the mean, not counted as 0.** One step scored 1.0, the other hit `VerifierTimeoutError`; the trial reports `rewards = {"reward": 1.0}`, no trial-level exception, and `reward_valid = false`. Anything that reads only the reward will see a perfect score. Check `reward_valid` and the per-step `exception_info`. (`trial/trial.py:951-978`, `models/trial/result.py:142-150`, src; run: `multistep2-oracle`, task `ms-timeout`)
- **A step does not inherit the task-level verifier timeout.** With `[verifier] timeout_sec = 5.0` at task level, a step whose test sleeps 12 s was *not* timed out; only the step that set `[steps.verifier] timeout_sec = 5.0` was. The cause: a step's verifier table always has its own default of 600 s, so the fallback in `trial/trial.py:989-999` never triggers. Set the verifier timeout in every step. The agent timeout does fall back. (`models/task/config.py:581`, `:815`, src; run: `multistep2-oracle`, task `ms-timeout`)
- **Tests of one step are not visible to the next step's agent** in shared mode (see [6.4](#64-what-the-agent-can-and-cannot-see)).
- **`/logs/artifacts` accumulates across steps**: the second step's collected artifacts also contained the first step's file. (run: `probes-oracle`, task `probe-multistep`)
- A step's test directory is merged over the root `tests/` when uploading, and a step may fall back to the root `tests/test.sh` (`verifier/verifier.py:135-165`). (src; not run)
- Per-step separate verifiers with per-step `artifacts` work, and are where the stale build context problem was first seen, because every step's context is called `tests`. (run: `multistep2-oracle`, task `ms-separate`; `ms-separate-debug`)

## 7. Scaffolding and static checks

### 7.1 `harbor init`

`harbor init [name] --task` creates a task and `harbor init [name] --dataset` a dataset manifest; `harbor task init` and `harbor dataset init` call the same functions (`cli/init.py:388-570`, `cli/tasks.py:68-157`, `cli/datasets.py:186-217`). (src; help: `harbor init`, `harbor task init`, `harbor dataset init`)

Without `--task` or `--dataset` it asks interactively, so scripts must pass one. The name must be `org/name`; a bare name needs `--org`.

Task options (help: `harbor init`): `--output-dir/-o`, `--org`, `--description`, `--author` (repeatable), `--verifier-mode shared|separate`, `--no-pytest`, `--no-solution`, `--include-canary-strings`, `--include-standard-metadata`, `--no-package`, `--steps N`. `harbor task init` additionally has `--metadata-template FILE` and uses `--tasks-dir/-p`.

What `harbor init --task cascadebench/hello-smoke -o DIR` wrote (run: `init_probe.sh`):

```
DIR/hello-smoke/.gitignore
DIR/hello-smoke/README.md                 "# cascadebench/hello-smoke"
DIR/hello-smoke/instruction.md            empty
DIR/hello-smoke/task.toml
DIR/hello-smoke/environment/Dockerfile    FROM ubuntu:24.04 / WORKDIR /app
DIR/hello-smoke/solution/solve.sh         a shebang and a comment
DIR/hello-smoke/tests/Dockerfile          python:3.12-slim, uv 0.9.7, pytest==8.4.1, pytest-json-ctrf==0.3.5, COPY . /tests/
DIR/hello-smoke/tests/test.sh             runs pytest, writes 1 or 0 to /logs/verifier/reward.txt
DIR/hello-smoke/tests/test_outputs.py     one empty test
```

and this `task.toml`, a dump of the model with its defaults:

```toml
schema_version = "1.4"
artifacts = []

[task]
name = "cascadebench/hello-smoke"
version = "1.0.0"
description = ""
authors = []
keywords = []

[metadata]

[verifier]
timeout_sec = 600.0
environment_mode = "separate"
collect = []

[verifier.env]

[agent]
timeout_sec = 600.0

[environment]
network_mode = "public"
build_timeout_sec = 600.0
os = "linux"
mcp_servers = []

[environment.env]

[solution.env]
```

Variants observed in the same run:

- `--no-pytest`: `tests/Dockerfile` is `FROM ubuntu:24.04` with `COPY . /tests/`, and `tests/test.sh` is a commented stub.
- `--verifier-mode shared`: no `tests/Dockerfile`. With pytest, `tests/test.sh` installs `curl` with apt and `uv` from the network at verification time, then runs `uvx --with pytest==8.4.1 ...`. That scaffold needs internet in the verifier phase.
- `--include-standard-metadata`: adds `author_name`, `author_email`, `difficulty`, `category`, `tags`, `expert_time_estimate_min`, `junior_time_estimate_min` under `[metadata]` (`cli/init.py:21-29`).
- `--include-canary-strings`: prepends a `harbor-canary GUID ...` comment to the task files.
- `--steps 2`: `steps/step-1` and `steps/step-2`, each with `instruction.md`, `solution/`, `tests/`; no root instruction.
- `--no-package`: no `[task]` table.

Things to know about the scaffold:

- It is a starting point, not a working task. As generated it fails lint with `[invalid-task-files] Instruction is empty`, and under `--select ALL` also with `unpinned-image` for both Dockerfiles and `root-agent`. (run: lint of `.scratch/h1/init/*`)
- Its `artifacts = []` means a separate verifier receives nothing but `/logs/artifacts` until artifacts are declared (see [6.3](#63-artifacts-how-agent-output-reaches-a-separate-verifier)).
- The package also contains `cli/template-task/task.toml` with 900-second timeouts, but `harbor init` does not use it; the file above is produced from the model (`cli/init.py:154-157`). (src; run)
- If the output directory's parent holds a `dataset.toml`, the new task is added to it automatically (`cli/init.py:276-295`). (src)

### 7.2 `harbor lint`

```bash
harbor lint TASK_DIR [TASK_DIR ...]
```

**It is purely static and free.** It parses `task.toml`, walks the task's files, and tokenises Dockerfiles and the test and solve scripts. It starts no container, calls no model, and reaches no network. The one external program it runs is `docker compose ... config` to normalise a task's compose files, with remote includes disabled; that needs the Docker CLI and Compose plugin but, as its own error message says, "no running daemon is needed" (`lint/runner.py:18-39`, `lint/task.py`, `lint/compose.py:94-155`). (src)

Exit status (`cli/lint.py:297-311`): **0** no findings, **1** findings, **2** usage or operational error. (run: every lint invocation in this study)

Options (help: `harbor lint`): `--select RULE|ALL` (replace the default set), `--extend-select RULE|ALL`, `--ignore RULE`, `--output-format text|json|github`, `--json`, `--dataset PATH`, `--dangerously-trust-dataset`.

**Rules.** Eighteen, defined in `lint/builtin.py` and named in `lint/models.py:8-26`. Two are off by default. The example messages are from deliberately broken tasks. (src; run: `.scratch/h1/lint/zoo.txt`)

| Rule | Default | Flags | Pointer |
| --- | --- | --- | --- |
| `invalid-task-config` | on | Malformed TOML; schema violations, reported as `agent.timeout_sec: Invalid configuration (float_parsing)`; a compose file Compose cannot load | `lint/builtin.py:61-78` |
| `unknown-config-field` | on | Keys not in the schema, with a suggestion: `Unknown field 'enviroment' ... Did you mean 'environment'?` | `lint/builtin.py:81-90`, `lint/task.py:49-118` |
| `invalid-task-files` | on | Missing `task.toml`, `environment/`, instruction or test script; empty instruction; paths escaping the task; broken `.harborignore` | `lint/builtin.py:93-122`, `lint/task.py:287-381` |
| `unused-harborignore` | on | A `.harborignore` outside `tests/` or `solution/` (where it has no effect) | `lint/builtin.py:125-136` |
| `root-agent` | **off** | `[agent].user` omitted or root, per step too | `lint/builtin.py:139-163` |
| `shared-verifier` | on | Any verification pass that runs in the agent's container | `lint/builtin.py:166-179` |
| `overlapping-artifacts` | on | Artifact entries whose host destinations collide | `lint/builtin.py:182-205` |
| `artifact-log-overlap` | on | With a separate verifier, an artifact overlapping `/logs/verifier` or `/logs/agent` | `lint/builtin.py:208-220` |
| `compose-privileged` | on | `privileged: true` on a service or lifecycle hook | `lint/builtin.py:223-228`, `lint/compose.py:286-298` |
| `compose-additional-capabilities` | on | `cap_add` | `lint/builtin.py:231-236` |
| `compose-writable-bind-mount` | on | A bind mount that is not read-only | `lint/builtin.py:239-244` |
| `compose-external-bind-mount` | on | A bind source outside the task directory | `lint/builtin.py:247-252` |
| `compose-symlink-bind-mount` | on | A bind source that leaves the task through a symlink (not triggered in this study) | `lint/builtin.py:255-260` |
| `unpinned-image` | **off** | `docker_image`, a Dockerfile `FROM`, or a compose `image` without `@sha256:<64 hex>`; `scratch` and `$VARIABLE` references are exempt | `lint/builtin.py:263-305`, `lint/compose.py:31-47` |
| `unpinned-python-dependency` | on | `pip install`, `python -m pip install`, `uv pip install`, `uv tool install`, `uvx --with` with a package not pinned by `==`, in Dockerfile `RUN` lines, the test script and the solve script | `lint/builtin.py:323-342`, `lint/task.py:435-485` |
| `verifier-runtime-install` | on | A *separate* verifier's test script installing `pytest` or `pytest-json-ctrf` at trial time | `lint/builtin.py:345-365` |
| `verifier-network-download` | on | A *separate* verifier's test script doing `git clone` of an external repository, saving a `curl` or `wget` download, or piping a download into a shell | `lint/builtin.py:368-389`, `lint/task.py:488-528` |
| `agent-image-test-leak` | on | `COPY` or `ADD` in the agent Dockerfile naming `tests/test.sh`, `tests/test_*.py` or `solution/solve.sh` | `lint/builtin.py:392-414` |

**Configuration** (`cli/lint.py:120-163`, `lint/models.py:48-83`, src; run: `batch5.sh` part 2):

```toml
# in task.toml
[metadata.harbor.lint]
ignore = ["shared-verifier"]        # also: select = [...], extend-select = [...]
```

- Three layers are applied in order: the nearest `dataset.toml` above the task, then the task's own `task.toml`, then the command line. A later layer's `select` replaces what came before, so `harbor lint --select ALL` re-enables a rule the task ignores. A dataset-level `select = ["ALL"]` followed by a task-level `ignore` does keep the rule off for that task.
- An unknown rule name in either file is a usage error (status 2).
- Only `dataset.toml` may list custom Python rule files (`rules = [...]`), and they run only with `--dangerously-trust-dataset`. In a `task.toml` the key is rejected: `only dataset.toml can load rules`.

**What lint does not catch.** Observed or read; worth knowing before relying on a clean report:

- An unset `[agent].timeout_sec` (unbounded agent phase).
- External images referenced by `COPY --from=<image>`: the scaffold's `COPY --from=ghcr.io/astral-sh/uv:0.9.7` is not reported even with `unpinned-image` on. (run: lint of `.scratch/h1/init/default`)
- Unpinned apt packages, and the contents of requirements files (`-r` is treated as "pinned elsewhere").
- Network installs in a *shared* verifier's test script: the two verifier rules look only at separate verifiers. (run: lint of `.scratch/h1/init/shared`)
- Whether the test script always writes a reward.
- Host environment templates.
- The stale build context hazard of [4.3](#43-stale-build-context).
- A `network_mode` the local machine cannot enforce.

### 7.3 `harbor check`

**Not run in this study: it calls a paid model.** Described from the source.

`harbor check PATH` judges a task (or every task in a directory) against a rubric, using an LLM agent (`cli/analyze.py:84-212`, `analyze/checker.py:40-328`). (src)

- Defaults: agent `claude-code`, model `claude-sonnet-4-6`, environment `docker`, 4 concurrent checks, 1 sample per task (`cli/analyze.py:100-127`; help: `harbor check`).
- Mechanism: for each task it assembles a temporary *wrapper task* whose environment is the prebuilt image `python:3.13-slim` (not pinned by digest) with the task under review uploaded to `/app/task`; whose instruction is the review prompt plus the rubric and an output schema; whose agent timeout is 1800 s; and whose own verifier checks that the agent wrote a well-formed `check-result.json`. All wrappers run as one ordinary Harbor job (`analyze/checker.py:144-272`, `analyze/check-task-template/task.toml`).
- Cost: one full agent run per task per sample, billed to whichever credentials the agent uses. The command prints `Agent cost: $...` from the agent's reported usage (`analyze/checker.py:318-319`, `cli/analyze.py:199-200`).
- Output: a table of pass / fail / not applicable per criterion and `<job>/check_report.json`. Reward 1 on a wrapper trial means only "a valid report was produced".
- Default rubric, 11 criteria (`cli/quality_checker/default-rubric.toml`): `behavior_in_task_description`, `behavior_in_tests`, `informative_test_structure`, `anti_cheating_measures`, `structured_data_schema`, `pinned_dependencies`, `typos`, `tests_or_solution_in_image`, `test_deps_in_image`, `hardcoded_solution`, `file_reference_mentioned`. A custom rubric (`-r`, TOML, YAML or JSON) and prompt (`-p`) can be supplied.
- The default rubric predates the separate verifier: its `test_deps_in_image` criterion says test dependencies belong in `test.sh`, not in the image, while `harbor lint` (`verifier-runtime-install`) says the opposite for separate verifiers. Expect the two tools to disagree on that point. (src)

`harbor analyze` (trial trajectories against a rubric) and `harbor task annotate` (generate README and description) work the same way and also call a model. `harbor task check` and `harbor task debug` only print a message pointing to the new commands (`cli/tasks.py:531-561`). (src; not run)

## 8. Datasets

"Dataset" means several things in 0.28.0: a directory of tasks (8.1), a `dataset.toml` package manifest (8.2 to 8.4), an entry in a `registry.json` file (8.5), and a package published to the online registry (8.6). The first three were exercised locally and work fully offline. The last was not touched.

### 8.1 A directory of tasks

`harbor run -p PATH` decides by inspection (`cli/jobs.py:1964-1988`, `models/job/config.py:180-199`, src):

- If `PATH` is itself a valid task directory, the job has that one task.
- Otherwise it is a *local dataset*: every **immediate** subdirectory that is a valid task, in sorted order. The directory's name becomes the dataset label in the results (`probes` in `probes • oracle`).

Verified details:

- **`dataset.toml` plays no part.** With three task directories and a manifest listing only one, the dry run still planned 3 trials. (run: `dataset_probe.sh`, then the follow-up dry runs)
- **Invalid task directories are skipped without a word.** A directory of five tasks, three of them broken (empty instruction and missing test script; invalid values; malformed TOML), planned 2 trials. A task with a typo can silently vanish from a run; compare the planned trial count with the number of task directories. (run: `harbor run -p .scratch/h1/tasks/lint-zoo -a nop --dry-run`)
- **Subdirectories are not searched recursively.** Pointing at a directory of directories of tasks gives `Dry run failed: No tasks selected.` (run)
- Filters: `-i/--include-task-name` and `-x/--exclude-task-name` take glob patterns matched against the task directory name; `-l/--n-tasks` keeps the first N after filtering. With directories `hello-smoke`, `hello-shared`, `no-package`: `-i "hello-*"` gave 2 trials, `-x "hello-*"` gave 1, `-l 2` gave 2. (`models/job/config.py:126-160`, src; run)
- `--dry-run` validates and reports the trial count without building or running anything. (run)

### 8.2 `dataset.toml`: the package manifest

A manifest for publishing a dataset to the Harbor registry and for pinning exactly which task contents it means. Model `DatasetManifest`, `models/dataset/manifest.py:161-291`. (src)

```toml
[dataset]
name = "cascadebench/smoke-set"       # org/name, required
version = "1.0.0"                      # optional, any non-empty string
description = "scratch dataset"
authors = []
keywords = []

[[tasks]]
name = "cascadebench/hello-smoke"     # the task's [task].name
digest = "sha256:ccae0fa2..."         # content digest, see 8.3

[[files]]                              # optional; the CLI only accepts metric.py
path = "metric.py"
digest = "sha256:52904120..."
```

(The digest shown for the task is the one recorded while an earlier revision of the smoke task was on disk; see 8.3 for the current value. The `metric.py` restriction is in `cli/add.py:193-206`.)

`[metadata]` is free-form; `[metadata.harbor.lint]` is read by `harbor lint`. A `schema_version` field exists with default `"1.0"` but is not written out by Harbor (`models/dataset/manifest.py:170`, `:219-247`). (src; run: generated files)

Commands, all run against local paths with no network (run: `dataset_probe.sh`):

| Command | Effect observed |
| --- | --- |
| `harbor init --dataset org/name -o DIR` | Writes `DIR/dataset.toml` and `DIR/README.md`, and **adds every task subdirectory that has a `[task]` table**. A task without one is skipped with a warning. `--with-metric` also writes a `metric.py` template and lists it under `[[files]]`. |
| `harbor dataset add PATH... --to DIR` | Adds or updates local tasks (`--scan` to take every task under a directory). A task without `[task]` is refused: `must contain a [task] section with a name`. |
| `harbor dataset remove PATH --from DIR` | Removes the task by its `[task].name`. |
| `harbor task update DIR --org ORG` | Adds a `[task]` table named `ORG/<directory name>`. **It rewrites the whole `task.toml` from the model**: comments are lost and every default is written out. |
| `harbor sync DIR` | Recomputes digests, see 8.4. |

A reference that is not a local path (`org/name[@ref]`) makes `add` and `remove` query the Harbor registry over the network (`cli/add.py:225-263`, `cli/remove.py:132-140`). (src; not run)

A manifest created empty serialises `tasks = []` *under* `[dataset]`, because the bare key follows the table header; it parses as `dataset.tasks` and is harmless, and the first added task turns it into proper `[[tasks]]` tables. (run: `init_probe.sh`, parsed with `tomllib`)

`harbor publish` uploads tasks and datasets to the registry. It was not run; this project's rules forbid publishing.

### 8.3 Task digests

One function computes the digest used by manifests and recorded for every trial: `Packager.compute_content_hash` (`publisher/packager.py:28-100`). (src)

**Files hashed**, in sorted order of their relative paths:

- `task.toml`, `instruction.md`, `README.md`, `trajectory.json`, when present;
- every file under `environment/`, `tests/`, `solution/` and `steps/`, except those excluded by a `.harborignore` (and the `.harborignore` files themselves);
- minus anything matching the task's own `.gitignore`, or, when the task has no `.gitignore`, a built-in list: `__pycache__/`, `*.pyc`, `.DS_Store`, `*.swp`, `*.swo`, `*~`.

**Algorithm:** for each file, the line `<relative posix path>` + NUL + `<sha256 hex of the file's bytes>` + newline is fed into an outer SHA-256; the digest is `sha256:<hex>`.

Verified by recomputing it independently and by perturbing a copy of the smoke task (run: `digest_probe.py`):

| Change | Digest changes |
| --- | --- |
| Independent re-implementation of the algorithm | matches Harbor's value |
| Extra files or directories in the task root (`NOTES.txt`, `scripts/`) | no |
| `tests/__pycache__/x.pyc` and `environment/.DS_Store`, covered by the task's `.gitignore` | no |
| Same junk, task has no `.gitignore` (built-in list applies) | no |
| Same junk, task's `.gitignore` does not list `__pycache__` | **yes**: a weak `.gitignore` lets junk into the digest |
| A file excluded by `tests/.harborignore` | no |
| `chmod` of `tests/test.sh` | no: modes and mtimes are not hashed |
| One extra newline in `instruction.md` | yes |
| An edit to `README.md` | yes |
| CRLF line endings in `tests/test.sh` | yes |

Where the digest appears:

- `<trial>/lock.json`, field `task.digest`, for every trial (`models/job/lock.py:606-640`). For the final smoke task: `sha256:a4773e580555ffe348fac9de9c60daa68a153136a3748360d8366d413d91b0d8` in every run of that revision. (run: `smoke-oracle-1` to `-4`, `smoke-nop-1`, `timing-*`)
- `dataset.toml`, per task. `harbor init --dataset` wrote `sha256:ccae0fa2...` for the revision of the smoke task that was on disk at the time, the same value as in that revision's trial locks. (run: `dataset_probe.sh`; locks of `oracle-1-cold` to `oracle-4`)

`result.json` also carries `task_checksum`. That is a different, older hash (a `dirhash` of the directory) that the source marks as about to be deprecated in favour of the lock's digest (`models/task/task.py:244-268`). Use the digest. (src)

The digest of a **dataset** is the SHA-256 of its sorted task digests joined by commas, followed, when there are files, by `;` and the sorted `path:digest` pairs (`models/dataset/manifest.py:249-266`). (src; computed in `dataset_probe.sh` step 7)

### 8.4 `harbor sync`

`harbor sync [PATH]` rewrites the digests in a `dataset.toml` (`cli/sync.py:23-127`). (src; run: `dataset_probe.sh`)

- For each `[[tasks]]` entry it looks for an immediate subdirectory whose `task.toml` has that `[task].name`, recomputes the digest and updates the entry. Entries with no matching local directory are reported as `skipped` and left alone.
- `[[files]]` digests are recomputed too; a listed file that is missing is an error.
- It prints a table of old and new digests. After a one-line edit to a task: `cascadebench/hello-shared | a762638ed92c | 8ab499bb6555 | local | yes` and `Updated 1 digest(s) in dataset.toml.`
- `--upgrade/-u` additionally asks the Harbor registry for the latest digest of tasks that are *not* local. That part needs the network and was not run.

### 8.5 A local `registry.json`

The older registry format still works from a local file and is the only offline way to give a set of local tasks a **name, a version, an explicit task list and its own metrics**. Schema: a JSON array of `DatasetSpec` (`models/registry.py:46-108`, `registry/client/json.py:15-84`). (src)

```json
[
  {
    "name": "smoke-set",
    "version": "1.0",
    "description": "local smoke set",
    "tasks": [
      {"name": "hello-smoke", "path": "tasks/smoke/hello-smoke"}
    ],
    "metrics": [{"type": "mean"}, {"type": "min"}]
  }
]
```

```bash
harbor dataset list --registry-path registry.json
harbor run -d smoke-set@1.0 --registry-path registry.json -a oracle -o jobs
```

With a two-task file this listed `smoke-set | 1.0 | 2` and ran 2 trials, reporting `Metric 1: Mean` and `Metric 2: Min`. (run: `registry-oracle`)

- Task paths without a `git_url` are local and are resolved relative to the directory `harbor` is started from (`models/registry.py:52-60`, `models/task/id.py:43-52`).
- Metric types: `sum`, `min`, `max`, `mean`, `uv-script` (`models/metric/type.py`). `uv-script` runs a Python file with `uv run`; a template is produced by `harbor init --dataset --with-metric`. (src; `uv-script` not run)
- The task `name` in the file is not what appears in results; identity still comes from each task's `task.toml` or directory name (see [2.2](#22-task)).
- **`--registry-path` must be given.** A bare dataset name without it is looked up in the default online registry (`registry/client/factory.py:10-45`, `constants.py:12-14`).

### 8.6 `harbor download` and `harbor dataset ...`

Not run: they fetch from the network. From the help text and source (`cli/download.py:197-379`):

- `harbor download NAME`: `org/name[@ref]` is looked up in the Harbor package registry and may be a task or a dataset; a bare `name[@version]` is a dataset in the legacy `registry.json` (default URL, or `--registry-url`, or `--registry-path`); `--repo` resolves a dataset from a git repository.
- Two layouts: *export* (the default), `<output-dir>/<dataset>/<task>/` under the current directory; *cache* (`--cache`), content-addressed under `~/.cache/harbor/tasks`.
- `harbor task download org/name[@ref]` and `harbor dataset download name[@version]` are the single-purpose forms.
- `harbor dataset list` lists the package registry, the legacy registry with `--legacy`, or a local file with `--registry-path` (the last form was run).
- `harbor dataset visibility`, `share`, `unshare`, `access` manage published packages.

`harbor cache clean` deletes `~/.cache/harbor` **and** every local Docker image whose name starts with `alexgshaw/`, `hb__` or `sb__` (`cli/cache.py`). It was not run. (src; help: `harbor cache clean`)

## 9. `harbor exec` and the compile library

**There is no `harbor compile` command in 0.28.0.**

```
$ harbor compile --help
No such command 'compile'.          (exit status 2)
```

(run: saved as `.scratch/h1/help/compile_attempt.txt`; the command list is in `cli/main.py:137-216`)

What exists is a library: the class `Compiler` (`compile/compiler.py:47-336`, configuration model `models/compile/config.py:107-172`). It is exported as `harbor.Compiler` for Python callers (`__init__.py:114`), and inside the package its only users are `harbor exec` (`cli/exec.py`, `exec/executor.py`). (src; found by searching the package for imports)

**`harbor exec`** is labelled experimental. It turns loose inputs into throw-away tasks, runs them as a job, and can run a second "reduce" job over the first job's artifacts (`exec/executor.py:47-99`; help: `harbor exec`). It is a tool for running an agent over files, not for authoring benchmark tasks. (src)

- Inputs: `-p` files, directories or globs to place in the environment; `-i` or `--instruction-path` for the instruction; `--image` (default `ubuntu:latest`, not pinned) and `--workdir` (default `/app`); `-f/--artifact` for outputs to collect; `--task-template DIR` to start from an existing task skeleton; `--scan` to fan one task out per matched path; `--tasks-dir` to keep the generated tasks.
- The compiler emits one task per combination of instruction, environment and verifier (`compile/compiler.py:53-73`).
- Without `--artifact`, artifacts are guessed from file paths mentioned in the instruction.
- The generated verifier only checks that the artifacts **exist**; `--reward-artifact` promotes a JSON file produced by the agent to `reward.json` instead (`compile/compiled-task-template/tests/`).

Observed with the free `nop` agent (run: `exec-nop`, 6.6 s):

```bash
harbor exec -p words.txt \
  -i "Count the lines of words.txt and write the number to /app/count.txt" \
  --image "ubuntu:24.04@sha256:168a88cc..." -a nop \
  --jobs-dir .scratch/h1/jobs --job-name exec-nop --tasks-dir .scratch/h1/exec_tasks
```

- `--print-config` showed the resolved configuration, including the inferred artifacts `["/app/words.txt", "/app/count.txt"]`, without running anything.
- The generated task `exec-nop-0001/` contains `task.toml` (prebuilt image, `workdir = "/app"`, the artifacts, no agent timeout, no `environment_mode`, hence a shared verifier), `instruction.md`, `environment/words.txt`, `tests/test.sh` and `tests/required-artifacts.txt`.
- The `nop` agent scored 0, as it should: `count.txt` was never written.

Its generated tasks are a compact illustration of a prebuilt-image task, but they inherit none of the reproducibility measures in [section 12](#12-rules-for-reproducible-deterministic-tasks).

## 10. The canonical smoke task

> **Revision note (2026-12-05).** This section documents version 1.0.0 of the task.
> The validation-gate work then moved it to 1.1.0 (non-root `agent` user, a canary
> line in every source file, and a lint marker on the verifier's deliberate early
> exit), which changed its Harbor digest from `a4773e58...` to `8125c8e1...`. The
> 1.1.0 files were re-checked afterwards (oracle 1.0, nop 0.0). The files in the
> repository and `docs/validation/README.md` are authoritative for the current
> revision; the measurements below belong to 1.0.0.

`tasks/smoke/hello-smoke/` is the smallest task that still exercises every stage of a trial: image build, agent phase, artifact hand-off, a separate verifier, and reward parsing.

### 10.1 What it contains

```
tasks/smoke/hello-smoke/
├── task.toml
├── instruction.md                 "Create /app/hello.txt ... exactly 'Hello, Harbor!\n', 15 bytes"
├── environment/Dockerfile         FROM ubuntu:24.04@sha256:168a88cc...  /  WORKDIR /app
├── solution/solve.sh              printf 'Hello, Harbor!\n' > /app/hello.txt
├── tests/test.sh                  cmp against the fixture; writes 1 or 0
├── tests/expected_hello.txt       the 15 expected bytes
├── README.md
└── .gitignore
```

The files in the repository are the source of truth. `task.toml` without its comments:

```toml
schema_version = "1.4"
artifacts = ["/app/hello.txt"]

[task]
name = "cascadebench/hello-smoke"
version = "1.0.0"
description = "Canonical smoke task: write one fixed line to /app/hello.txt."
keywords = ["smoke"]

[metadata]
category = "smoke"
difficulty = "easy"

[agent]
timeout_sec = 300.0

[verifier]
timeout_sec = 120.0
environment_mode = "separate"

[environment]
build_timeout_sec = 600.0
cpus = 1
memory_mb = 1024
network_mode = "public"
```

How it meets each requirement:

| Requirement | How | Evidence |
| --- | --- | --- |
| Tiny | One base image, nothing installed, nothing copied in; a one-line solution; a shell-only test. | the files |
| Deterministic | No clock, randomness, network or host environment is consulted. The image is addressed by digest. The only file in a build context is the Dockerfile, so the stale-context problem of [4.3](#43-stale-build-context) cannot touch it. | 10 of 10 oracle runs and 7 of 7 nop runs of this revision gave the expected reward, below |
| No internet in the agent or verifier phase | Neither script touches the network. Proven by running a byte-identical copy whose two containers have no network interface except loopback. | [10.4](#104-proof-that-no-network-is-needed) |
| Base image pinned by digest | `ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391`, the multi-architecture index digest, resolved on 2026-12-05 with `docker buildx imagetools inspect ubuntu:24.04`. | (run: `image_digests.sh`) |
| Oracle earns 1 | `solve.sh` writes the exact bytes. | [10.3](#103-runs) |
| Doing nothing earns 0 | No file means no artifact reaches the verifier; `test.sh` finds nothing at `/app/hello.txt` and writes 0. It writes a reward on every path except a missing fixture (see below). | [10.3](#103-runs) |
| Checks content, not existence | `cmp -s` against `tests/expected_hello.txt`, after rejecting symlinks and non-regular files. `test-stdout.txt` records both SHA-256 values and an `od -c` dump. | `verifier/test-stdout.txt` of `smoke-oracle-1` |

Design decisions that are not obvious:

- **Separate verifier, but no `tests/Dockerfile`.** The tests run in a second, fresh container of the same image, and Harbor uploads `tests/` into it at verification time. This keeps grading out of the agent's reach (see [6.2](#62-shared-versus-separate-verifier)) without putting any task file into a Docker build context.
- **`network_mode = "public"` is written out**, with a comment, because the tempting `"no-network"` would abort every job on this workstation (see [4.5](#45-network-and-internet-access)).
- **The agent runs as root**, Harbor's default. The opt-in lint rule `root-agent` is therefore the one rule the task does not satisfy. A non-root configuration was verified separately and needs two additions: `[agent] user = "agent"` and, in the Dockerfile, `RUN useradd --uid 10001 --create-home --shell /bin/bash agent && install -d -o agent -g agent /app`. (run: `probes-oracle`, tasks `probe-nonroot` and `probe-nonroot-unwritable`)
- **A broken verifier writes no reward.** If the fixture is missing, `test.sh` exits without writing a file, so Harbor reports `RewardFileNotFoundError` rather than quietly scoring 0.
- **CPU and memory limits are declared** (`cpus = 1`, `memory_mb = 1024`) so the task behaves the same under concurrency.

### 10.2 Lint

```bash
source scripts/env.sh
harbor lint tasks/smoke/hello-smoke                                  # no output, exit status 0
harbor lint --select ALL --ignore root-agent tasks/smoke/hello-smoke # no output, exit status 0
harbor lint --select ALL tasks/smoke/hello-smoke                     # exit status 1:
#   tasks/smoke/hello-smoke/task.toml [root-agent] agent.user: Agent user is omitted or root; configure a non-root user.
```

(run on the final revision)

What lint reported on the way and how it was resolved: nothing under the default rules at any point. Under `--select ALL` only `root-agent`, left as a documented decision (10.1). The image was digest-pinned from the first draft, so `unpinned-image` never fired.

### 10.3 Runs

Every command was run from the repository root after `source scripts/env.sh`. Wall-clock time is the difference of `date +%s%N` taken immediately before and after the `harbor run` process (script `.scratch/h1/run_job.sh`).

```bash
harbor run -p tasks/smoke/hello-smoke -a oracle -o .scratch/h1/jobs --job-name smoke-oracle-1
harbor run -p tasks/smoke/hello-smoke -a nop    -o .scratch/h1/jobs --job-name smoke-nop-1
harbor run -p tasks/smoke/hello-smoke -a oracle -o .scratch/h1/jobs --job-name smoke-oracle-2
harbor run -p tasks/smoke/hello-smoke -a oracle -o .scratch/h1/jobs --job-name smoke-oracle-3
harbor run -p tasks/smoke/hello-smoke -a oracle -o .scratch/h1/jobs --job-name smoke-oracle-4
```

**Final revision** (task digest `sha256:a4773e580555ffe348fac9de9c60daa68a153136a3748360d8366d413d91b0d8` in every `lock.json`):

| Job | Agent | Reward | Exception | Wall-clock | Trial total | Environment start | Agent | Verifier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `smoke-oracle-1` | oracle | **1.0** | none | 12.96 s | 12.08 s | 1.89 s | 0.26 s | 6.02 s |
| `smoke-nop-1` | nop | **0.0** | none | 12.46 s | 11.55 s | 1.75 s | 0.00 s | 5.83 s |
| `smoke-oracle-2` | oracle | **1.0** | none | 13.15 s | 12.24 s | 1.83 s | 0.25 s | 6.18 s |
| `smoke-oracle-3` | oracle | **1.0** | none | 13.12 s | 12.15 s | 1.83 s | 0.26 s | 6.20 s |
| `smoke-oracle-4` | oracle | **1.0** | none | 13.23 s | 12.24 s | 1.84 s | 0.27 s | 6.21 s |

The four oracle runs are identical in outcome: reward 1.0, `reward_valid` true, no exception, same task digest, and the same `test-stdout.txt`. The last four columns come from the timestamps in each trial's `result.json`.

What Harbor printed for `smoke-oracle-1`, verbatim (captured without a terminal, in `.scratch/h1/runs/smoke-oracle-1.log`):

```
fatal: bad revision 'HEAD'
  1/1 Mean: 1.000 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 0:00:12 0:00:00
adhoc • oracle
┏━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━┓
┃ Trials ┃ Exceptions ┃  Mean ┃
┡━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━┩
│      1 │          0 │ 1.000 │
└────────┴────────────┴───────┘

┏━━━━━━━━┳━━━━━━━┓
┃ Reward ┃ Count ┃
┡━━━━━━━━╇━━━━━━━┩
│ 1.0    │     1 │
└────────┴───────┘

Job Info
Total runtime: 12s
Results written to .scratch/h1/jobs/smoke-oracle-1/result.json
Inspect results by running `harbor view .scratch/h1/jobs`
Share results by running `harbor upload .scratch/h1/jobs/smoke-oracle-1`
```

The output for `smoke-nop-1` has the same shape with `adhoc • nop`, a mean of `0.000`, reward `0.0` with count 1, and `Total runtime: 11s`. Both commands exited with status 0: the exit status of `harbor run` says the job ran, not that the task was solved. The first line is explained in [10.5](#105-where-the-result-files-landed). The last line is only a hint: `harbor upload` sends the job directory to the Harbor platform (help: "Upload job results to the Harbor platform.") and was not run.

`verifier/test-stdout.txt`, oracle:

```
expected sha256: 69917a02615acf66097dca4a0dd3f371cc78a6ff30c3598558d9efa5368bf594
actual   sha256: 69917a02615acf66097dca4a0dd3f371cc78a6ff30c3598558d9efa5368bf594
actual bytes (first 64):
0000000   H   e   l   l   o   ,       H   a   r   b   o   r   !  \n
0000015
PASS: /app/hello.txt matches the expected content exactly
reward: 1
```

and nop:

```
expected sha256: 69917a02615acf66097dca4a0dd3f371cc78a6ff30c3598558d9efa5368bf594
FAIL: /app/hello.txt does not exist or is not a regular file
reward: 0
```

**Where the time goes.** Almost all of it is Docker Compose starting and stopping two containers. Starting the agent container takes about 1.8 s (the `Environment start` column). The agent phase is a quarter of a second. Between the end of the agent phase and the start of verification lie about 3.9 s, in which Harbor collects artifacts and stops the agent container. The 6 s verifier phase is the start of the second container, the test (which is instantaneous), and stopping that container. So each container costs roughly 2 s to start and 3.5 s to stop. (inferred from the timestamps in `result.json`; the stop was not timed on its own) The same task with a shared verifier, one container, takes 6.9 to 7.1 s. (run: `shared-oracle-1`, `shared-oracle-2`, `shared-nop`)

**First run including image pull and build.** The only genuinely cold measurement is the first run ever made on this machine, of the *first* revision of the task, which had its own `tests/Dockerfile` and so built two images:

| Revision | Job | What was cold | Wall-clock | Environment start |
| --- | --- | --- | --- | --- |
| first (digest `sha256:ccae0fa2...`) | `oracle-1-cold` | base image not present; two images built | **17.80 s** | 6.05 s |
| first | `nop-1`, `oracle-2`, `oracle-3`, `oracle-4` | cached | 13.77, 13.77, 13.98, 13.98 s | 2.2 to 2.3 s |

So pulling `ubuntu:24.04` (listed by `docker images` as 119MB) and building cost about 4 s once. A cold run of the *final* revision was not measured: it would need the shared Docker build cache to be purged, which the hygiene rules for this machine forbid. It builds one image instead of two, so it should not exceed the figure above. (inferred)

**Timing is not perfectly stable.** An intermediate revision was run twelve times. All twelve outcomes were correct (7 oracle runs at 1.0, 5 nop runs at 0.0), but the wall-clock time was not uniform. Seven runs took 12.87 to 13.76 s. Three took about 20 s: `final-nop-1` 20.63 s, `final-nop-2` 20.07 s, `final-nop-4` 20.04 s. Two were mildly slow: `final-oracle-5` 14.57 s and `final-oracle-7` 15.85 s. In the three slowest the extra time sits in the starting and stopping of containers, not in the task: an environment start of 5.6 to 5.9 s instead of 1.8 s followed by a hand-off of 5.6 to 6.0 s instead of 3.9 s (`final-nop-2`, `final-nop-4`), or a verifier phase of 13.7 s instead of 6.2 s (`final-nop-1`). Other work was sharing the Docker daemon at the time, starting containers in batches (sixteen foreign containers, all a few seconds old, were seen at one `docker ps` check; that listing was not saved). (run: `final-oracle-1` to `-7`, `final-nop-1` to `-5`; per-phase figures recomputed by `final_verify.py`)

To see whether the agent or the neighbours were responsible, the final revision was then run twelve more times, nop and oracle alternating, with `docker events` recording every container start on the daemon. No foreign container started during that window, and nothing was slow:

| Runs | Wall-clock | Environment start | Verifier phase |
| --- | --- | --- | --- |
| `timing-nop-1` to `-6` (reward 0.0 each) | 12.66 to 13.30 s | 1.81 to 2.48 s | 5.94 to 6.04 s |
| `timing-oracle-1` to `-6` (reward 1.0 each) | 13.03 to 13.43 s | 1.81 to 1.95 s | 6.10 to 6.31 s |

So the two agents take the same time. Every slow run falls in the earlier period, when other work was starting containers on the same daemon, and none occurred in the quiet window. That is consistent with contention but does not prove it: the two periods also differ in task revision, and container starts were not recorded during the earlier one. (run: `timing_probe.sh`, output in `timing_probe.txt`; cause inferred)

Across all revisions and repetitions: **21 oracle runs, all reward 1.0; 13 nop runs, all reward 0.0; no exception in any.**

### 10.4 Proof that no network is needed

A copy of the task that differs only by one added file, `environment/docker-compose.yaml` with `services.main.network_mode: none` (`diff -r` shows nothing else), was run with both agents. Because the verifier container is also built from `environment/`, the overlay applies to both containers.

| Job | Agent | Reward |
| --- | --- | --- |
| `hermetic2-oracle` | oracle | 1.0 |
| `hermetic2-nop` | nop | 0.0 |

A variant of that copy whose scripts also record what each container sees reported, for the agent container and for the verifier container alike:

```
interfaces: lo ;dns: FAILED;
```

(run: `hermetic2-probe`, script `make_hermetic2.py`)

The image build is the one step that can need the network, and only until the base image is cached: a cached build with a digest-pinned `FROM` resolves the image locally (`load metadata ... DONE 0.0s`), whereas a tag-only `FROM ubuntu:24.04` spends 0.2 to 0.4 s on a registry round trip in every build. (run: `build_metadata_probe.sh`, `build_metadata_probe2.sh`)

### 10.5 Where the result files landed

`-o .scratch/h1/jobs --job-name smoke-oracle-1` produced (run: `find .scratch/h1/jobs/smoke-oracle-1 -type f`):

```
.scratch/h1/jobs/smoke-oracle-1/
├── config.json                       the job configuration as resolved
├── lock.json                         resolved inputs of the job, including each trial's task digest
├── result.json                       job statistics and metrics
├── job.log
└── hello-smoke__ddUbsFB/             one directory per trial: <task directory name>__<7 characters>
    ├── config.json                   the trial configuration
    ├── lock.json                     task.digest, agent, environment and verifier settings
    ├── result.json                   rewards, reward_valid, exception_info, phase timestamps
    ├── trial.log
    ├── agent/oracle.txt              stdout and stderr of solve.sh (empty here)
    ├── artifacts/manifest.json       what was collected, with a status per entry
    ├── artifacts/app/hello.txt       the collected artifact (15 bytes)
    └── verifier/
        ├── reward.txt                "1"
        └── test-stdout.txt
```

A nop trial has no `agent/oracle.txt`, an empty `artifacts/app/`, and `"status": "failed"` for `/app/hello.txt` in the manifest. Its `trial.log` and the job's `job.log` also contain a Python traceback ending in `Could not find the file /app/hello.txt in container ...`, under the line `Failed to download artifact '/app/hello.txt' from service 'main' (best-effort)`. That traceback is the expected record of a missing artifact, not a failed trial: `exception_info` is null and the reward is 0. (run: `smoke-nop-1`)

The reward lives in the trial's `result.json` under `verifier_result.rewards.reward`; the job's `result.json` has it under `stats.evals.<agent>__<dataset>.metrics` (`oracle__adhoc` for a single task given by path).

The message `fatal: bad revision 'HEAD'` at the top of each run's output is harmless. It comes from a dependency (`scantree`, imported for the legacy `task_checksum`) running `git describe` inside this repository, which had no commit yet. (run: `GIT_TRACE=1 python -c "import scantree"`)

## 11. What was not verified

Stated so nobody mistakes these for tested facts.

- **`harbor check`, `harbor analyze`, `harbor task annotate`**: never run (they call a paid model). Described from source only.
- **`harbor publish`, `harbor upload`, registry downloads, `harbor sync --upgrade`, git-repository datasets (`--repo`)**: never run (network and accounts). Described from source and help text.
- **Enforced network policies** (`no-network`, `allowlist`, phase overrides, automatic inference-host allowlisting): cannot run on this host. The description of what the Docker sidecar permits (ICMP and local DNS under `no-network`) is from reading its script, not from observation.
- **What agents other than `oracle` see.** That `solution/` is not uploaded for them is read from the code; no other agent was run.
- **Windows containers, TPUs, MCP servers, `skills_dir`, `trajectory.json`, `--ek auto_mounting=true`, `--mounts`, run-level resource overrides, custom verifier classes, `uv-script` metrics**: read in source, not run.
- **Artifact forms** with a directory source, `exclude` or `destination`; **`[verifier.environment].docker_image`**; step-level tests falling back to the root `tests/`: read in source, not run.
- **A truly cold run of the final smoke revision**, for the reason given in 10.3.
- **The cause of the 20-second outliers** in 10.3. They are consistent with contention on the Docker daemon; that was not proven.
- **The BuildKit mechanism** behind 4.3. The behaviour is demonstrated; the explanation rests on an upstream issue thread.
- **Environment providers other than local Docker.**

## 12. Rules for reproducible, deterministic tasks

Each rule is derived from something above; the reference in brackets is where the evidence is.

**Images and packages**

1. **Pin every image by digest**: Dockerfile `FROM`, `docker_image`, and compose `image`. A tag can be re-pushed, and a tag-only `FROM` contacts the registry on every build. Turn on the lint rule: `harbor lint --extend-select unpinned-image`. Check `COPY --from=<image>` by hand; lint does not. [4.2, 7.2, 10.4]
2. **Install nothing at trial time.** No `apt-get`, `pip`, `curl` or `git clone` in `solve.sh` or `test.sh`. Everything a phase needs is in the image. [7.2: `verifier-runtime-install`, `verifier-network-download`]
3. **Pin what the image installs.** Python packages with `==` (lint enforces it); record that unpinned apt packages drift with the archive. For anything beyond a trivial image, build once and reference the result by digest, so a rebuild months later cannot differ. A locally built image can be referenced by digest here without a registry. [4.2, 7.2]
4. **Remember that Harbor rebuilds the image for every trial** and deletes it afterwards. Reproducibility of a Dockerfile-based task therefore rests on BuildKit's cache and on the determinism of every `RUN` line. [4.1]

**Build contexts**

5. **Keep per-task files out of Docker build contexts, or defend them.** Prefer a separate verifier without `tests/Dockerfile`, and data that is uploaded rather than copied. Where a file must be copied, give files content-derived mtimes after every checkout or generation, or pin their SHA-256 in the Dockerfile. A generator that writes many same-named, same-sized files in quick succession will otherwise get wrong images with no error. [4.3]

**Verification**

6. **Use a separate verifier**, declare every output the tests need under `artifacts`, and make the tests treat an absent artifact as failure. Do not rely on file ownership or special mode bits surviving the hand-off. [6.2, 6.3]
7. **Always write a reward, and exactly one kind.** One fixed set of keys for the whole benchmark; finite numbers only; never rely on the script's exit status. Write 0 for a wrong answer; write nothing only when the verifier itself is broken. [6.5]
8. **Read `reward_valid` and `exception_info`, not just the number**, especially for multi-step tasks, where a crashed step verifier is dropped from the mean. [6.8]

**Timeouts**

9. **Set `[agent].timeout_sec` explicitly.** There is no default. [2.3]
10. **Set `[verifier].timeout_sec` and `build_timeout_sec` deliberately, and repeat the verifier timeout in every step** of a multi-step task. [6.6, 6.8]
11. **Leave headroom.** Timeouts are wall-clock, and identical 13-second runs here varied by almost 8 s (12.87 to 20.63 s) while the Docker daemon was busy. An agent timeout is graded, so a tight one changes scores rather than raising errors. Run-level multipliers scale every timeout; treat them as part of the experimental record. [2.3, 10.3]

**Environment**

12. **Do not depend on the network at run time, and do not declare a policy this host cannot enforce.** `network_mode = "no-network"` or `"allowlist"`, a phase-level `network_mode`, or legacy `allow_internet = false` aborts the whole job on this workstation. Verify network independence with a `network_mode: none` compose overlay instead. [4.5, 10.4]
13. **Do not read the host environment.** No `${VAR}` templates in `[environment.env]`, `[verifier.env]`, `[solution.env]`, and no `${...}` interpolation in a task's compose file. Otherwise results depend on the launching shell and unattended runs stop at a prompt. [4.2, 4.6]
14. **Declare `cpus` and `memory_mb`.** They are enforced as hard limits; without them a task's behaviour depends on what else is running. `storage_mb` is not enforced locally. Tests must not depend on CPU count or speed. [4.4]
15. **Give the image what Harbor needs: `bash`, and standard coreutils and findutils.** Write scripts with LF line endings and a shebang. Harbor only repairs CRLF when it runs on Windows itself (`environments/docker/docker_unix.py:181-195`); here it runs on Linux. [4.1]
16. **Wait for services with healthchecks, not sleeps.** Compose `healthcheck` plus `depends_on: service_healthy` for sidecars, `[environment.healthcheck]` for `main`. [4.7, 4.9]

**Task hygiene**

17. **Lint every task, with every rule**, as a gate: `harbor lint --select ALL`, with deliberate, written-down `ignore` entries. It is the only thing that reports misspelt keys. [2.9, 7.2]
18. **Check that the run contains the tasks you think it does.** Compare the trial count from `--dry-run` with the number of task directories; a broken task in a directory is skipped silently. [8.1]
19. **Give every task a unique name**, keep a `.gitignore` in the task that excludes `__pycache__` and editor files, and record the task digest from `lock.json` with every result. [2.2, 8.3]
20. **Make the task's own logic deterministic**: no dependence on the current time, time zone, locale, random seeds, directory listing order, or host name. Harbor adds none of these, but it cannot remove them either. (inferred; general practice)

**What in Harbor can make a task flaky or silently wrong**

| Cause | Effect | Section |
| --- | --- | --- |
| Shared verifier with processes or files left by the agent | Recorded reward differs from the test's verdict | 6.2 |
| Same-named, same-sized, same-mtime files in two build contexts | Another task's file inside the image; wrong grade, no error | 4.3 |
| Tag-only base image | Registry needed for every build; content can change | 10.4 |
| Installs or downloads at trial time | Network dependence and version drift | 7.2 |
| No agent timeout | Unbounded trial | 2.3 |
| Tight timeouts under load | Occasional timeouts that change scores | 10.3 |
| Test script that can exit without a reward | Exception instead of 0; trial leaves the mean | 6.5 |
| Different reward keys in different tasks | Per-key means diluted by zeros | 6.5 |
| Host environment templates | Prompt or abort; values vary by shell | 4.6 |
| A network policy the host cannot enforce | The whole job aborts | 4.5 |
| Misspelt task.toml key | Setting silently not applied | 2.9 |
| Invalid task in a dataset directory | Task silently missing from the run | 8.1 |
| Artifact path missing | Recorded as `failed` in the manifest only | 6.3 |
| Image without bash | Trial fails late, with exit code 127 | 4.1 |
| Step without its own verifier timeout | 600 s applies, not the task's value | 6.8 |
| Step verifier error | Step dropped from the mean | 6.8 |
| Two tasks with the same name | Merged as attempts of one task | 2.2 |
| `harbor task update` on a hand-written file | Comments lost, all defaults written, digest changes | 8.2 |

## Appendix A: index of experiments

All under `.scratch/h1/` (gitignored). Scripts regenerate the scratch tasks; job directories hold the raw results.

| Job or script | Shows |
| --- | --- |
| `jobs/smoke-oracle-1..4`, `jobs/smoke-nop-1` | The recorded runs of the final smoke task |
| `jobs/oracle-1-cold`, `jobs/nop-1`, `jobs/oracle-2..4` | First revision, including the only cold run |
| `jobs/final-oracle-1..7`, `jobs/final-nop-1..5` | Intermediate revision; timing variance under load |
| `jobs/timing-nop-1..6`, `jobs/timing-oracle-1..6`; `timing_probe.sh`, `timing_report.py` | Final revision, twelve runs in a quiet window with container events recorded |
| `jobs/hermetic2-oracle`, `-nop`, `-probe`; `make_hermetic2.py` | The smoke task with no network in either container |
| `jobs/shared-oracle-1`, `-2`, `jobs/shared-nop` | Shared-verifier copy; timings |
| `jobs/sepfresh-oracle`, `-nop` | Separate verifier without `tests/Dockerfile` |
| `jobs/probes-oracle`; `make_probe_tasks.py` | Twelve probe tasks: what each phase sees, env vars, limits, healthcheck, timeouts, non-root, prebuilt image, compose overlay, sidecar, multi-step |
| `jobs/rewards-oracle`; `show_rewards.py` | Twenty-one reward-file cases |
| `jobs/multistep2-oracle`, `jobs/ms-separate-debug`; `make_batch3.py` | Multi-step timeout inheritance, `min_reward`, per-step separate verifiers |
| `jobs/tamper-oracle`; `make_batch4.py` | Agent-phase leftovers against shared and separate verifiers |
| `jobs/collide-same`, `-same-2`, `-content`; `make_collide.py`, `run_collide.sh` | Stale build context through Harbor, and the mtime mitigation |
| `buildkit_probe.sh`, `buildkit_probe2.sh`, `buildkit_probe3.sh` and their `.txt` outputs | Stale build context with plain Docker; conditions; mtime granularity |
| `jobs/guard-bad` | Digest guard in a Dockerfile failing the build |
| `build_metadata_probe.sh`, `build_metadata_probe2.sh` | Registry round trip with and without a digest pin |
| `egress_probe.sh`, `jobs/no-network-oracle`, `jobs/mixed-oracle` | Network policy unsupported on this host, and the job-wide abort |
| `jobs/nobash-oracle` | Image without bash |
| `jobs/gpu-oracle` | `gpus = 1` |
| `jobs/prebuilt-local`; `batch5.sh` | Local image by digest, `[verifier].user`, lint configuration layers, instruction handling |
| `init_probe.sh`, `init/` | What `harbor init` writes in each mode |
| `lint_probes.sh`, `lint/`, `make_batch2.py` (lint zoo) | Lint messages for each rule |
| `schema_probe.py`, `schema_probe.txt`, `task_schema.json` | task.toml parsing, defaults, deprecated keys |
| `digest_probe.py`, `digest_probe.txt` | Task digest algorithm and sensitivity |
| `dataset_probe.sh`, `dataset_probe.txt`, `dataset/` | `dataset.toml` commands |
| `registry/registry.json`, `jobs/registry-oracle` | Local `registry.json` dataset |
| `jobs/exec-nop`, `exec_tasks/` | `harbor exec` and the task it generated |
| `help/` | `--help` output of every command consulted |
| `runs/summary.txt`, `runs/*.log` | Exit status and wall-clock time of every job |
| `final_verify.py` | Recomputes the smoke task digest and reprints reward, exception, digest and per-phase times for all 34 smoke-task runs, from the result files |

## Appendix B: what this study left on the machine

- **Containers, networks, volumes:** none. Checked with `docker ps -a`, `docker network ls` and a before/after comparison of `docker volume ls`.
- **Per-trial images:** none; Harbor removed them (`--delete` is the default), and the `h1probe-*` images built for the BuildKit experiments were removed by the scripts that made them.
- **Pulled images left in place on purpose:** `ubuntu@sha256:168a88cc...` (the smoke task's pinned base) and `alpine@sha256:5b10f432...` (the image Harbor itself uses for its kernel probe). Removing them would only force a new download.
- **BuildKit cache:** layers for the builds above, in the shared cache.
- **Files:** everything is under `docs/harbor/tasks.md`, `tasks/smoke/hello-smoke/` and `.scratch/h1/`.
