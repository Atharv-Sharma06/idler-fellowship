"""The local-model route at run time: is the model there, and exactly which model is it?

Before a batch with ``local`` conditions is launched, the runner asks the model server through the
condition's own base URL (the relay on the WSL loopback):

1. ``GET /api/version``: the server answers, and which Ollama it is;
2. ``POST /api/show`` for the alias: the model exists, with its quantization, parameter size and
   the ``num_ctx`` it is *configured* with;
3. ``GET /api/tags``: the model's digest;
4. (optionally) one tiny generation, which loads the model, then ``GET /api/ps``: the context the
   loaded instance really has, its size in VRAM and how much of it is on the GPU;
5. ``nvidia-smi``: GPU name, driver and VRAM in use.

The result is the **reproducibility record**.  It goes into the run manifest, into every batch
manifest, and into every ``results.jsonl`` row of a local condition, so that results of a local
model can never be pooled with an API model's by accident, nor with a different build of the same
alias.  A model that cannot be shown to have at least the context its alias is allowed with
(``[routes] local_aliases``) is refused: the server would silently drop the start of a longer
prompt.  Nothing here changes anything on the model server except loading the model.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from cascadebench.hashing import canonical_json, sha256_bytes
from cascadebench.runner.preflight import (
    GpuFn,
    HttpFn,
    RoutePreflightError,
    http_json,
    read_gpu,
)

__all__ = [
    "RECORD_FORMAT",
    "capture_local_record",
    "compare_records",
    "relay_answers",
    "stable_fingerprint",
]

RECORD_FORMAT: Final = "cascadebench.local-model/1"
_NUM_CTX: Final = re.compile(r"^num_ctx\s+(\d+)\s*$", re.MULTILINE)
_BLOB: Final = re.compile(r"sha256-([0-9a-f]{64})")
_WARM_PROMPT: Final = "Reply with the single word: ready."
#: Fields whose change between two invocations of one run means the model is not the same.
_BLOCKING: Final = (
    ("alias", "the model alias"),
    ("digest", "the model digest"),
    ("weights_sha256", "the weights file"),
    ("quantization", "the quantization"),
    ("parameter_size", "the parameter size"),
    ("num_ctx_configured", "the configured context (num_ctx)"),
)
_WARNING: Final = (("ollama_version", "the Ollama version"),)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def relay_answers(base_url: str, *, http: HttpFn, timeout_s: float = 10.0) -> str:
    """The Ollama version when the server behind ``base_url`` answers ``/api/version``.

    Raises:
        RoutePreflightError: No answer, or an answer that is not Ollama's.
    """
    origin = base_url.rsplit("/v1", 1)[0]
    document = http_json(
        http, "GET", f"{origin}/api/version", timeout_s=timeout_s, what="local model server"
    )
    version = document.get("version") if isinstance(document, Mapping) else None
    if not isinstance(version, str) or not version:
        raise RoutePreflightError(
            f"local model server at {origin} did not report a version ({document!r})"
        )
    return version


def _tag_entry(tags: Any, alias: str) -> Mapping[str, Any] | None:
    models = tags.get("models") if isinstance(tags, Mapping) else None
    if not isinstance(models, list):
        return None
    for entry in models:
        if isinstance(entry, Mapping) and entry.get("name") in (alias, f"{alias}:latest"):
            return entry
    return None


def capture_local_record(
    base_url: str,
    alias: str,
    *,
    allowed_context: int,
    http: HttpFn,
    gpu: GpuFn = read_gpu,
    warm_up: bool = True,
) -> dict[str, Any]:
    """Ask the model server about ``alias`` and return its reproducibility record.

    Raises:
        RoutePreflightError: The server does not answer, does not know the alias, has no
            ``num_ctx`` configured, or has less context than ``allowed_context``.
    """
    origin = base_url.rsplit("/v1", 1)[0]
    version = relay_answers(base_url, http=http)
    show = http_json(
        http,
        "POST",
        f"{origin}/api/show",
        {"model": alias},
        timeout_s=30.0,
        what=f"local model {alias!r}",
    )
    if not isinstance(show, Mapping):
        raise RoutePreflightError(f"local model {alias!r}: /api/show answered {show!r}")
    details = show.get("details") if isinstance(show.get("details"), Mapping) else {}
    parameters = show.get("parameters") if isinstance(show.get("parameters"), str) else ""
    modelfile = show.get("modelfile") if isinstance(show.get("modelfile"), str) else ""
    match = _NUM_CTX.search(parameters)
    configured = int(match.group(1)) if match else None
    if configured is None:
        raise RoutePreflightError(
            f"local model {alias!r} has no num_ctx configured: the server would use its own"
            " default context. Build the alias with PARAMETER num_ctx"
        )
    if configured < allowed_context:
        raise RoutePreflightError(
            f"local model {alias!r} is configured with num_ctx {configured}, below the"
            f" {allowed_context} tokens its alias is allowed with ([routes] local_aliases)"
        )
    tags = http_json(
        http, "GET", f"{origin}/api/tags", timeout_s=30.0, what=f"local model {alias!r}"
    )
    entry = _tag_entry(tags, alias)
    blob = _BLOB.search(modelfile)
    model_info = show.get("model_info") if isinstance(show.get("model_info"), Mapping) else {}
    native = next(
        (v for k, v in model_info.items() if k.endswith(".context_length") and isinstance(v, int)),
        None,
    )
    record: dict[str, Any] = {
        "format": RECORD_FORMAT,
        "captured_at": _now(),
        "base_url": base_url,
        "alias": alias,
        "ollama_version": version,
        "digest": entry.get("digest") if entry else None,
        "weights_sha256": blob.group(1) if blob else None,
        "size_bytes": entry.get("size") if entry else None,
        "family": details.get("family"),
        "parameter_size": details.get("parameter_size"),
        "quantization": details.get("quantization_level"),
        "format_name": details.get("format"),
        "parent_model": details.get("parent_model"),
        "modified_at": show.get("modified_at"),
        "native_context": native,
        "num_ctx_configured": configured,
        "allowed_context": allowed_context,
        "modelfile_parameters": parameters.split("\n") if parameters else [],
    }
    if warm_up:
        record["warm_up"] = _warm_up(origin, alias, http)
        record["loaded"] = _loaded(origin, alias, http, allowed_context)
    record["gpu"] = gpu()
    return record


def _warm_up(origin: str, alias: str, http: HttpFn) -> dict[str, Any]:
    started = datetime.now(UTC)
    document = http_json(
        http,
        "POST",
        f"{origin}/api/generate",
        {
            "model": alias,
            "prompt": _WARM_PROMPT,
            "stream": False,
            "options": {"num_predict": 8, "temperature": 0},
        },
        timeout_s=900.0,
        what=f"local model {alias!r} (warm-up)",
    )
    info: dict[str, Any] = {
        "seconds": round((datetime.now(UTC) - started).total_seconds(), 3),
        "ok": isinstance(document, Mapping) and bool(document.get("done", True)),
    }
    if isinstance(document, Mapping):
        for name in ("load_duration", "total_duration", "prompt_eval_count", "eval_count"):
            value = document.get(name)
            if isinstance(value, int):
                info[name] = value
    return info


def _loaded(origin: str, alias: str, http: HttpFn, allowed_context: int) -> dict[str, Any]:
    ps = http_json(http, "GET", f"{origin}/api/ps", timeout_s=10.0, what="local model server")
    models = ps.get("models") if isinstance(ps, Mapping) else None
    entry = next(
        (
            m
            for m in (models or [])
            if isinstance(m, Mapping) and m.get("name") in (alias, f"{alias}:latest")
        ),
        None,
    )
    if entry is None:
        raise RoutePreflightError(
            f"local model {alias!r} did not stay loaded after the warm-up request (/api/ps lists"
            " no such model)"
        )
    context = entry.get("context_length")
    if not isinstance(context, int):
        raise RoutePreflightError(
            f"local model {alias!r}: /api/ps does not report the loaded context length, so the"
            " context actually in use cannot be verified"
        )
    if context < allowed_context:
        raise RoutePreflightError(
            f"local model {alias!r} is loaded with a context of {context} tokens, below the"
            f" {allowed_context} its alias is allowed with"
        )
    size, vram = entry.get("size"), entry.get("size_vram")
    loaded: dict[str, Any] = {
        "context_length": context,
        "size_bytes": size,
        "size_vram_bytes": vram,
    }
    if isinstance(size, int) and isinstance(vram, int) and size > 0:
        loaded["gpu_fraction"] = round(vram / size, 4)
    return loaded


def stable_fingerprint(record: Mapping[str, Any]) -> str:
    """SHA-256 of the fields that identify the model build (not the capture time or the GPU load)."""
    keys = ("alias", "digest", "weights_sha256", "quantization", "parameter_size")
    keys += ("num_ctx_configured", "ollama_version")
    return sha256_bytes(canonical_json({key: record.get(key) for key in keys}))


def compare_records(old: Mapping[str, Any], new: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Differences between two records of one alias: ``(blocking, warnings)``.

    A different digest, weights file, quantization, parameter size or configured context means
    the results of the two parts of a run must not be pooled (blocking).  A different Ollama
    version (the app updates itself) is reported (warning).
    """
    blocking = [
        f"{label} changed: {old.get(key)!r} -> {new.get(key)!r}"
        for key, label in _BLOCKING
        if old.get(key) != new.get(key)
    ]
    warnings = [
        f"{label} changed: {old.get(key)!r} -> {new.get(key)!r}"
        for key, label in _WARNING
        if old.get(key) != new.get(key)
    ]
    return blocking, warnings
