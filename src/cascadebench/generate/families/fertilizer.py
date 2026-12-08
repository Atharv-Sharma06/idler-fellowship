"""Built-in fertilizer measurements benchmark family."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from cascadebench.generate.families import fertilizer_core as core
from cascadebench.generate.family import PureCoreFamily


class FertilizerParams(BaseModel):
    """The role of an instance in its matched pair; the design itself comes from the seed.

    ``hint_level`` is a fixed function of the pair number (``core.hint_level_for_pair``), never of
    the seed: even pairs give the procedure, odd pairs do not.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    pair: int = Field(ge=0)
    correction_required: bool
    hint_level: Literal["procedure", "none"]


class FertilizerFamily(PureCoreFamily):
    """Matched two-task benchmark with an instrument review and audit trail.

    ``seed_group = 2``: indices ``2k`` (correction) and ``2k + 1`` (control) share one instance
    seed, one split and one dataset, and differ only in the review outcome.
    """

    name: ClassVar[str] = core.FAMILY_NAME
    version: ClassVar[str] = core.FAMILY_VERSION
    slug: ClassVar[str] = core.SLUG
    params_model: ClassVar[type[BaseModel]] = FertilizerParams
    pure_module: ClassVar[str] = core.__name__
    build_context_files: ClassVar[bool] = True
    seed_group: ClassVar[int] = core.SEED_GROUP

    def source_files(self) -> tuple[Path, ...]:
        return (*super().source_files(), *core.SOURCE_FILES)
