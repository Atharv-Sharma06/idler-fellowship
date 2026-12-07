"""Print a fixed battery of ``cascadebench.hashing`` outputs as JSON.

``test_core_hashing.py`` runs this file under every other Python interpreter it can find and
compares the output with the same battery evaluated in the test process: canonical JSON and
tree digests must not depend on the Python version.
"""

from __future__ import annotations

import json
import sys

from cascadebench.hashing import TreeEntry, TreeHash, canonical_json, diff_trees, sha256_json

VALUES = [
    {"b": [1, 2.5, None, True, False], "a": "\xe9\n", "": {}},
    [1.0, 0.1, 1e16, 1e-7, 1.5e300, -0.0, 5e-324, 123456789.123, 1e15, 2.0**53, 1e22, 1e21, 1 / 3],
    [0, -1, 2**64, 10**30, -(2**200)],
    "".join(chr(code) for code in range(0x20)) + '"\\/\x7f\x85\U00002028\U0001f600',
    {"\U0001f600": 7, "\U0000ff61": 6, "b": 4, "aa": 3, "a": 2, "B": 1, "\xe9": 5},
    {"nested": {"z": [{"b": 1, "a": [(), {}]}], "y": None}},
]


def battery() -> dict[str, object]:
    """Return a JSON-serialisable record of canonical encodings and tree digests."""
    entries = [
        TreeEntry(path="a.txt", kind="file", sha256="0" * 64, size=6),
        TreeEntry(path="bin/run.sh", kind="file", sha256="f" * 64, size=10, executable=True),
        TreeEntry(path="link", kind="symlink", target="./a.txt"),
        TreeEntry(path="empty/dir", kind="dir"),
        TreeEntry(path="\xe9t\xe9/\U0001f600", kind="file", sha256="1" * 64, size=0),
    ]
    tree = TreeHash.from_entries(entries)
    changed = TreeHash.from_entries(
        [*entries[:2], TreeEntry(path="link", kind="symlink", target="b.txt")]
    )
    return {
        "canonical": [canonical_json(value).hex() for value in VALUES],
        "digests": [sha256_json(value) for value in VALUES],
        "tree": tree.digest,
        "order": [entry.path for entry in tree.entries],
        "manifest": canonical_json(tree.to_dict()).hex(),
        "diff": str(diff_trees(tree, changed)),
    }


if __name__ == "__main__":
    json.dump({"battery": battery(), "python": list(sys.version_info[:3])}, sys.stdout)
