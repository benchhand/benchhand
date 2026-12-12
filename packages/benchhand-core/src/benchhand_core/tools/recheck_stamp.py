# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``recheck.stamp`` tool body (spec 013, FR-064).

It holds the project lock and runs ``recheck.stamp.stamp`` in the call's project. A written stamp is ``ok``
with the stamp as the envelope's payload. A refusal of the stamp is ``refused`` with its one finding. A read
limit, a snapshot Git can't give, Git that can't be run, a lock another holder keeps, or a call with no project
is an ``error`` with one finding and no payload; none of them writes anything."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding

from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.recheck.git import GIT_UNAVAILABLE, READ_LIMIT, SNAPSHOT_UNAVAILABLE
from benchhand_core.recheck.stamp import Assessor, pinned_assessment, stamp
from benchhand_core.record import documents
from benchhand_core.record.finding import error
from benchhand_core.storage.lock import ProjectLock, StorageBusyError

__all__ = ["TOOL", "recheck_stamp_body"]

TOOL = "recheck.stamp"

_NO_PROJECT = "the call names no project, so there is no staged record to stamp"
_REFUSED = "The stamp wasn't written; the finding says why"
_AGAIN = "Stamp again once the finding is resolved and the record is staged"
_ERRORS = frozenset({GIT_UNAVAILABLE, READ_LIMIT, SNAPSHOT_UNAVAILABLE})
"""The codes FR-064 gives as ``status: error``; every other refusal of the stamp is ``refused``."""


def _envelope(status: str, findings: tuple[Finding, ...], **fields: Any) -> Envelope:
    wire = {
        "status": status,
        "warm": True,
        "warm_reason": NO_PROVIDER_RAN,
        "findings": [finding.to_wire() for finding in findings],
        "next_actions": [],
        **fields,
    }
    return Envelope.model_validate(wire)


def _refused(finding: Finding) -> Envelope:
    if finding.code in _ERRORS:
        return _envelope("error", (finding,))
    again = {"tool": TOOL, "arguments": {}, "reason": _AGAIN, "needs_user": False}
    return _envelope("refused", (finding,), reason=_REFUSED, next_actions=[again])


def recheck_stamp_body(
    assessor: Assessor = pinned_assessment,
    today: Callable[[], datetime.date] = datetime.date.today,
) -> ToolBody:
    """The body of ``recheck.stamp``, assessing the pinned record with ``assessor`` on the day ``today`` gives."""

    def body(call: CallState) -> Envelope:
        root: Path | None = call.context.project_root
        if root is None:
            return _envelope("error", (error(NO_PROJECT, documents.PRODUCT.path, _NO_PROJECT),))
        try:
            with ProjectLock.hold(root) as lock:
                stamped = stamp(root, lock, today=today(), assessor=assessor)
        except StorageBusyError as busy:
            return _envelope("error", (busy.finding(),))
        if isinstance(stamped, Finding):
            return _refused(stamped)
        return _envelope("ok", (), payload=stamped.model_dump(mode="json", by_alias=True, exclude_none=True))

    return body
