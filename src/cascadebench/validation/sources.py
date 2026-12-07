"""Source references of the candidate gates, from docs/research/benchmark_rigor.md Part 2.

``RIGOR_SOURCES[g]`` lists the bracketed source keys that the research note
gives for candidate gate ``g``; the keys resolve in Part 1 of that note.
``HARBOR_TASKS`` and ``HARBOR_JOBS`` name sections of the local, verified
Harbor references, which motivate most of the static checks.
"""

from __future__ import annotations

from typing import Final

__all__ = ["HARBOR_JOBS", "HARBOR_TASKS", "RIGOR_SOURCES", "sources"]

HARBOR_TASKS: Final = "docs/harbor/tasks.md"
HARBOR_JOBS: Final = "docs/harbor/jobs.md"

RIGOR_SOURCES: Final[dict[str, tuple[str, ...]]] = {
    "T1": ("HARBOR-DOCS", "TB3-DOCS", "HARBOR-TEMPLATE", "TB2", "BENCHJACK", "ABC"),
    "T2": ("ABC", "TB2", "TB3-DOCS", "BAS", "HCAST", "METR-TASKDEV", "ANTH-EVALS"),
    "T3": ("ABC", "TB2", "TB3-DOCS", "BENCHJACK", "RDI-BLOG"),
    "T4": (
        "METR-TASKDEV", "RDI-BLOG", "ABC", "EVALPLUS", "UTBOOST", "PATCHDIFF", "SWEB-PLUS",
        "OAI-PRO-AUDIT", "INSPECT-EVALS", "RESAMPLING",
    ),
    "T5": ("TB3-DOCS", "ABC", "TB2", "PRO-V2", "TB-GUIDE", "OSW-VERIFIED"),
    "T6": (
        "BENCHJACK", "RDI-BLOG", "PRO-V2", "HARBOR-DOCS", "TB3", "METR-Q4", "METR-RH",
        "REBENCH", "IMPOSSIBLE", "CHESS", "ABC",
    ),
    "T7": (
        "SWEB-465", "PRO-VERIFIED", "PRO-V2", "SWEB-PLUS", "TB2", "ABC", "RDI-BLOG",
        "ANTH-EVALS", "METR-STD", "SATURATION",
    ),
    "T8": (
        "HARBOR-DOCS", "TB21", "BAS", "ABC", "OSW-VERIFIED", "METR-STD", "METR-TASKDEV",
        "PRO-V2", "STC", "CAISI",
    ),
    "T9": ("INFRA-NOISE", "BAS", "TB21", "HARBOR-DOCS", "EPOCH-REVIEW", "PRO-V2"),
    "T10": (
        "TB2", "SWEB", "SWEB-VERIFIED", "OAI-RETIRE", "OAI-PRO-AUDIT", "PRO-V2", "BAS",
        "ANTH-EVALS", "OSW-VERIFIED", "EVILGENIE", "CONSTRUCT", "TB-GUIDE",
    ),
    "T11": ("ABC", "BENCHJACK", "RDI-BLOG", "METR-TASKDEV", "HCAST", "INSPECT-EVALS", "TB3-DOCS"),
    "T12": ("TB2", "TB3-DOCS", "BENCHJACK", "WRENCH", "TB-GUIDE", "METR-Q4"),
    "T13": (
        "ABC", "TB2", "TB3-DOCS", "HCAST", "PRO-V2", "ANTH-EVALS", "OAI-RETIRE", "SATURATION",
        "AISI-TRANSCRIPTS",
    ),
    "T14": ("METR-TASKDEV", "HCAST", "TH", "TH11", "METR-Q4", "PRO-V2", "TB2"),
    "T15": ("BIGBENCH", "TB2", "TB3-DOCS", "HCAST", "BAS", "INSPECT-EVALS", "EPOCH-REVIEW", "JACOVI"),
    "T16": ("ABC", "AAM", "ANTH-EVALS", "HARBOR-DOCS"),
    "T17": ("ABC", "BAS", "HOW2BENCH", "DYNAMIC", "INSPECT-EVALS"),
    "B1": ("CONSTRUCT", "BETTERBENCH", "ABC", "AAM", "STREAM", "INSPECT-EVALS"),
    "B2": ("TB3-DOCS", "BAS", "TB2", "BETTERBENCH"),
    "B3": (
        "EPOCH-REVIEW", "BAS", "OAI-PRO-AUDIT", "ABA", "SWEB-VERIFIED", "OAI-RETIRE", "PRO-V2",
        "BENCHGUARD",
    ),
    "B4": ("ABC", "BETTERBENCH", "BENCHJACK", "TB2"),
    "B5": ("BENCHJACK", "RDI-BLOG", "PRO-V2", "EPOCH-REVIEW", "WRENCH"),
    "B6": (
        "AAM", "ABC", "JACOVI", "SWEB-PRO", "HCAST", "TH-MODEL", "GSM1K", "SWE-REBENCH",
        "LIVEBENCH", "LIVECODEBENCH", "OAI-RETIRE", "ILLUSION", "RDI-BLOG", "TB2", "CANARY-LW",
        "OREN",
    ),
    "B7": (
        "BAS", "TB3", "TB3-DOCS", "EPOCH-REVIEW", "METR-STD", "INSPECT-EVALS", "OSW-VERIFIED",
        "PRO-V2", "TH11", "BETTERBENCH",
    ),
    "B8": (
        "ABC", "TB21", "BAS", "OSW-VERIFIED", "HARBOR-DOCS", "TB3-DOCS", "BETTERBENCH",
        "HOW2BENCH", "TB2",
    ),
    "B9": (
        "INFRA-NOISE", "AAM", "CAISI", "EPOCH-REVIEW", "HAL", "OAI-PLAYBOOK", "TWELVE",
        "HARBOR-DOCS",
    ),
    "B10": ("MILLER", "NOCLT", "TH", "TH-MODEL", "PRO-V2", "CONSTRUCT", "METR-TASKDEV", "VARIANCE"),
    "B11": ("BETTERBENCH", "ABC", "HOW2BENCH", "TRUST", "TRENCHES"),
    "B12": ("SATURATION", "PRO-V2", "ANTH-EVALS", "TB3", "OAI-RETIRE", "BETTERBENCH"),
    "R1": (
        "TWELVE", "ROLLOUT", "STREAM", "OAI-PLAYBOOK", "INFRA-NOISE", "AAM", "EPOCH-REVIEW",
        "TRENCHES", "BETTERBENCH",
    ),
    "R2": (
        "MILLER", "NOCLT", "PRECIPICE", "RANDOMNESS", "ICC", "TH", "BETTERBENCH", "CONSTRUCT",
        "ABC", "AAM", "NONDET", "VARIANCE", "TB2", "EPOCH-REVIEW", "TH-MODEL",
    ),
    "R3": ("MILLER", "RANDOMNESS", "INFRA-NOISE", "BAS", "PRECIPICE", "UTBOOST"),
    "R4": (
        "ROLLOUT", "BENCHJACK", "INSPECT-EVALS", "HARBOR-DOCS", "AAM", "INFRA-NOISE",
        "EPOCH-REVIEW", "METR-Q4",
    ),
    "R5": (
        "METR-RH", "METR-Q4", "CAISI", "AISI-TRANSCRIPTS", "HAL", "OAI-PLAYBOOK", "IMPOSSIBLE",
        "EVILGENIE", "PRO-V2", "SWEB-465", "STC", "SATURATION", "ANTH-EVALS",
    ),
    "R6": ("INFRA-NOISE", "TB21", "BAS", "TH11", "AAM", "ABC"),
    "R7": (
        "AAM", "HAL", "TWELVE", "OAI-PLAYBOOK", "RESAMPLING", "TB3", "METR-Q4", "SATURATION",
        "PRO-V2",
    ),
    "R8": (
        "OAI-PLAYBOOK", "STREAM", "EPOCH-REVIEW", "HAL", "TH11", "CONSTRUCT", "ABC",
        "METR-MERGE", "METR-HOLISTIC", "TH", "AAM",
    ),
    "R9": ("TAU", "RANDOMNESS", "ICC", "ANTH-EVALS", "SATURATION"),
    "R10": ("ROLLOUT", "HAL", "TRENCHES", "PRO-V2", "BETTERBENCH", "EPOCH-REVIEW", "ABC", "UTBOOST"),
    "R11": (
        "OAI-RETIRE", "ILLUSION", "TH-MODEL", "STC", "LB-ILLUSION", "GSM1K", "LIVECODEBENCH",
        "METR-Q4", "AAM",
    ),
}  # fmt: skip


def sources(rigor: str, *local: str) -> tuple[str, ...]:
    """The research sources of ``rigor`` followed by local references such as ``tasks.md s12 r1``."""
    return (*RIGOR_SOURCES[rigor], *local)
