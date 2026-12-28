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
yet, so the body verifies as with the flag off, its default. A ``version`` that isn't a sealed label, such as a
semver, is ``version.not_sealed``; ``recompose`` has no release to compose on this layout and is ignored.

On a project that ``benchhand.toml`` marks, :func:`version_store_verify_body` runs
:func:`~benchhand_core.release.verify.verify_version` instead (design-v8.7 §5 Verify; bead bhn-hdcaj.7, M4.7): ``ok``
with the version, its commit, each check's verdict, the release's zip, the untagged zips of ``exports/`` and every
finding. The envelope's verdict is the weakest check's, a ``warn`` counting as a pass. No open project, or no saved
version of the name, is an ``error``."""

from __future__ import annotations

import re

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.version.verify_schema import (
    BundleVerdict,
    VersionVerifyInput,
    VersionVerifyPayload,
)

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.order import order_findings
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.kernel.version_reads import report_reads, storage_choice
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error
from benchhand_core.release.verify import Verified, verify_version
from benchhand_core.storage.baseline import NOT_SEALED
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.verify import BYTES_ABSENT
from benchhand_core.storage.version_verify import BundleVerification, latest_label, verify_version_bundles

__all__ = ["TOOL", "version_store_verify_body", "version_verify_body"]

TOOL = "version.verify"
V8_NO_PROJECT = "verify.no_project"
_LABEL = re.compile(r"v[1-9][0-9]*")
_CHECK_VERDICT = {
    "pass": Verdict.pass_,
    "warn": Verdict.pass_,
    "not_assessed": Verdict.not_assessed,
    "fail": Verdict.fail,
}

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
        if arguments.version is not None and not _LABEL.fullmatch(arguments.version):
            message = (
                f"{arguments.version} isn't a sealed version's label, so there is no sealed version to verify"
            )
            return _error([error(NOT_SEALED, ".", message, subject=arguments.version)])
        layout = ProjectLayout(root)
        try:
            choice = storage_choice(call, layout)
        except RecordError as failure:
            return _error(failure.findings())
        version = arguments.version or latest_label(layout)
        found = verify_version_bundles(layout, version=version, sealed_binaries=choice)
        report_reads(call.report, found.reads)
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


def _payload(verified: Verified) -> dict[str, object]:
    payload: dict[str, object] = {
        "version": verified.version,
        "version_commit": verified.version_commit,
        "checks": [{"check": each.check, "verdict": each.verdict} for each in verified.checks],
        "untagged": list(verified.untagged),
        "findings": [
            finding.model_dump(mode="json", exclude_none=True)
            for finding in order_findings(verified.findings)
        ],
    }
    if verified.zip is not None:
        zipped = verified.zip
        held: dict[str, object] = {"name": zipped.name, "sha256": zipped.sha256, "present": zipped.present}
        if zipped.recomposed is not None:
            held["recomposed"] = zipped.recomposed
        payload["zip"] = held
    return VersionVerifyPayload.model_validate(payload).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )


def version_store_verify_body() -> ToolBody:
    """The body of ``version.verify`` on a v8 project."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, VersionVerifyInput):
            raise TypeError("version.verify runs only on its validated arguments")
        root = call.context.project_root
        opened = None if root is None else inspect_project(root)
        if not isinstance(opened, Opened):
            message = "the call names no open project, so there is no version to verify"
            return _error([error(V8_NO_PROJECT, ".", message)])
        verified = verify_version(opened, arguments.version, recompose=arguments.recompose is True)
        if isinstance(verified, Finding):
            return _error([verified])
        return build(
            ResultParts(
                status=EnvelopeStatus.ok,
                findings=order_findings(verified.findings),
                payload=_payload(verified),
                check=[_CHECK_VERDICT[each.verdict] for each in verified.checks],
            )
        )

    return body
