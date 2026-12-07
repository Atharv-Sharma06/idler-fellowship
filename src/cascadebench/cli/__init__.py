"""The ``cb`` command line (``cb = "cascadebench.cli:app"`` in pyproject.toml).

Command reference: ``docs/CLI.md``; ``cb --help`` and ``cb COMMAND --help``.
Heavy packages (Harbor, numpy, scipy) are imported inside the commands that
need them, so ``cb --help`` and ``cb doctor`` start quickly.
"""

from __future__ import annotations

from cascadebench.cli.commands import app

__all__ = ["app", "main"]


def main() -> None:
    """Entry point for ``python -m cascadebench.cli``."""
    app()
