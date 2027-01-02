# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``readback`` result of a made part, from the kernel's read-back record (design-v8.7 §2 Expected set, §9
Binding; §14 M3.2).

The record's ``readback`` is what the kernel measured when it read the part's STEP file back: whether the shape is
valid, whether the solid count equals the count its request expects, and whether the GLB depicts the STEP shape. The
check judges it:

- ``pass`` only when the shape is valid, the solid count matches and the GLB agrees;
- ``fail`` when the shape isn't valid or its solid count differs, a fact about the part;
- ``unknown`` when the GLB's agreement abstained (``agreement: unknown``, which the record states is never a pass),
  and when the part has no record that can be read as the build's own, with ``readback.record_unread``.

A part reused from the part cache is judged from its entry's record, which the build hashed and bound to the bytes it
copied (design-v8.7 §9 Binding), exactly as a part this build made is."""

from __future__ import annotations

from typing import Final

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.record.part_build_schema import Agreement, PartBuildRecord

__all__ = [
    "AGREEMENT_UNKNOWN",
    "CHECK",
    "INVALID",
    "RECORD_UNREAD",
    "SOLIDS_MISMATCH",
    "readback_result",
]

CHECK: Final = "readback"
RECORD_UNREAD: Final = "readback.record_unread"
INVALID: Final = "readback.invalid"
SOLIDS_MISMATCH: Final = "readback.solids_mismatch"
AGREEMENT_UNKNOWN: Final = "readback.agreement_unknown"


def _result(pn: str, status: CheckResultStatus, code: str | None, message: str) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject=pn,
        status=status,
        reason=code,
        message=message,
    )


def readback_result(pn: str, record: PartBuildRecord | str, glb_unbound: str | None = None) -> CheckResult:
    """The ``readback`` result of the part ``pn``, judged from its build ``record``, or from ``record`` as the reason
    there is none that can be read as the build's own. ``glb_unbound`` is why the GLB the record's agreement is of
    isn't the one the build verified, so that agreement credits nothing; None when it is."""
    if isinstance(record, str):
        message = f"{pn}'s build record can't be read as this build's own, so its STEP model isn't confirmed: {record}. Build again"
        return _result(pn, CheckResultStatus.unknown, RECORD_UNREAD, message)
    read = record.readback
    if not read.valid:
        return _result(
            pn,
            CheckResultStatus.fail,
            INVALID,
            f"{pn}'s STEP model was read back and isn't a valid solid. Check the model for gaps or self-intersections",
        )
    if not read.solids_match:
        message = (
            f"{pn}'s STEP model reads back with {record.metrics.solids} solid(s), not the number the model is "
            "expected to have"
        )
        return _result(pn, CheckResultStatus.fail, SOLIDS_MISMATCH, message)
    if read.agreement is not Agreement.agree:
        message = (
            f"{pn}'s STEP model reads back valid, but whether its 3D preview (GLB) matches it couldn't be decided, "
            "so it isn't confirmed"
        )
        return _result(pn, CheckResultStatus.unknown, AGREEMENT_UNKNOWN, message)
    if glb_unbound is not None:
        message = (
            f"{pn}'s STEP model reads back valid, but the 3D preview (GLB) it was compared with can't be shown to "
            f"be the one the build kept, which may be missing, so it isn't confirmed: {glb_unbound}"
        )
        return _result(pn, CheckResultStatus.unknown, AGREEMENT_UNKNOWN, message)
    message = (
        f"{pn}'s STEP model reads back valid with the {record.metrics.solids} solid(s) expected, and its 3D "
        "preview (GLB) matches it"
    )
    return _result(pn, CheckResultStatus.pass_, None, message)
