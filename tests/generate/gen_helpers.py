"""Small families and builders shared by the generation tests (not a test module)."""

from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from cascadebench.generate import FamilyBase, FileSpec, TaskFiles, TaskSpec
from cascadebench.generate._pure import HOUSE_BASE_IMAGE
from cascadebench.seeds import DeterministicRNG

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRATCH = REPO_ROOT / ".scratch" / "gen"
#: The master seed every golden value is pinned to.
GOLDEN_SEED = 20261205


def base_spec(**changes: Any) -> dict[str, Any]:
    """A minimal valid task specification (plain data)."""
    spec: dict[str, Any] = {
        "description": "test task",
        "artifacts": ["/app/out.txt"],
        "agent": {"timeout_sec": 60.0},
        "verifier": {"timeout_sec": 60.0},
        "environment": {"build_timeout_sec": 600.0, "cpus": 1, "memory_mb": 512},
    }
    spec.update(changes)
    return spec


def base_files(instruction: str = "Write the answer to /app/out.txt.\n") -> dict[str, FileSpec]:
    """Minimal valid task files."""
    return {
        "instruction.md": FileSpec.from_text(instruction),
        "environment/Dockerfile": FileSpec.from_text(f"FROM {HOUSE_BASE_IMAGE}\nWORKDIR /app\n"),
        "tests/test.sh": FileSpec.from_text(
            "#!/bin/bash\necho 0 > /logs/verifier/reward.txt\n", executable=True
        ),
        "solution/solve.sh": FileSpec.from_text("#!/bin/bash\ntrue\n", executable=True),
    }


class MiniParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    value: int = 0


class MiniFamily(FamilyBase):
    """A tiny well-behaved family for writer and manifest tests."""

    name: ClassVar[str] = "test-mini"
    version: ClassVar[str] = "1.0.0"
    slug: ClassVar[str] = "mini"
    params_model: ClassVar[type[BaseModel]] = MiniParams

    def sample_params(self, index: int, rng: DeterministicRNG) -> BaseModel:
        return MiniParams(value=rng.randint(0, 10**6))

    def render(self, params: BaseModel, rng: DeterministicRNG) -> TaskFiles:
        assert isinstance(params, MiniParams)
        token = rng.randbits(32)
        files = base_files(f"Write {params.value} and {token:08x} to /app/out.txt.\n")
        return TaskFiles(spec=TaskSpec.model_validate(base_spec()), files=files)

    def negative_controls(self, params: BaseModel, rng: DeterministicRNG) -> Mapping[str, FileSpec]:
        return {"wrong": FileSpec.from_text("#!/bin/bash\necho wrong > /app/out.txt\n")}


class MiniFamilyV2(MiniFamily):
    """Same name, bumped version: different instances."""

    version: ClassVar[str] = "2.0.0"


class ChangedMiniFamily(MiniFamily):
    """Same name and version as MiniFamily but different output: a forgotten version bump."""

    def render(self, params: BaseModel, rng: DeterministicRNG) -> TaskFiles:
        out = super().render(params, rng)
        files = dict(out.files)
        files["README.md"] = FileSpec.from_text("Changed without a version bump.\n")
        return TaskFiles(spec=out.spec, files=files)


class ImpureFamily(MiniFamily):
    """Reads the clock while rendering: must be refused."""

    name: ClassVar[str] = "test-impure"
    slug: ClassVar[str] = "impure"

    def render(self, params: BaseModel, rng: DeterministicRNG) -> TaskFiles:
        stamp = int(time.time())
        files = base_files(f"Generated at {stamp}.\n")
        return TaskFiles(spec=TaskSpec.model_validate(base_spec()), files=files)
