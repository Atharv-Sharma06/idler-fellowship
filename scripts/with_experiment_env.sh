#!/usr/bin/env bash
# Run a command (normally `harbor run ...` or `harbor job resume ...`) in a clean
# environment, the same one cascadebench.harbor.run_job builds for Harbor.
#
# usage: scripts/with_experiment_env.sh --tmpdir DIR (--env-file FILE [--allow NAME]... | --no-secrets)
#                                       [--] COMMAND [ARGS...]
#
# The child environment contains ONLY:
#   HOME, PATH, LANG (default C.UTF-8), TERM (default dumb)   copied from this shell
#   every DOCKER_* variable that is set, except credential-like copied from this shell
#     names (*KEY*, *TOKEN*, *PASSWORD*, ...)
#   TMPDIR=DIR                                                 never /tmp (a shared RAM disk here)
#   HARBOR_TELEMETRY=0, LITELLM_LOCAL_MODEL_COST_MAP=True
#   the variables of FILE named with --allow (paid runs only; an allow-list: every other
#     variable of FILE is ignored with a warning naming it, and a NAME that FILE does not
#     define is an error)
# Nothing else is inherited: a developer's ANTHROPIC_API_KEY, CLAUDE_CODE_OAUTH_TOKEN,
# ANTHROPIC_BASE_URL, OPENAI_BASE_URL, HARBOR_API_KEY, Claude Code tuning variables,
# PYTHONPATH, LD_PRELOAD ... never reach Harbor.
#
# FILE may hold only literal NAME=value lines (optional `export`, '#' comments, plain,
# 'single-quoted' or "double-quoted" values without $, backquotes or backslashes).
# Names that Harbor or Claude Code read implicitly are refused; keep the experiment key
# under a project-specific name (e.g. CASCADEBENCH_ANTHROPIC_API_KEY), pass it with
# --allow and select it with Harbor's --api-key-name / agents[].model_api_key_name. See
# docs/RUNNER.md and docs/harbor/agents.md section 11.
#
# Source scripts/env.sh first so that PATH contains the project virtualenv.
set -euo pipefail

usage() {
  echo "usage: $0 --tmpdir DIR (--env-file FILE [--allow NAME]... | --no-secrets) [--] COMMAND [ARGS...]" >&2
  exit 2
}

tmpdir=""
env_file=""
no_secrets=0
allow=" "
while [ $# -gt 0 ]; do
  case "$1" in
    --tmpdir) [ $# -ge 2 ] || usage; tmpdir="$2"; shift 2 ;;
    --env-file) [ $# -ge 2 ] || usage; env_file="$2"; shift 2 ;;
    --allow)
      [ $# -ge 2 ] || usage
      [[ "$2" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || { echo "--allow needs a variable name, got: $2" >&2; exit 2; }
      allow="${allow}$2 "; shift 2 ;;
    --no-secrets) no_secrets=1; shift ;;
    --) shift; break ;;
    -*) usage ;;
    *) break ;;
  esac
done
[ $# -ge 1 ] || usage
[ -n "$tmpdir" ] || { echo "--tmpdir is required (Harbor must not use the shared /tmp)" >&2; exit 2; }
if [ -n "$env_file" ] && [ "$no_secrets" -eq 1 ]; then usage; fi
if [ -z "$env_file" ] && [ "$no_secrets" -eq 0 ]; then usage; fi
if [ -z "$env_file" ] && [ "$allow" != " " ]; then usage; fi
mkdir -p "$tmpdir"
tmpdir="$(cd "$tmpdir" && pwd)"

# Keep this list identical to FORBIDDEN_ENV_FILE_NAMES in src/cascadebench/harbor/env.py.
forbidden=" HOME PATH LANG TERM TMPDIR HARBOR_TELEMETRY LITELLM_LOCAL_MODEL_COST_MAP \
ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL ANTHROPIC_API_BASE \
CLAUDE_CODE_OAUTH_TOKEN CLAUDE_FORCE_OAUTH OPENAI_API_KEY OPENAI_BASE_URL OPENAI_API_BASE \
HARBOR_API_KEY AWS_BEARER_TOKEN_BEDROCK CLAUDE_CODE_USE_BEDROCK AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY \
AWS_SESSION_TOKEN AWS_PROFILE AWS_REGION ANTHROPIC_SMALL_FAST_MODEL_AWS_REGION CLAUDE_CODE_USE_VERTEX \
ANTHROPIC_VERTEX_PROJECT_ID CLOUD_ML_REGION GOOGLE_APPLICATION_CREDENTIALS GOOGLE_CLOUD_PROJECT \
GOOGLE_CLOUD_LOCATION GOOGLE_GENAI_USE_VERTEXAI VERTEXAI_PROJECT VERTEXAI_LOCATION \
CLAUDE_CODE_EFFORT_LEVEL CLAUDE_CODE_MAX_TURNS MAX_THINKING_TOKENS \
CLAUDE_CODE_MAX_OUTPUT_TOKENS CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING PYTHONPATH PYTHONSTARTUP \
PYTHONHOME LD_PRELOAD LD_LIBRARY_PATH MAIN_IMAGE_NAME CONTEXT_DIR PREBUILT_IMAGE_NAME CPUS MEMORY \
EGRESS_CONTROL_SIDECAR_IMAGE_NAME EGRESS_CONTROL_INITIAL_NETWORK_MODE \
EGRESS_CONTROL_INITIAL_ALLOWED_HOSTS "

assignments=(
  "HOME=${HOME}"
  "PATH=${PATH}"
  "LANG=${LANG:-C.UTF-8}"
  "TERM=${TERM:-dumb}"
)
while IFS= read -r name; do
  assignments+=("${name}=${!name}")
done < <(compgen -e | grep '^DOCKER_' | grep -Eiv 'KEY|SECRET|TOKEN|PASSWORD|PASSPHRASE|CREDENTIAL|AUTH' || true)
assignments+=("TMPDIR=${tmpdir}" "HARBOR_TELEMETRY=0" "LITELLM_LOCAL_MODEL_COST_MAP=True")

if [ -n "$env_file" ]; then
  [ -f "$env_file" ] || { echo "env file not found: $env_file" >&2; exit 2; }
  declare -A seen=()
  ignored=()
  lineno=0
  while IFS= read -r line || [ -n "$line" ]; do
    lineno=$((lineno + 1))
    stripped="${line#"${line%%[![:space:]]*}"}"
    stripped="${stripped%"${stripped##*[![:space:]]}"}"
    [ -z "$stripped" ] && continue
    [ "${stripped:0:1}" = "#" ] && continue
    stripped="${stripped#export }"
    if [[ ! "$stripped" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
      echo "$env_file:$lineno: expected NAME=value" >&2; exit 2
    fi
    name="${BASH_REMATCH[1]}"
    raw="${BASH_REMATCH[2]}"
    if [[ "$forbidden" == *" $name "* ]] || [[ "$name" == DOCKER_* ]]; then
      echo "$env_file:$lineno: $name may not be set in an experiment env file" >&2; exit 2
    fi
    [ -z "${seen[$name]+x}" ] || { echo "$env_file:$lineno: $name is defined twice" >&2; exit 2; }
    seen[$name]=1
    if [[ "$raw" =~ ^\'([^\']*)\'$ ]]; then
      value="${BASH_REMATCH[1]}"
    elif [[ "$raw" =~ ^\"([^\"\$\`\\]*)\"$ ]]; then
      value="${BASH_REMATCH[1]}"
    elif [[ "$raw" =~ ^[^[:space:]\"\'\`\$\\\;\&\|\<\>\(\)\#]*$ ]]; then
      value="$raw"
    else
      echo "$env_file:$lineno: value of $name must be plain or quoted without expansions" >&2; exit 2
    fi
    if [[ "$allow" == *" $name "* ]]; then
      assignments+=("${name}=${value}")
    else
      ignored+=("$name")
    fi
  done < "$env_file"
  for name in $allow; do
    [ -n "${seen[$name]+x}" ] || { echo "--allow $name: $env_file does not define it" >&2; exit 2; }
  done
  if [ "${#ignored[@]}" -gt 0 ]; then
    echo "warning: ignoring ${#ignored[@]} variable(s) of $env_file that are not allow-listed (--allow): ${ignored[*]}" >&2
  fi
fi

# Hand over the environment without putting any value on a command line (`env -i NAME=value`
# would show the key in /proc/<pid>/cmdline and in exec audit logs): drop the export flag of
# everything this shell inherited, export the assignments with the builtin, and let env remove
# the SHLVL that bash adds.
while IFS= read -r name; do
  export -n "$name" 2>/dev/null || true
done < <(compgen -e)
while IFS= read -r name; do
  export -n -f "$name" 2>/dev/null || true
done < <(compgen -A function)
for assignment in "${assignments[@]}"; do
  export "$assignment"
done
exec env -u SHLVL "$@"
