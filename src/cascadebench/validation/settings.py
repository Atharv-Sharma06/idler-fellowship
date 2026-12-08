"""Settings of the validation framework.

Every threshold a gate uses lives here, in one frozen, strictly validated
object, so that a report can record exactly which settings produced it.  The
settings split in two:

* **outcome settings** decide what passes (repeats, reward thresholds, the lint
  ignore list, the canary, ...).  They are hashed into the validation
  fingerprint and, per gate, into the cache key;
* **operational settings** (concurrency, time limits of whole jobs, the job
  name prefix) change how fast or where things run, not what passes.  They are
  recorded but excluded from the fingerprint.

Defaults are the values recommended in ``docs/VALIDATION.md``; the open
decisions listed there are exactly the defaults the user still has to confirm.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from cascadebench.hashing import canonical_json, sha256_bytes

__all__ = [
    "CANARY_GUID",
    "OPERATIONAL_KEYS",
    "ValidationSettings",
    "settings_subset",
    "validation_fingerprint",
]

#: The CascadeBench canary GUID (decided 2026-12-05; see docs/VALIDATION.md, "Canary policy").
CANARY_GUID: Final = "e2d56615-79a2-4bc4-bcfe-c14410af432c"

#: Settings that change how validation runs, not what passes.
#: (``harbor_backend`` only changes which code launches the same ``harbor run``.)
OPERATIONAL_KEYS: Final = frozenset(
    {"n_concurrent", "job_timeout_sec", "job_prefix", "harbor_backend"}
)


class ValidationSettings(BaseModel):
    """Thresholds and switches of the acceptance gates."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    # ------------------------------------------------------------------ outcome settings
    repeats: int = Field(
        default=3, ge=1, description="R: oracle and nop trials per task (T02a, T03a, T05b)."
    )
    full_reward: float = Field(
        default=1.0, allow_inf_nan=False, description="Reward that counts as solved."
    )
    nop_max_reward: float = Field(
        default=0.0, allow_inf_nan=False, description="Highest reward the nop agent may earn."
    )
    reward_key: str = Field(
        default="reward", min_length=1, description="Reward key that is judged."
    )
    min_negative_controls: int = Field(
        default=2, ge=0, description="Negative controls each task must have (T04a)."
    )
    regrade_repeats: int = Field(default=2, ge=1, description="Regrades per recorded trial (T05a).")
    timeout_headroom: float = Field(
        default=3.0,
        ge=1.0,
        allow_inf_nan=False,
        description="Each timeout must be at least this multiple of the oracle's slowest phase (T09c).",
    )
    lint_ignore: tuple[str, ...] = Field(
        default=(), description="harbor lint rules ignored by T01a; every entry must be justified."
    )
    enforceable_network_modes: tuple[str, ...] = Field(
        default=("public",),
        description="network_mode values Harbor can enforce on this host (T08a).",
    )
    canary_guid: str = Field(
        default=CANARY_GUID, min_length=8, description="GUID every task source file must carry."
    )
    canary_required: bool = Field(default=True, description="Enforce the canary policy (T15a).")
    tamper_controls: bool = Field(
        default=True, description="Run the generic tamper scripts as controls (T06b)."
    )
    invalid_trial_cap: float = Field(
        default=0.10,
        ge=0.0,
        le=1.0,
        allow_inf_nan=False,
        description="Largest share of trials without a valid reward a result may have (R04b).",
    )
    min_repeats_per_task: int = Field(
        default=5, ge=1, description="Trials per (task, agent) a result must have (R02a)."
    )
    scorer_timeout_sec: float = Field(
        default=20.0,
        gt=0,
        allow_inf_nan=False,
        description="Time limit of one host-side scorer, solution or analysis run "
        "(T11b, T04b, T04c, T11c); a run that exceeds it is a failure of the scorer.",
    )
    suite_order_max_tasks: int = Field(
        default=4,
        ge=2,
        description="Most tasks of a generated suite that T16b runs in two orders: the task "
        "itself and its nearest peers in the manifest.",
    )
    artifact_max_files: int = Field(
        default=1000,
        ge=1,
        description="Most files the artifacts of one trial may hold when Harbor has collected "
        "them after the oracle run (T09e).",
    )
    artifact_max_bytes: int = Field(
        default=16 * 1024**2,
        ge=1,
        description="Most bytes (apparent size) the collected artifacts of one trial may hold "
        "(T09e); the adversary's file must stay below it or be refused.",
    )
    artifact_adversary_bytes: int = Field(
        default=1024**3,
        ge=1,
        description="Size of the sparse file the T09e adversary creates in a declared artifact "
        "(1 GiB: 'unbounded' for a task whose artifacts are a few kilobytes).",
    )
    artifact_limits_enforced: bool = Field(
        default=False,
        description="False (default): T09e only informs: an agent that can make the collected "
        "artifacts unbounded is a warning, because Harbor does not limit agent disk usage "
        "(docs/harbor/jobs.md P11) and no task carries limits yet. True, once the isolation "
        "overlay carries file-size limits: the same finding fails the gate.",
    )

    # ------------------------------------------------------------------ operational settings
    n_concurrent: int = Field(default=4, ge=1, description="Docker trials run at the same time.")
    job_timeout_sec: float = Field(
        default=1800.0, gt=0, allow_inf_nan=False, description="Wall-clock limit of one Harbor job."
    )
    job_prefix: str = Field(
        default="vg",
        pattern=r"^[a-z0-9][a-z0-9-]{0,15}$",
        description="Prefix of every Harbor job name the framework creates.",
    )
    harbor_backend: Literal["auto", "module", "cli"] = Field(
        default="auto",
        description="Who runs Harbor jobs: cascadebench.harbor if importable (auto), it "
        "only (module), or this package's own CLI invocation (cli).",
    )

    @field_validator("lint_ignore", "enforceable_network_modes", mode="before")
    @classmethod
    def _listify(cls, value: Any) -> Any:
        # TOML and JSON give lists; the model stores tuples.
        return tuple(value) if isinstance(value, list) else value


def _outcome_payload(settings: ValidationSettings) -> dict[str, Any]:
    data = settings.model_dump(mode="json")
    return {key: value for key, value in data.items() if key not in OPERATIONAL_KEYS}


def validation_fingerprint(settings: ValidationSettings) -> str:
    """SHA-256 of the canonical JSON of the outcome settings."""
    return sha256_bytes(canonical_json(_outcome_payload(settings)))


def settings_subset(settings: ValidationSettings, keys: tuple[str, ...]) -> dict[str, Any]:
    """The named settings as JSON values (cache-key material for one gate)."""
    data = settings.model_dump(mode="json")
    unknown = [key for key in keys if key not in data]
    if unknown:
        raise KeyError(f"unknown validation settings: {', '.join(unknown)}")
    return {key: data[key] for key in keys}
