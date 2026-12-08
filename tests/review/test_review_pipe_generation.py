"""Review rev4: determinism, held-out soundness and seed independence of the pipeline family.

* Generation from clean directories under another umask, time zone, locale, hash seed and working
  directory writes identical bytes, modes and (content-derived) mtimes.
* ``cb generate verify`` accepts a clean root and names the instance whose workspace was edited.
* A pool with a held-out fraction never splits a matched pair; its public view lists no held-out
  instance, no secret value and no per-instance answer.
* Two master seeds give different registers, faults and sensor-log designs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import rev4_scorer

from cascadebench.generate import GenerationConfig, MasterSeed, get_family
from cascadebench.generate.instance import render_instance

FAMILY = "fertilizer-pipeline"
PREFIX = "environment/workspace/"


def generate(
    out: Path,
    *,
    umask: int,
    tz: str,
    lang: str,
    hashseed: str,
    cwd: Path,
    indices: str = "0-5",
    extra: list[str] | None = None,
) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    cwd.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "TZ": tz, "LANG": lang, "LC_ALL": lang, "PYTHONHASHSEED": hashseed}
    env.pop("PYTHONPATH", None)
    cmd = [
        sys.executable,
        "-m",
        "cascadebench.generate",
        "generate",
        "--family",
        FAMILY,
        "--seed-name",
        "rev4det",
        "--seed",
        "424242",
        "--public",
        "--indices",
        indices,
        "--out",
        str(out),
        *(extra or []),
    ]

    def drop_umask() -> None:
        os.umask(umask)

    subprocess.run(cmd, cwd=cwd, env=env, check=True, capture_output=True, preexec_fn=drop_umask)


def tree(root: Path) -> dict[str, tuple[int, int, int]]:
    """relative path -> (mode, mtime ns, size) of every file, plus its bytes' hash via size/mtime."""
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name not in (".generate.lock", "manifest.json"):
            st = path.stat()
            out[path.relative_to(root).as_posix()] = (
                st.st_mode & 0o7777,
                st.st_mtime_ns,
                st.st_size,
            )
    return out


def contents(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != ".generate.lock"
    }


def test_generation_is_identical_under_other_umask_timezone_locale_hash_seed_and_cwd(
    tmp_path: Path,
) -> None:
    variants = [
        dict(umask=0o022, tz="UTC", lang="C.UTF-8", hashseed="0", cwd=tmp_path / "w1"),
        dict(umask=0o077, tz="Asia/Kolkata", lang="C.UTF-8", hashseed="12345", cwd=tmp_path / "w2"),
        dict(umask=0o002, tz="America/Los_Angeles", lang="C", hashseed="999", cwd=Path("/tmp")),
        dict(umask=0o027, tz="Pacific/Kiritimati", lang="POSIX", hashseed="random", cwd=Path("/")),
    ]
    roots = []
    for n, variant in enumerate(variants):
        roots.append(tmp_path / f"gen{n}")
        generate(roots[-1], **variant)
    base_bytes, base_stat = contents(roots[0]), tree(roots[0])
    assert any(name.endswith("score.py") for name in base_bytes)
    for root in roots[1:]:
        assert contents(root) == base_bytes
        assert (
            tree(root) == base_stat
        )  # modes and content-derived mtimes do not depend on the umask
    manifests = {json.loads((r / "manifest.json").read_text())["digest"] for r in roots}
    assert len(manifests) == 1


def test_verify_accepts_a_clean_root_and_names_an_edited_instance(tmp_path: Path) -> None:
    root = tmp_path / "gen"
    generate(root, umask=0o022, tz="UTC", lang="C.UTF-8", hashseed="0", cwd=tmp_path)
    verify = [
        sys.executable,
        "-m",
        "cascadebench.generate",
        "verify",
        str(root / "manifest.json"),
        "--out-root",
        str(root),
    ]
    ok = subprocess.run(verify, capture_output=True, text=True, check=False)
    assert ok.returncode == 0 and "0 with problems" in ok.stdout, ok.stdout + ok.stderr
    victim = next((root / "tasks").glob("pipeline-4-*")) / "environment/workspace/protocol.md"
    victim.write_text(victim.read_text() + " ")
    bad = subprocess.run(verify, capture_output=True, text=True, check=False)
    assert (
        bad.returncode != 0
        and "pipeline-4-" in bad.stdout
        and "differs from the manifest" in bad.stdout
    )


def test_a_held_out_pool_never_splits_a_pair_and_its_public_view_hides_the_held_out_part(
    tmp_path: Path,
) -> None:
    secrets = tmp_path / "secrets.key"
    pool = tmp_path / "pool"
    env = {**os.environ}
    subprocess.run(
        [
            sys.executable,
            "-m",
            "cascadebench.generate",
            "generate",
            "--family",
            FAMILY,
            "--seed-name",
            "rev4ho",
            "--new-secret-seed",
            "--secrets",
            str(secrets),
            "--indices",
            "0-71",
            "--out",
            str(pool),
            "--held-out",
            "0.5",
        ],
        env=env,
        check=True,
        capture_output=True,
    )
    manifest = json.loads((pool / "manifest.json").read_text())
    split = {i["index"]: i["split"] for i in manifest["instances"]}
    assert 8 <= manifest["held_out"]["count"] <= 64
    for pair in range(36):
        assert split[2 * pair] == split[2 * pair + 1], pair
    assert {"public", "held-out"} == set(split.values())
    view = tmp_path / "public.json"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "cascadebench.generate",
            "public",
            str(pool / "manifest.json"),
            str(view),
        ],
        check=True,
        capture_output=True,
    )
    public = json.loads(view.read_text())
    held = {i for i, s in split.items() if s == "held-out"}
    assert {i["index"] for i in public["instances"]} == set(split) - held
    assert public["held_out"]["count"] == len(held) and public["held_out"]["commitment"]
    text = view.read_text()
    secret = json.loads(secrets.read_text())
    for value in json.dumps(secret).replace('"', " ").split():
        if len(value) >= 16:
            assert value not in text, "a secret value is in the public view"
    # the view states counts and factors of public instances only: no id, sensor or session of a fault
    for answer_bearing in (
        "invalid_ids",
        "invalid_records",
        "conclusion_changes",
        "decoy_sensor",
        "first_session",
        "last_session",
        "delta",
        "alternatives",
    ):
        assert answer_bearing not in text


def test_two_master_seeds_give_different_datasets_faults_and_sensor_logs(tmp_path: Path) -> None:
    family = get_family(FAMILY)
    a, b = MasterSeed("rev4a", 20261211, public=True), MasterSeed("rev4b", 20261212, public=True)
    same_register = same_invalid = same_log = 0
    for k in range(12):
        sets = []
        for n, master in enumerate((a, b)):
            rendered = render_instance(family, master, 2 * k, GenerationConfig())
            root = tmp_path / f"s{k}{n}"
            for name, spec in rendered.files.items():
                if name.startswith(PREFIX):
                    (root / "ws" / name[len(PREFIX) :]).parent.mkdir(parents=True, exist_ok=True)
                    (root / "ws" / name[len(PREFIX) :]).write_bytes(spec.content)
            (root / "i.md").write_bytes(rendered.files["instruction.md"].content)
            sets.append(rev4_scorer.PairScorer(root / "ws", root / "i.md"))
        same_register += sets[0].files["data/readings.csv"] == sets[1].files["data/readings.csv"]
        same_log += sets[0].files["data/sensor_log.csv"] == sets[1].files["data/sensor_log.csv"]
        same_invalid += sets[0].final_invalid == sets[1].final_invalid
    assert (same_register, same_log, same_invalid) == (0, 0, 0)


@pytest.mark.parametrize("fraction", [0.0])
def test_a_pool_without_held_out_has_only_public_instances(tmp_path: Path, fraction: float) -> None:
    generate(
        tmp_path / "gen",
        umask=0o022,
        tz="UTC",
        lang="C.UTF-8",
        hashseed="0",
        cwd=tmp_path,
        indices="0-3",
    )
    manifest = json.loads((tmp_path / "gen" / "manifest.json").read_text())
    assert manifest["held_out"] == {"commitment": None, "count": 0}
    assert {i["split"] for i in manifest["instances"]} == {"public"}
