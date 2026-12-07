#!/bin/bash
# Negative control: the output file exists but is empty. Kills verifiers that
# only check for existence.
set -euo pipefail
: > /app/hello.txt
