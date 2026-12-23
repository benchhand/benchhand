# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``mount_distance`` operation of ``kernel/inspect``: how far a mount point is from the two solids of a fixed
joint (design-v8.7 §2 Assembly operations, §14 M4.22a; O28).

A mount is a point in the parent occurrence's frame. The kernel takes it through the parent's placement into the world
frame and measures, for the parent and for the child as the request places them, the exact distance from it to the
nearest face (``measure.boundary_distance``, ``BRepExtrema_DistShapeShape`` on the faces). It measures and never
judges: that the point lies on both boundaries within 0.01 mm is the host's ``mount`` check (``benchhand_core.checks.mount``).

A request the kernel can't answer is refused with the reason, never answered in part: an occurrence named twice, a
mount whose side isn't among the occurrences or that names the same one twice, a joint named twice, a placement that
isn't one, or a shape without a face.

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

from benchhand_kernel import measure


class MountError(ValueError):
    """A mount request the kernel refuses: ``str`` says why."""


def world_point(point: Sequence[float], placement: Sequence[float]) -> list[float]:
    """``point`` taken through the 4 by 4 row-major ``placement``."""
    x, y, z = point
    return [
        placement[4 * row] * x
        + placement[4 * row + 1] * y
        + placement[4 * row + 2] * z
        + placement[4 * row + 3]
        for row in range(3)
    ]


class _Scene:
    """The request's occurrences, each placed once."""

    def __init__(
        self, occurrences: Sequence[KernelInterferenceOccurrence], shape_of: Callable[[str], Any]
    ) -> None:
        self.leaves = {each.occurrence: each for each in occurrences}
        if len(self.leaves) != len(occurrences):
            raise MountError("the occurrences name an occurrence twice")
        self._shape_of = shape_of
        self._placed: dict[str, Any] = {}

    def leaf(self, name: str, joint: str) -> KernelInterferenceOccurrence:
        if name not in self.leaves:
            raise MountError(
                f"the mount of {joint} names the occurrence {name}, which the request doesn't hold"
            )
        return self.leaves[name]

    def shape(self, name: str) -> Any:
        if name not in self._placed:
            leaf = self.leaves[name]
            try:
                self._placed[name] = measure.placed(self._shape_of(leaf.pn), leaf.placement)
            except ValueError as failure:
                raise MountError(f"the placement of {name}: {failure}") from None
        return self._placed[name]


def _side(scene: _Scene, name: str, point: Sequence[float]) -> dict[str, Any]:
    distance = measure.boundary_distance(scene.shape(name), point)
    if not math.isfinite(distance):
        raise MountError(f"OCCT gave a distance to {name} that isn't a number")
    return {"occurrence": name, "pn": scene.leaves[name].pn, "distance_mm": distance}


def _measure(scene: _Scene, mount: KernelMountPoint) -> dict[str, Any]:
    parent = scene.leaf(mount.parent, mount.joint)
    scene.leaf(mount.child, mount.joint)
    if mount.parent == mount.child:
        raise MountError(f"the mount of {mount.joint} names the occurrence {mount.parent} as both sides")
    world = world_point(mount.point, parent.placement)
    return {
        "joint": mount.joint,
        "world_mm": world,
        "parent": _side(scene, mount.parent, world),
        "child": _side(scene, mount.child, world),
    }


def mount_distances(request: KernelMountDistanceInput, shape_of: Callable[[str], Any]) -> dict[str, Any]:
    """The ``values`` of the request: one row for each mount, in the request's order. ``shape_of`` gives a part's
    unplaced shape by part number. ``MountError`` for a request it refuses."""
    joints = [each.joint for each in request.mounts]
    if len(set(joints)) != len(joints):
        raise MountError("the mounts name a joint twice")
    scene = _Scene(request.occurrences, shape_of)
    return {"mounts": [_measure(scene, each) for each in request.mounts]}
