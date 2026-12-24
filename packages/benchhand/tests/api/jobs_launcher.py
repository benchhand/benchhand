# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``lifecycle_launcher.py`` with probes and gates and a seeded job, for ``test_jobs_tools.py``. Each is set by an
environment variable. Only the last two touch a timer, and only to hand it to the test: without them the server runs
with its shipped grace and the job service with its shipped TERM to KILL grace.

- ``ADMITTED_MARK``: each call the server admits appends its tool name to that file, so the test knows a call is in
  flight, waiting for the one before it, before it sends the end signal.
- ``RAN_MARK``: each ``jobs.status`` operation that runs on the job thread appends its job id to that file, so a
  status that never ran leaves no line.
- ``INTAKE_MARK``: the job port's ``stop_intake`` writes that file once it returned, the acknowledgment that the
  first end signal closed the job queue.
- ``CANCEL_GATE``: in that folder, each ``jobs.cancel`` operation writes ``cancelled`` once the real cancel returned,
  then holds the job thread until the file ``release`` appears.
- ``RESULT_GATE``: in that folder, the first ``jobs.result`` operation writes ``held`` and holds until the file
  ``go`` appears, before it reads the job.
- ``CANCELLED_MARK``: each ``notifications/cancelled`` the server has processed, its request marked cancelled,
  appends its ``requestId`` to that file.
- ``SEED_TOOL`` and ``SEED_DIR``: that tool's body starts a job through the server's own job service (the process's
  ``JobServicePort``, as ``model.build`` does) whose command starts a helper in its own process group; both take
  SIGTERM, write ``term`` (the command) or ``helper-term`` in the folder ``SEED_DIR``, and go on. The command writes
  ``ready`` with its pid, the helper's and its supervisor's once both handlers are in place.
- ``HELD_JOB_GRACE``: the job service's TERM to KILL grace is ``HELD_GRACE_S``, longer than any wait of a test, so a
  job's group gets its KILL only when the test sends its supervisor SIGUSR1, the supervisor's own kill-now signal:
  the test, not a clock, ends the grace.
- ``LIFECYCLE_CLOCK``: the shutdown's clock stands still from its first read, the first end signal, until the file
  ``go`` appears in that folder, and runs on from there, so the grace and the exit deadline count only from then."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import MappingProxyType
from typing import Any

import benchhand.server.jobs_port as jobs_port
import benchhand.server.lifecycle as lifecycle
import benchhand.server.serve as serve
import benchhand_contracts.models.envelope.envelope_schema as envelope_schema
import benchhand_core.jobs.service as job_service
import benchhand_core.tools.jobs_tools as jobs_tools
import lifecycle_launcher
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import JobSpec, JobStart
from benchhand_core.tools import wiring
from mcp_types import CancelledNotificationParams

POLL_S = 0.02
HELD_GRACE_S = 600.0
"""The job service's TERM to KILL grace with ``HELD_JOB_GRACE``: past every wait of a test."""


def _append(path: Path, line: str) -> None:
    with path.open("a") as lines:
        lines.write(f"{line}\n")


def _until(path: Path) -> None:
    while not path.exists():
        time.sleep(POLL_S)


def _probe_the_admissions(admitted: Path) -> None:
    admit = lifecycle.Lifecycle.admit

    def recorded(self: lifecycle.Lifecycle, tool: str) -> int | None:
        number = admit(self, tool)
        if number is not None:
            _append(admitted, tool)
        return number

    lifecycle.Lifecycle.admit = recorded  # type: ignore[method-assign]


def _probe_the_status(ran: Path) -> None:
    status = jobs_tools.job_status

    def recorded(service: object, job_id: str) -> object:
        _append(ran, job_id)
        return status(service, job_id)  # type: ignore[arg-type]

    jobs_tools.job_status = recorded  # type: ignore[assignment]


def _acknowledge_the_intake(mark: Path) -> None:
    stop_intake = jobs_port.SessionJobs.stop_intake

    def acknowledged(self: jobs_port.SessionJobs) -> None:
        stop_intake(self)
        mark.write_text("stopped")

    jobs_port.SessionJobs.stop_intake = acknowledged  # type: ignore[method-assign]


def _gate_the_cancel(folder: Path) -> None:
    cancel = jobs_tools.cancel_job

    def gated(service: object, job_id: str) -> object:
        outcome = cancel(service, job_id)  # type: ignore[arg-type]
        (folder / "cancelled").write_text(job_id)
        _until(folder / "release")
        return outcome

    jobs_tools.cancel_job = gated  # type: ignore[assignment]


def _gate_the_result(folder: Path) -> None:
    result = jobs_tools.job_result
    first = [True]

    def gated(service: object, job_id: str) -> object:
        if first[0]:
            first[0] = False
            (folder / "held").write_text(job_id)
            _until(folder / "go")
        return result(service, job_id)  # type: ignore[arg-type]

    jobs_tools.job_result = gated  # type: ignore[assignment]


def _acknowledge_the_cancels(mark: Path) -> None:
    """A handler of ``notifications/cancelled`` on the server: the SDK runs it after it marked the request
    cancelled."""
    made = serve.Server

    class Acknowledging(made):  # type: ignore[misc,valid-type]
        def __init__(self, *arguments: Any, **keywords: Any) -> None:
            super().__init__(*arguments, **keywords)

            async def acknowledged(_ctx: object, params: CancelledNotificationParams) -> None:
                _append(mark, json.dumps(params.request_id))

            self.add_notification_handler(
                "notifications/cancelled", CancelledNotificationParams, acknowledged
            )

    serve.Server = Acknowledging  # type: ignore[misc]


def _hold_the_job_grace(_flag: Path) -> None:
    made = job_service.JobService.__init__

    def held(self: job_service.JobService, project_root: Path, **keywords: Any) -> None:
        made(self, project_root, **{**keywords, "grace_seconds": HELD_GRACE_S})

    job_service.JobService.__init__ = held  # type: ignore[method-assign]


class _HeldClock:
    """A monotonic clock that stands still from its first read until the file ``go`` appears, then runs on from the
    instant it stood at."""

    def __init__(self, go: Path) -> None:
        self._go = go
        self._stood: float | None = None
        self._lag: float | None = None
        self._lock = threading.Lock()

    def __call__(self) -> float:
        now = time.monotonic()
        with self._lock:
            if self._lag is not None:
                return now - self._lag
            if self._stood is None:
                self._stood = now
            if self._go.exists():
                self._lag = now - self._stood
                return self._stood
            return self._stood


def _hold_the_lifecycle_clock(folder: Path) -> None:
    clock = _HeldClock(folder / "go")
    made = serve.Lifecycle

    class Held(made):  # type: ignore[misc,valid-type]
        def __init__(self, *arguments: Any, **keywords: Any) -> None:
            super().__init__(*arguments, **keywords, clock=clock)

    serve.Lifecycle = Held  # type: ignore[misc]


STUBBORN = """
import os, signal, subprocess, sys, time
from pathlib import Path

folder = Path(sys.argv[1])
HELPER = '''
import signal, sys, time
from pathlib import Path
folder = Path(sys.argv[1])
signal.signal(signal.SIGTERM, lambda _signum, _frame: (folder / "helper-term").write_text("term"))
(folder / "helper-ready").write_text("ready")
time.sleep(600)
'''

def terminated(_signum, _frame):
    (folder / "term").write_text(str(os.getpid()))

signal.signal(signal.SIGTERM, terminated)
helper = subprocess.Popen([sys.executable, "-c", HELPER, str(folder)])
while not (folder / "helper-ready").exists():
    time.sleep(0.02)
(folder / "ready.tmp").write_text(f"{os.getpid()} {helper.pid} {os.getppid()}")
os.replace(folder / "ready.tmp", folder / "ready")
time.sleep(600)
"""
"""A command whose helper shares its process group; each takes SIGTERM, says so, and goes on."""


def _seeding(folder: Path) -> Callable[[object], Callable[[object], object]]:
    def factory(inputs: object) -> Callable[[object], object]:
        def body(call: object) -> object:
            finaliser = call.job_finaliser()  # type: ignore[attr-defined]
            start = JobStart(
                "flow.guide",
                {},
                JobSpec("fixture/stubborn", [sys.executable, "-c", STUBBORN, str(folder)]),
                finaliser=finaliser,
            )
            handle = inputs.jobs.run(lambda jobs: jobs.start(start))  # type: ignore[attr-defined]
            return build(ResultParts(status=envelope_schema.EnvelopeStatus.pending, job=handle))

        return body

    return factory


def main() -> None:
    environ = os.environ
    seed, folder = environ.get("SEED_TOOL"), environ.get("SEED_DIR")
    if seed and folder:
        wiring.BODIES = MappingProxyType({**wiring.BODIES, seed: _seeding(Path(folder))})
    probes: tuple[tuple[str, Callable[[Path], None]], ...] = (
        ("ADMITTED_MARK", _probe_the_admissions),
        ("RAN_MARK", _probe_the_status),
        ("INTAKE_MARK", _acknowledge_the_intake),
        ("CANCEL_GATE", _gate_the_cancel),
        ("RESULT_GATE", _gate_the_result),
        ("CANCELLED_MARK", _acknowledge_the_cancels),
        ("HELD_JOB_GRACE", _hold_the_job_grace),
        ("LIFECYCLE_CLOCK", _hold_the_lifecycle_clock),
    )
    for name, probe in probes:
        if environ.get(name):
            probe(Path(environ[name]))
    lifecycle_launcher.main()


if __name__ == "__main__":
    main()
