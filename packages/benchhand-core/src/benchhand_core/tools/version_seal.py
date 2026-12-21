# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.seal`` tool body (spec 003, FR-050 to FR-053, FR-060; data-model.md "`version.seal`"; plan-review C6;
bead bhn-mol-9jv.4).

The chain's policy step has passed the stage check for class ``seal`` before the body runs (spec 011, FR-039, FR-023),
so a stage refusal never reaches it. The body runs ``storage.seal.seal`` in the call's project, and chooses where
before any work (spec 011, FR-011): ``storage.seal.estimate`` reads the latest eligible staged build's ``build.json``
and the record's file names and sizes, never their content, and ``seconds`` turns that into the seal's time by the
plan's performance estimate (plan.md, "Performance Goals": about 2 s for 1,300 files and 100 MB, and 6 s for each
further GB). A build that records no ``output_bytes`` is not known and counts as over. An estimate that can't read the
build or the record seals in the call, whose own policy and walk then refuse what is wrong. The ``build.json`` files
the estimate read are reported to the call's own report, so the stamp of a ``pending`` answer names the build that
sent the call to a job (FR-051).

- At or under ``THRESHOLD_SECONDS`` (30 s), a call with no ``idempotency_key`` seals in the call.
- Over it, or with a key, the seal runs as its own job of kind ``version/seal``, started from this body under this
  tool's descriptor, never through ``jobs.start`` (spec 004, FR-048), and the call answers ``pending``. A keyed seal
  always goes through the job service, as only its journal keeps a key: so the same key replays the job it started
  and a key that another job's inputs hold is refused, by spec 004's rules (FR-021, FR-022), and a key without a
  journal is refused (FR-025). This is spec 003 FR-050's rule (note of 2026-12-21). A run with no job service
  refuses a seal that needs one with ``version.job_unavailable``, rather than run it in the call; its next action
  repeats the call's arguments, the key included (spec 004, FR-025).

The job runs the seal on a thread of this process and reports each file it reads to the job's own ``ToolReport``,
which it freezes as it ends, so the chain's finaliser stamps the job's result from it, once (spec 011, FR-062). Its
output is a success report, the payload with the seal's findings, so a job's success keeps its warnings; a refused
seal is a failure report of its findings. Cancelling the job stops a seal before its commit point only: the seal
asks the work's ``settle`` immediately before its publishing rename, which the job service's acceptance of a cancel
excludes, so a cancel accepted first stops the seal there, and one that comes after leaves the job its own result,
which a retry with its key replays.

Every file the seal reads is reported with the sha256 of the bytes it read (FR-051), as it reads them:
``design/product.yaml`` as the policy read it, the ``build.json`` of each staged build and the managed files that
recovery's plan read before it acts, the ``build.json`` of every completed staged build as the seal lists them (they
select the candidate, decide which entry wins when two builds list the same kind and subject, and give the cleanup
fields), the managed files the seal compares to choose which to restore, each record file, each output of the
staged build and its ``build.json``, and each staged result's manifest and the files of it the carry-forward judgement
hashed, so a staged build the seal's cleanup removes is reported while it stands. The stamp names the files that can
change the result (spec 003, FR-051, scope note of 2026-12-21). Two reads are left out of it: the seal's final
``snapshot()`` read, whose mismatch refuses with ``version.record_changed`` (the record files that decided it were
stamped at step 4), and the label-claim files and version manifests that only decide a label collision or a build's
eligibility. The ``staged_results`` rows the carry-forward judgement looked up and found, which decide the published
manifest's ``carried`` list, are no files: each is reported to the call's report as a state row, by its table and
key with the sha256 of the columns read, and the stamp names it in ``state_rows`` (spec 011, FR-049).
The seal calls no provider. A sealed version is ``ok`` with the ``VersionSealPayload`` and the seal's
warnings and infos. A refusal is an envelope with no payload (FR-052): one of a precondition the user resolves (off the
main line, no main line recorded, a label collision, the project lock held, no staged build to seal) is ``refused``
with its first finding's message as the reason and its action as the next action; any other, such as
``version.record_changed``, is ``error`` with its findings, the first actionable one first. A call with no project is
an ``error``."""

from __future__ import annotations

import contextvars
import json
import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.version.seal_schema import VersionSealInput, VersionSealPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.order import order_findings
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.jobs import JobStart, Refused, WorkLaunch, WorkSpec, start_job
from benchhand_core.middleware import CallState, Envelope, JobServiceUnavailable, ToolBody, ToolReport
from benchhand_core.record import documents
from benchhand_core.record.finding import Severity, error
from benchhand_core.storage.carry import StateRow
from benchhand_core.storage.git import MAIN_LINE_UNSET, NOT_MAIN_LINE
from benchhand_core.storage.labels import LABEL_COLLISION
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import BUSY
from benchhand_core.storage.seal import (
    NO_STAGED_BUILD,
    SealEstimate,
    SealOutcome,
    SealRefused,
    estimate,
    seal,
)
from benchhand_core.storage.staging import StagingError
from benchhand_core.tools.ports import JobServicePort
from benchhand_core.tools.thread_work import WORK_FAILED, ThreadWork, start_thread
from benchhand_core.tools.version_reads import refusal, report_reads

__all__ = [
    "JOB_KIND",
    "JOB_UNAVAILABLE",
    "THRESHOLD_SECONDS",
    "TOOL",
    "envelope_of",
    "seconds",
    "version_seal_body",
]

TOOL = "version.seal"
JOB_KIND = "version/seal"
JOB_UNAVAILABLE = "version.job_unavailable"

THRESHOLD_SECONDS = 30.0
"""Spec 011's long-call threshold (FR-011): over it a ``sync-or-job`` tool answers ``pending``."""
SECONDS_PER_FILE = 2.0 / 1300
"""The estimate's time per record file: 2 s for about 1,300 files (plan.md, "Performance Goals")."""
SECONDS_PER_BYTE = 6.0 / 1_000_000_000
"""The estimate's time per byte of the record and the build's outputs: 6 s per GB (plan.md, "Performance Goals")."""

_NO_PROJECT = "the call names no project, so there is nothing to seal"
_REFUSED = frozenset({NOT_MAIN_LINE, MAIN_LINE_UNSET, LABEL_COLLISION, BUSY, NO_STAGED_BUILD})
_JOBS = "Call version.seal on a surface that runs jobs, such as the MCP server."


def seconds(found: SealEstimate) -> float:
    """The estimated time of the seal `found` describes: none with no build to seal, unbounded when the build
    records no output size."""
    if not found.build:
        return 0.0
    if found.output_bytes is None:
        return math.inf
    return (
        found.record_files * SECONDS_PER_FILE + (found.record_bytes + found.output_bytes) * SECONDS_PER_BYTE
    )


def _in_call(layout: ProjectLayout, report: ToolReport) -> bool:
    try:
        found = estimate(layout, _reporter(report))
    except (OSError, StagingError):
        return True  # the seal's own policy and walk refuse what the estimate couldn't read or refused
    return seconds(found) <= THRESHOLD_SECONDS


def envelope_of(outcome: SealOutcome | SealRefused) -> Envelope:
    """The envelope of a seal's outcome, as the module describes."""
    if isinstance(outcome, SealRefused):
        return refusal(TOOL, outcome.findings, _REFUSED)
    payload = VersionSealPayload.model_validate(
        {
            "version": outcome.version,
            "path": outcome.path,
            "manifest_sha256": outcome.manifest_sha256,
            "build_digest": outcome.build_digest,
            "carried": [entry.model_dump(mode="json") for entry in outcome.carried],
            "not_carried": [
                entry.model_dump(mode="json", exclude_none=True) for entry in outcome.not_carried
            ],
            "managed_files_restored": list(outcome.managed_files_restored),
            "staging_removed": list(outcome.staging_removed),
            "staging_retained_bytes": outcome.staging_retained_bytes,
            "recovered": None if outcome.recovered is None else outcome.recovered.model_dump(mode="json"),
        }
    )
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            findings=order_findings(list(outcome.findings)),
            payload=payload.model_dump(mode="json", by_alias=True, exclude_none=True),
        )
    )


def _reporter(report: ToolReport) -> Callable[[Mapping[str, str]], None]:
    return lambda reads: report_reads(report, reads)


def _row_reporter(report: ToolReport) -> Callable[[Sequence[StateRow]], None]:
    def rows(found: Sequence[StateRow]) -> None:
        for row in found:
            report.state_row(row.table, row.key, row.sha256)

    return rows


def _job_unavailable(arguments: Mapping[str, Any]) -> Envelope:
    finding = Finding.model_validate(
        {
            "code": JOB_UNAVAILABLE,
            "severity": Severity.error,
            "subject": TOOL,
            "message": "This seal runs only as a job, as it is keyed or too large to answer in the call, and this "
            "surface runs no jobs.",
            "action": _JOBS,
        }
    )
    step = EnvelopeNextAction(tool=TOOL, arguments=dict(arguments), reason=_JOBS, needs_user=True)
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason="the seal needs a job, and no job service runs",
            next_actions=[step],
        )
    )


class _Sealing:
    """The work of one seal job: the seal of `layout`, reported to the job's own `report`."""

    def __init__(self, layout: ProjectLayout, report: ToolReport) -> None:
        self._layout = layout
        self._report = report
        self._context = contextvars.copy_context()

    def launch(self, launch: WorkLaunch) -> ThreadWork:
        return start_thread(
            launch, lambda work: lambda: self._context.run(self._run, work), "version-seal-job"
        )

    def _run(self, work: ThreadWork) -> tuple[bytes | None, int]:
        """The job's output and exit status; the job's report is frozen however the seal ends."""
        try:
            outcome = seal(
                self._layout,
                cancelled=work.cancel.is_set,
                settle=work.settle,
                reads=_reporter(self._report),
                rows=_row_reporter(self._report),
            )
            wire = envelope_of(outcome).to_wire()
        finally:
            self._report.freeze()
        if wire["status"] == EnvelopeStatus.ok.value:
            return json.dumps({"payload": wire["payload"], "findings": wire.get("findings", [])}).encode(), 0
        return json.dumps({"findings": wire["findings"]}).encode(), WORK_FAILED


def _started(call: CallState, layout: ProjectLayout, jobs: JobServicePort) -> Envelope:
    assert call.arguments is not None  # the body runs only on validated arguments
    report = ToolReport(call.context)
    work = _Sealing(layout, report)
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
        reason = outcome.finding.message if outcome.status is EnvelopeStatus.refused else None
        return build(
            ResultParts(
                status=outcome.status,
                findings=[outcome.finding],
                reason=reason,
                next_actions=list(outcome.next_actions),
            )
        )
    return build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))


def version_seal_body(*, jobs: JobServicePort) -> ToolBody:
    """The body of ``version.seal`` over the run's job service `jobs`."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, VersionSealInput):
            raise TypeError("version.seal runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return build(
                ResultParts(
                    status=EnvelopeStatus.error,
                    findings=[error(NO_PROJECT, documents.PRODUCT.path, _NO_PROJECT)],
                )
            )
        layout = ProjectLayout(root)
        if arguments.idempotency_key is None and _in_call(layout, call.report):
            return envelope_of(seal(layout, reads=_reporter(call.report), rows=_row_reporter(call.report)))
        return _started(call, layout, jobs)

    return body
