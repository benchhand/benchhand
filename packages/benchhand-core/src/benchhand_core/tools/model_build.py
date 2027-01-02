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
its own start. A build of the project's newest mainline version then cancels this server's running builds of older
mainline versions, unless the call passes ``supersede: false``; a build started of a version that wasn't the newest
mainline one then, such as a hotfix, is never superseded. A cancelled one's payload names the new job and
version in ``superseded_by`` (:mod:`~benchhand_core.tools.build_running`, bead bhn-fv377). The payload's ``stages`` lists each stage's time, which the job's log
holds too, and ``jobs.status`` reports the stage running as the job's progress (bead bhn-u5t3d).

A run with no job service refuses the call with ``build.job_unavailable``; a run with no provider host builds
nothing and the job fails each part with the host's own ``provider.unselected``."""

from __future__ import annotations

import contextvars
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobHandle
from benchhand_contracts.models.model.build_schema import BuildInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.jobs import Refused, Replayed, WorkLaunch, start_job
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
from benchhand_core.tools.build_running import (
    Admitted,
    Builds,
    Running,
    SupersedableWork,
    Superseder,
    newest_mainline,
    running_of,
)
from benchhand_core.tools.jobs_tools import refused_envelope, uncredited_build
from benchhand_core.tools.ports import OPEN_BUILD_KEY_PREFIX
from benchhand_core.tools.thread_work import WORK_FAILED, ThreadWork, start_thread

__all__ = ["COALESCED", "JOB_UNAVAILABLE", "model_build_body"]

TOOL = "model.build"
JOB_UNAVAILABLE = "build.job_unavailable"
COALESCED = "build.coalesced"
_PROJECT = "benchhand.toml"
_NO_PROJECT = "model.build runs in an open project, and this call names none"
_JOBS = "Call model.build on a surface that runs jobs, such as the MCP server."


class _Building(SupersedableWork):
    """The work of one build job: ``arguments`` built in ``opened`` on the host's kernel providers, reported to the
    job's own ``report``."""

    def __init__(
        self,
        opened: Opened,
        arguments: BuildInput,
        host: ProviderHost | None,
        report: ToolReport,
        registry: tuple[Running, Builds] | None = None,
    ) -> None:
        self._opened = opened
        self._arguments = arguments
        self._host = host
        self._report = report
        self._registry = registry
        self._context = contextvars.copy_context()

    def launch(self, launch: WorkLaunch) -> ThreadWork:
        """Start the build and hand it to the registry, as the job service launches it, whether the call's own
        start or a later journal access confirmed it (bead bhn-3qs3w): supersedable when its version is the newest
        mainline one now and Open didn't start it. The registry takes it without the lock the waiting call may hold
        (``Running.admitted``)."""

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

        admitted = self._admitted(launch.job_id)
        self._work = start_thread(launch, run, "model-build-job", stop_allowance_s=STOP_ALLOWANCE_S)
        if admitted is not None:
            admitted[0].admitted(admitted[1])
        return self._work

    def _admitted(self, job_id: str) -> tuple[Running, Admitted] | None:
        """The registry and what it keeps of this build's job ``job_id``, decided as it launches; None for a build
        of a version this project didn't save, which no call follows."""
        if self._registry is None:
            return None
        running, builds = self._registry
        arguments = self._arguments
        from_open = (arguments.idempotency_key or "").startswith(OPEN_BUILD_KEY_PREFIX)
        supersedable = not from_open and newest_mainline(self._opened, arguments.version)
        sweeps = arguments.supersede is not False
        return running, Admitted(job_id, builds.folder, arguments.version, self, supersedable, builds, sweeps)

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
        # Settled before the report is written, so no cancel is accepted after a report that names no newer build.
        by = work.conclude()
        if isinstance(by, Superseder):
            payload["superseded_by"] = {"job_id": by.job_id, "version": by.version}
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
            fresh=bool(arguments.fresh),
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


def _builds_of(opened: Opened, arguments: BuildInput) -> Builds | None:
    """What the call builds, or None for a version this project didn't save, which the job refuses itself."""
    commit = saved_commit(opened, arguments.version)
    if not isinstance(commit, str):
        return None
    parts = tuple(arguments.parts) if arguments.parts else None
    kernel = None if arguments.kernel is None else arguments.kernel.value
    return Builds(opened.folder, commit, parts, kernel, bool(arguments.fresh))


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
    over: tuple[JobServicePort, Running],
) -> Envelope:
    """Start the build, or follow the one of the same inputs this server already runs (``Running``). A keyed call
    never follows: its key is checked and claimed by the start alone, so a key another build holds is refused with
    ``jobs.key_conflict``, and a fresh key names the job it started, which a retry under it replays. Nor does a call
    whose provider inputs changed since discovery follow: its own start refuses it, as any fresh call's would. The
    registry takes each build as the job service launches it, a start a later journal access confirmed included
    (bead bhn-3qs3w), and this call registers them under its lock before its lookup and after its start: one of the
    newest mainline version as it launched, that Open didn't start, is supersedable, and unless ``supersede: false``
    it supersedes this server's builds and topology runs of older ones
    (:mod:`~benchhand_core.tools.build_running`). A replay starts nothing."""
    jobs, running = over
    builds = _builds_of(opened, arguments)
    if builds is None:
        return _start(call, (opened, arguments), host, jobs)
    with running.lock:
        admitted = running.settle_admitted(jobs)
        found = running.running(builds, jobs) if _may_follow(arguments, host) else None
        if found is not None:
            return _with(_coalesced(arguments, found), admitted)
        envelope = _start(call, (opened, arguments), host, jobs, (running, builds))
        return _with(envelope, [*admitted, *running.settle_admitted(jobs)])


def _with(envelope: Envelope, notes: list[Finding]) -> Envelope:
    """``envelope`` with the supersession ``notes`` after its own findings."""
    return envelope.model_copy(update={"findings": [*envelope.findings, *notes]}) if notes else envelope


def _start(
    call: CallState,
    build_of: tuple[Opened, BuildInput],
    host: ProviderHost | None,
    jobs: JobServicePort,
    registry: tuple[Running, Builds] | None = None,
) -> Envelope:
    """The call's answer: ``pending`` with the job's handle, or why no job started. A job's work hands itself to
    ``registry`` as it launches."""
    opened, arguments = build_of
    assert call.arguments is not None  # the body runs only on validated arguments
    report = ToolReport(call.context)
    work = _Building(opened, arguments, host, report, registry)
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
    project, made once. A call for a build this body's server already runs follows that job (``Running``), in the
    registry ``analysis.topopt`` shares over ``jobs`` (``running_of``)."""
    running = running_of(jobs)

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
