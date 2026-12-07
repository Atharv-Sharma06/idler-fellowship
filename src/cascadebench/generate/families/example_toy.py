"""EXAMPLE ONLY - NOT A BENCHMARK TASK.  The toy family that exercises the framework.

The research benchmark's task families have not been designed yet.  This
family is a placeholder whose only job is to drive every part of
:mod:`cascadebench.generate` end to end: parameter sampling, rendering, the
canary, writing, digests, the manifest, splits, verification, the
cross-interpreter check, and real Harbor trials (oracle 1, nop 0, negative
controls 0).  Its instances must never be run with a real agent or reported
as results.

The logic lives in :mod:`cascadebench.generate.families.example_toy_core`
(standard library only); this module adds the pydantic parameter model.
"""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from cascadebench.generate.families import example_toy_core as core
from cascadebench.generate.family import PureCoreFamily

__all__ = ["ExampleToyFamily", "ExampleToyParams"]


class ExampleToyParams(BaseModel):
    """EXAMPLE ONLY - NOT A BENCHMARK TASK.  Parameters of one toy instance."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    operation: Literal["sum", "sum-of-squares"] = "sum"
    n_terms: int = Field(default=4, ge=1, le=20)
    max_value: int = Field(default=999, ge=1, le=10**9)


class ExampleToyFamily(PureCoreFamily):
    """EXAMPLE ONLY - NOT A BENCHMARK TASK.  Seeded integer arithmetic, answer in a file.

    Instance names start with ``example-only-``; the family name, the
    instruction and the task.toml description all carry the label
    "EXAMPLE ONLY - NOT A BENCHMARK TASK".
    """

    name: ClassVar[str] = core.FAMILY_NAME
    version: ClassVar[str] = core.FAMILY_VERSION
    slug: ClassVar[str] = core.SLUG
    params_model: ClassVar[type[BaseModel]] = ExampleToyParams
    pure_module: ClassVar[str | None] = core.__name__
    build_context_files: ClassVar[bool] = False
