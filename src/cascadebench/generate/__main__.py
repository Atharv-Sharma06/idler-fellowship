"""Command line: ``python -m cascadebench.generate <command> ...``.

Commands::

    families                                   list known families
    generate  --family F --seed-name N (--seed V --public | --new-secret-seed)
              --indices 0-9 --out DIR [--held-out 0.2] [--secrets FILE.key]
              [--org ORG] [--no-canary] [--regenerate]
    verify    MANIFEST [--secrets FILE.key] [--out-root DIR]
    crosscheck --family F --seed V --indices 0-9
    mark-used OUT_ROOT NAME [--note TEXT]
    public    MANIFEST OUTPUT                 write the publishable view
    mtimes    DIR                             re-apply content-derived mtimes

Exit status 0 on success, 1 when a check fails, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from cascadebench.generate import _pure


def _indices(text: str) -> list[int]:
    out: list[int] = []
    for part in text.split(","):
        start, dash, end = part.partition("-")
        if dash:
            out.extend(range(int(start), int(end) + 1))
        else:
            out.append(int(part))
    return out


def _config(args: argparse.Namespace) -> Any:
    from cascadebench.generate.instance import CanaryPolicy, GenerationConfig

    return GenerationConfig(
        org=args.org,
        canary=None if args.no_canary else CanaryPolicy(),
        held_out_fraction=args.held_out,
    )


def _cmd_families(_args: argparse.Namespace) -> int:
    from cascadebench.generate.family import get_family, known_families

    for name in known_families():
        family = get_family(name)
        print(f"{family.slug:12}  {family.version:8}  {name}")
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    from cascadebench.generate.family import get_family
    from cascadebench.generate.generator import generate
    from cascadebench.generate.instance import MasterSeed
    from cascadebench.generate.splits import SecretStore

    family = get_family(args.family)
    secrets = SecretStore(args.secrets) if args.secrets else None
    if args.new_secret_seed:
        seed = MasterSeed.new(args.seed_name, public=False)
    elif args.seed is not None:
        seed = MasterSeed(args.seed_name, args.seed, public=args.public)
    elif secrets is not None and secrets.master_seed(args.seed_name) is not None:
        seed = MasterSeed(args.seed_name, secrets.master_seed(args.seed_name) or 0)
    else:
        print("give --seed V [--public], --new-secret-seed, or a --secrets store holding the seed",
              file=sys.stderr)  # fmt: skip
        return 2
    result = generate(
        family, seed, _indices(args.indices), Path(args.out), _config(args),
        secrets=secrets, regenerate=args.regenerate,
    )  # fmt: skip
    for outcome in result.outcomes:
        record = result.manifest.record(outcome.name)
        split = record.split if record is not None else "?"
        print(f"{outcome.task:9}  {split:8}  {outcome.task_dir}")
    print(f"manifest {result.root.manifest_path} digest {result.manifest.digest}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from cascadebench.generate.manifest import load_manifest
    from cascadebench.generate.splits import SecretStore
    from cascadebench.generate.verify import verify_manifest

    report = verify_manifest(
        load_manifest(args.manifest),
        secrets=SecretStore(args.secrets) if args.secrets else None,
        out_root=args.out_root,
    )
    print(report.summary())
    return 0 if report.ok else 1


def _cmd_crosscheck(args: argparse.Namespace) -> int:
    from cascadebench.generate.family import get_family
    from cascadebench.generate.instance import MasterSeed
    from cascadebench.generate.verify import check_cross_interpreter

    report = check_cross_interpreter(
        get_family(args.family),
        MasterSeed("crosscheck", args.seed, public=True),
        _indices(args.indices),
        _config(args),
    )
    if report.skipped:
        print(f"skipped: {report.skipped}")
        return 1
    for run in report.runs:
        print(f"{run['status']:8}  python {run['python']:8}  hash seed {run['hash_seed']}  "
              f"{run['detail'][:120]}")  # fmt: skip
    return 0 if report.ok else 1


def _cmd_mark_used(args: argparse.Namespace) -> int:
    from cascadebench.generate.writer import mark_used

    print(mark_used(args.out_root, args.name, note=args.note))
    return 0


def _cmd_public(args: argparse.Namespace) -> int:
    from cascadebench.generate.manifest import load_manifest, public_manifest, save_manifest

    print(save_manifest(public_manifest(load_manifest(args.manifest)), args.output))
    return 0


def _cmd_mtimes(args: argparse.Namespace) -> int:
    from cascadebench.generate.writer import normalise_mtimes

    print(f"{normalise_mtimes(args.directory)} file(s)")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m cascadebench.generate")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("families").set_defaults(run=_cmd_families)

    def config_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--org", default="cascadebench")
        p.add_argument("--no-canary", action="store_true")
        p.add_argument("--held-out", type=float, default=0.0)

    p = sub.add_parser("generate")
    p.add_argument("--family", required=True)
    p.add_argument("--seed-name", required=True)
    p.add_argument("--seed", type=int)
    p.add_argument("--public", action="store_true")
    p.add_argument("--new-secret-seed", action="store_true")
    p.add_argument("--indices", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--secrets")
    p.add_argument("--regenerate", action="store_true")
    config_options(p)
    p.set_defaults(run=_cmd_generate)

    p = sub.add_parser("verify")
    p.add_argument("manifest")
    p.add_argument("--secrets")
    p.add_argument("--out-root")
    p.set_defaults(run=_cmd_verify)

    p = sub.add_parser("crosscheck")
    p.add_argument("--family", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--indices", required=True)
    config_options(p)
    p.set_defaults(run=_cmd_crosscheck)

    p = sub.add_parser("mark-used")
    p.add_argument("out_root")
    p.add_argument("name")
    p.add_argument("--note", default="")
    p.set_defaults(run=_cmd_mark_used)

    p = sub.add_parser("public")
    p.add_argument("manifest")
    p.add_argument("output")
    p.set_defaults(run=_cmd_public)

    p = sub.add_parser("mtimes")
    p.add_argument("directory")
    p.set_defaults(run=_cmd_mtimes)

    args = parser.parse_args(argv)
    try:
        return int(args.run(args))
    except _pure.GenerationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
