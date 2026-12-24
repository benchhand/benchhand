# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``lifecycle_launcher.py`` with two probes, a seeded job and a longer TERM grace, for ``test_jobs_tools.py``.

``ADMITTED_MARK``: each call the server admits appends its tool name to that file, so the test knows a call is in
flight, waiting for the one before it, before it sends the end signal. ``RAN_MARK``: each ``jobs.status`` operation
that runs on the job thread appends its job id to that file, so a status that never ran leaves no line.

``SEED_TOOL`` and ``SEED_DIR``: that tool's body starts a job through the server's own job service (the process's
``JobServicePort``, as ``model.build`` does) whose command takes SIGTERM, writes ``term`` in the folder ``SEED_DIR``
and goes on; it writes ``ready`` with its pid once its handler is in place. ``GRACE_S``: the job service's TERM to
KILL grace, and the exit deadline's allowance with it, so a cancel holds the job thread for that long and the exit deadline's allowance covers it."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import MappingProxyType

import benchhand.server.lifecycle as lifecycle
import benchhand_contracts.models.envelope.envelope_schema as envelope_schema
import benchhand_core.jobs.process as process
import benchhand_core.jobs.service as service
import benchhand_core.tools.jobs_tools as jobs_tools
import lifecycle_launcher
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import JobSpec, JobStart
from benchhand_core.tools import wiring


def _probe_the_admissions(admitted: Path) -> None:
    admit = lifecycle.Lifecycle.admit

    def recorded(self: lifecycle.Lifecycle, tool: str) -> int | None:
        number = admit(self, tool)
        if number is not None:
            with admitted.open("a") as lines:
                lines.write(f"{tool}\n")
        return number

    lifecycle.Lifecycle.admit = recorded  # type: ignore[method-assign]


def _probe_the_status(ran: Path) -> None:
    status = jobs_tools.job_status

    def recorded(service: object, job_id: str) -> object:
        with ran.open("a") as lines:
            lines.write(f"{job_id}\n")
        return status(service, job_id)  # type: ignore[arg-type]

    jobs_tools.job_status = recorded  # type: ignore[assignment]


STUBBORN = """
import os, signal, sys, time
from pathlib import Path

folder = Path(sys.argv[1])

def terminated(_signum, _frame):
    (folder / "term").write_text(str(os.getpid()))

signal.signal(signal.SIGTERM, terminated)
(folder / "ready").write_text(str(os.getpid()))
time.sleep(600)
"""
"""A command that takes SIGTERM, says so in ``term``, and goes on."""


def _seeding(folder: Path):  # noqa: ANN202 - a body factory of the wiring's shape
    def factory(inputs: object):  # noqa: ANN202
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


def _graceful_for(seconds: float) -> None:
    process.DEFAULT_GRACE_SECONDS = seconds
    opened = service.JobService.__init__

    def init(self: object, *arguments: object, **keywords: object) -> None:
        keywords.setdefault("grace_seconds", seconds)
        opened(self, *arguments, **keywords)  # type: ignore[arg-type]

    service.JobService.__init__ = init  # type: ignore[method-assign]


def main() -> None:
    grace = os.environ.get("GRACE_S")
    if grace:
        _graceful_for(float(grace))
    seed, folder = os.environ.get("SEED_TOOL"), os.environ.get("SEED_DIR")
    if seed and folder:
        wiring.BODIES = MappingProxyType({**wiring.BODIES, seed: _seeding(Path(folder))})
    admitted = os.environ.get("ADMITTED_MARK")
    if admitted:
        _probe_the_admissions(Path(admitted))
    ran = os.environ.get("RAN_MARK")
    if ran:
        _probe_the_status(Path(ran))
    lifecycle_launcher.main()


if __name__ == "__main__":
    main()
