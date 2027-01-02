# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job changes a waiting ``jobs.status`` waits on (bead bhn-etzaf): a wait ends at the change, at once on a job
that doesn't run, and an ended job is kept within its bound. The server's own wait is
``packages/benchhand/tests/api/test_server_build.py``'s."""

from __future__ import annotations

import threading

import pytest
from benchhand_core.jobs import changes
from benchhand_core.jobs.changes import JobChanges

WAIT_S = 30.0


def test_a_wait_ends_at_the_job_s_next_progress_and_at_once_on_a_job_that_doesn_t_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wait on a running job returns the change that moved its version, with the progress reported; a report or
    a status that changes nothing wakes no one, and a queued job's start does. A job never started, or ended,
    answers at once, so no wait outlives its job."""
    kept = JobChanges()
    kept.started("job-a", "queued")
    queued = kept.seen("job-a")
    kept.started("job-a", "running")  # a status change is a change
    kept.started("job-a", "running")  # the same status is none
    before = kept.seen("job-a")
    assert queued is not None and before is not None and before.version == queued.version + 1
    kept.progressed("job-a", None, None)  # the same progress: no change
    waiting = threading.Event()
    found: list[object] = []
    block = kept._changed.wait  # noqa: SLF001 - the one sign that the waiter is blocked on the condition

    def entered(timeout: float | None = None) -> bool:
        waiting.set()  # the lock is held until the condition lets it go, so no publish precedes the block
        return block(timeout)

    monkeypatch.setattr(kept._changed, "wait", entered)  # noqa: SLF001
    # a wait longer than the join below: one that no publish woke is still blocked when the join gives up
    waiter = threading.Thread(
        target=lambda: found.append(kept.wait("job-a", before.version, 4 * WAIT_S)), daemon=True
    )
    waiter.start()
    assert waiting.wait(WAIT_S)
    kept.progressed("job-a", 0.3, "assemble running")
    waiter.join(WAIT_S)

    (change,) = found
    assert change == changes.JobChange(before.version + 1, True, 0.3, "assemble running", "running")
    assert kept.wait("job-unknown", 0, WAIT_S) is None
    kept.ended("job-a")
    ended = kept.wait("job-a", 0, WAIT_S)
    assert ended is not None and not ended.live


def test_only_the_latest_ended_jobs_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """Past ``MAX_ENDED`` ended jobs, the oldest is forgotten and a running one never is."""
    monkeypatch.setattr(changes, "MAX_ENDED", 2)
    kept = JobChanges()
    kept.started("running")
    for job_id in ("one", "two", "three"):
        kept.started(job_id)
        kept.ended(job_id)
    found = [kept.seen(each) is not None for each in ("running", "one", "two", "three")]
    assert found == [True, False, True, True]
