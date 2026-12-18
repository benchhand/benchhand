# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The recheck stamp, ``.benchhand/recheck.json``: the evidence of the staged record bound to the staged gate
decision that approved its stage, never to a date (spec 013, FR-032, FR-033, FR-045, FR-047, FR-048, FR-062,
FR-064, FR-071, FR-073, FR-079).

``stamp`` pins one staged snapshot through ``RecheckGit`` (HEAD, the index tree, HEAD again) and reads every
record file, and every sealed file under hw/, as a blob of that tree, so neither an unstaged edit nor an edit made
and undone while it runs changes what it stamps. It refuses a stray file, a snapshot past a read limit, a record
without its staged gate decision, and an evidence packet that FR-033 forbids. Only then does it replace the stamp
whole, while the caller holds the project lock. A refusal is one finding, and it writes nothing.

The stamp's manifest, like the stray-file check and verify's blob comparison, covers the record folder design/
only. The sealed files under hw/ are pinned for the assessment and not listed: the stamp's version digest,
``manifest_sha256``, binds the version's manifest.json, which verify re-hashes from the tree it judges, and the
assessment binds what it reads of the version, since the packet's digest must equal the one the decision approved.
Verify re-forms that assessment from the tree it judges through ``reformed_assessment`` and compares its digest
with the stamp's and the decision's.
A pinned sealed file that doesn't read, or whose bytes are not those the approved assessment read, refuses the
packet.

The staged decision is the approved gate decision of the pinned tree whose transition leads to the stage the
pinned ``product.yaml`` names; of several, the highest id. It must name a version. The packet is the evidence
assessment of that version, and it must be the assessment the decision approved: its canonical digest equals
the decision's ``evidence_sha256``, and its manifest hash equals the one the approval records, when it records
one. Any failure while the packet is formed refuses it with ``recheck.packet_refused``."""

from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from benchhand_contracts import EvidenceAssessment, Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.flow.flow_schema import GateTransition
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision, Status
from benchhand_contracts.models.record.evidence_assessment_schema import BuildStaleness, EvidenceResult
from benchhand_contracts.models.record.recheck_stamp_schema import (
    RecheckStamp,
)

from benchhand_core.recheck.git import SNAPSHOT_UNAVAILABLE, GitRefusal, RecheckGit, TrackedFile
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordReadError
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.paths import SEALED_ROOTS
from benchhand_core.record.evidence.reader import read_built_version_from
from benchhand_core.record.evidence.source import FixedFiles
from benchhand_core.record.model import Record
from benchhand_core.record.store import byte_limit, load_record
from benchhand_core.storage.atomic import write_atomic
from benchhand_core.storage.inside import inside
from benchhand_core.storage.lock import ProjectLock

__all__ = [
    "DECISION_NOT_STAGED",
    "PACKET_REFUSED",
    "STAMP_PATH",
    "STRAY_FILE",
    "Assessor",
    "PinnedRecord",
    "RecheckStamp",
    "StagedDecision",
    "assessment_sha256",
    "pinned_assessment",
    "read_pinned_blobs",
    "reformed_assessment",
    "stamp",
]

STAMP_PATH = ".benchhand/recheck.json"
"""The stamp, relative to the project folder: tool state outside the record folder (FR-045)."""

DECISION_NOT_STAGED = "recheck.decision_not_staged"
PACKET_REFUSED = "recheck.packet_refused"
STRAY_FILE = "recheck.stray_file"

_SUBJECT = "recheck"
_DUE_UNKNOWN = frozenset(
    {EvidenceResult.unknown, EvidenceResult.not_assessed, EvidenceResult.planned, EvidenceResult.stale}
)
_STAGE_ORDER = {stage: order for order, stage in enumerate(Stage)}
_UNFORMED = "the evidence assessment of the staged record can't be formed"


@dataclass(frozen=True)
class StagedDecision:
    """The staged gate decision a stamp binds: the stage its transition leads to, its gate, its id and its
    transition, which the stamp copies (FR-032), the version and evidence digest it approved, and the manifest
    hash its approval records, if any."""

    stage: Stage
    gate: str
    id: str
    transition: GateTransition
    version: str | None
    evidence_sha256: str | None
    manifest_sha256: str | None


@dataclass(frozen=True)
class PinnedRecord:
    """The record of the pinned snapshot: ``root`` is a scratch project folder holding only the snapshot's
    record blobs, ``record`` the record loaded from there, ``decision`` its staged gate decision and ``files``
    every pinned blob, below design/ and hw/, by project path."""

    root: Path
    record: Record
    decision: StagedDecision
    files: Mapping[str, bytes]


Assessor = Callable[[PinnedRecord, date], EvidenceAssessment]
"""Spec 007's evidence assessment of a pinned record on a day. Any exception it raises, or a result that isn't
an assessment, refuses the stamp."""


def pinned_assessment(pinned: PinnedRecord, today: date) -> EvidenceAssessment:
    """Spec 007's assessment of the version the staged decision names, read from the pinned blobs alone through a
    `FixedFiles` source (FR-071). The shipped guideline sets aren't read, so a build that resolved one reads as
    changed, never as unchanged."""
    if pinned.decision.version is None:
        raise ValueError("the staged decision names no version")
    source = FixedFiles(pinned.files)
    built = read_built_version_from(source, pinned.record, pinned.decision.version, shipped_guidelines=None)
    return assess(pinned.record, built, today)


def assessment_sha256(assessment: EvidenceAssessment) -> str:
    """The assessment's canonical digest, as a gate decision's ``evidence_sha256`` holds it (spec 012, FR-032):
    the sha256 of its JSON dump with sorted keys, no whitespace and unescaped text. A status whose optional
    ``causes`` nobody set (None) leaves the key out, and so does an ``accepted_not_verified`` nobody set, so an
    approval of an assessment that has neither stays valid as it was before the fields existed; every other null,
    such as ``waiver: null``, stays."""
    wire = assessment.model_dump(mode="json")
    if wire.get("accepted_not_verified", 0) is None:
        del wire["accepted_not_verified"]
    for status in wire["statuses"]:
        if status.get("causes", 0) is None:
            del status["causes"]
    dumped = json.dumps(wire, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(dumped.encode()).hexdigest()


def stamp(
    root: Path, lock: ProjectLock, *, assessor: Assessor = pinned_assessment, today: date | None = None
) -> RecheckStamp | Finding:
    """Stamp the staged record of the project at ``root`` while ``lock``, its held project lock, is held, and
    return the written stamp; or return the one finding that refuses it, having written nothing. ``assessor``
    judges the record on ``today``, by default the date of the clock."""
    lock.check(root)
    git = RecheckGit(root)
    snapshot = git.capture_staged(documents.DESIGN, sealed_folders=SEALED_ROOTS)
    if isinstance(snapshot, GitRefusal):
        return snapshot.finding()
    if snapshot.stray_files:
        return _stray(snapshot.stray_files)
    blobs = read_pinned_blobs(git, snapshot.files, snapshot.sealed_files)
    if isinstance(blobs, Finding):
        return blobs
    claim = _version_claim(git, snapshot.tree)
    formed = _formed_packet(blobs, assessor, date.today() if today is None else today, claim)
    if isinstance(formed, Finding):
        return formed
    decision, assessed = formed
    written = _stamp_of(decision, snapshot.files, blobs, assessed)
    write_atomic(inside(root, STAMP_PATH), _stamp_bytes(written))
    return written


VersionClaim = Callable[[str], Finding | None]
"""The refusal of the staged decision's version by its root in the pinned tree, or None when it may be read."""


def _version_claim(git: RecheckGit, tree: str | None) -> VersionClaim:
    """The pinned tree's root probe (`RecheckGit.version_root`), as verify runs it: a symlink or a file on the
    `.benchhand/sealed/` path of the version, `.benchhand` itself among them, refuses the stamp before the
    assessment, which reads only the blobs listed below each root and so can't see it."""

    def refusal(version: str) -> Finding | None:
        if tree is None:
            return None
        claimed = git.version_root(tree, version)
        if isinstance(claimed, GitRefusal):
            return claimed.finding()
        if claimed.refused is None:
            return None
        return _packet("version", f"the staged {version} lies through {claimed.refused}, which is no folder")

    return refusal


def _formed_packet(
    blobs: Mapping[str, bytes], assessor: Assessor, today: date, claim: VersionClaim
) -> tuple[StagedDecision, EvidenceAssessment] | Finding:
    """The staged decision and the packet it may stamp, or the refusal of either. This is the one boundary of
    packet formation: any exception while the blobs are written to scratch, the record is loaded, the assessment
    runs or the packet is judged refuses with ``recheck.packet_refused`` (fail closed)."""
    try:
        with tempfile.TemporaryDirectory(prefix="benchhand-recheck-") as scratch:
            pinned = _pinned(Path(scratch), blobs)
            if isinstance(pinned, Finding):
                return pinned
            refused = None if pinned.decision.version is None else claim(pinned.decision.version)
            if refused is not None:
                return refused
            assessed = assessor(pinned, today)
        if not isinstance(assessed, EvidenceAssessment):
            return _packet("assessment", _UNFORMED)
        refusal = packet_refusal(assessed, pinned.decision)
    except Exception:  # noqa: BLE001 - any failure to form the packet refuses the stamp (fail closed)
        return _packet("assessment", _UNFORMED)
    return refusal if refusal is not None else (pinned.decision, assessed)


def packet_refusal(assessment: EvidenceAssessment, decision: StagedDecision) -> Finding | None:
    """The FR-033 refusal of ``assessment`` as the packet of ``decision``, or None when it may be stamped. A value
    that is missing, or can't be compared, refuses."""
    unbound = _binding_refusal(assessment, decision)
    if unbound is not None:
        return unbound
    if assessment.build_staleness is not BuildStaleness.computed:
        return _packet("build_staleness", "the packet's build staleness wasn't computed")
    if not assessment.complete:
        return _packet("complete", "the packet is a partial check (complete: false); run the full check")
    if assessment.critical:
        return _packet("critical", "the packet holds an unresolved critical finding")
    return _due_refusal(assessment, decision.stage)


def _binding_refusal(assessment: EvidenceAssessment, decision: StagedDecision) -> Finding | None:
    """The refusal of a packet that isn't the one ``decision`` approved: of another version, another digest or,
    when the approval records one, another manifest hash."""
    if assessment.version != decision.version:
        message = f"the packet judged {assessment.version}, not the version decision {decision.id} approved"
        return _packet("version", message)
    if decision.evidence_sha256 is None or assessment_sha256(assessment) != decision.evidence_sha256:
        message = f"the packet isn't the evidence assessment decision {decision.id} approved"
        return _packet("evidence_sha256", message)
    if decision.manifest_sha256 is not None and assessment.manifest_sha256 != decision.manifest_sha256:
        message = f"the packet's manifest hash isn't the one the approval of decision {decision.id} records"
        return _packet("manifest_sha256", message)
    return None


def _due_refusal(assessment: EvidenceAssessment, stage: Stage) -> Finding | None:
    """A due obligation with a blocking or an unknown result: one due at or before ``stage`` in flow order. An
    obligation without a stage of the flow can't be ordered, so it refuses."""
    for status in assessment.statuses:
        obligation = status.obligation
        due = _STAGE_ORDER.get(obligation.stage)
        if due is None:
            return _packet(str(obligation.id), f"obligation {obligation.id} names no stage of the flow")
        if due > _STAGE_ORDER[stage]:
            continue
        if status.result is EvidenceResult.fail or status.result in _DUE_UNKNOWN:
            message = f"obligation {obligation.id} is due and its result is {status.result.value}"
            return _packet(str(obligation.id), message)
    return None


def read_pinned_blobs(
    git: RecheckGit, files: tuple[TrackedFile, ...], sealed_files: tuple[TrackedFile, ...]
) -> dict[str, bytes] | Finding:
    """Every pinned blob by project path, or the refusal of the first that doesn't read. A sealed blob Git can't
    give refuses the packet, since the assessment can't be formed without it; a work bound keeps its finding."""
    blobs: dict[str, bytes] = {}
    for file in (*files, *sealed_files):
        data = _read_blob(git, file, record=file not in sealed_files)
        if isinstance(data, GitRefusal):
            if data.code == SNAPSHOT_UNAVAILABLE and file in sealed_files:
                return _packet("assessment", _UNFORMED)
            return data.finding()
        blobs[file.path] = data
    return blobs


def _read_blob(git: RecheckGit, file: TrackedFile, *, record: bool) -> bytes | GitRefusal:
    """The bytes of ``file``'s blob. A record YAML file the loader parses, listed past the bound in force, ``record.yaml_max_bytes``
    (``byte_limit``), is ``recheck.read_limit`` unread, as verify's read of the product record is, so it is never
    fetched or written to scratch; the record store's own load would refuse it anyway."""
    if not (record and documents.is_parsed_yaml(file.path)):
        return git.read(file)
    limit = byte_limit(file.path)
    return git.read(file, max_bytes=limit.value, bound=limit.name)


def _materialise(scratch: Path, blobs: Mapping[str, bytes]) -> None:
    """Write each pinned blob of the record folder under ``scratch`` at its project path."""
    for path, data in blobs.items():
        if not path.startswith(f"{documents.DESIGN}/"):
            continue
        target = inside(scratch, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


# The message prefix of store's record.unreadable refusal for a file the system wouldn't read (``_read_failure``).
_SCRATCH_READ_FAILURE = "cannot be read"


def _pinned(scratch: Path, blobs: Mapping[str, bytes]) -> PinnedRecord | Finding:
    """The pinned record: the blobs written under ``scratch``, loaded, and its staged gate decision, which must
    name a version."""
    _materialise(scratch, blobs)
    try:
        record = load_record(scratch)
    except RecordReadError as refused:
        if refused.message.startswith(_SCRATCH_READ_FAILURE):
            # The system refused to read a blob back from scratch: packet formation failed, not the record.
            return _packet("assessment", _UNFORMED)
        return refused.findings()[0]
    except RecordError as refused:
        return refused.findings()[0]
    decision = _staged_decision(record)
    if decision is None:
        message = "no approved gate decision in the index leads to the staged stage; stage the decision and the advance"
        return _finding(DECISION_NOT_STAGED, message, path=documents.PRODUCT.path)
    if decision.version is None:
        return _packet("version", f"the staged decision {decision.id} records no version")
    return PinnedRecord(scratch, record, decision, blobs)


def _staged_decision(record: Record) -> StagedDecision | None:
    """The highest-id approved gate decision whose transition leads to the record's stage."""
    stage = record.product.flow.stage
    approving = [
        decision.front
        for decision in record.decisions.values()
        if isinstance(decision.front, GateDecision)
        and decision.front.status is Status.approved
        and decision.front.transition is not None
        and decision.front.transition.to == stage
    ]
    if not approving:
        return None
    return _staged_of(max(approving, key=lambda found: found.id))


def _staged_of(front: object) -> StagedDecision | None:
    """The approved gate decision ``front`` as a stamp binds it, at the stage its transition leads to; None for
    any other decision."""
    if not isinstance(front, GateDecision) or front.status is not Status.approved or front.transition is None:
        return None
    manifest_sha256 = front.approval.manifest_sha256 if front.approval is not None else None
    return StagedDecision(
        front.transition.to,
        front.gate,
        front.id,
        front.transition,
        front.version,
        front.evidence_sha256,
        manifest_sha256,
    )


def reformed_assessment(
    blobs: Mapping[str, bytes], decision_id: str, assessor: Assessor, today: date
) -> tuple[EvidenceAssessment, StagedDecision] | None:
    """The assessment ``assessor`` forms on ``today`` of the pinned record in ``blobs`` for its approved gate
    decision ``decision_id``, with that decision, as ``stamp`` forms its packet. None when it can't be formed:
    the record doesn't load, the decision isn't there, isn't an approved gate decision or names no version, or
    the assessor fails (fail closed)."""
    try:
        with tempfile.TemporaryDirectory(prefix="benchhand-recheck-") as scratch:
            _materialise(Path(scratch), blobs)
            record = load_record(Path(scratch))
            found = record.decisions.get(decision_id)
            decision = None if found is None else _staged_of(found.front)
            if decision is None or decision.version is None:
                return None
            assessed = assessor(PinnedRecord(Path(scratch), record, decision, blobs), today)
    except Exception:  # noqa: BLE001 - any failure to re-form the assessment gives none (fail closed)
        return None
    return (assessed, decision) if isinstance(assessed, EvidenceAssessment) else None


def _stamp_of(
    decision: StagedDecision,
    files: tuple[TrackedFile, ...],
    blobs: Mapping[str, bytes],
    assessment: EvidenceAssessment,
) -> RecheckStamp:
    manifest = {
        file.path: {"blob": file.blob, "sha256": hashlib.sha256(blobs[file.path]).hexdigest()}
        for file in files
    }
    return RecheckStamp.model_validate(
        {
            "stage": decision.stage,
            "gate": decision.gate,
            "decision": decision.id,
            "transition": decision.transition.model_dump(mode="json", by_alias=True),
            "version": assessment.version,
            "manifest_sha256": assessment.manifest_sha256,
            "manifest": manifest,
            "expected_sha256": assessment.expected_sha256,
            "assessment_sha256": assessment_sha256(assessment),
        }
    )


def _stamp_bytes(written: RecheckStamp) -> bytes:
    wire = written.model_dump(mode="json", by_alias=True, exclude_none=True)
    return (json.dumps(wire, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


def _stray(paths: tuple[str, ...]) -> Finding:
    first = sorted(paths)[0]
    message = f"{len(paths)} untracked file(s) under {documents.DESIGN}/, first {first}; add or ignore them"
    return _finding(STRAY_FILE, message)


def _packet(subject: str, message: str) -> Finding:
    return _finding(PACKET_REFUSED, message, subject=subject)


def _finding(code: str, message: str, *, subject: str = _SUBJECT, path: str | None = None) -> Finding:
    fields = {"code": code, "severity": Severity.error, "message": message}
    return Finding.model_validate(
        {**fields, "path": path} if path is not None else {**fields, "subject": subject}
    )
