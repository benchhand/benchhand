# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``recheck.verify`` tool body (spec 013, FR-064).

It runs ``recheck.verify.verify`` in the call's project, in staged mode or, with ``committed``, in committed
mode. It holds no lock and changes nothing. A verdict is ``ok`` with the verdict as the payload and its findings
as the envelope's; the envelope's verdict is ``pass`` for a payload status of ``pass`` or ``not_required`` and
``fail`` for ``fail``. A HEAD that moved during capture, and a committed verify of an unborn HEAD, are
``refused`` with their one finding and no payload. A malformed stamp or product record, a read limit, a snapshot
Git can't give, Git that can't be run, or a call with no project is an ``error`` with one finding and no payload."""

from __future__ import annotations

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus, Verdict
from benchhand_contracts.models.recheck.verify_schema import RecheckVerifyArguments

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.recheck.git import SNAPSHOT_MOVED
from benchhand_core.recheck.verify import NO_TARGET, RecheckMode, RecheckStatus, verify
from benchhand_core.record import documents
from benchhand_core.record.finding import error

__all__ = ["TOOL", "recheck_verify_body"]

TOOL = "recheck.verify"

_NO_PROJECT = "the call names no project, so there is no record to verify"
_REFUSED = "Nothing was judged; the finding says why"
_MOVED = "Verify again once HEAD stays put"
_NO_COMMIT = "Verify the staged record instead, as HEAD has no commit to judge"
_REFUSALS = frozenset({SNAPSHOT_MOVED, NO_TARGET})
"""The codes of a refusal that gives no verdict; every other finding without a verdict is an ``error``."""


def _refused(finding: Finding, arguments: RecheckVerifyArguments) -> Envelope:
    if finding.code == SNAPSHOT_MOVED:
        again = EnvelopeNextAction(
            tool=TOOL, arguments={"committed": arguments.committed}, reason=_MOVED, needs_user=False
        )
    else:
        again = EnvelopeNextAction(tool=TOOL, arguments={}, reason=_NO_COMMIT, needs_user=False)
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=[finding], reason=_REFUSED, next_actions=[again])
    )


def recheck_verify_body() -> ToolBody:
    """The body of ``recheck.verify``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, RecheckVerifyArguments):
            raise TypeError("recheck.verify runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            finding = error(NO_PROJECT, documents.PRODUCT.path, _NO_PROJECT)
            return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))
        mode = RecheckMode.committed if arguments.committed else RecheckMode.staged
        result = verify(root, mode)
        if isinstance(result, Finding):
            if result.code in _REFUSALS:
                return _refused(result, arguments)
            return build(ResultParts(status=EnvelopeStatus.error, findings=[result]))
        verdict = Verdict.fail if result.status is RecheckStatus.fail else Verdict.pass_
        return build(
            ResultParts(
                status=EnvelopeStatus.ok,
                findings=[
                    Finding.model_validate(finding.model_dump(mode="json", exclude_none=True))
                    for finding in result.findings
                ],
                payload=result.model_dump(mode="json", by_alias=True, exclude_none=True),
                check=[verdict],
            )
        )

    return body
