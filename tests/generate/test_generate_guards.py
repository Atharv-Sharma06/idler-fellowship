# These tests call impure APIs on purpose, to see them blocked.
# ruff: noqa: DTZ005, DTZ011, PTH109, PTH123, PTH208
"""The purity guard: family code cannot read the clock, environment, files or network."""

from __future__ import annotations

import datetime
import os
import random
import socket
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from gen_helpers import ImpureFamily

from cascadebench.generate import (
    GenerationConfig,
    MasterSeed,
    PurityViolation,
    generate,
    purity_guard,
    render_instance,
)
from cascadebench.generate.families.example_toy import ExampleToyFamily

IMPURE_CALLS: dict[str, Callable[[], Any]] = {
    "time.time": lambda: time.time(),
    "time.monotonic": lambda: time.monotonic(),
    "datetime.now": lambda: datetime.datetime.now(),
    "date.today": lambda: datetime.date.today(),
    "os.environ[]": lambda: os.environ["HOME"],
    "os.environ.get": lambda: os.environ.get("HOME"),
    "os.getenv": lambda: os.getenv("HOME"),
    "open": lambda: open(__file__, "rb"),  # noqa: SIM115
    "Path.read_text": lambda: Path(__file__).read_text(),
    "Path.exists": lambda: Path(__file__).exists(),
    "os.listdir": lambda: os.listdir("."),
    "os.getcwd": lambda: os.getcwd(),
    "socket": lambda: socket.socket(),
    "getaddrinfo": lambda: socket.getaddrinfo("localhost", 80),
    "random.random": lambda: random.random(),
    "random.Random": lambda: random.Random(1),
    "os.urandom": lambda: os.urandom(4),
    "uuid4": lambda: uuid.uuid4(),
    "subprocess.run": lambda: subprocess.run(["true"], check=False),
}


@pytest.mark.parametrize("label", sorted(IMPURE_CALLS))
def test_impure_calls_are_blocked(label: str) -> None:
    with purity_guard(), pytest.raises(PurityViolation):
        IMPURE_CALLS[label]()


def test_everything_is_restored_afterwards() -> None:
    real_environ = os.environ
    with purity_guard():
        pass
    assert os.environ is real_environ
    assert isinstance(time.time(), float)
    assert datetime.datetime.now().year >= 2026
    assert Path(__file__).exists()


def test_nested_and_disabled_guards() -> None:
    with purity_guard():
        with purity_guard():
            pass
        with pytest.raises(PurityViolation):
            time.time()
    with purity_guard(enabled=False):
        assert time.time() > 0


def test_the_toy_family_is_pure(seed: MasterSeed) -> None:
    rendered = render_instance(ExampleToyFamily(), seed, 0, GenerationConfig(), guard=True)
    assert rendered.files


def test_an_impure_family_is_refused_and_nothing_is_written(work: Path) -> None:
    with pytest.raises(PurityViolation, match=r"time\.time"):
        generate(ImpureFamily(), MasterSeed("impure", 1, public=True), [0, 1], work)
    assert not (work / "tasks").exists() or not any((work / "tasks").iterdir())
    assert not (work / "manifest.json").exists()
