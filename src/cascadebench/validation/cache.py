"""Content-addressed cache of gate results.

A result is stored under the SHA-256 of the canonical JSON of its key
material: the cache schema, the gate id and version, the digest of what was
judged (a task's hash_tree digest, or the digest of a set of trial records),
the values of the settings the gate declares, any extra key material the gate
supplies (for example the digest of its negative controls), and the Harbor
version.  Changing any of these misses the cache; nothing else does.  So an
unchanged task is neither rebuilt nor re-run.  Benchmark gates are not cached
(they depend on sibling directories and task reports, see the runner).

Only results marked ``cacheable`` are stored: errors, infrastructure failures
and operational skips are always recomputed.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from cascadebench.hashing import canonical_json, sha256_bytes

__all__ = ["CACHE_SCHEMA", "ResultCache", "cache_key"]

CACHE_SCHEMA: Final = 1


def cache_key(material: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of ``material`` plus the cache schema."""
    return sha256_bytes(canonical_json({"cache_schema": CACHE_SCHEMA, **material}))


class ResultCache:
    """Gate results on disk, one JSON file per key."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        """The stored record, or None if absent or unreadable."""
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("key") != key:
            return None
        return data

    def put(self, key: str, record: Mapping[str, Any]) -> None:
        """Store ``record`` atomically (write to a temporary file, then rename)."""
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({**record, "key": key}, indent=1, sort_keys=True, default=str)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            tmp.replace(path)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise
