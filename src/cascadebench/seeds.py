"""Deterministic randomness that is byte-identical on every platform and Python version.

A benchmark task generated from a seed must be the same task in five years, on a
different operating system and a different CPython release.  The standard
``random`` module cannot promise that: the algorithms behind ``shuffle``,
``sample`` and ``choice`` have changed between Python versions.  This module
therefore uses nothing from ``random``.  Every value is derived from SHA-256,
whose output is fixed by a standard, through the fully specified algorithms
below.

Guarantees
----------
* The output of every function and method here is a pure function of its
  arguments (and, for :class:`DeterministicRNG`, of the calls made so far).
* Nothing depends on ``hash()``, ``PYTHONHASHSEED``, set or dict ordering, the
  clock, the process id, the byte order of the machine, or the ``random``
  module.
* The algorithms are frozen.  Golden-value tests pin their exact outputs; any
  change that alters an output is a breaking change and needs a new domain
  tag (``.v2``) rather than an edit in place.

Specification
-------------
*Part encoding.*  A seed path is a sequence of parts, each an ``int`` or a
``str``.  Each part is encoded as ``tag || u64be(len(body)) || body``:

* ``int``: tag ``b"i"``; body is one sign byte (``0x00`` for ``n >= 0``,
  ``0x01`` for ``n < 0``) followed by the big-endian magnitude of ``n`` with no
  leading zero bytes (empty for ``0``).
* ``str``: tag ``b"s"``; body is the UTF-8 encoding.  No Unicode normalisation
  is applied (normalisation tables change between Unicode versions).

``bool`` is rejected, because ``True == 1`` would silently alias two paths.

*Preimage.*  ``u64be(len(domain)) || domain || u64be(number of parts) ||
encoded parts``, where ``u64be`` is an unsigned 64-bit big-endian integer.  The
encoding is injective: two different (domain, parts) pairs never produce the
same preimage.

*derive_seed.*  SHA-256 of the preimage with domain
``b"cascadebench.seeds.derive_seed.v1"``; the result is the leading ``bits``
bits of the digest read as a big-endian integer.

*DeterministicRNG.*  The key is the SHA-256 digest of the preimage with domain
``b"cascadebench.seeds.rng.v1"``.  The key stream is
``SHA-256(key || u64be(0)) || SHA-256(key || u64be(1)) || ...`` and every
method consumes bytes from it strictly in order:

* ``randbytes(n)``: the next ``n`` bytes.
* ``randbits(k)``: the next ``ceil(k / 8)`` bytes as a big-endian integer,
  shifted right by ``8 * ceil(k / 8) - k`` (the leading ``k`` bits).
  ``randbits(0)`` is ``0`` and consumes nothing.
* ``randbelow(n)``: with ``k = (n - 1).bit_length()``, draw ``randbits(k)``
  until the value is below ``n`` (rejection sampling, exactly uniform).
* ``randint(a, b)``: ``a + randbelow(b - a + 1)``.
* ``random()``: ``randbits(53) * 2**-53``, a float in ``[0, 1)``.
* ``uniform(a, b)``: ``a + (b - a) * random()`` in IEEE-754 binary64.
* ``choice(seq)``: ``seq[randbelow(len(seq))]``.
* ``shuffle(x)``: Fisher-Yates, ``for i = len(x) - 1 down to 1: j =
  randbelow(i + 1); swap x[i], x[j]``.
* ``sample(seq, k)``: forward partial Fisher-Yates over the positions
  ``0 .. len(seq) - 1``: ``for i = 0 .. k - 1: j = i + randbelow(len(seq) -
  i); swap pool[i], pool[j]``; the result is ``[seq[p] for p in pool[:k]]``.
* ``spawn(*namespace)``: a new generator whose path is this generator's path
  extended by ``namespace``.  It does not consume from, and is not affected
  by, the parent's stream.
"""

from __future__ import annotations

import hashlib
import math
import operator
from collections.abc import Mapping, Set
from typing import Any, Final

__all__ = ["DeterministicRNG", "derive_seed"]

_DERIVE_DOMAIN: Final = b"cascadebench.seeds.derive_seed.v1"
_RNG_DOMAIN: Final = b"cascadebench.seeds.rng.v1"
_BLOCK_BYTES: Final = 32
_DIGEST_BITS: Final = 256


def _u64(value: int) -> bytes:
    return value.to_bytes(8, "big")


def _encode_part(part: object, position: int) -> bytes:
    """Encode one path part as ``tag || u64be(len(body)) || body``."""
    if isinstance(part, bool) or not isinstance(part, (int, str)):
        raise TypeError(
            f"seed path part {position} must be an int or a str, not {type(part).__name__}"
            " (bool is rejected because True == 1 would alias two paths)"
        )
    if isinstance(part, int):
        value = int(part)
        magnitude = abs(value)
        body = (b"\x01" if value < 0 else b"\x00") + magnitude.to_bytes(
            (magnitude.bit_length() + 7) // 8, "big"
        )
        return b"i" + _u64(len(body)) + body
    try:
        body = str.encode(part, "utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(
            f"seed path part {position} is not valid Unicode text (lone surrogate): {part!r}"
        ) from exc
    return b"s" + _u64(len(body)) + body


def _preimage(domain: bytes, parts: tuple[object, ...]) -> bytes:
    """Return the injective, length-prefixed encoding of ``(domain, parts)``."""
    chunks = [_u64(len(domain)), domain, _u64(len(parts))]
    chunks.extend(_encode_part(part, position) for position, part in enumerate(parts))
    return b"".join(chunks)


def _require_seed(seed: object, name: str) -> None:
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise TypeError(f"{name} must be an int, not {type(seed).__name__}")


def _as_int(value: Any, name: str) -> int:
    """Return ``value`` as an int; reject bool, float and anything without ``__index__``."""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an int, not bool")
    try:
        return operator.index(value)
    except TypeError:
        raise TypeError(f"{name} must be an int, not {type(value).__name__}") from None


def _require_ordered(population: object, name: str, *, mutable: bool = False) -> None:
    """Reject containers whose iteration order is not part of their value."""
    if isinstance(population, (Set, Mapping)):
        raise TypeError(
            f"{name} must be an ordered sequence, not {type(population).__name__}: the order of"
            " a set or mapping is not reproducible, so sort it into a list first"
        )
    needed = ("__len__", "__getitem__", "__setitem__") if mutable else ("__len__", "__getitem__")
    if not all(hasattr(population, attribute) for attribute in needed):
        kind = "a mutable sequence" if mutable else "a sequence"
        raise TypeError(f"{name} must be {kind}, not {type(population).__name__}")


def derive_seed(master_seed: int, *namespace: str | int, bits: int = 64) -> int:
    """Derive an independent seed for ``namespace`` from ``master_seed``.

    The result is the leading ``bits`` bits of ``SHA-256(preimage)`` (see the
    module docstring), so it is identical on every platform and Python version
    and depends on nothing but the arguments.  Distinct ``(master_seed,
    namespace)`` paths give unrelated seeds; in particular
    ``derive_seed(s, "a", "b")``, ``derive_seed(s, "ab")`` and
    ``derive_seed(s, "a")`` are all different, and ``derive_seed(s, 1)`` differs
    from ``derive_seed(s, "1")``.

    Args:
        master_seed: Any integer (negative values are allowed).
        *namespace: Path parts, each a ``str`` or an ``int``.
        bits: Width of the result, ``1 <= bits <= 256``.  The default of 64 fits
            the seed argument of most tools; pass 32 for tools that only take
            32-bit seeds.  A narrower result is a prefix of a wider one.

    Returns:
        An integer in ``[0, 2**bits)``.

    Raises:
        TypeError: If a part is not an ``int`` or ``str`` (``bool`` is rejected).
        ValueError: If ``bits`` is out of range or a string holds a lone surrogate.
    """
    _require_seed(master_seed, "master_seed")
    width = _as_int(bits, "bits")
    if not 1 <= width <= _DIGEST_BITS:
        raise ValueError(f"bits must be between 1 and {_DIGEST_BITS}, got {width}")
    digest = hashlib.sha256(_preimage(_DERIVE_DOMAIN, (master_seed, *namespace))).digest()
    return int.from_bytes(digest, "big") >> (_DIGEST_BITS - width)


class DeterministicRNG:
    """A pseudo-random generator built on SHA-256 in counter mode.

    A generator is identified by its *path* ``(seed, *namespace)``.  Two
    generators with the same path produce the same stream, on any platform and
    any Python version; generators with different paths produce unrelated
    streams.  The exact algorithms are specified in the module docstring and
    pinned by golden-value tests.

    Guarantees:
        * No use of the ``random`` module, ``hash()``, set or dict ordering, the
          clock or the process id.
        * ``randbelow``, ``randint``, ``choice``, ``shuffle`` and ``sample`` are
          exactly uniform given uniform key-stream bytes (rejection sampling, no
          modulo bias).
        * ``spawn`` depends only on the path, never on how much of this
          generator has been consumed, so adding a draw in one place does not
          perturb streams spawned elsewhere.
        * Unordered containers (sets, mappings) are rejected instead of being
          iterated in an order that could differ between runs.

    Instances are not thread-safe; give each thread or worker its own stream
    with :meth:`spawn`.  This is not a cryptographic key generator: the seed is
    the only secret and it is usually published.
    """

    __slots__ = ("_block", "_block_pos", "_consumed", "_counter", "_key", "_namespace", "_seed")

    def __init__(self, seed: int, *namespace: str | int) -> None:
        _require_seed(seed, "seed")
        self._seed: int = seed
        self._namespace: tuple[str | int, ...] = tuple(namespace)
        self._key: bytes = hashlib.sha256(_preimage(_RNG_DOMAIN, (seed, *namespace))).digest()
        self._counter: int = 0
        self._block: bytes = b""
        self._block_pos: int = 0
        self._consumed: int = 0

    @property
    def seed(self) -> int:
        """The seed this generator's path starts with."""
        return self._seed

    @property
    def namespace(self) -> tuple[str | int, ...]:
        """The namespace parts that follow the seed in this generator's path."""
        return self._namespace

    @property
    def position(self) -> int:
        """Number of key-stream bytes consumed so far."""
        return self._consumed

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(seed={self._seed!r}, namespace={self._namespace!r},"
            f" position={self._consumed})"
        )

    def randbytes(self, n: int) -> bytes:
        """Return the next ``n`` bytes of the key stream."""
        remaining = _as_int(n, "n")
        if remaining < 0:
            raise ValueError(f"n must be non-negative, got {remaining}")
        parts: list[bytes] = []
        while remaining > 0:
            if self._block_pos == len(self._block):
                self._block = hashlib.sha256(self._key + _u64(self._counter)).digest()
                self._counter += 1
                self._block_pos = 0
            take = min(remaining, _BLOCK_BYTES - self._block_pos)
            parts.append(self._block[self._block_pos : self._block_pos + take])
            self._block_pos += take
            self._consumed += take
            remaining -= take
        return b"".join(parts)

    def randbits(self, k: int) -> int:
        """Return an integer in ``[0, 2**k)`` from the next ``ceil(k / 8)`` bytes."""
        width = _as_int(k, "k")
        if width < 0:
            raise ValueError(f"k must be non-negative, got {width}")
        if width == 0:
            return 0
        nbytes = (width + 7) // 8
        return int.from_bytes(self.randbytes(nbytes), "big") >> (nbytes * 8 - width)

    def randbelow(self, n: int) -> int:
        """Return a uniform integer in ``[0, n)`` by rejection sampling."""
        bound = _as_int(n, "n")
        if bound <= 0:
            raise ValueError(f"n must be positive, got {bound}")
        width = (bound - 1).bit_length()
        while True:
            candidate = self.randbits(width)
            if candidate < bound:
                return candidate

    def randint(self, a: int, b: int) -> int:
        """Return a uniform integer in ``[a, b]``, both ends included."""
        low = _as_int(a, "a")
        high = _as_int(b, "b")
        if low > high:
            raise ValueError(f"empty range for randint({low}, {high})")
        return low + self.randbelow(high - low + 1)

    def random(self) -> float:
        """Return a float in ``[0, 1)`` with 53 random bits (``randbits(53) * 2**-53``)."""
        return math.ldexp(float(self.randbits(53)), -53)

    def uniform(self, a: float, b: float) -> float:
        """Return ``a + (b - a) * random()``.

        The result is exact IEEE-754 binary64 arithmetic and therefore identical
        on every platform CPython supports.  Because of rounding it can equal
        ``b``.  ``a > b`` is allowed and gives a value between ``b`` and ``a``.
        """
        low = float(a)
        high = float(b)
        span = high - low
        if not (math.isfinite(low) and math.isfinite(high) and math.isfinite(span)):
            raise ValueError(f"uniform() needs finite bounds with a finite span, got {a!r}, {b!r}")
        return low + span * self.random()

    def choice(self, seq: Any) -> Any:
        """Return one element of the non-empty sequence ``seq``, chosen uniformly."""
        _require_ordered(seq, "seq")
        size = len(seq)
        if size == 0:
            raise IndexError("cannot choose from an empty sequence")
        return seq[self.randbelow(size)]

    def shuffle(self, x: Any) -> None:
        """Shuffle the mutable sequence ``x`` in place (Fisher-Yates)."""
        _require_ordered(x, "x", mutable=True)
        for i in range(len(x) - 1, 0, -1):
            j = self.randbelow(i + 1)
            x[i], x[j] = x[j], x[i]

    def sample(self, seq: Any, k: int) -> list[Any]:
        """Return ``k`` elements from distinct positions of ``seq``, in selection order.

        Every ordered selection of ``k`` distinct positions is equally likely.
        The population is never copied, so ``sample(range(10**12), 5)`` is cheap.
        """
        _require_ordered(seq, "seq")
        count = _as_int(k, "k")
        size = len(seq)
        if not 0 <= count <= size:
            raise ValueError(f"sample size {count} is outside 0..{size}")
        # Sparse form of a partial Fisher-Yates shuffle of the positions 0..size-1:
        # ``moved`` holds only the positions whose content differs from the identity.
        moved: dict[int, int] = {}
        chosen: list[int] = []
        for i in range(count):
            j = i + self.randbelow(size - i)
            chosen.append(moved.get(j, j))
            moved[j] = moved.get(i, i)
            moved.pop(i, None)
        return [seq[position] for position in chosen]

    def spawn(self, *namespace: str | int) -> DeterministicRNG:
        """Return an independent child generator for ``namespace``.

        The child's path is this generator's path extended by ``namespace``, so
        ``DeterministicRNG(s, "a").spawn("b")`` is the same stream as
        ``DeterministicRNG(s, "a", "b")``.  Spawning neither consumes from nor
        depends on the position of the parent.

        Raises:
            ValueError: If ``namespace`` is empty (the child would replay the
                parent's stream from the start).
        """
        if not namespace:
            raise ValueError("spawn() needs at least one namespace part")
        return type(self)(self._seed, *self._namespace, *namespace)
