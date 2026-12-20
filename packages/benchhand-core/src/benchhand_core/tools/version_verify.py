# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.verify`` tool body (spec 003, FR-009 to FR-011, FR-020; ADR-0026, cut 7).

It runs ``storage.version_verify.verify_version_bundles`` in the call's project, for the version the call names
or, when it names none, for the latest sealed version alone (``latest_label``), under the storage choice of
``design/product.yaml``. One version keeps the synchronous call bounded (spec 011, FR-011): a pass over the whole
sealed history needs the job path, which this tool doesn't have yet. It holds no lock and changes nothing. Every
file it read is reported through the call's ``ToolReport``, so the stamp names it with its digest (spec 011,
FR-051): ``design/product.yaml``, each claim file and manifest, and each listed file it hashed. A file removed
between its read and its report leaves the call unstamped. A verification is ``ok``, with each bundle's verdict and every finding as the payload and the findings as
the envelope's. A bundle with no finding passes; one whose every finding is ``version.bytes_absent`` is
``not_assessed``; any other finding fails it. The envelope's verdict is the weakest bundle's, and ``fail`` when a
finding of no bundle stands, such as a label collision. A version that isn't sealed, a product record that can't
be read, and a call with no project are an ``error`` with their findings and no payload.

The prototype's sealed history under ``hw/`` is never read: the record-migration flag doesn't reach a tool body
yet, so the body verifies as with the flag off, its default."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.record.product_schema import Product, SealedBinaries
from benchhand_contracts.models.version.verify_schema import (
    BundleVerdict,
    VersionVerifyInput,
    VersionVerifyPayload,
)

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.order import order_findings
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, ToolBody
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error
from benchhand_core.record.store import decoded_text, document_from_text, read_bytes
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.verify import BYTES_ABSENT
from benchhand_core.storage.version_verify import BundleVerification, latest_label, verify_version_bundles

__all__ = ["TOOL", "version_verify_body"]

TOOL = "version.verify"

_NO_PROJECT = "the call names no project, so there is no sealed version to verify"
_ENVELOPE_VERDICT = {
    BundleVerdict.pass_: Verdict.pass_,
    BundleVerdict.not_assessed: Verdict.not_assessed,
    BundleVerdict.fail: Verdict.fail,
}


def _verdict(bundle: BundleVerification) -> BundleVerdict:
    """A bundle's verdict from its findings: no finding passes, only absent bytes is not assessed, else fail."""
    if not bundle.findings:
        return BundleVerdict.pass_
    if all(finding.code == BYTES_ABSENT for finding in bundle.findings):
        return BundleVerdict.not_assessed
    return BundleVerdict.fail


def _storage_choice(call: CallState, layout: ProjectLayout) -> SealedBinaries | None:
    """The storage choice of ``design/product.yaml``. Its bytes are reported as read, before they are decoded and
    parsed, so a record that doesn't parse is stamped too; one that is a link is stamped as its target, which is
    where the bytes came from. A product record that can't be read raises ``RecordError``."""
    path = documents.PRODUCT.path
    data = read_bytes(layout.root, path)
    _report_reads(call, {_target(layout, path): hashlib.sha256(data).hexdigest()})
    product: Product = document_from_text(documents.PRODUCT, decoded_text(path, data))
    return product.storage.sealed_binaries if product.storage else None


def _target(layout: ProjectLayout, path: str) -> str:
    """The project-relative path `path` resolves to, or `path` itself when it resolves outside the project, which
    the report then refuses."""
    try:
        return (layout.root / path).resolve().relative_to(layout.root.resolve()).as_posix()
    except (OSError, RuntimeError, ValueError):
        return path


def _report_reads(call: CallState, reads: Mapping[str, str]) -> None:
    """Report each project file read, by its project-relative path, with the sha256 of the bytes read. A refused
    one is kept as the report's refusal; one gone since its read leaves the call unstamped."""
    for path, sha256 in sorted(reads.items()):
        try:
            call.report.pre_read_input(None, path, sha256=sha256)
        except InputOutsideRoots:
            continue
        except FileNotFoundError:
            call.report.unstampable = "a verified file was removed after it was read"


def _error(findings: list[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings))


def version_verify_body() -> ToolBody:
    """The body of ``version.verify``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, VersionVerifyInput):
            raise TypeError("version.verify runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return _error([error(NO_PROJECT, documents.PRODUCT.path, _NO_PROJECT)])
        layout = ProjectLayout(root)
        try:
            choice = _storage_choice(call, layout)
        except RecordError as failure:
            return _error(failure.findings())
        version = arguments.version or latest_label(layout)
        found = verify_version_bundles(layout, version=version, sealed_binaries=choice)
        _report_reads(call, found.reads)
        if not found.bundles:
            return _error(list(found.findings))
        judged = [(bundle.path, _verdict(bundle)) for bundle in found.bundles]
        verdicts = [_ENVELOPE_VERDICT[verdict] for _path, verdict in judged]
        if len(found.findings) > sum(len(bundle.findings) for bundle in found.bundles):
            verdicts.append(Verdict.fail)  # a finding of no bundle, such as a label collision
        findings = order_findings(found.findings)
        payload = VersionVerifyPayload.model_validate(
            {
                "bundles": [{"path": path, "verdict": verdict.value} for path, verdict in judged],
                "findings": [finding.model_dump(mode="json", exclude_none=True) for finding in findings],
            }
        )
        return build(
            ResultParts(
                status=EnvelopeStatus.ok,
                findings=findings,
                payload=payload.model_dump(mode="json", by_alias=True, exclude_none=True),
                check=verdicts,
            )
        )

    return body
