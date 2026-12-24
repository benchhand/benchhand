# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A whole build's FreeCAD document: the ``cad-app/document-export`` request and the check of its reply (design-v8.7
§22, O26, C-45; M4.18, bead bhn-hdcaj.18).

After a build's ``assemble`` stage, :func:`~benchhand_core.kernel.build_job.build_version` derives the version's scene
(:func:`~benchhand_core.freecad.document_input.document_input`) and the tree its document must read back as
(:func:`expected_tree`: :func:`~benchhand_core.freecad.document_tree.expected_document_tree` of the solids, poses and
boxes the kernel measured into each part's build record), and sends the scene to the ``freecad`` provider with a new
folder of its own, ``document/``, as ``outDir``. :func:`exported` then credits the document only when:

- the call was sent and its coverage is ``pass``;
- its ``output`` is a ``CadAppDocumentExportOutput`` that the contract accepts;
- it lists exactly one verified artifact, of role ``document``, at ``cad/<project>.FCStd`` below ``outDir``, that
  holds bytes;
- and its read-back tree is the expected tree (:func:`~benchhand_core.freecad.document_tree.tree_differences`).

Any other reply gives no document: ``build.document_failed`` for a reply that isn't a document, and
``build.document_mismatch``, an error, for a document whose tree isn't the expected one, naming what differs. The
build plans the document's role, so a document it didn't credit is ``output.missing``, never present.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    CadAppDocumentExportOutput,
)

from benchhand_core.freecad.document_input import DOCUMENT_REFUSED
from benchhand_core.freecad.document_tree import (
    DocumentTreeError,
    expected_document_tree,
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
    "DOCUMENT_FAILED",
    "DOCUMENT_MISMATCH",
    "DOCUMENT_OUT",
    "DOCUMENT_PROVIDER",
    "DocumentExport",
    "DocumentRequest",
    "expected_tree",
    "exported",
]

DOCUMENT_FAILED: Final = "build.document_failed"
DOCUMENT_MISMATCH: Final = "build.document_mismatch"
DOCUMENT_OUT: Final = "document"
DOCUMENT_PROVIDER: Final = "freecad"
DOCUMENT_METHOD: Final = "cad-app/document-export"
DOCUMENT_ROLE: Final = "document"
_OUTPUT: Final = (
    "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/CadAppDocumentExportOutput"
)
_SUBJECT: Final = "project"
_MESSAGE_MAX: Final = 4000


class DocumentExport(Protocol):
    """The way a build job reaches the ``freecad`` provider's ``cad-app/document-export`` hook."""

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
    scene: CadAppDocumentExportInput, records: Mapping[str, bytes]
) -> CadAppDocumentExportOutput | Finding:
    """The tree the document of ``scene`` must read back as, from the verified build record of each of its parts,
    by part number: their solids, poses and boxes as the kernel measured them of each STEP. ``build.document_refused``
    when a part has no record, a record breaks its contract or measures no solid, or the scene has no tree."""
    found = {}
    for part in scene.parts:
        raw = records.get(part.pn)
        if raw is None:
            return _refused(f"{part.pn} has no verified build record, so its solids aren't known")
        try:
            found[part.pn] = parsed_part_record(part.pn, raw)
        except KernelStagingError as refused:
            return _refused(refused.message)
    try:
        measured = measured_solids(found)
        return expected_document_tree(scene, measured.solids, measured.poses, measured.bounds)
    except DocumentTreeError as refused:
        return _refused(str(refused))


def exported(request: DocumentRequest, outcome: HookOutcome | ProviderFailure) -> VerifiedArtifact | Finding:
    """The document of ``outcome``, the reply to ``request``, when the module's rules credit it, else the finding
    that says why not."""
    failure = outcome if isinstance(outcome, ProviderFailure) else outcome.failure
    if failure is not None:
        found = failure_finding(failure, DOCUMENT_PROVIDER, "cad-app", "document-export")
        return _failed(f"the call failed: {found.code}: {found.message}")
    assert isinstance(outcome, HookOutcome)
    if outcome.coverage != PASS:
        return _failed(
            f"its coverage is {outcome.coverage}" + (f": {outcome.reason}" if outcome.reason else "")
        )
    raw: Any = (outcome.result or {}).get("output")
    if raw is None or violations(_OUTPUT, raw):
        return _failed("it has no output its contract accepts")
    document = _document(request, outcome.artifacts)
    if isinstance(document, Finding):
        return document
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
        return _failed(f"it lists {len(artifacts)} artifacts, and a document is one")
    (found,) = artifacts
    if (found.name, found.role) != (request.role, DOCUMENT_ROLE) or found.size == 0 or not found.data:
        return _failed(f"its artifact isn't a document with bytes at {request.role}")
    return found


def _failed(why: str) -> Finding:
    message = f"the build has no FreeCAD document: the {DOCUMENT_METHOD} reply of {DOCUMENT_PROVIDER} {why}"
    return warning(DOCUMENT_FAILED, DOCUMENT_PROVIDER, message[:_MESSAGE_MAX], subject=_SUBJECT)


def _refused(why: str) -> Finding:
    message = f"the build has no FreeCAD document: {why}"
    return warning(DOCUMENT_REFUSED, DOCUMENT_PROVIDER, message[:_MESSAGE_MAX], subject=_SUBJECT)
