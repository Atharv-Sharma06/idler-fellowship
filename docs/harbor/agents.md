# Harbor 0.28.0: agents, credentials, telemetry, cost accounting, local models

Ground truth established on 2026-12-05 against the installed package
(`harbor` 0.28.0, `litellm` 1.112.2, CPython 3.13.18). Older knowledge of Harbor
should be treated as wrong unless it is restated here.

## 0. How to read this document

**Path convention.** `path:line` pointers are relative to
`.venv/lib/python3.13/site-packages/harbor/` unless they start with `litellm/`
(same `site-packages`). Five names are abbreviated throughout:

| Written as | Means |
|---|---|
| `claude_code.py` | `agents/installed/claude_code.py` |
| `installed/base.py` | `agents/installed/base.py` |
| `terminus_2.py` | `agents/terminus_2/terminus_2.py` |
| `tmux_session.py` | `agents/terminus_2/tmux_session.py` |
| `agent_auth_resolution.py` (no directory) | `agents/agent_auth_resolution.py`; the CLI file of the same name is always written `cli/agent_auth_resolution.py` |

`job.py`, `telemetry.py` and `constants.py` are files at the package root. Every
pointer in this document (218) was resolved mechanically against the installed
files (file exists, line range in bounds), and the first and last line of each
target was read against the claim it supports
**[R]** `python .scratch/h3/pointer_check.py`. Line numbers are valid for 0.28.0
only.

**Evidence tags.**

| Tag | Meaning |
|---|---|
| **[C]** | Read in the installed source; pointer given. |
| **[R]** | Demonstrated by running something here; the command or script is named. Scripts live in `.scratch/h3/` (gitignored); section 13 lists them. |
| **[D]** | Official online documentation, fetched 2026-12-05; URL given. Used only for behaviour of Claude Code / Ollama that Harbor's code cannot show. |
| **[I]** | Inference from the above. Not demonstrated. |
| **[U]** | Could not be verified under the project rules (no paid model call, no agent other than `oracle`/`nop`). |

**What was and was not run.** Two real trials were run, both with the `oracle`
agent on a throwaway task. No trial was run with `claude-code`, `terminus-2` or
any model. Everything about those agents comes from (a) the source, (b) calling
their Python methods in-process against recording stubs with fake credentials
(no container, no network, no model), and (c) the vendor documentation. What
Claude Code actually does inside a container is therefore **[U]** throughout and
is collected in section 12. Dry runs and `--print-config` invocations of
`harbor run` were made with the `nop` or `oracle` agent only.

Help-only invocations (`--help`) of `harbor auth`, `harbor upload`,
`harbor publish` and `harbor hub` were executed to capture their option lists;
no auth, upload, publish or hub operation was executed.

---

## 1. Findings that change how experiments must be run

Numbers in parentheses are section references.

1. **Telemetry is on unless `HARBOR_TELEMETRY` is one of `0 false no off disabled`.**
   Unset, empty, `n`, `none` all leave it on. It reports agent names, model
   names, token totals, cost and mean reward to PostHog. It is off in this
   project (`scripts/env.sh`) and no telemetry identity file exists for this
   user account. (8.1)
2. **Passing any `--model` makes Harbor import LiteLLM, which by default downloads
   its price table from GitHub at import time.** This is unrelated to
   `HARBOR_TELEMETRY`. `LITELLM_LOCAL_MODEL_COST_MAP=True` stops it and pins the
   table to the copy bundled with the locked LiteLLM version. (8.3)
3. **`claude-code` reads credentials and tuning knobs from the ambient host
   environment and records none of that in `config.json`:**
   `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`,
   `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_FORCE_OAUTH`, `CLAUDE_CODE_EFFORT_LEVEL`,
   `CLAUDE_CODE_MAX_TURNS`, `MAX_THINKING_TOKENS`,
   `CLAUDE_CODE_MAX_OUTPUT_TOKENS`, `CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING`.
   Run Harbor from a clean environment. (4.3, 4.7, 11)
4. **`--api-key-name VAR` is the fail-closed way to select a key.** If `VAR` is
   not set, preflight aborts; no fallback to a developer key happens. It also
   makes Harbor's end-of-trial scrubber aware of the key for every agent type.
   (4.7, 7.3, 11)
5. **A developer's `CLAUDE_CODE_OAUTH_TOKEN` in the environment is forwarded into
   every `claude-code` container and is not scrubbed.** If no API key is selected
   the run would authenticate with that subscription. (4.7, 7.3)
6. **Routing to a non-Anthropic / local endpoint falls back to the developer's
   Anthropic or OpenAI key as the bearer token** sent to that endpoint, unless a
   key is selected explicitly. For `terminus-2`, an ambient `OPENAI_BASE_URL`
   also redirects requests for *any* model, Anthropic ones included. (5.4)
7. **No Claude Code version is pinned by default**: unless the image already
   contains it, every trial installs `latest` from `downloads.claude.ai` during
   agent setup. Pin with `--ak version=X.Y.Z` or bake it into the image. (4.1)
8. **Defaults for `claude-code`: no turn cap, no budget cap, `bypassPermissions`,
   web tools available when the task network is public, effort and thinking left
   to Claude Code's own defaults.** (4.3 to 4.8)
9. **`cost_usd` for `claude-code` is Claude Code's own client-side estimate when
   the CLI wrote a final result, and a LiteLLM-table estimate when it did not**
   (presumably on timeout). `agent_result.metadata.cost_source` says which.
   `n_input_tokens` *includes* cache reads and cache writes; `n_cache_tokens` is
   cache reads only; cache writes are only in `agent/trajectory.json`. (4.9)
10. **Output-token counts taken from per-message usage may be placeholders**
    according to the vendor documentation; cross-check against the final
    `result` line of `agent/claude-code.txt` on the first authorised run. (4.9, 12)
11. **Trial retries are off by default; when enabled the "backoff" is a constant
    1 second** unless `retry.wait_multiplier` is raised in a config file.
    `--retry-exclude` *replaces* the default exclusion list. (10.3)
12. **Rate limiting can surface as `AgentTimeoutError`** (inferred, not observed),
    which is not retried and is scored as a valid result. (10.4)
13. **`harbor run` silently loads `./.env.local`; `--env-file` overrides the
    shell; `harbor job resume` has no `--env-file`.** (6.5)
14. **Agent `kwargs` are never redacted** anywhere. Never put a secret in `--ak`. (7.2)
15. **Nothing is uploaded or published without an explicit flag or command, and
    all of those need a Harbor login, which this machine does not have.** (9)
16. **`terminus-2` runs the model client on the host**, uses no native tool
    calling, sends no temperature, and assumes a 1,000,000-token context for
    models LiteLLM does not know. (5)

---

## 2. Built-in agents (a)

The registry is `AgentFactory._AGENT_MAP` **[C]** `agents/factory.py:62-117`; names
come from the `AgentName` enum **[C]** `models/agent/name.py:4-54`.
`harbor agent list --json` prints the 48 registered names **[R]**
(`.scratch/h3/agent_introspect.txt`).

`harbor agent` has exactly three subcommands **[R]** `harbor agent --help`:
`list` (names; `--hub` queries Harbor Hub instead), `schema <name>` (the kwargs
an agent accepts; `--json` for JSON Schema), `auth <name>` (which environment
variables an agent reads for keys and base URLs; static, prints no values).
**[C]** `cli/agents.py:48-255`.

**Not runnable although offered.** `terminus` and `terminus-1` are in the enum and
therefore appear in the `--agent` choices of `harbor run --help`, but they are not
in the factory map; `AgentFactory.get_agent_class` raises
`ValueError: Unknown agent type` for both. **[R]** `.scratch/h3/agents_table.py`.

**Other ways to name an agent.** `-a module.path:ClassName` loads a custom class;
`-a acp:<agent>[@version]` runs an Agent Client Protocol agent from a registry.
**[C]** `agents/factory.py:138-165`, `cli/jobs.py:606-621`. If no agent is given the
default is `oracle` **[C]** `models/trial/config.py:188-192`, **[R]**
`harbor run --print-config -p <task>`.

Two kinds of agent matter for credentials:

- **host-side** (a plain `BaseAgent`): the model client runs inside the Harbor
  process on the host. `terminus-2`, `computer-1`, `dspy-rlm`, and the utility
  agents `oracle` and `nop`. For `terminus-2` it was verified that the API key
  does not enter the container (5.1); the other two were not examined.
- **in-container** (`BaseInstalledAgent`): Harbor installs a CLI in the task
  container and passes the key into the container as an environment variable.
  Everything else.

One line each. "Default provider" is the provider assumed for a model string
without a `provider/` prefix; "no key resolution" means the class declares no
model-connection spec, so `--api-key-name`, `--base-url` and `--api-format` are
rejected for it **[C]** `agents/base.py:178-184`. The descriptions are the class
docstrings or installer strings found by introspection **[R]**
`.scratch/h3/agents_table.py`; only `oracle`, `nop`, `claude-code` and
`terminus-2` were studied in depth.

| Name | Runs | What it is | Default provider |
|---|---|---|---|
| `oracle` | host | Runs the task's reference solution. No model. | none |
| `nop` | host | Does nothing. No model. | none |
| `terminus-2` | host | Harbor's own tmux-driving agent on LiteLLM. | none (from model string) |
| `computer-1` | host | Harbor's computer-use agent; LiteLLM "generic" flavour or vendor SDKs. | none |
| `dspy-rlm` | host | Wraps `dspy.RLM`; bridges its tools to the container. | none |
| `acp` | container | Generic Agent Client Protocol runner (`acp:<agent>`). | none (no key resolution) |
| `aider` | container | Aider CLI (`aider.chat` installer). | none |
| `antigravity-cli` | container | Google Antigravity CLI. | gemini |
| `antigravity-sdk` | container | Google Antigravity Software Agent SDK. | gemini |
| `claude-code` | container | Anthropic Claude Code CLI. | anthropic |
| `cline-cli` | container | Cline CLI (npm). | none |
| `code-puppy` | container | Code Puppy CLI (`uv tool install code-puppy`). | none |
| `codex` | container | OpenAI Codex CLI (`@openai/codex`). | openai |
| `copilot-cli` | container | GitHub Copilot CLI. | none |
| `cortex-code` | container | Snowflake Cortex Code CLI. | none (no key resolution) |
| `cursor-cli` | container | Cursor CLI. | none (no key resolution) |
| `deerflow` | container | ByteDance DeerFlow (LangGraph-based harness). | none |
| `devin` | container | Devin CLI. | none (no key resolution) |
| `eve` | container | A local Eve app driven through its HTTP session API. | none (no key resolution) |
| `fabric` | container | Delegates to NVIDIA NeMo Fabric. | none (no key resolution) |
| `fx` | container | Vercel `fx` coding agent. | vercel_ai_gateway |
| `fx-dev` | container | `fx` from its dev channel. | vercel_ai_gateway |
| `gemini-cli` | container | Google Gemini CLI (`@google/gemini-cli`). | gemini |
| `goose` | container | Block Goose CLI. | none |
| `grok-build` | container | xAI `grok` CLI. | xai |
| `hermes` | container | NousResearch `hermes-agent` (setup timeout 1200 s, all others 360 s). | none |
| `junie` | container | JetBrains Junie CLI. | none |
| `kimi-cli` | container | Moonshot Kimi CLI (`uv tool install kimi-cli`). | none |
| `kimi-code` | container | Moonshot Kimi Code CLI. | none |
| `kiro-cli` | container | Kiro CLI. | none |
| `langgraph` | container | Runs a LangGraph graph declared by `langgraph.json`. | none |
| `mcode` | container | MiniMax Code CLI (`@minimax-ai/code`). | none |
| `mimo` | container | Xiaomi MiMo CLI. | none |
| `mini-swe-agent` | container | mini-swe-agent (LiteLLM inside the container). | none |
| `muse-code` | container | Meta Muse CLI. | meta |
| `nemo-agent` | container | NVIDIA NeMo Agent Toolkit. | none |
| `openclaw` | container | OpenClaw (`openclaw agent --local --json`). | none |
| `opencode` | container | OpenCode (`opencode-ai` npm package). | none |
| `opencode-v2` | container | OpenCode official `@opencode/cli` distribution. | none |
| `openhands` | container | All Hands AI OpenHands. | none |
| `openhands-sdk` | container | OpenHands Software Agent SDK. | none |
| `pi` | container | Pi coding agent (npm). | none |
| `qwen-coder` | container | Alibaba Qwen Code CLI (note the name: `qwen-coder`). | openai |
| `rovodev-cli` | container | Atlassian Rovo Dev via `acli`. | none (no key resolution) |
| `strands` | container | Runs a user-supplied Strands agent factory. | none |
| `swe-agent` | container | SWE-agent. | none |
| `trae-agent` | container | ByteDance `trae-agent`. | none |
| `vibe` | container | Mistral `mistral-vibe` CLI. | mistral |

---

## 3. `oracle` and `nop` (b)

### nop

`NopAgent.setup` and `NopAgent.run` are both `pass`; version string `1.0.0`.
**[C]** `agents/nop.py:9-32`. The environment is still built and started and the
verifier still runs, so a `nop` trial measures "what does the untouched
environment score". It accepts no kwargs (`harbor agent schema nop` exits 1 with
"does not declare an options_model" **[R]**).

### oracle

**[C]** `agents/oracle.py:21-163`, constructed with extra arguments by
`trial/trial.py:1361-1366`.

1. `setup` does nothing.
2. `run` resolves the solution script (per-step `solution/` for multi-step tasks,
   otherwise the task's `solution/solve.*`), raising `FileNotFoundError` if absent.
3. Uploads the `solution/` directory into the container at `/solution`.
4. `chmod +x` the script as root when needed.
5. Executes it with stdout and stderr redirected to `/logs/agent/oracle.txt`,
   with `DEBIAN_FRONTEND=noninteractive`, the task's `[solution].env` applied on
   top, and the agent timeout as the exec timeout.
6. If the script exits non-zero it writes `agent/exit-code.txt` and raises
   `NonZeroAgentExitCodeError` (not retried by default; verifier still runs).

Observed **[R]** (`bash .scratch/h3/netprobe.sh`, real oracle trial): the exec was
`docker compose ... exec -e DEBIAN_FRONTEND=... main bash -c "(/solution/solve.sh) > /logs/agent/oracle.txt 2>&1"`,
reward 1.0, `agent_info = {"name":"oracle","version":"1.0.0","model_info":null}`,
all token and cost fields `null`.

Neither agent reads any credential (`harbor agent auth oracle` shows "none"
everywhere **[R]**), and a model passed with `-m` is ignored by both.

---

## 4. `claude-code` in depth (c)

Class `ClaudeCode` **[C]** `agents/installed/claude_code.py:181-2576`
(abbreviated `claude_code.py` below, see section 0). All "**[R]** stub" items
below come from
`LITELLM_LOCAL_MODEL_COST_MAP=True python .scratch/h3/cc_stub_run.py`: the real
`ClaudeCode.setup()` and `ClaudeCode.run()` driven against a recording stand-in for
the environment, which records every command and its environment and executes
nothing.

### 4.1 Installation and version

Sequence in agent setup **[C]** `installed/base.py:1183-1214`,
`claude_code.py:712-742`; **[R]** stub, scenario S1:

```text
root : [ -d /installed-agent ] || mkdir -p /installed-agent
agent: export PATH="$HOME/.local/bin:$PATH"; claude --version          # already there?
root : command -v curl / bash / node / npm / pgrep                      # one exec each
root : if command -v apk ...; then apk add --no-cache libgcc libstdc++; fi
agent: set -euo pipefail; curl -fsSL https://downloads.claude.ai/claude-code-releases/bootstrap.sh \
         | bash -s -- latest && echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc && ... && claude --version
agent: export PATH="$HOME/.local/bin:$PATH"; claude --version          # record version
```

- **Missing system packages are installed into the task container.** For any of
  `curl bash nodejs npm procps` that is absent Harbor runs, as root,
  `apt-get update && apt-get install -y ...` (or the `dnf`/`yum`/`apk` equivalent).
  **[C]** `installed/base.py:789-854`. This changes the environment the agent then
  works in.
- **Version selection.** The installer argument is `self._version or "latest"`
  **[C]** `claude_code.py:731`. The public bootstrap script accepts
  `stable | latest | X.Y.Z`, always downloads the latest native binary
  (checksum-verified) and runs `<binary> install [TARGET]`; it states that about
  512 MB of free memory is needed. **[R]** script fetched with `curl` and read.
- **Pinning.** `--ak version=2.1.100` (config: `agents[].kwargs.version`) yields
  `bash -s -- 2.1.100` **[R]** stub S5. Quote the value in YAML: `--ak` values are
  JSON-parsed, so a two-part version such as `2.10` would become the number `2.1`
  **[C]** `cli/utils.py:167-207`.
- **Image already has Claude Code.** If `claude --version` works: with no pin the
  install is skipped and that version is used; with a pin the install is skipped
  only on an exact match. **[C]** `installed/base.py:961-975`.
- **`--ak skip_install=true`** never installs; the detected version is recorded
  and a warning is logged if it differs from a pin. **[C]**
  `installed/base.py:1193-1214`.
- **What is recorded.** `result.json` `agent_info.version` is the pin when one is
  given (it is not re-detected), otherwise the detected version. The transcript's
  own `version` field ends up in `agent/trajectory.json` `agent.version`
  **[C]** `claude_code.py:1698-1703`, **[R]** `cc_cost_synth.py`. Compare the two.
- **Setup time limit.** 360 s times `agent_setup_timeout_multiplier` (or
  `timeout_multiplier`); `agents[].override_setup_timeout_sec` replaces the 360.
  Exceeding it raises `AgentSetupTimeoutError`. **[C]** `agents/base.py:65`,
  `trial/trial.py:1763-1772`, `1926-1940`.

For a benchmark: bake a pinned Claude Code into the task image and use
`skip_install`, or at least pin `version`. Otherwise every trial depends on
`downloads.claude.ai` and a distribution mirror, and runs on whatever is latest
that day. **[I]**

### 4.2 The command line

**[C]** `claude_code.py:2548-2562`; **[R]** stub S1, verbatim apart from the random
file name:

```bash
(set -o pipefail) 2>/dev/null && set -o pipefail; export PATH="$HOME/.local/bin:$PATH"; \
{ rm -f /tmp/claude-code-instruction-<hex>.txt 2>/dev/null; \
  claude --verbose --output-format=stream-json --permission-mode=bypassPermissions --print 2>&1; \
} </tmp/claude-code-instruction-<hex>.txt | tee /logs/agent/claude-code.txt
```

- The instruction is uploaded to a temp file in `/tmp` (made `0600` and owned by
  the agent user when the task sets one), fed on stdin and deleted as the command
  starts; it is not a command-line argument. **[C]** `claude_code.py:2537-2546`,
  `installed/base.py:1130-1153`.
- There is **no `--model` flag**; the model is set through `ANTHROPIC_MODEL`.
- stdout and stderr are merged and captured in `agent/claude-code.txt`.
- A preparatory exec with the same environment creates
  `$CLAUDE_CONFIG_DIR/{debug,projects/-app,shell-snapshots,statsig,todos,skills}`
  and copies the image's `~/.claude/skills` if present. **[R]** stub S1.
- Working directory and user are the task's (`[environment].workdir`,
  `[agent].user`) **[C]** `environments/docker/docker.py:1399-1414`,
  `trial/trial.py:661`.
- Optional additions: `--settings /tmp/claude-code-settings/settings.json` when
  the `config` kwarg is given; `--continue` or `--resume <id>` for multi-step
  resume and `load_trajectory`. **[C]** `claude_code.py:2517-2532`.

### 4.3 Options (`--ak`) and the flags they produce

`harbor agent schema claude-code` **[R]**; definitions **[C]**
`claude_code.py:68-121`, `agents/options.py:50-90`. Unknown keys and invalid values
are rejected at preflight, before any trial starts **[R]**
`.scratch/h3/cc_auth_cases.py` cases A7, A8.

| kwarg | Default | Effect | Host env fallback |
|---|---|---|---|
| `version` | none | installer target (4.1) | none |
| `skip_install` | `false` | use the image's Claude Code | none |
| `max_turns` | none | `--max-turns N` | `CLAUDE_CODE_MAX_TURNS` |
| `reasoning_effort` (`--effort` on the Harbor CLI) | none | `--effort low\|medium\|high\|xhigh\|max` | `CLAUDE_CODE_EFFORT_LEVEL` |
| `max_thinking_tokens` | none | env `MAX_THINKING_TOKENS=N` in the container | `MAX_THINKING_TOKENS` |
| `max_budget_usd` | none | `--max-budget-usd X` | none |
| `fallback_model` | none | `--fallback-model M` (must be the same backend) | none |
| `append_system_prompt` | none | `--append-system-prompt TEXT` | none |
| `allowed_tools` | none | `--allowedTools A,B` | none |
| `disallowed_tools` | none | `--disallowedTools A,B` | none |
| `disable_web_search` | `false` | appends `WebSearch,WebFetch` to `--disallowedTools` | none |
| `permission_mode` | `bypassPermissions` | `--permission-mode=<mode>` | none |
| `thinking_display` | none | `--thinking-display summarized\|omitted` | none |
| `config` | none | settings file path or inline JSON, passed with `--settings` | none |
| `prompt_template_path` | none | Jinja2 template wrapping the instruction (`{{ instruction }}`) | none |
| `memory_dir` | none | contents copied to `$CLAUDE_CONFIG_DIR/projects/-app/memory` by a `cp` run in the container (`claude_code.py:2240-2253`); the schema calls it a host directory but no upload step exists in the class | none |
| `base_url` | none | same as `--base-url` (4.6, 5.5) | see 4.7 |

Flag order as rendered **[R]** stub S5:
`--effort high --max-turns 50 --max-budget-usd 2.50 --disallowedTools WebSearch,WebFetch --permission-mode=bypassPermissions`.

"Host env fallback" means: if the kwarg is not given, Harbor reads that variable
from `--ae` values and then from the Harbor process environment and behaves as if
the kwarg had been given **[C]** `agents/options.py:93-118`; **[R]** stub S10
(`CLAUDE_CODE_MAX_TURNS=7`, `CLAUDE_CODE_EFFORT_LEVEL=low` in the host environment
produced `--effort low --max-turns 7`). The persisted `config.json` does not show
this.

`--thinking-display` is not listed in the public CLI reference **[D]**
`https://code.claude.com/docs/en/cli-reference`; untested **[U]**.

### 4.4 Permissions

- Default `--permission-mode=bypassPermissions`. Accepted values:
  `default acceptEdits plan auto dontAsk bypassPermissions`. **[C]**
  `claude_code.py:103-114`. The vendor documentation lists the same set (plus
  `manual` as an alias of `default`) and describes
  `--dangerously-skip-permissions` as equivalent to `bypassPermissions`
  **[D]** cli-reference.
- `IS_SANDBOX=1` is always set, with the source comment "Allow bypassPermissions
  mode when running as root inside containers" **[C]** `claude_code.py:2482-2483`.
- `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` is always set **[C]**
  `claude_code.py:2479-2480`. Per the vendor this disables auto-update, telemetry,
  error reporting and feature-flag fetching **[D]**
  `https://code.claude.com/docs/en/env-vars`.
- **Web tools.** When the task's agent-phase network mode is not `public`, Harbor
  automatically behaves as if `disable_web_search=true` had been passed, unless
  the kwarg was given explicitly. With a public network, `WebSearch` and
  `WebFetch` stay available. **[C]** `trial/trial.py:708-714`,
  `agents/base.py:197-246`, `claude_code.py:96-101`. Pass
  `--ak disable_web_search=true` explicitly if the benchmark must not allow web
  lookups.

### 4.5 Turn, time and budget limits

| Limit | Default | Source |
|---|---|---|
| Turns | none (`--max-turns` absent; vendor: "No limit by default") | **[R]** stub S1; **[D]** cli-reference |
| Wall clock | task `[agent].timeout_sec` (or `agents[].override_timeout_sec`), capped by `agents[].max_timeout_sec`, times `agent_timeout_multiplier` or `timeout_multiplier` | **[C]** `trial/trial.py:696-706`, `1740-1751` |
| Spend | none (`--max-budget-usd` absent) | **[R]** stub S1 |

The wall-clock limit is enforced by Harbor around the whole `run()`; on expiry it
raises `AgentTimeoutError`, then still collects logs and runs the verifier
**[C]** `trial/trial.py:800-811`, `trial/single_step.py:75-87`. The timeout
overrides have no CLI flag; they are config-file fields **[R]** grep of
`cli/jobs.py`.

`--max-budget-usd` is checked against Claude Code's client-side estimate and
"spend can pass the cap" **[D]** cli-reference.

### 4.6 Model string to model

Harbor parses the `-m` value with `litellm.get_llm_provider`; if that fails the
string is passed through unchanged **[C]** `agents/agent_auth_resolution.py:324-341`.
Results **[R]** stub:

| `-m` value | `ANTHROPIC_MODEL` in the container | `agent_info.model_info` |
|---|---|---|
| `anthropic/claude-opus-5-5` | `claude-opus-5-5` | `{name: claude-opus-5-5, provider: anthropic}` |
| `claude-opus-5-5` | `claude-opus-5-5` | same |
| `opus` | `opus` (Claude Code resolves the alias) | `{name: opus, provider: anthropic}` |
| *(none)* | not set: Claude Code's own default model | `null` |
| `ollama/qwen3-coder` + `--base-url` | `qwen3-coder` | `{name: qwen3-coder, provider: ollama}` |

- Always pass `-m` with a full model id; without it the model is whatever the
  installed Claude Code defaults to. **[I]** from row 4.
- A non-Anthropic provider prefix needs a base URL (given, or a known default for
  that provider); otherwise the agent run raises "requires an
  Anthropic-compatible base URL" **[C]** `claude_code.py:2290-2305`.
- **Whenever a base URL is in effect** (from `--base-url`, `--ae`, or an ambient
  `ANTHROPIC_BASE_URL`), Harbor also sets `ANTHROPIC_DEFAULT_SONNET_MODEL`,
  `ANTHROPIC_DEFAULT_OPUS_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`,
  `ANTHROPIC_DEFAULT_FABLE_MODEL` and `CLAUDE_CODE_SUBAGENT_MODEL` to the main
  model unless they are already set. **[C]** `claude_code.py:2471-2473`,
  `2318-2334`; **[R]** stub S11, S13. Without a base URL none of these are set, so
  Claude Code's background and subagent calls use its own defaults. The vendor
  states the `haiku` alias is "also used for background functionality" **[D]**
  env-vars. So the set of models billed in a trial differs between the two
  setups.
- The model that actually answered each turn is recorded per step in
  `agent/trajectory.json` (`steps[].model_name`, taken from the transcript)
  **[C]** `claude_code.py:1806`.

### 4.7 Environment variables passed into the container

Harbor does **not** pass the host environment through. The agent's commands
receive exactly the variables below via `docker compose exec -e NAME=VALUE`
**[C]** `environments/docker/docker.py:1447-1489`, plus task/job environment-level
variables, plus everything given with `--ae`.

Precedence, lowest to highest: environment-level env (`[environment].env` in
`task.toml`, `environment.env` in the job config), then the per-command env the
agent builds, then `--ae` / `agents[].env`. **[C]** `environments/base.py:649-665`.
The `--ae` overlay is applied to every command during agent setup *and* run
**[C]** `trial/trial.py:764`, `1929`; the agent-built env only to the run commands.

Default set **[R]** stub S1:

```json
{"ANTHROPIC_API_KEY": "<selected key>", "ANTHROPIC_AUTH_TOKEN": "",
 "ANTHROPIC_MODEL": "claude-opus-5-5", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
 "CLAUDE_CONFIG_DIR": "/logs/agent/sessions", "IS_SANDBOX": "1"}
```

Complete list **[C]** `claude_code.py:2348-2445`, `2457-2488`:

| Variable in container | Value comes from | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | key selection below | omitted when no key is selected |
| `ANTHROPIC_AUTH_TOKEN` | selected key when it came from `ANTHROPIC_AUTH_TOKEN` or the route is non-Anthropic; otherwise `""` | always present |
| `ANTHROPIC_BASE_URL` | `--base-url`, `--ae ANTHROPIC_BASE_URL`, ambient `ANTHROPIC_BASE_URL` / `ANTHROPIC_API_BASE` | absent by default: Claude Code's own endpoint |
| `CLAUDE_CODE_OAUTH_TOKEN` | `--ae`, else ambient host variable | forwarded whenever non-empty |
| `ANTHROPIC_MODEL` | `-m` (4.6) | |
| `ANTHROPIC_DEFAULT_{SONNET,OPUS,HAIKU,FABLE}_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL` | main model | only when a base URL is in effect |
| `MAX_THINKING_TOKENS` | kwarg, `--ae`, or ambient | |
| `CLAUDE_CODE_MAX_OUTPUT_TOKENS` | ambient host variable only | `claude_code.py:2462-2464` |
| `CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING` | ambient host variable, only if exactly `1` | `claude_code.py:2476-2477` |
| `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `IS_SANDBOX` | constant `1` | |
| `CLAUDE_CONFIG_DIR` | constant `/logs/agent/sessions` | bind-mounted to `<trial>/agent/sessions` on the host |
| Bedrock set (`CLAUDE_CODE_USE_BEDROCK`, `AWS_*`, ...) | only on a Bedrock route | `claude_code.py:2407-2439` |
| anything in `--ae` | literal, or `${VAR}` / `${VAR:-default}` resolved from the Harbor process | wins over all of the above |

**Key selection** **[C]** `agents/agent_auth_resolution.py:582-835`,
`claude_code.py:218-360`; **[R]** `harbor agent auth claude-code`, stub S1 to S7,
`cc_auth_cases.py`:

1. `--api-key-name VAR` (config: `model_api_key_name`): the value of `VAR` from
   `--ae` or the host. **If `VAR` is not set, preflight and construction fail**
   with `Environment variable 'VAR' selected by --api-key-name is not set`
   (case A1). Nothing else is tried.
2. Otherwise `--ae ANTHROPIC_API_KEY`, then `--ae ANTHROPIC_AUTH_TOKEN`.
3. Otherwise the host's `ANTHROPIC_API_KEY`, then the host's `ANTHROPIC_AUTH_TOKEN`.
4. Otherwise no key. Preflight still passes for an Anthropic model ("native login
   may apply"); the container then has no key (stub S7).

A key selected with `--api-key-name` or taken from `ANTHROPIC_API_KEY` is
injected as `ANTHROPIC_API_KEY`. A key taken from `ANTHROPIC_AUTH_TOKEN`, and any
key on a non-Anthropic route, is injected as `ANTHROPIC_AUTH_TOKEN` instead
(case A3, stub S11).

Consequences demonstrated with fake values **[R]**:

- `--api-key-name CB_EXPERIMENT_KEY` with a developer `ANTHROPIC_API_KEY` also
  present: the container gets the experiment key only (stub S3).
- Same, with a developer `CLAUDE_CODE_OAUTH_TOKEN` present: the container gets
  the experiment key **and the developer's OAuth token** (stub S4).
- Only a developer `CLAUDE_CODE_OAUTH_TOKEN` present, no key: preflight passes and
  the container gets that token (case A2). The trial would run on the
  subscription **[I]**.
- A developer `ANTHROPIC_BASE_URL` present: forwarded, and the experiment key
  would be sent to that URL (case A4).
- `--ae CLAUDE_CODE_OAUTH_TOKEN=` (explicitly empty) removes the token (stub S4b);
  `--ae ANTHROPIC_BASE_URL=` removes an ambient base URL from what Harbor passes
  (case A9; the container then sees these variables set to the empty string, and
  how Claude Code treats an empty value is **[U]**).
- `CLAUDE_FORCE_OAUTH=1` drops the API key and uses the OAuth token (case A6).

How Claude Code itself chooses when several are present **[D]**
`https://code.claude.com/docs/en/authentication` ("Authentication precedence"):
cloud provider, then `ANTHROPIC_AUTH_TOKEN`, then `ANTHROPIC_API_KEY` ("in
non-interactive mode (`-p`), the key is always used when present"), then
`apiKeyHelper`, then `CLAUDE_CODE_OAUTH_TOKEN`, then profiles, then `/login`.

### 4.8 Inference settings that result by default

With no kwargs and a clean host environment, Harbor sets **nothing** about
sampling, effort, thinking or output length: no `--effort`, no
`MAX_THINKING_TOKENS`, no `CLAUDE_CODE_MAX_OUTPUT_TOKENS`, no system-prompt
addition, no tool restriction **[R]** stub S1. The effective values are whatever
the installed Claude Code version applies for the chosen model. **[I]**

Relevant vendor statements **[D]** env-vars:

- `MAX_THINKING_TOKENS`: "For a positive value, Claude Code ignores the number
  itself on adaptive reasoning models, except when
  `CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING` turns adaptive reasoning off"; and
  thinking cannot be turned off on Opus 5.5, Sonnet 5.5, Haiku 5.5 and the Fable
  models. So Harbor's `max_thinking_tokens` should be inert for the current
  models and effort is the control **[I]**.
- `CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING` "has no effect on Fable models,
  Sonnet 5 and later, Haiku 5.5, or Opus 4.7 and later".
- `CLAUDE_CODE_EFFORT_LEVEL` "takes precedence over `--effort`". Harbor turns a
  host value into `--effort` but does not forward the variable itself.

For a benchmark, set `reasoning_effort` explicitly and pin the Claude Code
version so the default cannot drift between runs. **[I]** Anything else Claude
Code understands (for example `CLAUDE_CODE_MAX_RETRIES`,
`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB`, `CLAUDE_CODE_EXTRA_BODY`) can be set with
`--ae`.

### 4.9 Trajectory, tokens and cost

**Raw artefacts** (all under `<trial>/agent/`, which is the bind mount of
`/logs/agent`):

| Path | Written by | Content |
|---|---|---|
| `claude-code.txt` | `tee` in the container | the whole stream-json output plus stderr |
| `sessions/` | Claude Code (`CLAUDE_CONFIG_DIR`) | `projects/<cwd-slug>/<session>.jsonl` transcripts, `.../subagents/*.jsonl`, `debug/`, `shell-snapshots/`, `statsig/`, `todos/`, `skills/`, `.claude.json` when MCP servers are configured |
| `trajectory.json` | Harbor, after the run | ATIF-v1.7 conversion of the transcripts |
| `setup/` | Harbor | created empty by the base class |

**Conversion** **[C]** `claude_code.py:1636-2170`: all `*.jsonl` in the single
project directory plus `subagents/*.jsonl`; events de-duplicated by `uuid`, sorted
by timestamp; one step per assistant `message.id`; messages from model
`<synthetic>` carry no usage. If more than one project directory contains
transcripts Harbor gives up and produces no trajectory, tokens or cost
**[C]** `claude_code.py:899-913`.

**Token mapping** **[C]** `claude_code.py:1174-1211`, `2093-2138`, `2173-2224`;
**[R]** `python .scratch/h3/cc_cost_synth.py` (synthetic transcript: uncached
input 150, cache write 2500, cache read 2100, output 340):

| Harbor field | Definition | Synthetic result |
|---|---|---|
| step `metrics.prompt_tokens` | `input_tokens + cache_read_input_tokens + cache_creation_input_tokens` | |
| step `metrics.cached_tokens` | `cache_read_input_tokens` | |
| step `metrics.completion_tokens` | `output_tokens` | |
| step `metrics.extra` | every other usage key (`cache_creation_input_tokens`, `cache_creation` 5m/1h split, `service_tier`, ...) | |
| `result.json` `agent_result.n_input_tokens` | sum of `prompt_tokens` | 4750 |
| `agent_result.n_cache_tokens` | sum of cache **reads** | 2100 |
| `agent_result.n_output_tokens` | sum of `output_tokens` | 340 |
| `trajectory.json` `final_metrics.extra.total_cache_creation_input_tokens` | sum of cache **writes** | 2500 |
| `trajectory.json` `final_metrics.extra.total_cache_read_input_tokens` | sum of cache reads | 2100 |

To recover the four billing categories:

```text
cache_read     = agent_result.n_cache_tokens
cache_write    = trajectory.final_metrics.extra.total_cache_creation_input_tokens
uncached_input = agent_result.n_input_tokens - cache_read - cache_write
output         = agent_result.n_output_tokens
```

Cache writes are not in `result.json` at all.

**Where the dollar figure comes from** **[C]** `claude_code.py:1449-1495`;
**[R]** `cc_cost_synth.py`:

| Situation | `agent_result.cost_usd` | `agent_result.metadata.cost_source` |
|---|---|---|
| A. `claude-code.txt` contains a `{"type":"result",...}` line (the last one is used) | its `total_cost_usd` | `claude_code_estimate` |
| B. no `result` line (CLI killed, e.g. Harbor timeout **[I]**) | sum over steps of a LiteLLM-table estimate | `litellm_estimate` |
| C. `result` line whose `modelUsage` has an entry with `costBasis: "unknown"` | repriced from LiteLLM if possible; in the test it was `null` | `unknown` |
| D. no `result` line and the model is not in the LiteLLM table | `null` | absent |

- **A is Claude Code's own number.** The vendor: "The `total_cost_usd` and
  `costUSD` fields are client-side estimates, not authoritative billing data. The
  SDK computes them locally from a price table bundled at build time, unless a
  `modelPricing` table is in effect", and they drift when "the installed SDK
  version does not recognize a model" **[D]**
  `https://code.claude.com/docs/en/agent-sdk/cost-tracking`. So pinning the Claude
  Code version also pins its price table **[I]**; `costBasis` is `unknown` when no
  table matched the model id **[D]**, which is case C.
- In case A the per-model breakdown `agent_result.model_usage[*].cost_usd` and the
  per-step `metrics.cost_usd` are still LiteLLM estimates, so they need not sum to
  `cost_usd`; and a model that appears only in the `result` line's `modelUsage`
  (not in the transcript) is absent from `model_usage`. **[R]** case A (top level
  0.0999 from the fake result line, breakdown 0.02032 from LiteLLM, the second
  model of the fake `modelUsage` missing).
- The LiteLLM estimate is exactly
  `uncached x input + cache_write x cache_creation + cache_read x cache_read + output x output`
  with the 5-minute/1-hour cache-write split and `service_tier` taken into account
  **[C]** `claude_code.py:1497-1611`; **[R]** case B reproduced by hand:
  0.0164 + 0.00392 = 0.02032.
- Case C returned `null` because the session-total repricer refuses any model
  whose table entry carries an `*_above_*` tier key
  **[C]** `claude_code.py:1391-1419`, and all four current Claude entries have one
  (`cache_creation_input_token_cost_above_1hr`). **[R]**

**Independent source of truth in the same directory.** The final `result` line of
`claude-code.txt` carries `total_cost_usd`, `usage`, and `modelUsage` keyed by
model with `inputTokens`, `outputTokens`, `cacheReadInputTokens`,
`cacheCreationInputTokens`, `webSearchRequests`, `costUSD`, `costBasis`
(field names read by Harbor **[C]** `claude_code.py:1429-1447`, `1482-1492`, and
documented **[D]** cost-tracking). The vendor recommends `modelUsage` "for
whole-tree token accounting"; result-level `usage` excludes subagents.

**Caveat on output tokens [D] + [U].** The vendor states that in the message
stream "Per-step `output_tokens` is a placeholder" (the count at `message_start`)
and that the real output total is on the result message. Harbor takes
`output_tokens` from per-message usage in the on-disk transcript, keeping the
last usage seen for each message id **[C]** `claude_code.py:1740-1751`. Whether
the on-disk transcript has final or placeholder values could not be checked
without a real run. Until it is, treat Harbor's `n_output_tokens` for
`claude-code` as provisional and compare it with `modelUsage[*].outputTokens`.

### 4.10 Price tables and the current model IDs

Two price tables are involved.

1. **Claude Code's built-in table** (case A above). Not inspectable from Harbor.
2. **LiteLLM's `model_cost`** (cases B to D, all per-step and per-model figures,
   and everything for `terminus-2`). By default this is fetched from
   `https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json`
   at import; with `LITELLM_LOCAL_MODEL_COST_MAP=True` it is the file bundled with
   the installed package. **[C]** `litellm/__init__.py:413-416`, `575`,
   `litellm/litellm_core_utils/get_model_cost_map.py:72-74`, `415-468`.

Both LiteLLM tables know all four IDs **[R]**
`LITELLM_LOCAL_MODEL_COST_MAP=True python .scratch/h3/price_table_offline.py`
(bundled, about 7,150 entries) and `python .scratch/h3/price_table_default.py`
(live on 2026-12-05, 7,341 entries; input, output, 5-minute cache-write and
cache-read prices of these four IDs equal the bundled ones). From the bundled
table, US dollars per million tokens:

| Key (`litellm_provider: anthropic`) | Input | Output | Cache write 5 min | Cache write 1 h | Cache read | Context / max output |
|---|---|---|---|---|---|---|
| `claude-opus-5-5` | 4.00 | 20.00 | 5.00 | 8.00 | 0.20 | 1,000,000 / 128,000 |
| `claude-sonnet-5-5` | 2.00 | 10.00 | 2.50 | 4.00 | 0.10 | 1,000,000 / 128,000 |
| `claude-haiku-5-5` (prompts up to 100k) | 0.10 | 0.50 | 0.125 | 0.20 | 0.01 | 1,000,000 / 128,000 |
| `claude-haiku-5-5` (above 100k) | 0.50 | 2.50 | 0.625 | 1.00 | 0.05 | |
| `claude-fable-5-2` | 8.00 | 40.00 | 10.00 | 16.00 | 0.20 | 1,000,000 / 128,000 |

- The keys are bare. `anthropic/claude-opus-5-5` is *not* a key, but Harbor
  resolves `-m anthropic/claude-opus-5-5` and `-m claude-opus-5-5` to the bare
  entry **[C]** `claude_code.py:1370-1388`; **[R]** `cc_cost_synth.py` cases B, B2.
- Input, output and cache-read figures agree with an Anthropic list-price
  reference snapshot dated 2026-11-03 that was available to the author; the live
  pricing page was not re-fetched today. Check before budgeting. **[I]**
- These are list prices. Batch discounts, data-residency multipliers and other
  billing rules are not modelled by Harbor.

---

## 5. Generic LLM agents: `terminus-2` and other LiteLLM-based agents (d)

### 5.1 `terminus-2` at a glance

**[C]** `agents/terminus_2/terminus_2.py`; **[R]**
`LITELLM_LOCAL_MODEL_COST_MAP=True python .scratch/h3/t2_stub_run.py` and
`t2_stub_run2.py` (real agent objects, `litellm.acompletion` replaced by a
recorder).

- The loop and the LiteLLM client run **in the Harbor process on the host**. The
  container only receives keystrokes through a tmux session. The API key is
  passed to LiteLLM as the `api_key` argument and never enters the container.
- **No native tool calling.** The model must answer in plain text as JSON
  (default) or XML (`--ak parser_name=xml`) with `analysis`, `plan`,
  `commands[{keystrokes, duration}]`, optional `task_complete`
  **[C]** `templates/terminus-json-plain.txt`, `terminus_2.py:1644-1647`. Any chat
  model works; no function-calling support is needed. `response_format` is not
  used (recorded as `null`).
- In the container it needs `tmux`, and `asciinema` unless
  `--ak record_terminal_session=false`; both are installed with the container's
  package manager or pip if missing **[C]** `tmux_session.py:102-210`.
- Default request, recorded verbatim **[R]** T1:
  `{"model": "anthropic/claude-opus-5-5", "api_key": "...", "api_base": null, "drop_params": true, "reasoning_effort": null, "response_format": null, "messages": [...]}`.
  **No `temperature`, `top_p`, `max_tokens` or `thinking`** are sent; the
  provider's or server's defaults apply.
- Optional kwargs add `temperature`, `reasoning_effort`, and for model names
  containing `anthropic` or `claude`, `thinking: {"type": "enabled", "budget_tokens": N}`
  from `max_thinking_tokens` **[R]** T1c; **[C]** `llms/lite_llm.py:322-371`.
  Whether the current Claude models accept a fixed thinking budget or a
  temperature through this path is **[U]**; the vendor's Claude Code notes in 4.8
  suggest they do not use fixed budgets. Prefer `reasoning_effort`.
- For names containing `anthropic` or `claude`, up to four `cache_control`
  breakpoints are added to the most recent messages **[C]** `llms/utils.py:14-89`.
- Limits: turns unlimited (internally 1,000,000) unless `--ak max_turns=N`; each
  command waits at most 60 s; LiteLLM's request timeout default is 6000 s
  **[C]** `terminus_2.py:509-530`, `1400`; **[R]** `litellm.request_timeout`.
- Context management: when fewer than 8000 tokens are free (counted with LiteLLM's
  tokenizer against the model's context limit) it summarises with three extra
  model calls **[C]** `terminus_2.py:1171-1195`, `955-1169`.
- Tokens and cost: LiteLLM `usage.prompt_tokens`, `completion_tokens`,
  `prompt_tokens_details.cached_tokens`; cost from LiteLLM
  (`response_cost` or `completion_cost`), `null` when it is zero
  **[C]** `llms/lite_llm.py:564-622`, `terminus_2.py:1846-1864`. Cache writes are
  not tracked separately. For T1 the recorder's 1000 in / 100 out priced at
  0.006, matching the table in 4.10 **[R]**.
- Output: `agent/trajectory.json` (ATIF), `agent/recording.cast`,
  `agent/terminus_2.pane`, and `trajectory.summarization-*.json` when summarising.

`harbor agent schema terminus-2` lists all kwargs **[R]**
(`.scratch/h3/agent_introspect.txt`). The ones that matter here: `max_turns`,
`parser_name`, `temperature`, `reasoning_effort`, `max_thinking_tokens`,
`model_info`, `api_base`, `llm_kwargs`, `llm_call_kwargs`, `enable_summarize`,
`proactive_summarization_threshold`, `record_terminal_session`,
`use_responses_api`.

### 5.2 Model and provider

The `-m` string is handed to LiteLLM unchanged, so LiteLLM's `provider/model`
convention applies; Harbor parses the same string to decide which environment
variables to read **[C]** `terminus_2.py:464-497`, `agent_auth_resolution.py:582-835`.

| `-m` | LiteLLM provider | Endpoint: first of | Key: first of |
|---|---|---|---|
| `anthropic/claude-opus-5-5` | anthropic | `--base-url`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_API_BASE`, *fallbacks*, else LiteLLM's default | `--api-key-name`, `ANTHROPIC_API_KEY`, *fallbacks* |
| `openai/<name>` | openai | `--base-url`, `OPENAI_BASE_URL`, `OPENAI_API_BASE`, else api.openai.com | `--api-key-name`, `OPENAI_API_KEY`, *fallbacks* |
| `ollama/<name>` | ollama (`/api/generate`) | `--base-url`, `OLLAMA_BASE_URL`, `OLLAMA_API_BASE`, *fallbacks*, else LiteLLM's `http://localhost:11434` | `--api-key-name`, `OLLAMA_API_KEY`, *fallbacks* |
| `ollama_chat/<name>` | ollama_chat (`/api/chat`) | `--base-url`, `OLLAMA_CHAT_BASE_URL`, *fallbacks*, else `http://localhost:11434` | `--api-key-name`, *fallbacks* (`OLLAMA_API_KEY` is **not** read) |
| `hosted_vllm/<name>` | hosted_vllm | `--base-url`, `--ak api_base=...`, `HOSTED_VLLM_BASE_URL`, *fallbacks* | `--api-key-name`, *fallbacks* |
| `<name>` without prefix | none | fails at call time: "LLM Provider NOT provided" | |

*Fallbacks* apply to **every** route: endpoint `OPENAI_BASE_URL` then
`OPENAI_API_BASE`; key `OPENAI_API_KEY` then `ANTHROPIC_API_KEY`
**[C]** `terminus_2.py:202-205`, `agent_auth_resolution.py:658-730`. See 5.4.

**[R]** T1 to T5, T8, T12 to T14; LiteLLM's Ollama default **[C]**
`litellm/llms/ollama/common_utils.py:138`. `--ae` values of the same names take
precedence over the host's.

`--api-format openai_chat_completions` rewrites a bare model name to
`openai/<name>` **[R]** T7; **[C]** `llms/litellm_config.py:36-68`.

Preflight requires a key only when the route is a known provider's public default
endpoint; a custom base URL may be keyless **[C]**
`agent_auth_resolution.py:511-523`; **[R]** T3 (OK), T3c (error
"no nonempty model API key selected").

### 5.3 Pointing at a local OpenAI-compatible server

Three ways to make `terminus-2` address a local server. The equivalent agent
configurations were constructed and the resulting LiteLLM call arguments recorded
**[R]** T3/T3b, T2b, T4b, T9; the command lines themselves were not run. The
client is on the host, so `localhost` means the machine running Harbor (inside
WSL here), not the container.

```bash
# any OpenAI-compatible server (llama.cpp server, vLLM, Ollama's /v1)
harbor run -a terminus-2 -m openai/<served-name> --base-url http://localhost:<port>/v1 \
  --api-key-name CB_LOCAL_DUMMY \
  --ak 'model_info={"max_input_tokens": 32768, "max_output_tokens": 8192, "input_cost_per_token": 0, "output_cost_per_token": 0}' ...

# Ollama native API
harbor run -a terminus-2 -m ollama_chat/<name> --base-url http://localhost:11434 --api-key-name CB_LOCAL_DUMMY ...

# vLLM through LiteLLM's hosted_vllm provider (model_info is mandatory here)
harbor run -a terminus-2 -m hosted_vllm/<name> --ak api_base=http://localhost:8000/v1 --ak 'model_info={...}' ...
```

with `CB_LOCAL_DUMMY=dummy` (any placeholder) in the Harbor process environment.
The ports are the servers' usual defaults and were not tested here; no local
server was started **[U]**.

- **Metadata for unknown models.** Without `model_info`, the context limit used
  for summarisation decisions is a hard-coded **1,000,000 tokens** and the output
  limit is unknown **[C]** `llms/lite_llm.py:167-198`; **[R]** T10. Always pass
  `model_info` with at least `max_input_tokens` and `max_output_tokens` for a
  local model, otherwise the agent will overrun the real context window.
  `model_info` is registered with `litellm.register_model`, which is global to the
  process **[C]** `llms/lite_llm.py:119-129`.
- `hosted_vllm/...` refuses to construct without `model_info` containing
  `max_input_tokens`, `max_output_tokens`, `input_cost_per_token`,
  `output_cost_per_token`, and the name must match `[A-Za-z0-9._-]{1,64}`
  **[C]** `llms/utils.py:92-171`; **[R]** T4.
- **Price.** Cost comes from LiteLLM; an unknown model costs 0 and is reported as
  `cost_usd: null`. Put prices in `model_info` if a number is wanted.
- **Sampling.** Nothing is sent unless `--ak temperature=...` is given; pass it
  explicitly for local models so the server default does not decide. Other
  request fields go through `--ak 'llm_call_kwargs={...}'` (for example
  `extra_body`), constructor-level ones through `--ak 'llm_kwargs={...}'`.
- **Tool calling.** Not required (5.1).
- `drop_params: true` is always passed **[R]** T1, which asks LiteLLM to drop
  parameters it believes the provider does not support instead of raising
  **[I]**; a requested setting may therefore silently not apply.

### 5.4 Key handling for local and third-party endpoints: a trap

If no key is selected explicitly, the fallback order means a developer's real key
can be sent to a custom endpoint, and a developer's OpenAI base URL can capture
requests meant for another provider **[R]**:

- `-m ollama/...` with `OLLAMA_API_BASE` set and `OPENAI_API_KEY` in the
  environment: `api_key` = the OpenAI key, sent to the Ollama URL (T2c).
- `-m openai/<local>` with `--base-url http://localhost:8000/v1` and
  `OPENAI_API_KEY` in the environment: same (T9b).
- `-m ollama_chat/...` ignores `OLLAMA_API_KEY` entirely, because `ollama_chat` is
  not in Harbor's provider table; the OpenAI key is still chosen (T8). With
  `-m ollama/...` a placeholder `OLLAMA_API_KEY` does win (T14).
- `-m anthropic/claude-opus-5-5` with `ANTHROPIC_API_KEY` and an ambient
  `OPENAI_BASE_URL=http://localhost:8000/v1`: the request is addressed to the
  OpenAI base URL, carrying the Anthropic key (T12).
- `-m ollama_chat/...` without `--base-url`, with ambient `OPENAI_BASE_URL` and
  `OPENAI_API_KEY`: both are used (T13).
- `claude-code` with `-m ollama/... --base-url ...` and `ANTHROPIC_API_KEY` in the
  environment: the Anthropic key becomes `ANTHROPIC_AUTH_TOKEN` for the local URL
  (stub S11).

`--api-key-name CB_LOCAL_DUMMY` with a placeholder value fixes the key in all of
these (T9), and an explicit `--base-url` fixes the endpoint. A clean environment
prevents all of them.

### 5.5 `claude-code` against a local server

Claude Code speaks the Anthropic Messages API, so the server must expose that API
including tool use. With `-m <prefix>/<name> --base-url <url>` Harbor sets
`ANTHROPIC_BASE_URL=<url>`, `ANTHROPIC_AUTH_TOKEN=<selected key or empty>`,
`ANTHROPIC_API_KEY=""`, `ANTHROPIC_MODEL=<name>` and all model aliases to
`<name>` **[R]** stub S11, S12. That is the shape Ollama documents for Claude Code:
`ANTHROPIC_AUTH_TOKEN=ollama` ("required but ignored"),
`ANTHROPIC_BASE_URL=http://localhost:11434` without `/v1`; Ollama lists messages,
streaming, tools and thinking as supported and `tool_choice`, token counting and
prompt caching as not supported **[D]**
`https://docs.ollama.com/api/anthropic-compatibility`.

Differences from `terminus-2` to keep in mind:

- The client runs **inside the container**, so the URL must be reachable from
  there (`host.docker.internal`, not `localhost`) **[U]** for this machine.
- If the task's network mode is an allowlist, Harbor adds the inference host to
  the agent-phase allowlist automatically for in-container agents
  **[C]** `trial/trial.py:307-363`.
- Cost will be `null` or `unknown` (4.9 cases C, D).
- `--skip-model-parsing-and-provider-mapping` (hidden flag, alias `--sm`) passes
  the model string through untouched and skips provider credential mapping
  **[C]** `cli/jobs.py:669-678`; **[R]** stub S12.

Whether llama.cpp's server or vLLM expose a sufficiently complete Anthropic
endpoint for Claude Code was not checked **[U]**.

### 5.6 Other LiteLLM-based agents

`computer-1` (host-side) uses the same `LiteLLM` wrapper as `terminus-2`. Several
in-container agents use LiteLLM inside the container (`mini-swe-agent`,
`swe-agent`, `aider`, `openhands`); for those Harbor translates the same
`--base-url` / `--api-key-name` / `--api-format` into the agent's own variables.
Example, `mini-swe-agent` **[C]** `agents/installed/mini_swe_agent.py:525-623`,
`858-1000`: its own key variable is `MSWEA_API_KEY`, the base URL is passed as
`-c model.model_kwargs.api_base=<url>`, unknown-model metadata goes in
`--ak litellm_model_registry={...}`, and `MSWEA_COST_TRACKING=ignore_errors` is
set. These were not exercised. For any agent, `harbor agent auth <name>` prints
the variable names it reads, and `harbor run --dry-run ...` prints which one won.

---

## 6. The agent configuration surface (e)

### 6.1 `AgentConfig`

**[C]** `models/trial/config.py:66-210`. A job has a list `agents:`; each entry:

| Field | CLI flag | Meaning |
|---|---|---|
| `name` | `-a/--agent` | built-in name, `module:Class`, or `acp:<agent>` |
| `import_path` | (deprecated `--agent-import-path`) | custom class |
| `model_name` | `-m/--model` (repeatable: one agent entry per model) | model string |
| `kwargs` | `--ak/--agent-kwarg key=value` (repeatable) | agent options; see `harbor agent schema <name>` |
| `env` | `--ae/--agent-env KEY=VALUE` (repeatable) | variables for the agent's commands in the container |
| `base_url` | `--base-url` | inference endpoint override |
| `model_api_key_name` | `--api-key-name` | name of the environment variable holding the key |
| `model_api_format` | `--api-format` | `openai_chat_completions`, `openai_responses`, `anthropic_messages`, `google_generate_content`, `bedrock_converse` |
| `skip_model_parsing` | `--skip-model-parsing-and-provider-mapping`, `--sm` (hidden) | pass the model string through |
| `n_concurrent` | `--n-concurrent-agents` | cap on simultaneous agent runs for this agent |
| `concurrency_group` | none | share one cap between agent entries |
| `override_timeout_sec`, `max_timeout_sec`, `override_setup_timeout_sec` | none | time limits (4.5, 4.1) |
| `extra_allowed_hosts` | `--allow-agent-host` | extra hosts in allowlist network mode |
| `mcp_servers` | `--mcp-config` | MCP servers |
| `skills` | `--skill` | skill directories or git sources |
| `include_logs`, `exclude_logs` | `--agent-include-logs`, `--agent-exclude-logs` (hidden) | filter downloaded agent logs; **no effect on local Docker**, where the log directory is bind-mounted **[C]** `trial/trial.py:836-845` |
| `resume_trajectory`, `load_trajectory` | `--resume-trajectory`, `--load-trajectory` | session reuse |

Job-level flags that affect agents: `--effort X` (writes `kwargs.reasoning_effort`),
`--skip-credential-checks`, `--timeout-multiplier`, `--agent-timeout-multiplier`,
`--agent-setup-timeout-multiplier`, `-n/--n-concurrent`, `--max-retries`,
`--retry-include`, `--retry-exclude`, `--env-file`, `--debug`.
**[R]** `harbor run --help` (`.scratch/h3/run_help.txt`); **[C]** `cli/jobs.py:606-778`,
`1676-1748`.

### 6.2 Parsing rules

- `--ak key=value`: the value is parsed as JSON; `True`/`False`/`None` are also
  accepted; anything else stays a string **[C]** `cli/utils.py:167-207`.
  `--ak max_turns=50` gives an integer, `--ak 'model_info={"a": 1}'` a dict.
- `--ae KEY=VALUE`: always a string **[C]** `cli/utils.py:210-232`. A value of the
  exact form `${VAR}` or `${VAR:-default}` is resolved from the Harbor process
  environment when the agent is created; an unset variable without default is an
  error **[C]** `utils/env.py:162-198`.
- CLI agent flags are applied to **every** agent entry of a loaded config, and
  `--agent` replaces the config's agent list **[C]** `cli/jobs.py:1676-1734`.
- `model_api_key_name` inside `kwargs` is rejected; it is a top-level field
  **[C]** `agents/factory.py:36-40`.
- Kwargs are validated per agent at preflight: unknown names and bad values abort
  the job before any trial **[R]** `cc_auth_cases.py` A7, A8.

Verified mapping **[R]** `bash .scratch/h3/print_config.sh` (with `-a nop`):

```json
{"name": "nop", "model_name": "anthropic/claude-opus-5-5",
 "base_url": "http://localhost:8000/v1", "model_api_key_name": "CB_EXPERIMENT_KEY",
 "model_api_format": "anthropic_messages", "n_concurrent": 2,
 "kwargs": {"version": "2.1.100", "max_turns": 50, "disable_web_search": true,
            "model_info": {"max_input_tokens": 32768, "max_output_tokens": 8192},
            "reasoning_effort": "high"},
 "env": {"FOO": "bar", "TEMPLATED_KEY": "${CB_EXPERIMENT_KEY}"}}
```

### 6.3 Config files

`-c/--config file.yaml` (YAML or JSON, repeatable, later files override earlier
ones, lists append) **[R]** `harbor run --help`. A config validated here
**[R]** `python .scratch/h3/validate_example.py .scratch/h3/example_job.yaml`:

```yaml
n_concurrent_trials: 4
retry:
  max_retries: 2
  include_exceptions: [ApiRateLimitError, ApiOverloadedError, ApiInternalServerError,
                       ApiConnectionClosedError, ApiResponseStalledError,
                       UnknownApiError, NetworkConnectionError]
  wait_multiplier: 2.0
  min_wait_sec: 30
  max_wait_sec: 300
agents:
  - name: claude-code
    model_name: anthropic/claude-opus-5-5
    model_api_key_name: CB_EXPERIMENT_KEY     # variable NAME, never the key
    n_concurrent: 2
    kwargs:
      version: "2.1.100"                      # example value; choose and pin a real one
      reasoning_effort: high
      disable_web_search: true
    env:
      CLAUDE_CODE_OAUTH_TOKEN: ""
      ANTHROPIC_AUTH_TOKEN: ""
tasks:
  - path: tasks/<some-task>
```

With `CB_EXPERIMENT_KEY` unset its preflight fails; with it set preflight passes.

### 6.4 Inspecting without running

| Command | What it does | Network |
|---|---|---|
| `harbor agent schema <name> [--json]` | kwargs an agent accepts | none |
| `harbor agent auth <name> [--json]` | key and URL variable names, static | none |
| `harbor run ... --print-config` | prints the resolved job config and returns before preflight **[C]** `cli/jobs.py:2181-2191` | none |
| `harbor run ... --dry-run` | validates config and tasks, runs preflight, prints an "agent auth resolution" table showing which variable supplied the key, **with the last four characters of each candidate key** **[C]** `cli/jobs.py:2233-2276`, `cli/agent_auth_resolution.py:75-110`, `agents/agent_auth_resolution.py:1054-1057` | LiteLLM price-table fetch if a model is named (8.3) |
| `harbor job schema`, `harbor job init` | JSON Schema of the job config; scaffold a config | none |

Sample of the dry-run table, produced by calling the same function directly with
fake values **[R]** `cc_auth_cases.py` part B:

```text
API key precedence  1. --api-key-name CB_EXPERIMENT_KEY - selected (********1111)
                    2. --ae ANTHROPIC_API_KEY - not set
                    3. --ae ANTHROPIC_AUTH_TOKEN - not set
                    4. ambient ANTHROPIC_API_KEY - not selected (********0000)
                    5. ambient ANTHROPIC_AUTH_TOKEN - not set
```

### 6.5 Environment files

- `harbor run` loads `./.env.local` from the current directory if it exists, with
  lowest priority (`override=False`) **[C]** `cli/jobs.py:1593-1604`. There is no
  such file in the repository root today **[R]**. Do not create one for secrets.
- `--env-file PATH` is loaded into the Harbor process environment with
  `override=True`, so it beats the shell **[C]** `cli/jobs.py:1606-1610`; **[R]**
  `print_config.sh` part 5.
- `harbor job resume` has no `--env-file` and does not load `.env.local`
  **[R]** grep of `cli/jobs.py` (the option exists only on `start`). A resumed job
  needs its key variable in the process environment.
- Separate from all of this: if a task's `task.toml` uses `${VAR}` in
  `[environment].env`, `[verifier].env` or `[solution].env`, `harbor run` lists
  those host variables and asks for confirmation unless `--yes` is given
  **[C]** `cli/jobs.py:153-316`.

---

## 7. Secrets: from the host environment to the container (f)

### 7.1 The path of an API key (`claude-code`, local Docker)

1. **Harbor process environment.** From the shell, `./.env.local`, or
   `--env-file`.
2. **Selection** (4.7). The value is held in memory in the agent object.
3. **Each agent command** is started as a host process
   `docker compose ... exec -e ANTHROPIC_API_KEY=<value> ... main bash -c "<command>"`
   **[C]** `environments/docker/docker.py:1462-1464`. The mechanism was observed
   for another variable in the oracle trial **[R]** `netprobe.sh`. The value is
   therefore in the argument list of that host process for the duration of the
   agent run, visible to anything that can list processes on the host.
4. **In the container** it is in the environment of `claude` and of every process
   Claude Code starts (its Bash tool included) **[I]**. The vendor documents
   `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` "to strip credentials from the
   environments of the subprocesses Claude Code starts" **[D]** env-vars; it can
   be set with `--ae` and was not tested **[U]**.
5. **Back to the host.** `/logs/agent`, `/logs/verifier` and `/logs/artifacts` are
   bind mounts of `<trial>/agent`, `<trial>/verifier` and
   `<trial>/artifacts/logs/artifacts` **[C]** `trial/trial.py:2108-2142`. Whatever
   the agent prints or writes there lands in the job directory.
6. **Scrub.** At the end of each trial Harbor rewrites files in the trial
   directory (7.3).

For `terminus-2` steps 3 and 4 do not happen: the key stays in the Harbor process
(5.1). Passing a key to `terminus-2` with `--ae` would put it into the container's
tmux session **[C]** `agents/terminus_2/tmux_session.py:400-413`; do not.

Harbor never mounts the host's `~/.claude` or any other credential store; the
three bind mounts above are the only automatic ones.

### 7.2 What Harbor itself writes

The agent configuration is serialised into five files: job `config.json` and
`lock.json`, trial `config.json`, `lock.json` and `result.json` (which embeds the
config) **[C]** `job.py:1134-1136`, `trial/trial.py:1216-1246`,
`models/job/lock.py:176-199`.

| Where the secret was put | What those files contain | Evidence |
|---|---|---|
| Host environment, selected implicitly | nothing | **[R]** stub S1 serialisation |
| Host environment, selected with `--api-key-name VAR` | the name `VAR` only | **[R]** stub S3 |
| `--ae NAME=${VAR}` | the template `${VAR}` unchanged | **[R]** `print_config.sh` 5 |
| `--ae NAME=<literal>`, `NAME` matches `KEY\|SECRET\|TOKEN\|PASSWORD\|CREDENTIAL\|AUTH` | `${NAME}` if the host variable `NAME` has the same value, otherwise first 4 + `****` + last 3 characters | **[R]** `print_config.sh` 2, 3; **[C]** `utils/env.py:7-9`, `60-63`, `120-143` |
| `--ae NAME=<literal>`, other name | **the literal** | **[R]** `print_config.sh` 4 |
| `--ak ...` (any kwarg, e.g. `llm_kwargs={"api_key": ...}`) | **the literal**; for `terminus-2` also in `agent/trajectory.json` (`agent.extra.llm_kwargs`) | **[R]** `print_config.sh` 4, `t2_stub_run.py` T6; **[C]** `terminus_2.py:2140-2141` |

`job.log` records, at debug level, which variable name supplied the key and where
it was injected, never the value **[C]** `job.py:1065-1105`.

Environment-level variables (`[environment].env` in `task.toml`, `environment.env`
in the job config) are written in clear to a temporary
`docker-compose-environment.json` under the system temp directory for the life of
the trial and become part of the container's configuration
**[C]** `environments/docker/docker.py:613-618`,
`environments/docker/__init__.py:20-25`; the temp path was observed **[R]**
`netprobe.sh`. Never put an API key there.

### 7.3 Redaction: what the scrubber does and does not do

`Trial._scrub_jobs_dir` runs when the trial finishes, before hooks and again at
the very end **[C]** `trial/trial.py:609-643`, `672-681`, `1267-1357`. It builds a
set of secret strings and replaces each exact occurrence with `[REDACTED]` in
every file under the **trial** directory that is not a symlink, has no NUL byte in
its first 8192 bytes and decodes as UTF-8 **[C]** `utils/redaction.py:16-31`.

The set contains: the selected model key of **in-container agents only**; the
value of the variable named by `--api-key-name` (any agent); values of
`--ae` / verifier env entries whose **name** matches the sensitive pattern;
credentials resolved for MCP headers. Values that look like booleans are dropped.

Measured by calling the real function on a seeded directory with fake secrets
**[R]** `LITELLM_LOCAL_MODEL_COST_MAP=True python .scratch/h3/scrub_probe.py`:

| Seeded content | `claude-code` + `--api-key-name` | `claude-code`, key ambient | `terminus-2`, key ambient | `terminus-2` + `--api-key-name` |
|---|---|---|---|---|
| full key in `agent/claude-code.txt`, a `.jsonl`, `trial.log`, `exception.txt` | redacted | redacted | **not redacted** | redacted |
| developer OAuth token (ambient) | **not redacted** | **not redacted** | not redacted | not redacted |
| same token passed as `--ae CLAUDE_CODE_OAUTH_TOKEN=${...}` | redacted | | | |
| last 20 characters of the key | not redacted | not redacted | not redacted | not redacted |
| base64 of the key | not redacted | not redacted | not redacted | not redacted |
| key inside a binary file | not redacted | not redacted | not redacted | not redacted |
| a different key placed in agent kwargs | not redacted | not redacted | not redacted | not redacted |

Not covered at all: **job-level files** (`<job>/job.log`, `config.json`,
`lock.json`, `result.json`), because only the trial directory is walked.
`job.log` receives every trial's debug lines **[R]** (the oracle job's `job.log`
repeated the trial log lines), including, for a failed in-container command, an
exception message with up to 1000 characters each of the command's stdout and
stderr **[C]** `agents/installed/base.py:977-990`, `1012-1017`,
`trial/trial.py:630`.

Retried attempts' directories are deleted before the retry
**[C]** `trial/queue.py:203`.

### 7.4 Exactly which files could contain a key

Assuming the recommended setup (key in the host environment, selected with
`--api-key-name`, nothing secret in `--ak` or in non-sensitive `--ae` names):

- **Cannot, by construction:** job and trial `config.json`, `lock.json`; the
  config part of `result.json`. **[R]**
- **Only if the agent or a tool printed or wrote the key, and then only in a form
  the scrubber misses** (partial, encoded, binary file, non-UTF-8):
  `<trial>/agent/claude-code.txt`, `<trial>/agent/sessions/**`,
  `<trial>/agent/trajectory.json`, `<trial>/artifacts/**`, `<trial>/verifier/**`
  (if the agent left it in a file the tests print), `<trial>/trial.log`,
  `<trial>/exception.txt`, `<trial>/result.json` (`exception_info`). **[I]**
- **Unscrubbed even for the exact key:** `<job>/job.log`, when a failing agent
  command's output tail contained it; and the terminal with `--debug`. **[I]** from
  7.3.
- **Outside the job directory:** the host process list during the run (7.1 step 3);
  shell history if a literal key was ever typed on a command line.

Whether Claude Code itself writes any key-derived data into its config directory
(which is inside the trial directory) when authenticated by environment variable
is **[U]**. The vendor says credentials live in `.credentials.json` under
`CLAUDE_CONFIG_DIR` and that this file is managed "through `/login` and `/logout`"
**[D]** authentication, which suggests not, but it was not observed. First
authorised run: search the trial directory for the last 8 to 20 characters of the
key.

Anything left in a trial directory would be included in an upload (9).

---

## 8. Telemetry and other default network calls (g)

### 8.1 Harbor's telemetry

`telemetry.py` (1012 lines) was read in full.

- **Switch.** `HARBOR_TELEMETRY`, compared after strip and lower-case with
  `{"0","false","no","off","disabled"}` **[C]** `telemetry.py:40-45`, `479-480`.
  Anything else, including unset and empty, means enabled **[R]**
  `python .scratch/h3/misc_checks.py`:

  ```text
  None -> disabled=False   '' -> disabled=False   '0' -> True   'false' -> True
  'no' -> True   'off' -> True   'disabled' -> True   ' OFF ' -> True
  '1' -> False   'true' -> False   'none' -> False   'n' -> False
  ```

  The check is the first statement of every capture function
  **[C]** `telemetry.py:321-322`, `345-346`, `366-367`; when disabled nothing is
  built, no install id is created and no helper process is started.
- **Destination.** `POST https://us.i.posthog.com/i/v0/e/` with a PostHog project
  key embedded in the source **[C]** `telemetry.py:42-43`, `422-434`.
- **How.** A detached child `python -c <script>` receives the payload on stdin and
  calls `requests.post(..., timeout=10)`; if it fails the event is lost
  **[C]** `telemetry.py:395-462`.
- **Identity.** `distinct_id` is a random UUID created on first send and stored in
  `~/.config/harbor/telemetry_id` **[C]** `telemetry.py:500-536`. PostHog person
  profiles and GeoIP are disabled in the payload **[C]** `telemetry.py:75-79`.
  Only allow-listed property names are sent **[C]** `telemetry.py:465-476`.
- **When.**
  - `harbor.command_finished`: when any `harbor ...` CLI invocation ends
    **[C]** `cli/main.py:57-81`.
  - `harbor.job_finished`: at the end of `Job.run()`, on success and on failure
    **[C]** `job.py:1244`, `1254`.
- **`command_finished` fields (17)** **[C]** `telemetry.py:163-183`: `schema`,
  `job_ids`, `harbor_version`, `install_source`, `python_version`, `os`, `arch`,
  `ci`, `launch_source`, `invoked_by`, `command`, `command_path`,
  `command_flags` (names of recognised flags only, never values), `status`,
  `duration_seconds`, `exit_code`, `exception_type`.
- **`job_finished` fields (75)** **[C]** `telemetry.py:82-160`: `schema`, `job_id`,
  `harbor_version`, `install_source`, `python_version`, `os`, `arch`, `ci`,
  `launch_source`, `invoked_by`, `is_resuming`, `task_count`, `n_total_trials`,
  `n_samples`, `n_concurrent_trials`, `max_retries`, `install_only`,
  `verification_disabled`, `environment_type`, `uses_custom_environment`,
  `cpu_enforcement_policy`, `memory_enforcement_policy`, `override_cpus`,
  `override_memory_mb`, `override_storage_mb`, `override_gpus`, `gpu_requested`,
  `tpu_requested`, `agent_count`, **`agent_names`**, **`model_providers`**,
  **`model_names`**, `uses_mcp`, `uses_skills`, `uses_user_agent`,
  `user_agent_name`, `user_agent_model_provider`, `user_agent_model_name`,
  `bridge_kind`, `uses_custom_user_persona`, `uses_custom_user_prompt_template`,
  `uses_custom_bridge_prompt`, `uses_bridge_kwargs`, `dataset_source_types`,
  `harbor_dataset_refs`, `harbor_package_task_refs`, `public_repo_refs`,
  `uses_custom_registry_url`, `uses_registry_path`, `uses_custom_verifier`,
  `uses_custom_metrics`, `has_artifacts`, `has_extra_instructions`,
  `multi_step_task_count`, `separate_verifier_task_count`, `network_modes`,
  `status`, `duration_seconds`, `completed_trials`, `errored_trials`,
  `cancelled_trials`, `pending_trials`, `running_trials`, `n_retries`,
  `exception_types`, **`input_tokens`**, **`cache_tokens`**, **`output_tokens`**,
  **`cost_usd`**, five `trial_duration_*_seconds` statistics, **`reward_mean`**.
- **What is not in it:** local paths, local task or dataset names, prompts,
  transcripts, kwargs, environment values. A custom `module:Class` agent is
  reported as `custom` **[C]** `telemetry.py:592-601`. Model names are sent as
  typed after the first `/` **[C]** `telemetry.py:641-650`.
- **`invoked_by`** reports which AI coding tool launched Harbor by testing for
  marker variables such as `CLAUDECODE` **[C]** `telemetry.py:51-67`, `492-497`.
- **Extra request when enabled.** For `--repo` datasets and git tasks Harbor makes
  an unauthenticated `GET https://<host>/<org>/<name>.git/info/refs?service=git-upload-pack`
  to decide whether the repository is public before naming it
  **[C]** `telemetry.py:726-806`.
- `harbor serve` has its own telemetry to the same PostHog project, gated by the
  same variable **[C]** `server/telemetry.py:374`, `548-549`, `590`, `731`.

State here **[R]**: `HARBOR_TELEMETRY=0` via `scripts/env.sh`;
`~/.config/harbor/telemetry_id` does not exist (it is created on the first send
attempt), consistent with no event ever having been sent from this account;
during a real oracle job the Harbor process started no sender process.

### 8.2 Measured: host-side activity of a local job

A real `oracle` job was run with a CPython audit hook recording every
`socket.connect`, DNS lookup and child-process start in the Harbor process
**[R]** `bash .scratch/h3/netprobe.sh` (log `.scratch/h3/netprobe_oracle.jsonl`):

- socket connections: **0**; DNS lookups: **0**;
- LiteLLM imported: **no**;
- 23 child processes: `docker info` (2), `git rev-parse`, `git describe`,
  `docker compose build`, `docker inspect`, `docker compose up`,
  `docker compose exec` (7), `docker compose cp` (7), `docker compose down` (2).

Limits of the method: the hook sees Python-level sockets only (not native code,
not what the `docker` CLI or the Docker daemon do). The daemon may pull base
images; the task here used an image already present locally.

Teardown is `docker compose down --rmi local --volumes --remove-orphans`
**[C]** `environments/docker/docker.py:1256`; no container, network or image was
left behind **[R]**.

### 8.3 Other network calls

| Call | Trigger | Off switch |
|---|---|---|
| LiteLLM price table: `GET raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json` | any job, dry run or agent construction where a `--model` is parsed (LiteLLM is imported) **[R]** `netprobe_run.py` dry runs: `source: remote` by default, `source: local` with either switch; no import for `oracle` without a model | `LITELLM_LOCAL_MODEL_COST_MAP=True` or `LITELLM_OFFLINE_MODE=true` **[C]** `litellm/litellm_core_utils/get_model_cost_map.py:72-74` |
| LiteLLM: Anthropic beta-headers config, Hugging Face tokenizers for some model families | LiteLLM-based agents at call or token-count time **[C]** `litellm/anthropic_beta_headers_manager.py:140-156`, `litellm/utils.py:3343-3394` | `LITELLM_OFFLINE_MODE=true` (not tested with a live completion **[U]**) |
| OpenRouter endpoint price lookup | `claude-code` with an OpenRouter route pinned to one endpoint **[C]** `claude_code.py:1286-1368` | do not use that route |
| Harbor registry / package API, git clones | only for `-d` registry datasets, `-t` package tasks, `--repo`, git tasks, `--skill org/name`, `--config <URL>`, `acp:` agents **[C]** `models/registry.py:91`, `tasks/client.py`, `cli/config_sources.py:99` | use local `-p` paths |
| In the container: `downloads.claude.ai`, distribution package mirrors, npm | in-container agent setup (4.1) | bake the agent into the image, `skip_install` |
| In the container: the model provider | the agent | |

There is no update or version check and no other analytics SDK in the package
**[R]** grep for `pypi.org`, update-check strings and other telemetry vendors
found nothing. The first `harbor run` prints a one-time tip and records that in
`~/.cache/harbor/notifications.json`; this is local only
**[C]** `cli/notifications.py:36-47`. Job plugins run only when `--plugin` is
given **[C]** `cli/jobs.py:2181`, `2392-2394`.

---

## 9. `harbor auth`, `hub`, `upload`, `publish` (h)

All of these talk to the Harbor service (API `https://api.harborframework.com/functions/v1/api`,
web `https://hub.harborframework.com`, sign-in through a Supabase project)
**[C]** `constants.py:12-24`, `auth/constants.py:7-13`; **[R]**
`harbor_client.validation.DEFAULT_BASE_URL`.

**Credential model** **[C]** `auth/credentials.py:1-12`, `175-186`: one personal
API key `sk-harbor-...`, taken from the `HARBOR_API_KEY` environment variable or
from `~/.harbor/credentials.json` (written by `harbor auth login`, mode 0600).
Every command below calls `require_api_credential()` or creates its client with
`require_auth=True` and fails if neither exists **[C]** `api/client.py:30-33`,
`153-176`.

**State here [R]:** `HARBOR_API_KEY` is not set and `~/.harbor/` does not exist.
Uploads and publication cannot succeed from this account as it stands.

| Command | What it does | Source |
|---|---|---|
| `harbor auth login [--no-browser] [--callback-url]` | GitHub OAuth, then mints and stores a personal API key | `cli/auth.py:54-106`, `auth/flows.py:82-159` |
| `harbor auth logout` | revokes that key and deletes the file | `cli/auth.py:109-123` |
| `harbor auth status` | reports the credential state; contacts the service only if a credential exists | `cli/auth.py:126-170` |
| `harbor auth key list`, `key revoke`, `org list` | manage keys, list organisations | `cli/auth.py:173-417` |
| `harbor upload <job_dir>` | uploads a finished job. Per trial: `config.json`, `lock.json`, `result.json`, `analysis.md`, `agent/`, `user-agent/`, `verifier/`, `artifacts/`, `trial.log`, `exception.txt`; per job: `config.json`, `lock.json`, `result.json`, `analysis.md`, `job.log`. Visibility is private unless `--public`; `--share`, `--share-user`, `--org` widen access | `cli/upload.py:17-297`, `upload/uploader.py:76-112` |
| `harbor run --upload` (also `harbor job resume --upload`) | registers the job at start and uploads each trial as it finishes | `cli/jobs.py:1353-1360`, `2396-2409`, `cli/plugins/harbor_hub.py:55-121` |
| `harbor run --launch` | runs the job on Harbor's hosted service instead of locally. Its companion options send secrets there (`--one-off-secret NAME` "reads your environment"). Not examined further | `cli/jobs.py:1361-1368`, `2211-2231`; `harbor run --help` |
| `harbor run --server URL` | submits the job to a Harbor rollout server | `cli/jobs.py:1369-1377` |
| `harbor publish [paths...]` | publishes tasks and datasets as packages to the Harbor registry. **With no argument it uses the current directory**: a task, a dataset plus its tasks, or every immediate subdirectory containing `task.toml`. Private unless `--public`; `--share` | `cli/publish.py:27-165` |
| `harbor hub job ...` | `list show tasks trials shares compare status cancel download copy rename transfer delete` on hosted jobs | `cli/hub.py:2106-2122` |
| `harbor hub trial ...` | `show download retry cancel copy` | `cli/hub.py:2124-2131` |
| `harbor hub secrets ...` | `add list delete`: stores provider keys on the hosted service (`add` can read the value from a local environment variable) | `cli/secrets.py:58-322` |
| `harbor hub leaderboard ...` | create, show, export, update leaderboards and rows | `cli/hub_leaderboards.py:1469-1496` |
| `harbor job share <job_id>` | adds shares to an uploaded job | `cli/jobs.py:2746-2826` |
| `harbor job download`, `harbor trial download`, `harbor download` | download from the service | `cli/jobs.py`, `cli/download.py` |

Other ways data can leave the machine, all opt-in:

- Hidden `harbor run` flags `--export-traces --export-push --export-repo <org/name>`
  push a traces dataset to the Hugging Face Hub after the job
  **[C]** `cli/jobs.py:1268-1323`, `2458-2478`. Hidden commands `harbor traces export
  --push --repo ...` (also `--format otel --endpoint ...`) and `harbor sweeps ...
  --push --export-repo ...` do the same **[C]** `cli/traces.py:42-52`,
  `cli/sweeps.py:48-76`.
- `harbor trial handoff` copies a trial's Claude Code session into the *host*
  user's `~/.claude/projects/...` so it can be resumed with the local `claude`
  **[C]** `claude_code.py:460-486`. It touches the developer's own Claude Code
  state; do not use it on experiment data casually.

After every local job Harbor prints `Share results by running harbor upload <dir>`.
That is only a hint **[R]** oracle job output.

**To avoid accidental publication:** never run `harbor auth login` on the
experiment machine and keep `HARBOR_API_KEY` unset (then every command above fails
closed); never pass `--upload`, `--launch`, `--server`, `--public`, `--share`,
`--export-push`; never run `harbor publish` (remember its default path is `.`).

Unrelated but destructive: `harbor cache clean` removes Docker images matching
`alexgshaw/*`, `hb__*`, `sb__*` with `docker rmi -f` and deletes `~/.cache/harbor`
**[R]** `harbor cache --help`; **[C]** `cli/cache.py:56-138`.

---

## 10. Rate limits, 429 and overload handling (i)

Harbor has no rate limiter and never reads a `Retry-After` header. There are three
layers.

### 10.1 Inside the agent

**`claude-code`.** Harbor configures nothing. The vendor: "Claude Code retries
transient failures up to 10 times with exponential backoff before showing you an
error", covering server errors, overloaded responses, timeouts and "temporary 429
throttles" **[D]** `https://code.claude.com/docs/en/errors`;
`CLAUDE_CODE_MAX_RETRIES` overrides the count (default 10; "with an API key on an
Opus model, it stops at the third 529"); `CLAUDE_CODE_RETRY_WATCHDOG=1` "keeps
retrying 429 and 529 capacity errors past `CLAUDE_CODE_MAX_RETRIES`"; a
`--fallback-model` is switched to when the primary is overloaded **[D]** env-vars,
cli-reference. The backoff schedule itself was not found in the pages read.
All three can be set through Harbor (`--ae CLAUDE_CODE_MAX_RETRIES=...`,
`--ak fallback_model=...`). The fallback model must be the same backend
**[C]** `claude_code.py:395-414`, and using one changes which model produced the
result.

**`terminus-2`.** Two nested retry loops **[C]** `llms/lite_llm.py:275-291`,
`terminus_2.py:1197-1208`; **[R]** introspection of the decorators: `LiteLLM.call`
makes up to 3 attempts with 4 s waits (context-length, output-length and
authentication errors are not retried); `_query_llm` repeats that up to 3 times
with no wait. So at most 9 requests in roughly 24 s, then the LiteLLM exception
ends the trial. `litellm.num_retries` is unset.

### 10.2 Classification of a failed in-container agent

Only when the agent command exits non-zero, Harbor searches its output with a list
of regular expressions and raises the class of the last match
**[C]** `agents/installed/base.py:503-645`, `1006-1042`. For `claude-code` only the
terminal `result`/`error` stream-json events, non-JSON lines and stderr are
searched, so model text cannot trigger a match **[C]** `claude_code.py:686-709`.
With synthetic output **[R]** `misc_checks.py` part 4:

| Text in the terminal event | Exception |
|---|---|
| contains `rate_limit_error` / `rate limit` / `too many requests` | `ApiRateLimitError` |
| `API Error: Overloaded` | `ApiOverloadedError` |
| `API Error: Repeated 529 Overloaded errors` | `UnknownApiError` (the generic `API Error` rule) |
| `Your credit balance is too low` | `ApiUsageLimitError` |
| `Not logged in` | `AgentAuthenticationError` |
| an assistant message mentions "rate limit", terminal event is unrelated | `NonZeroAgentExitCodeError` |

The exact wording Claude Code emits, and whether it exits non-zero in each case,
is **[U]**. If it exits 0 Harbor records no exception at all.

### 10.3 Trial-level retries

**[C]** `trial/queue.py:83-88`, `172-218`, `models/job/config.py:298-328`,
`models/trial/error_policy.py:37-126`.

- **Off by default**: `retry.max_retries = 0` (`--max-retries N`).
- A retry reruns the **whole trial** in a fresh environment after deleting the
  failed attempt's directory. The trial keeps its concurrency slot while waiting.
- **Wait before attempt k** is `min(min_wait_sec x wait_multiplier^k, max_wait_sec)`
  with defaults 1.0, 1.0, 60.0, i.e. **always 1 second** **[R]** `misc_checks.py`:
  defaults `[1.0, 1.0, 1.0, ...]`; `wait_multiplier=2` gives `[1, 2, 4, 8, 16, 32]`;
  `2 / 15 / 300` gives `[15, 30, 60, 120, 240, 300]`. These three fields have no
  CLI flag.
- **What is retried** when `max_retries > 0` and nothing else is set: every
  exception type except a default exclusion list of 31 names. Retried: all
  `Api*Error` types above, `NetworkConnectionError`, LiteLLM's `RateLimitError`,
  `InternalServerError`, `ServiceUnavailableError`, `APIConnectionError`,
  `Timeout`, environment start failures, and **any unknown exception type**. Not
  retried: `AgentTimeoutError`, `NonZeroAgentExitCodeError`,
  `AgentAuthenticationError`, `ModelNotFoundError`, context and output length
  errors, verifier errors. **[R]** `misc_checks.py` part 3, `print_config.sh` 6.
- `ApiUsageLimitError` (exhausted credit) **is** retried by default, which only
  wastes time against the Anthropic API.
- `--retry-include A --retry-include B` restricts retries to those types and keeps
  the default exclusions. `--retry-exclude X` **replaces** the exclusion list with
  just `X`, making timeouts and plain non-zero exits retryable **[R]**
  `harbor run --print-config ... --retry-exclude ApiUsageLimitError` printed
  `"exclude_exceptions": ["ApiUsageLimitError"]`. Prefer `--retry-include`.
- Error policy also decides scoring: API-type errors have
  `has_valid_reward = false`; `AgentTimeoutError` and `NonZeroAgentExitCodeError`
  have `has_valid_reward = true` **[R]** `misc_checks.py` part 3. (The jobs/results
  document covers how that enters metrics.)
- Spend accounting: the job-level `stats` totals in the job `result.json` keep the
  usage of retried attempts ("job spend counts every attempt, because every
  attempt was billed") while per-trial `result.json` files describe the final
  attempt only **[C]** `models/job/result.py:176-183`, `241-260`. Summing trial
  files undercounts spend whenever `stats.n_retries > 0`.

### 10.4 What this means for concurrency

- `-n/--n-concurrent` (default 4) bounds whole trials, including image builds and
  verification. `--n-concurrent-agents K` / `agents[].n_concurrent` bounds only
  the agent-run phase, with a semaphore taken at agent start and released at agent
  end; agent entries share a pool only if they share `concurrency_group`
  **[C]** `models/job/config.py:556-563`, `models/trial/config.py:85-100`,
  `trial/queue.py:104-170`. For provider limits `n_concurrent` is the relevant
  knob; `-n` can stay higher so builds and verifiers overlap.
- Each `claude-code` trial is an independent client. Nothing coordinates them, so
  request and token rates add up across concurrent agent runs, plus subagents and
  background calls within each. **[I]**
- **Throttling is mostly invisible to Harbor.** Claude Code waits and retries
  internally, and that waiting consumes the task's agent timeout. Sustained 429s
  therefore tend to end as `AgentTimeoutError`, which is not retried and is scored
  as a valid result, rather than as `ApiRateLimitError`. Too much concurrency can
  depress scores without any error being reported. **[I]** from 4.5, 10.1, 10.3.
- Choosing N **[I]**: run a small pilot at `n_concurrent = 1`, take per-trial
  tokens and `agent_execution` duration from `result.json` (and the `result` line
  of `claude-code.txt`) to get peak input-tokens/min, output-tokens/min and
  requests/min for one trial, then keep `N x peak` comfortably below the
  experiment key's limits for that model, leaving room for cache-write-heavy first
  turns. After each batch, search `agent/claude-code.txt` for retry and 429/529
  messages and compare the timeout rate between low and high concurrency before
  trusting results from the higher setting.
- If trial retries are enabled for API errors, give them a real backoff in the
  config file (for example `wait_multiplier: 2`, `min_wait_sec: 30`,
  `max_wait_sec: 300`) and an include list, as in 6.3.
- `terminus-2` gives up after about 24 s of rate limiting (10.1), so it needs
  lower concurrency or trial-level retries more than `claude-code` does.

---

## 11. Recommendation: keeping an experiment key apart from the developer's own Claude Code login (j)

### 11.1 What the two things are

- The **developer's login** is a credential file or keychain entry owned by
  Claude Code (`~/.claude/.credentials.json` on Linux, or under
  `CLAUDE_CONFIG_DIR`) **[D]** authentication. Harbor never reads it and never
  mounts it (7.1). In a container Harbor sets `CLAUDE_CONFIG_DIR` to the trial's
  own directory.
- The only bridges between the developer's world and a Harbor run are
  **environment variables of the Harbor process** (4.7, 5.4) and the explicit
  `harbor trial handoff` command (9).

So separation is an environment-hygiene problem, and Harbor already provides the
fail-closed selector.

### 11.2 The setup

1. **A dedicated key under a non-standard name, in a file that is not loaded by
   default.** For example `.env.experiment` in the repository root (already
   ignored by the `.env.*` rule in `.gitignore`), mode 0600, one line:

   ```text
   CASCADEBENCH_ANTHROPIC_API_KEY=<the experiment key>
   ```

   Not `.env.local` (Harbor auto-loads it for every `harbor run` from that
   directory, 6.5), and not `ANTHROPIC_API_KEY` (every tool on the machine,
   including the developer's own Claude Code, treats that name as "use me").
   The name only has to be a valid identifier **[C]**
   `agents/agent_auth_resolution.py:608-612`; the one above is a suggestion. The
   tests and examples in this document used the shorter `CB_EXPERIMENT_KEY`.

2. **Select it by name in the job config**, never by value:
   `agents[].model_api_key_name: CASCADEBENCH_ANTHROPIC_API_KEY`
   (CLI: `--api-key-name CASCADEBENCH_ANTHROPIC_API_KEY`). Verified properties:
   - if the variable is absent the job aborts in preflight, for `claude-code` and
     `terminus-2` alike (**[R]** A1, T11): an unauthorised run cannot silently use
     the developer's key;
   - Harbor injects the value into the container as `ANTHROPIC_API_KEY`
     (**[R]** stub S3); only the variable *name* is persisted (7.2);
   - the scrubber knows the value for every agent type (7.3).

3. **Start authorised runs from a clean environment that contains the key file's
   variables and nothing of the developer's.** A launcher that does this was
   tested with fake values and a real `oracle` trial **[R]**
   `bash .scratch/h3/wrapper_test.sh`; inside it only `CB_EXPERIMENT_KEY`,
   `HARBOR_TELEMETRY`, `HOME`, `LANG`, `LITELLM_LOCAL_MODEL_COST_MAP`, `PATH`,
   `PWD`, `SHLVL`, `TERM` were visible although the calling shell exported a fake
   `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_BASE_URL`,
   `CLAUDE_CODE_EFFORT_LEVEL` and `HARBOR_API_KEY`; Docker still worked:

   ```bash
   #!/usr/bin/env bash
   # usage: with_experiment_env.sh <env-file> <command> [args...]
   set -euo pipefail
   env_file="$1"; shift
   [ -f "$env_file" ] || { echo "env file not found: $env_file" >&2; exit 2; }
   exec env -i \
     HOME="$HOME" PATH="$PATH" TERM="${TERM:-dumb}" LANG="${LANG:-C.UTF-8}" \
     HARBOR_TELEMETRY=0 LITELLM_LOCAL_MODEL_COST_MAP=True \
     bash -c 'set -a; . "$0"; set +a; exec "$@"' "$env_file" "$@"
   ```

   (Sketch kept at `.scratch/h3/with_experiment_env.sh`; it is not part of the
   repository. Source `scripts/env.sh` first so `PATH` contains the virtualenv.)
   Use it for `harbor run` and for `harbor job resume`.

   Why a launcher rather than `harbor run --env-file .env.experiment`:
   `--env-file` adds the key but does not *remove* a developer's ambient
   `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL` or
   Claude Code tuning variables, all of which Harbor acts on (4.3, 4.7), and it
   does not exist for `harbor job resume` (6.5).

4. **Belt and braces in the config** for the two credentials Harbor would forward
   even when the key is selected by name:
   `agents[].env: {CLAUDE_CODE_OAUTH_TOKEN: "", ANTHROPIC_AUTH_TOKEN: ""}`
   (**[R]** A5: both absent or empty in the container). Leave `base_url` unset
   rather than forcing `--base-url https://api.anthropic.com`: setting any base URL
   also re-points all of Claude Code's model aliases to the main model (4.6),
   which changes behaviour and cost.

5. **Never** put the key in `--ak`, in `--ae` under a name that does not look
   sensitive, in `environment.env`, in `task.toml`, or on a command line.

6. **Keep the publishing paths closed**: no `harbor auth login` on this machine,
   `HARBOR_API_KEY` unset (the launcher guarantees that), none of the flags in 9.

### 11.3 Checklist for the first authorised run

1. `harbor run -c <config> --dry-run` through the launcher: the auth table must
   show `--api-key-name CASCADEBENCH_ANTHROPIC_API_KEY - selected` with the
   expected last four characters, and every "ambient" row "not set".
2. `harbor run -c <config> --print-config`: no key material, `model_api_key_name`
   present, `kwargs.version` pinned.
3. Run a single trial. Then, in its directory:
   - search for the last 8, 12 and 20 characters of the key (7.4);
   - confirm `agent_result.metadata.cost_source` is `claude_code_estimate`;
   - compare `agent_result.n_output_tokens` with the sum of
     `modelUsage[*].outputTokens` in the last `result` line of
     `agent/claude-code.txt`, and `agent_result.cost_usd` with its
     `total_cost_usd` (4.9);
   - compare `agent_info.version` with `trajectory.json` `agent.version`;
   - list which models appear in `modelUsage`.
4. Confirm `~/.config/harbor/telemetry_id` still does not exist.

General practice, not derived from Harbor: create the experiment key in its own
workspace with a spend limit so it can be revoked and audited independently of
any developer key.

---

## 12. Not verified

Everything here would need a run that the current rules forbid, or a service that
was not available.

1. Any behaviour of Claude Code inside a container: what it writes into
   `sessions/` (including whether anything derived from the key), its exit status
   for error results, the exact error text for 429/529, whether an empty
   `ANTHROPIC_AUTH_TOKEN` or `ANTHROPIC_BASE_URL` is treated as unset.
2. Whether transcript `output_tokens` are final values or `message_start`
   placeholders (4.9).
3. That a Harbor timeout leaves `claude-code.txt` without a `result` line (the
   basis for "timeouts get a LiteLLM estimate").
4. The `--thinking-display` flag.
5. Telemetry transmission (kept off); its content is from the source only.
6. Any local model server: ports, reachability from a container
   (`host.docker.internal` under Docker Desktop on WSL2), Anthropic-endpoint
   completeness of llama.cpp server and vLLM, keyless OpenAI-compatible calls
   through LiteLLM.
7. Whether current Claude models accept `temperature` or a fixed thinking budget
   through `terminus-2`/LiteLLM, and how LiteLLM maps Anthropic cache tokens into
   `prompt_tokens` for `terminus-2`.
8. `LITELLM_OFFLINE_MODE=true` with a live completion; only its effect on the
   price table was observed.
9. `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` as a mitigation.
10. Live Anthropic list prices on 2026-12-05 (4.10).
11. Agents other than `oracle`, `nop`, `claude-code`, `terminus-2` beyond their
    docstrings and declared capabilities.
12. Harbor's own comments say its provider tables were "verified against LiteLLM
    1.105.0" (`llms/litellm_config.py:15`); the installed LiteLLM is 1.112.2.

---

## 13. Reproduction index

All commands are run as
`source scripts/env.sh && <command>` from the repository root. Scripts are in
`.scratch/h3/` (gitignored, so they may be absent in a fresh checkout); each
writes a `.txt` next to itself. Unless noted they need
`LITELLM_LOCAL_MODEL_COST_MAP=True` and touch neither network nor Docker.

| Script / command | Shows |
|---|---|
| `harbor agent list --json`, `harbor agent schema <name>`, `harbor agent auth <name>` | sections 2, 4.3, 5.1 (`agent_introspect.txt`) |
| `harbor run --help` | flag list (`run_help.txt`) |
| `agents_table.py` | per-agent kind, provider, capabilities; `terminus`/`terminus-1` not registered |
| `cc_stub_run.py` | `claude-code` setup and run commands and environments, scenarios S1 to S13 |
| `cc_auth_cases.py` | key-selection edge cases A1 to A9, dry-run auth table |
| `cc_cost_synth.py` | token and cost extraction on synthetic logs, cases A to E |
| `price_table_offline.py` | bundled LiteLLM prices for the four model IDs |
| `price_table_default.py` (no switch; fetches the public price file) | live LiteLLM table on the day |
| `t2_stub_run.py`, `t2_stub_run2.py` | `terminus-2` routing, request arguments, key and base-URL fallback, T1 to T14 |
| `print_config.sh` | CLI flags to job config; env redaction in serialised config |
| `validate_example.py example_job.yaml` | the example config in 6.3 |
| `scrub_probe.py` | what the end-of-trial scrubber removes |
| `misc_checks.py` | telemetry switch values, retry backoff, error policy, classification |
| `netprobe.sh` (real `oracle` trial; Docker) | host-side sockets and child processes of a local job |
| `netprobe_run.py <log> run --dry-run ... -a nop -m <model>` | LiteLLM import and price-table source with and without the switches |
| `with_experiment_env.sh`, `wrapper_test.sh` (real `oracle` trial; Docker) | the clean-environment launcher and its test |
| `anchors.sh` | line numbers behind the main `path:line` pointers |
| `pointer_check.py` (no switch needed) | resolves every `path:line` pointer of this document and prints its target line |
| `final_checks.sh` (no switch needed; lists Docker objects) | line endings, leftover containers, absence of telemetry id and Harbor credentials |
| `evidence_spot.sh` (no switch needed) | prints the recorded evidence lines behind the most relied-on claims from the `.txt` outputs |

Vendor pages read on 2026-12-05:
`https://code.claude.com/docs/en/env-vars`,
`https://code.claude.com/docs/en/cli-reference`,
`https://code.claude.com/docs/en/authentication`,
`https://code.claude.com/docs/en/errors` (first part only),
`https://code.claude.com/docs/en/agent-sdk/cost-tracking`,
`https://docs.ollama.com/api/anthropic-compatibility`,
and the installer script `https://downloads.claude.ai/claude-code-releases/bootstrap.sh`.
