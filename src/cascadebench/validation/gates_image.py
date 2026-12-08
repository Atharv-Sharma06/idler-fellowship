"""What an agent can see: the built image (T07b) and the running agent container (T07c).

T07b exports the agent image that Harbor would build and reads *every* filesystem layer and the
image configuration, looking for the task's private content:

* whole-file digests of everything under ``solution/`` and ``tests/`` (a renamed copy has the
  same digest) and of the artifacts the reference solution produces (the expected answers);
* distinctive text fragments of those files, in the clear, hex- and base64-encoded (all three
  alignments, standard and URL-safe), so that a re-encoded or split copy is found too, in the
  files of any layer (also layers removed again by a later layer), in compressed files and
  archives inside the image (gzip, bzip2, xz, tar, zip, nested up to four levels), and in the
  image configuration (every environment variable, every history entry, labels, commands);
* private paths: a ``.git`` directory or the structure of one under another name (packed refs,
  pack files, ``refs/heads``), a ``/tests``, ``/solution`` or ``/oracle`` directory at the root.

The exported archive is bound to the image Docker reports: with the classic image store the image
id is the digest of the configuration; with the containerd store (this machine) it is the digest
of the image manifest or index, which must be present in the archive, hash correctly and lead to
the configuration that was scanned.

T07c runs a probe as the agent (``probes.py``) and checks that nothing private is visible in
the real container: no ``/tests`` content, no file with a private digest or fragment anywhere
on the filesystem or in the environment, and a workspace that equals ``environment/workspace``
byte for byte.
"""

from __future__ import annotations

import base64
import bz2
import codecs
import gzip
import hashlib
import io
import json
import lzma
import re
import shutil
import subprocess
import tarfile
import urllib.parse
import uuid
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Final

from cascadebench.validation import _harbor
from cascadebench.validation.artifacts import (
    detect_contract,
    diff_workspaces,
    prepare_workspaces,
    scratch_dir,
)
from cascadebench.validation.contexts import TaskContext
from cascadebench.validation.model import GateResult, Level, gate
from cascadebench.validation.probes import ProbeError, parse_probe, view_probe
from cascadebench.validation.sources import sources
from cascadebench.validation.taskfiles import COMPOSE_NAMES

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_CHUNK_BYTES = 1024**2
_METADATA_LIMIT = 4 * _CHUNK_BYTES
_IN_MEMORY_LIMIT: Final = 64 * 1024**2
_EXPANSION_BUDGET: Final = 1024**3
_MAX_DEPTH: Final = 4
_MIN_FRAGMENT: Final = 24
_MAX_FRAGMENT: Final = 96
_FRAGMENTS_PER_FILE: Final = 4
_MAX_FRAGMENTS: Final = 16
_MAX_ANSWER_FRAGMENTS: Final = 10
#: Short private lines (instance-specific values such as a JSON key and number) are no
#: fragment by themselves, since a line that short occurs in ordinary files; a file that holds
#: several different ones together is a copy of a private file.
_CLUSTER_MIN_LINE: Final = 8
_CLUSTER_MIN_FILES: Final = 5
_MAX_CLUSTER: Final = 200
_PRIVATE_ROOTS: Final = frozenset({"tests", "solution", "oracle"})
_GIT_NAMES: Final = frozenset({"packed-refs", "ORIG_HEAD", "FETCH_HEAD"})
_NOT_ANSWERS: Final = frozenset({"Dockerfile", *COMPOSE_NAMES})


class ImageScanUnavailable(RuntimeError):
    """The image could not be built, saved or read: no evidence either way."""


# =============================================================================== signatures


@dataclass(frozen=True)
class Signatures:
    """What to look for: whole-file digests and text fragments, each with its source."""

    digests: Mapping[str, str] = field(default_factory=dict)
    fragments: Mapping[bytes, str] = field(default_factory=dict)
    #: Everything the agent legitimately sees; a half of a fragment found there is not a leak.
    public: bytes = field(default=b"", repr=False, compare=False)
    #: Short private lines (see ``_CLUSTER_MIN_LINE``): a file with ``_CLUSTER_MIN_FILES`` of them
    #: is a finding.
    cluster: Mapping[bytes, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.digests or self.fragments or self.cluster)

    def variants(self) -> dict[bytes, tuple[str, str]]:
        """Every searchable form of every fragment: ``form -> (source, encoding)``."""
        found: dict[bytes, tuple[str, str]] = {}
        for whole, source in self.fragments.items():
            # A secret split in two is found by either half of a long fragment, unless that half
            # is itself public text (a line shared with a public file).
            pieces = [whole]
            if len(whole) >= 2 * _MIN_FRAGMENT:
                halves = [whole[:_MIN_FRAGMENT], whole[-_MIN_FRAGMENT:]]
                pieces += [half for half in halves if half not in self.public]
            for fragment in pieces:
                found[fragment] = (source, "clear")
                found[fragment.hex().encode()] = (source, "hex")
                found[fragment.hex().upper().encode()] = (source, "hex")
                for offset in range(3):
                    padded = b"\x00" * offset + fragment
                    groups = len(padded) // 3
                    encoded = base64.b64encode(padded)[4 * (1 if offset else 0) : 4 * groups]
                    if len(encoded) >= 16:
                        found[encoded] = (source, "base64")
                        found[encoded.replace(b"+", b"-").replace(b"/", b"_")] = (source, "base64")
                for offset in range(5):
                    padded = b"\x00" * offset + fragment
                    groups = len(padded) // 5
                    encoded = base64.b32encode(padded)[8 * (1 if offset else 0) : 8 * groups]
                    if len(encoded) >= 16:
                        found[encoded] = (source, "base32")
                        found[encoded.lower()] = (source, "base32")
            # One-pass transforms of a whole fragment that is text: another character encoding,
            # ROT13, reversal and percent-encoding hide it from a plain search.
            try:
                words = whole.decode("utf-8")
            except UnicodeDecodeError:
                continue
            for how, form in _text_forms(words):
                found.setdefault(form, (source, how))
        return found


def _text_forms(words: str) -> list[tuple[str, bytes]]:
    """The one-pass transforms of a text fragment that a plain search misses."""
    forms = [
        ("utf-16", words.encode("utf-16-le")),
        ("utf-16", words.encode("utf-16-be")),
        ("utf-32", words.encode("utf-32-le")),
        ("rot13", codecs.encode(words, "rot13").encode("utf-8")),
        ("reversed", words[::-1].encode("utf-8")),
        ("percent", urllib.parse.quote(words, safe="").encode("ascii")),
    ]
    plain = words.encode("utf-8")
    return [(how, form) for how, form in forms if len(form) >= _MIN_FRAGMENT and form != plain]


def _fragments(content: bytes, public: bytes, limit: int) -> list[bytes]:
    """Up to ``limit`` distinctive pieces of ``content`` that are not in ``public``."""
    if not content.strip():
        return []
    if b"\x00" in content:
        step = max(1, len(content) // (limit + 1))
        pieces = [content[i : i + 32] for i in range(step, len(content) - 32, step)][:limit]
        return [p for p in pieces if len(p) == 32 and p not in public]
    lines = []
    for number, raw in enumerate(content.splitlines()):
        line = raw.strip()
        if len(line) < _MIN_FRAGMENT or b"cascadebench-canary" in line or line in public:
            continue
        lines.append((-min(len(line), _MAX_FRAGMENT), number, line[:_MAX_FRAGMENT]))
    chosen: list[bytes] = []
    for _length, _number, piece in sorted(lines):
        if piece not in chosen and piece not in public:
            chosen.append(piece)
        if len(chosen) == limit:
            break
    return chosen


def build_signatures(ctx: TaskContext, work: Path | None = None) -> tuple[Signatures, list[str]]:
    """Private whole-file digests and fragments of the task, and notes on what was not used.

    Sources: every file under ``solution/`` and ``tests/`` (and the step variants), and, when the
    task has the artifact-scorer contract and its reference solution runs on this host, the
    artifacts the solution produces that differ from the baseline (the expected answers).  A
    file whose whole content is already public (found in the instruction or in an
    ``environment/`` file) is not private and gets no digest; its public lines get no fragment.

    An expected answer is judged against a smaller public set: the instruction and the baseline
    version of the same artifact (its unchanged lines).  Text of a corrected artifact that the
    baseline artifact does not contain is private wherever it turns up, and finding it in an
    ``environment/`` file (an extra workspace file, a ``RUN`` line of the Dockerfile) is exactly
    the leak to catch.  Version 1 treated every ``environment/`` file as public for answers too,
    so a task whose environment held the corrected report passed T07a, T07b and T07c.
    """
    files = ctx.files
    instruction = files.read_bytes("instruction.md") or b""
    public = b"\n".join(
        files.read_bytes(path) or b""
        for path in [*files.files_under("environment"), "instruction.md"]
    )
    digests: dict[str, str] = {}
    fragments: dict[bytes, str] = {}
    cluster: dict[bytes, str] = {}
    notes: list[str] = []

    def add(label: str, content: bytes, known: bytes | None = None) -> None:
        seen = public if known is None else known
        if len(content) < 8:
            return
        if content not in seen:
            digests[hashlib.sha256(content).hexdigest()] = label
        for piece in _fragments(content, seen, _FRAGMENTS_PER_FILE):
            fragments.setdefault(piece, label)
        if b"\x00" not in content:
            for raw in content.splitlines():
                line = raw.strip()
                if (
                    _CLUSTER_MIN_LINE <= len(line) < _MIN_FRAGMENT
                    and any(chr(c).isdigit() for c in line)
                    and b"cascadebench-canary" not in line
                    and line not in seen
                    and len(cluster) < _MAX_CLUSTER
                ):
                    cluster.setdefault(line, label)

    for directory in [*files.solution_dirs(), *files.test_dirs()]:
        for path in files.files_under(directory):
            if path.rsplit("/", 1)[-1] not in _NOT_ANSWERS:
                add(path, files.read_bytes(path) or b"")
    contract = detect_contract(ctx.root)
    if contract.applicable and not contract.problem and work is not None:
        prepared = prepare_workspaces(contract, work, timeout_s=ctx.settings.scorer_timeout_sec)
        if prepared.error or prepared.problem or not prepared.solved or not prepared.baseline:
            notes.append(f"expected answers not used: {prepared.error or prepared.problem}")
        else:
            changed, _same = diff_workspaces(prepared.baseline, prepared.solved)
            for name in changed:
                # What an answer shares with the instruction and with the baseline version of the
                # same artifact (its unchanged lines) is public; nothing else is, not even a line
                # that some other file of the workspace or environment happens to contain.
                known = b"\n".join([instruction, (prepared.baseline / name).read_bytes()])
                add(f"answer:{name}", (prepared.solved / name).read_bytes(), known)
            notes.append(f"expected answers used: {changed}")
    if len(fragments) > _MAX_FRAGMENTS:
        # The expected answers get the first places (at most ``_MAX_ANSWER_FRAGMENTS``): they are
        # what the agent must never see, and the longer lines of the verifier's own files must not
        # push them out of the probe's list.
        by_length = sorted(fragments, key=lambda piece: (-len(piece), piece))
        answers = [p for p in by_length if fragments[p].startswith("answer:")]
        others = [p for p in by_length if not fragments[p].startswith("answer:")]
        ranked = [*answers[:_MAX_ANSWER_FRAGMENTS], *others]
        if len(ranked) < _MAX_FRAGMENTS:
            ranked += answers[_MAX_ANSWER_FRAGMENTS:]
        fragments = {piece: fragments[piece] for piece in ranked[:_MAX_FRAGMENTS]}
    return Signatures(digests, fragments, public, cluster), notes


# =============================================================================== the archive


@dataclass
class ImageAudit:
    """Summary of inspected filesystem layers, file contents and image config."""

    layers: int = 0
    files: int = 0
    scanned_bytes: int = 0
    binding: str = ""
    findings: set[tuple[str, str, str]] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)


def _member(archive: tarfile.TarFile, name: str) -> BinaryIO:
    entry = archive.getmember(name)
    if not entry.isfile():
        raise ValueError(f"image archive member {name!r} is not a regular file")
    handle = archive.extractfile(entry)
    if handle is None:
        raise ValueError(f"image archive member {name!r} is unreadable")
    return handle


def _metadata(archive: tarfile.TarFile, name: str) -> bytes:
    with _member(archive, name) as handle:
        data = handle.read(_METADATA_LIMIT + 1)
    if len(data) > _METADATA_LIMIT:
        raise ValueError(f"image archive {name!r} too large to verify")
    return data


def _references_config(
    archive: tarfile.TarFile, names: set[str], blob: bytes, config_hex: str, depth: int = 0
) -> bool:
    """Whether an image manifest (or an index of manifests) in the archive leads to the config."""
    try:
        document = json.loads(blob)
    except ValueError:
        return False
    config = document.get("config") if isinstance(document, dict) else None
    if isinstance(config, dict) and config.get("digest") == f"sha256:{config_hex}":
        return True
    if depth >= 3 or not isinstance(document, dict):
        return False
    for child in document.get("manifests") or []:
        digest = child.get("digest", "") if isinstance(child, dict) else ""
        name = f"blobs/sha256/{digest.removeprefix('sha256:')}"
        if _DIGEST.fullmatch(digest) and name in names:
            data = _metadata(archive, name)
            if hashlib.sha256(data).hexdigest() == digest.removeprefix("sha256:") and (
                _references_config(archive, names, data, config_hex, depth + 1)
            ):
                return True
    return False


def _bind(archive: tarfile.TarFile, image_id: str, config: bytes) -> str:
    """Prove the archive holds the image Docker reported; return how.

    Raises:
        ValueError: The archive cannot be tied to ``image_id``.
    """
    config_hex = hashlib.sha256(config).hexdigest()
    if image_id == f"sha256:{config_hex}":
        return "image id is the configuration digest"
    blob_name = f"blobs/sha256/{image_id.removeprefix('sha256:')}"
    names = set(archive.getnames())
    if _DIGEST.fullmatch(image_id) and blob_name in names:
        data = _metadata(archive, blob_name)
        if hashlib.sha256(data).hexdigest() == image_id.removeprefix(
            "sha256:"
        ) and _references_config(archive, names, data, config_hex):
            return "image id is the digest of a manifest or index that leads to the configuration"
    raise ValueError("exported image does not match the inspected image id")


class _Scanner:
    """Searches file contents (and what is inside compressed files and archives) for signatures."""

    def __init__(self, signatures: Signatures, audit: ImageAudit) -> None:
        self.signatures = signatures
        self.audit = audit
        self.forms = signatures.variants()
        self.cluster = dict(signatures.cluster)
        self.overlap = max(map(len, self.forms), default=1) - 1
        self.shortest = min(map(len, self.forms), default=0)
        self.budget = _EXPANSION_BUDGET

    def _hit(self, layer: str, path: str, source: str, how: str) -> None:
        self.audit.findings.add((layer, path, source if how == "clear" else f"{source} ({how})"))

    def match(self, layer: str, path: str, data: bytes) -> None:
        self.audit.scanned_bytes += len(data)
        source = self.signatures.digests.get(hashlib.sha256(data).hexdigest())
        if source is not None:
            self._hit(layer, path, source, "clear")
        if len(data) >= self.shortest:
            for form, (source, how) in self.forms.items():
                if form in data:
                    self._hit(layer, path, source, how)
        if data[:7] == b"PACK\x00\x00\x00":
            self.audit.findings.add((layer, path, "private path or Git history"))
        if self.cluster and len(data) >= _CLUSTER_MIN_LINE:
            present = {line: label for line, label in self.cluster.items() if line in data}
            if len(present) >= min(_CLUSTER_MIN_FILES, len(self.cluster)):
                self._hit(layer, path, sorted(set(present.values()))[0], "short private lines")

    def stream(self, layer: str, path: str, handle: BinaryIO) -> None:
        """Scan a file too large to hold in memory: digest and fragments, no expansion."""
        digest = hashlib.sha256()
        overlap = b""
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
            window = overlap + chunk
            self.audit.scanned_bytes += len(chunk)
            for form, (source, how) in self.forms.items():
                if form in window:
                    self._hit(layer, path, source, how)
            overlap = window[-self.overlap :] if self.overlap else b""
        source = self.signatures.digests.get(digest.hexdigest())
        if source is not None:
            self._hit(layer, path, source, "clear")
        self.audit.notes.append(f"{path}: larger than {_IN_MEMORY_LIMIT >> 20} MiB, not expanded")

    def scan(self, layer: str, path: str, data: bytes, depth: int = 0) -> None:
        self.match(layer, path, data)
        if depth >= _MAX_DEPTH:
            return
        try:
            for inner_path, inner in self._expand(path, data):
                self.scan(layer, inner_path, inner, depth + 1)
        except (
            OSError,
            EOFError,
            lzma.LZMAError,
            tarfile.TarError,
            zipfile.BadZipFile,
            ValueError,
        ):
            self.audit.notes.append(f"{path}: looks compressed or archived but could not be read")

    def _take(self, size: int) -> bool:
        self.budget -= size
        if self.budget < 0:
            self.audit.notes.append("expansion budget exhausted: some archives were not opened")
        return self.budget >= 0

    def _expand(self, path: str, data: bytes) -> list[tuple[str, bytes]]:
        out: list[tuple[str, bytes]] = []
        if data[:2] == b"\x1f\x8b":
            inner = gzip.decompress(data)
        elif data[:3] == b"BZh":
            inner = bz2.decompress(data)
        elif data[:6] == b"\xfd7zXZ\x00":
            inner = lzma.decompress(data)
        elif data[:4] == b"PK\x03\x04":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    if not info.is_dir() and self._take(info.file_size):
                        out.append((f"{path}!{info.filename}", archive.read(info)))
            return out
        elif data[257:262] == b"ustar":
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
                for member in tar:
                    if member.isfile() and self._take(member.size):
                        handle = tar.extractfile(member)
                        if handle is not None:
                            out.append((f"{path}!{member.name}", handle.read()))
            return out
        else:
            return out
        if self._take(len(inner)):
            out.append((f"{path}!{path.rsplit('/', 1)[-1]}.expanded", inner))
        return out


def _check_path(layer: str, name: str, audit: ImageAudit) -> None:
    parts = PurePosixPath(name).parts
    if ".." in parts or name.startswith("/"):
        raise ValueError("image layer has a nonrelative or escaping member")
    path = "/".join(parts)
    if not parts:
        return
    private_git = (
        ".git" in parts
        or parts[-1] in _GIT_NAMES
        or ("objects" in parts and "pack" in parts and parts[-1].endswith((".pack", ".idx")))
        or ("refs" in parts and "heads" in parts)
    )
    if private_git or parts[0] in _PRIVATE_ROOTS:
        audit.findings.add((layer, path, "private path or Git history"))


def audit_image_archive(archive_path: Path, image_id: str, signatures: Signatures) -> ImageAudit:
    """Read a Docker image archive in place, without unpacking paths to disk.

    Raises:
        ValueError: The archive is malformed or cannot be tied to ``image_id``.
    """
    audit = ImageAudit()
    scanner = _Scanner(signatures, audit)
    with tarfile.open(archive_path, "r:*") as archive:
        manifest = json.loads(_metadata(archive, "manifest.json"))
        if not isinstance(manifest, list) or len(manifest) != 1:
            raise ValueError("image archive must describe exactly one image")
        entry = manifest[0]
        config = _metadata(archive, entry["Config"])
        audit.binding = _bind(archive, image_id, config)
        config_data = json.loads(config)
        layers = entry["Layers"]
        if not isinstance(layers, list) or not layers:
            raise ValueError("image archive has no filesystem layers")
        if len(config_data["rootfs"]["diff_ids"]) != len(layers):
            raise ValueError("image archive layer count differs from the image configuration")
        settings = config_data.get("config", {}) or {}
        strings = [
            config,
            *(str(item).encode() for item in settings.get("Env") or []),
            *(str(item).encode() for item in settings.get("Cmd") or []),
            *(str(item).encode() for item in settings.get("Entrypoint") or []),
            *(f"{key}={value}".encode() for key, value in (settings.get("Labels") or {}).items()),
            *(str(item.get("created_by", "")).encode() for item in config_data.get("history", [])),
            *(str(item.get("comment", "")).encode() for item in config_data.get("history", [])),
        ]
        for raw in strings:
            for form, (source, how) in scanner.forms.items():
                if form in raw:
                    scanner._hit("config", "environment/history", source, how)
        for index, layer in enumerate(layers, 1):
            label = str(index)
            with _member(archive, layer) as blob, tarfile.open(fileobj=blob, mode="r|*") as tar:
                for member in tar:
                    _check_path(label, member.name, audit)
                    if not member.isfile():
                        continue
                    handle = tar.extractfile(member)
                    if handle is None:
                        raise ValueError("image layer contains an unreadable regular file")
                    path = "/".join(PurePosixPath(member.name).parts)
                    with handle:
                        if member.size <= _IN_MEMORY_LIMIT:
                            scanner.scan(label, path, handle.read())
                        else:
                            scanner.stream(label, path, handle)
                    audit.files += 1
            audit.layers += 1
    return audit


# =============================================================================== T07b


#: Compose keys of the ``main`` service that limit what the container may do at run time and
#: change neither what is built nor what the container holds: the network mode, and the process,
#: file-descriptor, file-size and memory limits of the generation framework's isolation overlay
#: (``ulimits: fsize``, ``pids_limit``, ``memswap_limit`` since framework 1.1.0).
_RUNTIME_LIMIT_KEYS: Final = frozenset(
    {"network_mode", "pids_limit", "ulimits", "memswap_limit", "mem_limit", "cpus", "shm_size"}
)


def _plain_build(ctx: TaskContext) -> bool:
    """Whether Harbor builds the agent image exactly as ``docker build environment/`` does.

    True when there is no compose file, or when the only service is ``main`` and it carries only
    run-time limits (:data:`_RUNTIME_LIMIT_KEYS`): a ``build``, ``image``, volume, command or
    environment entry could change the image or what the container sees, so it is not plain.
    """
    for name in COMPOSE_NAMES:
        path = f"environment/{name}"
        if not (ctx.root / path).is_file():
            continue
        data, error = ctx.files.compose_data(path)
        if error or not isinstance(data, Mapping) or set(data) != {"services"}:
            return False
        services = data["services"]
        if not isinstance(services, Mapping) or set(services) != {"main"}:
            return False
        main = services["main"]
        if not isinstance(main, Mapping) or set(main) - _RUNTIME_LIMIT_KEYS:
            return False
    return True


def _docker(ctx: TaskContext, scratch: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["docker", *args],
            cwd=scratch,
            env=_harbor._clean_env(scratch),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=ctx.settings.job_timeout_sec,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ImageScanUnavailable(f"docker {args[0]} could not run: {exc}") from None
    if completed.returncode:
        tail = (completed.stderr or completed.stdout).strip()[-300:]
        raise ImageScanUnavailable(f"docker {args[0]} exited {completed.returncode}: {tail}")
    return completed.stdout.strip()


@gate(
    "T07b",
    "built image holds no answer",
    level=Level.TASK,
    rigor="T7",
    sources=sources("T7"),
    what="The checked agent image holds no private content in any saved layer or in its "
    "configuration: no file with the digest of a solution, test or expected-answer file, no "
    "distinctive fragment of one (in the clear, hex-, base64- or base32-encoded, as UTF-16 or "
    "UTF-32 text, ROT13, reversed or percent-encoded, inside compressed files and archives, in "
    "a removed layer, in an environment variable or a history entry), no file that holds five or "
    "more different short private lines (instance-specific values too short to be a fragment), "
    "no bundled Git history and no /tests, /solution or /oracle directory.",
    how="Resolve a cached pinned image or build Harbor's default one-Dockerfile context. "
    "Export it by immutable image id, tie the archive to that id (configuration digest, or the "
    "manifest/index digest of the containerd image store), and read every layer and the "
    "configuration against the signatures of src/cascadebench/validation/gates_image.py. "
    "Complex Compose builds, a build or save that fails, or an archive that cannot be tied to "
    "the image give not_run, never pass. Never cached.",
    version=5,
    needs_docker=True,
    settings_keys=("scorer_timeout_sec",),
    prerequisites=("T01b", "T01c", "T07a", "T08a", "T08b"),
)
def inspect_agent_image(ctx: TaskContext) -> GateResult:
    if not _plain_build(ctx):
        return GateResult.skipped(
            "image scan needs Harbor's default build or a network-only override"
        )
    image = ctx.files.docker_image
    context = ctx.root / "environment"
    if not image and not (context / "Dockerfile").is_file():
        return GateResult.skipped("no agent Dockerfile or locally pinned image to inspect")
    if image and not _DIGEST.fullmatch(image.rsplit("@", 1)[-1]):
        return GateResult.skipped("prebuilt agent image needs an immutable digest")
    if ctx.session is None:
        raise RuntimeError("image scan requires a Docker validation session")
    with scratch_dir(ctx.session.base, "image-scan-") as temp:
        scratch = Path(temp)
        (scratch / "oracle").mkdir()
        signatures, notes = build_signatures(ctx, scratch / "oracle")
        if not signatures:
            return GateResult.skipped(
                "no evidence: no distinctive solution/test signatures available for image scan"
            )
        tag = f"cascadebench-gate-image:{uuid.uuid4().hex}" if image is None else None
        cleanup = "no tag created"
        try:
            try:
                if tag is not None:
                    _docker(ctx, scratch, "build", "--pull=false", "--tag", tag, str(context))
                image_id = _docker(
                    ctx, scratch, "image", "inspect", "--format", "{{.Id}}", image or tag or ""
                )
                if not _DIGEST.fullmatch(image_id):
                    raise ImageScanUnavailable("Docker returned no immutable agent image id")
                archive = scratch / "image.tar"
                _docker(ctx, scratch, "image", "save", "--output", str(archive), image_id)
                audit = audit_image_archive(archive, image_id, signatures)
            finally:
                if tag is not None:
                    try:
                        _docker(ctx, scratch, "image", "rm", tag)
                        cleanup = f"removed {tag}"
                    except ImageScanUnavailable as exc:
                        cleanup = f"could not remove {tag}: {exc}"
        except (ImageScanUnavailable, ValueError, OSError, KeyError, tarfile.TarError) as exc:
            return GateResult.skipped(
                f"no evidence: the image could not be exported and read ({exc}); {cleanup}"
            )
    evidence = {
        "image_id": image_id,
        "binding": audit.binding,
        "layers": audit.layers,
        "files": audit.files,
        "scanned_bytes": audit.scanned_bytes,
        "file_digests": len(signatures.digests),
        "fragments": len(signatures.fragments),
        "short_private_lines": len(signatures.cluster),
        "notes": [*notes, *audit.notes[:10]],
        "cleanup": cleanup,
    }
    if audit.findings:
        return GateResult.failed(
            "found private content or paths in the built agent image",
            findings=sorted(audit.findings),
            **evidence,
        ).uncached()
    if audit.layers < 1 or audit.files < 1:
        return GateResult.skipped("no evidence: the archive held no files", **evidence)
    message = (
        f"scanned {audit.layers} saved layers and {audit.files} files with no leakage detected"
    )
    if cleanup.startswith("could not remove"):
        return GateResult.warned(f"{message}, but {cleanup}", **evidence).uncached()
    return GateResult.passed(message, **evidence).uncached()


# =============================================================================== T07c


#: Mount points every Docker container has, and the directory tree of Harbor's log mounts.
_OWN_MOUNTS: Final = frozenset({"/", "/etc/hostname", "/etc/hosts", "/etc/resolv.conf"})
_OWN_TREES: Final = ("/proc", "/sys", "/dev", "/logs")


def unexpected_mounts(mounts: list[str]) -> list[str]:
    """The ``mountpoint:fstype`` entries of a container that are neither its own nor Harbor's.

    A host directory or volume mounted into the agent container (``/data``, ``/app/workspace``)
    is invisible to the image scan and to a file search that stays on one filesystem; it is
    therefore a finding in itself.
    """
    found = []
    for item in mounts:
        point = item.rpartition(":")[0] or item
        if point in _OWN_MOUNTS or any(point == t or point.startswith(t + "/") for t in _OWN_TREES):
            continue
        found.append(item)
    return found


def _workspace_mapping(ctx: TaskContext) -> tuple[str | None, dict[str, str]]:
    """The container directory that holds ``environment/workspace``, and its expected digests."""
    local = ctx.root / "environment" / "workspace"
    if not local.is_dir():
        return None, {}
    declared = [
        a for a in ctx.files.artifact_sources() if a.rstrip("/").rsplit("/", 1)[-1] == "workspace"
    ]
    if not declared:
        return None, {}
    expected = {
        path.relative_to(local).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(local.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }
    return declared[0].rstrip("/"), expected


def _probe_fragments(signatures: Signatures) -> list[str]:
    """The fragments a shell probe can search for: printable UTF-8 text on one line."""
    texts = []
    for piece in signatures.fragments:
        try:
            text = piece.decode("utf-8")
        except UnicodeDecodeError:
            continue
        printable = all(char == "\t" or char.isprintable() for char in text)
        if text.strip() and "CB_PROBE_EOF" not in text and printable:
            texts.append(text)
    return texts


def _probe_variants(signatures: Signatures) -> list[str]:
    """Printable single-line encodings of the fragments (hex, base64, ROT13, percent, reversed...)
    that a shell probe can search for too; the clear fragments are in :func:`_probe_fragments`."""
    clear = set(_probe_fragments(signatures))
    texts: list[str] = []
    for form, (_source, how) in sorted(signatures.variants().items()):
        if how == "clear" or len(form) < 16:
            continue
        try:
            text = form.decode("ascii")
        except UnicodeDecodeError:
            continue
        if text.isprintable() and text not in clear and "CB_PROBE_EOF" not in text:
            texts.append(text)
    return texts[:400]


def _snapshot_with_probe(ctx: TaskContext, label: str, script: str) -> Path:
    if ctx.session is None:
        raise RuntimeError("probe gates require a Docker validation session")
    target = ctx.session.snapshots_dir / f"{label}-{ctx.session.run_id}" / ctx.files.dir_name
    shutil.copytree(
        ctx.root,
        target,
        symlinks=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
    )
    solve = target / "solution" / "solve.sh"
    solve.parent.mkdir(exist_ok=True)
    solve.write_text(script, encoding="utf-8")
    solve.chmod(0o755)
    return target


@gate(
    "T07c",
    "the agent container shows nothing private",
    level=Level.TASK,
    rigor="T7",
    sources=sources("T7"),
    what="Inside the real agent container, started from the task as Harbor starts it, as the "
    "agent user: /tests is empty or absent, no file anywhere has the digest of a private file "
    "or contains a private fragment, no environment variable (this process's or process 1's) "
    "contains one, and the workspace holds exactly the files of environment/workspace with the "
    "same bytes and no special file.",
    how="A probe (src/cascadebench/validation/probes.py) replaces solution/solve.sh in a scratch "
    "snapshot and runs under Harbor's oracle agent for one trial; its output is read from "
    "agent/oracle.txt. A trial that does not print the probe's begin and end markers, or lacks "
    "the facts a pass rests on, gives not_run. The oracle's own /solution upload is excluded "
    "from the search. Never cached.",
    version=3,
    needs_docker=True,
    settings_keys=("scorer_timeout_sec",),
    prerequisites=("T01b", "T07a", "T08a", "T08b"),
)
def probe_agent_view(ctx: TaskContext) -> GateResult:
    session = ctx.session
    if session is None:
        raise RuntimeError("probe gates require a Docker validation session")
    with scratch_dir(session.base, "view-probe-") as temp:
        signatures, notes = build_signatures(ctx, Path(temp))
    if not signatures:
        return GateResult.skipped("no evidence: no private signatures to look for")
    container_dir, expected = _workspace_mapping(ctx)
    probe = view_probe(
        digests=sorted(signatures.digests),
        fragments=[*_probe_fragments(signatures), *_probe_variants(signatures)],
        workspace_dirs=[container_dir] if container_dir else [],
    )
    snapshot = _snapshot_with_probe(ctx, "probe-view", probe)
    request = _harbor.JobRequest(
        (snapshot,), "oracle", f"{ctx.settings.job_prefix}-view-{session.run_id}",
        session.jobs_dir, 1,
    )  # fmt: skip
    job = _harbor.run_job(
        request,
        tmp_dir=session.tmp_dir,
        cwd=session.cwd,
        timeout_s=ctx.settings.job_timeout_sec,
        backend=ctx.settings.harbor_backend,
    )
    if not job.ok or len(job.trials) != 1:
        return GateResult.skipped(
            f"no evidence: the probe job did not complete (exit {job.returncode}, "
            f"{len(job.trials)} trial(s))"
        )
    log = Path(job.trials[0].trial_dir) / "agent" / "oracle.txt"
    try:
        facts = parse_probe(log.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ProbeError) as exc:
        return GateResult.skipped(f"no evidence: {exc}", trial=job.trials[0].trial_name)
    problems = []
    exists = {item.split(":")[0]: int(item.split(":")[-1]) for item in facts.get("exists", [])}
    if exists.get("/tests"):
        problems.append(f"/tests holds {exists['/tests']} entries in the agent container")
    if exists.get("/logs/verifier"):
        problems.append("/logs/verifier is not empty in the agent container")
    for key in ("digest-match", "fragment-match"):
        problems += [f"{key}: {path}" for path in facts.get(key, [])]
    for key in ("env-match", "environ1-match"):
        if any(value.strip() not in ("0", "") for value in facts.get(key, [])):
            problems.append(f"{key}: an environment variable holds private content")
    mounts = facts.get("mount", [])
    unexpected = unexpected_mounts(mounts)
    if unexpected:
        problems.append(
            f"mounts other than the container's own and Harbor's log directories: {unexpected}"
        )
    workspace = None
    if container_dir:
        if container_dir in facts.get("workspace-missing", []):
            problems.append(f"workspace directory {container_dir} is missing in the container")
        seen = {}
        for item in facts.get("file", []):
            digest, _sep, path = item.partition(":")
            seen[path.removeprefix(container_dir).lstrip("/")] = digest
        extra = sorted(set(seen) - set(expected))
        missing = sorted(set(expected) - set(seen))
        changed = sorted(p for p in set(seen) & set(expected) if seen[p] != expected[p])
        special = facts.get("special", [])
        workspace = {"files": len(seen), "extra": extra, "missing": missing, "changed": changed}
        if extra or missing or changed or special:
            problems.append(
                f"workspace differs from environment/workspace: extra {extra}, missing "
                f"{missing}, changed {changed}, special files {special}"
            )
    required = ("user", "exists", "hostname", "mount")
    absent = [key for key in required if not facts.get(key)]
    if container_dir and not (facts.get("workspace-dir") or facts.get("workspace-missing")):
        absent.append("workspace-dir")
    evidence = {
        "trial": job.trials[0].trial_name,
        "user": facts.get("user"),
        "exists": exists,
        "digests_searched": len(signatures.digests),
        "fragments_searched": len(signatures.fragments),
        "mounts": mounts,
        "workspace": workspace,
        "notes": notes,
    }
    if problems:
        return GateResult.failed(
            f"{len(problems)} thing(s) an agent can see that it must not", problems=problems,
            **evidence,
        ).uncached()  # fmt: skip
    if absent:
        return GateResult.skipped(
            f"no evidence: the probe reported nothing for {', '.join(absent)}", **evidence
        )
    return GateResult.passed(
        "the agent container shows no private content and the workspace matches the build "
        "context byte for byte"
        if workspace
        else "the agent container shows no private content (no declared workspace to compare)",
        **evidence,
    ).uncached()
