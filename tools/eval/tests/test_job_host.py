# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job-service host's race (spec 017 FR-033, research R11) against a real ``JobService``: a held race counts
the cancel as overlapping the start only once the cancel has entered the service."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from benchhand_core.jobs import JobService
from release_eval.job_fuzz import _job_argv
from release_eval.job_host import _race


def test_a_held_race_counts_the_cancel_only_once_it_has_entered_the_service(tmp_path: Path) -> None:
    markers = tmp_path / "markers"
    markers.mkdir()
    service = JobService(tmp_path)
    events: list[str] = []
    commit = service._commit_queued
    cancel_answer = service.cancel_answer

    def commit_logged(*args: Any) -> Any:
        events.append("commit")
        return commit(*args)

    def cancel_held_back(job_id: str) -> Any:
        time.sleep(0.5)  # a deliberate delay: it holds the cancel thread back before it reaches the service
        events.append("cancel_entered")
        return cancel_answer(job_id)

    service._commit_queued = commit_logged  # type: ignore[method-assign]
    service.cancel_answer = cancel_held_back  # type: ignore[method-assign]
    try:
        answer = _race(service, {"argv": _job_argv("sleep", markers), "cancel_after": 0.0, "hold": True})
    finally:
        service.close()

    assert events == ["cancel_entered", "commit"]
    assert answer["overlapped"] is True
    assert answer["cancel"]["job"]["status"] == "cancelled"
