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
INDICES = (0, 1, 2, 3, 4, 5, 15, 16, 17, 52, 53)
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
)


def block() -> str:
    family = CascadeC1D1Family()
    config = GenerationConfig()
    base = render_instance(family, GOLDEN, 15, config)
    lines = ["# golden:begin", "FILES: dict[str, str] = {"]
    for path in PROGRAMS:
        lines.append(f'    "{path}": "{hashlib.sha256(base.files[path].content).hexdigest()}",')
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
