# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A whole build's FreeCAD document: the ``cad-app/document-export`` request and the check of its reply (design-v8.7
§22, O26, C-45; M4.18, bead bhn-hdcaj.18).

After a build's ``assemble`` stage, :func:`~benchhand_core.kernel.build_job.build_version` derives the version's scene
from the record it read once (:func:`~benchhand_core.freecad.document_input.document_input`) and the tree its document
must read back as (:func:`expected_tree`: :func:`~benchhand_core.freecad.document_tree.expected_document_tree` of the
solids, poses and boxes the kernel measured into each part's build record), and sends the scene to the ``freecad``
provider with a new folder of its own, ``document/``, as ``outDir``. A part's record counts only when it names this
build's verified STEP of the part: its one output at ``parts/<pn>.step``, the canonical STEP entry a kernel writes,
with that STEP's sha256, as a staged build's record must (``kernel.staging``). A record that lists no such entry, or
one of another STEP, measured some other file, so the scene isn't sent and the build says why
(``build.document_refused``). So is a scene whose tree would hold more objects than a read-back tree may
(:data:`~benchhand_core.freecad.document_tree.MAX_TREE_OBJECTS`), counted before any object is made.

:func:`exported` then credits the document only when:

- the call was sent and its coverage is ``pass``;
- its ``output`` is a ``CadAppDocumentExportOutput`` that the contract accepts;
- it lists exactly one verified artifact, of role ``document``, at ``cad/<project>.FCStd`` below ``outDir``, that
  holds bytes;
- that artifact's sha256 is the ``sha256`` of the output: the bytes the provider's export job saved, which its
  readback job checks before it reads the tree from them, so the receipt lists only the bytes the export saved and
  the tree describes the very file the host copied;
- and its read-back tree is the expected tree (:func:`~benchhand_core.freecad.document_tree.tree_differences`).

A request the host couldn't send, as with no ``freecad`` provider to lease or one that doesn't declare the hook, is
``build.document_failed``, a warning (the host gives the failure that kept it from being sent, not an outcome:
``PendingCall.dispatched``): the build plans the role, so it is ``output.missing``, and the receipt is due. Any reply to a request that was sent
and that isn't credited is an error, ``build.document_failed`` or ``build.document_mismatch`` for a document whose
tree isn't the expected one, naming what differs, and the build fails with no receipt (design-v8.7 §22, Refusal).
A scene whose tree would give two objects one Label is ``fcstd.label_collision``, a warning naming both, and no
request is sent (M4.20, C-46).

The ``cad.document`` check (design-v8.7 §22, M4.21; :func:`document_result`) reads what came of the document:
``pass`` for a credited one, ``fail`` with ``fcstd.tree_mismatch`` for a tree that isn't the expected one, naming
each object that differs, ``fail`` with ``fcstd.label_collision``, and ``unknown`` with the code of any other
finding that left the build with no document. A host where no supported FreeCAD serves the hook
(:meth:`DocumentExport.unserved`) plans no document, and the check is ``unknown`` with ``fcstd.freecad_missing``.
FreeCAD both writes and reads the file, so the check covers the document's structure, not its solids against the STEP
files, and the document holds no TechDraw page: every message of the check says both.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentExportOutput,
)
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.freecad.document_input import DOCUMENT_REFUSED
from benchhand_core.freecad.document_tree import (
    MAX_TREE_OBJECTS,
    DocumentTreeError,
    LabelCollisionError,
    expected_document_tree,
    expected_object_count,
    measured_solids,
    tree_differences,
)
from benchhand_core.kernel.staging import KernelStagingError, parsed_part_record
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import PASS, HookOutcome
from benchhand_core.providers.findings import failure_finding
from benchhand_core.record.finding import error, warning

__all__ = [
    "CAD_DOCUMENT",
    "DOCUMENT_FAILED",
    "DOCUMENT_MISMATCH",
    "DOCUMENT_OUT",
    "DOCUMENT_PROVIDER",
    "FREECAD_MISSING",
    "LABEL_COLLISION",
    "TREE_MISMATCH",
    "DocumentExport",
    "DocumentRequest",
    "document_result",
    "expected_tree",
    "exported",
    "freecad_missing",
]

DOCUMENT_FAILED: Final = "build.document_failed"
DOCUMENT_MISMATCH: Final = "build.document_mismatch"
LABEL_COLLISION: Final = "fcstd.label_collision"
FREECAD_MISSING: Final = "fcstd.freecad_missing"
TREE_MISMATCH: Final = "fcstd.tree_mismatch"
CAD_DOCUMENT: Final = "cad.document"
DOCUMENT_OUT: Final = "document"
DOCUMENT_PROVIDER: Final = "freecad"
DOCUMENT_METHOD: Final = "cad-app/document-export"
DOCUMENT_ROLE: Final = "document"
_OUTPUT: Final = contract_id("provider/protocol.schema.json#/$defs/CadAppDocumentExportOutput")
_SUBJECT: Final = "project"
_MESSAGE_MAX: Final = 4000
_SCOPE: Final = (
    "FreeCAD both writes and reads the document, so its readback checks the document's structure, not its solids "
    "against the STEP files, and the document holds no TechDraw page"
)


class DocumentExport(Protocol):
    """The way a build job reaches the ``freecad`` provider's ``cad-app/document-export`` hook."""

    def unserved(self) -> str | None:
        """Why no supported FreeCAD serves ``cad-app/document-export`` on this host, or None when one does. The
        build asks before any stage is sent, and plans no document when there is a reason."""
        ...

    def export_document(
        self, out_dir: Path, scene: CadAppDocumentExportInput
    ) -> HookOutcome | ProviderFailure:
        """One ``cad-app/document-export`` request of ``scene``, writing below ``out_dir``."""
        ...


@dataclass(frozen=True)
class DocumentRequest:
    """One document request: the build-tree ``role`` of the document, ``cad/<project>.FCStd``, the ``out_dir`` it
    was sent with, and the tree its document must read back as."""

    role: str
    out_dir: Path
    expected: CadAppDocumentExportOutput


def expected_tree(
    scene: CadAppDocumentExportInput, records: Mapping[str, bytes], steps: Mapping[str, str]
) -> CadAppDocumentExportOutput | Finding:
    """The tree the document of ``scene`` must read back as, from the verified build record of each of its parts,
    by part number: their solids, poses and boxes as the kernel measured them of each STEP. ``steps`` is the sha256 of
    this build's verified STEP of each part, which the part's record must name. ``build.document_refused`` when a
    part has no record, a record breaks its contract, names no STEP or another one, or measures no solid, the tree
    would hold more than ``MAX_TREE_OBJECTS`` objects, or the scene has no tree. ``fcstd.label_collision``, naming
    both objects, when two of its objects would share a Label (C-46). Both are warnings: no request is sent, the
    role is ``output.missing`` and the build goes on to its receipt."""
    found: dict[str, PartBuildRecord] = {}
    for part in scene.parts:
        raw = records.get(part.pn)
        if raw is None:
            return _refused(f"{part.pn} has no verified build record, so its solids aren't known")
        try:
            record = parsed_part_record(part.pn, raw)
        except KernelStagingError as refused:
            return _refused(refused.message)
        unbound = _step_unbound(part.pn, record, steps.get(part.pn))
        if unbound is not None:
            return _refused(unbound)
        found[part.pn] = record
    counted = expected_object_count(scene, {pn: record.metrics.solids for pn, record in found.items()})
    if counted > MAX_TREE_OBJECTS:
        return _refused(
            f"its tree would hold {counted} objects, past the {MAX_TREE_OBJECTS} a read-back tree holds"
        )
    try:
        measured = measured_solids(found)
        return expected_document_tree(scene, measured.solids, measured.poses, measured.bounds)
    except LabelCollisionError as collision:
        message = f"the build has no FreeCAD document: {collision}"
        return warning(LABEL_COLLISION, DOCUMENT_PROVIDER, message[:_MESSAGE_MAX], subject=_SUBJECT)
    except DocumentTreeError as refused:
        return _refused(str(refused))


def _step_unbound(pn: str, record: PartBuildRecord, sha256: str | None) -> str | None:
    """Why ``record`` doesn't measure this build's STEP of ``pn``, whose verified sha256 is ``sha256``: it lists no
    canonical STEP entry ``parts/<pn>.step``, more than one, or one of other bytes. None when it names that STEP."""
    path = f"parts/{pn}.step"
    entries = [output for output in record.outputs if output.path == path]
    if len(entries) != 1:
        return f"the build record of {pn} lists {len(entries)} entries at {path}, so it names no one STEP it measured"
    if sha256 is None or entries[0].sha256 != sha256:
        return f"the build record of {pn} measured another STEP than this build's, so its solids aren't this build's"
    return None


def exported(request: DocumentRequest, outcome: HookOutcome | ProviderFailure) -> VerifiedArtifact | Finding:
    """The document of ``outcome``, the reply to ``request``, when the module's rules credit it, else the finding
    that says why not: a warning for a request the host couldn't send, an error for a reply that isn't credited."""
    if isinstance(outcome, ProviderFailure):
        found = failure_finding(outcome, DOCUMENT_PROVIDER, "cad-app", "document-export")
        message = f"the build has no FreeCAD document: its {DOCUMENT_METHOD} request wasn't sent: {found.code}: {found.message}"
        return warning(DOCUMENT_FAILED, DOCUMENT_PROVIDER, message[:_MESSAGE_MAX], subject=_SUBJECT)
    if outcome.failure is not None:
        found = failure_finding(outcome.failure, DOCUMENT_PROVIDER, "cad-app", "document-export")
        return _failed(f"failed: {found.code}: {found.message}")
    if outcome.coverage != PASS:
        return _failed(
            f"has the coverage {outcome.coverage}" + (f": {outcome.reason}" if outcome.reason else "")
        )
    raw: Any = (outcome.result or {}).get("output")
    if raw is None or violations(_OUTPUT, raw):
        return _failed("has no output its contract accepts")
    document = _document(request, outcome.artifacts)
    if isinstance(document, Finding):
        return document
    if raw.get("sha256") != document.sha256:
        return _failed(
            f"lists a document at {request.role} that isn't the file its read-back tree was read from"
        )
    differing = tree_differences(request.expected, CadAppDocumentExportOutput.model_validate(raw))
    if differing:
        message = f"{request.role} reads back as another tree than its scene's: {', '.join(differing)} differ"
        return error(DOCUMENT_MISMATCH, request.role, message[:_MESSAGE_MAX], subject=_SUBJECT)
    return document


def _document(
    request: DocumentRequest, artifacts: tuple[VerifiedArtifact, ...]
) -> VerifiedArtifact | Finding:
    """The one verified artifact of the reply, the document at its role below ``outDir``, holding bytes."""
    if len(artifacts) != 1:
        return _failed(f"lists {len(artifacts)} artifacts, and a document is one")
    (found,) = artifacts
    if (found.name, found.role) != (request.role, DOCUMENT_ROLE) or found.size == 0 or not found.data:
        return _failed(f"lists an artifact that isn't a document with bytes at {request.role}")
    return found


def _failed(why: str) -> Finding:
    """The error of a reply to a request that was sent, which the build doesn't credit: it fails the build."""
    message = f"the build has no FreeCAD document and no receipt: the {DOCUMENT_METHOD} reply of {DOCUMENT_PROVIDER} {why}"
    return error(DOCUMENT_FAILED, DOCUMENT_PROVIDER, message[:_MESSAGE_MAX], subject=_SUBJECT)


def _refused(why: str) -> Finding:
    message = f"the build has no FreeCAD document: {why}"
    return warning(DOCUMENT_REFUSED, DOCUMENT_PROVIDER, message[:_MESSAGE_MAX], subject=_SUBJECT)


def freecad_missing(why: str) -> Finding:
    """The warning of a build that plans no document because no supported FreeCAD serves the hook here: ``why``
    says what the host found instead (design-v8.7 §22, No FreeCAD)."""
    message = f"the build plans no FreeCAD document: no supported FreeCAD serves {DOCUMENT_METHOD} on this host: {why}"
    return warning(FREECAD_MISSING, DOCUMENT_PROVIDER, message[:_MESSAGE_MAX], subject=_SUBJECT)


def document_result(role: str | None, found: Finding | None) -> CheckResult:
    """The ``cad.document`` result of a build: ``pass`` for the credited document at ``role`` when ``found`` is None,
    ``fail`` for a tree that isn't the expected one (``fcstd.tree_mismatch``) or a Label collision, else ``unknown``
    with the code of the finding that left the build with no credited document."""
    if found is None:
        return _document_check(CheckResultStatus.pass_, f"{role} reads back as the tree of its scene")
    if found.code == DOCUMENT_MISMATCH:
        return _document_check(CheckResultStatus.fail, found.message, code=TREE_MISMATCH)
    if found.code == LABEL_COLLISION:
        return _document_check(CheckResultStatus.fail, found.message, code=LABEL_COLLISION)
    return _document_check(CheckResultStatus.unknown, found.message, code=found.code)


def _document_check(status: CheckResultStatus, said: str, code: str | None = None) -> CheckResult:
    """One ``cad.document`` result on the project, whose message ends with what the check covers."""
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CAD_DOCUMENT,
        subject=_SUBJECT,
        status=status,
        reason=code,
        message=f"{said}. {_SCOPE}"[:_MESSAGE_MAX],
    )
