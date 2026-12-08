"""Cross-interpreter driver: run a family's pure core and the byte pipeline.  Stdlib only.

Run as ``python3.X -m cascadebench.generate._crosscheck`` with ``PYTHONPATH``
pointing at the project's ``src`` directory and a JSON request on stdin::

    {"module": "<family pure module>", "family": ..., "family_version": ...,
     "slug": ..., "build_context_files": false, "org": ..., "canary": "..." | null,
     "held_out_fraction": 0.0, "master_seed": "<decimal>", "indices": [0, 1, 2],
     "seed_group": 1}   (optional; the family's seed_group, default 1)

It prints, as JSON, the interpreter version and per index the instance seed,
name, split, parameters, both digests, the controls digest and the SHA-256 of
every file.  :func:`cascadebench.generate.verify.check_cross_interpreter`
compares that with the project interpreter's full (pydantic) pipeline.

Nothing here may import pydantic or anything else outside the standard
library, :mod:`cascadebench.seeds`, :mod:`cascadebench.hashing` and
:mod:`cascadebench.generate._pure`.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import platform
import sys
from typing import Any

from cascadebench.generate import _pure
from cascadebench.seeds import DeterministicRNG


def run(request: dict[str, Any]) -> dict[str, Any]:
    """Execute one request (see the module docstring) and return the JSON-able result."""
    core = importlib.import_module(request["module"])
    family = request["family"]
    version = request["family_version"]
    canary = request["canary"]
    master = int(request["master_seed"])
    group = int(request.get("seed_group", 1))
    results = []
    for index in request["indices"]:
        seed = _pure.instance_seed(master, family, version, index, group)
        name = _pure.instance_name(request["slug"], index, seed)
        held_out = _pure.is_held_out(seed, request["held_out_fraction"])
        params = core.sample_params(index, DeterministicRNG(seed, "params"))
        out = core.render(params, DeterministicRNG(seed, "render"))
        controls = core.negative_controls(params, DeterministicRNG(seed, "render"))
        files = {
            path: _pure.FileSpec(content, executable=executable)
            for path, (content, executable) in out["files"].items()
        }
        assembled = _pure.assemble_task(
            out["spec"],
            files,
            task_name=f"{request['org']}/{name}",
            task_version=version,
            generator={
                "family": family,
                "family_version": version,
                "index": index,
                "instance_seed": str(seed),
            },
            canary=canary,
            build_context_files=request["build_context_files"],
        )
        control_files = _pure.assemble_controls(
            {key: _pure.FileSpec(value, executable=True) for key, value in controls.items()},
            canary=canary,
        )
        results.append(
            {
                "index": index,
                "instance_seed": str(seed),
                "name": name,
                "split": "held-out" if held_out else "public",
                "params": params,
                "tree_digest": _pure.tree_digest(assembled),
                "harbor_digest": _pure.harbor_digest(assembled),
                "controls_digest": _pure.tree_digest(control_files) if control_files else None,
                "files": {
                    path: hashlib.sha256(spec.content).hexdigest()
                    for path, spec in assembled.items()
                },
            }
        )
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "hash_seed": os.environ.get("PYTHONHASHSEED"),
        "results": results,
    }


def main() -> None:
    request = json.load(sys.stdin)
    json.dump(run(request), sys.stdout, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
