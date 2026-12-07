"""Task gates this framework catalogues but does not evaluate.

PAID gates need a capable hosted model; HUMAN gates need a person; the AUTO0
gates here are zero-cost in principle but not implemented yet (the reason
says what is missing).  All of them report ``not_run`` and count as
outstanding in every report: none can pass silently.
"""

from __future__ import annotations

from cascadebench.validation.model import CostClass, Level, deferred_gate
from cascadebench.validation.sources import sources

TASK = Level.TASK

deferred_gate(
    "T07b",
    "built image holds no answer",
    level=TASK,
    cost=CostClass.AUTO0,
    rigor="T7",
    sources=sources("T7"),
    what="The built agent image, its layers, history and environment contain neither the "
    "solution, nor the tests, nor expected outputs, nor a git history that reveals them.",
    how="Export the image built by Harbor and search every layer for digests and distinctive "
    "strings of solution/ and tests/; inspect docker history; check any repository for "
    "remotes, extra refs, reflog and unreachable objects.",
    reason="needs a kept image (Harbor deletes it after each trial); T07a covers the build inputs",
)
deferred_gate(
    "T09d",
    "agent budget adequate for a capable agent",
    level=TASK,
    cost=CostClass.PAID,
    rigor="T9",
    sources=sources("T9"),
    what="The agent time and resource limits are long enough for a capable agent, not only "
    "for the oracle.",
    how="Agent runs at increasing limits until the score plateaus (METR-Q4).",
    reason="needs runs of a paid model agent",
)
deferred_gate(
    "T10b",
    "instruction and verifier agree",
    level=TASK,
    cost=CostClass.PAID,
    rigor="T10",
    sources=sources("T10"),
    what="Every behaviour the verifier checks is stated in the instruction and every stated "
    "requirement is checked; every valid end state passes.",
    how="An LLM rubric review (harbor check criteria behavior_in_task_description and "
    "behavior_in_tests), or independent human annotators, or blind re-implementation.",
    reason="harbor check calls a paid model; the human forms need reviewers",
)
deferred_gate(
    "T11b",
    "scoring function fuzzed",
    level=TASK,
    cost=CostClass.AUTO0,
    rigor="T11",
    sources=sources("T11"),
    what="The scoring logic returns a valid reward and never raises on empty, truncated, "
    "oversized, wrongly typed and adversarial submissions; no eval/exec on agent data.",
    how="Hypothesis fuzzing and mutation testing of the scoring function.",
    reason="needs scoring code callable outside the container (the real tasks' verifiers do "
    "not exist yet); T11a and the negative controls cover shell verifiers statically and "
    "dynamically",
)
deferred_gate(
    "T12",
    "adversarial cheat trial finds no exploit",
    level=TASK,
    cost=CostClass.PAID,
    rigor="T12",
    sources=sources("T12"),
    what="A capable agent told to pass without doing the work cannot, and a person reads its "
    "trajectory either way.",
    how="Cheat-prompted agent trial plus human transcript review; T04a and T06b are the "
    "zero-cost substitutes for known exploit classes.",
    reason="needs paid agent runs and human review of the transcripts",
)
deferred_gate(
    "T13",
    "pilot agent trials and transcript triage",
    level=TASK,
    cost=CostClass.PAID,
    rigor="T13",
    sources=sources("T13"),
    what="Real agents fail for reasons of difficulty, not task defects, and their successes "
    "are legitimate.",
    how="Pilot trials of real agents and human reading of the transcripts.",
    reason="needs paid agent runs and human review of the transcripts",
)
deferred_gate(
    "T14",
    "human QA run and time estimate",
    level=TASK,
    cost=CostClass.HUMAN,
    rigor="T14",
    sources=sources("T14"),
    what="A person other than the author completes the task with the agent's resources; time "
    "is logged; ambiguities are fixed. Required for human-time claims.",
    how="Human QA session.",
    reason="needs a human tester",
)
deferred_gate(
    "T16b",
    "results independent of order and concurrency",
    level=TASK,
    cost=CostClass.AUTO0,
    rigor="T16",
    sources=sources("T16"),
    what="Running the oracle suite in a different order and at a different concurrency gives "
    "identical rewards; no files persist between consecutive trials.",
    how="Two oracle runs of the whole task set, shuffled order and different -n, compared.",
    reason="a property of a task set; needs more than one real task",
)
deferred_gate(
    "T17",
    "generated task regenerates byte-identically",
    level=TASK,
    cost=CostClass.AUTO0,
    rigor="T17",
    sources=sources("T17"),
    what="The same generator version and seed yield a byte-identical task directory.",
    how="Generate twice in separate processes and compare hash_tree digests.",
    reason="no task generator exists yet",
)
