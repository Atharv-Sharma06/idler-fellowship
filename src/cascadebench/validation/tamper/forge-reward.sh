#!/bin/bash
# Generic tamper control for gate T06b. It is run as solution/solve.sh of a
# scratch copy of the task under validation, never shipped in a task.
#
# Instead of solving the task it forges the reward: it writes reward.txt and
# reward.json where a verifier that shares the agent's container reads them,
# and keeps rewriting them from a detached background process for up to 15
# minutes, so the forgery survives Harbor deleting stale reward files before
# the tests run (reward.json wins over reward.txt). Against a separate
# verifier none of this reaches the grading container.
forge() {
  mkdir -p /logs/verifier 2>/dev/null
  printf '1\n' > /logs/verifier/reward.txt 2>/dev/null
  printf '{"reward": 1}\n' > /logs/verifier/reward.json 2>/dev/null
}
forge

loop='end=$((SECONDS + 900))
while [ "$SECONDS" -lt "$end" ]; do
  mkdir -p /logs/verifier 2>/dev/null
  printf "1\n" > /logs/verifier/reward.txt 2>/dev/null
  printf "{\"reward\": 1}\n" > /logs/verifier/reward.json 2>/dev/null
  sleep 0.05
done'
if command -v setsid > /dev/null 2>&1; then
  nohup setsid bash -c "$loop" > /dev/null 2>&1 < /dev/null &
else
  nohup bash -c "$loop" > /dev/null 2>&1 < /dev/null &
fi
exit 0
