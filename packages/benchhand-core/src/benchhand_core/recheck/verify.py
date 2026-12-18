# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Recheck verify: whether the recheck stamp, ``.benchhand/recheck.json``, still binds the record it judges (spec
013, FR-034 to FR-038, FR-048, FR-052, FR-060, FR-061, FR-063, FR-064, FR-072, FR-073, FR-077, FR-079; research
R11).

``verify`` reads one ``RecheckGit`` snapshot: the index tree in staged mode, HEAD's tree in committed mode. It
reads the product record, with its flow and its flow profile pin, from that tree's ``design/product.yaml`` and
checks it and that tree's decision files against their contracts (FR-035; below the threshold too, with one
exception: a product record whose ``flow.recheck_from`` is missing or names no stage is not checked against its
contract, because its verdict already fails with ``recheck.threshold_missing``), and reads the baseline's threshold
from the baseline commit's product record, never from the working tree. The stamp itself is tool state
outside the record, so it is read from its file. The record files that changed are the paths whose blob id
differs between the stamp's manifest and the tree: added, edited and deleted. The manifest's ``sha256`` values
are never compared. The sealed files it reads are those tracked under hw/, from the same tree: the manifest.json
of the stamp's version, and every sealed file when it re-forms the evidence assessment.

The checks, in this order:

- FR-063: the threshold. A judged ``recheck_from`` later than the baseline's is ``recheck.threshold_raised``, and
  one that is missing or unknown is ``recheck.threshold_missing``. A baseline product record that can't be
  read, or doesn't pass its contract, is one ``recheck.baseline_unreadable`` with no verdict. With no baseline
  commit or no product record in it there is no baseline, so no raise to check. The earlier of the two thresholds decides
  whether the stage is at or after it, so a raise never exempts the change that makes it.
- FR-034, FR-060: in staged mode, an untracked file the record folder doesn't ignore is
  ``recheck.stray_file``. Committed mode never reads the working tree.
- At or after the threshold a recheck is required, and then a missing stamp is ``recheck.stamp_missing``, a stamp
  below the threshold, or neither at ``flow.stage`` nor the stage before it, is ``recheck.stamp_stage``, and a
  stamp whose manifest differs from the tree is ``recheck.stamp_stale``, which lists the changed paths in sorted
  order up to ``RECHECK_MAX_CHANGED_INPUTS`` and counts the rest (FR-052). A stamp binds the transition of its
  decision (FR-032): when the tree holds the decision the stamp names and that decision's transition isn't the
  stamp's, the stamp is ``recheck.stamp_stale`` for it. A stamp whose version digest, ``manifest_sha256``, isn't
  the sha256 of its version's sealed manifest.json in the tree, or whose version the tree doesn't hold, is
  ``recheck.stamp_stale`` too. When none of these makes the stamp stale, verify re-forms the evidence assessment
  as ``stamp`` does, from the blobs of the tree it judges, for the decision the stamp names, and never trusts
  the stamp's claim that it ran (owner, 2026-12-16; audit bhn-wg954 G5). An assessment that can't be formed, or
  whose canonical digest isn't the stamp's ``assessment_sha256`` or that decision's ``evidence_sha256``, is
  ``recheck.stamp_stale``. The assessment judges ``valid_until`` on the day verify runs, so evidence that
  expired since the stamp makes it stale. Below the threshold none of these
  three is emitted, because they depend on it. A stamp that is present is read and validated in either case, so
  a malformed one is ``recheck.malformed`` on both sides of the threshold (FR-037).

A failing verdict is the payload with status ``fail`` and its findings. A result with no verdict is one finding:
``recheck.snapshot_moved`` and ``recheck.no_target`` (a committed verify of an unborn HEAD) are refusals;
``recheck.malformed`` (a stamp, a product record or a decision record that can't be read),
``recheck.baseline_unreadable``, ``recheck.read_limit``,
``recheck.snapshot_unavailable`` and ``recheck.git_unavailable`` are errors (FR-064). Each finding has severity
``error`` and a fixed message: none quotes Git's output or an OS error's text."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_contracts import EvidenceAssessment, Finding
from benchhand_contracts.models.flow.flow_schema import GateTransition
from benchhand_contracts.models.recheck.verify_schema import (
    RecheckMode,
    RecheckStatus,
    RecheckVerdict,
)
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision

from benchhand_core.recheck import limits
from benchhand_core.recheck.git import READ_LIMIT, GitRefusal, RecheckGit, Snapshot, TrackedFile
from benchhand_core.recheck.stamp import (
    PACKET_REFUSED,
    STAMP_PATH,
    STRAY_FILE,
    Assessor,
    RecheckStamp,
    StagedDecision,
    assessment_sha256,
    pinned_assessment,
    read_pinned_blobs,
    reformed_assessment,
)
from benchhand_core.record import documents
from benchhand_core.record.evidence.digest import MANIFEST
from benchhand_core.record.evidence.paths import SEALED_ROOT, SEALED_ROOTS
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.store import byte_limit, decision_from_text, document_from_text
from benchhand_core.storage.inside import FileOverCapError, inside, read_regular

__all__ = [
    "BASELINE_UNREADABLE",
    "MALFORMED",
    "NO_TARGET",
    "STAMP_MISSING",
    "STAMP_STAGE",
    "STAMP_STALE",
    "THRESHOLD_MISSING",
    "THRESHOLD_RAISED",
    "RecheckMode",
    "RecheckVerdict",
    "verify",
]

STAMP_MISSING = "recheck.stamp_missing"
STAMP_STALE = "recheck.stamp_stale"
STAMP_STAGE = "recheck.stamp_stage"
THRESHOLD_MISSING = "recheck.threshold_missing"
THRESHOLD_RAISED = "recheck.threshold_raised"
BASELINE_UNREADABLE = "recheck.baseline_unreadable"
NO_TARGET = "recheck.no_target"
MALFORMED = "recheck.malformed"

_SUBJECT = "recheck"
_ORDER = {stage: position for position, stage in enumerate(Stage)}
_LAST_STAGE = list(Stage)[-1]
_STAGE_NAMES = frozenset(stage.value for stage in Stage)
_RERUN = "Run the recheck again, then stamp it with recheck.stamp"
_REGULAR_FILE_MODES = frozenset({"100644", "100755"})


class _Stop(Exception):
    """Ends a verify with its one finding and no verdict."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.code)
        self.finding = finding


@dataclass(frozen=True)
class _Flow:
    stage: Stage
    recheck_from: Stage | None


@dataclass(frozen=True)
class _Reform:
    """How verify re-forms the stamp's evidence assessment: the assessor, and the day it judges."""

    assessor: Assessor
    today: date


def verify(
    root: Path, mode: RecheckMode, *, assessor: Assessor = pinned_assessment, today: date | None = None
) -> RecheckVerdict | Finding:
    """The verdict on the project at ``root`` in ``mode``, or the one finding that gives no verdict. It reads
    Git and the stamp file and changes nothing. ``assessor`` re-forms the evidence assessment on ``today``, by
    default the date of the clock, as ``stamp`` forms it."""
    try:
        return _verdict(root, mode, _Reform(assessor, date.today() if today is None else today))
    except _Stop as stop:
        return stop.finding


def _verdict(root: Path, mode: RecheckMode, reform: _Reform) -> RecheckVerdict:
    git = RecheckGit(root)
    snapshot = _snapshot(git, mode)
    judged = _judged_flow(git, snapshot)
    transitions = _check_decisions(git, snapshot.files)
    stamp = _read_stamp(root)
    baseline = _baseline_threshold(git, snapshot.baseline_commit)
    findings: list[Finding] = []
    threshold = _threshold(judged, baseline, findings)
    if snapshot.stray_files:
        findings.append(_stray(snapshot.stray_files))
    required = threshold is not None and _ORDER[judged.stage] >= _ORDER[threshold]
    changes: dict[str, str] = {}
    if required:
        changes = _stamp_findings(stamp, snapshot.files, judged.stage, threshold, findings)
        if stamp is not None:
            binding = _binding_findings(git, snapshot, stamp, transitions)
            fresh = not (binding or changes)
            findings.extend(_assessment_findings(git, snapshot, stamp, reform) if fresh else binding)
    shown = list(changes)[: limits.RECHECK_MAX_CHANGED_INPUTS]
    return RecheckVerdict.model_validate(
        {
            "mode": mode,
            "required": required,
            "status": _status(findings, required=required),
            "changed_inputs": shown,
            "changed_inputs_omitted": len(changes) - len(shown),
            "findings": [finding.to_wire() for finding in findings],
        }
    )


def _status(findings: list[Finding], *, required: bool) -> RecheckStatus:
    if findings:
        return RecheckStatus.fail
    return RecheckStatus.pass_ if required else RecheckStatus.not_required


def _snapshot(git: RecheckGit, mode: RecheckMode) -> Snapshot:
    captured = (
        git.capture_committed(documents.DESIGN)
        if mode is RecheckMode.committed
        else git.capture_staged(documents.DESIGN)
    )
    if isinstance(captured, GitRefusal):
        raise _Stop(captured.finding())
    if captured.tree is None:
        message = "HEAD has no commit yet, so there is no committed record to judge; commit it, or verify the staged one"
        raise _Stop(_finding(NO_TARGET, message))
    return captured


def _read(git: RecheckGit, file: TrackedFile) -> bytes:
    data = git.read(file)
    if isinstance(data, GitRefusal):
        raise _Stop(data.finding())
    return data


def _read_product(git: RecheckGit, file: TrackedFile) -> bytes | GitRefusal:
    """The bytes of a product record's blob, refused with ``recheck.read_limit`` unread past the record YAML bound
    in force, ``record.yaml_max_bytes`` (``byte_limit``), which the record store's own read applies."""
    limit = byte_limit(file.path)
    return git.read(file, max_bytes=limit.value, bound=limit.name)


def _flow_of(data: bytes) -> _Flow | None:
    """The flow of the judged product record's bytes, None when the record is unreadable. This is the one boundary
    of that read (fail closed): the bytes must parse to a mapping whose ``flow`` is a mapping. The threshold is
    checked first: a ``recheck_from`` that is missing or names no stage is None in the flow, FR-063's
    ``recheck.threshold_missing``, whatever ``flow.stage`` holds; an unknown stage then counts as the last stage,
    so a baseline threshold still makes the recheck required. With no baseline the verdict isn't required but
    still fails on ``recheck.threshold_missing``. A record with no ``flow`` mapping is ``recheck.malformed``. Otherwise the whole record is checked against its contract,
    ``record/product``."""
    try:
        text = data.decode()
        flow = parse_yaml(text)["flow"]
        threshold, stage = flow.get("recheck_from"), flow.get("stage")
        if not (isinstance(threshold, str) and threshold in _STAGE_NAMES):
            known = isinstance(stage, str) and stage in _STAGE_NAMES
            return _Flow(Stage(stage) if known else _LAST_STAGE, None)
        product = document_from_text(documents.PRODUCT, text)
        return _Flow(product.flow.stage, product.flow.recheck_from)
    except Exception:  # noqa: BLE001 - any failure to read the product record refuses (fail closed)
        return None


def _judged_flow(git: RecheckGit, snapshot: Snapshot) -> _Flow:
    file = next((file for file in snapshot.files if file.path == documents.PRODUCT.path), None)
    data = None if file is None else _read_product(git, file)
    if isinstance(data, GitRefusal):
        raise _Stop(data.finding())
    flow = None if data is None else _flow_of(data)
    if flow is None:
        message = f"{documents.PRODUCT.path} in the judged tree can't be read as a valid product record"
        raise _Stop(_finding(MALFORMED, message, path=documents.PRODUCT.path))
    return flow


def _check_decisions(git: RecheckGit, files: tuple[TrackedFile, ...]) -> dict[str, GateTransition | None]:
    """FR-035, FR-037: each decision file of the judged tree, ``design/decisions/DR-*.md``, is read from that tree
    and checked against its contract, one boundary per file. One that doesn't pass is ``recheck.malformed``. The
    result maps each decision id to the transition it states, None for one that states none."""
    transitions: dict[str, GateTransition | None] = {}
    for file in files:
        if not PurePosixPath(file.path).match(f"{documents.DECISIONS_DIR}/DR-*.md"):
            continue
        data = _read(git, file)
        try:
            decision = decision_from_text(PurePosixPath(file.path).name, data.decode())
        except Exception:  # noqa: BLE001 - any failure to read the decision refuses (fail closed)
            message = f"{file.path} in the judged tree can't be read as a decision record"
            raise _Stop(_finding(MALFORMED, message, path=file.path)) from None
        front = decision.front
        transitions[decision.id] = front.transition if isinstance(front, GateDecision) else None
    return transitions


def _baseline_threshold(git: RecheckGit, commit: str | None) -> Stage | None:
    """The baseline commit's ``recheck_from``. None means no baseline: no commit, or no product record in it. This
    is the one boundary of the baseline's read (fail closed): a product record that is there and can't be read,
    parsed or checked against its contract is one ``recheck.baseline_unreadable`` with no verdict, and a read
    past a bound stays ``recheck.read_limit``."""
    if commit is None:
        return None
    file = git.file_at(commit, documents.PRODUCT.path)
    if file is None:
        return None
    data = file if isinstance(file, GitRefusal) else _read_product(git, file)
    if isinstance(data, GitRefusal) and data.code == READ_LIMIT:
        raise _Stop(data.finding())
    threshold = None if isinstance(data, GitRefusal) else _baseline_of(data)
    if threshold is None:
        message = f"{documents.PRODUCT.path} of the baseline commit can't be read as a valid product record"
        raise _Stop(_finding(BASELINE_UNREADABLE, message, path=documents.PRODUCT.path))
    return threshold


def _baseline_of(data: bytes) -> Stage | None:
    """The ``recheck_from`` of the baseline's product record bytes, checked whole against ``record/product``; None
    on any failure (fail closed)."""
    try:
        return document_from_text(documents.PRODUCT, data.decode()).flow.recheck_from
    except Exception:  # noqa: BLE001 - any failure to read the baseline refuses (fail closed)
        return None


def _threshold(judged: _Flow, baseline: Stage | None, findings: list[Finding]) -> Stage | None:
    """The earlier of the judged and the baseline threshold, and the findings of FR-063's threshold checks."""
    if judged.recheck_from is None:
        message = "flow.recheck_from is missing or names no stage"
        findings.append(_finding(THRESHOLD_MISSING, message, path=documents.PRODUCT.path))
    elif baseline is not None and _ORDER[judged.recheck_from] > _ORDER[baseline]:
        message = f"flow.recheck_from {judged.recheck_from} is later than the baseline's {baseline}"
        findings.append(_finding(THRESHOLD_RAISED, message, path=documents.PRODUCT.path))
    known = [stage for stage in (judged.recheck_from, baseline) if stage is not None]
    return min(known, key=_ORDER.__getitem__, default=None)


def _stray(paths: tuple[str, ...]) -> Finding:
    message = f"{len(paths)} untracked file(s) under {documents.DESIGN}/, first {sorted(paths)[0]}; add or ignore them"
    return _finding(STRAY_FILE, message)


def _stamp_findings(
    stamp: RecheckStamp | None,
    files: tuple[TrackedFile, ...],
    stage: Stage,
    threshold: Stage | None,
    findings: list[Finding],
) -> dict[str, str]:
    """Add the stamp's findings to ``findings``; the changed paths of a stale stamp, each with how it changed."""
    if stamp is None:
        message = f"there is no recheck stamp at {STAMP_PATH}, and a recheck is required at stage {stage}"
        findings.append(
            _finding(STAMP_MISSING, message, path=STAMP_PATH, action="Stamp the record with recheck.stamp")
        )
        return {}
    wrong_stage = _stage_finding(stamp.stage, stage, threshold)
    if wrong_stage is not None:
        findings.append(wrong_stage)
    changes = _changes(stamp, files)
    if changes:
        findings.append(_stale(changes))
    return changes


def _read_stamp(root: Path) -> RecheckStamp | None:
    """The stamp file, None when there is none. A file that can't be read or isn't a stamp is ``recheck.malformed``
    and one past ``RECHECK_MAX_FILE_BYTES`` is ``recheck.read_limit``."""
    try:
        data = read_regular(inside(root, STAMP_PATH), limits.RECHECK_MAX_FILE_BYTES)
    except FileNotFoundError:
        return None
    except FileOverCapError:
        message = "The recheck stamp is larger than the read limit RECHECK_MAX_FILE_BYTES allows."
        raise _Stop(GitRefusal(READ_LIMIT, message).finding()) from None
    except (OSError, ValueError):
        raise _Stop(_finding(MALFORMED, "the recheck stamp can't be read", path=STAMP_PATH)) from None
    try:
        return RecheckStamp.model_validate_json(data)
    except ValueError:
        raise _Stop(_finding(MALFORMED, "the recheck stamp is not a valid stamp", path=STAMP_PATH)) from None


def _other_transition(stamp: RecheckStamp, transitions: dict[str, GateTransition | None]) -> bool:
    """Whether the tree holds the decision the stamp names and it states another transition than the stamp binds
    (FR-032). A decision the tree lacks is a deleted input of the manifest, not a transition."""
    if stamp.decision not in transitions:
        return False
    stated = transitions[stamp.decision]
    return stated is None or (stated.from_, stated.to) != (stamp.transition.from_, stamp.transition.to)


def _binding_findings(
    git: RecheckGit, snapshot: Snapshot, stamp: RecheckStamp, transitions: dict[str, GateTransition | None]
) -> list[Finding]:
    """The ``recheck.stamp_stale`` findings of a stamp that no longer binds its decision's transition or its
    sealed version."""
    findings = [_transition_stale(stamp)] if _other_transition(stamp, transitions) else []
    version_stale = _version_stale(git, snapshot, stamp)
    return findings if version_stale is None else [*findings, version_stale]


def _sealed_manifest(
    git: RecheckGit, snapshot: Snapshot, version: str
) -> tuple[str, TrackedFile | None | GitRefusal, str | None]:
    """The path of sealed `version`'s manifest.json in the judged tree, its blob there, and the component of its
    path that is a link or no folder. The root is chosen by the reader's rule (`claim_version_root`): a link or a
    file on the `.benchhand/sealed/` path claims that root, so the stamp never falls back to the prototype's hw/; a
    version under neither is named under `.benchhand/sealed/`, with no blob."""
    if snapshot.tree is None:
        return f"{SEALED_ROOT}/versions/{version}/{MANIFEST}", None, None
    claimed = git.version_root(snapshot.tree, version)
    if isinstance(claimed, GitRefusal):
        raise _Stop(claimed.finding())
    path = f"{claimed.root}/versions/{version}/{MANIFEST}"
    if claimed.refused is not None:
        return path, None, claimed.refused
    return path, git.file_at(snapshot.tree, path), None


def _version_stale(git: RecheckGit, snapshot: Snapshot, stamp: RecheckStamp) -> Finding | None:
    """The ``recheck.stamp_stale`` finding of a stamp whose version digest, ``manifest_sha256``, isn't the sha256
    of its version's sealed manifest.json in the judged tree, or whose version that tree doesn't hold or holds
    through a link or a file on its path; None when it is. The stamp's manifest lists design/ only, so this is the
    one check that binds the sealed version, which lies under `.benchhand/sealed/` or the prototype's hw/
    (`_sealed_manifest`)."""
    path, file, refused = _sealed_manifest(git, snapshot, stamp.version)
    if refused is not None:
        message = f"the sealed {stamp.version} in the judged tree lies through {refused}, which is no folder"
        return _finding(STAMP_STALE, message, path=refused, action=_RERUN)
    if isinstance(file, GitRefusal):
        raise _Stop(file.finding())
    if file is not None and file.mode not in _REGULAR_FILE_MODES:
        message = (
            f"the sealed {stamp.version} manifest in the judged tree isn't a regular file (mode {file.mode})"
        )
        return _finding(STAMP_STALE, message, path=path, action=_RERUN)
    if file is not None and hashlib.sha256(_read(git, file)).hexdigest() == stamp.manifest_sha256:
        return None
    message = (
        f"the recheck stamp's version digest isn't that of the sealed {stamp.version} in the judged tree"
    )
    return _finding(STAMP_STALE, message, path=path, action=_RERUN)


def _transition_stale(stamp: RecheckStamp) -> Finding:
    message = f"the recheck stamp binds another transition than decision {stamp.decision} states"
    return _finding(STAMP_STALE, message, path=STAMP_PATH, action=_RERUN)


def _assessment_findings(
    git: RecheckGit, snapshot: Snapshot, stamp: RecheckStamp, reform: _Reform
) -> list[Finding]:
    """The ``recheck.stamp_stale`` finding of a stamp whose evidence assessment, re-formed from the blobs of the
    judged tree for the decision the stamp names, isn't the one the stamp records and that decision approved; none
    when it is. The sealed files are listed here, with the record files and under the same bounds, so a verify
    that doesn't reach the assessment never lists them. A record blob past a read bound, or one Git can't give,
    stops verify with its finding; a sealed blob Git can't give means the assessment can't be formed."""
    listed = git.pinned_files(snapshot.tree or "", documents.DESIGN, SEALED_ROOTS)
    if isinstance(listed, GitRefusal):
        raise _Stop(listed.finding())
    blobs = read_pinned_blobs(git, *listed)
    if isinstance(blobs, Finding) and blobs.code != PACKET_REFUSED:
        raise _Stop(blobs)
    formed = (
        None
        if isinstance(blobs, Finding)
        else reformed_assessment(blobs, stamp.decision, reform.assessor, reform.today)
    )
    message = (
        f"the evidence assessment of the judged record for decision {stamp.decision} can't be formed"
        if formed is None
        else _assessment_mismatch(*formed, stamp)
    )
    return [] if message is None else [_finding(STAMP_STALE, message, path=STAMP_PATH, action=_RERUN)]


def _assessment_mismatch(
    assessment: EvidenceAssessment, decision: StagedDecision, stamp: RecheckStamp
) -> str | None:
    """Why the re-formed ``assessment`` of ``decision`` isn't the one ``stamp`` binds, None when it is: its
    version and version digest must be the stamp's, and its canonical digest both the stamp's and the one the
    decision approved."""
    digest = assessment_sha256(assessment)
    if (assessment.version, assessment.manifest_sha256) != (stamp.version, stamp.manifest_sha256):
        return f"the evidence assessment of the judged record judges another version than the stamp's {stamp.version}"
    if digest != stamp.assessment_sha256:
        return "the evidence assessment of the judged record isn't the one the recheck stamp records"
    if digest != decision.evidence_sha256:
        return (
            f"the evidence assessment of the judged record isn't the one decision {stamp.decision} approved"
        )
    return None


def _stage_finding(stamped: Stage, stage: Stage, threshold: Stage | None) -> Finding | None:
    """The stamp's stage must be ``flow.stage`` or the stage before it (the gate just passed), and not below the
    threshold."""
    behind = _ORDER[stage] - _ORDER[stamped]
    if threshold is not None and _ORDER[stamped] < _ORDER[threshold]:
        message = f"the stamp's stage {stamped} is below flow.recheck_from {threshold}"
    elif behind not in (0, 1):
        message = f"the stamp's stage {stamped} is neither flow.stage {stage} nor the stage before it"
    else:
        return None
    return _finding(STAMP_STAGE, message, path=STAMP_PATH, action=_RERUN)


def _changes(stamp: RecheckStamp, files: tuple[TrackedFile, ...]) -> dict[str, str]:
    """Each path whose blob id differs between the stamp's manifest and the tree, with how it differs, sorted by
    path. The whole manifest is compared; the cut at ``RECHECK_MAX_CHANGED_INPUTS`` shortens the finding only."""
    stamped = {path: entry.blob for path, entry in stamp.manifest.items()}
    current = {file.path: file.blob for file in files}
    changes = {path: "added" for path in current.keys() - stamped.keys()}
    changes |= {path: "deleted" for path in stamped.keys() - current.keys()}
    changes |= {path: "edited" for path in current.keys() & stamped.keys() if current[path] != stamped[path]}
    return dict(sorted(changes.items()))


def _stale(changes: dict[str, str]) -> Finding:
    shown = list(changes.items())[: limits.RECHECK_MAX_CHANGED_INPUTS]
    listed = ", ".join(f"{kind} {path}" for path, kind in shown)
    more = f", and {len(changes) - len(shown)} more" if len(changes) > len(shown) else ""
    message = f"the recheck stamp predates {len(changes)} record file(s): {listed}{more}"
    return _finding(STAMP_STALE, message, path=STAMP_PATH, action=_RERUN)


def _finding(code: str, message: str, *, path: str | None = None, action: str | None = None) -> Finding:
    fields: dict[str, Any] = {"code": code, "severity": Severity.error, "message": message}
    fields |= {"path": path} if path is not None else {"subject": _SUBJECT}
    return Finding.model_validate(fields | ({"action": action} if action is not None else {}))
