# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job-service host of F9 and F10 (spec 017 FR-027, FR-033, research R11): a long-lived child that hosts
``benchhand_core.jobs.JobService`` on one project and serves one request per stdin line, so the harness can kill
the service from outside, at a checkpoint it observed, and start it again.

No CLI command hosts the job service, and the ``jobs.*`` tool bodies are stubs until bhn-3ca0.1, so this host
calls the service directly (lead ruling on bhn-yf6si). The harness runs this file by its path with the
candidate's interpreter, in a process group of its own. ``--flags`` names the round's copy of ``flags.yaml`` with
``jobs-start`` on; the host decides the flags from it once and reports them, so each result records the flag.

Each request is one JSON object per line, and each reply one JSON line:

- ``{"op": "open"}``: start the service; ``{"report": ..., "flags": [...], "pid": <pid>}``;
- ``{"op": "start", "argv": [...], "arguments": {...}, "pause": <bool>}``: start one job of ``argv``. With
  ``pause`` the reply is ``{"at": "spawn"}`` once its ``queued`` row is committed and before its command is
  spawned, and the job's handle is the reply to the next line, ``{"op": "go"}``. The handle reply is
  ``{"job": <handle>, "process": {"pid": ..., "identity": ...}}``;
- ``{"op": "burst", "argv": [...], "count": <n>}``: ``count`` starts back to back, ``{"results": [...]}``, each a
  ``{"job": <handle>}`` or an ``{"error": <name>}``;
- ``{"op": "status" | "cancel" | "result", "job_id": <id>}``: the job's handle, or its kept result's text;
- ``{"op": "list"}``: ``{"jobs": [<handle>, ...]}``.

A refusal of the service is ``{"error": <exception type>, "message": <text>}``. Any other exception ends the host
with its traceback on stderr, which O1 reads."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from benchhand.flags import decide, file_provider
from benchhand_core.jobs import JobError, JobService, JobStart
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.jobs.process import CommandLauncher
from benchhand_core.jobs.service import WorkSpec
from benchhand_core.jobs.work import JobWork, WorkLaunch

KIND = "eval/fixture"


class _EmptyResult:
    def finalise(self, finished: FinishedJob) -> bytes:
        del finished
        return b"{}"


def _wire(handle: Any) -> dict[str, Any]:
    return handle.model_dump(mode="json", by_alias=True, exclude_none=True)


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


def _start(service: JobService, request: dict[str, Any], pause: bool) -> dict[str, Any]:
    launcher = _Launcher(list(request["argv"]), pause)
    arguments = {"kind": KIND, "arguments": request.get("arguments", {})}
    start = JobStart("jobs.start", arguments, WorkSpec(KIND, launcher), finaliser=_EmptyResult())
    handle = service.start(start)
    return {"job": _wire(handle), "process": launcher.process}


def _burst(service: JobService, request: dict[str, Any]) -> dict[str, Any]:
    results = []
    for index in range(int(request["count"])):
        try:
            results.append(_start(service, {"argv": request["argv"], "arguments": {"n": index}}, False))
        except JobError as error:
            results.append({"error": type(error).__name__})
    return {"results": results}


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
        return _start(service, request, bool(request.get("pause")))
    if op == "burst":
        return _burst(service, request)
    if op == "list":
        return {"jobs": [_wire(handle) for handle in service.list_jobs()]}
    if op == "status":
        return {"job": _wire(service.status(request["job_id"]))}
    if op == "cancel":
        return {"job": _wire(service.cancel(request["job_id"]))}
    if op == "result":
        return {"result": service.read_result(request["job_id"]).decode("utf-8")}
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
