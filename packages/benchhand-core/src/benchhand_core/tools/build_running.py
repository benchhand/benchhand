# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The builds this server's ``model.build`` started while they may still run: coalescing and supersession (beads
bhn-2folh and bhn-fv377).

:class:`Running` keeps each build job this body started by what it builds (:class:`Builds`). A call for the same
version commit, parts and kernel as one that is still queued or running follows that job (``build.coalesced``).

A build of the project's newest mainline version supersedes this server's queued or running builds of older mainline
versions of the same project: once the new job started, each is cancelled through the job service, and the new
call's pending answer carries the info finding ``build.superseded`` for each, saying whether it was cancelled or was
past its commit point, where the service doesn't accept the cancel: it then waits for the work to end, and a build
stopped before its attach fails with ``build.attach_stopped`` (``tools.model_build``). A cancelled build's payload
names the new job and version in ``superseded_by`` (:class:`Supersedable`). Left alone:

- a call with ``supersede: false``, to keep an older build running for a comparison;
- the builds ``project.open`` starts on its own, whose idempotency key starts with :data:`OPEN_KEY_PREFIX`: they
  neither supersede nor are superseded, as catch-up isn't stage work;
- a build of a version older than the project's newest mainline version, such as a hotfix, and a pre-release;
- another server's builds, which this registry never holds: ``jobs.cancel`` would refuse them anyway."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus

from benchhand_core.jobs.errors import JobError
from benchhand_core.jobs.operations import Answered, cancel_job
from benchhand_core.jobs.work import WaitTimedOut
from benchhand_core.middleware import JobServicePort, JobServiceUnavailable
from benchhand_core.project.open import Opened, handle_site
from benchhand_core.project.suggest import semver_core
from benchhand_core.project.versions import saved_versions
from benchhand_core.record.finding import info

__all__ = ["OPEN_KEY_PREFIX", "SUPERSEDED", "Builds", "Running", "Supersedable", "newest_mainline"]

OPEN_KEY_PREFIX = "open-attach:"
"""The idempotency key prefix of the builds ``project.open`` starts on its own: ``BUILD_KEY_PREFIX`` of
``benchhand.server.jobs_port``, which the edge can't import from a tool body's module, so the two must agree."""
SUPERSEDED = "build.superseded"
_TOOL = "model.build"
_RUNNING = frozenset({JobStatus.queued, JobStatus.running})


class Supersedable(Protocol):
    """A build's work that a newer build may cancel: it is told which job and version superseded it first."""

    def supersede(self, job_id: str, version: str) -> None: ...


@dataclass(frozen=True)
class Builds:
    """What a build builds, as far as two builds of it would differ: the project's folder, the commit of the
    version, the parts asked in their order, None for every part, and the kernel asked."""

    folder: Path
    version_commit: str
    parts: tuple[str, ...] | None
    kernel: str | None


@dataclass(frozen=True)
class _Entry:
    job_id: str
    version: str
    work: Supersedable
    exempt: bool


class Running:
    """The build jobs this server's ``model.build`` started, by what each builds, while it may still run. ``lock``
    is held from the lookup to the start and the supersession, so two calls for the same build, such as the agent's
    and the one a ``project.open`` started, start one job. Each lookup drops every job it finds ended, not only the
    one it asks for, so this holds only the builds that may still run and the one just started."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self._jobs: dict[Builds, _Entry] = {}

    def running(self, builds: Builds, jobs: JobServicePort) -> JobHandle | None:
        """The handle of the job that builds ``builds`` while it is queued or running, else None."""
        found = None
        for each, entry in list(self._jobs.items()):
            handle = _status(jobs, entry.job_id)
            if handle is None:
                del self._jobs[each]
            elif each == builds:
                found = handle
        return found

    def started(
        self, builds: Builds, handle: JobHandle, version: str, work: tuple[Supersedable, bool]
    ) -> None:
        """Keep the job of ``handle``, a build of ``version`` by ``work``, exempt from supersession when ``work``'s
        flag says so, as the one that builds ``builds`` while it is queued or running."""
        if handle.status in _RUNNING:
            self._jobs[builds] = _Entry(handle.job_id, version, work[0], work[1])

    def supersede(self, folder: Path, new: tuple[str, str], jobs: JobServicePort) -> list[Finding]:
        """Cancel each build of ``folder`` of a mainline version older than ``new``'s version, other than ``new``'s
        job, unless it is exempt; a ``build.superseded`` finding for each that was cancelled or had settled."""
        job_id, version = new
        core = semver_core(version)
        notes: list[Finding] = []
        for builds, entry in list(self._jobs.items()):
            if builds.folder != folder or entry.job_id == job_id or entry.exempt or "-" in entry.version:
                continue
            older = semver_core(entry.version)
            if core is None or older is None or older >= core:
                continue
            entry.work.supersede(job_id, version)
            outcome = _cancelled(jobs, entry.job_id)
            if outcome is not None:
                del self._jobs[builds]
                notes.append(_note(entry, new, outcome))
        return notes


def newest_mainline(opened: Opened, version: str) -> bool:
    """Whether ``version`` is the project's newest mainline version: none newer, and no pre-release suffix."""
    core = semver_core(version)
    if core is None or "-" in version:
        return False
    site = handle_site(opened)
    if isinstance(site, Finding):
        return False
    saved = saved_versions(site.store.repo, opened.project_id, opened.project_path)
    return all(
        (semver_core(tag.version) or (-1, -1, -1)) <= core for tag in saved.tags if "-" not in tag.version
    )


def _cancelled(jobs: JobServicePort, job_id: str) -> JobStatus | None:
    """The status ``jobs.cancel`` left the job ``job_id`` with, or None when the cancel was refused or failed, as
    when work past its commit point didn't end within the stop's wait: it then runs on to its own result."""
    try:
        outcome = jobs.run(lambda service: cancel_job(service, job_id))
    except (JobError, JobServiceUnavailable, WaitTimedOut):
        return None
    return outcome.handle.status if isinstance(outcome, Answered) else None


def _note(entry: _Entry, new: tuple[str, str], status: JobStatus) -> Finding:
    job_id, version = new
    if status is JobStatus.cancelled:
        what = "was cancelled, and it is never credited"
    else:
        what = f"was past its commit point, so the cancel didn't take and it ended {status.value}"
    message = f"this build of {version} as job {job_id} supersedes the build of {entry.version} as job {entry.job_id}, which {what}"
    return info(SUPERSEDED, _TOOL, message, subject=entry.version)


def _status(jobs: JobServicePort, job_id: str) -> JobHandle | None:
    """The handle of the job ``job_id`` while it is queued or running, else None."""
    try:
        handle = jobs.run(lambda service: service.status(job_id))
    except (JobError, JobServiceUnavailable):  # its row is gone or unreadable: no job to follow
        return None
    return handle if handle.status in _RUNNING else None
