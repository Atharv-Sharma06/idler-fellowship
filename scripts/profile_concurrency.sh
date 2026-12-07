#!/usr/bin/env bash
# Concurrency sweep for this workstation (docs/PROFILING.md).
#
# Runs every concurrency level as its own Harbor job (oracle agent only, so it
# costs nothing) on the synthetic load tasks in tasks/profiling, samples CPU,
# memory, swap, disk, Docker and GPU while each job runs, and writes
# summary.md and summary.json with a recommended concurrency level.
#
#   scripts/profile_concurrency.sh                 the full sweep with the defaults below
#   scripts/profile_concurrency.sh --dry-plan      print the job plan and exit
#   scripts/profile_concurrency.sh --levels 1,2 --trials-per-level 2 --repeats 1 \
#       --tasks tasks/smoke/hello-smoke --non-representative --no-require-quiet
#
# Defaults (each can be overridden by an environment variable, or by appending
# the corresponding option, since a later option wins):
#   PROFILE_TASKS         tasks/profiling            task directories or directories of tasks
#   PROFILE_LEVELS        1,2,4,6,8,12               concurrency levels
#   PROFILE_TRIALS        24                         trials per job (multiple of the number of tasks)
#   PROFILE_REPEATS       3                          jobs per level
#   PROFILE_RESULTS_ROOT  .scratch/prof/sweeps       results go to <root>/<sweep id>
#   PROFILE_SWEEP_ID      current UTC time           reuse an id to resume an interrupted sweep
#
# By default the sweep refuses to start when containers are already running or
# the load average is above 2 (--require-quiet): numbers taken while other work
# runs are contaminated. Every other option: python -m cascadebench.profiling sweep --help
set -euo pipefail

# shellcheck source=scripts/env.sh
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/env.sh"
cd "${CASCADEBENCH_ROOT}"

sweep_id="${PROFILE_SWEEP_ID:-$(date -u +%Y%m%dT%H%M%SZ)}"
results_root="${PROFILE_RESULTS_ROOT:-.scratch/prof/sweeps}"
case "${results_root}" in
  /*) ;;
  *) results_root="${CASCADEBENCH_ROOT}/${results_root}" ;;
esac
read -r -a tasks <<< "${PROFILE_TASKS:-tasks/profiling}"

# Keep every temporary file of this process tree off the shared /tmp tmpfs.
export TMPDIR="${results_root}/${sweep_id}/tmp"
mkdir -p "${TMPDIR}"

exec python -m cascadebench.profiling sweep \
  --tasks "${tasks[@]}" \
  --agent oracle \
  --levels "${PROFILE_LEVELS:-1,2,4,6,8,12}" \
  --trials-per-level "${PROFILE_TRIALS:-24}" \
  --repeats "${PROFILE_REPEATS:-3}" \
  --sweep-id "${sweep_id}" \
  --results-dir "${results_root}/${sweep_id}" \
  --require-quiet \
  "$@"
