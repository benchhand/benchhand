# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service of an open project, as a server runs it (design-v8.7 §13 `jobs/`, §19 INV-11; M3.7, bead
bhn-ni4ib.8).

:func:`project_job_service` opens spec 004's ``JobService`` over the project folder's ``.benchhand/jobs.sqlite``,
with the project lock, the store lock of ``storage.lock`` for this project in its repository's common folder, as the
lock its two file-moving steps take: a damaged journal moved aside and a stale ``tmp/job-<ulid>/`` removed. No
journal write takes it. The folder is read as ``project.inspect_project`` reads it, which writes nothing."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobSettings

from benchhand_core.jobs import JobService
from benchhand_core.project.open import Opened, handle_site, inspect_project
from benchhand_core.storage.lock import hold_store_lock

__all__ = ["ProjectJobsRefused", "project_job_service"]


class ProjectJobsRefused(RuntimeError):
    """The folder is no open project a job service runs in: ``finding`` says why."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def project_job_service(  # noqa: PLR0913 - the project and the six jobs limits, each named
    root: Path,
    *,
    log_max_bytes: int | None = None,
    max_running_jobs: int | None = None,
    writer_hold_ms: int | None = None,
    writer_wait_ms: int | None = None,
    journal_max_rows: int | None = None,
    journal_retention_days: int | None = None,
) -> JobService:
    """The job service of the project at ``root``, with its project lock, and the jobs limits when given:
    ``jobs.log_max_bytes`` and ``jobs.max_running_jobs`` for the service, and ``jobs.writer_hold_ms``,
    ``jobs.writer_wait_ms``, ``jobs.journal_max_rows`` and ``jobs.journal_retention_days`` for its journal. Raises ProjectJobsRefused for a folder that isn't an open v8 project."""
    opened = inspect_project(root)
    if not isinstance(opened, Opened):
        raise ProjectJobsRefused(opened.finding)
    site = handle_site(opened)
    if isinstance(site, Finding):
        raise ProjectJobsRefused(site)
    limits = {
        name: value
        for name, value in (("log_max_bytes", log_max_bytes), ("max_running_jobs", max_running_jobs))
        if value is not None
    }
    journal = {
        name: value
        for name, value in (
            ("writer_hold_ms", writer_hold_ms),
            ("writer_wait_ms", writer_wait_ms),
            ("journal_max_rows", journal_max_rows),
            ("journal_retention_days", journal_retention_days),
        )
        if value is not None
    }
    lock = partial(hold_store_lock, site.store.common_dir, opened.project_id)
    return JobService(opened.folder, project_lock=lock, journal_settings=JobSettings(**journal), **limits)
