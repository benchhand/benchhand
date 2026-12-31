# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.verify`` tool body (design-v8.7 §5 Verify; bead bhn-hdcaj.7, M4.7).

:func:`version_store_verify_body` runs :func:`~benchhand_core.release.verify.verify_version` on the open project:
``ok`` with the version, its commit, each check's verdict, the release's zip, the untagged zips of ``exports/`` and
every finding. The envelope's verdict is the weakest check's, a ``warn`` counting as a pass. No open project, or no
saved version of the name, is an ``error``. Spec 003's re-hash of a sealed version went with the old layout (M5.7
slice (f2))."""

from __future__ import annotations

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.version.verify_schema import VersionVerifyInput, VersionVerifyPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.order import order_findings
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.record.finding import error
from benchhand_core.release.verify import Verified, verify_version

__all__ = ["TOOL", "version_store_verify_body"]

TOOL = "version.verify"
V8_NO_PROJECT = "verify.no_project"
_CHECK_VERDICT = {
    "pass": Verdict.pass_,
    "warn": Verdict.pass_,
    "not_assessed": Verdict.not_assessed,
    "fail": Verdict.fail,
}


def _error(findings: list[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=findings))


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
