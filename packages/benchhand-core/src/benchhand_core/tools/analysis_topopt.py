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


class _Running:
    """The work of one topology job: ``request`` on the host's solver providers, reported to the job's own
    ``report``, for the call of ``version``."""

    def __init__(self, host: ProviderHost, request: TopoptRequest, version: str, report: ToolReport) -> None:
        self._host = host
        self._request = request
        self._version = version
        self._report = report
        self._context = contextvars.copy_context()

    def launch(self, launch: WorkLaunch) -> ThreadWork:
        return start_thread(
            launch, lambda work: lambda: self._context.run(self._run, work), "analysis-topopt-job"
        )

    def _run(self, work: ThreadWork) -> tuple[bytes | None, int]:
        """The job's output and exit status; the job's report is frozen however the run ends."""
        try:
            with self._host.admit(), tempfile.TemporaryDirectory(prefix="benchhand-topopt-") as scratch:
                stop = Cancel(asked=work.cancel.is_set, settle=work.settle)
                outcome = run_topopt(self._host, self._report, self._request, Path(scratch), stop)
        except ProviderFailure as failure:  # the host's admission refused: a changed file or a queued change
            found = failure_finding(failure, HOST_SUBJECT)
            return json.dumps({"findings": [found.to_wire()]}).encode(), WORK_FAILED
        finally:
            self._report.freeze()
        if outcome.finding is not None or outcome.record is None:
            finding = outcome.finding or error("topopt.write_failed", TOOL, "the run published no field")
            return json.dumps({"findings": [finding.to_wire()]}).encode(), WORK_FAILED
        return json.dumps({"payload": self._payload(outcome), "findings": []}).encode(), 0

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


def _started(call: CallState, host: ProviderHost, request: TopoptRequest, jobs: JobServicePort) -> Envelope:
    assert call.arguments is not None and isinstance(call.input, AnalysisTopoptInput)
    report = ToolReport(call.context)
    work = _Running(host, request, call.input.version, report)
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
    project, made once."""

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
        return _started(call, found, _request(arguments, commit), jobs)

    return body
