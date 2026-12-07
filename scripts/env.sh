# Source this file; do not execute it:   source scripts/env.sh
#
# Project-local shell environment. Nothing here touches ~/.bashrc or any
# system-wide configuration.

# uv is installed per-user in ~/.local/bin and is not on PATH in non-login shells.
case ":${PATH}:" in
  *":${HOME}/.local/bin:"*) ;;
  *) export PATH="${HOME}/.local/bin:${PATH}" ;;
esac

# Harbor sends usage telemetry (agent names, model names, dataset refs, counts)
# to PostHog unless told not to. Keep everything about this project local.
export HARBOR_TELEMETRY=0

# Whenever a model is named, Harbor imports LiteLLM, which by default fetches its
# price table from GitHub at import time. Use the copy bundled with the locked
# LiteLLM version instead: no network call, and cost estimates stay reproducible.
export LITELLM_LOCAL_MODEL_COST_MAP=True

CASCADEBENCH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export CASCADEBENCH_ROOT

# Put the project virtualenv first so `python`, `pytest`, `harbor`, and `cb`
# resolve to the pinned, locked versions.
if [ -d "${CASCADEBENCH_ROOT}/.venv/bin" ]; then
  case ":${PATH}:" in
    *":${CASCADEBENCH_ROOT}/.venv/bin:"*) ;;
    *) export PATH="${CASCADEBENCH_ROOT}/.venv/bin:${PATH}" ;;
  esac
fi
