# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A job's work on a thread of this process (spec 004's ``JobWork`` for work that isn't a command), for a tool body
that starts its own job: ``evidence.assess`` and ``version.seal``.

``start_thread`` starts ``run`` on a daemon thread. ``run`` returns the job's output, written atomically to the job's
output file before the work counts as exited, and its exit status. Anything ``run`` raises ends the work with status
1 and no output, logged. ``terminate`` sets the work's ``cancel`` event, which ``run`` may ask, and waits up to its
grace for the work to end.

Work with a commit point, such as a seal's publishing rename, asks ``settle`` immediately before it: under the work's
own lock it either finds a cancel the service accepted, and the work stops before its commit point, or settles the
work, whose outcome is then its own. The service's ``accept_cancel`` takes the same lock, so a cancel is accepted
only before the work settled and the work settles only before a cancel was accepted: a cancel that comes after the
commit point leaves the job its own result."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity

from benchhand_core.jobs import WorkLaunch
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.work import WaitTimedOut
from benchhand_core.storage.atomic import write_atomic

__all__ = ["WORK_FAILED", "ThreadWork", "start_thread"]

log = logging.getLogger("benchhand.jobs")

WORK_FAILED = 1
"""The exit status of work that raised or gave no result."""

Run = Callable[[], tuple[bytes | None, int]]


class ThreadWork:
    """One job's work on a thread. Its status is ``run``'s, or ``WORK_FAILED`` when ``run`` raised."""

    def __init__(self, identity: ProcessIdentity, output: Path, name: str) -> None:
        self._identity = identity
        self._output = output
        self._name = name
        self._done = threading.Event()
        self.cancel = threading.Event()
        """Set by ``accept_cancel`` and ``terminate``: the work may stop early when it asks it."""
        self._gate = threading.Lock()
        self._settled = False
        self._accepted = False
        self._status = WORK_FAILED
        self._thread: threading.Thread | None = None

    @property
    def identity(self) -> ProcessIdentity:
        return self._identity

    @property
    def provider_id(self) -> None:
        return None

    def start(self, run: Run) -> None:
        def target() -> None:
            try:
                output, status = run()
                if output is not None:
                    write_atomic(self._output, output)
                self._status = status
            except Exception:  # noqa: BLE001 - the job fails, whatever went wrong
                log.exception("the job work %s failed", self._name)
            finally:
                self._done.set()

        self._thread = threading.Thread(target=target, name=self._name, daemon=True)
        self._thread.start()

    def exited(self) -> bool:
        return self._done.is_set()

    def settle(self) -> bool:
        """The work's commit point: True when it settles the work, whose outcome no cancel changes from then on;
        False when the service accepted a cancel first, so the work stops before its commit point."""
        with self._gate:
            if self._accepted:
                return False
            self._settled = True
            return True

    def accept_cancel(self) -> bool:
        """Accept a cancel unless the work settled or ended (``JobWork.accept_cancel``); an accepted one sets
        ``cancel``."""
        with self._gate:
            if self._settled or self._done.is_set():
                return False
            self._accepted = True
            self.cancel.set()
            return True

    def terminate(self, grace_seconds: float) -> int:
        """Ask the work to stop, wait up to `grace_seconds` for it and return its status. Raises ``WaitTimedOut``
        when it still runs, so the job stays tracked."""
        self.cancel.set()
        if not self._done.wait(grace_seconds):
            raise WaitTimedOut(f"the job work {self._name} did not end")
        return self._status


def start_thread(launch: WorkLaunch, run: Callable[[ThreadWork], Run], name: str) -> ThreadWork:
    """Start the work `run(work)` gives on a thread named `name`, writing its output to `launch.output`. The work's
    identity is this process's."""
    pid = os.getpid()
    identity = process_identity(pid)
    if identity is None:
        raise RuntimeError("the process has no identity")
    work = ThreadWork(ProcessIdentity(pid=pid, identity=identity), launch.output, name)
    work.start(run(work))
    return work
