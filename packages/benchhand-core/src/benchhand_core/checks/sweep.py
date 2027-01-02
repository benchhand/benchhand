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
joint's, a ``pass`` whose travel isn't exactly the side's authored travel, and a ``fail`` whose pose or clear travel lies
beyond it or whose clear travel passes its pose, are each ``unknown`` with ``sweep.reply_inconsistent``. So is a side
that leaves out a fit row the request didn't send, whole and as sent, and a ``pass`` or ``fail`` on fewer poses than
the kernel takes to reach its end or its collision: nominal, then every whole step of 1° or 1 mm, then the end. A side the
reply leaves out gets no result here. Matched against ``expected.built("joint_sweep")``, the set of a build that
ran the sweep, it is ``unknown`` with ``check.not_run``; a build that dispatched no sweep keeps ``check.not_built``. What the result
says about a requirement is M4.5's: the check reports the travel, and ``requirements_met`` judges it.

:func:`sweep_input` builds the request the build sends from the record and the scene (M3.12, bead bhn-ni4ib.13), and
:func:`not_run` gives each side ``unknown`` with ``sweep.not_run`` when the build couldn't send it or its kernel gave no
usable reply, and :func:`timed_out` gives it ``sweep.timeout`` instead when that reply is missing because the host
stopped the sweep at its hook deadline. This module runs neither."""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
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
from benchhand_contracts.models.project.interfaces_schema import (
    ProjectFitEnd,
    ProjectInterface,
    ProjectInterfaceKind,
)
from benchhand_contracts.models.provider.protocol_schema import (
    KernelJointSweepInput,
    KernelSweepBoundary,
    KernelSweepFail,
    KernelSweepFit,
    KernelSweepFixed,
    KernelSweepPass,
    KernelSweepUnknown,
)

from benchhand_core.checks.expected import JOINT_FIXED, SWEEP_SIDES, sweep_subject
from benchhand_core.checks.interference import hole_diameter_mm, max_penetration_mm
from benchhand_core.kernel.scene import Instance

__all__ = [
    "CHECK",
    "CLEARANCE_UNBOUNDED",
    "COLLISION",
    "FIT_BOUNDARY",
    "MAX_FITS",
    "NOT_RUN",
    "QUANTITY",
    "REPLY_INCONSISTENT",
    "SweepSubject",
    "authored_travel",
    "fit_regions",
    "not_run",
    "sweep_input",
    "timed_out",
    "sweep_results",
]

CHECK: Final = "joint_sweep"
QUANTITY: Final = "travel"
COLLISION: Final = "sweep.collision"
CLEARANCE_UNBOUNDED: Final = "sweep.clearance_unbounded"
FIT_BOUNDARY: Final = "sweep.fit_boundary"
REPLY_INCONSISTENT: Final = "sweep.reply_inconsistent"
NOT_RUN: Final = "sweep.not_run"
TIMEOUT: Final = "sweep.timeout"

SweepSubject = KernelSweepPass | KernelSweepFail | KernelSweepBoundary | KernelSweepUnknown | KernelSweepFixed
_Swept = KernelSweepPass | KernelSweepFail | KernelSweepBoundary | KernelSweepUnknown

_UNITS: Final = {ProjectJointType.revolute: "deg", ProjectJointType.prismatic: "mm"}
_TOUCHING: Final = (ProjectInterfaceKind.fit, ProjectInterfaceKind.contact)
"""The interface kinds whose ends touch by design, so a sweep may leave their regions out of its bound."""
_STEP: Final = 1.0
"""The first-step spacing of a sweep's poses, 1° or 1 mm from ``nominal`` (design-v8.7 §6 Motion sweeps, Samples)."""
MAX_FITS: Final = next(
    int(each.max_length)
    for each in KernelJointSweepInput.model_fields["fits"].metadata
    if getattr(each, "max_length", None) is not None
)
"""The most ``fits`` a ``joint_sweep`` request holds, as the generated contract bounds them."""


def sweep_input(
    joints: Mapping[str, ProjectJoint],
    instances: Sequence[Instance],
    interfaces: Mapping[str, ProjectInterface],
    geometry: Sequence[Any],
) -> dict[str, Any]:
    """The kernel's ``joint_sweep`` request, as JSON, for the record's ``joints`` over the scene's ``instances`` at
    nominal and the ``geometry`` of the version (``PartGeometry`` values or their JSON): every joint, a fixed one too,
    since its child rides on its parent, and each ``fit`` or ``contact`` interface once for each pair of instance
    paths its two ends name, an end naming an occurrence by its id or every occurrence of a part by its number, with
    the region each end states in its occurrence's frame. The pairs stop one past :data:`MAX_FITS`, so a scene that
    names more is refused by the contract before every pair is made. The caller validates it against the contract."""
    return {
        "operation": "joint_sweep",
        "geometry": list(geometry),
        "occurrences": [
            {"occurrence": each.path, "pn": each.pn, "placement": list(each.placement)} for each in instances
        ],
        "joints": [
            {
                "joint": ident,
                "type": joint.type.value,
                "parent": joint.parent,
                "child": joint.child,
                "axis": list(joint.axis),
                "origin": list(joint.origin),
                "nominal": joint.nominal,
                "range": list(joint.range),
            }
            for ident, joint in joints.items()
        ],
        "fits": list(itertools.islice(_every_fit(interfaces, instances), MAX_FITS + 1)),
    }


def _every_fit(
    interfaces: Mapping[str, ProjectInterface], instances: Sequence[Instance]
) -> Iterator[dict[str, Any]]:
    """The fit rows of every touching interface, by interface id, made one at a time."""
    named = _by_name(instances)
    for ident in sorted(interfaces):
        if interfaces[ident].kind in _TOUCHING:
            yield from _fits(ident, interfaces[ident], instances, named)


def _by_name(instances: Sequence[Instance]) -> dict[str, list[int]]:
    """The positions of the instances each name an interface's end can give names, in scene order: an occurrence's
    id, the last segment of its path, or its part number (``checks.interference``)."""
    named: dict[str, list[int]] = {}
    for at, instance in enumerate(instances):
        for name in dict.fromkeys((instance.path.rsplit("/", 1)[-1], instance.pn)):
            named.setdefault(name, []).append(at)
    return named


def _fits(
    ident: str, interface: ProjectInterface, instances: Sequence[Instance], named: Mapping[str, list[int]]
) -> Iterator[dict[str, Any]]:
    """One entry for each pair of instance paths ``interface`` stands for, ``a`` before ``b``. A press fit, a ``fit``
    with no region and limits on both sides, carries its mating surfaces and the most depth they explain
    (:func:`benchhand_core.checks.interference.max_penetration_mm`), unless the pair also reads the other way round,
    which says no hole."""
    regions = {
        f"{side}_region": {"min": list(end.region.min), "max": list(end.region.max)}
        for side, end in (("a", interface.a), ("b", interface.b))
        if end.region is not None
    }
    depth = None
    if interface.kind is ProjectInterfaceKind.fit and not regions:
        depth = max_penetration_mm(interface.fit)
    ends_a, ends_b = named.get(interface.a.occ, ()), named.get(interface.b.occ, ())
    for at_a in ends_a:
        for at_b in ends_b:
            a, b = instances[at_a], instances[at_b]
            if b.path == a.path:
                continue
            row = {"id": ident, "kind": interface.kind.value, "a": a.path, "b": b.path, **regions}
            if depth is not None and interface.fit is not None and not (at_b in ends_a and at_a in ends_b):
                row["surfaces"] = _surfaces(interface, a.path, b.path, depth)
            yield row


def fit_regions(
    ident: str, interface: ProjectInterface, instances: Sequence[Instance], one: str, other: str
) -> list[dict[str, Any]]:
    """The rows of the touching ``interface`` that pair the instance paths ``one`` and ``other``, with the regions its
    ends state, as a part's own insertion path takes them (``KernelReachFit``): none for an interface of another kind
    or one that states no region, which explains nothing."""
    if interface.kind not in _TOUCHING:
        return []
    rows = _fits(ident, interface, instances, _by_name(instances))
    keep = ("id", "a", "b", "a_region", "b_region")
    return [
        {key: row[key] for key in keep if key in row}
        for row in rows
        if {row["a"], row["b"]} == {one, other} and ("a_region" in row or "b_region" in row)
    ]


def _surfaces(interface: ProjectInterface, a: str, b: str, depth: float) -> dict[str, Any]:
    """A press fit's ``KernelSweepSurfaces`` for the pair ``a`` and ``b``, its ends' instance paths."""
    assert interface.fit is not None
    hole_is_a = interface.fit.hole is ProjectFitEnd.a
    hole, shaft = (interface.a, interface.b) if hole_is_a else (interface.b, interface.a)
    found: dict[str, Any] = {
        "hole": a if hole_is_a else b,
        "hole_feature": hole.feature,
        "shaft_feature": shaft.feature,
        "max_depth_mm": depth,
    }
    diameter = hole_diameter_mm(interface.fit)
    if diameter is not None:
        found["hole_diameter_mm"] = diameter
    return found


def not_run(
    joints: Mapping[str, ProjectJoint], why: str, report: dict[str, Any] | None = None
) -> list[CheckResult]:
    """An ``unknown`` result with ``sweep.not_run`` for each side of each revolute or prismatic joint of ``joints``,
    when the build couldn't send the sweep or its kernel gave no usable reply: ``why`` says which. A sweep the host
    stopped at its hook deadline is :func:`timed_out`'s ``sweep.timeout`` instead. A fixed joint keeps the
    ``not_applicable`` the registry declares for it."""
    return _unknown_sides(joints, NOT_RUN, why, report)


def timed_out(joints: Mapping[str, ProjectJoint], why: str, report: dict[str, Any]) -> list[CheckResult]:
    """An ``unknown`` result with ``sweep.timeout`` for each side :func:`not_run` gives one for, when the host stopped
    the sweep at its hook deadline: ``why`` names the operation, the deadline and the setting that raises it, and
    ``report`` holds them (bead bhn-kfh1w)."""
    return _unknown_sides(joints, TIMEOUT, why, report)


def _unknown_sides(
    joints: Mapping[str, ProjectJoint], code: str, why: str, report: dict[str, Any] | None
) -> list[CheckResult]:
    found = []
    verdict = _Verdict(CheckResultStatus.unknown, code, report)
    for ident, joint in joints.items():
        if joint.type is ProjectJointType.fixed:
            continue
        for side in SWEEP_SIDES:
            subject = sweep_subject(ident, side)
            found.append(
                CheckResult(
                    milestone=CheckResultMilestone.build,
                    check=CHECK,
                    subject=subject,
                    status=verdict.status,
                    reason=verdict.code,
                    message=f"{subject} wasn't swept: {why}"[:4000],
                    report=verdict.report,
                )
            )
    return found


def authored_travel(joint: ProjectJoint, side: str) -> float:
    """The authored travel of one ``side`` of ``joint``: ``|end of the range - nominal|``, toward the range's minimum
    for ``low`` and its maximum for ``high`` (design-v8.7 §6 Motion sweeps)."""
    end = joint.range[SWEEP_SIDES.index(side)]
    return abs(end - joint.nominal)


def sweep_results(
    joints: Mapping[str, ProjectJoint], subjects: Iterable[SweepSubject], fits: Iterable[KernelSweepFit]
) -> list[CheckResult]:
    """One result for each of the kernel's ``subjects``, in its order, read against ``joints``, the record's joint
    table by id, and ``fits``, the fit rows the request sent. A pair the reply doesn't name has no result here."""
    sent = frozenset(_row(each) for each in fits)
    return [_result(joints.get(subject.joint), subject, sent) for subject in subjects]


def _row(fit: KernelSweepFit) -> str:
    """A fit row whole, as one comparable text."""
    return json.dumps(fit.model_dump(mode="json", by_alias=True, exclude_none=True), sort_keys=True)


def _result(joint: ProjectJoint | None, subject: SweepSubject, sent: frozenset[str]) -> CheckResult:
    if joint is None:
        return _inconsistent(subject, f"the record has no joint {subject.joint}")
    if isinstance(subject, KernelSweepFixed):
        return _fixed(joint, subject)
    problem = _contradiction(joint, subject, sent)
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
    message = (
        f"the sweep of {_subject_of(subject)} doesn't match the project's joints ({problem}), so nothing is "
        "credited. Build again"
    )
    return _record(
        subject, _Verdict(CheckResultStatus.unknown, REPLY_INCONSISTENT, {"problem": problem}), message
    )


def _fixed(joint: ProjectJoint, subject: KernelSweepFixed) -> CheckResult:
    if joint.type is not ProjectJointType.fixed:
        return _inconsistent(
            subject, f"{subject.joint} is a {joint.type.value} joint, and the CAD kernel left it out as fixed"
        )
    message = f"{subject.joint} is a fixed joint, so it has no travel to sweep"
    return _record(subject, _Verdict(CheckResultStatus.not_applicable, JOINT_FIXED), message)


def _contradiction(joint: ProjectJoint, subject: _Swept, sent: frozenset[str]) -> str | None:
    """What a swept ``subject`` says that the record's ``joint`` or the request's fit rows ``sent`` contradict, else
    None."""
    if joint.type is ProjectJointType.fixed:
        return f"{subject.joint} is a fixed joint, and the CAD kernel swept it"
    if subject.unit.value != _UNITS[joint.type]:
        return f"{subject.joint} is a {joint.type.value} joint, and the CAD kernel reports its travel in {subject.unit.value}"
    stray = next((each for each in subject.left_out if _row(each) not in sent), None)
    if stray is not None:
        return f"it leaves out the fit {stray.id} of {stray.a} and {stray.b} other than the request gave it"
    authored = authored_travel(joint, subject.side.value)
    if isinstance(subject, KernelSweepPass):
        return _pass_problem(subject, authored)
    if isinstance(subject, KernelSweepFail):
        return _fail_problem(subject, authored)
    return None


def _pass_problem(subject: KernelSweepPass, authored: float) -> str | None:
    unit = subject.unit.value
    if not (math.isfinite(authored) and subject.measured == authored):
        return f"it passes with a travel of {subject.measured} {unit}, and the authored travel is {authored}"
    whole = math.floor(authored / _STEP)
    fewest = whole + 1 + (1 if authored > whole * _STEP else 0)
    if subject.samples < fewest:
        return f"it passes {authored} {unit} on {subject.samples} poses, and reaching its end takes at least {fewest}"
    return None


def _fail_problem(subject: KernelSweepFail, authored: float) -> str | None:
    pose, clear = subject.collision.pose, subject.measured
    if not (math.isfinite(pose) and pose <= authored):
        return f"the collision is at {pose} {subject.unit.value}, beyond the authored travel of {authored}"
    if not (math.isfinite(clear) and clear <= pose):
        return f"the travel clear of collision, {clear} {subject.unit.value}, passes the collision at {pose}"
    before = min(math.floor(authored / _STEP) + 1, math.ceil(pose / _STEP)) if pose > 0 else 0
    if subject.samples < before + 1:
        return (
            f"it meets a collision at {pose} {subject.unit.value} on {subject.samples} poses, and reaching it takes "
            f"at least {before + 1}"
        )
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
    message = f"{_subject_of(subject)} moves {subject.measured:.12g} {unit} from its nominal pose with no parts colliding"
    verdict = _Verdict(CheckResultStatus.pass_, None, _run(subject), _travel(subject.measured, unit))
    return _record(subject, verdict, message)


def _failed(subject: KernelSweepFail) -> CheckResult:
    unit, collision = subject.unit.value, subject.collision
    message = (
        f"{_subject_of(subject)} collides at {collision.pose:.12g} {unit}, where {collision.a} meets {collision.b}; "
        f"it is clear up to {subject.measured:.12g} {unit}"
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
            f"{_subject_of(subject)} has an overlap of {first.a} and {first.b} at the edge of the fit region of "
            f"{first.interface} at {first.pose:.12g} {unit}, so whether the fit explains it can't be told. Enlarge "
            "the region, or move the parts apart"
        )
        return _record(subject, _Verdict(CheckResultStatus.unknown, FIT_BOUNDARY, report), message)
    first_gap = subject.unbounded[0]
    message = (
        f"{_subject_of(subject)} isn't shown clear over {len(subject.unbounded)} stretch(es) of its travel, the "
        f"first between {first_gap.a} and {first_gap.b} from {first_gap.from_:.12g} to {first_gap.to:.12g} {unit}, "
        "where the clearance couldn't be measured closely enough"
    )
    return _record(subject, _Verdict(CheckResultStatus.unknown, CLEARANCE_UNBOUNDED, report), message)
