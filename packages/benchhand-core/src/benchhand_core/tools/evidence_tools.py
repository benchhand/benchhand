# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``evidence.assess`` and ``evidence.digest`` tool bodies (spec 007, FR-028, FR-044, FR-045; bead bhn-f9nh).

Both resolve the one sealed version they work on before any other work: the ``version`` the call names, or the
latest sealed version. A sealed version is one a seal published (``published_labels``): a label only an empty or
unsealed folder reserves is none. Each refusal is an envelope with a named finding and a next action, and carries
no digest:

- no sealed version: ``refused``, ``evidence.no_version``; next action, seal a version;
- a label with two seals: ``refused``, spec 003's ``version.label_collision`` naming both; next action, remove the
  losing claim;
- a ``version`` no published label holds: ``error``, ``evidence.version_unknown``, a finding on the argument
  ``/version``; next action, name a sealed version;
- a version that doesn't read as built, or a record that doesn't read: ``error``, with the reader's findings; next
  action, fix the named findings;
- a digest that can't form: ``error``, ``evidence.digest_unavailable``, after the findings that stopped it, a packet
  refused, carried or not, among them; next action, fix the named findings. ``evidence.assess`` then keeps its
  assessment as the payload, whose acceptance is refused with its reason and holds no digest.

The assessment runs on the record and the sealed version as they stand in the working tree, with the shipped
guideline sets not read, as the recheck stamp does, and the sealed history under ``hw/`` never read (the
record-migration flag doesn't reach a tool body yet). It changes nothing.

``evidence.assess`` runs in the call, or, for a version whose manifest lists over ``evidence.job_threshold_packets``
(default 200) packets or ``evidence.job_threshold_bytes`` (default 256 MiB) of declared bytes (the files its manifest
and each carried check bundle's manifest list), as a job that the call answers ``pending`` (``evidence_job``). The
version is resolved once, before the path is chosen, and both paths assess it.

Every file the call read is reported to the chain (FR-045): the record's, the packet manifests and payloads and the
ledger, which the readers open through ``storage.inside``, and the shipped service-class table, under the ``package``
root, by the digest of the bytes its cached load parsed. A call that starts a job reports what it read to resolve the
job's inputs; the job's own stamp holds what the job read. An assessment in the call that read a file whose name a
stamp can't hold (a project path with a backslash, which a link can lead to) is refused with
``evidence.input_unstampable`` and credits nothing, as the job path refuses such a known input before the start and
any other such file as the job opens it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from benchhand_contracts import EvidenceAssessment, Finding
from benchhand_contracts.models.common.finding_schema import FindingArgument
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.evidence_assessment_schema import AcceptanceFormed, AcceptanceRefused
from benchhand_contracts.models.validation.tools_schema import (
    EvidenceAssessInput,
    EvidenceDigest,
    EvidenceDigestInput,
)

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.finding import Severity, argument
from benchhand_core.record.store import read_record
from benchhand_core.storage.labels import check_label_collisions, published_labels
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.tools.evidence_job import SYNC, JobPath, JobThresholds, choose_path, unstampable
from benchhand_core.tools.ports import JobServicePort, NoJobService
from benchhand_core.tools.reads import Reads

__all__ = [
    "ASSESS_TOOL",
    "DIGEST_TOOL",
    "DIGEST_UNAVAILABLE",
    "NO_VERSION",
    "VERSION_UNKNOWN",
    "evidence_assess_body",
    "evidence_digest_body",
]

ASSESS_TOOL = "evidence.assess"
DIGEST_TOOL = "evidence.digest"
NO_VERSION = "evidence.no_version"
VERSION_UNKNOWN = "evidence.version_unknown"
DIGEST_UNAVAILABLE = "evidence.digest_unavailable"

_SCHEMA = "https://benchhand.github.io/benchhand/contracts/validation/tools.schema.json"
_NO_PROJECT = "the call names no project, so there is no sealed version to read"
_NO_VERSION = "the project has no sealed version, so there is no evidence to assess"
_UNKNOWN = "no sealed version has this label"
_SEAL = "seal a version"
_REMOVE_CLAIM = "remove the losing claim"
_NAME_VERSION = "name a sealed version"
_FIX = "fix the named findings"
_OPEN = "open a project"


def _action(tool: str, reason: str, *, needs_user: bool = False) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=tool, arguments={}, reason=reason, needs_user=needs_user)


def _refused(findings: list[Finding], reason: str, action: EnvelopeNextAction) -> Envelope:
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=findings, reason=reason, next_actions=[action])
    )


def _failed(findings: list[Finding], action: EnvelopeNextAction, payload: object = None) -> Envelope:
    return build(
        ResultParts(status=EnvelopeStatus.error, findings=findings, payload=payload, next_actions=[action])
    )


def _subject_finding(code: str, subject: str, message: str, action: str) -> Finding:
    """A blocking finding about no file and no argument: it names its subject (spec 008, FR-043)."""
    fields = {
        "code": code,
        "severity": Severity.error,
        "subject": subject,
        "message": message,
        "action": action,
    }
    return Finding.model_validate(fields)


def _number(label: str) -> int:
    return int(label[1:])


@dataclass(frozen=True)
class _Tool:
    """What differs between the two tools: the name, the input contract and what each makes of the assessment."""

    name: str
    input_id: str
    make: Callable[[EvidenceAssessment], Envelope]
    job: bool = False


def _unknown_version(tool: _Tool, version: str) -> Envelope:
    where = FindingArgument(
        pointer="/version", schema_path=f"{_SCHEMA}#/$defs/{tool.input_id}/properties/version"
    )
    finding = argument(VERSION_UNKNOWN, where, "version", f"{version}: {_UNKNOWN}", action=_NAME_VERSION)
    return _failed([finding], _action(tool.name, _NAME_VERSION))


def _version(tool: _Tool, layout: ProjectLayout, named: str | None) -> str | Envelope:
    """The label to work on, resolved once: `named`, or the highest published label; or the refusal. A label only
    an empty or unsealed folder reserves is no sealed version."""
    labels = published_labels(layout)
    if named is not None and named not in labels:
        return _unknown_version(tool, named)
    if not labels:
        finding = _subject_finding(NO_VERSION, "version", _NO_VERSION, _SEAL)
        return _refused([finding], _NO_VERSION, _action("version.seal", _SEAL))
    label = named if named is not None else max(labels, key=_number)
    collided = [found for found in check_label_collisions(layout) if found.subject == label]
    if collided:
        reason = f"{label} has more than one seal"
        return _refused(collided, reason, _action("flow.guide", _REMOVE_CLAIM, needs_user=True))
    return label


def _blocking(findings: list[Finding]) -> list[Finding]:
    return [found for found in findings if found.severity is Severity.error]


def _assessed(tool: _Tool, call: CallState, label: str, today: date) -> Envelope:
    root = call.context.project_root
    assert root is not None  # the caller checked
    try:
        record = read_record(root).record()
        built = read_built_version(root, record, label, shipped_guidelines=None)
        assessment = assess(record, built, today)
    except (
        RecordError
    ) as failure:  # a record or a built version that doesn't read, or one past the size budget
        return _failed(failure.findings(), _action("record.validate", _FIX))
    return tool.make(assessment)


@dataclass(frozen=True)
class _Run:
    """What a call's answer is worked out from beside the call: the tool, its clock, job port and job thresholds,
    and its reads."""

    tool: _Tool
    today: Callable[[], date]
    jobs: JobServicePort
    thresholds: JobThresholds
    reads: Reads


def _path(run: _Run, call: CallState, label: str) -> JobPath:
    if not run.tool.job:
        return SYNC
    return choose_path(
        call, label, thresholds=run.thresholds, jobs=run.jobs, today=run.today, make=run.tool.make
    )


def _answer(run: _Run, call: CallState, root: Path, named: str | None) -> Envelope:
    """The call's answer: a refusal, the start of a job, or the assessment in the call. An assessment in the call that
    read a file a stamp can't name is refused, and credits nothing."""
    label = _version(run.tool, ProjectLayout(root), named)
    if isinstance(label, Envelope):
        return label
    chosen = _path(run, call, label)
    if chosen.envelope is not None:
        return chosen.envelope
    assessed = _assessed(run.tool, call, label, run.today())
    names = run.reads.unstampable()
    return unstampable(names) if names else assessed


def _body(
    tool: _Tool, today: Callable[[], date], jobs: JobServicePort, thresholds: JobThresholds
) -> ToolBody:
    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, EvidenceAssessInput | EvidenceDigestInput):
            raise TypeError(f"{tool.name} runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return _failed(
                [_subject_finding(NO_PROJECT, "project", _NO_PROJECT, _OPEN)], _action("project.open", _OPEN)
            )
        run = _Run(tool, today, jobs, thresholds, Reads(call.report))
        try:
            with run.reads.watching():
                return _answer(run, call, root, arguments.version)
        finally:
            run.reads.report()  # a call that starts a job reports what it read; the job's own stamp, what the job did

    return body


def _findings(assessment: EvidenceAssessment) -> list[Finding]:
    """The assessment's findings as the envelope carries them."""
    return [
        Finding.model_validate(found.model_dump(mode="json", exclude_none=True))
        for found in assessment.findings
    ]


def _trusted(assessment: EvidenceAssessment) -> EvidenceAssessment:
    """`assessment` with its acceptance refused when a blocking packet finding stands beside a formed one: a refused
    packet, carried or not, has no digest stand over it. The assessment never forms one there; this is defence in
    depth, so neither tool trusts ``formed`` alone."""
    refused = [found for found in _blocking(_findings(assessment)) if found.code.startswith("packet.")]
    if not refused or not isinstance(assessment.acceptance, AcceptanceFormed):
        return assessment
    reason = "; ".join(f"{found.path}: {found.message}" for found in refused)
    return assessment.model_copy(update={"acceptance": AcceptanceRefused(status="refused", reason=reason)})


def _unavailable(assessment: EvidenceAssessment, tool: str, payload: object = None) -> Envelope | None:
    """The refusal of an assessment whose acceptance can't be formed: the findings that stopped it, then
    ``evidence.digest_unavailable`` with the reason; None when the digest formed."""
    acceptance = assessment.acceptance
    if isinstance(acceptance, AcceptanceFormed):
        return None
    message = f"no acceptance digest forms: {acceptance.reason}"
    finding = _subject_finding(DIGEST_UNAVAILABLE, assessment.version, message, _FIX)
    return _failed([*_blocking(_findings(assessment)), finding], _action(tool, _FIX), payload)


def _assess_envelope(assessed: EvidenceAssessment) -> Envelope:
    assessment = _trusted(assessed)
    payload = assessment.model_dump(mode="json", by_alias=True, exclude_none=True)
    refused = _unavailable(assessment, ASSESS_TOOL, payload)
    if refused is not None:
        return refused
    return build(ResultParts(status=EnvelopeStatus.ok, findings=_findings(assessment), payload=payload))


def _digest_envelope(assessed: EvidenceAssessment) -> Envelope:
    assessment = _trusted(assessed)
    refused = _unavailable(assessment, DIGEST_TOOL)
    if refused is not None:
        return refused
    acceptance = assessment.acceptance
    assert isinstance(acceptance, AcceptanceFormed)  # `_unavailable` returned None
    payload = EvidenceDigest(evidence_sha256=acceptance.evidence_sha256, inventory=acceptance.inventory)
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload.model_dump(mode="json")))


def evidence_assess_body(
    today: Callable[[], date] = date.today,
    jobs: JobServicePort | None = None,
    thresholds: JobThresholds | None = None,
) -> ToolBody:
    """The body of ``evidence.assess``; `today` judges the ledger's ``valid_until``. A version over either of
    `thresholds`, the registry defaults when None, runs as a job of `jobs`; with no job service it is refused with
    ``evidence.job_unavailable``."""
    tool = _Tool(ASSESS_TOOL, "EvidenceAssessInput", _assess_envelope, job=True)
    return _body(tool, today, jobs or NoJobService(), thresholds or JobThresholds())


def evidence_digest_body(today: Callable[[], date] = date.today) -> ToolBody:
    """The body of ``evidence.digest``; `today` judges the ledger's ``valid_until``."""
    tool = _Tool(DIGEST_TOOL, "EvidenceDigestInput", _digest_envelope)
    return _body(tool, today, NoJobService(), JobThresholds())
