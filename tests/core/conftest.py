"""Shared configuration for the core tests.

Hypothesis normally keeps its example database and Unicode tables in a
``.hypothesis`` directory under the working directory, which would litter the
repository root.  They are redirected into the scratch area here, and the test
modules use the ``cascadebench-core`` settings profile registered below
(``settings.get_profile("cascadebench-core")``) instead of changing the global
default profile.

The profile has no deadline and does not fail a test for being slow: these
tests touch the file system and start processes, and they share the machine
with whatever else is running.
"""

from __future__ import annotations

from pathlib import Path

import hypothesis.configuration
from hypothesis import HealthCheck, settings
from hypothesis.database import DirectoryBasedExampleDatabase

_HYPOTHESIS_HOME = Path(__file__).resolve().parents[2] / ".scratch" / "core" / "hypothesis"

hypothesis.configuration.set_hypothesis_home_dir(_HYPOTHESIS_HOME)
settings.register_profile(
    "cascadebench-core",
    database=DirectoryBasedExampleDatabase(_HYPOTHESIS_HOME / "examples"),
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
