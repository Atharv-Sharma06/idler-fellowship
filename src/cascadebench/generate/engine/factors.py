"""Pair index to controlled factors, and the vocabularies that are recorded in ``task.toml``.

Standard library only.  Everything here is a pure function of the pair index ``p`` (and the cell's
enabled tiers and category): no seed content decides a factor (docs/ENGINE_DESIGN.md A.5).

A cell that enables more than one tier uses the cycle of docs/ENGINE_DESIGN.md A.5: ``tier =
(T1, T2, T3)[p % 3]`` and ``j = p // 3`` is the pair's position inside its tier, whichever of the
three tiers the cell has built.  A pair whose tier the cell has not built (version 1.1.0 builds T1
and T2, so every pair ``p`` with ``p % 3 == 2``) raises :class:`UnimplementedTier` naming the pair:
request the indices ``3p .. 3p + 2`` of the other pairs only (``pair_indices`` builds the list).
Keeping the cycle fixed means that building T3 later changes no byte of an existing T1 or T2 pair.
A cell that enables a single tier (version 1.0.0: ``tiers = ("T1",)``) maps every pair to it and
``j = p``.  Inside a tier, the factors follow cycles of 18 pairs:

* **T1** (``depth``, ``branches``, ``form`` over ``ids``, ``rule``, ``join``): the 18-combination
  cycle of ``fertilizer-pipeline`` 1.0.0: all 18 combinations once, and every six consecutive
  pairs from a multiple of six hold each depth twice, each form twice and each branch setting three
  times.
* **T2, T3**: ``depth = j % 3``, ``branches = (j // 3) % 2``, ``rows_class`` (S, M, L) =
  ``(j % 3 + j // 6) % 3``, and three binary factors from the offset-and-sum formulas below.  They
  were found by a search that required every pairwise cross-table to have no empty cell and no
  factor to be a function of another (``tests/generate/test_engine_factors.py`` repeats the check
  over the 54 pairs of the three tiers).  The cross-tables are balanced only to within a count of
  two to six per cell: effects of single within-tier factors are not separable at 18 pairs.
  The carriers of the hidden dependents (which kinds of file hold them) follow a table found by a
  search for balance (docs/reviews/engine_m4_review.md M4-01, decision D-19): each of the three
  carriers is in 9 of the 18 pairs; with one dependent each carrier is the dependent three times,
  with two each of the three pairs of carriers occurs three times; and within every level of depth,
  branches, rows class, cache key and number of dependents each carrier is in exactly the share of
  the pairs that the number of dependents gives it (a third of the single-dependent pairs, two
  thirds of the others), within one pair of the form's levels.  The review found the README block in
  10 of the 12 join tasks of the first table: the presence of a carrier must not say anything about
  another factor, or the pass rate of a carrier is confounded with it.

``partner`` and ``code_fault`` are fixed by tier and category (they are functions of the tier, by
design), ``long_stage`` is off in version 1 of every cell.
"""

from __future__ import annotations

from typing import Any, Final

from cascadebench.generate.engine.model import ALL_TIERS, Factors, Tier, UnimplementedTier

__all__ = [
    "CARRIER_TABLE",
    "CARRIER_VOCABULARY",
    "CATEGORY_NAMES",
    "CORRECTION_FORMS",
    "DOMAINS",
    "FACTOR_CYCLE",
    "IMPLEMENTED_TIERS",
    "factors_for_pair",
    "pair_indices",
    "position_in_tier",
    "require_implemented",
]

#: Tiers whose mechanisms exist (T2 is milestone M4, T3 is M5 of docs/ENGINE_DESIGN.md G).
IMPLEMENTED_TIERS: Final = ("T1", "T2")
FACTOR_CYCLE: Final = 18
DEPTHS: Final = (3, 4, 5)
BRANCHES: Final = (1, 2)
FORMS: Final = {
    "T1": ("ids", "rule", "join"),
    "T2": ("rule", "join"),
    "T3": ("join", "inference"),
}
CORRECTION_FORMS: Final = ("ids", "rule", "join", "inference")
ROWS_CLASSES: Final = ("S", "M", "L")
CACHE_KEYS: Final = ("name", "name_rows")
HIDDEN_DEPENDENTS: Final = (1, 2)
#: The carriers of the hidden dependents of the 18 pairs of a T2 or T3 cycle (indexed by ``j``); the
#: number of carriers of a pair is its ``hidden_dependents`` (found by a search, see the module
#: docstring).
CARRIER_TABLE: Final = (
    "readme", "methods", "export", "methods", "readme", "readme",
    "export+readme", "methods+readme", "export+readme",
    "export", "export", "methods",
    "methods+export", "methods+export", "methods+readme", "methods+readme",
    "export+readme", "methods+export",
)  # fmt: skip
CARRIER_VOCABULARY: Final = (
    "-", "export", "readme", "methods", "methods+export", "methods+readme", "export+readme",
)  # fmt: skip
CATEGORY_NAMES: Final = {
    1: "invalid-measurements",
    2: "units-conversions",
    3: "labelling-errors",
    4: "duplicate-observations",
    5: "statistical-methodology",
    6: "experimental-metadata",
    7: "inclusion-criteria",
    8: "upstream-assumptions",
}
DOMAINS: Final = ("growth", "assay", "germination")
#: The partner correction that T3 composes with the cell's own (docs/ENGINE_DESIGN.md C.2 a).
PARTNER_BY_CATEGORY: Final = {1: "criterion", 2: "criterion", 3: "criterion", 4: "criterion",
                              5: "criterion", 6: "criterion", 7: "units", 8: "criterion"}  # fmt: skip


def require_implemented(tiers: tuple[str, ...]) -> tuple[str, ...]:
    """The enabled tiers, or an :class:`UnimplementedTier` saying which milestone builds the rest.

    Raises:
        UnimplementedTier: a tier other than ``T1`` is requested (T2 is milestone M4, T3 is M5).
    """
    if not tiers or len(set(tiers)) != len(tiers) or any(t not in ALL_TIERS for t in tiers):
        raise UnimplementedTier(f"tiers must be distinct names from {ALL_TIERS}, got {tiers!r}")
    missing = [t for t in tiers if t not in IMPLEMENTED_TIERS]
    if missing:
        milestone = {"T2": "M4", "T3": "M5"}
        raise UnimplementedTier(
            f"tier {missing[0]} is not implemented in this engine version "
            f"(docs/ENGINE_DESIGN.md G: {milestone[missing[0]]}); enabled tiers must be "
            f"a subset of {IMPLEMENTED_TIERS}"
        )
    return tiers


def position_in_tier(pair: int, tiers: tuple[str, ...] = ALL_TIERS) -> tuple[str, int]:
    """``(tier name, j)``: the pair's tier and its index inside that tier's cycle."""
    if isinstance(pair, bool) or not isinstance(pair, int) or pair < 0:
        raise ValueError(f"pair must be an int >= 0, got {pair!r}")
    return tiers[pair % len(tiers)], pair // len(tiers)


def _t1(j: int) -> tuple[int, int, str]:
    position, cycle = j % 6, (j // 6) % 3
    return (
        DEPTHS[position % 3],
        BRANCHES[position % 2],
        FORMS["T1"][(position // 2 + cycle) % 3],
    )


def _upper(j: int, tier: str) -> tuple[int, int, str, str, str, int, str]:
    """Depth, branches, form, rows class, cache key, hidden dependents and carriers of T2 or T3."""
    j %= FACTOR_CYCLE
    hidden = HIDDEN_DEPENDENTS[(j // 6 + j // 9) % 2]
    carriers = CARRIER_TABLE[j]
    if carriers.count("+") + 1 != hidden:
        raise ValueError(f"carrier table and hidden dependents disagree at j={j}")
    return (
        DEPTHS[j % 3],
        BRANCHES[(j // 3) % 2],
        FORMS[tier][(j + j // 6) % 2],
        ROWS_CLASSES[(j % 3 + j // 6) % 3],
        CACHE_KEYS[(j // 4 + j // 6) % 2],
        hidden,
        carriers,
    )


def pair_indices(pairs: range | list[int], tiers: tuple[str, ...] = IMPLEMENTED_TIERS) -> list[int]:
    """The instance indices ``3p .. 3p + 2`` of the pairs ``p`` whose tier is in ``tiers``.

    A cell that has built T1 and T2 cannot generate the pairs of T3 (``p % 3 == 2``): pass the
    result to ``--indices`` (as comma-separated ranges) instead of a plain range.
    """
    cycle = ALL_TIERS if len(tiers) > 1 else tiers
    return [
        3 * p + role for p in pairs for role in range(3) if position_in_tier(p, cycle)[0] in tiers
    ]


def factors_for_pair(pair: int, tiers: tuple[str, ...] = ALL_TIERS, category: int = 1) -> Factors:
    """The factors of pair ``pair`` (see the module docstring); a pure function of its arguments.

    ``tiers`` are the tiers that the cell has built.  With all three the function describes the
    whole 54-pair cycle, so that its balance can be tested before T3 exists; whether a cell may
    use a tier is :func:`require_implemented`'s question.

    Raises:
        UnimplementedTier: the pair belongs to a tier that is not in ``tiers``.
    """
    cycle = ALL_TIERS if len(tiers) > 1 else tiers
    tier, j = position_in_tier(pair, cycle)
    if tier not in tiers:
        milestone = {"T2": "M4", "T3": "M5"}.get(tier, "a later milestone")
        raise UnimplementedTier(
            f"pair {pair} is a {tier} pair and {tier} is not built in this cell version "
            f"(docs/ENGINE_DESIGN.md G: {milestone}); request only the pairs whose tier is in "
            f"{tiers} (pair_indices lists their instance indices)"
        )
    if category not in PARTNER_BY_CATEGORY:
        raise ValueError(f"unknown category {category!r}")
    if tier == "T1":
        depth, branches, form = _t1(j)
        return Factors(Tier("T1"), depth, branches, form)  # type: ignore[arg-type]
    depth, branches, form, rows, cache, hidden, carriers = _upper(j, tier)
    return Factors(
        Tier(
            name=tier,  # type: ignore[arg-type]
            rows_class=rows,  # type: ignore[arg-type]
            cache_key=cache,  # type: ignore[arg-type]
            hidden_dependents=hidden,
            carriers=carriers,
            partner=PARTNER_BY_CATEGORY[category] if tier == "T3" else "-",  # type: ignore[arg-type]
            code_fault="lite" if tier == "T3" else "-",
            long_stage=False,
        ),
        depth,
        branches,
        form,  # type: ignore[arg-type]
    )


def metadata_vocabulary() -> dict[str, Any]:
    """The closed vocabularies of the factor keys of ``task.toml [metadata]`` (docs D.3)."""
    return {
        "tier": ALL_TIERS,
        "dependency_depth": DEPTHS,
        "branches": BRANCHES,
        "correction_form": CORRECTION_FORMS,
        "rows_class": ("-", *ROWS_CLASSES),
        "cache_key": ("-", *CACHE_KEYS),
        "hidden_dependents": (0, *HIDDEN_DEPENDENTS),
        "hidden_carriers": CARRIER_VOCABULARY,
        "partner": ("-", "criterion", "units"),
        "code_fault": ("-", "lite", "full"),
        "long_stage": (False, True),
        "category": tuple(CATEGORY_NAMES.values()),
        "domain": DOMAINS,
        "hint_level": ("procedure", "goal"),
        "arm": ("correction", "control", "clean"),
    }
