"""Cell C1D1: invalid measurements (a sensor out of calibration) in the pot-growth scenario.

Version 1.1.0 enables tiers T1 and T2 (``TIERS_ENABLED``): pair ``p`` is T1 for ``p % 3 == 0`` and T2
for ``p % 3 == 1`` (the cycle of docs/ENGINE_DESIGN.md A.5); the pairs with ``p % 3 == 2`` are T3 and
raise :class:`UnimplementedTier` until milestone M5, so a pool is requested with the instance indices
that ``factors.pair_indices`` lists.  Version 1.0.0 enabled T1 only and mapped every pair to it.  The
three functions below are what the framework calls (a pure family core); ``families/cells.py``
wraps them in the family ``cascade-c1d1``.  Version 1.1.1 adds the hidden ``tests/scratch.json``
(the declaration of the never-scored ``cache/`` files for the validation gates) to every instance
and changes nothing that the agent sees or that the scorer decides.  Version 1.2.0 fixes the
findings of the independent review of 1.1.0 (docs/reviews/engine_m4_review.md): the fault and its
look-alike windows are drawn by one procedure and the fault is one of three (decision D-20), one
contract for every manually maintained result and balanced carriers (D-19), exact node-level
figure text and roles, and the layout of the README block and of the methods note is checked.
Version 1.3.0 fixes the findings of the second independent review (docs/reviews/engine_m4b_review.md):
the review of a control says nothing of the fault (D-21), the discoverability of the hidden dependents
is a condition of all three windows (D-22), and the contract and the scorer are mended (D-23: the
headline names its comparison set, the export keeps its row order, the paint of a figure is the
effective paint and its labels must be visible, a lone carriage return is no line ending).
Version 1.4.0 fixes the findings of the third independent review (docs/reviews/engine_m4c_review.md):
a drawn figure (D-24: a least effective stroke width, no overlapping texts, a view box that is a
number list read with the published number grammar, a nesting of at most 32 groups, colours and
keywords of ASCII only, `dominant-baseline` only `auto` or `alphabetic`) and one line-ending rule
(D-25: LF or CRLF in every CSV file, claim document and `key: value` file, in the scorer and in
both shipped scripts, which also read their configuration that way), with the ordered export named
in R1 and R13; the independent check of 1.4.0 before its release added the number grammar, the
paints, the baseline and the nesting bound to D-24 and the layout of a hidden dependent read as R1
publishes it (D-26).  See docs/ENGINE.md.
"""

from cascadebench.generate.corrections import c1_invalid, c1_invalid_verify
from cascadebench.generate.engine.cell import Cell
from cascadebench.generate.scenarios import d1_growth, d1_growth_verify

TIERS_ENABLED = ("T1", "T2")
CELL = Cell(
    slug="c1d1",
    scenario=d1_growth,
    scenario_verify=d1_growth_verify,
    correction=c1_invalid,
    correction_verify=c1_invalid_verify,
    version="1.4.0",
    tiers=TIERS_ENABLED,
)
sample_params, render, negative_controls = CELL.sample_params, CELL.render, CELL.negative_controls
