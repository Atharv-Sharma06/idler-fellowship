#!/usr/bin/env bash
# Hardware and software diagnostics: loads the project environment, then runs
# `python -m cascadebench.hardware` with whatever arguments were given.
#
#   scripts/diagnose.sh                       print the report
#   scripts/diagnose.sh --markdown docs/HARDWARE.md --json .scratch/hw/hardware.json --quiet
#   scripts/diagnose.sh --help                all options
#
# Exit status is 1 when any finding is "fail" and 2 for a usage or output error.
set -euo pipefail

# Resolve symbolic links first, so the script also works through a link to it.
# shellcheck source=scripts/env.sh
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/env.sh"

exec python -m cascadebench.hardware "$@"
