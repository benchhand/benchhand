# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``analysis.topopt`` tool body: a topology run on a built part, as a job of kind ``analysis/topopt``
(design-v8.7 §6 Topology optimisation, §14 M3.22; O25; bead bhn-ni4ib.23).

The body checks that the call names an open v8 project and a version it saved, which it resolves to its commit
once, then starts the job and answers ``pending`` with its handle: ``jobs.status`` follows it and ``jobs.result``
gives its kept result. The job runs :func:`~benchhand_core.topopt.run_topopt` on a thread of this process, on the
solver providers of the run's provider host, with the call's build job, commit and part as its source. The run holds
that build to its receipt and takes the part's load cases, by the ids the call names, and its material from the
version commit, never from the call (:mod:`~benchhand_core.topopt.source`). Its scratch is a temporary folder outside
the project, which it removes as it ends.

A run that publishes a field ends ``succeeded``: its payload names the field and the record in the new run folder of
``.benchhand/cache/topopt/``, by their project paths, the record, and the remodel loop's next action, which names
``model.build``: the field is a suggestion to model a part from by hand, and that part's own build, with its
``fea.strength`` and ``fea.stiffness``, is what judges it. Nothing here writes the record, a version, a ref, a build
or its ``checks.json``. Any other end is a failure report of the run's finding, such as ``build.evidence_missing``,
``topopt.material_missing`` or ``topopt.density_refused``. A cancel the job service accepts before the run publishes,
one after the density reply included, ends the job ``cancelled`` with no field: the run asks the work's commit point,
``ThreadWork.settle``, just before it publishes.

A run of the project's newest mainline version, as the job service launches it, cancels this server's running
topology runs of older mainline versions, and a ``model.build`` of a newer version cancels this one, through the registry the two share
(:mod:`~benchhand_core.tools.build_running`, bead bhn-nmsvn): the new call answers ``topopt.superseded`` for each,
and a cancelled run's failure report keeps a payload of its source and ``superseded_by``, with no field, so it is
never credited. A run of a version that wasn't the newest mainline one as it launched, such as a hotfix's, neither
supersedes nor is superseded. A start a later journal access confirmed registers as it launches too, and the next call
of either tool registers it.

A run with no job service refuses the call with ``topopt.job_unavailable``; a call with no provider host for the
project is ``provider.unselected``, and no job starts."""

from __future__ import annotations

import contextvars
import json
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.analysis.topopt_schema import AnalysisTopoptInput
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.jobs import JobStart, Refused, WorkLaunch, WorkSpec, start_job
from benchhand_core.middleware import (
    CallState,
    Envelope,
    JobServicePort,
    JobServiceUnavailable,
    ToolBody,
    ToolReport,
)
from benchhand_core.project.job import saved_commit
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.findings import HOST_SUBJECT, failure_finding
from benchhand_core.record.finding import error
from benchhand_core.tools.build_running import (
    Admitted,
    Running,
    SupersedableWork,
    Superseder,
    newest_mainline,
    running_of,
)
from benchhand_core.tools.jobs_tools import refused_envelope
from benchhand_core.tools.thread_work import WORK_FAILED, ThreadWork, start_thread
from benchhand_core.topopt import BuildSource, Cancel, TopoptOutcome, TopoptRequest, run_topopt

__all__ = ["JOB_KIND", "JOB_UNAVAILABLE", "NEXT_TOOL", "TOOL", "analysis_topopt_body"]

TOOL = "analysis.topopt"
JOB_KIND = "analysis/topopt"
JOB_UNAVAILABLE = "topopt.job_unavailable"
NEXT_TOOL = "model.build"
_PROJECT = "benchhand.toml"
_NO_PROJECT = "analysis.topopt runs in an open project, and this call names none"
_JOBS = "Call analysis.topopt on a surface that runs jobs, such as the MCP server."
_NEXT = (
    "The field is a suggestion, never a check: model the part by hand from it in its model.py, keeping the held, "
    "loaded and kept features, save a version, and build it, whose fea.strength and fea.stiffness judge the part."
)


class _Running(SupersedableWork):
    """The work of one topology job: ``request`` on the host's solver providers, reported to the job's own
    ``report``, for the call of ``version``. A newer version's job may supersede it (``SupersedableWork``)."""

    def __init__(
        self,
        host: ProviderHost,
        request: TopoptRequest,
        report: ToolReport,
        admitted: tuple[Opened, str, Running],
    ) -> None:
        self._host = host
        self._request = request
        self._opened, self._version, self._running = admitted
        self._report = report
        self._context = contextvars.copy_context()

    def launch(self, launch: WorkLaunch) -> ThreadWork:
        """Start the run and hand it to the registry, as the job service launches it, whether the call's own start
        or a later journal access confirmed it: the run is supersedable when its version is the newest mainline one
        now. The registry takes it without the lock the waiting call may hold (``Running.admitted``)."""
        supersedable = newest_mainline(self._opened, self._version)
        self._work = start_thread(
            launch, lambda work: lambda: self._context.run(self._run, work), "analysis-topopt-job"
        )
        self._running.admitted(
            Admitted(launch.job_id, self._opened.folder, self._version, self, supersedable)
        )
        return self._work

    def _run(self, work: ThreadWork) -> tuple[bytes | None, int]:
        """The job's output and exit status; the job's report is frozen however the run ends."""
        try:
            with self._host.admit(), tempfile.TemporaryDirectory(prefix="benchhand-topopt-") as scratch:
                stop = Cancel(asked=work.cancel.is_set, settle=work.settle)
                outcome: TopoptOutcome | ProviderFailure = run_topopt(
                    self._host, self._report, self._request, Path(scratch), stop
                )
        except ProviderFailure as failure:  # the host's admission refused: a changed file or a queued change
            outcome = failure
        finally:
            self._report.freeze()
        # Settled before the report is written, so no cancel is accepted after a report that names no newer job.
        reason = work.conclude()
        by = reason if isinstance(reason, Superseder) else None
        if isinstance(outcome, ProviderFailure):
            return self._failed(failure_finding(outcome, HOST_SUBJECT), by), WORK_FAILED
        if outcome.finding is not None or outcome.record is None:
            finding = outcome.finding or error("topopt.write_failed", TOOL, "the run published no field")
            return self._failed(finding, by), WORK_FAILED
        return json.dumps({"payload": self._payload(outcome), "findings": []}).encode(), 0

    def _failed(self, finding: Finding, by: Superseder | None) -> bytes:
        """The failure report of ``finding``; a run the newer job ``by`` superseded keeps a payload that names it."""
        if by is None:
            return json.dumps({"findings": [finding.to_wire()]}).encode()
        source = self._request.source
        payload = {
            "build_job": source.job_id,
            "version": self._version,
            "version_commit": source.version_commit,
            "part": source.part,
            "superseded_by": {"job_id": by.job_id, "version": by.version},
        }
        return json.dumps({"payload": payload, "findings": [finding.to_wire()]}).encode()

    def _payload(self, outcome: TopoptOutcome) -> dict[str, Any]:
        assert outcome.record is not None and outcome.field is not None and outcome.record_path is not None
        root = self._host.project_root
        source = self._request.source
        step = EnvelopeNextAction(tool=NEXT_TOOL, reason=_NEXT, needs_user=False)
        return {
            "build_job": source.job_id,
            "version": self._version,
            "version_commit": source.version_commit,
            "part": source.part,
            "field": outcome.field.relative_to(root).as_posix(),
            "record_path": outcome.record_path.relative_to(root).as_posix(),
            "record": outcome.record.model_dump(mode="json", by_alias=True, exclude_none=True),
            "next_action": step.model_dump(mode="json", exclude_none=True),
        }


def _job_unavailable(arguments: Mapping[str, Any]) -> Envelope:
    finding = error(
        JOB_UNAVAILABLE,
        TOOL,
        "A topology run runs only as a job, and this surface runs no jobs.",
        subject=TOOL,
        action=_JOBS,
    )
    step = EnvelopeNextAction(tool=TOOL, arguments=dict(arguments), reason=_JOBS, needs_user=True)
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason="the topology run needs a job, and no job service runs",
            next_actions=[step],
        )
    )


def _failed(finding: Finding) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _request(arguments: AnalysisTopoptInput, commit: str) -> TopoptRequest:
    return TopoptRequest(
        source=BuildSource(arguments.build_job, commit, arguments.part),
        cases=list(arguments.cases or ()),
        keep=list(arguments.keep or ()),
        size_mm=arguments.size_mm,
        volume_fraction=arguments.volume_fraction,
        filter_radius_mm=arguments.filter_radius_mm,
        max_iterations=arguments.max_iterations,
    )


def _started(
    call: CallState,
    opened: Opened,
    host: ProviderHost,
    request: TopoptRequest,
    over: tuple[JobServicePort, Running],
) -> Envelope:
    """Start the run. The registry takes each run as the job service launches it (``_Running.launch``), and this
    call registers them under its lock, the ones a later journal access launched since included, before and after
    its own start: a run of the newest mainline version as it launched then supersedes this server's topology runs
    of older mainline versions. A replay starts nothing, though it registers a run its first call's start left
    unconfirmed and a later access launched."""
    jobs, running = over
    with running.lock:
        notes = running.settle_admitted(jobs)
        envelope = _start(call, opened, host, request, (jobs, running))
        notes += running.settle_admitted(jobs)
        return envelope.model_copy(update={"findings": [*envelope.findings, *notes]}) if notes else envelope


def _start(
    call: CallState,
    opened: Opened,
    host: ProviderHost,
    request: TopoptRequest,
    over: tuple[JobServicePort, Running],
) -> Envelope:
    """The call's answer: ``pending`` with the job's handle, or why no job started."""
    assert call.arguments is not None and isinstance(call.input, AnalysisTopoptInput)
    jobs, running = over
    report = ToolReport(call.context)
    work = _Running(host, request, report, (opened, call.input.version, running))
    start = JobStart(
        tool=TOOL,
        arguments=call.arguments,
        spec=WorkSpec(kind=JOB_KIND, launcher=work.launch),
        finaliser=call.job_finaliser(report, success_report=True),
    )
    try:
        outcome = jobs.run(lambda service: start_job(service, start))
    except JobServiceUnavailable:
        return _job_unavailable(call.arguments)
    if isinstance(outcome, Refused):
        return refused_envelope(outcome)
    return build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))


def analysis_topopt_body(
    *,
    jobs: JobServicePort,
    host: ProviderHost | None,
    hosts: Callable[[Path], ProviderHost | None] | None = None,
) -> ToolBody:
    """The body of ``analysis.topopt`` over the run's job service ``jobs`` and provider host ``host``. A server whose
    session ``project.open`` bound after start has no host of the start: ``hosts`` gives the host of the bound
    project, made once. Its runs share the registry ``model.build`` keeps over ``jobs`` (``running_of``)."""
    running = running_of(jobs)

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, AnalysisTopoptInput):
            raise TypeError("analysis.topopt runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return _failed(error(NO_PROJECT, _PROJECT, _NO_PROJECT))
        opened = inspect_project(root)
        if not isinstance(opened, Opened):
            return _failed(opened.finding)
        found = host if host is not None or hosts is None else hosts(opened.folder)
        if found is None:
            message = "this run has no provider host, so no solver provider can mesh or optimise the part"
            return _failed(error("provider.unselected", TOOL, message, subject=TOOL))
        commit = saved_commit(opened, arguments.version)
        if isinstance(commit, Finding):
            return _failed(commit)
        return _started(call, opened, found, _request(arguments, commit), (jobs, running))

    return body
