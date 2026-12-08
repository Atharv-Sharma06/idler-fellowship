"""What a gate's check receives, per level."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cascadebench.hashing import hash_tree
from cascadebench.validation import _harbor
from cascadebench.validation._harbor import TrialRecord
from cascadebench.validation.settings import ValidationSettings
from cascadebench.validation.taskfiles import TaskFiles

if TYPE_CHECKING:
    from cascadebench.validation.session import DynamicSession

__all__ = ["BenchmarkContext", "ResultContext", "TaskContext"]


@dataclass
class TaskContext:
    """One task under validation.

    Attributes:
        files: Parsed view of the task directory.
        settings: Validation settings.
        controls_dir: Root of the negative controls (``controls/<task dir name>/*.sh``).
        tamper_dir: Directory of the generic tamper scripts.
        session: The dynamic session, set only while Docker gates run.
    """

    files: TaskFiles
    settings: ValidationSettings
    controls_dir: Path | None
    tamper_dir: Path
    session: DynamicSession | None = None
    work_dir: Path | None = None

    @property
    def root(self) -> Path:
        return self.files.root

    def control_scripts(self) -> list[Path]:
        """Negative controls of this task, sorted by name."""
        if self.controls_dir is None:
            return []
        directory = self.controls_dir / self.files.dir_name
        if not directory.is_dir():
            return []
        return sorted(p for p in directory.glob("*.sh") if p.is_file())

    def tamper_scripts(self) -> list[Path]:
        if not self.settings.tamper_controls or not self.tamper_dir.is_dir():
            return []
        return sorted(p for p in self.tamper_dir.glob("*.sh") if p.is_file())


@dataclass
class BenchmarkContext:
    """A set of tasks under validation, with the task reports when available."""

    tasks: Sequence[TaskFiles]
    settings: ValidationSettings
    work_dir: Path
    task_reports: Sequence[Any] = field(default_factory=list)
    #: The repository root: evidence shows paths below it relative to it, so a published report
    #: does not carry the path of the checkout it was made in.
    root: Path | None = None
    #: The benchmark card the card gates (B06 to B09) compare with the files; None takes
    #: ``configs/benchmark/cascadebench.toml`` below ``root``.
    card: Path | None = None
    #: Probe of the live environment for B08 (a function returning ``{fact: version or None}``);
    #: None probes this machine once per process.  Tests give a fake environment here.
    environment_probe: Callable[[], Mapping[str, str | None]] | None = None
    #: The generation framework's secret store (a ``*.key`` file), when the owner gives one: B06
    #: then recomputes the held-out commitment and searches for the secret master seed itself.
    #: Never recorded in a report; the gate reads the salt and the seeds and shows neither.
    secrets: Path | None = None
    _digests: dict[Path, tuple[str, str | None]] = field(default_factory=dict, repr=False)

    def shown(self, path: Path) -> str:
        """``path`` relative to the repository root when it lies below it, else as given."""
        if self.root is not None:
            try:
                return Path(path).resolve().relative_to(self.root).as_posix()
            except ValueError:
                pass
        return str(path)

    def digests(self, files: TaskFiles) -> tuple[str, str | None]:
        """``(hash_tree digest, Harbor content digest)`` of one task, computed once."""
        if files.root not in self._digests:
            tree = hash_tree(files.root).digest
            self._digests[files.root] = (tree, _harbor.harbor_digest(files.root))
        return self._digests[files.root]


@dataclass
class ResultContext:
    """Trial records of a claimed result."""

    trials: Sequence[TrialRecord]
    settings: ValidationSettings
    planned: int | None = None
    sources: Sequence[str] = field(default_factory=list)
