"""Shared fixtures for the cascadebench.harbor tests.

``fixtures/sample-job`` is a job directory assembled from real Harbor 0.28.0
trial directories recorded on this workstation (oracle and nop agents only):

=============================  ==================================================
trial directory                what it is
=============================  ==================================================
hello-smoke__LL9cjrP           oracle on the smoke task, reward 1.0
hello-smoke__c6A8EFA           nop on the smoke task, reward 0.0
h2-fail-solve__qAnw9vx         NonZeroAgentExitCodeError, graded (reward 0.0)
h2-timeout__KyjBqin            AgentTimeoutError, graded (reward 0.0)
h2-fail-noreward__RZACCPs      RewardFileNotFoundError, no reward
h2-reward-json__Bi5oBmD        reward.json with two keys
h2-broken-build__6NiFRk7       RuntimeError from docker compose, no reward
h2-sleep-00__EpeavCh           CancelledError (SIGINT)
h2-fast-01__QBRE8Vk            result.json truncated to half its size (damaged)
hello-smoke__7aXq6Cp           config.json, lock.json, trial.log only (as after SIGKILL)
=============================  ==================================================

The job-level ``config.json``, ``lock.json`` and ``result.json`` are those of
the oracle smoke job.  Only ``result.json``, ``config.json``, ``lock.json``,
``trial.log`` and ``exception.txt`` were copied; agent and verifier
subdirectories were not.  ``.scratch/runner/make_fixtures.sh`` rebuilt them.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SAMPLE_JOB = FIXTURES / "sample-job"


@pytest.fixture
def sample_job(tmp_path: Path) -> Path:
    """A private copy of the sample job directory, safe to modify."""
    target = tmp_path / "sample-job"
    shutil.copytree(SAMPLE_JOB, target)
    return target
