# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The wait of a ``jobs.status`` call that gives ``wait_s`` (bead bhn-etzaf).

The owner's walkthrough lost 1,724 s over five builds between a build's end and the agent's next poll: the agent
slept for minutes because nothing told it. A ``jobs.status`` with ``wait_s`` waits here, in the server's handler and
outside the lane that runs one call at a time, so other calls run meanwhile. It waits on ``JOB_CHANGES`` for the job
to change since the call began, then the handler runs the call again and answers with what it gives:

- without a ``progressToken``, the first change of the job, its status or its progress, ends the wait;
- with one, each progress change goes to the client as a ``notifications/progress`` of that token, and only the
  job's end, or ``wait_s``, ends the wait.

The handler waits only after the call answered ``ok`` with a job still queued or running (:func:`live`): a call the
contract refuses, or one of a job that ended or that this server doesn't run, answers at once, with no notification.
The wait is taken in slices of at most ``SLICE_S``, each on a worker thread of the pool of waits, ``MAX_WAITERS``
wide and apart from the one the server reads its requests with, so no number of waiting calls holds a request's
intake back, and a cancelled call stops waiting within one slice. The whole wait, the wait for a thread of that pool
and each notification sent included, ends by ``wait_s``.

Notifications coalesce: the job service keeps each job's latest change alone (``benchhand_core.jobs.changes``), so
two changes before a waiting call next looks send one notification, of the later one. The job's end is never lost
that way: it ends the wait, and the answer is the job's status as it then is."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any

import anyio
import anyio.to_thread
from anyio import CapacityLimiter
from benchhand_contracts.envelope import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.jobs.changes import JOB_CHANGES, JobChange

__all__ = ["JOBS_STATUS", "MAX_WAITERS", "MAX_WAIT_S", "SLICE_S", "Waited", "live", "wait_of", "waited"]

JOBS_STATUS = "jobs.status"
MAX_WAIT_S = 60.0
"""The longest wait a call may ask, the contract's bound on ``wait_s``."""
SLICE_S = 1.0
"""The longest one slice of the wait lasts."""
MAX_WAITERS = 16
"""The most slices waiting at once, each on a thread of its own; a call past them waits its turn within its
``wait_s``."""
_WAITERS = CapacityLimiter(MAX_WAITERS)
"""The pool of waits, apart from anyio's default one, which the server's stdio intake uses."""
_STEP = 1e-6
"""How far a progress notification moves past the last one when the fraction didn't: each must increase."""

Notify = Callable[[float, str | None], Awaitable[None]]
"""Send one progress notification: the progress, out of 1, and the stage's message."""


@dataclass(frozen=True)
class Waited:
    """The wait one call asked: its job, its seconds and the job as it was when the call began."""

    job_id: str
    wait_s: float
    before: JobChange | None


def wait_of(name: str, raw: bytes) -> Waited | None:
    """The wait ``raw``, the arguments of a call of ``name``, asks, taken before the call runs; None for any other
    tool, no ``wait_s`` or arguments the contract refuses, which the call itself then refuses."""
    if name != JOBS_STATUS:
        return None
    try:
        arguments: Any = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(arguments, dict):
        return None
    job_id, wait_s = arguments.get("job_id"), arguments.get("wait_s")
    if not isinstance(job_id, str) or isinstance(wait_s, bool) or not isinstance(wait_s, int | float):
        return None
    if not 0 < wait_s <= MAX_WAIT_S:
        return None
    return Waited(job_id, float(wait_s), JOB_CHANGES.seen(job_id))


def live(envelope: Envelope) -> bool:
    """Whether ``envelope``, a ``jobs.status`` answer, is ``ok`` with a job still queued or running: the one answer a
    wait may follow."""
    payload = envelope.payload
    status = payload.get("status") if isinstance(payload, dict) else None
    return envelope.status is EnvelopeStatus.ok and status in ("queued", "running")


async def waited(asked: Waited, notify: Notify | None, stopping: Callable[[], bool]) -> bool:
    """Wait as ``asked`` says; whether the job changed, so the call is to be run again. With ``notify``, progress
    changes are sent through it and only the job's end or the wait's end ends it. Once ``stopping()``, as at the
    server's shutdown, the wait ends within one slice."""
    before = asked.before
    if before is None or not before.live:
        return False
    due = monotonic() + asked.wait_s
    seen, progress, changed = before.version, 0.0, False
    with anyio.move_on_after(asked.wait_s):
        while (left := due - monotonic()) > 0 and not stopping():
            found = await anyio.to_thread.run_sync(
                JOB_CHANGES.wait,
                asked.job_id,
                seen,
                min(left, SLICE_S),
                abandon_on_cancel=True,
                limiter=_WAITERS,
            )
            if found is None or not found.live:
                return True
            if found.version == seen:
                continue
            changed, seen = True, found.version
            if notify is None:
                return True
            progress = max(found.fraction or 0.0, progress + _STEP)
            await notify(progress, found.message)
    return changed
