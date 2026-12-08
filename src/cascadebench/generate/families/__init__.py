"""Task families shipped with the framework.

This package must stay importable with the standard library alone: the
cross-interpreter check imports family cores from it under python3.11 and
python3.14, where pydantic is not installed.  So it only *names* families
here; :func:`cascadebench.generate.family.get_family` imports them on demand.

The fertilizer family is the first research task. The toy family exercises
generation and is EXAMPLE ONLY - NOT A BENCHMARK TASK.
"""

from __future__ import annotations

from typing import Final

__all__ = ["BUILTIN_FAMILIES"]

#: Family name -> "module:FactoryName".
BUILTIN_FAMILIES: Final[dict[str, str]] = {
    "fertilizer-measurements": "cascadebench.generate.families.fertilizer:FertilizerFamily",
    "fertilizer-pipeline": (
        "cascadebench.generate.families.fertilizer_pipeline:FertilizerPipelineFamily"
    ),
    "cascade-c1d1": "cascadebench.generate.families.cells:CascadeC1D1Family",
    "example-toy [EXAMPLE ONLY - NOT A BENCHMARK TASK]": (
        "cascadebench.generate.families.example_toy:ExampleToyFamily"
    ),
}
