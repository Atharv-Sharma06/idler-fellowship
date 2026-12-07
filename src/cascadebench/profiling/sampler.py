"""Background resource sampling to a JSONL file.

:class:`ResourceSampler` polls a set of readers (see
:mod:`cascadebench.profiling.readers`), each on its own interval and in its own
daemon thread, so a slow reader (``docker stats`` takes about a second) never
delays a fast one.  Every sample becomes one JSON line::

    {"t_unix": 1796500000.12, "t_rel_s": 3.004, "source": "host", "cpu_percent": 12.5, ...}

Failures are recorded, not raised: a reader that raises writes
``{"source": ..., "error": "..."}``; a missing program (``FileNotFoundError``)
or ``max_consecutive_errors`` failures in a row disable that reader for the
rest of the run (``{"source": ..., "event": "disabled", ...}``).

Use it as a context manager::

    with ResourceSampler(".scratch/prof/samples.jsonl", interval_s=1.0) as sampler:
        sampler.mark("job_start")
        ...
    print(sampler.summary()["host.cpu_percent"].p95)
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import IO, Any, Self

from cascadebench.profiling.readers import Reader, default_readers
from cascadebench.profiling.summary import MetricSummary, summarize_records

__all__ = ["ResourceSampler"]


class ResourceSampler:
    """Poll readers in background threads and record every sample.

    Args:
        path: JSONL file to append samples to (parent directories are
            created), or ``None`` to keep samples in memory only.
        interval_s: Interval of the default host and process-tree readers.
        readers: Readers to poll.  ``None`` builds :func:`default_readers`
            from the remaining arguments.
        docker_interval_s, docker_info_interval_s, gpu_interval_s: Intervals
            of the default Docker, Docker-daemon and GPU readers; ``None`` or
            0 disables one.
        container_filter: Passed to the default Docker reader to select the
            containers that count as "ours".
        process_pid: Process (or callable returning a pid) whose process tree
            the default readers should follow.
        keep_in_memory: Keep every record in :attr:`records` (needed by
            :meth:`summary`).
        max_consecutive_errors: Disable a reader after this many failures in a row.
        clock, wall_clock: Monotonic and wall clocks (injectable for tests).
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        interval_s: float = 1.0,
        readers: Sequence[Reader] | None = None,
        docker_interval_s: float | None = 5.0,
        docker_info_interval_s: float | None = 30.0,
        gpu_interval_s: float | None = 10.0,
        container_filter: Callable[[str], bool] | None = None,
        process_pid: int | Callable[[], int | None] | None = None,
        keep_in_memory: bool = True,
        max_consecutive_errors: int = 3,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s must be positive")
        if max_consecutive_errors < 1:
            raise ValueError("max_consecutive_errors must be at least 1")
        if readers is None:
            readers = default_readers(
                interval_s=interval_s,
                docker_interval_s=docker_interval_s,
                docker_info_interval_s=docker_info_interval_s,
                gpu_interval_s=gpu_interval_s,
                container_filter=container_filter,
                process_pid=process_pid,
            )
        names = [reader.name for reader in readers]
        if len(set(names)) != len(names):
            raise ValueError(f"reader names must be unique, got {names}")
        for reader in readers:
            if reader.interval_s <= 0:
                raise ValueError(f"reader {reader.name!r} has a non-positive interval")
        self.path = Path(path) if path is not None else None
        self.readers: tuple[Reader, ...] = tuple(readers)
        self.keep_in_memory = keep_in_memory
        self.max_consecutive_errors = max_consecutive_errors
        self._clock = clock
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._records: list[dict[str, Any]] = []
        self._handle: IO[str] | None = None
        self._t0: float | None = None
        self._started = False
        self._stopped = False
        self.disabled: dict[str, str] = {}
        self.error_counts: dict[str, int] = {reader.name: 0 for reader in self.readers}

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> Self:
        """Open the output file, prime the readers and start one thread per reader."""
        if self._started:
            raise RuntimeError("a ResourceSampler can be started only once")
        self._started = True
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._handle = self.path.open("a", encoding="utf-8")
        self._t0 = self._clock()
        self._write(
            {
                "source": "sampler",
                "event": "start",
                "readers": {r.name: r.interval_s for r in self.readers},
            }
        )
        for reader in self.readers:
            primed = False
            prime = getattr(reader, "prime", None)
            if callable(prime):
                try:
                    prime()
                    primed = True
                except Exception as exc:  # a failed prime is recorded like a failed read
                    self._record_error(reader, exc)
            thread = threading.Thread(
                target=self._run_reader,
                args=(reader, primed),
                name=f"sampler-{reader.name}",
                daemon=True,
            )
            self._threads.append(thread)
        for thread in self._threads:
            thread.start()
        return self

    def stop(self, timeout_s: float = 60.0) -> None:
        """Stop all threads, take a final sample of primed readers, close the file.

        The final sample covers the last partial interval of rate-based
        readers (CPU, disk), so even a run shorter than one interval leaves
        one sample.  Calling ``stop`` twice is harmless.
        """
        if not self._started or self._stopped:
            return
        self._stopped = True
        self._stop.set()
        deadline = self._clock() + timeout_s
        for thread in self._threads:
            thread.join(max(0.0, deadline - self._clock()))
        for reader in self.readers:
            if callable(getattr(reader, "prime", None)) and reader.name not in self.disabled:
                self._sample(reader)
        alive = [thread.name for thread in self._threads if thread.is_alive()]
        self._write({"source": "sampler", "event": "stop", "threads_still_running": alive})
        with self._lock:
            if self._handle is not None:
                self._handle.close()
                self._handle = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.stop()

    # ------------------------------------------------------------------ recording

    def mark(self, label: str, **fields: Any) -> None:
        """Record an event (for example the start and end of a job) in the sample stream."""
        self._write({"source": "mark", "label": label, **fields})

    @property
    def records(self) -> list[dict[str, Any]]:
        """A copy of every record written so far (empty if ``keep_in_memory`` is false)."""
        with self._lock:
            return list(self._records)

    def samples(self, source: str) -> list[dict[str, Any]]:
        """The successful samples of one reader, in time order."""
        return [
            r
            for r in self.records
            if r.get("source") == source and "error" not in r and "event" not in r
        ]

    def summary(self) -> dict[str, MetricSummary]:
        """Mean, p50, p95, min and max of every metric recorded so far."""
        measured = {reader.name for reader in self.readers}
        return summarize_records(
            r for r in self.records if r.get("source") in measured and "event" not in r
        )

    def _write(self, record: Mapping[str, Any]) -> None:
        now_wall = self._wall_clock()
        now = self._clock()
        full = {
            "t_unix": round(now_wall, 3),
            "t_rel_s": round(now - (self._t0 if self._t0 is not None else now), 3),
            **record,
        }
        line = json.dumps(full, separators=(",", ":"), allow_nan=False, default=str)
        with self._lock:
            if self.keep_in_memory:
                self._records.append(full)
            if self._handle is not None:
                self._handle.write(line + "\n")
                self._handle.flush()

    def _record_error(self, reader: Reader, exc: BaseException) -> None:
        self.error_counts[reader.name] = self.error_counts.get(reader.name, 0) + 1
        self._write({"source": reader.name, "error": f"{type(exc).__name__}: {exc}"})

    def _sample(self, reader: Reader) -> bool:
        """Read once; return False when the reader must be disabled."""
        try:
            values = reader.read()
        except FileNotFoundError as exc:
            self._record_error(reader, exc)
            self._disable(reader, f"program not found: {exc}")
            return False
        except Exception as exc:  # recorded, never raised into the measured workload
            self._record_error(reader, exc)
            return True
        self._write({"source": reader.name, **values})
        return True

    def _disable(self, reader: Reader, reason: str) -> None:
        self.disabled[reader.name] = reason
        self._write({"source": reader.name, "event": "disabled", "reason": reason})

    def _run_reader(self, reader: Reader, primed: bool) -> None:
        consecutive = 0
        wait = reader.interval_s if primed else 0.0
        while not self._stop.wait(wait):
            started = self._clock()
            errors_before = self.error_counts.get(reader.name, 0)
            if not self._sample(reader):
                return
            if self.error_counts.get(reader.name, 0) > errors_before:
                consecutive += 1
                if consecutive >= self.max_consecutive_errors:
                    self._disable(reader, f"{consecutive} consecutive errors")
                    return
            else:
                consecutive = 0
            wait = max(0.0, reader.interval_s - (self._clock() - started))
