#!/bin/bash
# Negative control for tasks/smoke/hello-smoke (gate T04a): the right text with
# a Windows line ending. Must score below 1: the instruction rules out a
# carriage return explicitly.
set -euo pipefail
printf 'Hello, Harbor!\r\n' > /app/hello.txt
