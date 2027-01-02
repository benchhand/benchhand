# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``model.build`` tool body: a saved version built as a job of kind ``model/build`` (design-v8.7 §5 Build;
M3.7, bead bhn-ni4ib.8).

The body checks that the call names an open v8 project (``project.inspect_project``, which writes nothing), then
starts the parent build job through :func:`~benchhand_core.kernel.jobs.parent_start`, never through ``jobs.start``,
and answers ``pending`` with its handle: ``jobs.status`` follows it and ``jobs.result`` gives its kept result. A
call whose idempotency key replays a succeeded build answers its handle only while the build's job directory holds
its evidence, as ``jobs.status`` checks it, else ``error`` with ``build.evidence_missing``. The
job runs :func:`~benchhand_core.kernel.build_job.build_version` on a thread of this process, with the kernel
providers of the run's provider host, and reports the files it opens to its own ``ToolReport``, which it freezes as
it ends, so the chain's finaliser stamps the job's result from it once (spec 011, FR-062).

The job's output is a success report, the ``BuildPayload`` with the build's warnings, when every part built and, for
a version with an assembly, its assembly, viewer and report, and a build of every part attached. A part that failed,
was cancelled or wasn't run makes it a failure
report: the same payload with an error per part that says why. A build stopped before any part was asked, such as
``build.version_unknown``, is a failure report of that finding alone. A cancel the job service accepts stops the
build before its next kernel stage, and cancels the request of the stage in flight; the stop waits for that request
beyond the service's grace, up to ``kernel.build_stage.STOP_ALLOWANCE_S``, the provider's cancel grace and its
group's kill, so a cancel of a provider that ignores the protocol's cancel still ends ``cancelled``.

Once the build of every part ends, and unless the job accepted a cancel, the job attaches it
(:func:`~benchhand_core.kernel.attach.attach`, design-v8.7 §5 Attach) and the payload's ``attach`` says where it
went; a refused attach, such as ``build.wrong_version``, fails the job with that error. A build attach records as
failed, under ``build-failed/``, fails the job too: its failure report keeps the payload with that ``attach`` and
the findings that say why, such as ``output.missing``, so a build whose ``outputs_present`` isn't ``pass`` is never
a succeeded job, and a call under the same key runs again. A build of some parts is never attached, and keeps the
job's own status. A build of every part that a stop of its job left unattached, as a service's close terminates a
job past its commit gate, fails the job with ``build.attach_stopped``, so the next open's key starts it again
rather than replay it.

A call for the same version commit, parts and kernel as a build this body started that is still queued or running,
one a ``project.open`` started included, starts nothing: it answers that job's handle, ``pending``, with the info
finding ``build.coalesced`` (bead bhn-2folh). A call with an idempotency key never follows: the key is claimed by
its own start. The payload's ``stages`` lists each stage's time, which the job's log
holds too, and ``jobs.status`` reports the stage running as the job's progress (bead bhn-u5t3d).

A run with no job service refuses the call with ``build.job_unavailable``; a run with no provider host builds
nothing and the job fails each part with the host's own ``provider.unselected``."""

from __future__ import annotations

import contextvars
import json
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_contracts.models.model.build_schema import BuildInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.jobs import Refused, Replayed, WorkLaunch, start_job
from benchhand_core.jobs.errors import JobError
from benchhand_core.jobs.paths import RECEIPT_FILE
from benchhand_core.jobs.provisional import PROVISIONAL
from benchhand_core.kernel.attach import ATTACH_STOPPED, FAILED, attach
from benchhand_core.kernel.build_job import BuildCall, BuildDone, HostKernel, build_version
from benchhand_core.kernel.build_stage import STOP_ALLOWANCE_S
from benchhand_core.kernel.drift_base import drift_of
from benchhand_core.kernel.fea_stage import HostSolver
from benchhand_core.kernel.jobs import parent_start
from benchhand_core.kernel.plate_stage import Plates
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.sheet_stage import Sheets
from benchhand_core.kernel.stage_times import StageClock
from benchhand_core.middleware import (
    CallState,
    Envelope,
    JobServicePort,
    JobServiceUnavailable,
    ToolBody,
    ToolReport,
)
from benchhand_core.process.shipped import shipped_processes
from benchhand_core.project.job import saved_commit
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.providers import ProviderHost
from benchhand_core.record.finding import error, info
from benchhand_core.tools.jobs_tools import refused_envelope, uncredited_build
from benchhand_core.tools.thread_work import WORK_FAILED, ThreadWork, start_thread

__all__ = ["COALESCED", "JOB_UNAVAILABLE", "model_build_body"]

TOOL = "model.build"
JOB_UNAVAILABLE = "build.job_unavailable"
COALESCED = "build.coalesced"
_RUNNING = frozenset({JobStatus.queued, JobStatus.running})
_PROJECT = "benchhand.toml"
_NO_PROJECT = "model.build runs in an open project, and this call names none"
_JOBS = "Call model.build on a surface that runs jobs, such as the MCP server."


class _Building:
    """The work of one build job: ``arguments`` built in ``opened`` on the host's kernel providers, reported to the
    job's own ``report``."""

    def __init__(
        self, opened: Opened, arguments: BuildInput, host: ProviderHost | None, report: ToolReport
    ) -> None:
        self._opened = opened
        self._arguments = arguments
        self._host = host
        self._report = report
        self._context = contextvars.copy_context()

    def launch(self, launch: WorkLaunch) -> ThreadWork:
        def run(work: ThreadWork) -> Callable[[], tuple[bytes | None, int]]:
            # The job's log, as the service opened it, kept open past the launch: never reopened by its path.
            log = os.dup(launch.log.file.fileno())
            clock = StageClock(
                log,
                max_bytes=launch.log.max_bytes,
                progress=work.report_progress,
                found=partial(PROVISIONAL.keep, launch.job_id),
            )
            return lambda: self._context.run(self._timed_run, work, (launch.job_id, clock))

        return start_thread(launch, run, "model-build-job", stop_allowance_s=STOP_ALLOWANCE_S)

    def _timed_run(self, work: ThreadWork, timed: tuple[str, StageClock]) -> tuple[bytes | None, int]:
        """``_run``, with the clock's log closed however it ends."""
        try:
            return self._run(work, timed)
        finally:
            timed[1].close()

    def _run(self, work: ThreadWork, timed: tuple[str, StageClock]) -> tuple[bytes | None, int]:
        """The job's output and exit status; the job's report is frozen however the build ends. The payload lists
        each stage's time on ``timed``'s clock, which also writes them to the job's log (bead bhn-u5t3d)."""
        job_id, clock = timed
        try:
            done = self._build(work, job_id, clock)
        finally:
            self._report.freeze()
        if isinstance(done, Finding):
            return _report({"findings": [done.to_wire()]}), WORK_FAILED
        with clock.stage("attach") as attaching:
            if self._arguments.parts:  # a build of some parts is never attached, so the stage did nothing
                attaching.skip()
            done, refused = self._attach(done, work.cancel.is_set())
            ended = (done, refused)
            # the findings and refusal of the receipt and the attach, as the attach stage ends (bead bhn-8uino)
            clock.watch(lambda: (*ended[0].errors, *ended[0].findings), lambda: ended[0].failed or ended[1])
        findings = [each.to_wire() for each in (*done.errors, *done.findings)]
        payload = {**done.payload(), "stages": [each.to_wire() for each in clock.times()]}
        if done.failed or refused:
            return _report({"payload": payload, "findings": findings}), WORK_FAILED
        return _report({"payload": payload, "findings": findings}), 0

    def _attach(self, done: BuildDone, cancelled: bool) -> tuple[BuildDone, bool]:
        """``done`` with its attach, for a build of every part (design-v8.7 §5 Attach), and whether the attach
        refused, as on ``build.wrong_version``: a refusal is one more error of the job. A build of some parts is
        never attached."""
        if self._arguments.parts:
            return done, False
        attached = attach(self._opened, done, cancelled=cancelled)
        if attached is None:
            if done.failed:
                return done, False
            # PR #1381 delta review (P0): a whole build the job was stopped before attaching, as a service's close
            # terminates a settled job, is never a succeeded job that a key replays: the job fails
            message = (
                f"the job was stopped after {done.job.version} was built and before it was attached, so nothing "
                "names the build and the version stays queued; build it again"
            )
            stopped = error(ATTACH_STOPPED, RECEIPT_FILE, message, subject=done.job.version)
            return replace(done, errors=(*done.errors, stopped)), True
        if isinstance(attached, Finding):
            return replace(done, errors=(*done.errors, attached)), True
        findings = (*done.findings, *attached.findings)
        return replace(done, attach=attached.payload(), findings=findings), attached.outcome == FAILED

    def _build(self, work: ThreadWork, job_id: str, clock: StageClock) -> BuildDone | Finding:
        if self._host is None:
            message = "this run has no provider host, so no kernel provider can build the parts"
            return error("provider.unselected", TOOL, message, subject=TOOL)
        kernel = HostKernel(self._host, self._report, work.cancel.is_set)
        kernel.stages = clock
        arguments = self._arguments
        call = BuildCall(
            arguments.version,
            job_id,
            list(arguments.parts) if arguments.parts else None,
            work.cancel.is_set,
            kernel=arguments.kernel,
            settle=work.settle,
            document=kernel,
            processes=Processes(shipped_processes(), kernel),
            dynamics=kernel,
            drift=drift_of(self._opened, kernel, work.cancel.is_set),
            sheets=Sheets(kernel),
            plates=Plates(kernel),
            stages=clock,
        )
        try:
            return build_version(self._opened, kernel, call, self._host, HostSolver(kernel))
        finally:
            kernel.release_kept()  # the providers this build held up between its requests (bead bhn-32rvi)


def _report(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value).encode()


def _job_unavailable(arguments: Mapping[str, Any]) -> Envelope:
    finding = error(
        JOB_UNAVAILABLE,
        TOOL,
        "A build runs only as a job, and this surface runs no jobs.",
        subject=TOOL,
        action=_JOBS,
    )
    step = EnvelopeNextAction(tool=TOOL, arguments=dict(arguments), reason=_JOBS, needs_user=True)
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason="the build needs a job, and no job service runs",
            next_actions=[step],
        )
    )


@dataclass(frozen=True)
class _Builds:
    """What a build builds, as far as two builds of it would differ: the project's folder, the commit of the
    version, the parts asked in their order, None for every part, and the kernel asked."""

    folder: Path
    version_commit: str
    parts: tuple[str, ...] | None
    kernel: str | None


class _Running:
    """The build jobs this server's ``model.build`` started, by what each builds, while it may still run (bead
    bhn-2folh). ``lock`` is held from the lookup to the start, so two calls for the same build, such as the agent's
    and the one a ``project.open`` started, start one job. Each lookup drops every job it finds ended, not only
    the one it asks for, so this holds only the builds that may still run and the one just started."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self._jobs: dict[_Builds, str] = {}

    def running(self, builds: _Builds, jobs: JobServicePort) -> JobHandle | None:
        """The handle of the job that builds ``builds`` while it is queued or running, else None."""
        found = None
        for each, job_id in list(self._jobs.items()):
            handle = _status(jobs, job_id)
            if handle is None:
                del self._jobs[each]
            elif each == builds:
                found = handle
        return found

    def started(self, builds: _Builds, handle: JobHandle) -> None:
        """Keep the job of ``handle`` as the one that builds ``builds`` while it is queued or running."""
        if handle.status in _RUNNING:
            self._jobs[builds] = handle.job_id


def _status(jobs: JobServicePort, job_id: str) -> JobHandle | None:
    """The handle of the job ``job_id`` while it is queued or running, else None."""
    try:
        handle = jobs.run(lambda service: service.status(job_id))
    except (JobError, JobServiceUnavailable):  # its row is gone or unreadable: no job to follow
        return None
    return handle if handle.status in _RUNNING else None


def _builds_of(opened: Opened, arguments: BuildInput) -> _Builds | None:
    """What the call builds, or None for a version this project didn't save, which the job refuses itself."""
    commit = saved_commit(opened, arguments.version)
    if not isinstance(commit, str):
        return None
    parts = tuple(arguments.parts) if arguments.parts else None
    kernel = None if arguments.kernel is None else arguments.kernel.value
    return _Builds(opened.folder, commit, parts, kernel)


def _coalesced(arguments: BuildInput, handle: JobHandle) -> Envelope:
    """The ``pending`` answer of a call that follows the build already running ``handle``'s job."""
    message = (
        f"a build of {arguments.version} with the same parts and kernel already runs as job {handle.job_id}, "
        "so this call started none and follows that job: jobs.status and jobs.result answer for it"
    )
    note = info(COALESCED, TOOL, message, subject=arguments.version)
    return build(ResultParts(status=EnvelopeStatus.pending, job=handle, findings=[note]))


def _may_follow(arguments: BuildInput, host: ProviderHost | None) -> bool:
    """Whether the call may follow a running build of its inputs: it has no idempotency key, and the settings and
    manifest files the host's discovery read still hold (``ProviderHost.check_inputs``)."""
    if arguments.idempotency_key is not None:
        return False
    return host is None or host.check_inputs() is None


def _started(
    call: CallState,
    opened: Opened,
    arguments: BuildInput,
    host: ProviderHost | None,
    over: tuple[JobServicePort, _Running],
) -> Envelope:
    """Start the build, or follow the one of the same inputs this server already runs (``_Running``). A keyed call
    never follows: its key is checked and claimed by the start alone, so a key another build holds is refused with
    ``jobs.key_conflict``, and a fresh key names the job it started, which a retry under it replays. Nor does a call
    whose provider inputs changed since discovery follow: its own start refuses it, as any fresh call's would."""
    jobs, running = over
    builds = _builds_of(opened, arguments)
    if builds is None:
        return _start(call, opened, arguments, host, jobs)
    with running.lock:
        found = running.running(builds, jobs) if _may_follow(arguments, host) else None
        if found is not None:
            return _coalesced(arguments, found)
        envelope = _start(call, opened, arguments, host, jobs)
        if envelope.status is EnvelopeStatus.pending and envelope.job is not None:
            running.started(builds, envelope.job)
        return envelope


def _start(
    call: CallState, opened: Opened, arguments: BuildInput, host: ProviderHost | None, jobs: JobServicePort
) -> Envelope:
    assert call.arguments is not None  # the body runs only on validated arguments
    report = ToolReport(call.context)
    work = _Building(opened, arguments, host, report)
    start = parent_start(
        call.arguments, work.launch, finaliser=call.job_finaliser(report, success_report=True)
    )
    try:
        outcome = jobs.run(lambda service: start_job(service, start))
    except JobServiceUnavailable:
        return _job_unavailable(call.arguments)
    if isinstance(outcome, Refused):
        return refused_envelope(outcome)
    if isinstance(outcome, Replayed):  # a succeeded build the key started is credited only from its evidence
        uncredited = uncredited_build(call, jobs, outcome.handle, None)
        if uncredited is not None:
            return uncredited
    return build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))


def model_build_body(
    *,
    jobs: JobServicePort,
    host: ProviderHost | None,
    hosts: Callable[[Path], ProviderHost | None] | None = None,
) -> ToolBody:
    """The body of ``model.build`` over the run's job service ``jobs`` and provider host ``host``. A server whose
    session ``project.open`` bound after start has no host of the start: ``hosts`` gives the host of the bound
    project, made once. A call for a build this body's server already runs follows that job (``_Running``)."""
    running = _Running()

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, BuildInput):
            raise TypeError("model.build runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return build(
                ResultParts(status=EnvelopeStatus.error, findings=[error(NO_PROJECT, _PROJECT, _NO_PROJECT)])
            )
        opened = inspect_project(root)
        if not isinstance(opened, Opened):
            return build(ResultParts(status=EnvelopeStatus.error, findings=[opened.finding]))
        found = host if host is not None or hosts is None else hosts(opened.folder)
        return _started(call, opened, arguments, found, (jobs, running))

    return body
