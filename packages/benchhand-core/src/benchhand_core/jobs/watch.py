# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The watch that ends a job as its work exits (bead bhn-0tql2).

The service has no thread of its own: a job's end was written only at the next call that reaped it, so its
``finishedAt`` was the time someone asked, and a job nobody asked about stayed ``running``. A host that sets the
service's exit callback (``JobService.watch_exits``) gets one watcher thread per job: it waits for the job's work to
exit, then calls the callback with the job's id, which reaps that job on the thread that owns the service. A work
that offers ``wait_exited`` is waited on; any other is asked ``exited()`` every ``POLL_S``. The watcher ends once the
job no longer holds that work, as after a cancel or a close that reaped it, so it never outlives the job's work
by more than one wait. The row's ``finishedAt`` is then the reap's time, within one wait of the exit, not the work's
own exit time; a row a busy journal deferred is written by the host's later catch-up (``JobService.catch_up``)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from benchhand_core.jobs.work import JobWork

__all__ = ["POLL_S", "ExitCallback", "wait_exited", "watch"]

log = logging.getLogger("benchhand.jobs")

POLL_S = 0.5
"""How long one wait for a job's work to exit lasts before the watcher checks that the job still holds it."""

ExitCallback = Callable[[str], None]
"""Called with a job's id once its work exited: it reaps the job, on whatever thread owns the service."""


def wait_exited(work: JobWork, timeout: float) -> bool:
    """Whether ``work`` exited, waiting up to ``timeout`` seconds: on its own ``wait_exited`` when it has one, else by
    asking ``exited()`` once the wait is over."""
    waiter = getattr(work, "wait_exited", None)
    if callable(waiter):
        return bool(waiter(timeout))
    if work.exited():
        return True
    threading.Event().wait(timeout)
    return work.exited()


def watch(job_id: str, work: JobWork, holds: Callable[[], bool], on_exit: ExitCallback) -> None:
    """Start the watcher of the job ``job_id`` over its ``work``: once the work exited, and while ``holds()`` says the
    job still holds it, ``on_exit(job_id)`` is called once. What the callback raises is logged, never raised: the job
    is then reaped by the next call about it, as before."""

    def run() -> None:
        while holds():
            if not wait_exited(work, POLL_S):
                continue
            if holds():
                try:
                    on_exit(job_id)
                except Exception as failure:  # noqa: BLE001 - the next call about the job reaps it
                    log.warning("job %s ended and wasn't reaped at once: %s", job_id, type(failure).__name__)
            return

    try:
        threading.Thread(target=run, name=f"job-watch-{job_id[-6:]}", daemon=True).start()
    except RuntimeError:  # no thread to be had, as the interpreter shuts down: the next call reaps it
        log.warning("job %s has no watcher, so it is reaped at the next call about it", job_id)
