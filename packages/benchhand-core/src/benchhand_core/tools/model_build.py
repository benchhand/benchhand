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

A run with no job service refuses the call with ``build.job_unavailable``; a run with no provider host builds
nothing and the job fails each part with the host's own ``provider.unselected``."""

from __future__ import annotations

import contextvars
import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.model.build_schema import BuildInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.jobs import Refused, Replayed, WorkLaunch, start_job
from benchhand_core.jobs.paths import RECEIPT_FILE
from benchhand_core.kernel.attach import ATTACH_STOPPED, FAILED, attach
from benchhand_core.kernel.build_job import BuildCall, BuildDone, HostKernel, build_version
from benchhand_core.kernel.build_stage import STOP_ALLOWANCE_S
from benchhand_core.kernel.drift_base import drift_of
from benchhand_core.kernel.fea_stage import HostSolver
from benchhand_core.kernel.jobs import parent_start
from benchhand_core.kernel.plate_stage import Plates
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.sheet_stage import Sheets
from benchhand_core.middleware import (
    CallState,
    Envelope,
    JobServicePort,
    JobServiceUnavailable,
    ToolBody,
    ToolReport,
)
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.sheet import SheetPlugin
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.providers import ProviderHost
from benchhand_core.record.finding import error
from benchhand_core.tools.jobs_tools import refused_envelope, uncredited_build
from benchhand_core.tools.thread_work import WORK_FAILED, ThreadWork, start_thread

__all__ = ["JOB_UNAVAILABLE", "model_build_body"]

TOOL = "model.build"
JOB_UNAVAILABLE = "build.job_unavailable"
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
        return start_thread(
            launch,
            lambda work: lambda: self._context.run(self._run, work, launch.job_id),
            "model-build-job",
            stop_allowance_s=STOP_ALLOWANCE_S,
        )

    def _run(self, work: ThreadWork, job_id: str) -> tuple[bytes | None, int]:
        """The job's output and exit status; the job's report is frozen however the build ends."""
        try:
            done = self._build(work, job_id)
        finally:
            self._report.freeze()
        if isinstance(done, Finding):
            return _report({"findings": [done.to_wire()]}), WORK_FAILED
        done, refused = self._attach(done, work.cancel.is_set())
        findings = [each.to_wire() for each in (*done.errors, *done.findings)]
        if done.failed or refused:
            return _report({"payload": done.payload(), "findings": findings}), WORK_FAILED
        return _report({"payload": done.payload(), "findings": findings}), 0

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

    def _build(self, work: ThreadWork, job_id: str) -> BuildDone | Finding:
        if self._host is None:
            message = "this run has no provider host, so no kernel provider can build the parts"
            return error("provider.unselected", TOOL, message, subject=TOOL)
        kernel = HostKernel(self._host, self._report, work.cancel.is_set)
        arguments = self._arguments
        call = BuildCall(
            arguments.version,
            job_id,
            list(arguments.parts) if arguments.parts else None,
            work.cancel.is_set,
            kernel=arguments.kernel,
            settle=work.settle,
            document=kernel,
            processes=Processes(ProcessRegistry.of(FdmPlugin(), SheetPlugin()), kernel),
            dynamics=kernel,
            drift=drift_of(self._opened, kernel, work.cancel.is_set),
            sheets=Sheets(kernel),
            plates=Plates(kernel),
        )
        return build_version(self._opened, kernel, call, self._host, HostSolver(kernel))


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


def _started(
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
    project, made once."""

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
        return _started(call, opened, arguments, found, jobs)

    return body
