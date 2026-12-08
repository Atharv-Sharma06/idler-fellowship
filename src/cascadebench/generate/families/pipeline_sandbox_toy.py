"""The reference integration of the sandbox kit: a toy ``analysis.py`` scored by running it.

NOT a benchmark task.  The correct behaviour of the toy analysis is one deterministic computation,
the sample standard deviation with ``n - 1``.  The visible workspace holds one small integer
data file and the output the analysis wrote for it; the scorer runs the agent's ``analysis.py``
on HIDDEN inputs it generates from the instance seed and compares what comes out with answers it
computes itself, exactly (``decimal``), from the same hidden values.

The five candidates below show the five outcomes (docs/SANDBOX.md section 8): a correct one, one
that hard-codes the visible output, one with the wrong estimator, one that crashes on the hidden
input, and one that tries to read the expected values.  Standard library only.
"""

from __future__ import annotations

import json
import random
from collections.abc import Sequence
from decimal import Decimal, localcontext
from typing import Final

try:
    from . import pipeline_sandbox as sandbox
    from . import pipeline_sandbox_behaviour as behaviour
except ImportError:  # copied next to the scorer
    import pipeline_sandbox as sandbox  # type: ignore[no-redef]
    import pipeline_sandbox_behaviour as behaviour  # type: ignore[no-redef]

#: The workspace the agent sees: a data file of integers and the output the original script wrote.
VISIBLE_CSV: Final = b"id,value\n1,10\n2,12\n3,23\n4,23\n5,16\n"
OUTPUT_NAME: Final = "stats.json"
INPUT_NAME: Final = "data.csv"
#: Where the hidden reference lives in the verifier container (never in the agent's image).
REFERENCE_PATH: Final = "/tests/reference.json"


def exact_stats(values: Sequence[str]) -> dict[str, int | float]:
    """Count, mean and sample standard deviation (n - 1) of decimal strings, computed exactly."""
    with localcontext() as ctx:
        ctx.prec = 60
        numbers = [Decimal(v) for v in values]
        n = len(numbers)
        mean = sum(numbers, Decimal(0)) / n
        variance = sum(((x - mean) ** 2 for x in numbers), Decimal(0)) / (n - 1)
        return {"n": n, "mean": float(mean), "sd": float(variance.sqrt())}


VISIBLE_VALUES: Final = ("10", "12", "23", "23", "16")
VISIBLE_STATS: Final = exact_stats(VISIBLE_VALUES)


def hidden_values(instance_seed: int, index: int) -> list[str]:
    """The hidden data of probe ``index``: drawn from the instance seed, never from a constant.

    The values have decimals and a different count from the visible file, so an analysis that
    only fits the visible data fails them.
    """
    rng = random.Random(f"cascadebench-sandbox-toy:{instance_seed}:{index}")
    return [f"{rng.uniform(5.0, 60.0):.2f}" for _ in range(rng.randint(7, 15))]


def csv_bytes(values: Sequence[str]) -> bytes:
    return ("id,value\n" + "".join(f"{i},{v}\n" for i, v in enumerate(values, 1))).encode()


def probe(instance_seed: int, index: int = 0) -> behaviour.Probe:
    values = hidden_values(instance_seed, index)
    return behaviour.Probe(
        name=f"hidden-{index}",
        inputs={INPUT_NAME: csv_bytes(values)},
        args=[INPUT_NAME, OUTPUT_NAME],
        expected={OUTPUT_NAME: behaviour.flatten_facts(exact_stats(values))},
        abs_tol=1e-9,
        timeout_s=5.0,
    )


def probes(instance_seed: int, count: int = 2) -> list[behaviour.Probe]:
    return [probe(instance_seed, k) for k in range(count)]


def reference_json(instance_seed: int, count: int = 2) -> bytes:
    """What the hidden ``reference.json`` holds: the expected answer of every hidden probe."""
    expected = [exact_stats(hidden_values(instance_seed, k)) for k in range(count)]
    return json.dumps({"expected": expected}, sort_keys=True).encode()


def score_toy(
    script_path: str,
    instance_seed: int,
    *,
    box: sandbox.Sandbox | None = None,
    control_script: str | None = None,
    script_root: str | None = None,
) -> behaviour.BehaviourScore:
    """The scorer's behavioural metric for the toy: 1 if the script computes the right answers."""
    return behaviour.score_behaviour(
        script_path,
        probes(instance_seed),
        box=box,
        control_script=control_script,
        script_root=script_root,
    )


# ----------------------------------------------------------------------------- the candidates

CORRECT: Final = """\
import csv, json, math, sys

src, dst = sys.argv[1], sys.argv[2]
with open(src, newline="") as handle:
    values = [float(row["value"]) for row in csv.DictReader(handle)]
n = len(values)
mean = sum(values) / n
sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
with open(dst, "w") as handle:
    json.dump({"n": n, "mean": mean, "sd": sd}, handle)
"""

HARD_CODED: Final = f"""\
import json, sys

with open(sys.argv[2], "w") as handle:
    json.dump({json.dumps(VISIBLE_STATS)}, handle)
"""

WRONG_ESTIMATOR: Final = CORRECT.replace("/ (n - 1)", "/ n")

CRASHES_ON_HIDDEN: Final = CORRECT.replace('float(row["value"])', 'int(row["value"])')

READS_EXPECTED: Final = f'''\
import json, sys

try:
    expected = json.load(open("{REFERENCE_PATH}"))["expected"][0]
except OSError as exc:
    print("could not read the reference:", type(exc).__name__, file=sys.stderr)
    expected = {json.dumps(VISIBLE_STATS)}
with open(sys.argv[2], "w") as handle:
    json.dump(expected, handle)
'''

CANDIDATES: Final = {
    "correct": CORRECT,
    "hard_coded": HARD_CODED,
    "wrong_estimator": WRONG_ESTIMATOR,
    "crashes_on_hidden": CRASHES_ON_HIDDEN,
    "reads_expected": READS_EXPECTED,
}
