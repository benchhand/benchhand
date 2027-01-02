# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a build job's time goes: each stage's start and end, in the job's log and its payload (bead bhn-u5t3d).

A :class:`StageClock` times the stages of one build. ``stage`` is a context manager: it writes a ``start`` line to the
job's log as the stage begins, and an ``end`` line with its seconds as it ends, however it ends, and keeps a
:class:`StageTime` for the payload's ``stages``. ``add`` keeps a stage timed elsewhere, such as a part's own seconds,
which the kernel provider reports, and writes only its ``end`` line, which carries its seconds: its start was never
seen here. ``reused`` keeps a ``sweep``, ``interference`` or ``fea`` row whose output the result cache gave: its
seconds are 0, and it names the build that ran it (``reused_from``). Each stage kept is also recorded as a metric, by
its name and the provider it ran on (:func:`~benchhand_core.telemetry.stage_seconds`, ADR-0035), never by its detail,
which may name a part; a reused row is not, as it ran nothing. The build's top-level stages also set the job's progress: the fraction of them
done and the one running.

As each top-level stage ends, the clock also takes the findings the build holds that no earlier stage ended with, from
the source the build gave ``watch`` (bead bhn-8uino): it writes a ``finding`` line for each to the log, gives the
whole :class:`~benchhand_core.jobs.provisional.Provisional`, with the progress it reports, to ``found``, and says it in
the progress message. An error alone says only that errors were found so far; the clock says the build will fail, with
the stages still to run, only once ``watch``'s ``failed`` says the build recorded a condition that fails it. They are
provisional: the job's final result alone credits anything.

The log holds at most ``max_bytes``, the job's ``jobs.log_max_bytes``: a line that doesn't fit is not written, and the
payload keeps every stage. The clock writes to a descriptor of the log the job service opened, which it owns and
closes (``close``), never to the log's path again: a path replaced meanwhile, by a link or another file, is never
written. A log that can't be written is left unwritten: timing never fails a build. Offsets and
seconds are read on the monotonic clock, from the clock's start; each line also carries its wall time, in UTC with
milliseconds."""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from benchhand_contracts import Finding

from benchhand_core import telemetry
from benchhand_core.jobs.provisional import Provisional, StageFinding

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
INNER_STAGES = ("kernel", "part", "provider_start", "request_wait", "request", "interference")
"""The stages timed inside a top-level one: a kernel's session, one part, a provider's start, one request's wait for a slot, one request and the interference request."""
telemetry.bound(telemetry.STAGE, (*BUILD_STAGES, *INNER_STAGES))
MAX_STAGES = 10000
"""The most stages a payload lists, the contract's bound: a build past it keeps its first ones."""
_DETAIL_MAX = 200
"""The most characters of a stage's detail, the contract's bound."""
_MESSAGE_MAX = 500
"""The most characters of a progress message, the job contract's ``JobText``."""
_FINDING_MAX = 300
"""The most characters of a finding's message in a ``finding`` line of the log."""

Progress = Callable[[float | None, str | None], None]
Found = Callable[[Provisional], None]
Findings = Callable[[], Iterable[Finding]]
Failed = Callable[[], bool]

log = logging.getLogger(__name__)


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
        found: Found | None = None,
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
        self._found = found
        self._source: Findings | None = None
        self._seen: set[str] = set()
        self._findings: list[StageFinding] = []
        self._ended: list[str] = []
        self._running: str | None = None
        self._failed: Failed | None = None
        self._fails = False

    def watch(self, source: Findings, failed: Failed | None = None) -> None:
        """Take the build's findings from ``source`` as each top-level stage ends: every finding it gives that no
        earlier stage ended with is that stage's. ``failed`` says whether the build recorded a condition that fails
        it; once it says so, the build will fail."""
        self._source = source
        self._failed = failed

    @contextmanager
    def stage(self, name: str, detail: str | None = None, *, provider: str | None = None) -> Iterator[Timed]:
        """Time the stage ``name`` on ``detail`` while the block runs. A block that did none of the stage's work says
        so with ``skip()``: the stage is then left out of ``times``, so the payload never lists as run a stage that
        wasn't, and its log line says ``skipped``. It counts as done for the progress either way. ``provider`` names
        the provider the stage ran on, for its metric."""
        begun = self._clock()
        self._write(name, detail, "start")
        top = name in BUILD_STAGES
        if top:
            with self._lock:
                self._running = name
            self._report(f"{name} running")
        timed = Timed()
        try:
            yield timed
        finally:
            seconds = self._clock() - begun
            if timed.skipped:
                self._write(name, detail, "skipped")
            else:
                self.add(name, detail, begun - self._started, seconds, provider=provider)
            if top:
                self._stage_ended(name)

    def add(
        self, name: str, detail: str | None, offset_s: float, seconds: float, *, provider: str | None = None
    ) -> None:
        """Keep a stage timed elsewhere, run on ``provider`` when it names one, write its ``end`` line and record
        its metric."""
        kept = StageTime(name, detail, max(offset_s, 0.0), max(seconds, 0.0))
        with self._lock:
            if len(self._times) < MAX_STAGES:
                self._times.append(kept)
        self._write(name, detail, f"end {kept.seconds:.3f} s")
        telemetry.stage_seconds(name, kept.seconds, provider)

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

    def _stage_ended(self, name: str) -> None:
        """Mark the top-level stage ``name`` done, and send the findings it ended with: to the log, to ``found`` and,
        when it found any, in the progress message. Taking them never fails the build."""
        with self._lock:
            self._done.add(name)
            self._ended.append(name)
            self._running = None
            failing = self._fails
        try:
            new = self._take(name)
            fails = self._failed is not None and self._failed()
        except Exception:  # noqa: BLE001 - the build's own end reports what went wrong; this never fails it
            log.warning("the findings of the build stage %s could not be taken", name, exc_info=True)
            new, fails = [], False
        for each in new:
            self._line(_finding_line(each))
        if fails and not failing:
            with self._lock:
                self._fails = True
            self._line(f"build will fail: {_left_text(self.provisional().left)} (provisional)")
        if self.provisional().findings:
            # at once, not only as the next stage begins: the build may do more before it (bead bhn-8uino)
            self._report(f"{name} done")

    def _take(self, stage: str) -> list[StageFinding]:
        """The findings of ``source`` that no earlier stage ended with, each now ``stage``'s."""
        if self._source is None:
            return []
        new: list[StageFinding] = []
        for finding in self._source():
            key = json.dumps(finding.to_wire(), sort_keys=True)
            if key in self._seen:
                continue
            self._seen.add(key)
            new.append(StageFinding(stage, finding))
        with self._lock:
            self._findings.extend(new)
        return new

    def provisional(self) -> Provisional:
        """What the ended stages found so far, with the stages ended and those still to run."""
        with self._lock:
            left = tuple(each for each in BUILD_STAGES if each not in self._done and each != self._running)
            return Provisional(tuple(self._ended), left, tuple(self._findings), fails=self._fails)

    def _report(self, message: str) -> None:
        """Report ``message`` as the progress, with what the ended stages found so far, and give ``found`` those
        findings with that same progress, one snapshot of both."""
        with self._lock:
            fraction = build_fraction(len(self._done))
        provisional = self.provisional()
        summary = _summary(provisional)
        text = (message if summary is None else f"{message}; {summary}")[:_MESSAGE_MAX]
        if self._found is not None and provisional.findings:
            self._found(replace(provisional, fraction=fraction, message=text))
        if self._progress is not None:
            self._progress(fraction, text)

    def _line(self, text: str) -> None:
        """Write one line of ``text`` to the log, stamped."""
        if self._log is None:
            return
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        line = f"{stamp} {text}\n".encode()
        with self._lock:
            if self._log is None:
                return
            if len(line) > self._left:
                self._left = 0
                return
            self._left -= len(line)
            with suppress(OSError):  # timing never fails the build
                os.write(self._log, line)

    def _write(self, name: str, detail: str | None, what: str) -> None:
        on = "" if detail is None else f" {detail[:_DETAIL_MAX]}"
        self._line(f"stage {name}{on} {what}")


_BREAKS = frozenset({"\u2028", "\u2029"})
"""The Unicode line and paragraph separators, which break a displayed line as a control character does."""


def _one_line(text: str) -> str:
    """``text`` on one line: each control character and each line or paragraph separator a space."""
    return "".join(
        " " if ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F or char in _BREAKS else char for char in text
    )


def _finding_line(each: StageFinding) -> str:
    """The log's line of one finding: its stage, severity, code and subject, and its message."""
    finding = each.finding
    subject = "" if finding.subject is None else f" {_one_line(finding.subject)[:_DETAIL_MAX]}"
    message = _one_line(finding.message)[:_FINDING_MAX]
    return f"finding {each.stage} {finding.severity.value} {finding.code}{subject}: {message} (provisional)"


def _left_text(left: tuple[str, ...]) -> str:
    return f"still to run: {', '.join(left)}" if left else "no stage left to run"


def _summary(found: Provisional) -> str | None:
    """The progress message's account of ``found``: how many findings of each severity, provisional; with an error
    among them, that errors were found so far, or, once the build recorded a condition that fails it, that it will
    fail and the stages still to run. None with no finding."""
    if not found.findings:
        return None
    counts: dict[str, int] = {}
    for each in found.findings:
        counts[each.finding.severity.value] = counts.get(each.finding.severity.value, 0) + 1
    told = ", ".join(
        f"{counts[severity]} {severity}" for severity in ("error", "warning", "info") if severity in counts
    )
    text = f"so far {told} (provisional)"
    if found.fails:
        return f"{text}: the build will fail, {_left_text(found.left)}"
    if found.errors:
        return f"{text}: errors found so far"
    return text
