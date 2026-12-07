"""Tests for cascadebench.seeds: golden values, a reference model, properties, hash-seed independence."""

from __future__ import annotations

import ast
import copy
import hashlib
import inspect
import json
import math
import os
import pickle
import runpy
import shutil
import struct
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cascadebench import seeds
from cascadebench.seeds import DeterministicRNG, derive_seed

CORE = settings.get_profile("cascadebench-core")
HELPERS = Path(__file__).resolve().parent / "helpers"
SOURCE_ROOT = Path(seeds.__file__).resolve().parents[1]


def other_python_versions() -> list[str]:
    """Other CPython 3.x interpreters on PATH (the module itself needs 3.10 or newer)."""
    found = []
    for minor in range(10, 25):
        interpreter = shutil.which(f"python3.{minor}")
        if interpreter is not None and (3, minor) != sys.version_info[:2]:
            found.append(interpreter)
    return found


# --------------------------------------------------------------------------- golden values
#
# These constants pin the exact output of the frozen algorithms.  They were produced by the
# module, cross-checked against the naive reference implementation below, and (for the first
# derive_seed rows and the key stream) against `printf ... | sha256sum`.  If one of these tests
# fails, the change is a breaking change to every seed-derived artefact: do not update the
# constants, add a new versioned domain instead.

DERIVE_GOLDEN: list[tuple[tuple[Any, ...], dict[str, int], int]] = [
    ((0,), {}, 17032563629805825463),
    ((42, "task", 7), {}, 7168163054805517244),
    ((42, "task", 7), {"bits": 32}, 1668968017),
    (
        (42, "task", 7),
        {"bits": 256},
        44995288750854403150489088219084540764882955379336181423846834957557284020462,
    ),
    ((-1, "\xfcn\xef-c\xf8d\xe9 \U00002713", 2**70), {}, 2833444908581424670),
    ((2**64, "", 0, -(2**65)), {}, 8059899541210964933),
    ((1, "a", "b"), {}, 13882528187275005519),
    ((1, "ab"), {}, 3452372084827617626),
    ((1, 1), {}, 4602534768548268922),
    ((1, "1"), {}, 6121492395201992746),
]

RNG_GOLDEN: dict[str, Any] = {
    "randbytes40": (
        "8e3bed02b72b5f23c2454395d21e99597b43c3c4509e769e9147a044b8984985938192debacbe018"
    ),
    "randbits": [1, 78, 13, 7352, 2246854911023737358, 1171005187872422568665475975914],
    "randbelow": [0, 1, 2, 6, 841, 10776755787099178229],
    "randint": [0, -2, 5, 4, 1, -2, 4, -2, -1, -2],
    "random": ["0x1.3d97decba873dp-1", "0x1.8489b54b6c48cp-2", "0x1.9c5be08d6d81ap-1"],
    "uniform": "-0x1.01255941c142cp+1",
    "choice": ["alpha", "gamma", "alpha", "gamma", "delta", "alpha"],
    "shuffle": [1, 11, 0, 5, 7, 9, 10, 4, 2, 6, 8, 3],
    "sample_range": [950, 621, 983, 558, 143, 914, 244, 228],
    "sample_all": "fjbgedicha",
    "position": 171,
}

SPAWN_GOLDEN = [13906819382746412925, 12277486909301366009, 15274293734466408510]


def golden_battery(rng: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    out["randbytes40"] = rng.randbytes(40).hex()
    out["randbits"] = [rng.randbits(k) for k in (1, 7, 8, 13, 64, 100)]
    out["randbelow"] = [rng.randbelow(n) for n in (1, 2, 3, 10, 1000, 2**64 + 1)]
    out["randint"] = [rng.randint(-5, 5) for _ in range(10)]
    out["random"] = [rng.random().hex() for _ in range(3)]
    out["uniform"] = rng.uniform(-2.5, 7.25).hex()
    out["choice"] = [rng.choice(["alpha", "beta", "gamma", "delta"]) for _ in range(6)]
    deck = list(range(12))
    rng.shuffle(deck)
    out["shuffle"] = deck
    out["sample_range"] = rng.sample(range(1000), 8)
    out["sample_all"] = "".join(rng.sample("abcdefghij", 10))
    out["position"] = rng.position
    return out


# --------------------------------------------------------------------------- reference model
#
# A deliberately naive re-implementation of the specification in the module docstring: the key
# stream is produced one byte at a time and `sample` shuffles a dense list of positions.


def ref_part(part: int | str) -> bytes:
    if isinstance(part, int):
        magnitude = abs(part)
        digits = b""
        while magnitude:
            digits = bytes([magnitude & 0xFF]) + digits
            magnitude >>= 8
        body = (b"\x01" if part < 0 else b"\x00") + digits
        return b"i" + struct.pack(">Q", len(body)) + body
    body = part.encode("utf-8")
    return b"s" + struct.pack(">Q", len(body)) + body


def ref_preimage(domain: bytes, parts: tuple[Any, ...]) -> bytes:
    head = struct.pack(">Q", len(domain)) + domain + struct.pack(">Q", len(parts))
    return head + b"".join(ref_part(part) for part in parts)


def ref_derive(master: int, *namespace: Any, bits: int = 64) -> int:
    preimage = ref_preimage(b"cascadebench.seeds.derive_seed.v1", (master, *namespace))
    return int(hashlib.sha256(preimage).hexdigest(), 16) >> (256 - bits)


class ReferenceRNG:
    def __init__(self, seed: int, *namespace: Any) -> None:
        preimage = ref_preimage(b"cascadebench.seeds.rng.v1", (seed, *namespace))
        self.key = hashlib.sha256(preimage).digest()
        self.position = 0

    def randbytes(self, n: int) -> bytes:
        out = bytearray()
        for _ in range(n):
            block, offset = divmod(self.position, 32)
            out.append(hashlib.sha256(self.key + struct.pack(">Q", block)).digest()[offset])
            self.position += 1
        return bytes(out)

    def randbits(self, k: int) -> int:
        if k == 0:
            return 0
        n = -(-k // 8)
        return int.from_bytes(self.randbytes(n), "big") >> (8 * n - k)

    def randbelow(self, n: int) -> int:
        k = (n - 1).bit_length()
        while True:
            value = self.randbits(k)
            if value < n:
                return value

    def randint(self, a: int, b: int) -> int:
        return a + self.randbelow(b - a + 1)

    def random(self) -> float:
        return self.randbits(53) / 9007199254740992.0

    def uniform(self, a: float, b: float) -> float:
        return a + (b - a) * self.random()

    def choice(self, seq: Any) -> Any:
        return seq[self.randbelow(len(seq))]

    def shuffle(self, x: list[Any]) -> None:
        for i in range(len(x) - 1, 0, -1):
            j = self.randbelow(i + 1)
            x[i], x[j] = x[j], x[i]

    def sample(self, seq: Any, k: int) -> list[Any]:
        pool = list(range(len(seq)))
        for i in range(k):
            j = i + self.randbelow(len(seq) - i)
            pool[i], pool[j] = pool[j], pool[i]
        return [seq[p] for p in pool[:k]]


path_parts = st.one_of(st.integers(), st.text(max_size=20))
paths = st.lists(path_parts, max_size=5).map(tuple)
finite = st.floats(allow_nan=False, allow_infinity=False, min_value=-1e150, max_value=1e150)

operations = st.lists(
    st.one_of(
        st.tuples(st.just("randbytes"), st.integers(0, 100)),
        st.tuples(st.just("randbits"), st.integers(0, 300)),
        st.tuples(st.just("randbelow"), st.integers(1, 2**70)),
        st.tuples(st.just("randint"), st.integers(-(10**9), 10**9), st.integers(0, 10**9)),
        st.tuples(st.just("random")),
        st.tuples(st.just("uniform"), finite, finite),
        st.tuples(st.just("choice"), st.integers(1, 50)),
        st.tuples(st.just("shuffle"), st.integers(0, 40)),
        st.tuples(st.just("sample"), st.integers(0, 60), st.integers(0, 60)),
    ),
    max_size=25,
)


def run_operation(rng: Any, operation: tuple[Any, ...]) -> Any:
    name, *args = operation
    if name == "randint":
        low, span = args
        return rng.randint(low, low + span)
    if name == "choice":
        return rng.choice(range(args[0]))
    if name == "shuffle":
        items = list(range(args[0]))
        rng.shuffle(items)
        return items
    if name == "sample":
        size, count = max(args), min(args)
        return rng.sample(range(size), count)
    if name == "uniform":
        return rng.uniform(*args).hex()
    if name == "random":
        return rng.random().hex()
    return getattr(rng, name)(*args)


# --------------------------------------------------------------------------- derive_seed


@pytest.mark.parametrize(("args", "kwargs", "expected"), DERIVE_GOLDEN)
def test_derive_seed_golden(args: tuple[Any, ...], kwargs: dict[str, int], expected: int) -> None:
    assert derive_seed(*args, **kwargs) == expected


def test_derive_seed_matches_the_documented_byte_layout() -> None:
    domain = b"cascadebench.seeds.derive_seed.v1"
    preimage = (
        (33).to_bytes(8, "big")
        + domain
        + (3).to_bytes(8, "big")
        + b"i"
        + (2).to_bytes(8, "big")
        + b"\x00\x2a"
        + b"s"
        + (4).to_bytes(8, "big")
        + b"task"
        + b"i"
        + (2).to_bytes(8, "big")
        + b"\x00\x07"
    )
    assert len(domain) == 33
    digest = hashlib.sha256(preimage).digest()
    # Independently confirmed with coreutils: printf ... | sha256sum.
    assert digest.hex() == "637a6e51ddc303bcd7085fe6e68f8ca550611e1e628320b53c46ec4d984920ee"
    assert derive_seed(42, "task", 7) == int.from_bytes(digest[:8], "big")
    assert derive_seed(42, "task", 7, bits=256) == int.from_bytes(digest, "big")


def test_derive_seed_integer_encoding_edge_cases() -> None:
    # Zero has an empty magnitude, negative numbers a sign byte, and the magnitude has no
    # leading zero bytes: 255 is one byte and 256 is two.
    assert seeds._encode_part(0, 0) == b"i" + (1).to_bytes(8, "big") + b"\x00"
    assert seeds._encode_part(-1, 0) == b"i" + (2).to_bytes(8, "big") + b"\x01\x01"
    assert seeds._encode_part(255, 0) == b"i" + (2).to_bytes(8, "big") + b"\x00\xff"
    assert seeds._encode_part(256, 0) == b"i" + (3).to_bytes(8, "big") + b"\x00\x01\x00"
    assert seeds._encode_part("", 0) == b"s" + (0).to_bytes(8, "big")
    assert seeds._encode_part("\xe9", 0) == b"s" + (2).to_bytes(8, "big") + b"\xc3\xa9"


@given(master=st.integers(), namespace=paths, bits=st.integers(1, 256))
@CORE
def test_derive_seed_matches_reference_and_is_a_prefix(
    master: int, namespace: tuple[Any, ...], bits: int
) -> None:
    value = derive_seed(master, *namespace, bits=bits)
    assert value == ref_derive(master, *namespace, bits=bits)
    assert 0 <= value < 2**bits
    assert value == derive_seed(master, *namespace, bits=256) >> (256 - bits)


def decode_preimage(data: bytes) -> tuple[bytes, tuple[Any, ...]]:
    """Inverse of the documented preimage encoding; proves that the encoding is unambiguous."""

    def take(count: int) -> bytes:
        nonlocal offset
        piece = data[offset : offset + count]
        assert len(piece) == count
        offset += count
        return piece

    offset = 0
    domain = take(int.from_bytes(take(8), "big"))
    count = int.from_bytes(take(8), "big")
    parts: list[Any] = []
    for _ in range(count):
        tag = take(1)
        body = take(int.from_bytes(take(8), "big"))
        if tag == b"i":
            magnitude = int.from_bytes(body[1:], "big")
            parts.append(-magnitude if body[0] else magnitude)
        else:
            assert tag == b"s"
            parts.append(body.decode("utf-8"))
    assert offset == len(data)
    return domain, tuple(parts)


@given(domain=st.binary(max_size=40), parts=paths)
@CORE
def test_preimage_encoding_is_injective(domain: bytes, parts: tuple[Any, ...]) -> None:
    encoded = seeds._preimage(domain, parts)
    assert encoded == ref_preimage(domain, parts)
    decoded_domain, decoded_parts = decode_preimage(encoded)
    assert decoded_domain == domain
    assert decoded_parts == parts
    assert [type(part) for part in decoded_parts] == [type(part) for part in parts]


def test_derive_seed_separates_confusable_paths() -> None:
    confusable = [
        (1,),
        (1, ""),
        (1, "", ""),
        (1, "a", "b"),
        (1, "ab"),
        (1, "a", "", "b"),
        (1, 1),
        (1, "1"),
        (1, -1),
        (1, 256),
        (1, 1, 0),
        (1, "s"),
        (1, "i"),
        (11,),
        (-1,),
        (1, "\x00"),
        (1, "\x00\x00"),
        (1, "e\U00000301"),
        (1, "\xe9"),
    ]
    values = [derive_seed(*path, bits=256) for path in confusable]
    assert len(set(values)) == len(confusable)
    # The seed generator's key uses a different domain than derive_seed.
    assert DeterministicRNG(1)._key != derive_seed(1, bits=256).to_bytes(32, "big")


@pytest.mark.parametrize(
    ("args", "kwargs", "error"),
    [
        ((True,), {}, TypeError),
        ((1.0,), {}, TypeError),
        (("1",), {}, TypeError),
        ((None,), {}, TypeError),
        ((1, None), {}, TypeError),
        ((1, 2.5), {}, TypeError),
        ((1, b"bytes"), {}, TypeError),
        ((1, False), {}, TypeError),
        ((1, ("a",)), {}, TypeError),
        ((1, "lone \ud800 surrogate"), {}, ValueError),
        ((1,), {"bits": 0}, ValueError),
        ((1,), {"bits": 257}, ValueError),
        ((1,), {"bits": -8}, ValueError),
        ((1,), {"bits": 64.0}, TypeError),
        ((1,), {"bits": True}, TypeError),
    ],
)
def test_derive_seed_rejects_bad_input(
    args: tuple[Any, ...], kwargs: dict[str, Any], error: type[Exception]
) -> None:
    with pytest.raises(error):
        derive_seed(*args, **kwargs)


def test_derive_seed_has_no_default_master_seed() -> None:
    with pytest.raises(TypeError):
        derive_seed()  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        DeterministicRNG()  # type: ignore[call-arg]


# --------------------------------------------------------------------------- the generator


def test_rng_golden_values() -> None:
    assert golden_battery(DeterministicRNG(20261205, "golden")) == RNG_GOLDEN


def test_rng_golden_values_match_the_reference_model() -> None:
    assert golden_battery(ReferenceRNG(20261205, "golden")) == RNG_GOLDEN


def test_spawn_golden_values() -> None:
    child = DeterministicRNG(20261205, "golden").spawn("child", 3)
    assert [child.randbits(64) for _ in range(3)] == SPAWN_GOLDEN


def test_key_stream_matches_the_documented_construction() -> None:
    key = hashlib.sha256(ref_preimage(b"cascadebench.seeds.rng.v1", (42, "task", 7))).digest()
    # Independently confirmed with coreutils: printf ... | sha256sum.
    assert key.hex() == "3075beba101f73b6258e5ac433aea5b90778570bed3f8f94cd4df908e80f1420"
    expected = b"".join(
        hashlib.sha256(key + block.to_bytes(8, "big")).digest() for block in range(3)
    )
    assert expected.hex().startswith(
        "abfcfbecc471e66568f94913d71c018da246754e0631af94ba817d8afd5e9913"
        "f9189cba09f60b60b6e4d2d487371ecaf738ffc80c0b22162b8d0d48dc2df59a"
    )
    assert DeterministicRNG(42, "task", 7).randbytes(96) == expected
    # Reading the same bytes in pieces of any size gives the same stream.
    pieces = DeterministicRNG(42, "task", 7)
    assert b"".join(pieces.randbytes(size) for size in (1, 0, 30, 2, 33, 30)) == expected


@given(seed=st.integers(), namespace=paths, ops=operations)
@CORE
def test_rng_matches_reference_model(
    seed: int, namespace: tuple[Any, ...], ops: list[tuple[Any, ...]]
) -> None:
    rng = DeterministicRNG(seed, *namespace)
    reference = ReferenceRNG(seed, *namespace)
    for operation in ops:
        assert run_operation(rng, operation) == run_operation(reference, operation), operation
        assert rng.position == reference.position


@given(seed=st.integers(), namespace=paths, ops=operations)
@CORE
def test_same_path_gives_the_same_stream(
    seed: int, namespace: tuple[Any, ...], ops: list[tuple[Any, ...]]
) -> None:
    first = DeterministicRNG(seed, *namespace)
    second = DeterministicRNG(seed, *namespace)
    assert [run_operation(first, op) for op in ops] == [run_operation(second, op) for op in ops]


def test_different_paths_give_different_streams() -> None:
    streams = {
        DeterministicRNG(*path).randbytes(32)
        for path in [(1,), (2,), (1, "a"), (1, "b"), (1, "a", "b"), (1, "ab"), (1, 1), (1, "1")]
    }
    assert len(streams) == 8


def test_properties_report_the_path_and_position() -> None:
    rng = DeterministicRNG(5, "a", 2)
    assert (rng.seed, rng.namespace, rng.position) == (5, ("a", 2), 0)
    rng.randbits(9)
    assert rng.position == 2
    assert repr(rng) == "DeterministicRNG(seed=5, namespace=('a', 2), position=2)"


@given(seed=st.integers(), k=st.integers(0, 600))
@CORE
def test_randbits_range_and_consumption(seed: int, k: int) -> None:
    rng = DeterministicRNG(seed)
    value = rng.randbits(k)
    assert 0 <= value < 2**k
    assert rng.position == -(-k // 8)


@given(seed=st.integers(), n=st.integers(1, 2**200))
@CORE
def test_randbelow_is_in_range(seed: int, n: int) -> None:
    assert 0 <= DeterministicRNG(seed).randbelow(n) < n


def test_degenerate_draws_consume_nothing() -> None:
    rng = DeterministicRNG(3)
    assert rng.randbits(0) == 0
    assert rng.randbelow(1) == 0
    assert rng.randint(7, 7) == 7
    assert rng.choice(["only"]) == "only"
    assert rng.sample([1, 2, 3], 0) == []
    assert rng.randbytes(0) == b""
    single = ["x"]
    rng.shuffle(single)
    assert rng.position == 0


@given(seed=st.integers(), low=st.integers(-(10**30), 10**30), span=st.integers(0, 10**30))
@CORE
def test_randint_is_inclusive_and_in_range(seed: int, low: int, span: int) -> None:
    assert low <= DeterministicRNG(seed).randint(low, low + span) <= low + span


def test_randint_reaches_both_ends() -> None:
    rng = DeterministicRNG(11)
    seen = {rng.randint(-2, 2) for _ in range(400)}
    assert seen == {-2, -1, 0, 1, 2}


@given(seed=st.integers())
@CORE
def test_random_is_53_bits_in_unit_interval(seed: int) -> None:
    value = DeterministicRNG(seed).random()
    assert 0.0 <= value < 1.0
    assert value == DeterministicRNG(seed).randbits(53) / 2**53
    assert (value * 2**53).is_integer()


@given(seed=st.integers(), a=finite, b=finite)
@CORE
def test_uniform_stays_between_its_bounds(seed: int, a: float, b: float) -> None:
    value = DeterministicRNG(seed).uniform(a, b)
    assert min(a, b) <= value <= max(a, b)


@given(seed=st.integers(), items=st.lists(st.integers(), max_size=60))
@CORE
def test_shuffle_is_a_permutation_in_place(seed: int, items: list[int]) -> None:
    shuffled = list(items)
    assert DeterministicRNG(seed).shuffle(shuffled) is None
    assert Counter(shuffled) == Counter(items)


@given(seed=st.integers(), size=st.integers(0, 80), data=st.data())
@CORE
def test_sample_draws_distinct_positions(seed: int, size: int, data: st.DataObject) -> None:
    count = data.draw(st.integers(0, size))
    population = [f"item-{index}" for index in range(size)]
    picked = DeterministicRNG(seed).sample(population, count)
    assert len(picked) == count
    assert len(set(picked)) == count
    assert set(picked) <= set(population)
    assert population == [f"item-{index}" for index in range(size)]


def test_sample_handles_huge_populations_without_copying() -> None:
    picked = DeterministicRNG(1).sample(range(10**15), 6)
    assert len(set(picked)) == 6
    assert all(0 <= value < 10**15 for value in picked)


def test_sample_keeps_duplicate_values_at_distinct_positions() -> None:
    assert sorted(DeterministicRNG(4).sample(["x", "x", "y"], 3)) == ["x", "x", "y"]


def test_choice_works_on_any_ordered_sequence() -> None:
    rng = DeterministicRNG(8)
    assert rng.choice("abc") in "abc"
    assert rng.choice((1, 2, 3)) in (1, 2, 3)
    assert rng.choice(range(5, 10)) in range(5, 10)


@pytest.mark.parametrize(
    ("call", "error"),
    [
        (lambda r: r.randbits(-1), ValueError),
        (lambda r: r.randbits(1.0), TypeError),
        (lambda r: r.randbits(True), TypeError),
        (lambda r: r.randbytes(-1), ValueError),
        (lambda r: r.randbytes("3"), TypeError),
        (lambda r: r.randbelow(0), ValueError),
        (lambda r: r.randbelow(-5), ValueError),
        (lambda r: r.randbelow(2.0), TypeError),
        (lambda r: r.randint(3, 2), ValueError),
        (lambda r: r.randint(1.5, 2), TypeError),
        (lambda r: r.uniform(0.0, float("inf")), ValueError),
        (lambda r: r.uniform(float("nan"), 1.0), ValueError),
        (lambda r: r.uniform(-1e308, 1e308), ValueError),
        (lambda r: r.choice([]), IndexError),
        (lambda r: r.choice({"a", "b"}), TypeError),
        (lambda r: r.choice(frozenset({"a"})), TypeError),
        (lambda r: r.choice({"a": 1}), TypeError),
        (lambda r: r.choice({"a": 1}.keys()), TypeError),
        (lambda r: r.choice(iter([1, 2])), TypeError),
        (lambda r: r.choice(5), TypeError),
        (lambda r: r.shuffle({1, 2, 3}), TypeError),
        (lambda r: r.shuffle((1, 2, 3)), TypeError),
        (lambda r: r.shuffle("abc"), TypeError),
        (lambda r: r.shuffle({0: "a", 1: "b"}), TypeError),
        (lambda r: r.sample({1, 2, 3}, 2), TypeError),
        (lambda r: r.sample({"a": 1}, 1), TypeError),
        (lambda r: r.sample([1, 2, 3], 4), ValueError),
        (lambda r: r.sample([1, 2, 3], -1), ValueError),
        (lambda r: r.sample([1, 2, 3], 1.0), TypeError),
        (lambda r: r.sample((x for x in range(3)), 1), TypeError),
        (lambda r: r.spawn(), ValueError),
        (lambda r: r.spawn(1.5), TypeError),
        (lambda r: r.spawn(True), TypeError),
    ],
)
def test_rng_rejects_bad_input(call: Any, error: type[Exception]) -> None:
    rng = DeterministicRNG(1)
    with pytest.raises(error):
        call(rng)
    # A rejected call must not have consumed anything.
    assert rng.position == 0


@pytest.mark.parametrize("seed", [True, 1.0, "1", None, b"1"])
def test_rng_rejects_non_integer_seeds(seed: Any) -> None:
    with pytest.raises(TypeError):
        DeterministicRNG(seed)


def test_integer_like_arguments_are_accepted() -> None:
    class Index:
        def __index__(self) -> int:
            return 10

    assert 0 <= DeterministicRNG(1).randbelow(Index()) < 10  # type: ignore[arg-type]


# --------------------------------------------------------------------------- spawn


@given(seed=st.integers(), parent=paths, child=paths.filter(bool))
@CORE
def test_spawn_extends_the_path(seed: int, parent: tuple[Any, ...], child: tuple[Any, ...]) -> None:
    spawned = DeterministicRNG(seed, *parent).spawn(*child)
    direct = DeterministicRNG(seed, *parent, *child)
    assert spawned.namespace == direct.namespace == (*parent, *child)
    assert spawned.randbytes(48) == direct.randbytes(48)


@given(seed=st.integers(), consumed=st.integers(0, 200))
@CORE
def test_spawn_ignores_and_preserves_the_parent_position(seed: int, consumed: int) -> None:
    fresh = DeterministicRNG(seed).spawn("child").randbytes(40)
    parent = DeterministicRNG(seed)
    parent.randbytes(consumed)
    assert parent.spawn("child").randbytes(40) == fresh
    assert parent.position == consumed
    untouched = DeterministicRNG(seed)
    untouched.randbytes(consumed)
    assert parent.randbytes(16) == untouched.randbytes(16)


def test_spawned_streams_are_distinct_from_each_other_and_from_the_parent() -> None:
    parent = DeterministicRNG(99, "root")
    streams = [parent.randbytes(32)]
    streams += [parent.spawn(name).randbytes(32) for name in ("a", "b", 0, 1, "0")]
    streams.append(parent.spawn("a").spawn("b").randbytes(32))
    streams.append(parent.spawn("a", "b", "c").randbytes(32))
    assert len(set(streams)) == len(streams)
    assert parent.spawn("a").spawn("b").randbytes(8) == parent.spawn("a", "b").randbytes(8)


def test_copies_continue_the_same_stream() -> None:
    rng = DeterministicRNG(6, "copy")
    rng.randbytes(45)
    clones = [copy.copy(rng), copy.deepcopy(rng), pickle.loads(pickle.dumps(rng))]
    expected = rng.randbytes(70)
    for clone in clones:
        assert clone.randbytes(70) == expected
        assert clone.position == rng.position


# --------------------------------------------------------------------------- distribution checks
#
# The seeds are fixed, so these tests are deterministic.  They exist to catch algorithmic
# mistakes that the reference model would share only if the specification itself were wrong:
# modulo bias, Sattolo's variant of the shuffle, off-by-one ranges.


def chi_square(counts: Counter[Any], categories: int, total: int) -> float:
    expected = total / categories
    return sum((counts[key] - expected) ** 2 / expected for key in counts) + expected * (
        categories - len(counts)
    )


def test_randbelow_is_uniform_for_a_non_power_of_two() -> None:
    rng = DeterministicRNG(2024, "uniformity")
    counts = Counter(rng.randbelow(6) for _ in range(60_000))
    assert sorted(counts) == [0, 1, 2, 3, 4, 5]
    assert chi_square(counts, 6, 60_000) < 25.0


def test_shuffle_produces_every_permutation_equally_often() -> None:
    rng = DeterministicRNG(2024, "shuffle")
    counts: Counter[tuple[int, ...]] = Counter()
    for _ in range(48_000):
        items = [0, 1, 2, 3]
        rng.shuffle(items)
        counts[tuple(items)] += 1
    assert len(counts) == 24
    assert chi_square(counts, 24, 48_000) < 60.0


def test_sample_produces_every_ordered_selection_equally_often() -> None:
    rng = DeterministicRNG(2024, "sample")
    counts = Counter(tuple(rng.sample("abcd", 2)) for _ in range(36_000))
    assert len(counts) == 12
    assert chi_square(counts, 12, 36_000) < 40.0


def test_random_and_bits_are_balanced() -> None:
    rng = DeterministicRNG(2024, "balance")
    mean = sum(rng.random() for _ in range(20_000)) / 20_000
    assert abs(mean - 0.5) < 0.01
    ones = sum(byte.bit_count() for byte in rng.randbytes(20_000))
    assert abs(ones / 160_000 - 0.5) < 0.005
    assert math.isclose(sum(rng.uniform(10, 20) for _ in range(20_000)) / 20_000, 15, abs_tol=0.1)


# --------------------------------------------------------------------------- independence


def test_module_uses_no_ambient_source_of_randomness_or_identity() -> None:
    tree = ast.parse(inspect.getsource(seeds))
    imported: set[str] = set()
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            called.add(node.func.id)
    assert imported == {"__future__", "collections", "hashlib", "math", "operator", "typing"}
    assert not called & {"hash", "id", "set", "frozenset", "vars", "dir", "globals"}


def run_battery(hash_seed: str, *flags: str, **variables: str) -> dict[str, Any]:
    environment = {**os.environ, "PYTHONHASHSEED": hash_seed, **variables}
    completed = subprocess.run(
        [sys.executable, *flags, str(HELPERS / "seed_battery.py")],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return json.loads(completed.stdout)


def test_outputs_do_not_depend_on_the_hash_seed() -> None:
    in_process = runpy.run_path(str(HELPERS / "seed_battery.py"))["battery"]()
    expected = json.loads(json.dumps(in_process))
    reports = {hash_seed: run_battery(hash_seed) for hash_seed in ("0", "1", "4242", "random")}
    # The child interpreters really did hash strings differently ...
    assert len({report["str_hash"] for report in reports.values()}) >= 3
    # ... and still produced byte-identical results.
    for hash_seed, report in reports.items():
        assert report["battery"] == expected, f"PYTHONHASHSEED={hash_seed} changed the output"


def test_outputs_do_not_depend_on_locale_or_interpreter_flags() -> None:
    in_process = runpy.run_path(str(HELPERS / "seed_battery.py"))["battery"]()
    expected = json.loads(json.dumps(in_process))
    # A non-UTF-8 locale without Python's UTF-8 mode, and optimisation that strips asserts.
    plain_locale = run_battery("7", LC_ALL="C", LANG="C", PYTHONUTF8="0", PYTHONIOENCODING="ascii")
    optimised = run_battery("8", "-OO")
    assert plain_locale["battery"] == expected
    assert optimised["battery"] == expected


@pytest.mark.parametrize("interpreter", other_python_versions() or [None])
def test_outputs_are_identical_under_other_python_versions(interpreter: str | None) -> None:
    if interpreter is None:
        pytest.skip("no other Python 3 interpreter is installed on this machine")
    in_process = runpy.run_path(str(HELPERS / "seed_battery.py"))["battery"]()
    expected = json.loads(json.dumps(in_process))
    completed = subprocess.run(
        [interpreter, str(HELPERS / "seed_battery.py")],
        env={**os.environ, "PYTHONPATH": str(SOURCE_ROOT), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["battery"] == expected
