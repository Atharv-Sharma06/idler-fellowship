"""The low-level layer around Harbor 0.28.0: one job, run safely, read back honestly.

* :class:`JobSpec` / :class:`AgentSpec`: what one Harbor job is.
* :func:`run_job`: run it as a supervised subprocess with a clean environment,
  a job lock, a one-SIGINT stop protocol and an orphan sweep; returns a
  :class:`JobOutcome`.
* :func:`load_trials`: classify every trial directory of a job into a
  :class:`TrialRecord` with a :class:`TrialStatus`; never crashes on damage.
* :func:`find_orphan_projects`, :func:`sweep_job_orphans`: Compose projects a
  job left behind, identified by name and labels, and their removal.
* :func:`build_child_env`, :func:`parse_env_file`, :func:`select_env_values`: the
  clean environment, with an allow-list for the experiment env file.
* :func:`find_host_interpolation`: where a task would read Harbor's own
  environment (refused for paid jobs).

Paid jobs need ``allow_paid=True`` *and* a budget permit with an open
reservation for exactly the job's paid trials (see :func:`run_job`).

Ground truth for every behaviour relied on here is ``docs/harbor/jobs.md`` and
``docs/harbor/agents.md``.  The experiment layer on top is
:mod:`cascadebench.runner`.
"""

from __future__ import annotations

from cascadebench.harbor.compose import (
    ComposeProject,
    DockerError,
    SweepReport,
    belongs_to_job,
    compose_project_name,
    find_orphan_projects,
    job_trial_names,
    list_compose_projects,
    remove_projects,
    sweep_job_orphans,
    verifier_project_prefix,
)
from cascadebench.harbor.env import (
    BASE_VARIABLES,
    FORBIDDEN_ENV_FILE_NAMES,
    EnvFileError,
    build_child_env,
    parse_env_file,
    select_env_values,
)
from cascadebench.harbor.hostenv import (
    COMPOSE_FILE_NAMES,
    HARBOR_COMPOSE_NAMES,
    HostReference,
    find_host_interpolation,
)
from cascadebench.harbor.launcher import (
    DEFAULT_STOP_GRACE_S,
    JobLockedError,
    JobOutcome,
    PaidJobRefusedError,
    harbor_version,
    job_is_locked,
    job_lock_path,
    job_paths,
    kill_orphaned_harbor,
    resolve_harbor_bin,
    run_job,
    wait_job_unlocked,
)
from cascadebench.harbor.spec import (
    FORCED_EMPTY_AGENT_ENV,
    FREE_AGENTS,
    AgentSpec,
    JobSpec,
    JobSpecError,
    harbor_command,
    harbor_config,
    is_free_agent,
)
from cascadebench.harbor.trials import (
    RATE_LIMIT_EXCEPTIONS,
    RATE_LIMIT_PATTERN,
    TrialRecord,
    TrialStatus,
    classify_result,
    load_trial,
    load_trials,
)

__all__ = [
    "BASE_VARIABLES",
    "COMPOSE_FILE_NAMES",
    "DEFAULT_STOP_GRACE_S",
    "FORBIDDEN_ENV_FILE_NAMES",
    "FORCED_EMPTY_AGENT_ENV",
    "FREE_AGENTS",
    "HARBOR_COMPOSE_NAMES",
    "RATE_LIMIT_EXCEPTIONS",
    "RATE_LIMIT_PATTERN",
    "AgentSpec",
    "ComposeProject",
    "DockerError",
    "EnvFileError",
    "HostReference",
    "JobLockedError",
    "JobOutcome",
    "JobSpec",
    "JobSpecError",
    "PaidJobRefusedError",
    "SweepReport",
    "TrialRecord",
    "TrialStatus",
    "belongs_to_job",
    "build_child_env",
    "classify_result",
    "compose_project_name",
    "find_host_interpolation",
    "find_orphan_projects",
    "harbor_command",
    "harbor_config",
    "harbor_version",
    "is_free_agent",
    "job_is_locked",
    "job_lock_path",
    "job_paths",
    "job_trial_names",
    "kill_orphaned_harbor",
    "list_compose_projects",
    "load_trial",
    "load_trials",
    "parse_env_file",
    "remove_projects",
    "resolve_harbor_bin",
    "run_job",
    "select_env_values",
    "sweep_job_orphans",
    "verifier_project_prefix",
    "wait_job_unlocked",
]
