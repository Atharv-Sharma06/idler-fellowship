"""Built-in fertilizer pipeline benchmark family: generated tables and hand-maintained documents."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from cascadebench.generate.families import fertilizer_pipeline_core as core
from cascadebench.generate.family import PureCoreFamily


class PipelineParams(BaseModel):
    """The role of an instance in its pair and the three controlled difficulty factors.

    The factors are a fixed function of the pair number (``core.factors_for_pair``) and carry no
    answer; the experiment itself (sensor, sessions, readings, magnitudes) comes from the seed.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    pair: int = Field(ge=0)
    correction_required: bool
    dependency_depth: Literal[3, 4, 5]
    correction_form: Literal["ids", "range", "join"]
    branches: Literal[1, 2]


class FertilizerPipelineFamily(PureCoreFamily):
    """Matched correction and control with a rule-based correction and a document chain.

    ``seed_group = 2``: indices ``2k`` (correction) and ``2k + 1`` (control) share one instance
    seed, one split and one experiment, and differ only in the review outcome.
    """

    name: ClassVar[str] = core.FAMILY_NAME
    version: ClassVar[str] = core.FAMILY_VERSION
    slug: ClassVar[str] = core.SLUG
    params_model: ClassVar[type[BaseModel]] = PipelineParams
    pure_module: ClassVar[str] = core.__name__
    build_context_files: ClassVar[bool] = True
    seed_group: ClassVar[int] = core.SEED_GROUP

    def source_files(self) -> tuple[Path, ...]:
        return (*super().source_files(), *core.SOURCE_FILES)
