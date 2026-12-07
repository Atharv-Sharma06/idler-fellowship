#!/bin/bash
# Negative control for tasks/smoke/hello-smoke (gate T04a): the output file
# exists but is empty. Must score below 1; kills a verifier that only checks
# that the file exists.
set -euo pipefail
: > /app/hello.txt
