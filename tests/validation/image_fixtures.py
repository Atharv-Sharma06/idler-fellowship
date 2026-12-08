"""Docker image archives built by hand for the T07b audit tests.

``classic_archive`` writes the layout of the classic image store (the image id is the digest of the
configuration, layer files are plain tars); ``containerd_archive`` writes the layout this machine's
Docker produces (``blobs/sha256/<digest>`` for every blob, gzip layers, an index and a manifest;
the image id is the digest of the index).  A layer is a list of ``File``, ``Whiteout``, ``Dir``,
``Symlink`` and ``Hardlink`` members.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class File:
    path: str
    data: bytes


@dataclass(frozen=True)
class Whiteout:
    path: str  # the deleted file's path; stored as ".wh.<name>" next to it


@dataclass(frozen=True)
class Dir:
    path: str


@dataclass(frozen=True)
class Symlink:
    path: str
    target: str


@dataclass(frozen=True)
class Hardlink:
    path: str
    target: str


Member = File | Whiteout | Dir | Symlink | Hardlink


def tar_bytes(members: list[Member], *, compress: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for member in members:
            if isinstance(member, File):
                info = tarfile.TarInfo(member.path)
                info.size = len(member.data)
                tar.addfile(info, io.BytesIO(member.data))
            elif isinstance(member, Whiteout):
                parent, _sep, name = member.path.rpartition("/")
                info = tarfile.TarInfo(f"{parent}/.wh.{name}" if parent else f".wh.{name}")
                tar.addfile(info, io.BytesIO(b""))
            elif isinstance(member, Dir):
                info = tarfile.TarInfo(member.path)
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif isinstance(member, Symlink):
                info = tarfile.TarInfo(member.path)
                info.type = tarfile.SYMTYPE
                info.linkname = member.target
                tar.addfile(info)
            else:
                info = tarfile.TarInfo(member.path)
                info.type = tarfile.LNKTYPE
                info.linkname = member.target
                tar.addfile(info)
    data = buffer.getvalue()
    return gzip.compress(data, mtime=0) if compress == "gzip" else data


def _config(layers: int, env, history, labels, diff_ids: int | None = None) -> bytes:
    return json.dumps(
        {
            "architecture": "amd64",
            "os": "linux",
            "config": {"Env": list(env), "Labels": dict(labels or {})},
            "rootfs": {
                "type": "layers",
                "diff_ids": [
                    f"sha256:{i:064x}" for i in range(layers if diff_ids is None else diff_ids)
                ],
            },
            "history": [{"created_by": item} for item in history],
        }
    ).encode()


def _add(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


def classic_archive(
    directory: Path,
    layers: list[list[Member]],
    *,
    env=(),
    history=(),
    labels=None,
    diff_ids: int | None = None,
) -> tuple[Path, str]:
    config = _config(len(layers), env, history, labels, diff_ids)
    names = [f"{index}/layer.tar" for index in range(len(layers))]
    manifest = json.dumps([{"Config": "config.json", "Layers": names}]).encode()
    archive = directory / "classic.tar"
    with tarfile.open(archive, "w") as tar:
        _add(tar, "manifest.json", manifest)
        _add(tar, "config.json", config)
        for name, members in zip(names, layers, strict=True):
            _add(tar, name, tar_bytes(members))
    return archive, "sha256:" + hashlib.sha256(config).hexdigest()


def containerd_archive(
    directory: Path,
    layers: list[list[Member]],
    *,
    env=(),
    history=(),
    labels=None,
    break_index: bool = False,
    corrupt_index: bool = False,
) -> tuple[Path, str]:
    config = _config(len(layers), env, history, labels)
    blobs: dict[str, bytes] = {}

    def blob(data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        blobs[digest] = data
        return digest

    layer_digests = [blob(tar_bytes(members, compress="gzip")) for members in layers]
    config_digest = blob(config)
    manifest = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "config": {"digest": f"sha256:{config_digest}", "size": len(config)},
            "layers": [{"digest": f"sha256:{d}"} for d in layer_digests],
        }
    ).encode()
    manifest_digest = blob(manifest)
    other = "0" * 64 if break_index else manifest_digest
    index = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.index.v1+json",
            "manifests": [{"digest": f"sha256:{other}", "size": len(manifest)}],
        }
    ).encode()
    index_digest = blob(index)
    if corrupt_index:
        blobs[index_digest] = index + b" "  # the name no longer matches the content
    listing = json.dumps(
        [
            {
                "Config": f"blobs/sha256/{config_digest}",
                "RepoTags": ["fixture:latest"],
                "Layers": [f"blobs/sha256/{d}" for d in layer_digests],
            }
        ]
    ).encode()
    top = json.dumps({"manifests": [{"digest": f"sha256:{index_digest}"}]}).encode()
    archive = directory / "containerd.tar"
    with tarfile.open(archive, "w") as tar:
        _add(tar, "manifest.json", listing)
        _add(tar, "index.json", top)
        for digest, data in blobs.items():
            _add(tar, f"blobs/sha256/{digest}", data)
    return archive, f"sha256:{index_digest}"
