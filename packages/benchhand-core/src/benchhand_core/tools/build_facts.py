# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build facts of the advisory flow engine (design-v8.7 §5 Flow graph and §5 Build; §14 M3.8; bead
bhn-ni4ib.9): what a condition of flow.toml reads as ``build``, M3.7's results for the newest version.

:func:`build_reader` gives the flow tools' bodies a :data:`~benchhand_core.flow.advisory.BuildChecks` over the run's
job service. For the newest version's commit it walks the project's job directories, ``.benchhand/tmp/job-<ulid>/``,
newest job id first, and takes the first build that is credited as ``jobs.result`` credits one
(:func:`~benchhand_core.tools.jobs_tools.uncredited_build`): the journal records a ``model/build`` job that
succeeded, its kept payload names that very commit, and its job directory holds its receipt, its checks and the
outputs the receipt lists (:func:`~benchhand_core.kernel.build_evidence.credited_checks`). Its ``checks.json`` gives
the checks, each ``{check, subject, status}``.

A build of an older version never stands in for the newest's, and a receipt with no journal row that says the job
succeeded is no build. With no job service, no credited build of the commit, or a folder that can't be listed, the
reader gives why, so a condition that reads ``build`` is ``unknown``, never met."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobStatus

from benchhand_core.flow.advisory import BuildChecks
from benchhand_core.jobs import Answered, Delivered, job_result, job_status
from benchhand_core.jobs.paths import JOB_DIR_PREFIX, JOB_DIRS
from benchhand_core.kernel.build_evidence import credited_checks
from benchhand_core.kernel.jobs import PARENT_KIND
from benchhand_core.tools.ports import JobServicePort, JobServiceUnavailable

__all__ = ["MOST_JOBS", "build_reader"]

MOST_JOBS = 1024
"""The most job directories a read looks at, newest first: past them an older build is no newest one."""
_NO_SERVICE = (
    "it reads build, and this run has no job journal to credit a build of the newest version {version} from"
)
_NONE = "it reads build, and no build of the newest version {version} is credited: none succeeded with its evidence"
_UNCREDITED = "it reads build, and no build of the newest version {version} is credited: {why}"


def build_reader(jobs: JobServicePort) -> BuildChecks:
    """The reader of the newest version's build over the job service ``jobs``."""

    def read(folder: Path, version: str, commit: str) -> list[dict[str, Any]] | str:
        missing: Finding | None = None
        try:
            jobs.run(lambda _service: None)  # a run with no job service has no journal to credit a build from
            for job_id in _job_ids(folder):
                found = _credited(folder, jobs, job_id, commit)
                if isinstance(found, list):
                    return found
                missing = missing or found
        except JobServiceUnavailable:
            return _NO_SERVICE.format(version=version)
        if missing is not None:
            return _UNCREDITED.format(version=version, why=missing.message)
        return _NONE.format(version=version)

    return read


def _job_ids(folder: Path) -> list[str]:
    """The job ids of the job directories below ``folder``, newest first: a job id is a ULID, which sorts by time.
    None when the folder can't be listed, so no build is read from it."""
    try:
        with os.scandir(folder / JOB_DIRS) as entries:
            names = [
                entry.name[len(JOB_DIR_PREFIX) :]
                for entry in entries
                if entry.name.startswith(JOB_DIR_PREFIX)
            ]
    except OSError:
        return []
    return sorted(names, reverse=True)[:MOST_JOBS]


def _credited(
    folder: Path, jobs: JobServicePort, job_id: str, commit: str
) -> list[dict[str, Any]] | Finding | None:
    """The checks of the build ``job_id`` of ``commit`` once it is credited; its ``build.evidence_missing`` when the
    journal says it succeeded and its job directory doesn't hold it; None for any other job. Raises
    ``JobServiceUnavailable`` when the run's job service can't be reached."""
    status = jobs.run(lambda service: job_status(service, job_id))
    if not _succeeded_build(status):
        return None
    delivered = jobs.run(lambda service: job_result(service, job_id))
    if not isinstance(delivered, Delivered) or not _succeeded_build(Answered(delivered.payload.job)):
        return None
    kept = delivered.payload.result
    payload = kept.get("payload")
    if not isinstance(payload, Mapping) or payload.get("version_commit") != commit:
        return None
    found = credited_checks(folder, job_id, kept)
    if isinstance(found, Finding):
        return found
    return [{key: check.get(key) for key in ("check", "subject", "status")} for check in found]


def _succeeded_build(outcome: object) -> bool:
    return (
        isinstance(outcome, Answered)
        and outcome.handle.kind == PARENT_KIND
        and outcome.handle.status is JobStatus.succeeded
    )
