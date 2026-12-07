"""Task families shipped with the framework.

This package must stay importable with the standard library alone: the
cross-interpreter check imports family cores from it under python3.11 and
python3.14, where pydantic is not installed.  So it only *names* families
here; :func:`cascadebench.generate.family.get_family` imports them on demand.

The only family so far is a toy that exists to exercise the framework.  It is
EXAMPLE ONLY - NOT A BENCHMARK TASK.  The real benchmark families have not
been designed yet.
"""

from __future__ import annotations

from typing import Final

__all__ = ["BUILTIN_FAMILIES"]

#: Family name -> "module:FactoryName".
BUILTIN_FAMILIES: Final[dict[str, str]] = {
    "example-toy [EXAMPLE ONLY - NOT A BENCHMARK TASK]": (
        "cascadebench.generate.families.example_toy:ExampleToyFamily"
    ),
}
