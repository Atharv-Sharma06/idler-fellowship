"""The task around the workspace: Dockerfile with pinned digests, isolation overlay, ``test.sh``, ``task.toml`` spec.

Standard library only.  Everything that is the same for every engine cell lives here: the image
recipe (a pinned base image, a non-root ``agent`` user, a root-owned ``/app``, the SHA-256 of every
workspace file checked at build time so that Docker cannot silently reuse a stale file), the
network-isolation Compose overlay (imported from the framework, never copied), the reward policy of
``tests/test.sh`` and the family's part of ``task.toml``.

The workspace files themselves are written under ``environment/workspace/`` (a family with a build
context, ``build_context_files = True``); the verifier's files go under ``tests/`` and are uploaded
only into Harbor's separate verifier container.
"""

from __future__ import annotations

import hashlib
from typing import Any

from cascadebench.generate._pure import _ISOLATED_COMPOSE, _ISOLATED_COMPOSE_PATH

__all__ = [
    "AGENT_TIMEOUT_SEC",
    "BASE_IMAGE",
    "COMPOSE",
    "COMPOSE_PATH",
    "TEST_SCRIPT",
    "WORKSPACE",
    "dockerfile",
    "task_spec",
]

BASE_IMAGE = (
    "python:3.13-slim-bookworm@sha256:"
    "f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3"
)
WORKSPACE = "/app/workspace"
AGENT_TIMEOUT_SEC = 1500.0
COMPOSE = _ISOLATED_COMPOSE
COMPOSE_PATH = _ISOLATED_COMPOSE_PATH
DOCKERFILE_HEAD = f"""FROM {BASE_IMAGE}

RUN apt-get update \\
    && apt-get install -y --no-install-recommends tmux=3.3a-3 \\
    && rm -rf /var/lib/apt/lists/* \\
    && useradd --uid 10001 --create-home --shell /bin/bash agent \\
    && install -d -m 0755 -o root -g root /app

COPY --chown=10001:10001 workspace/ /app/workspace/
"""
TEST_SCRIPT = """#!/bin/bash
# Reward policy. The scorer turns every defect of the candidate into reward 0, so a wrong answer
# still ends in a reward file. A crash of the scorer itself (a bug, a missing reference) leaves
# no reward: Harbor then reports a verifier error, which is neither a pass nor a failed attempt.
# Only Harbor's separate verifier receives this script and the trusted reference.

python3 -I /tests/score.py /app/workspace > /logs/verifier/science_metrics.json || exit 1  # verifier-broken: the scorer crashed
python3 -I -c '
import json
reward = json.load(open("/logs/verifier/science_metrics.json"))["reward"]
if isinstance(reward, bool) or reward not in (0, 1):
    raise SystemExit(1)
print(reward)
' > /logs/verifier/reward.txt || exit 1  # verifier-broken: the scorer returned no valid reward
"""


def dockerfile(workspace_files: dict[str, str]) -> str:
    """The image recipe; the SHA-256 of every build-context file is checked at build time.

    Docker can reuse a stale copy of a build-context file whose name, size and mtime match
    (docs/harbor/tasks.md 4.3).  The Dockerfile text is always current, so pinning the digests
    here turns a stale file into a failed build instead of a silently wrong environment.
    """
    lines = " \\\n".join(
        f"        '{hashlib.sha256(workspace_files[name].encode()).hexdigest()}  {name}'"
        for name in sorted(workspace_files)
    )
    return (
        DOCKERFILE_HEAD
        + "RUN cd /app/workspace \\\n"
        + "    && printf '%s\\n' \\\n"
        + f"{lines} \\\n"
        + "    | sha256sum --check --strict - \\\n"
        + "    && chown -R agent:agent /app/workspace\n"
        + "WORKDIR /app/workspace\n"
    )


def task_spec(*, description: str, keywords: list[str], metadata: dict[str, Any]) -> dict[str, Any]:
    """The family's part of ``task.toml`` (identity, canary and digests are added by the framework)."""
    return {
        "description": description,
        "keywords": keywords,
        "metadata": metadata,
        "artifacts": [WORKSPACE],
        "agent": {"timeout_sec": AGENT_TIMEOUT_SEC, "user": "agent"},
        "verifier": {"timeout_sec": 120.0, "environment_mode": "separate"},
        "environment": {
            "build_timeout_sec": 600.0,
            "cpus": 1,
            "memory_mb": 1024,
            "workdir": WORKSPACE,
            "network_mode": "public",
        },
    }
