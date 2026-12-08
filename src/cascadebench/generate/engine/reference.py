"""``tests/reference.json``: both Worlds, the plan and the tier parameters, as data.

Standard library only.  The verifier needs no generator code: it reads this file and derives every
expected fact itself.  The reference lives only in ``tests/`` of the task, which Harbor uploads into
the separate verifier container after the agent's container has stopped; it is never in a build
context or an image.  It is *private*: a public manifest lists no part of it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from cascadebench.generate.engine.model import Factors, World

__all__ = [
    "FORMAT",
    "SCRATCH_FORMAT",
    "build_reference",
    "reference_text",
    "scratch_text",
    "tolerances_text",
]

FORMAT = "cascadebench.generate.engine-reference/1"
#: The schema of ``tests/scratch.json``; ``cascadebench.validation.scratch`` reads exactly this one.
SCRATCH_FORMAT = "cascadebench.task-scratch/1"


def build_reference(
    *,
    cell: dict[str, Any],
    arm: str,
    pair: int,
    factors: Factors,
    files: dict[str, str],
    editable: list[str],
    world_truth: World,
    world_obs: World,
    plan: dict[str, Any],
    design: dict[str, Any],
) -> dict[str, Any]:
    """The reference of one instance (see the module docstring)."""
    return {
        "format": FORMAT,
        "cell": cell,
        "arm": arm,
        "pair": pair,
        "factors": factors.as_params(),
        "editable": sorted(editable),
        "paths": sorted(files),
        "sha256": {p: hashlib.sha256(t.encode()).hexdigest() for p, t in sorted(files.items())},
        "world_truth": world_truth,
        "world_obs": world_obs,
        "plan": plan,
        "design": design,
    }


def tolerances_text(declaration: dict[str, dict[str, str]]) -> str:
    """``tests/tolerances.json``: the declared numeric tolerances (docs/DECISIONS.md R-4).

    A flat mapping from a name to ``{"value", "kind", "applies_to", "rule"[, "slack"]}`` with every
    value a decimal string; sorted keys, two-space indent, one final newline.  It is generated from
    the same table that prints the numbers in ``FORMATS.md`` and that the scorer compares with, is
    identical for every instance of a cell and contains nothing of the instance.
    """
    return json.dumps(declaration, sort_keys=True, indent=2, allow_nan=False) + "\n"


def scratch_text(paths: list[str]) -> str:
    """``tests/scratch.json``: the workspace files that the scorer never reads (R12 of FORMATS.md).

    ``paths`` are the paths of the artifact specs of the ``cache`` layer, the same set that the
    scorer leaves out of its artifacts (``scorer.score``) and the cell leaves out of
    ``reference.json``; ``directories`` are their parent directories.  The host gates of
    ``cascadebench.validation`` leave these files out of the artifacts they perturb only after they
    have checked the declaration (only ``cache/``, no artifact, input or program) and that no
    perturbation of them changes the scorer's answer.  A tier without a cache declares two empty
    lists.  Sorted keys and lists, two-space indent, one final newline.
    """
    for path in paths:
        if "/" not in path:
            raise ValueError(f"a scratch file must lie in a scratch directory: {path!r}")
    directories = sorted({path.rsplit("/", 1)[0] for path in paths})
    data = {"directories": directories, "format": SCRATCH_FORMAT, "paths": sorted(paths)}
    return json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n"


def reference_text(reference: dict[str, Any]) -> str:
    """Compact canonical JSON (sorted keys, no spaces) and a final newline."""
    return json.dumps(reference, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
