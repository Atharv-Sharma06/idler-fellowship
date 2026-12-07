# Negative controls

Wrong or partial solutions, one directory per task, named after the task
directory: `controls/<task directory name>/*.sh`. They are deliberately kept
outside the task directories, so they are never shipped with a task, never
hashed into its digest, and never visible to an agent.

Gate T04a of the acceptance framework (`docs/VALIDATION.md`) copies the task to
a scratch snapshot, swaps each control in as `solution/solve.sh`, runs it with
Harbor's free `oracle` agent and requires a valid reward below the full reward.
Gate T05a re-grades the first such trial to show the verifier is stable on a
failing answer too.

A good control is a plausible wrong answer: the right shape with the wrong
content, a partial answer, a format variation the instruction rules out, an
answer to a neighbouring instance, an output that only exists. Each script
needs a shebang, LF line endings and the executable bit.
