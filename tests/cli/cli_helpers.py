"""Constants and helpers shared by the ``cb`` tests (imported as a plain module)."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SMOKE = REPO / "tasks" / "smoke" / "hello-smoke"
TEMPLATE = REPO / "configs" / "experiments" / "pilot-template.toml"
SMOKE_FREE = REPO / "configs" / "experiments" / "smoke-free.toml"


def write_results(run_dir: Path, rows: Iterable[dict[str, Any]]) -> None:
    """Write ``results.jsonl`` with the fields the analysis reads."""
    lines = [json.dumps(row, sort_keys=True) for row in rows]
    (run_dir / "results.jsonl").write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def result_row(
    task: str, condition: str, attempt: int, reward: float | None, *, valid: bool = True
) -> dict[str, Any]:
    return {
        "task_id": task,
        "condition": condition,
        "attempt": attempt,
        "reward": reward,
        "valid": valid,
        "status": "VALID" if valid else "INFRA_ERROR",
    }
