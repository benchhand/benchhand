# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand jobs watch JOB_ID [--project DIR]``: follow one job of the project until it ends (bead bhn-ttpum).

An agent runs it in the background, ``benchhand jobs watch <id> &``, instead of sleeping or setting a timer between
``jobs.status`` calls. It prints one JSON line of ``jobs/watch`` on stdout for each thing it sees, flushed as it is
seen, and exits when the job ends:

- ``job.status`` for the job's first status and each change;
- ``job.stage`` for each stage line the build writes to the job's log, started and ended, and ``job.progress`` as a
  top-level build stage starts, the fraction the build's own stage clock reports (``stage_times.build_fraction``);
- ``job.finding`` for each finding of the job's final result, or of the answer that ends the watch;
- ``job.ended``, the last line, once: the job's last status, the verdict, the next actions, and the exit code.

The exit code is the verdict:

| Outcome     | When                                                                                 | Exit |
| ----------- | ------------------------------------------------------------------------------------ | ---- |
| ``pass``      | the final result is ``ok`` with verdict ``pass`` or none                           | 0    |
| ``fail``      | its verdict is ``fail``                                                             | 1    |
| ``unknown``   | its verdict is ``unknown`` or ``not_assessed``                                     | 3    |
| ``cancelled`` | the job was cancelled                                                               | 4    |
| ``error``     | the job failed or was interrupted, its result can't be credited, or the watch couldn't follow  | 5    |
|             | it: an unknown job, no project, no journal, a wait past its bound, Ctrl-C                  |      |

2 is what it always is: a usage error (Click), or an edge failure before the command runs.

The job is followed through the project's jobs journal, ``.benchhand/jobs.sqlite``, which the server that runs it
writes, on a job service of this process opened as ``debug call`` opens one. So a job that already ended is read at
once: its final result is printed and the command exits. The server's waiting ``jobs.status`` answers only its own
surface, so this process asks the journal between pauses that start at :data:`POLL_MIN_S` and double, while nothing
changes, up to :data:`POLL_MAX_S`. The wait is bounded as ``debug call``'s is (``debug.wait_limit``). The asks
between pauses write no audit line; the one ``jobs.result`` call at the end goes through the chain, which checks a
build's evidence and audits it.

A project with no journal holds no job, so the watch ends at once with ``jobs.unknown_job`` and makes none. The
job's log is read only from its place under ``.benchhand/logs/jobs/``, opened without following a link, as a
regular file, at most :data:`LOG_CHUNK_BYTES` a pause and a line at most :data:`LINE_MAX_BYTES`; a line that isn't a
stage line is skipped."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus, Verdict
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_contracts.models.jobs.watch_schema import JobWatchLine, JobWatchOutcome
from benchhand_core.envelope import ResultParts, build
from benchhand_core.jobs import Answered, job_status
from benchhand_core.jobs.errors import NotFinalised
from benchhand_core.jobs.operations import UNKNOWN_JOB
from benchhand_core.jobs.paths import JOBS_DATABASE, job_logs
from benchhand_core.kernel.stage_times import BUILD_STAGES, build_fraction
from benchhand_core.middleware import JobServiceShuttingDown, JobServiceUnavailable, Surface
from benchhand_core.record.finding import error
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
_VERDICTS = {
    None: JobWatchOutcome.pass_,
    Verdict.pass_: JobWatchOutcome.pass_,
    Verdict.fail: JobWatchOutcome.fail,
    Verdict.unknown: JobWatchOutcome.unknown,
    Verdict.not_assessed: JobWatchOutcome.unknown,
}
_STAGE_LINE = re.compile(
    r"(?P<at>\S+) stage (?P<stage>[a-z][a-z0-9_]{0,63})(?: (?P<detail>.*?))?"
    r" (?:(?P<start>start)|end (?P<seconds>[0-9]+(?:\.[0-9]+)?) s)"
)

jobs = typer.Typer(no_args_is_help=True, help="Follow the project's jobs.")


@jobs.callback()
def jobs_callback() -> None:
    """Follow the project's jobs."""


@jobs.command("watch")
def jobs_watch(
    ctx: typer.Context,
    job_id: Annotated[
        str, typer.Argument(metavar="JOB_ID", help="The job id of a handle, such as a build's.")
    ],
    limit: LimitOption = None,
    project: ProjectOption = None,
) -> None:
    """Follow JOB_ID until it ends, one JSON line per status change, stage, progress and finding; the exit code is
    the verdict: 0 pass, 1 fail, 3 unknown, 4 cancelled, 5 error. Run it in the background: benchhand jobs watch
    JOB_ID &."""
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


@dataclass
class StageTail:
    """The stage lines of a job's log in ``logs``, read from where the last read ended."""

    logs: Path
    job_id: str
    offset: int = 0
    partial: bytes = b""
    skipping: bool = False
    done: set[str] = field(default_factory=set)

    def read(self, log_path: str) -> bool:
        """Print the stage and progress lines the log gained, at most :data:`LOG_CHUNK_BYTES` of it; True when it
        printed any."""
        return self._printed(self._chunk(Path(log_path)))

    def drain(self, log_path: str) -> None:
        """Print every stage line the log still holds, once the job ended: its log grows no more, and its size is
        bounded by ``jobs.log_max_bytes``."""
        while True:
            data = self._chunk(Path(log_path))
            self._printed(data)
            if len(data) < LOG_CHUNK_BYTES:
                return

    def _printed(self, data: bytes) -> bool:
        printed = False
        for raw in self._lines(data):
            printed = self._line(raw) or printed
        return printed

    def _chunk(self, path: Path) -> bytes:
        """The log's next bytes, nothing when the log isn't a regular file in its folder."""
        if os.path.realpath(path.parent) != os.path.realpath(self.logs):
            return b""
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
        except OSError:
            return b""
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return b""
            data = os.pread(fd, LOG_CHUNK_BYTES, self.offset)
        except OSError:
            return b""
        finally:
            os.close(fd)
        self.offset += len(data)
        return data

    def _lines(self, data: bytes) -> list[bytes]:
        """The whole lines ``data`` ends, with the partial line before it; a line past the bound is skipped."""
        lines: list[bytes] = []
        *whole, rest = (self.partial + data).split(b"\n")
        for line in whole:
            if not self.skipping:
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


def _no_journal(job_id: str) -> Envelope:
    """The end of a watch in a project with no jobs journal: no job was ever journaled there, so ``job_id`` is
    unknown. The watch doesn't open a journal to say so, which would make one."""
    message = f"no job {job_id!r}: the project has no jobs journal, {JOBS_DATABASE}, so no job ran in it"
    finding = error(UNKNOWN_JOB, JOBS_DATABASE, message, subject=JOBS_STATUS)
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _interrupted(job_id: str) -> Envelope:
    """The end of a watch that was interrupted (Ctrl-C): ``jobs.not_finalised``, since the job goes on where it runs,
    with ``jobs.status`` of it as the next action."""
    message = (
        f"the watch of job {job_id} was interrupted, so its end is unknown: the job goes on where it runs; follow it "
        f"again with benchhand jobs watch {job_id}, or read it with jobs.status"
    )
    finding = error(NotFinalised.code, JOBS_DATABASE, message, subject=JOBS_STATUS)
    action = EnvelopeNextAction(
        tool=JOBS_STATUS, arguments={"job_id": job_id}, reason=message, needs_user=False
    )
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=[finding], reason=message, next_actions=[action])
    )


class Watch:
    """The watch of one job on ``edge``'s job service."""

    def __init__(self, edge: Edge, job_id: str) -> None:
        self._edge = edge
        self._job_id = job_id
        self._status: JobStatus | None = None

    def run(self) -> int:
        """Follow the job to its end and print ``job.ended``; the exit code."""
        root = self._edge.project_root
        if root is None:
            where = "the folder given" if self._edge.project_given is not None else "the working directory"
            message = f"{where} is not a project: it has no {self._edge.project_marker}"
            return self._end(project_refusal(message, JOBS_STATUS))
        if not (root / JOBS_DATABASE).is_file():
            return self._end(_no_journal(self._job_id))
        try:
            return self._follow(StageTail(job_logs(root), self._job_id))
        except KeyboardInterrupt:
            return self._end(_interrupted(self._job_id))

    def _follow(self, tail: StageTail) -> int:
        due = _now() + wait_limit(self._edge)
        pause = POLL_MIN_S
        while True:
            handle = self._handle()
            if handle is None:
                return self._end(self._call(JOBS_STATUS))
            changed = self._seen(handle)
            changed = tail.read(handle.log_path) or changed
            if handle.status in ENDED:
                tail.drain(handle.log_path)
                return self._ended()
            if _now() >= due:
                return self._end(wait_timed_out(self._job_id, wait_limit(self._edge)))
            pause = POLL_MIN_S if changed else min(pause * 2, POLL_MAX_S)
            _pause(pause)

    def _handle(self) -> JobHandle | None:
        """The job's handle from the journal, None when the service gives no handle: ``jobs.status`` then says why."""
        runtime = self._edge.runtime
        if runtime is None:
            return None
        try:
            answer = runtime.jobs.run(lambda service: job_status(service, self._job_id))
        except (JobServiceUnavailable, JobServiceShuttingDown):
            return None
        return answer.handle if isinstance(answer, Answered) else None

    def _seen(self, handle: JobHandle) -> bool:
        if handle.status is self._status:
            return False
        self._status = handle.status
        _emit({"type": "job.status", "job_id": self._job_id, "status": handle.status.value})
        return True

    def _call(self, tool: str) -> Envelope:
        return self._edge.call(tool, json.dumps({"job_id": self._job_id}).encode(), surface=Surface.cli)

    def _ended(self) -> int:
        result = self._call(JOBS_RESULT)
        return self._end(kept_envelope(result) if result.status is EnvelopeStatus.ok else result)

    def _end(self, envelope: Envelope) -> int:
        """Print the findings of ``envelope``, the answer that ends the watch, and ``job.ended``; its exit code."""
        for finding in envelope.findings:
            found = finding.model_dump(mode="json", by_alias=True, exclude_none=True)
            with suppress(ValidationError):
                _emit({"type": "job.finding", "job_id": self._job_id, "finding": found})
        outcome = self._outcome(envelope)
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
                "verdict": None if envelope.verdict is None else envelope.verdict.value,
                "next_actions": actions,
            }
        )
        return EXIT_CODES[outcome]

    def _outcome(self, envelope: Envelope) -> JobWatchOutcome:
        if self._status is JobStatus.cancelled:
            return JobWatchOutcome.cancelled
        if envelope.status is EnvelopeStatus.ok and self._status is JobStatus.succeeded:
            return _VERDICTS.get(envelope.verdict, JobWatchOutcome.unknown)
        return JobWatchOutcome.error
