# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job-service host of F9 and F10 (spec 017 FR-027, FR-033, research R11): a long-lived child that hosts
``benchhand_core.jobs.JobService`` on one project and serves one request per stdin line, so the harness can kill
the service from outside, at a checkpoint it observed, and start it again.

``benchhand mcp`` runs a job service in a thread of its own server process, which the harness can't kill from
outside at a checkpoint, so this host calls the service directly (lead ruling on bhn-yf6si). The harness runs this file by its path with the
candidate's interpreter, in a process group of its own. ``--flags`` names the round's copy of ``flags.yaml`` with
``jobs-start`` on; the host decides the flags from it once and reports them, so each result records the flag.

Each request is one JSON object per line, and each reply one JSON line:

- ``{"op": "open"}``: start the service; ``{"report": ..., "flags": [...], "pid": <pid>}``;
- ``{"op": "start", "argv": [...], "arguments": {...}, "pause": "commit" | "spawn"}``: start one job of ``argv``.
  With ``pause`` the reply is ``{"at": "commit", "jobId": <id>}`` before the start's ``queued`` row is committed,
  or ``{"at": "spawn"}`` once it is committed and before the command is spawned, and the job's handle is the
  reply to the next line, ``{"op": "go"}``. The handle reply is
  ``{"job": <handle>, "process": {"pid": ..., "identity": ...}}``, the identity of the job's supervisor;
- ``{"op": "burst", "argv": [...], "count": <n>}``: ``count`` starts back to back, ``{"results": [...]}``, each a
  ``{"job": <handle>}`` or an ``{"error": <name>}``;
- ``{"op": "race", "argv": [...], "cancel_after": <seconds>, "hold": <bool>}``: one start and, on a thread of its
  own, a cancel of that job, both released together at a barrier inside the start, before its commit; the cancel
  waits ``cancel_after`` seconds after the barrier. With ``hold`` the start waits, still inside its commit, until
  the cancel thread has entered the service's own lock step for a cancel, so the cancel enters while the start
  holds the service's lock. The
  reply holds the start's ``{"job": ...}``, the cancel's ``{"job": ...}`` or ``{"error": ...}``, and
  ``"overlapped"``, whether the cancel was issued before the start returned;
- ``{"op": "status" | "cancel", "job_id": <id>}``: the job's handle and, for ``status``, the next action of an
  interrupted job, ``"rerun"``;
- ``{"op": "kept", "job_id": <id>}``: the finalised result the service kept, ``{"kept": <object>}``; when it
  can't be given, ``{"absent": true}`` for a result whose file isn't there, ``{"unreadable": <name>}`` for one
  whose file is there and can't be read, and ``{"error": <name>}`` for the service's refusal;
- ``{"op": "list"}``: ``{"jobs": [<handle>, ...]}``.

A refusal of the service is ``{"error": <exception type>, "message": <text>}``. Any other exception ends the host
with its traceback on stderr, which O1 reads."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from benchhand.flags import decide, file_provider
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import JobError, JobService, JobStart
from benchhand_core.jobs.errors import ResultMissing
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.jobs.process import CommandLauncher
from benchhand_core.jobs.service import WorkSpec
from benchhand_core.jobs.work import JobWork, WorkLaunch

KIND = "eval/fixture"
BARRIER_SECONDS = 30.0
"""The longest a race waits for its other thread: a broken barrier ends the host with its traceback."""


class _KeepOutput:
    """The job's finaliser: a succeeded job's output as the worker wrote it, and ``{}`` for any other, whose output
    a kill may have cut."""

    def finalise(self, finished: FinishedJob) -> bytes:
        if finished.status is JobStatus.succeeded and finished.output is not None:
            return finished.output
        return b"{}"


def _wire(handle: Any) -> dict[str, Any]:
    return handle.model_dump(mode="json", by_alias=True)


def _reply(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


class _Launcher:
    """The command launcher of one start, which keeps the work's identity and, when ``pause`` is set, reports the
    spawn point and waits for the harness's next line before it spawns."""

    def __init__(self, argv: list[str], pause: bool) -> None:
        self._command = CommandLauncher(argv, {})
        self._pause = pause
        self.process: dict[str, Any] | None = None

    def __call__(self, launch: WorkLaunch) -> JobWork:
        if self._pause:
            _reply({"at": "spawn"})
            sys.stdin.readline()
        work = self._command(launch)
        self.process = work.identity.model_dump(mode="json")
        return work


@contextmanager
def _before_commit(service: JobService, hook: Callable[[str], None]) -> Iterator[None]:
    """``hook`` runs with the job's id after the service queued a start and before it commits the row, which is
    the service's own private step (``_commit_queued``): no public seam stops a start there."""
    commit = service._commit_queued  # noqa: SLF001

    def hooked(job: Any, start: JobStart, cwd: Path) -> Any:
        hook(job.entry.job_id)
        return commit(job, start, cwd)

    service._commit_queued = hooked  # type: ignore[method-assign]  # noqa: SLF001
    try:
        yield
    finally:
        service._commit_queued = commit  # type: ignore[method-assign]  # noqa: SLF001


def _paused_commit(job_id: str) -> None:
    _reply({"at": "commit", "jobId": job_id})
    sys.stdin.readline()


@contextmanager
def _on_cancel_entry(service: JobService, hook: Callable[[], None]) -> Iterator[None]:
    """``hook`` runs when a cancel enters the service's lock step (``_locked(cancelling=...)``), the first thing
    ``cancel`` does. It is set there, not before the call, so a cancel thread the scheduler holds back before the
    service can't count as having overlapped the start."""
    locked = service._locked  # noqa: SLF001

    def hooked(*, cancelling: str | None = None) -> Any:
        if cancelling is not None:
            hook()
        return locked(cancelling=cancelling)

    service._locked = hooked  # type: ignore[method-assign]  # noqa: SLF001
    try:
        yield
    finally:
        service._locked = locked  # type: ignore[method-assign]  # noqa: SLF001


def _start(service: JobService, request: dict[str, Any]) -> dict[str, Any]:
    pause = request.get("pause")
    launcher = _Launcher(list(request["argv"]), pause == "spawn")
    arguments = {"kind": KIND, "arguments": request.get("arguments", {})}
    start = JobStart("jobs.start", arguments, WorkSpec(KIND, launcher), finaliser=_KeepOutput())
    if pause == "commit":
        with _before_commit(service, _paused_commit):
            handle = service.start(start)
    else:
        handle = service.start(start)
    return {"job": _wire(handle), "process": launcher.process}


def _race(service: JobService, request: dict[str, Any]) -> dict[str, Any]:
    """A start and a cancel of it, released together at a barrier inside the start."""
    barrier = threading.Barrier(2, timeout=BARRIER_SECONDS)
    issued = threading.Event()
    seen: dict[str, Any] = {}
    answer: dict[str, Any] = {}

    def cancel() -> None:
        barrier.wait()
        time.sleep(float(request["cancel_after"]))
        try:
            answer["cancel"] = {"job": _wire(service.cancel(seen["job_id"]))}
        except JobError as error:
            answer["cancel"] = {"error": type(error).__name__}

    def at_barrier(job_id: str) -> None:
        seen["job_id"] = job_id
        barrier.wait()
        if request.get("hold") and not issued.wait(BARRIER_SECONDS):
            raise RuntimeError("the cancel never reached the service")

    canceller = threading.Thread(target=cancel, daemon=True)
    canceller.start()
    with _on_cancel_entry(service, issued.set), _before_commit(service, at_barrier):
        started = _start(service, {"argv": request["argv"]})
    overlapped = issued.is_set()
    canceller.join(BARRIER_SECONDS)
    if canceller.is_alive():
        raise RuntimeError("the cancel never returned")
    return {"start": started, "overlapped": overlapped, **answer}


def _burst(service: JobService, request: dict[str, Any]) -> dict[str, Any]:
    results = []
    for index in range(int(request["count"])):
        try:
            results.append(_start(service, {"argv": request["argv"], "arguments": {"n": index}}))
        except JobError as error:
            results.append({"error": type(error).__name__})
    return {"results": results}


def _kept(service: JobService, job_id: str) -> dict[str, Any]:
    """The kept result, or why it can't be given: no file there is verified absence, a file that can't be read is
    its own answer, and the service's other refusals keep their names."""
    try:
        return {"kept": service.kept_result(job_id).result}
    except ResultMissing as missing:
        if service._kept_path(job_id).exists():  # noqa: SLF001
            return {"unreadable": type(missing).__name__}
        return {"absent": True}


def _report(service: JobService) -> dict[str, Any]:
    report = service.start_report
    off = report.journal_off_reason
    return {
        "journal_off_reason": None if off is None else str(off),
        "interrupted": list(report.interrupted),
        "unverifiable": list(report.unverifiable),
    }


def _serve(service: JobService, request: dict[str, Any]) -> dict[str, Any]:
    op = request["op"]
    if op == "start":
        return _start(service, request)
    if op == "burst":
        return _burst(service, request)
    if op == "race":
        return _race(service, request)
    if op == "list":
        return {"jobs": [_wire(handle) for handle in service.list_jobs()]}
    if op == "status":
        handle, rerun = service.status_answer(request["job_id"])
        return {"job": _wire(handle), "rerun": None if rerun is None else rerun.model_dump(mode="json")}
    if op == "cancel":
        return {"job": _wire(service.cancel(request["job_id"]))}
    if op == "kept":
        return _kept(service, request["job_id"])
    raise ValueError(f"unknown op {op!r}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--flags", type=Path, required=True)
    options = parser.parse_args()
    service: JobService | None = None
    for line in sys.stdin:
        request = json.loads(line)
        if request["op"] == "open":
            enabled = sorted(decide(file_provider(options.flags)).enabled)
            service = JobService(options.project)
            _reply({"report": _report(service), "flags": enabled, "pid": os.getpid()})
            continue
        if service is None:
            raise RuntimeError("the first request must be open")
        try:
            _reply(_serve(service, request))
        except JobError as error:
            _reply({"error": type(error).__name__, "message": str(error)})


if __name__ == "__main__":
    main()
