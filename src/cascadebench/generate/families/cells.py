"""The thin pydantic families of the engine's cells: one class per cell, made by one factory.

A cell (``cascadebench.generate.cells.<slug>``) is a standard-library-only module with the three pure
functions of a family core and a ``CELL`` object.  Everything here is wrapper: the parameter model,
the family attributes and the source files that are hashed into the manifest.  The classes exist at
module level so that ``BUILTIN_FAMILIES`` can name them as ``module:ClassName``.

``seed_group = 3``: indices ``3p``, ``3p + 1`` and ``3p + 2`` (correction, control, clean) share one
instance seed, one split and one draw.
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from cascadebench.generate.family import PureCoreFamily

__all__ = ["CascadeC1D1Family", "CellParams", "make_cell_family"]


class CellParams(BaseModel):
    """The role of an instance in its pair and the controlled difficulty factors.

    The factors are a fixed function of the pair number (``engine/factors.py``) and carry no
    answer; the experiment itself (sensor, window, readings, magnitudes) comes from the seed.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    pair: int = Field(ge=0)
    arm: Literal["correction", "control", "clean"]
    correction_required: bool
    tier: Literal["T1", "T2", "T3"]
    dependency_depth: Literal[3, 4, 5]
    branches: Literal[1, 2]
    correction_form: Literal["ids", "rule", "join", "inference"]
    rows_class: Literal["-", "S", "M", "L"]
    cache_key: Literal["-", "name", "name_rows"]
    hidden_dependents: Literal[0, 1, 2]
    hidden_carriers: Literal[
        "-", "export", "readme", "methods", "methods+export", "methods+readme", "export+readme"
    ]
    partner: Literal["-", "criterion", "units"]
    code_fault: Literal["-", "lite", "full"]
    long_stage: bool


def make_cell_family(module_name: str, class_name: str) -> type[PureCoreFamily]:
    """The family class of the cell in ``module_name`` (a module that defines ``CELL``)."""
    cell = importlib.import_module(module_name).CELL

    class CellFamily(PureCoreFamily):
        name: ClassVar[str] = cell.name
        version: ClassVar[str] = cell.version
        slug: ClassVar[str] = cell.slug
        params_model: ClassVar[type[BaseModel]] = CellParams
        pure_module: ClassVar[str] = module_name
        build_context_files: ClassVar[bool] = True
        seed_group: ClassVar[int] = 3

        def source_files(self) -> Sequence[Path]:
            return (*super().source_files(), *cell.source_files)

    CellFamily.__name__ = CellFamily.__qualname__ = class_name
    CellFamily.__module__ = __name__
    CellFamily.__doc__ = f"Family {cell.name}: matched correction, control and clean instances."
    return CellFamily


CascadeC1D1Family = make_cell_family("cascadebench.generate.cells.c1d1", "CascadeC1D1Family")
