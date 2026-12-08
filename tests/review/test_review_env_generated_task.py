"""Review (rev3): properties of the generated task that no other test pinned behaviourally.

The generator mutation campaign of the review (20 defects of ``fertilizer_core.py`` and
``fertilizer_analysis.py``) found five that only the byte-pinning golden tests killed or that
nothing killed: a scorer crash that no longer stops the verifier script (G06), a writable ``/app``
(G07), a root-owned workspace (G10), an agent timeout of three seconds (G12) and a flip flag that
is no longer checked against the realised data (G17).  These tests pin them by behaviour, so that
re-pinning the golden values after an intentional change cannot silently drop them.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from fractions import Fraction
from pathlib import Path

import pytest
from test_review_env_support import Instance

from cascadebench.generate._pure import _ISOLATED_COMPOSE
from cascadebench.generate.families import fertilizer_core as core
from cascadebench.seeds import DeterministicRNG, derive_seed


@pytest.mark.parametrize("index", [0, 1])
def test_the_generated_task_keeps_the_isolation_and_ownership_contract(index) -> None:
    instance = Instance(index)
    toml = tomllib.loads(instance.files["task.toml"].decode())
    assert toml["agent"] == {"timeout_sec": 300.0, "user": "agent"}
    assert (
        toml["verifier"]["environment_mode"] == "separate"
        and toml["verifier"]["timeout_sec"] == 60.0
    )
    assert (
        toml["artifacts"] == ["/app/workspace"]
        and toml["environment"]["workdir"] == "/app/workspace"
    )
    assert (
        toml["environment"]["network_mode"] == "public"
    )  # the overlay, not the policy, removes the network
    assert instance.files["environment/docker-compose.yaml"] == _ISOLATED_COMPOSE
    dockerfile = instance.files["environment/Dockerfile"].decode()
    assert (
        "useradd --uid 10001" in dockerfile
        and "install -d -m 0755 -o root -g root /app" in dockerfile
    )
    assert "COPY --chown=10001:10001 workspace/ /app/workspace/" in dockerfile
    assert (
        "chown agent:agent /app/workspace" in dockerfile
        and "sha256sum --check --strict -" in dockerfile
    )
    assert dockerfile.index("sha256sum --check") < dockerfile.index("WORKDIR /app/workspace")
    # nothing private is in the build context: only the Dockerfile, the overlay and the workspace
    context = {n for n in instance.files if n.startswith("environment/")}
    assert context == {
        "environment/Dockerfile", "environment/docker-compose.yaml",
        *(f"environment/workspace/{name}" for name in instance.workspace),
    }  # fmt: skip
    assert len(instance.workspace) == 9


def _verifier_script(tmp_path: Path, scorer: str) -> subprocess.CompletedProcess:
    """The generated tests/test.sh with its three absolute paths moved into ``tmp_path``."""
    text = Instance(0).files["tests/test.sh"].decode()
    root = tmp_path / "root"
    (root / "tests").mkdir(parents=True)
    (root / "logs" / "verifier").mkdir(parents=True)
    (root / "app" / "workspace").mkdir(parents=True)
    (root / "tests" / "score.py").write_text(scorer)
    text = text.replace("/tests/", f"{root}/tests/").replace(
        "/logs/verifier/", f"{root}/logs/verifier/"
    )
    text = text.replace("/app/workspace", f"{root}/app/workspace").replace(
        "python3 -I", f"{sys.executable} -I"
    )
    script = tmp_path / "test.sh"
    script.write_text(text)
    return subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, timeout=60, check=False
    )


def test_a_crashing_scorer_leaves_no_reward_and_a_bad_reward_leaves_none_either(tmp_path) -> None:
    """Harbor must report a verifier error, never a 0 or a 1, when the scorer itself fails."""
    cases = {
        "crash": "raise RuntimeError('scorer bug')\n",
        "reward-two": 'import json; print(json.dumps({"reward": 2}))\n',
        "reward-true": 'import json; print(json.dumps({"reward": True}))\n',
        "not-json": "print('hello')\n",
    }
    for label, scorer in cases.items():
        case = tmp_path / label
        case.mkdir()
        _verifier_script(case, scorer)
        reward = case / "root" / "logs" / "verifier" / "reward.txt"
        assert not reward.exists() or reward.read_text().strip() == "", label
    case = tmp_path / "good"
    case.mkdir()
    _verifier_script(case, 'import json; print(json.dumps({"reward": 1}))\n')
    assert (case / "root" / "logs" / "verifier" / "reward.txt").read_text().strip() == "1"


def test_the_flip_flag_equals_the_realised_change_of_direction() -> None:
    """FIRST_ENVIRONMENT.md section 6: 'the flip flag is true exactly when the direction of the
    faulty treatment differs between the two states' (no test checked it: mutant G17)."""
    flips = 0
    for index in range(4000):
        seed = derive_seed(99, "rev3-flip", index)
        rows, design = core.draw_register(DeterministicRNG(seed, "render"))
        invalid = set(design["invalid_ids"])
        before, after = core._means(rows, set()), core._means(rows, invalid)
        faulty, other = (
            design["faulty_treatment"],
            ("fertilizer_b" if design["faulty_treatment"] == "fertilizer_a" else "fertilizer_a"),
        )
        direction = lambda means, t: (means[t] > means["control"]) - (means[t] < means["control"])  # noqa: E731
        changed = direction(before, faulty) != direction(after, faulty)
        assert changed == design["flips"], (index, design)
        assert direction(before, other) == direction(after, other)
        for treatment in ("fertilizer_a", "fertilizer_b"):
            assert abs(before[treatment] - before["control"]) >= Fraction(3, 2)
            assert abs(after[treatment] - after["control"]) >= Fraction(3, 2)
        flips += design["flips"]
    assert 1800 < flips < 2200  # about half of the designs flip the conclusion
