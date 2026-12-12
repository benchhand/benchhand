# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finaliser seam of a job (spec 004 FR-057, research R10; spec 011 FR-062).

When a job ends, the service hands a `FinishedJob` to the `ResultFinaliser` the job started with, and the bytes it
returns are the job's finalised result. The finaliser is built per job start by the tool that starts the job (spec 011
builds the real one), so it can hold that call's context. The service calls it once when it reaps the job, and keeps
the bytes in the job's result file with their sha256 in the journal (service.py, `JobService._finalised`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from benchhand_contracts.models.jobs.job_schema import JobStatus
from pydantic import JsonValue

FINISHED_STATUSES = frozenset({JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled})


@dataclass(frozen=True)
class FinishedJob:
    """A job that ended, as its finaliser sees it: the job id, the tool whose call started it, that call's validated
    arguments, the final status, and the worker's output exactly as the worker wrote it (the host removes nothing from
    it, owner item 62), or None when there is none (a job that failed or was cancelled before writing, or whose output
    went over the result cap). A job that was interrupted by a restart isn't finalised, so that status is refused."""

    job_id: str
    tool: str
    arguments: Mapping[str, JsonValue]
    status: JobStatus
    output: bytes | None

    def __post_init__(self) -> None:
        if self.status not in FINISHED_STATUSES:
            raise ValueError(f"a finished job is succeeded, failed or cancelled, not {self.status.value}")


class ResultFinaliser(Protocol):
    """Turns a finished job into its result: the RFC 8785 canonical JSON bytes (spec 011 FR-062)."""

    def finalise(self, finished: FinishedJob) -> bytes: ...
