"""Pair index to controlled factors, and the vocabularies that are recorded in ``task.toml``.

Standard library only.  Everything here is a pure function of the pair index ``p`` (and the cell's
enabled tiers and category): no seed content decides a factor (docs/ENGINE_DESIGN.md A.5).

With all three tiers enabled, ``tier = (T1, T2, T3)[p % 3]`` and ``j = p // 3`` is the pair's
position inside its tier.  With ``tiers = ("T1",)`` (version 1.0.0 of every cell) every pair is
T1 and ``j = p``.  Inside a tier, the factors follow cycles of 18 pairs:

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

``partner`` and ``code_fault`` are fixed by tier and category (they are functions of the tier, by
design), ``long_stage`` is off in version 1 of every cell.
"""

from __future__ import annotations

from typing import Any, Final

from cascadebench.generate.engine.model import ALL_TIERS, Factors, Tier, UnimplementedTier

__all__ = [
    "CATEGORY_NAMES",
    "CORRECTION_FORMS",
    "DOMAINS",
    "FACTOR_CYCLE",
    "IMPLEMENTED_TIERS",
    "factors_for_pair",
    "position_in_tier",
    "require_implemented",
]

#: Tiers whose mechanisms exist (T2 is milestone M4, T3 is M5 of docs/ENGINE_DESIGN.md G).
IMPLEMENTED_TIERS: Final = ("T1",)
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


def _upper(j: int, tier: str) -> tuple[int, int, str, str, str, int]:
    """Depth, branches, form, rows class, cache key, hidden dependents of a T2 or T3 pair."""
    j %= FACTOR_CYCLE
    return (
        DEPTHS[j % 3],
        BRANCHES[(j // 3) % 2],
        FORMS[tier][(j + j // 6) % 2],
        ROWS_CLASSES[(j % 3 + j // 6) % 3],
        CACHE_KEYS[(j // 4 + j // 6) % 2],
        HIDDEN_DEPENDENTS[(j // 6 + j // 9) % 2],
    )


def factors_for_pair(pair: int, tiers: tuple[str, ...] = ALL_TIERS, category: int = 1) -> Factors:
    """The factors of pair ``pair`` (see the module docstring); a pure function of its arguments.

    This function describes all three tiers, so that the balance of the 54-pair cycle can be
    tested before T2 and T3 are built; whether a cell may use a tier is
    :func:`require_implemented`'s question.
    """
    tier, j = position_in_tier(pair, tiers)
    if category not in PARTNER_BY_CATEGORY:
        raise ValueError(f"unknown category {category!r}")
    if tier == "T1":
        depth, branches, form = _t1(j)
        return Factors(Tier("T1"), depth, branches, form)  # type: ignore[arg-type]
    depth, branches, form, rows, cache, hidden = _upper(j, tier)
    return Factors(
        Tier(
            name=tier,  # type: ignore[arg-type]
            rows_class=rows,  # type: ignore[arg-type]
            cache_key=cache,  # type: ignore[arg-type]
            hidden_dependents=hidden,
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
        "partner": ("-", "criterion", "units"),
        "code_fault": ("-", "lite", "full"),
        "long_stage": (False, True),
        "category": tuple(CATEGORY_NAMES.values()),
        "domain": DOMAINS,
        "hint_level": ("procedure", "goal"),
        "arm": ("correction", "control", "clean"),
    }
