# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a build job's time goes: each stage's start and end, in the job's log and its payload (bead bhn-u5t3d).

A :class:`StageClock` times the stages of one build. ``stage`` is a context manager: it writes a ``start`` line to the
job's log as the stage begins, and an ``end`` line with its seconds as it ends, however it ends, and keeps a
:class:`StageTime` for the payload's ``stages``. ``add`` keeps a stage timed elsewhere, such as a part's own seconds,
which the kernel provider reports, and writes only its ``end`` line, which carries its seconds: its start was never
seen here. ``reused`` keeps a ``sweep``, ``interference`` or ``fea`` row whose output the result cache gave: its
seconds are 0, and it names the build that ran it (``reused_from``). The build's top-level stages also set the job's progress: the fraction of them
done and the one running.

The log holds at most ``max_bytes``, the job's ``jobs.log_max_bytes``: a line that doesn't fit is not written, and the
payload keeps every stage. The clock writes to a descriptor of the log the job service opened, which it owns and
closes (``close``), never to the log's path again: a path replaced meanwhile, by a link or another file, is never
written. A log that can't be written is left unwritten: timing never fails a build. Offsets and
seconds are read on the monotonic clock, from the clock's start; each line also carries its wall time, in UTC with
milliseconds."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Any

__all__ = ["BUILD_STAGES", "MAX_STAGES", "StageClock", "StageTime", "Timed", "build_fraction"]

BUILD_STAGES = (
    "parts",
    "process",
    "plates",
    "assemble",
    "checks",
    "fea",
    "export",
    "drawings",
    "finish",
    "attach",
)
"""The build's top-level stages, in the order it runs them: the fraction of them done is the job's progress, and the
one running its message, ``attach`` the last (``model.build`` runs it after the build)."""
MAX_STAGES = 10000
"""The most stages a payload lists, the contract's bound: a build past it keeps its first ones."""
_DETAIL_MAX = 200
"""The most characters of a stage's detail, the contract's bound."""

Progress = Callable[[float | None, str | None], None]


def build_fraction(done: int) -> float:
    """The job's progress once ``done`` of the build's top-level stages ended: the fraction of them, to 3 places.
    ``benchhand jobs watch`` reads it from the log's stage lines the same way."""
    return round(done / len(BUILD_STAGES), 3)


@dataclass(frozen=True)
class StageTime:
    """One stage: its name, what it ran on (a provider, a part), when it started after the build did and how long
    it took, in seconds."""

    stage: str
    detail: str | None
    offset_s: float
    seconds: float
    reused_from: Mapping[str, str] | None = None
    """The version, commit and job that ran a reused row's output (``CheckResultReusedFrom``), or None for a row this
    build ran."""

    def to_wire(self) -> dict[str, Any]:
        """The payload's ``BuildStage``."""
        wire: dict[str, Any] = {
            "stage": self.stage,
            "offset_s": round(self.offset_s, 3),
            "seconds": round(self.seconds, 3),
        }
        if self.detail is not None:
            wire["detail"] = self.detail[:_DETAIL_MAX]
        if self.reused_from is not None:
            wire["source"] = "reused"
            wire["reused_from"] = dict(self.reused_from)
        return wire


class Timed:
    """A stage the clock times, which its block marks ``skip()`` when it had nothing to do."""

    def __init__(self) -> None:
        self.skipped = False

    def skip(self) -> None:
        """Leave the stage out of the times kept: it did none of its work."""
        self.skipped = True


class StageClock:
    """The stage times of one build, written to the open log descriptor ``log``, which the clock owns and ``close``
    closes (at most ``max_bytes`` in all), and reported as progress to ``progress``; with neither, the times are
    only kept."""

    def __init__(
        self,
        log: int | None = None,
        *,
        max_bytes: int = 0,
        progress: Progress | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._log = log
        self._left = max_bytes if log is not None else 0
        self._progress = progress
        self._clock = clock
        self._started = clock()
        self._lock = threading.Lock()
        self._times: list[StageTime] = []
        self._done: set[str] = set()

    @contextmanager
    def stage(self, name: str, detail: str | None = None) -> Iterator[Timed]:
        """Time the stage ``name`` on ``detail`` while the block runs. A block that did none of the stage's work says
        so with ``skip()``: the stage is then left out of ``times``, so the payload never lists as run a stage that
        wasn't, and its log line says ``skipped``. It counts as done for the progress either way."""
        begun = self._clock()
        self._write(name, detail, "start")
        if name in BUILD_STAGES:
            self._report(f"{name} running")
        timed = Timed()
        try:
            yield timed
        finally:
            seconds = self._clock() - begun
            if timed.skipped:
                self._write(name, detail, "skipped")
            else:
                self.add(name, detail, begun - self._started, seconds)
            if name in BUILD_STAGES:
                with self._lock:
                    self._done.add(name)

    def add(self, name: str, detail: str | None, offset_s: float, seconds: float) -> None:
        """Keep a stage timed elsewhere, and write its ``end`` line."""
        kept = StageTime(name, detail, max(offset_s, 0.0), max(seconds, 0.0))
        with self._lock:
            if len(self._times) < MAX_STAGES:
                self._times.append(kept)
        self._write(name, detail, f"end {kept.seconds:.3f} s")

    def reused(self, name: str, detail: str | None, reused_from: Mapping[str, str]) -> None:
        """Keep a row of ``name`` whose output the result cache gave, with 0 seconds, and write its line."""
        kept = StageTime(name, detail, max(self.since_start(), 0.0), 0.0, dict(reused_from))
        with self._lock:
            if len(self._times) < MAX_STAGES:
                self._times.append(kept)
        self._write(name, detail, f"reused from {reused_from.get('version')}")

    def since_start(self) -> float:
        """The seconds since the build started, on the clock's own reading."""
        return self._clock() - self._started

    def times(self) -> tuple[StageTime, ...]:
        """Every stage kept so far, in the order each ended."""
        with self._lock:
            return tuple(self._times)

    def close(self) -> None:
        """Close the log's descriptor: nothing is written to it after. Safe to call again."""
        with self._lock:
            log, self._log = self._log, None
        if log is not None:
            with suppress(OSError):
                os.close(log)

    def _report(self, message: str) -> None:
        if self._progress is None:
            return
        with self._lock:
            fraction = build_fraction(len(self._done))
        self._progress(fraction, message)

    def _write(self, name: str, detail: str | None, what: str) -> None:
        if self._log is None:
            return
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        on = "" if detail is None else f" {detail[:_DETAIL_MAX]}"
        line = f"{stamp} stage {name}{on} {what}\n".encode()
        with self._lock:
            if self._log is None:
                return
            if len(line) > self._left:
                self._left = 0
                return
            self._left -= len(line)
            with suppress(OSError):  # timing never fails the build
                os.write(self._log, line)
