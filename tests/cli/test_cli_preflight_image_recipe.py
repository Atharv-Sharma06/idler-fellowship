"""The condition of the launch preflight's isolation probe (``scripts/pilot_preflight.sh``, ``chk_isolation``).

The probe runs one Harbor trial of the spec's first task and its verdict stands for every task built
from the same image recipe.  Every instance of an engine cell pins the SHA-256 of each of its
workspace files in its Dockerfile (``engine/workspace.py``), so the Dockerfiles of two instances
always differ and the old condition (the Dockerfile and the compose file byte for byte) failed on any
pool of ``cascade-c1d1`` (the independent check of 1.4.0, ISO-1).  The recipe is the Dockerfile
without those pin lines, and the compose overlay: the same for every instance of a family, different
as soon as the base image, an install, the user, the copy or the overlay differ.  The mode
``--image-recipes`` prints the same digest that ``chk_isolation`` compares, without Docker.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from cascadebench.generate import GenerationConfig, MasterSeed, generate, get_family

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "pilot_preflight.sh"
SEED = MasterSeed("preflight-recipe", 4242, public=True)


def recipes(*tasks: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), "--image-recipes", *map(str, tasks)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
        check=False,
    )


def old_condition(*tasks: Path) -> int:
    """The number of distinct Dockerfile + docker-compose.yaml pairs (the condition before ISO-1)."""
    return len(
        {
            hashlib.sha256(
                (t / "environment/Dockerfile").read_bytes()
                + (t / "environment/docker-compose.yaml").read_bytes()
            ).hexdigest()
            for t in tasks
        }
    )


@pytest.fixture(scope="module")
def pool(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    """Two trios of ``cascade-c1d1``: correction, control and clean of a T1 and of a T2 pair."""
    root = tmp_path_factory.mktemp("c1d1-pool")
    generate(get_family("cascade-c1d1"), SEED, [0, 1, 2, 3, 4, 5], root, GenerationConfig())
    tasks = sorted((root / "tasks").iterdir(), key=lambda p: int(p.name.split("-")[1]))
    assert [t.name.split("-")[1] for t in tasks] == ["0", "1", "2", "3", "4", "5"]
    return tasks


@pytest.fixture(scope="module")
def fertilizer(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    root = tmp_path_factory.mktemp("fertilizer-pool")
    generate(get_family("fertilizer-measurements"), SEED, [0, 1, 2, 3], root, GenerationConfig())
    return sorted((root / "tasks").iterdir())


def test_a_c1d1_pool_of_two_trios_has_one_image_recipe(pool: list[Path]) -> None:
    assert old_condition(*pool) > 1  # the pins differ: the old condition failed on every such pool
    done = recipes(*pool)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip().splitlines()[-1] == "same=1 recipes=1 tasks=6"
    digests = {line.split()[0] for line in done.stdout.splitlines()[:-1]}
    assert len(digests) == 1


def test_the_recipe_leaves_out_only_the_pin_lines(pool: list[Path]) -> None:
    text = (pool[0] / "environment/Dockerfile").read_text()
    pins = re.findall(r"^\s*'[0-9a-f]{64}  [^']+' \\$", text, flags=re.MULTILINE)
    assert len(pins) >= 10  # one per workspace file
    kept = [line for line in text.splitlines() if line not in pins]
    for needed in ("FROM python:", "RUN apt-get", "COPY --chown", "sha256sum --check", "WORKDIR"):
        assert any(needed in line for line in kept), needed


@pytest.mark.parametrize(
    ("what", "change"),
    [
        ("base image", lambda t: t.replace("FROM python:3.13-slim", "FROM python:3.12-slim", 1)),
        ("an install", lambda t: t.replace("tmux=3.3a-3", "tmux=3.3a-3 curl", 1)),
        ("the user", lambda t: t.replace("--uid 10001", "--uid 0", 1)),
        ("the copy", lambda t: t.replace("COPY --chown=10001:10001 workspace/", "COPY . ", 1)),
        ("an added line", lambda t: t.replace("WORKDIR", "USER root\nWORKDIR", 1)),
    ],
)
def test_a_real_difference_of_the_dockerfile_still_fails(
    pool: list[Path], tmp_path: Path, what: str, change
) -> None:
    other = tmp_path / "other"
    shutil.copytree(pool[4], other)
    dockerfile = other / "environment/Dockerfile"
    changed = change(dockerfile.read_text())
    assert changed != dockerfile.read_text(), what
    dockerfile.write_text(changed)
    done = recipes(*pool, other)
    assert done.returncode == 1, what
    assert done.stdout.strip().splitlines()[-1] == "same=0 recipes=2 tasks=7"


def test_a_different_overlay_still_fails(pool: list[Path], tmp_path: Path) -> None:
    other = tmp_path / "other"
    shutil.copytree(pool[1], other)
    compose = other / "environment/docker-compose.yaml"
    compose.write_text(compose.read_text().replace("network_mode: none", "network_mode: bridge"))
    assert recipes(pool[0], other).returncode == 1


def test_the_fertilizer_family_keeps_its_verdict(fertilizer: list[Path], pool: list[Path]) -> None:
    # a correction and its control share every byte of the image: the same recipe, as before
    pair = fertilizer[:2]
    assert old_condition(*pair) == 1
    assert recipes(*pair).returncode == 0
    # instances of one family differ only in their pins; two families differ in the recipe itself
    assert recipes(*fertilizer).returncode == 0
    assert recipes(fertilizer[0], pool[0]).returncode == 1


def test_chk_isolation_compares_the_recipe_that_the_mode_prints() -> None:
    script = SCRIPT.read_text()
    body = script.split("chk_isolation() {", 1)[1].split("\n}\n", 1)[0]
    assert 'ref="$(image_recipe "$first")"' in body
    assert '[ "$(image_recipe "$t")" = "$ref" ] || same=0' in body
    assert "probe each distinct image" in body  # a real difference still fails the gate
    assert 'Dockerfile" "$first/environment/docker-compose.yaml"' not in body
