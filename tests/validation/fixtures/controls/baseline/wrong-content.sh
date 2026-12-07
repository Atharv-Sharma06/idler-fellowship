#!/bin/bash
# Negative control: a plausible output of the right shape with the wrong text.
set -euo pipefail
printf 'Hello, World!\n' > /app/hello.txt
