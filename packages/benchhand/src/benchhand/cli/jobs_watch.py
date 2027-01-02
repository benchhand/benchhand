# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand jobs watch JOB_ID [--project DIR]``: follow one job of the project until it ends (bead bhn-ttpum).

An agent runs it in the background, ``benchhand jobs watch <id> &``, instead of sleeping or setting a timer between
``jobs.status`` calls. The shell's ``&`` answers only that the watch started: the job's end is the ``job.ended``
line, or the exit of the background watch once the agent waits for it. It prints one JSON line of ``jobs/watch`` on
stdout for each thing it sees, flushed as it is seen, and exits when the job ends:

- ``job.status`` for the job's first status and each change;
- ``job.stage`` for each stage line the build writes to the job's log, started and ended, and ``job.progress`` as a
  top-level build stage starts, the fraction the build's own stage clock reports (``stage_times.build_fraction``);
- ``job.finding`` for each finding of the job's final result, or of the answer that ends the watch;
- ``job.ended``, the last line, once: the job's last status, the credited verdict, the next actions, and the exit
  code.

The exit code is the credited verdict of a job that succeeded:

| Outcome       | When                                                                                   | Exit |
| ------------- | -------------------------------------------------------------------------------------- | ---- |
| ``pass``      | the credited verdict is ``pass``                                                       | 0    |
| ``fail``      | it is ``fail``                                                                         | 1    |
| ``unknown``   | it is ``unknown`` or ``not_assessed``, or there is none: nothing assessed is no pass   | 3    |
| ``cancelled`` | the job was cancelled                                                                  | 4    |
| ``error``     | the job failed or was interrupted, its result can't be credited, or the watch couldn't | 5    |
|               | follow it: an unknown job, no project, no journal, a wait past its bound, a stop       |      |

2 is what it always is: a usage error (Click), such as a ``JOB_ID`` that isn't a job id, or an edge failure before
the command runs.

A build's credited verdict is the one its evidence gives: the check results of its ``checks.json``, as ``jobs.result``
credits them (``build_evidence.credited_checks``), weakest first as a check's results aggregate
(``checks.matching.aggregate``): ``fail`` when any fails, else ``not_assessed`` when any is unknown or none assesses
anything. A ``warn`` reads ``unknown``, since it is no pass, as the shipped flow's build condition and a release read
it. A succeeded build whose kept result is ``ok`` is never a pass for that alone: the finaliser keeps ``ok`` without a
verdict. Any other job's credited verdict is its final result's, and a result with none is ``unknown``.

The job is followed through the project's jobs journal, ``.benchhand/jobs.sqlite``, which the server that runs it
writes, read-only (``jobs.lookup.JournalLookup``): the watch opens no job service, whose start would prune old jobs
and delete their logs and kept results, so watching an old job, or mistyping an id, changes nothing. A job whose owner
and process are gone reads ``interrupted``, judged in memory as a service judges it. A job that already ended is read
at once: its final result is printed and the command exits. The server's waiting ``jobs.status`` answers only its own
surface, so this process asks the journal between pauses that start at :data:`POLL_MIN_S` and double, while nothing
changes, up to :data:`POLL_MAX_S`. The wait is bounded as ``debug call``'s is (``debug.wait_limit``). An ask the
journal answers busy, of the job's status or of its final result, is asked again within that one bound, and a wait
that ends on one ends with its finding; any other
failed ask ends the watch with its own finding. The asks between pauses write no audit line; the one ``jobs.result``
call at the end goes through the chain, on the same read-only lookup (``JournalReadPort``), which checks a build's
evidence and audits it.

SIGINT and SIGTERM, while the watch follows the job, end it with ``job.ended`` ``error`` and exit 5, with
``jobs.status`` of the job as the next action: the job goes on where it runs, and the watch never cancels it. Both
handlers are the watch's own while it runs, so a background launch whose shell ignores SIGINT still ends this way.

A project with no journal holds no job, so the lookup answers ``jobs.unknown_job`` and makes none, and a journal
mid-reset answers busy, as every read of it does. The
job's log is read only from its place, ``<job id>.log`` under ``.benchhand/logs/jobs/``: each folder below the
project folder is opened from the one above it, and the log from the last, with no link followed, as a regular
file. A pause reads at most :data:`LOG_CHUNK_BYTES`, and a line is kept only up to :data:`LINE_MAX_BYTES`; a longer
one, whole or split over reads, and a line that isn't a stage line are skipped. A stage the build skipped prints no
``job.stage`` line, but counts as done for the progress, as the build's own clock counts it. Once the job ended, the rest of the
log is read up to the size it had then, and at most ``jobs.log_max_bytes``."""

from __future__ import annotations

import json
import os
import re
import signal
import stat
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope, Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus, Verdict
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_contracts.models.jobs.tools_schema import JobIdInput
from benchhand_contracts.models.jobs.watch_schema import JobWatchLine, JobWatchOutcome
from benchhand_contracts.models.process.check_result_schema import CheckResultStatus
from benchhand_core.checks.matching import aggregate
from benchhand_core.envelope import ResultParts, build
from benchhand_core.envelope.verdict import weakest
from benchhand_core.jobs import Answered, job_status
from benchhand_core.jobs.errors import NotFinalised
from benchhand_core.jobs.lookup import JournalLookup
from benchhand_core.jobs.operations import JOURNAL_BUSY, JobOutcome, Refused
from benchhand_core.jobs.paths import JOB_LOGS, JOBS_DATABASE
from benchhand_core.kernel.build_evidence import credited_checks
from benchhand_core.kernel.jobs import PARENT_KIND
from benchhand_core.kernel.stage_times import BUILD_STAGES, build_fraction
from benchhand_core.middleware import Surface
from benchhand_core.record.finding import error
from benchhand_core.storage.inside import open_folder_below
from pydantic import ValidationError

from benchhand.cli.debug import (
    ENDED,
    JOBS_RESULT,
    JOBS_STATUS,
    kept_envelope,
    wait_limit,
    wait_timed_out,
)
from benchhand.cli.edge import Edge, LimitOption, ProjectOption, project_refusal

POLL_MIN_S = 0.5
"""The first pause between two asks of the journal, and the pause after one that saw a change."""
POLL_MAX_S = 2.0
"""The longest pause between two asks: a job's end is seen at most this late."""
LOG_CHUNK_BYTES = 1 << 20
"""The most bytes of the job's log one pause reads."""
LINE_MAX_BYTES = 4096
"""The longest log line kept; a longer one is skipped whole."""
EXIT_CODES = {
    JobWatchOutcome.pass_: 0,
    JobWatchOutcome.fail: 1,
    JobWatchOutcome.unknown: 3,
    JobWatchOutcome.cancelled: 4,
    JobWatchOutcome.error: 5,
}
"""The exit code of each outcome, the table in this module's docstring."""
_OUTCOMES = {
    Verdict.pass_: JobWatchOutcome.pass_,
    Verdict.fail: JobWatchOutcome.fail,
    Verdict.unknown: JobWatchOutcome.unknown,
    Verdict.not_assessed: JobWatchOutcome.unknown,
}
"""The outcome of each credited verdict of a succeeded job; no verdict is ``unknown``."""
_CHECKS_VERDICTS = {
    "pass": Verdict.pass_,
    "fail": Verdict.fail,
    "warn": Verdict.unknown,
    "not_assessed": Verdict.not_assessed,
}
"""The verdict of each aggregate of a build's credited check results (``checks.matching.aggregate``)."""
_STOPS = (signal.SIGINT, signal.SIGTERM)
"""The signals that stop a watch with its ``job.ended``."""
_STAGE_LINE = re.compile(
    r"(?P<at>\S+) stage (?P<stage>[a-z][a-z0-9_]{0,63})(?: (?P<detail>.*?))?"
    r" (?:(?P<start>start)|(?P<skipped>skipped)|end (?P<seconds>[0-9]+(?:\.[0-9]+)?) s)"
)


def _job_id(value: str) -> str:
    """``value``, once it is a job id as ``jobs.status`` takes one (``JobIdInput``); else a usage error."""
    try:
        JobIdInput(job_id=value)
    except ValidationError:
        raise typer.BadParameter(
            f"{value!r} is not a job id: 1 to 64 letters, digits, '_' or '-', from a letter or a digit"
        ) from None
    return value


def jobs_watch(
    ctx: typer.Context,
    job_id: Annotated[
        str,
        typer.Argument(metavar="JOB_ID", help="The job id of a handle, such as a build's.", callback=_job_id),
    ],
    limit: LimitOption = None,
    project: ProjectOption = None,
) -> None:
    """Follow JOB_ID until it ends, one JSON line per status change, stage, progress and finding, job.ended last;
    the exit code is the verdict: 0 pass, 1 fail, 3 unknown, 4 cancelled, 5 error. Run it in the background,
    benchhand jobs watch JOB_ID &, and act on its job.ended line or its exit, not on the launch."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    edge.check_project_given(project)
    raise typer.Exit(Watch(edge, job_id).run())


def _emit(line: dict[str, Any]) -> None:
    """Print one ``jobs/watch`` line, checked against its contract, and flush it, so a reader sees it at once."""
    document = JobWatchLine.model_validate(line).model_dump(mode="json", by_alias=True, exclude_unset=True)
    sys.stdout.write(json.dumps(document, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _pause(seconds: float) -> None:
    time.sleep(seconds)


def _now() -> float:
    return time.monotonic()


class _Stopped(BaseException):
    """A stop signal arrived while the watch followed the job. A BaseException, as KeyboardInterrupt is, so no
    handler of ordinary errors on the way takes it."""


def _stop(_signum: int, _frame: FrameType | None) -> None:
    raise _Stopped


@contextmanager
def _stoppable() -> Iterator[None]:
    """The watch's own SIGINT and SIGTERM handlers while it runs, whatever the process inherited, then the ones it
    had. Off the main thread, where Python installs no handler, nothing changes."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {each: signal.signal(each, _stop) for each in _STOPS}
    try:
        yield
    finally:
        for each, handler in previous.items():
            signal.signal(each, signal.SIG_DFL if handler is None else handler)


@dataclass
class StageTail:
    """The stage lines of the log of ``job_id`` in the project folder ``root``, read from where the last read
    ended."""

    root: Path
    job_id: str
    offset: int = 0
    partial: bytes = b""
    skipping: bool = False
    done: set[str] = field(default_factory=set)

    def read(self) -> bool:
        """Print the stage and progress lines the log gained, at most :data:`LOG_CHUNK_BYTES` of it; True when it
        printed any."""
        return self._printed(self._chunk(LOG_CHUNK_BYTES)[0])

    def drain(self, budget: int) -> None:
        """Print the stage lines the log still holds, once the job ended: up to the size the log has now, and at
        most ``budget`` bytes past what was read."""
        data, size = self._chunk(min(LOG_CHUNK_BYTES, budget))
        stop = min(size, self.offset - len(data) + budget)
        while data:
            self._printed(data)
            if self.offset >= stop:
                return
            data = self._chunk(min(LOG_CHUNK_BYTES, stop - self.offset))[0]

    def _printed(self, data: bytes) -> bool:
        printed = False
        for raw in self._lines(data):
            printed = self._line(raw) or printed
        return printed

    def _chunk(self, most: int) -> tuple[bytes, int]:
        """At most ``most`` of the log's next bytes and the log's size; nothing when the log isn't a regular file at
        its place, or a folder above it is a link."""
        fd = self._open()
        if fd is None:
            return b"", 0
        try:
            size = os.fstat(fd).st_size
            data = os.pread(fd, most, self.offset)
        except OSError:
            return b"", 0
        finally:
            os.close(fd)
        self.offset += len(data)
        return data, size

    def _open(self) -> int | None:
        """The log opened for reading from its folder, each folder below the project folder opened from the one
        above it with no link followed; None when any of it is missing, a link or of another kind."""
        try:
            folder = open_folder_below(self.root, JOB_LOGS.split("/"))
        except OSError:
            return None
        if folder is None:
            return None
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        try:
            fd = os.open(f"{self.job_id}.log", flags, dir_fd=folder)
        except OSError:
            return None
        finally:
            os.close(folder)
        try:
            regular = stat.S_ISREG(os.fstat(fd).st_mode)
        except OSError:
            regular = False
        if not regular:
            os.close(fd)
            return None
        return fd

    def _lines(self, data: bytes) -> list[bytes]:
        """The whole lines ``data`` ends, with the partial line before it; a line past the bound is skipped."""
        lines: list[bytes] = []
        *whole, rest = (self.partial + data).split(b"\n")
        for line in whole:
            if not self.skipping and len(line) <= LINE_MAX_BYTES:
                lines.append(line)
            self.skipping = False
        if len(rest) > LINE_MAX_BYTES:
            rest, self.skipping = b"", True
        self.partial = b"" if self.skipping else rest
        return lines

    def _line(self, raw: bytes) -> bool:
        found = _STAGE_LINE.fullmatch(raw.decode("utf-8", errors="replace"))
        if found is None:
            return False
        stage = found["stage"]
        if found["skipped"] is not None:
            if stage in BUILD_STAGES:
                self.done.add(stage)  # done for the progress, as the build's own clock counts it (bhn-tgeyr)
            return False
        started = found["start"] is not None
        line = {
            "type": "job.stage",
            "job_id": self.job_id,
            "stage": stage,
            "detail": found["detail"],
            "state": "started" if started else "ended",
            "seconds": None if started else float(found["seconds"]),
            "at": found["at"],
        }
        try:
            _emit(line)
        except ValidationError:
            return False
        if stage in BUILD_STAGES:
            self._progress(stage, started=started)
        return True

    def _progress(self, stage: str, *, started: bool) -> None:
        if not started:
            self.done.add(stage)
            return
        progress = {"fraction": build_fraction(len(self.done)), "message": f"{stage} running"}
        _emit({"type": "job.progress", "job_id": self.job_id, "progress": progress})


def _stopped(job_id: str) -> Envelope:
    """The end of a watch that was stopped (SIGINT or SIGTERM): ``jobs.not_finalised``, since the job goes on where
    it runs, with ``jobs.status`` of it as the next action."""
    message = (
        f"the watch of job {job_id} was stopped, so its end is unknown: the job goes on where it runs; follow it "
        f"again with benchhand jobs watch {job_id}, or read it with jobs.status"
    )
    finding = error(NotFinalised.code, JOBS_DATABASE, message, subject=JOBS_STATUS)
    action = EnvelopeNextAction(
        tool=JOBS_STATUS, arguments={"job_id": job_id}, reason=message, needs_user=False
    )
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=[finding], reason=message, next_actions=[action])
    )


def _not_answered(outcome: JobOutcome) -> Envelope:
    """The answer of an ask that gave no handle, as ``jobs.status`` answers it: its finding, ``refused`` with the
    calls that go on when it names any, else ``error``."""
    finding = outcome.finding  # type: ignore[union-attr] - Answered is taken before
    if isinstance(outcome, Refused) and outcome.status is EnvelopeStatus.refused and outcome.next_actions:
        parts = ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason=finding.message,
            next_actions=list(outcome.next_actions),
        )
        return build(parts)
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _busy(envelope: Envelope) -> bool:
    """True for an ask the journal answered busy, which the watch asks again."""
    return any(finding.code == JOURNAL_BUSY for finding in envelope.findings)


def _check_status(row: Mapping[str, Any]) -> CheckResultStatus:
    """A credited check row's status; one that isn't a status is unknown, never a pass."""
    try:
        return CheckResultStatus(row.get("status"))
    except ValueError:
        return CheckResultStatus.unknown


def credited_build_verdict(
    root: Path | None, job_id: str, kept: Mapping[str, Any] | None
) -> Verdict | Finding:
    """The verdict of the build ``job_id``'s credited check results, its kept result ``kept`` in the project folder
    ``root`` (the module's rules); else why its evidence doesn't hold."""
    rows = credited_checks(root, job_id, kept)
    if isinstance(rows, Finding):
        return rows
    return _CHECKS_VERDICTS[aggregate(_check_status(row) for row in rows)]


@dataclass(frozen=True)
class _Ending:
    """What ends a watch: the answer whose findings it prints, and the credited verdict of a succeeded job."""

    envelope: Envelope
    verdict: Verdict | None = None


class Watch:
    """The watch of one job of ``edge``'s project, through a read-only lookup of its journal."""

    def __init__(self, edge: Edge, job_id: str) -> None:
        self._edge = edge
        self._job_id = job_id
        self._status: JobStatus | None = None
        self._over = False

    def run(self) -> int:
        """Follow the job to its end and print ``job.ended``; the exit code."""
        root = self._edge.project_root
        if root is None:
            where = "the folder given" if self._edge.project_given is not None else "the working directory"
            message = f"{where} is not a project: it has no {self._edge.project_marker}"
            return self._end(_Ending(project_refusal(message, JOBS_STATUS)))
        try:
            with _stoppable():
                ending = self._follow(StageTail(root, self._job_id), JournalLookup(root))
        except (_Stopped, KeyboardInterrupt):
            ending = _Ending(_stopped(self._job_id))
        return self._end(ending)

    def _follow(self, tail: StageTail, lookup: JournalLookup) -> _Ending:
        limit = wait_limit(self._edge)
        due = _now() + limit
        pause = POLL_MIN_S
        while True:
            step = self._step(tail, lookup)
            if isinstance(step, _Ending):
                return step
            if _now() >= due:
                return _Ending(step if isinstance(step, Envelope) else wait_timed_out(self._job_id, limit))
            pause = POLL_MIN_S if step is True else min(pause * 2, POLL_MAX_S)
            _pause(pause)

    def _step(self, tail: StageTail, lookup: JournalLookup) -> _Ending | Envelope | bool:
        """One ask: the end of the watch, the busy answer to ask again, or whether anything new was printed. Once
        the job ended, each ask is of its final result, until one isn't busy (bead bhn-ot6pc)."""
        if not self._over:
            asked = self._ask(tail, lookup)
            if not self._over:
                return asked
        ending = self._ended()
        return ending.envelope if _busy(ending.envelope) else ending

    def _ask(self, tail: StageTail, lookup: JournalLookup) -> _Ending | Envelope | bool:
        """The job's status and the log's new stage lines; once the job ended, the rest of its log."""
        asked = self._handle(lookup)
        if isinstance(asked, Envelope):
            return asked if _busy(asked) else _Ending(asked)
        changed = self._seen(asked)
        changed = tail.read() or changed
        if asked.status in ENDED:
            tail.drain(self._log_budget())
            self._over = True
        return changed

    def _handle(self, lookup: JournalLookup) -> JobHandle | Envelope:
        """The job's handle from the journal, or the answer that gives none, as this ask got it."""
        outcome = job_status(lookup, self._job_id)
        return outcome.handle if isinstance(outcome, Answered) else _not_answered(outcome)

    def _log_budget(self) -> int:
        return self._edge.limits.values["jobs.log_max_bytes"].value

    def _seen(self, handle: JobHandle) -> bool:
        if handle.status is self._status:
            return False
        self._status = handle.status
        _emit({"type": "job.status", "job_id": self._job_id, "status": handle.status.value})
        return True

    def _call(self, tool: str) -> Envelope:
        return self._edge.call(tool, json.dumps({"job_id": self._job_id}).encode(), surface=Surface.cli)

    def _ended(self) -> _Ending:
        """The final result of the ended job, with its credited verdict once it succeeded."""
        result = self._call(JOBS_RESULT)
        if result.status is not EnvelopeStatus.ok:
            return _Ending(result)
        kept = kept_envelope(result)
        if kept.status is not EnvelopeStatus.ok or self._status is not JobStatus.succeeded:
            return _Ending(kept)
        payload = result.payload if isinstance(result.payload, dict) else {}
        job = payload.get("job")
        if not isinstance(job, dict) or job.get("kind") != PARENT_KIND:
            return _Ending(kept, kept.verdict)
        found = credited_build_verdict(self._edge.project_root, self._job_id, payload.get("result"))
        if isinstance(found, Finding):
            return _Ending(build(ResultParts(status=EnvelopeStatus.error, findings=[found])))
        return _Ending(kept, found if kept.verdict is None else weakest([found, kept.verdict]))

    def _end(self, ending: _Ending) -> int:
        """Print the findings of the answer that ends the watch, and ``job.ended``; its exit code."""
        envelope = ending.envelope
        for finding in envelope.findings:
            found = finding.model_dump(mode="json", by_alias=True, exclude_none=True)
            with suppress(ValidationError):
                _emit({"type": "job.finding", "job_id": self._job_id, "finding": found})
        outcome = self._outcome(ending)
        actions = [
            action.model_dump(mode="json", by_alias=True, exclude_none=True)
            for action in envelope.next_actions
        ]
        _emit(
            {
                "type": "job.ended",
                "job_id": self._job_id,
                "status": None if self._status is None else self._status.value,
                "outcome": outcome.value,
                "exit_code": EXIT_CODES[outcome],
                "verdict": None if ending.verdict is None else ending.verdict.value,
                "next_actions": actions,
            }
        )
        return EXIT_CODES[outcome]

    def _outcome(self, ending: _Ending) -> JobWatchOutcome:
        if self._status is JobStatus.cancelled:
            return JobWatchOutcome.cancelled
        if ending.envelope.status is EnvelopeStatus.ok and self._status is JobStatus.succeeded:
            return _OUTCOMES.get(ending.verdict, JobWatchOutcome.unknown)  # type: ignore[arg-type] - None is unknown
        return JobWatchOutcome.error
