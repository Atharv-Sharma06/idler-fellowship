"""Shared configuration for the statistics tests.

Hypothesis keeps no example database for these tests: the modules use the
``cascadebench-stats`` settings profile registered here
(``settings.get_profile("cascadebench-stats")``), which has ``database=None``,
instead of changing the global default profile.  If nothing else has chosen a
Hypothesis home directory, it is pointed into the scratch area so that no
``.hypothesis`` directory appears in the repository root.
"""

from __future__ import annotations

from pathlib import Path

import hypothesis.configuration
from hypothesis import HealthCheck, settings

_HYPOTHESIS_HOME = Path(__file__).resolve().parents[2] / ".scratch" / "stats" / "hypothesis"

if getattr(hypothesis.configuration, "__hypothesis_home_directory", None) is None:
    hypothesis.configuration.set_hypothesis_home_dir(_HYPOTHESIS_HOME)

settings.register_profile(
    "cascadebench-stats",
    database=None,
    deadline=None,
    max_examples=150,
    suppress_health_check=[HealthCheck.too_slow],
)
