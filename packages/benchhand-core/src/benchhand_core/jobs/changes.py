# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What changed in this process's running jobs, for a ``jobs.status`` that waits for a change (bead bhn-etzaf).

The owner's walkthrough found the agent learning of a finished build minutes late: nothing told it, so it slept and
polled. A job service marks each job it queues or runs (``started``), each progress its work reports (``progressed``) and
its end (``ended``) here. :meth:`JobChanges.wait` then waits, on a condition and never a sleep, until a job's
version moved past the one a caller saw, the job ended or the wait ran out. Only a job marked started and not yet
ended is waited on: a job this process doesn't run, or that ended, answers at once, so no wait outlives the job it
waits on. The changes are kept in memory alone, bounded (``MAX_ENDED``), and never written.

Each job keeps its latest change alone, no sequence of them: changes in quick succession, as two stages before a
waiter looks again, coalesce into the latest, and a waiter sees only that. The job's end is kept the same way and
ends every wait, so a waiter that missed the last stage answers with the job's final status
(``benchhand.server.job_wait``, the ``jobs.status`` contract's ``wait_s``).

:data:`JOB_CHANGES` is the process's one instance: the services of a server and the server's handler that waits
share it, as job ids are unique."""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic

__all__ = ["JOB_CHANGES", "MAX_ENDED", "JobChange", "JobChanges"]

MAX_ENDED = 1024
"""The most ended jobs kept: an older one is forgotten, and a wait on it answers at once, as on any job not live."""


@dataclass(frozen=True)
class JobChange:
    """A job as its changes left it: its ``version``, which each change moves on, whether it is still queued or
    running (``live``), the progress its work reported last, and its status while live."""

    version: int
    live: bool
    fraction: float | None = None
    message: str | None = None
    status: str | None = None
    """``queued`` or ``running`` while live, None once ended."""


class JobChanges:
    """The changes of the jobs of one process."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._jobs: OrderedDict[str, JobChange] = OrderedDict()
        self._ended = 0

    def started(self, job_id: str, status: str = "running") -> None:
        """Mark ``job_id`` live in ``status``, ``queued`` or ``running``; a job marked so already is left as it is."""
        with self._changed:
            found = self._jobs.get(job_id)
            if found is not None and found.live and found.status == status:
                return
            kept = (found.fraction, found.message) if found is not None and found.live else (None, None)
            self._jobs[job_id] = JobChange(self._version(job_id) + 1, True, *kept, status=status)
            self._changed.notify_all()

    def progressed(self, job_id: str, fraction: float | None, message: str | None) -> None:
        """Keep the progress ``job_id`` reported; a job not running is left as it is."""
        with self._changed:
            found = self._jobs.get(job_id)
            if found is None or not found.live or (found.fraction, found.message) == (fraction, message):
                return
            self._jobs[job_id] = JobChange(found.version + 1, True, fraction, message, found.status)
            self._changed.notify_all()

    def ended(self, job_id: str) -> None:
        """Mark ``job_id`` ended, whatever its status."""
        with self._changed:
            found = self._jobs.get(job_id)
            if found is not None and not found.live:
                return
            base = found or JobChange(0, live=False)
            self._jobs[job_id] = JobChange(base.version + 1, False, base.fraction, base.message)
            self._jobs.move_to_end(job_id)
            self._ended += 1
            self._forget()
            self._changed.notify_all()

    def seen(self, job_id: str) -> JobChange | None:
        """The job as its changes left it, None for one never marked (or forgotten)."""
        with self._changed:
            return self._jobs.get(job_id)

    def wait(self, job_id: str, after: int, timeout: float) -> JobChange | None:
        """Wait up to ``timeout`` seconds until ``job_id``'s version is past ``after``, or it is no longer live;
        the job as it then is. A job never marked answers None at once."""
        due = monotonic() + max(timeout, 0.0)
        with self._changed:
            while True:
                found = self._jobs.get(job_id)
                left = due - monotonic()
                if found is None or not found.live or found.version > after or left <= 0:
                    return found
                self._changed.wait(left)

    def _version(self, job_id: str) -> int:
        found = self._jobs.get(job_id)
        return 0 if found is None else found.version

    def _forget(self) -> None:
        """Drop the oldest ended jobs past ``MAX_ENDED``. The caller holds the lock."""
        if self._ended <= MAX_ENDED:
            return
        for job_id in [key for key, each in self._jobs.items() if not each.live]:
            if self._ended <= MAX_ENDED:
                return
            del self._jobs[job_id]
            self._ended -= 1


JOB_CHANGES = JobChanges()
"""The changes of this process's jobs."""
