"""Print the golden block of ``tests/generate/test_engine_determinism.py``.

    python scripts/engine_golden.py [--write]

Run it after a *deliberate* change of the cell's bytes (and bump the cell version first): it prints the
block, or with ``--write`` replaces the text between the ``golden:begin`` and ``golden:end`` markers
of the test.  Free; no model, no Docker.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cascadebench.generate import GenerationConfig, MasterSeed
from cascadebench.generate.families.cells import CascadeC1D1Family
from cascadebench.generate.instance import render_instance

GOLDEN = MasterSeed("golden", 20261208, public=True)
# Cycle of docs/ENGINE_DESIGN.md A.5: pair p is T1 for p % 3 == 0, T2 for p % 3 == 1 and T3 (not
# built, an error) for p % 3 == 2.  Pairs 0, 3, 15, 51 are T1 and pairs 1, 16, 52 are T2.
INDICES = (0, 1, 2, 3, 4, 5, 9, 45, 46, 47, 48, 49, 50, 153, 156)
BASE, BASE_T2 = 45, 48  # the correction of the richest T1 pair (15) and of the richest T2 pair (16)
PROGRAMS = (
    "environment/workspace/analysis_growth.py",
    "environment/workspace/analysis_survival.py",
    "tests/score.py",
    "tests/engine_model.py",
    "tests/engine_layers.py",
    "tests/scenario_spec.py",
    "tests/scenario_verify.py",
    "tests/correction_verify.py",
    "tests/pipeline_kit_ext.py",
    "tests/tolerances.json",
    "tests/scratch.json",
)
PROGRAMS_T2 = (
    "environment/workspace/analysis_growth.py",
    "environment/workspace/analysis_survival.py",
    "environment/workspace/README.md",
    "tests/scenario_verify.py",
    "tests/tolerances.json",
    "tests/scratch.json",
)


def block() -> str:
    family = CascadeC1D1Family()
    config = GenerationConfig()
    base = render_instance(family, GOLDEN, BASE, config)
    base_t2 = render_instance(family, GOLDEN, BASE_T2, config)
    lines = ["# golden:begin", "FILES: dict[str, str] = {"]
    for path in PROGRAMS:
        lines.append(f'    "{path}": "{hashlib.sha256(base.files[path].content).hexdigest()}",')
    lines += ["}", "FILES_T2: dict[str, str] = {"]
    for path in PROGRAMS_T2:
        digest = hashlib.sha256(base_t2.files[path].content).hexdigest()
        lines.append(f'    "{path}": "{digest}",')
    lines += ["}", "INSTANCES: tuple = ("]
    for index in INDICES:
        inst = render_instance(family, GOLDEN, index, config)
        lines += [
            "    (",
            f"        {index},",
            f'        "{inst.name}",',
            f'        "{inst.identity.instance_seed}",',
            f'        "{inst.tree_digest}",',
            f'        "{inst.harbor_digest}",',
            f'        "{inst.controls_digest}",',
            "    ),",
        ]
    lines += [")", "# golden:end"]
    return "\n".join(lines)


def main() -> None:
    text = block()
    if "--write" not in sys.argv:
        print(text)
        return
    target = (
        Path(__file__).resolve().parents[1] / "tests" / "generate" / "test_engine_determinism.py"
    )
    source = target.read_text(encoding="utf-8")
    start, end = source.index("# golden:begin"), source.index("# golden:end") + len("# golden:end")
    target.write_text(source[:start] + text + source[end:], encoding="utf-8")
    print(f"wrote the golden block into {target}")


if __name__ == "__main__":
    main()
