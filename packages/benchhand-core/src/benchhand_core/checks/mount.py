# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``mount`` result of one fixed joint, from the kernel's exact distances (design-v8.7 §2 Assembly operations,
§14 M4.22a; O28).

A fixed joint may declare ``mount = { point = [x, y, z] }``, the point in the parent occurrence's frame where the child
is mounted. The check passes when the point lies on the boundary of the parent's solid and of the child's, within
``TOLERANCE_MM``, and is ``fail`` with ``mount.off_contact``, naming each part it misses, otherwise. The distances are
the kernel's ``mount_distance``, exact to each side's nearest face. The check establishes no quantity, and it judges
only the declared point: the bore, shank and contact patch of the prototype's #341 are not ported.

Fail closed. A mount the reply doesn't measure, or measures twice, or measures with an occurrence or a part number other
than the one the joint names, at a world point other than the mount point through the parent's placement, or with a
distance that isn't a finite number, is ``unknown`` with ``mount.unmeasured``, and a request the host stopped at its
hook deadline ``unknown`` with ``mount.timeout``. A joint with no mount gets no result. ``distance <= TOLERANCE_MM`` passes: the figure is the kernel's exact one, so a point exactly the
tolerance away is within it.

This module builds the kernel's request from the record and judges its reply. It runs neither."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.assembly_schema import ProjectJoint
from benchhand_contracts.models.provider.protocol_schema import KernelMountMeasure, KernelMountSide

from benchhand_core.checks.expected import declares_mount
from benchhand_core.kernel.scene import Instance

__all__ = [
    "CHECK",
    "OFF_CONTACT",
    "TIMEOUT",
    "TOLERANCE_MM",
    "UNMEASURED",
    "Mount",
    "mount_input",
    "mount_results",
    "mounts_of",
    "not_measured",
    "timed_out",
]

CHECK: Final = "mount"
OFF_CONTACT: Final = "mount.off_contact"
UNMEASURED: Final = "mount.unmeasured"
TIMEOUT: Final = "mount.timeout"
WORLD_TOLERANCE_MM: Final = 1e-6
"""How far the reply's world point may differ from the one the host computes: only the rounding of the arithmetic."""
TOLERANCE_MM: Final = 0.01
"""How far a mount point may be from each solid's boundary and still lie on it (design-v8.7 §2, O28)."""


@dataclass(frozen=True)
class Mount:
    """A mount the record declares: its fixed joint, the instance paths of the joint's two sides and the point in the
    parent's frame, in mm."""

    joint: str
    parent: str
    child: str
    point: tuple[float, float, float]


def mounts_of(joints: Mapping[str, ProjectJoint] | None) -> list[Mount]:
    """The mounts of the fixed ``joints`` that declare a point, in joint-id order. A mount on another joint type or
    without a point is the ``schema`` save check's finding, and it names no mount here."""
    found = []
    for ident in sorted(joints or {}):
        joint = (joints or {})[ident]
        point = joint.mount.point if joint.mount is not None else None
        if declares_mount(joint) and point is not None:
            found.append(Mount(ident, joint.parent, joint.child, (point[0], point[1], point[2])))
    return found


def mount_input(
    mounts: Sequence[Mount], instances: Sequence[Instance], geometry: Sequence[Any]
) -> dict[str, Any] | None:
    """The kernel's ``mount_distance`` request for ``mounts``, over the scene's ``instances`` and the ``geometry`` of
    the version (``PartGeometry`` values or their JSON). A mount whose side is no instance of the scene is left out,
    and reads ``unknown`` in :func:`mount_results`. None when none is left."""
    placed = {each.path: each for each in instances}
    asked = [each for each in mounts if each.parent in placed and each.child in placed]
    if not asked:
        return None
    names = dict.fromkeys(name for each in asked for name in (each.parent, each.child))
    return {
        "operation": "mount_distance",
        "geometry": list(geometry),
        "occurrences": [
            {"occurrence": name, "pn": placed[name].pn, "placement": list(placed[name].placement)}
            for name in names
        ],
        "mounts": [
            {"joint": each.joint, "parent": each.parent, "child": each.child, "point": list(each.point)}
            for each in asked
        ],
    }


def not_measured(
    mounts: Sequence[Mount], why: str, report: dict[str, Any] | None = None
) -> list[CheckResult]:
    """An ``unknown`` result with ``mount.unmeasured`` for each of ``mounts``, when the build couldn't send the
    request or its kernel gave no usable reply: ``why`` says which, and ``report`` adds what the call gave. A request
    the host stopped at its hook deadline is :func:`timed_out`'s ``mount.timeout`` instead."""
    found = []
    for mount in mounts:
        result = _unmeasured(mount, why)
        found.append(result.model_copy(update={"report": {**(result.report or {}), **(report or {})}}))
    return found


def timed_out(mounts: Sequence[Mount], why: str, report: dict[str, Any]) -> list[CheckResult]:
    """An ``unknown`` result with ``mount.timeout`` for each of ``mounts``, when the host stopped the mount distance
    request at its hook deadline: ``why`` names the operation, the deadline and the setting that raises it, and
    ``report`` adds them to each mount's own (bead bhn-yxku6)."""
    return [
        _result(
            mount,
            CheckResultStatus.unknown,
            TIMEOUT,
            f"{mount.joint}: the mount point on {mount.parent} isn't measured, so it can't be judged: {why}",
            report,
        )
        for mount in mounts
    ]


def _distance(distance: float) -> str:
    return f"{distance:g} mm"


def _named(side: KernelMountSide, path: str, instances: Mapping[str, Instance]) -> bool:
    """Whether the reply's side is the occurrence and part the joint names, and a finite distance."""
    placed = instances.get(path)
    return (
        side.occurrence == path
        and placed is not None
        and side.pn == placed.pn
        and math.isfinite(side.distance_mm)
    )


def _world(mount: Mount, instances: Mapping[str, Instance]) -> list[float] | None:
    """The mount point through its parent's placement, in mm, or None when the parent isn't in the scene."""
    parent = instances.get(mount.parent)
    if parent is None or len(parent.placement) != 16:
        return None
    matrix = parent.placement
    return [
        sum(matrix[4 * row + column] * mount.point[column] for column in range(3)) + matrix[4 * row + 3]
        for row in range(3)
    ]


def _at_point(row: KernelMountMeasure, mount: Mount, instances: Mapping[str, Instance]) -> bool:
    """Whether the row measured the requested point: its world point is the mount point through the parent's
    placement."""
    world = _world(mount, instances)
    return (
        world is not None
        and len(row.world_mm) == 3
        and all(
            math.isclose(got, want, rel_tol=1e-9, abs_tol=WORLD_TOLERANCE_MM)
            for got, want in zip(row.world_mm, world, strict=True)
        )
    )


def _side(side: KernelMountSide) -> dict[str, Any]:
    return {"occurrence": side.occurrence, "pn": side.pn, "distance_mm": side.distance_mm}


def _result(
    mount: Mount, status: CheckResultStatus, code: str | None, message: str, report: dict[str, Any]
) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject=mount.joint,
        status=status,
        reason=code,
        message=message,
        report={"joint": mount.joint, "point_mm": list(mount.point), "tolerance_mm": TOLERANCE_MM, **report},
    )


def _unmeasured(mount: Mount, why: str) -> CheckResult:
    message = (
        f"{mount.joint}: the mount point on {mount.parent} isn't measured, so it can't be judged: {why}."
    )
    return _result(mount, CheckResultStatus.unknown, UNMEASURED, message, {})


def _judged(mount: Mount, measure: KernelMountMeasure) -> CheckResult:
    sides = (measure.parent, measure.child)
    missed = [each for each in sides if each.distance_mm > TOLERANCE_MM]
    report = {
        "world_mm": list(measure.world_mm),
        "parent": _side(measure.parent),
        "child": _side(measure.child),
    }
    if not missed:
        message = (
            f"{mount.joint}: the mount point lies on {measure.parent.pn} ({_distance(measure.parent.distance_mm)}) "
            f"and {measure.child.pn} ({_distance(measure.child.distance_mm)}), within {_distance(TOLERANCE_MM)}."
        )
        return _result(mount, CheckResultStatus.pass_, None, message, report)
    far = "; ".join(f"{each.pn} by {_distance(each.distance_mm)}" for each in missed)
    message = (
        f"{mount.joint}: the mount point misses {far}, where {_distance(TOLERANCE_MM)} puts it on a part."
    )
    return _result(
        mount,
        CheckResultStatus.fail,
        OFF_CONTACT,
        message,
        {**report, "missed": [each.pn for each in missed]},
    )


def mount_results(
    mounts: Sequence[Mount], measures: Sequence[KernelMountMeasure], instances: Sequence[Instance]
) -> list[CheckResult]:
    """One ``mount`` result for each of ``mounts``, in order, judged against the kernel's ``measures`` and the scene's
    ``instances``. A mount the reply holds no row for, or holds a row that doesn't match, is unknown."""
    placed = {each.path: each for each in instances}
    rows: dict[str, KernelMountMeasure | None] = {}
    for each in measures:
        rows[each.joint] = None if each.joint in rows else each  # a joint measured twice has no row to trust
    found = []
    for mount in mounts:
        row = rows.get(mount.joint)
        if mount.joint not in rows:
            found.append(_unmeasured(mount, "the CAD kernel's answer has no measurement of it. Build again"))
        elif row is None:
            found.append(_unmeasured(mount, "the CAD kernel's answer measures it twice. Build again"))
        elif not (_named(row.parent, mount.parent, placed) and _named(row.child, mount.child, placed)):
            found.append(
                _unmeasured(
                    mount,
                    "the CAD kernel's measurement names another occurrence or part, or no finite distance",
                )
            )
        elif not _at_point(row, mount, placed):
            found.append(_unmeasured(mount, "the CAD kernel's measurement is of another point"))
        else:
            found.append(_judged(mount, row))
    return found
