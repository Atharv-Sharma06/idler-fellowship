#!/bin/bash
# Negative control for tasks/smoke/hello-smoke (gate T04a): an output of the
# right shape and length class with the wrong text. Must score below 1.
# Kept outside the task directory on purpose; never shipped with the task.
set -euo pipefail
printf 'Hello, World!\n' > /app/hello.txt
