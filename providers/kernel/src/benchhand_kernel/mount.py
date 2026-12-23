# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``mount_distance`` operation of ``kernel/inspect``: how far a mount point is from the two solids of a fixed
joint (design-v8.7 §2 Assembly operations, §14 M4.22a; O28).

A mount is a point in the parent occurrence's frame. The kernel measures in that frame: the parent's shape unplaced, and
the child's shape placed relative to the parent (the parent's placement inverted, then the child's), each to the exact
distance from the point to the nearest face of its solids (``measure.boundary_distance``,
``BRepExtrema_DistShapeShape`` on the faces). Nothing is rounded through the world frame, so two parts moved together
by any common translation measure the same. The world point, the point through the parent's placement, is for the
reply to report and is never measured. The kernel measures and never judges: that the point lies on both boundaries
within 0.01 mm is the host's ``mount`` check (``benchhand_core.checks.mount``).

A request the kernel can't answer is refused with the reason, never answered in part: an occurrence named twice, a
mount whose side isn't among the occurrences or that names the same one twice, a joint named twice, a placement that
isn't a rotation and a translation (``placement.rigid``), a coordinate that isn't finite or lies more than
``MAX_COORDINATE_MM`` from the origin, or a side that holds no solid (a loose face is no boundary of one).

Both kernels serve it: it needs OCCT only."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import (
    KernelInterferenceOccurrence,
    KernelMountDistanceInput,
    KernelMountPoint,
)

from benchhand_kernel import measure, placement

MAX_COORDINATE_MM = 1e6
"""The farthest from the origin a point or a placement's translation may lie, in mm: a kilometre. A request beyond it
is no scene, and its arithmetic stays finite."""

Frame = tuple[placement.Rotation, placement.Vector]


class MountError(ValueError):
    """A mount request the kernel refuses: ``str`` says why."""


def _bounded(values: Sequence[float], what: str) -> None:
    if not all(math.isfinite(value) and abs(value) <= MAX_COORDINATE_MM for value in values):
        raise MountError(f"{what} isn't within {MAX_COORDINATE_MM:g} mm of the origin")


def world_point(point: Sequence[float], frame: Frame) -> list[float]:
    """``point`` taken through ``frame``, a rotation and a translation."""
    rotation, translation = frame
    return [
        sum(rotation[row][column] * point[column] for column in range(3)) + translation[row]
        for row in range(3)
    ]


def relative_placement(parent: Frame, child: Frame) -> list[float]:
    """The 4 by 4 row-major placement of the child in the parent's frame: the parent's inverse, a transpose for a
    rotation, then the child's. The last row is exactly ``0 0 0 1``."""
    (parent_rotation, parent_at), (child_rotation, child_at) = parent, child
    rows = []
    for row in range(3):
        rotated = [
            sum(parent_rotation[k][row] * child_rotation[k][column] for k in range(3)) for column in range(3)
        ]
        moved = sum(parent_rotation[k][row] * (child_at[k] - parent_at[k]) for k in range(3))
        rows.extend([*rotated, moved])
    return [*rows, 0.0, 0.0, 0.0, 1.0]


class _Scene:
    """The request's occurrences, each with its validated frame."""

    def __init__(
        self, occurrences: Sequence[KernelInterferenceOccurrence], shape_of: Callable[[str], Any]
    ) -> None:
        self.leaves = {each.occurrence: each for each in occurrences}
        if len(self.leaves) != len(occurrences):
            raise MountError("the occurrences name an occurrence twice")
        self.shape_of = shape_of
        self._frames: dict[str, Frame] = {}

    def leaf(self, name: str, joint: str) -> KernelInterferenceOccurrence:
        if name not in self.leaves:
            raise MountError(
                f"the mount of {joint} names the occurrence {name}, which the request doesn't hold"
            )
        return self.leaves[name]

    def frame(self, name: str) -> Frame:
        if name not in self._frames:
            leaf = self.leaves[name]
            try:
                frame = placement.rigid(leaf.placement, f"{name}")
            except placement.PlacementError as failure:
                raise MountError(str(failure)) from None
            _bounded(frame[1], f"the placement of {name}")
            self._frames[name] = frame
        return self._frames[name]


def _distance(scene: _Scene, name: str, shape: Any, point: Sequence[float]) -> dict[str, Any]:
    try:
        distance = measure.boundary_distance(shape, point)
    except measure.MeasureError as failure:
        raise MountError(f"{name}: {failure}") from None
    if not math.isfinite(distance):
        raise MountError(f"OCCT gave a distance to {name} that isn't a number")
    return {"occurrence": name, "pn": scene.leaves[name].pn, "distance_mm": distance}


def _child_shape(scene: _Scene, mount: KernelMountPoint, parent: Frame) -> Any:
    child = scene.leaves[mount.child]
    matrix = relative_placement(parent, scene.frame(mount.child))
    try:
        return measure.placed(scene.shape_of(child.pn), matrix)
    except ValueError as failure:
        raise MountError(f"the placement of {mount.child} in {mount.parent}: {failure}") from None


def _measure(scene: _Scene, mount: KernelMountPoint) -> dict[str, Any]:
    parent = scene.leaf(mount.parent, mount.joint)
    scene.leaf(mount.child, mount.joint)
    if mount.parent == mount.child:
        raise MountError(f"the mount of {mount.joint} names the occurrence {mount.parent} as both sides")
    _bounded(mount.point, f"the mount point of {mount.joint}")
    frame = scene.frame(mount.parent)
    child = _child_shape(scene, mount, frame)
    world = world_point(mount.point, frame)
    _bounded(world, f"the mount point of {mount.joint} in the world")
    return {
        "joint": mount.joint,
        "world_mm": world,
        "parent": _distance(scene, mount.parent, scene.shape_of(parent.pn), mount.point),
        "child": _distance(scene, mount.child, child, mount.point),
    }


def mount_distances(request: KernelMountDistanceInput, shape_of: Callable[[str], Any]) -> dict[str, Any]:
    """The ``values`` of the request: one row for each mount, in the request's order. ``shape_of`` gives a part's
    unplaced shape by part number. ``MountError`` for a request it refuses."""
    joints = [each.joint for each in request.mounts]
    if len(set(joints)) != len(joints):
        raise MountError("the mounts name a joint twice")
    scene = _Scene(request.occurrences, shape_of)
    return {"mounts": [_measure(scene, each) for each in request.mounts]}
