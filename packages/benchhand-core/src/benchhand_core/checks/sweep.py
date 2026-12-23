# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``joint_sweep`` results of a build, from the kernel's sweep reply (design-v8.7 §2 Check results, §6 Motion
sweeps, §14 M3.12; C-23).

The kernel gives one subject for each side of each revolute or prismatic joint, and one for each fixed joint. This
module turns each into one :class:`CheckResult`, for the subject ``<joint>/low``, ``<joint>/high`` or, for a fixed
joint, the joint's id (:func:`benchhand_core.checks.expected.sweep_subject`):

- ``pass`` carries ``measured``, the quantity ``travel`` in the joint's unit: the authored travel, from ``nominal`` to
  the end of that side of the range;
- ``fail`` with ``sweep.collision`` carries ``measured`` too, the travel certified clear up to the first collision,
  and its message names the pose and the pair;
- ``unknown`` with ``sweep.clearance_unbounded`` or ``sweep.fit_boundary`` carries no ``measured``: a bound that
  isn't certified is no travel;
- a fixed joint is ``not_applicable`` with ``joint.fixed``, which the registry declares for it.

The reply is read against the record's joint table, and a reply that contradicts it is never credited: a subject
for a joint the record doesn't have, a fixed joint swept or a moving joint left out as fixed, a unit that isn't the
joint's, a ``pass`` whose travel isn't the side's authored travel, and a ``fail`` whose pose or clear travel lies
beyond it or whose clear travel passes its pose, are each ``unknown`` with ``sweep.reply_inconsistent``. A side the
reply leaves out gets no result here, and matching records it ``unknown`` with ``check.not_run``. What the result
says about a requirement is M4.5's: the check reports the travel, and ``requirements_met`` judges it."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.assembly_schema import ProjectJoint, ProjectJointType
from benchhand_contracts.models.provider.protocol_schema import (
    KernelSweepBoundary,
    KernelSweepFail,
    KernelSweepFixed,
    KernelSweepPass,
    KernelSweepUnknown,
)

from benchhand_core.checks.expected import JOINT_FIXED, SWEEP_SIDES, sweep_subject

__all__ = [
    "CHECK",
    "CLEARANCE_UNBOUNDED",
    "COLLISION",
    "FIT_BOUNDARY",
    "QUANTITY",
    "REPLY_INCONSISTENT",
    "SweepSubject",
    "authored_travel",
    "sweep_results",
]

CHECK: Final = "joint_sweep"
QUANTITY: Final = "travel"
COLLISION: Final = "sweep.collision"
CLEARANCE_UNBOUNDED: Final = "sweep.clearance_unbounded"
FIT_BOUNDARY: Final = "sweep.fit_boundary"
REPLY_INCONSISTENT: Final = "sweep.reply_inconsistent"

SweepSubject = KernelSweepPass | KernelSweepFail | KernelSweepBoundary | KernelSweepUnknown | KernelSweepFixed
_Swept = KernelSweepPass | KernelSweepFail | KernelSweepBoundary | KernelSweepUnknown

_UNITS: Final = {ProjectJointType.revolute: "deg", ProjectJointType.prismatic: "mm"}
# What two floats that are one number through JSON differ by: relative, and absolute for a travel of zero.
_TOLERANCE: Final = 1e-9


def authored_travel(joint: ProjectJoint, side: str) -> float:
    """The authored travel of one ``side`` of ``joint``: ``|end of the range - nominal|``, toward the range's minimum
    for ``low`` and its maximum for ``high`` (design-v8.7 §6 Motion sweeps)."""
    end = joint.range[SWEEP_SIDES.index(side)]
    return abs(end - joint.nominal)


def sweep_results(joints: Mapping[str, ProjectJoint], subjects: Iterable[SweepSubject]) -> list[CheckResult]:
    """One result for each of the kernel's ``subjects``, in its order, read against ``joints``, the record's joint
    table by id. A pair the reply doesn't name has no result here."""
    return [_result(joints.get(subject.joint), subject) for subject in subjects]


def _result(joint: ProjectJoint | None, subject: SweepSubject) -> CheckResult:
    if joint is None:
        return _inconsistent(subject, f"the record has no joint {subject.joint}")
    if isinstance(subject, KernelSweepFixed):
        return _fixed(joint, subject)
    problem = _contradiction(joint, subject)
    if problem is not None:
        return _inconsistent(subject, problem)
    if isinstance(subject, KernelSweepPass):
        return _passed(subject)
    if isinstance(subject, KernelSweepFail):
        return _failed(subject)
    return _unknown(subject)


def _subject_of(subject: SweepSubject) -> str:
    if isinstance(subject, KernelSweepFixed):
        return subject.joint
    return sweep_subject(subject.joint, subject.side.value)


@dataclass(frozen=True)
class _Verdict:
    """How a subject reads: its ``status``, the ``code`` that says why, its ``report`` and any ``measured`` travel."""

    status: CheckResultStatus
    code: str | None = None
    report: dict[str, Any] | None = None
    measured: CheckResultMeasured | None = None


def _record(subject: SweepSubject, verdict: _Verdict, message: str) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject=_subject_of(subject),
        status=verdict.status,
        reason=verdict.code,
        measured=verdict.measured,
        message=message,
        report=verdict.report,
    )


def _travel(value: float, unit: str) -> CheckResultMeasured:
    return CheckResultMeasured(quantity=QUANTITY, value=value, unit=Units(unit))


def _inconsistent(subject: SweepSubject, problem: str) -> CheckResult:
    message = f"the kernel's sweep of {_subject_of(subject)} contradicts the record: {problem}, so nothing is credited"
    return _record(
        subject, _Verdict(CheckResultStatus.unknown, REPLY_INCONSISTENT, {"problem": problem}), message
    )


def _fixed(joint: ProjectJoint, subject: KernelSweepFixed) -> CheckResult:
    if joint.type is not ProjectJointType.fixed:
        return _inconsistent(
            subject, f"{subject.joint} is a {joint.type.value} joint, and the kernel left it out as fixed"
        )
    message = f"{subject.joint} is a fixed joint, so it has no travel to sweep"
    return _record(subject, _Verdict(CheckResultStatus.not_applicable, JOINT_FIXED), message)


def _contradiction(joint: ProjectJoint, subject: _Swept) -> str | None:
    """What a swept ``subject`` says that the record's ``joint`` contradicts, else None."""
    if joint.type is ProjectJointType.fixed:
        return f"{subject.joint} is a fixed joint, and the kernel swept it"
    if subject.unit.value != _UNITS[joint.type]:
        return f"{subject.joint} is a {joint.type.value} joint, and the kernel reports its travel in {subject.unit.value}"
    authored = authored_travel(joint, subject.side.value)
    if isinstance(subject, KernelSweepPass):
        return None if _same(subject.measured, authored) else _pass_problem(subject, authored)
    if isinstance(subject, KernelSweepFail):
        return _fail_problem(subject, authored)
    return None


def _same(left: float, right: float) -> bool:
    return math.isclose(left, right, rel_tol=_TOLERANCE, abs_tol=_TOLERANCE)


def _pass_problem(subject: KernelSweepPass, authored: float) -> str:
    return f"it passes with a travel of {subject.measured} {subject.unit.value}, and the authored travel is {authored}"


def _fail_problem(subject: KernelSweepFail, authored: float) -> str | None:
    pose, clear = subject.collision.pose, subject.measured
    if not (math.isfinite(pose) and pose <= authored + _TOLERANCE):
        return f"the collision is at {pose} {subject.unit.value}, beyond the authored travel of {authored}"
    if not (math.isfinite(clear) and clear <= pose + _TOLERANCE):
        return f"the travel clear of collision, {clear} {subject.unit.value}, passes the collision at {pose}"
    return None


def _run(subject: _Swept) -> dict[str, Any]:
    """What every swept side records, for the report: the poses taken, the mesh deflection and each fit left out."""
    return {
        "samples": subject.samples,
        "deflection_mm": subject.deflection_mm,
        "left_out": [each.id for each in subject.left_out],
    }


def _passed(subject: KernelSweepPass) -> CheckResult:
    unit = subject.unit.value
    message = (
        f"{_subject_of(subject)} swept {subject.measured:.12g} {unit} from nominal with no unintended overlap"
    )
    verdict = _Verdict(CheckResultStatus.pass_, None, _run(subject), _travel(subject.measured, unit))
    return _record(subject, verdict, message)


def _failed(subject: KernelSweepFail) -> CheckResult:
    unit, collision = subject.unit.value, subject.collision
    message = (
        f"{_subject_of(subject)} meets {collision.b} at {collision.pose:.12g} {unit}, where {collision.a} overlaps it, "
        f"and is clear to {subject.measured:.12g} {unit}"
    )
    report = {
        **_run(subject),
        "collision": {
            "pose": collision.pose,
            "a": collision.a,
            "b": collision.b,
            "overlap_mm3": collision.overlap_mm3,
        },
    }
    verdict = _Verdict(CheckResultStatus.fail, COLLISION, report, _travel(subject.measured, unit))
    return _record(subject, verdict, message)


def _unbounded(subject: KernelSweepBoundary | KernelSweepUnknown) -> list[dict[str, Any]]:
    return [{"a": each.a, "b": each.b, "from": each.from_, "to": each.to} for each in subject.unbounded or []]


def _unknown(subject: KernelSweepBoundary | KernelSweepUnknown) -> CheckResult:
    unit = subject.unit.value
    report = {**_run(subject), "unbounded": _unbounded(subject)}
    if isinstance(subject, KernelSweepBoundary):
        first = subject.boundary[0]
        report["boundary"] = [
            {"pose": each.pose, "a": each.a, "b": each.b, "interface": each.interface}
            for each in subject.boundary
        ]
        message = (
            f"{_subject_of(subject)} has an overlap of {first.a} and {first.b} on the boundary of the region of "
            f"{first.interface} at {first.pose:.12g} {unit}, so it is neither intended nor a collision"
        )
        return _record(subject, _Verdict(CheckResultStatus.unknown, FIT_BOUNDARY, report), message)
    first_gap = subject.unbounded[0]
    message = (
        f"{_subject_of(subject)} has {len(subject.unbounded)} intervals no clearance bound covers, the first of "
        f"{first_gap.a} and {first_gap.b} from {first_gap.from_:.12g} to {first_gap.to:.12g} {unit}, so its travel isn't certified"
    )
    return _record(subject, _Verdict(CheckResultStatus.unknown, CLEARANCE_UNBOUNDED, report), message)
