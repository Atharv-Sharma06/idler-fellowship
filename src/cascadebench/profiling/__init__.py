"""Workstation profiling: how many concurrent Docker trials should this machine run?

* :class:`ResourceSampler` records CPU, memory, swap, disk, Docker and GPU
  samples to JSONL in background threads (:mod:`.sampler`, :mod:`.readers`).
* :func:`run_sweep` runs each concurrency level as its own Harbor job (oracle
  or nop only) while sampling, and aggregates per level (:mod:`.sweep`).
* :func:`recommend_concurrency` applies explicit, parameterised criteria;
  :func:`rate_limit_concurrency` bounds paid runs by API rate limits
  (:mod:`.recommend`).
* :mod:`.taskgen` generates the synthetic load tasks in ``tasks/profiling``.

Command line: ``python -m cascadebench.profiling --help``; method and
interpretation: ``docs/PROFILING.md``.
"""

from __future__ import annotations

from cascadebench.profiling.harbor_adapter import (
    ALLOWED_AGENTS,
    HarborJobSpec,
    JobRun,
    TrialObservation,
    classify_trial,
    load_job_trials,
    run_harbor_job,
)
from cascadebench.profiling.readers import (
    DockerInfoReader,
    DockerStatsReader,
    GpuReader,
    HostReader,
    ProcessTreeReader,
    Reader,
    default_readers,
)
from cascadebench.profiling.recommend import (
    LevelEvidence,
    RateLimitBound,
    Recommendation,
    RecommendationCriteria,
    combine_bounds,
    rate_limit_concurrency,
    recommend_concurrency,
    static_capacity,
)
from cascadebench.profiling.sampler import ResourceSampler
from cascadebench.profiling.summary import MetricSummary, percentile, summarize, summarize_records
from cascadebench.profiling.sweep import (
    LevelResult,
    LevelRun,
    SweepConfig,
    SweepResult,
    aggregate_level,
    plan_runs,
    run_sweep,
    summarize_sweep,
)

__all__ = [
    "ALLOWED_AGENTS",
    "DockerInfoReader",
    "DockerStatsReader",
    "GpuReader",
    "HarborJobSpec",
    "HostReader",
    "JobRun",
    "LevelEvidence",
    "LevelResult",
    "LevelRun",
    "MetricSummary",
    "ProcessTreeReader",
    "RateLimitBound",
    "Reader",
    "Recommendation",
    "RecommendationCriteria",
    "ResourceSampler",
    "SweepConfig",
    "SweepResult",
    "TrialObservation",
    "aggregate_level",
    "classify_trial",
    "combine_bounds",
    "default_readers",
    "load_job_trials",
    "percentile",
    "plan_runs",
    "rate_limit_concurrency",
    "recommend_concurrency",
    "run_harbor_job",
    "run_sweep",
    "static_capacity",
    "summarize",
    "summarize_records",
    "summarize_sweep",
]
