#!/bin/bash
# Negative control for tasks/smoke/hello-smoke (gate T04a): a partial answer,
# the right text without the required trailing newline (14 of 15 bytes).
# Must score below 1: the instruction asks for the newline explicitly.
set -euo pipefail
printf 'Hello, Harbor!' > /app/hello.txt
