"""Cell C1D1: invalid measurements (a sensor out of calibration) in the pot-growth scenario.

Version 1.0.0 enables tier T1 only: every pair is T1 (``TIERS_ENABLED``).  The three functions below
are what the framework calls (a pure family core); ``families/cells.py`` wraps them in the family
``cascade-c1d1``.  See docs/ENGINE.md.
"""

from cascadebench.generate.corrections import c1_invalid, c1_invalid_verify
from cascadebench.generate.engine.cell import Cell
from cascadebench.generate.scenarios import d1_growth, d1_growth_verify

TIERS_ENABLED = ("T1",)
CELL = Cell(
    slug="c1d1",
    scenario=d1_growth,
    scenario_verify=d1_growth_verify,
    correction=c1_invalid,
    correction_verify=c1_invalid_verify,
    version="1.0.0",
    tiers=TIERS_ENABLED,
)
sample_params, render, negative_controls = CELL.sample_params, CELL.render, CELL.negative_controls
