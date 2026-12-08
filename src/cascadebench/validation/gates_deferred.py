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
