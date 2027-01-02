# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The builds this server's ``model.build`` started while they may still run: coalescing and supersession (beads
bhn-2folh and bhn-fv377).

:class:`Running` keeps each build job this body started, by its job id, with what it builds (:class:`Builds`). A
call for the same version commit, parts and kernel as one that is still queued or running follows that job
(``build.coalesced``). A job registers as the job service launches it (``Running.admitted``), whether the call's
own start launched it or a later journal access confirmed a start that was undetermined (bead bhn-3qs3w), and the
next call of either body registers it under ``lock`` (``Running.settle_admitted``). A replay of a key launches
nothing, so its call supersedes nothing.

A build of the project's newest mainline version supersedes this server's queued or running builds of older mainline
versions of the same project: once the new job started, each is cancelled through the job service, and the new
call's pending answer carries the info finding ``build.superseded`` for each, saying whether its cancel was the
one accepted, whether another cancel came first, or whether it was past its commit point, where the service doesn't
accept the cancel: it then waits for the work to end, and a build stopped before its attach fails with
``build.attach_stopped`` (``tools.model_build``). The new build is offered as the reason of its cancel
(:class:`Supersedable`), bound in one step with the cancel's acceptance, so only a build whose cancel was this one
names the new job and version in its payload's ``superseded_by``. Left alone:

- a call with ``supersede: false``, to keep an older build running for a comparison;
- the builds ``project.open`` starts on its own, whose idempotency key starts with
  :data:`~benchhand_core.tools.ports.OPEN_BUILD_KEY_PREFIX`: they neither supersede nor are superseded, as catch-up
  isn't stage work;
- a build of a version that was not the project's newest mainline version when it launched, such as a hotfix or a
  pre-release: it neither supersedes nor is superseded later, whatever is saved after it;
- another server's builds, which this registry never holds: ``jobs.cancel`` would refuse them anyway.

The registry is one per job service (:func:`running_of`), so ``analysis.topopt`` keeps its runs in it too (bead
bhn-nmsvn): a run registers as a build does, supersedable when its version was the newest mainline one as it was
launched. A build of the newest mainline version supersedes this server's running builds and topology runs of older
mainline versions; a topology run of it supersedes only the older topology runs, since a build ``supersede: false``
kept running stays. A topology run never coalesces, and its note is ``topopt.superseded``. A cancelled run's payload
names the newer job in ``superseded_by`` (:class:`SupersedableWork`), and it publishes no field."""

from __future__ import annotations

import contextlib
import threading
import weakref
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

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
from benchhand_core.tools.thread_work import ThreadWork

if TYPE_CHECKING:
    from benchhand_core.jobs.operations import JobOutcome
    from benchhand_core.jobs.service import JobService

__all__ = [
    "BUILD",
    "RUN_SUPERSEDED",
    "SUPERSEDED",
    "TOPOPT",
    "Admitted",
    "Builds",
    "Running",
    "Supersedable",
    "SupersedableWork",
    "Superseder",
    "newest_mainline",
    "running_of",
]

SUPERSEDED = "build.superseded"
RUN_SUPERSEDED = "topopt.superseded"
BUILD = "model.build"
TOPOPT = "analysis.topopt"
_KINDS = {BUILD: "build", TOPOPT: "topology run"}
"""Each kind of job the registry holds, by the tool that starts it, and what a note calls it."""
_RUNNING = frozenset({JobStatus.queued, JobStatus.running})
_CANCELLED = "was cancelled, and it is never credited"
_STOPPING = "was cancelled and is still stopping, and it is never credited"
_ALREADY = "had already been cancelled by another cancel, and it is never credited"
_STILL_RUNS = "was past its commit point, so the cancel didn't take and it runs on to its own result"


@dataclass(frozen=True)
class Superseder:
    """The newer build that supersedes an older one: its job and version."""

    job_id: str
    version: str


class Supersedable(Protocol):
    """A build's work that a newer build may cancel."""

    def superseding(self, by: Superseder) -> AbstractContextManager[None]:
        """Offer ``by`` as the reason of a cancel the job service accepts while this holds."""
        ...

    def superseded_by(self) -> Superseder | None:
        """The superseder whose cancel the job service accepted first, else None."""
        ...


class SupersedableWork:
    """The :class:`Supersedable` side of a job's work that runs on a :class:`ThreadWork`, which ``launch`` keeps in
    ``_work``: the offer binds with the cancel's acceptance under the work's own gate."""

    _work: ThreadWork | None = None

    def superseding(self, by: Superseder) -> AbstractContextManager[None]:
        """Offer ``by`` as the reason of a cancel the job service accepts while this holds (``Running.supersede``)."""
        return contextlib.nullcontext() if self._work is None else self._work.offering(by)

    def superseded_by(self) -> Superseder | None:
        """The newer job whose cancel the job service accepted first, else None."""
        reason = None if self._work is None else self._work.cancel_reason
        return reason if isinstance(reason, Superseder) else None


@dataclass(frozen=True)
class Builds:
    """What a build builds, as far as two builds of it would differ: the project's folder, the commit of the
    version, the parts asked in their order, None for every part, the kernel asked, and whether it runs every
    result fresh: a fresh call never follows a build that may reuse results (result cache design §5.3)."""

    folder: Path
    version_commit: str
    parts: tuple[str, ...] | None
    kernel: str | None
    fresh: bool


@dataclass(frozen=True)
class Admitted:
    """A job the job service launched, a build or a topology run: its job, the project's folder, its version, its
    work, whether a newer job may supersede it (its version was the newest mainline one as it was launched, and
    for a build Open didn't start it), and whether it supersedes older jobs itself (a build with ``supersede:
    false`` doesn't). ``builds`` is what a build builds, which a call for the same build follows; None for a
    topology run."""

    job_id: str
    folder: Path
    version: str
    work: Supersedable
    supersedable: bool
    builds: Builds | None = None
    sweeps: bool = True

    @property
    def kind(self) -> str:
        return TOPOPT if self.builds is None else BUILD


@dataclass(frozen=True)
class _Entry:
    folder: Path
    builds: Builds | None
    """What a build builds; None for a topology run, which no call follows."""
    kind: str
    version: str
    work: Supersedable
    supersedable: bool


class Running:
    """The build jobs and topology runs this server started, by job id, while each may still run. ``lock`` is held
    from the lookup to the start and the supersession, so two calls for the same build, such as the agent's and the
    one a ``project.open`` started, start one job. Each lookup drops every job it finds ended, not only the one it
    asks for, so this holds only the builds that may still run and the one just started."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self._jobs: dict[str, _Entry] = {}
        self._admitting = threading.Lock()
        self._admitted: list[Admitted] = []

    def running(self, builds: Builds, jobs: JobServicePort) -> JobHandle | None:
        """The handle of a job that builds ``builds`` while it is queued or running, else None."""
        found = None
        for job_id, entry in list(self._jobs.items()):
            handle = _status(jobs, job_id)
            if handle is None:
                del self._jobs[job_id]
            elif found is None and entry.builds == builds:
                found = handle
        return found

    def _prune(self, jobs: JobServicePort) -> None:
        for job_id in list(self._jobs):
            if _status(jobs, job_id) is None:
                del self._jobs[job_id]

    def admitted(self, run: Admitted) -> None:
        """Hold the job ``run`` the job service just launched, from whatever thread launched it, a start a later
        journal access confirmed included (FR-050). It takes only its own short lock, never ``lock``, which the call
        whose start launched it may hold while it waits for the launch: ``settle_admitted`` registers it."""
        with self._admitting:
            self._admitted.append(run)

    def settle_admitted(self, jobs: JobServicePort) -> list[Finding]:
        """Register each job launched since the last call, under ``lock``, which the caller holds: one that still
        runs is kept, supersedable as its launch decided, and one that sweeps then supersedes this server's older
        jobs of its project that its tool supersedes (``supersede``). Drops each job found ended first, so the
        registry holds only what may still run. The notes of the jobs superseded."""
        with self._admitting:
            runs, self._admitted = self._admitted, []
        if not runs:
            return []
        self._prune(jobs)
        notes: list[Finding] = []
        for run in runs:
            if _status(jobs, run.job_id) is None:
                continue
            entry = _Entry(run.folder, run.builds, run.kind, run.version, run.work, run.supersedable)
            self._jobs[run.job_id] = entry
            if run.supersedable and run.sweeps:
                notes += self.supersede(run.folder, Superseder(run.job_id, run.version), jobs, run.kind)
        return notes

    def supersede(
        self, folder: Path, by: Superseder, jobs: JobServicePort, tool: str = BUILD
    ) -> list[Finding]:
        """Cancel each supersedable job of ``folder`` of a version older than ``by``'s, other than ``by``'s job,
        that ``tool``'s call supersedes: a build's call every kind, a topology run's only topology runs. A
        ``build.superseded`` or ``topopt.superseded`` finding for each whose cancel was answered."""
        core = semver_core(by.version)
        kinds = frozenset(_KINDS) if tool == BUILD else frozenset({tool})
        notes: list[Finding] = []
        for job_id, entry in list(self._jobs.items()):
            if (
                entry.folder != folder
                or job_id == by.job_id
                or not entry.supersedable
                or entry.kind not in kinds
            ):
                continue
            older = semver_core(entry.version)
            if core is None or older is None or older >= core:
                continue
            outcome = _cancel(jobs, job_id, entry.work, by)
            if outcome is not None:
                del self._jobs[job_id]
                notes.append(_note((job_id, entry), by, tool, outcome))
        return notes


_REGISTRIES: dict[int, tuple[weakref.ref[JobServicePort], Running]] = {}
"""Each job service's registry, by the identity of the service, not its value: a port that compares by value, such
as a dataclass, still gets one registry per object. The entry goes with its service."""
_REGISTRIES_LOCK = threading.Lock()


def running_of(jobs: JobServicePort) -> Running:
    """The one registry of the jobs this server's ``model.build`` and ``analysis.topopt`` start over ``jobs``, its
    job service, so a build supersedes a topology run and each body follows the other's. A service that can't be
    referred to weakly gets a registry of its own."""
    key = id(jobs)
    with _REGISTRIES_LOCK:
        held = _REGISTRIES.get(key)
        if held is not None and held[0]() is jobs:
            return held[1]
        found = Running()

        def gone(ref: weakref.ref[JobServicePort]) -> None:
            # No lock: a collection may run this on the thread that holds it. A lost race leaves a dead entry
            # that the next lookup of the key replaces.
            if _REGISTRIES.get(key, (None,))[0] is ref:
                _REGISTRIES.pop(key, None)

        try:
            ref = weakref.ref(jobs, gone)
        except TypeError:  # a service that can't be referred to weakly
            return found
        _REGISTRIES[key] = (ref, found)
        return found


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


def _cancel(jobs: JobServicePort, job_id: str, work: Supersedable, by: Superseder) -> str | None:
    """Cancel ``job_id`` with ``by`` offered as the reason, and say what became of it: cancelled by this cancel,
    cancelled by another one first, or past its commit point. None when the cancel was refused or failed: the
    build is then not superseded."""

    def operation(service: JobService) -> JobOutcome:
        with work.superseding(by):
            return cancel_job(service, job_id)

    try:
        outcome = jobs.run(operation)
    except WaitTimedOut:  # the stop outlasted its wait: the work runs on, cancelled or to its own result
        return _STOPPING if work.superseded_by() == by else _STILL_RUNS
    except (JobError, JobServiceUnavailable):
        return None
    if not isinstance(outcome, Answered):
        return None
    status = outcome.handle.status
    if work.superseded_by() == by:
        return _CANCELLED
    if status is JobStatus.cancelled:
        return _ALREADY
    if status in _RUNNING:
        return None
    return f"was past its commit point, so the cancel didn't take and it ended {status.value}"


def _note(old: tuple[str, _Entry], by: Superseder, tool: str, what: str) -> Finding:
    job_id, entry = old
    message = (
        f"this {_KINDS[tool]} of {by.version} as job {by.job_id} supersedes the {_KINDS[entry.kind]} of "
        f"{entry.version} as job {job_id}, which {what}"
    )
    if entry.kind == TOPOPT:
        return info(RUN_SUPERSEDED, tool, message, subject=entry.version)
    return info(SUPERSEDED, tool, message, subject=entry.version)


def _status(jobs: JobServicePort, job_id: str) -> JobHandle | None:
    """The handle of the job ``job_id`` while it is queued or running, else None."""
    try:
        handle = jobs.run(lambda service: service.status(job_id))
    except (JobError, JobServiceUnavailable):  # its row is gone or unreadable: no job to follow
        return None
    return handle if handle.status in _RUNNING else None
