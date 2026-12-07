"""Property tests: rendering is pure and repeatable, and the toy's pieces agree."""

from __future__ import annotations

import hashlib
import re

from hypothesis import given, settings
from hypothesis import strategies as st

from cascadebench.generate import GenerationConfig, MasterSeed, _pure, render_instance
from cascadebench.generate.families.example_toy import ExampleToyFamily

PROFILE = settings.get_profile("cascadebench-generate")
FAMILY = ExampleToyFamily()
masters = st.integers(min_value=-(2**80), max_value=2**80)
indices = st.integers(min_value=0, max_value=10**6)


@settings(PROFILE)
@given(masters, indices, st.booleans(), st.sampled_from([0.0, 0.3, 0.9]))
def test_rendering_is_pure_and_repeatable(
    master: int, index: int, canary: bool, fraction: float
) -> None:
    seed = MasterSeed("prop", master, public=True)
    config = GenerationConfig(
        canary=GenerationConfig().canary if canary else None, held_out_fraction=fraction
    )
    first = render_instance(FAMILY, seed, index, config)
    second = render_instance(FAMILY, seed, index, config)
    assert first.identity == second.identity
    assert dict(first.params_json) == dict(second.params_json)
    assert dict(first.files) == dict(second.files)
    assert dict(first.controls) == dict(second.controls)
    assert (first.tree_digest, first.harbor_digest, first.controls_digest) == (
        second.tree_digest,
        second.harbor_digest,
        second.controls_digest,
    )
    assert first.tree_digest == _pure.tree_digest(first.files)
    assert first.identity.split == ("held-out" if _pure.is_held_out(
        first.identity.instance_seed, fraction) else "public")  # fmt: skip


@settings(PROFILE)
@given(masters, indices, indices)
def test_distinct_indices_give_distinct_instances(master: int, a: int, b: int) -> None:
    if a == b:
        return
    seed = MasterSeed("prop", master, public=True)
    one = render_instance(FAMILY, seed, a, GenerationConfig())
    two = render_instance(FAMILY, seed, b, GenerationConfig())
    assert one.name != two.name
    assert one.tree_digest != two.tree_digest
    assert one.harbor_digest != two.harbor_digest


def _shell_value(script: bytes) -> tuple[str, str]:
    match = re.search(rb"printf '([^']*)' '(\d+)' > /app/answer.txt", script)
    assert match, script
    return match.group(1).decode(), match.group(2).decode()


@settings(PROFILE)
@given(masters, indices)
def test_toy_instruction_solution_verifier_and_controls_agree(master: int, index: int) -> None:
    rendered = render_instance(FAMILY, MasterSeed("prop", master, public=True), index,
                               GenerationConfig())  # fmt: skip
    instruction = _pure.strip_canary(rendered.files["instruction.md"].content.decode())
    assert instruction.startswith("EXAMPLE ONLY - NOT A BENCHMARK TASK.")
    numbers = [int(n) for n in re.findall(r"^    (\d+)$", instruction, flags=re.MULTILINE)]
    params = rendered.params_json
    assert len(numbers) == params["n_terms"]
    assert all(1 <= n <= params["max_value"] for n in numbers)
    squares = "sum of the squares" in instruction
    assert squares == (params["operation"] == "sum-of-squares")
    answer = sum(n * n for n in numbers) if squares else sum(numbers)
    expected = f"{answer}\n".encode()
    test_sh = rendered.files["tests/test.sh"].content
    assert f"expected_sha256={hashlib.sha256(expected).hexdigest()}".encode() in test_sh
    assert f"expected_size={len(expected)}".encode() in test_sh
    fmt, value = _shell_value(rendered.files["solution/solve.sh"].content)
    assert (fmt, int(value)) == ("%s\\n", answer)
    fmt, value = _shell_value(rendered.controls["off-by-one.sh"].content)
    assert (fmt, int(value)) == ("%s\\n", answer + 1)
    fmt, value = _shell_value(rendered.controls["missing-newline.sh"].content)
    assert (fmt, int(value)) == ("%s", answer)
