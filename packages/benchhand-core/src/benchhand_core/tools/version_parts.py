# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.parts`` tool body (spec 003, FR-050 to FR-053; data-model.md "`version.parts`"; bead bhn-90es).

It runs ``storage.parts.read_version_parts`` in the call's project, for the version the call names or the latest
one, and the one part ``pn`` when it names one, under the storage choice of ``design/product.yaml``. It holds no lock
and changes nothing. Every file the read took in is reported through the call's ``ToolReport`` with the sha256 of the
bytes read, so the stamp names it (FR-051): ``design/product.yaml`` and the service's ``files_read``, a refusal's
included. The stamp names the files that can change the result (spec 003, FR-051, scope note of 2026-12-21): a
manifest refused as not the one the collision check read is not recorded, so the stamp names the first. It calls no
provider.

A read is ``ok`` with the ``VersionPartsPayload`` as the payload. Every refusal is an envelope with no payload
(FR-052): a label collision, a precondition the user resolves, is ``refused`` with its finding's message as the reason
and its action as the next action; any other refusal of the parts service (``version.not_sealed``,
``version.part_unknown``, a missing or changed file) and a product record that can't be read are ``error`` with their
findings, the first actionable one first. A file that can't be read for another reason is ``version.read_failed``,
naming only its errno, so no storage error is raised to the chain. A call with no project is an ``error``.

With the ``record-migration`` flag the edge turned on (``CallFacts.enabled_flags``), the prototype's sealed history
under ``hw/`` is read where it lies (FR-005), and a prototype-only project, one with ``hw/`` and no ``design/``, has
no product record to read: its read takes the default storage choice. With the flag off nothing under ``hw/`` is
read."""

from __future__ import annotations

import errno as errnos

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.version.parts_schema import VersionPartsInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error
from benchhand_core.storage.labels import LABEL_COLLISION
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.parts import PartsRefusedError, read_version_parts
from benchhand_core.tools.version_reads import refusal, report_reads, storage_choice

__all__ = ["READ_FAILED", "TOOL", "version_parts_body"]

TOOL = "version.parts"
READ_FAILED = "version.read_failed"
RECORD_MIGRATION = "record-migration"
"""The flag that reads the prototype's sealed history under ``hw/`` (spec 003, FR-005)."""

_NO_PROJECT = "the call names no project, so there is no sealed version to read"
_REFUSED = frozenset({LABEL_COLLISION})


def _read_failed(failure: OSError) -> Finding:
    name = errnos.errorcode.get(failure.errno or 0, "an unknown error")
    return Finding.model_validate(
        {
            "code": READ_FAILED,
            "severity": "error",
            "subject": "versions",
            "message": f"A file of the sealed versions couldn't be read ({name}), so their parts can't be listed.",
            "action": "Restore the sealed versions from a copy or a Git checkout, then read the parts again.",
        }
    )


def _prototype_only(layout: ProjectLayout) -> bool:
    """Whether the project is the prototype's alone, read with the record-migration flag: ``hw/`` and no
    ``design/``."""
    legacy = layout.legacy_root
    return legacy is not None and legacy.is_dir() and not layout.design.is_dir()


def _error(findings: list[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings))


def version_parts_body() -> ToolBody:
    """The body of ``version.parts``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, VersionPartsInput):
            raise TypeError("version.parts runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return _error([error(NO_PROJECT, documents.PRODUCT.path, _NO_PROJECT)])
        layout = ProjectLayout(root, legacy_record=RECORD_MIGRATION in call.facts.enabled_flags)
        try:
            choice = None if _prototype_only(layout) else storage_choice(call, layout)
            found = read_version_parts(
                layout, version=arguments.version, pn=arguments.pn, sealed_binaries=choice
            )
        except RecordError as failure:
            return _error(failure.findings())
        except PartsRefusedError as refused:
            report_reads(call.report, refused.files_read)
            return refusal(TOOL, refused.findings, _REFUSED)
        except OSError as failure:
            return _error([_read_failed(failure)])
        report_reads(call.report, found.files_read)
        payload = found.payload.model_dump(mode="json", by_alias=True, exclude_none=True)
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))

    return body
