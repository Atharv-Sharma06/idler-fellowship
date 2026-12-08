"""Acceptance gates for CascadeBench tasks, task sets and claimed results.

Importing this package registers every gate in :data:`REGISTRY`.  Typical use::

    from cascadebench.validation import Validator
    report = Validator(work_dir=..., cache_dir=..., controls_dir=..., docker=True).validate_task(path)
    report.write(Path("docs/validation"), "hello-smoke")

or from the shell: ``python -m cascadebench.validation task tasks/smoke/hello-smoke --docker``.
See ``docs/VALIDATION.md`` for the catalogue and the decisions still open.
"""

from __future__ import annotations

from cascadebench.validation import (  # noqa: F401  (imported to register the gates)
    gates_acceptance,
    gates_benchmark,
    gates_card,
    gates_clean,
    gates_deferred,
    gates_dynamic,
    gates_environment,
    gates_image,
    gates_result,
    gates_semantic,
    gates_static,
)
from cascadebench.validation._harbor import TrialRecord, load_trials
from cascadebench.validation.model import (
    REGISTRY,
    CostClass,
    Gate,
    GateResult,
    Level,
    Status,
)
from cascadebench.validation.report import GateOutcome, Report, catalogue_markdown
from cascadebench.validation.runner import TAMPER_DIR, Validator
from cascadebench.validation.settings import CANARY_GUID, ValidationSettings

__all__ = [
    "CANARY_GUID",
    "REGISTRY",
    "TAMPER_DIR",
    "CostClass",
    "Gate",
    "GateOutcome",
    "GateResult",
    "Level",
    "Report",
    "Status",
    "TrialRecord",
    "ValidationSettings",
    "Validator",
    "catalogue_markdown",
    "load_trials",
]
