# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The extent a part has when it lies as its ``[hints.fdm]`` orientation says (design-v8.7 §6 FDM).

The kernel measures the part's axis-aligned bounds in its modelled frame, and the plugin never receives a shape. A
whole number of quarter turns about a coordinate axis gives the exact extent, a permutation of the sides. Any other
rotation gives the extent of the rotated box, which is an upper bound on the part's true extent: it can prove a part
fits, never that it is too big. A rotation no one can apply, about a zero or non-finite axis or by a non-finite
angle, gives no extent at all."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product

from benchhand_contracts.models.project.shared_schema import ProjectRotation

__all__ = ["Extent", "oriented_extent"]

Box = tuple[tuple[float, float, float], tuple[float, float, float]]


@dataclass(frozen=True)
class Extent:
    """The ``mm`` along x, y and z that the part occupies, and whether they are ``exact`` or an upper bound."""

    mm: tuple[float, float, float]
    exact: bool


def _size(box: Box) -> tuple[float, float, float]:
    low, high = box
    return (high[0] - low[0], high[1] - low[1], high[2] - low[2])


def _unit(axis: list[float]) -> tuple[float, float, float] | None:
    """``axis`` as a unit vector, None when it has no direction. It is scaled by its largest component before it is
    normalised, so a tiny but valid axis such as ``[0, 0, 1e-200]`` doesn't underflow to zero."""
    largest = max(abs(each) for each in axis)
    if not math.isfinite(largest) or largest == 0:
        return None
    scaled = [each / largest for each in axis]
    length = math.sqrt(sum(each * each for each in scaled))
    return (scaled[0] / length, scaled[1] / length, scaled[2] / length)


def _rotate(
    point: tuple[float, float, float], axis: tuple[float, float, float], deg: float
) -> tuple[float, float, float]:
    """Rodrigues' rotation of ``point`` by ``deg`` degrees about the unit ``axis``."""
    angle = math.radians(deg)
    cos, sin = math.cos(angle), math.sin(angle)
    ax, ay, az = axis
    px, py, pz = point
    dot = ax * px + ay * py + az * pz
    cross = (ay * pz - az * py, az * px - ax * pz, ax * py - ay * px)
    return (
        px * cos + cross[0] * sin + ax * dot * (1 - cos),
        py * cos + cross[1] * sin + ay * dot * (1 - cos),
        pz * cos + cross[2] * sin + az * dot * (1 - cos),
    )


def _permuted(box: Box, axis: Sequence[float], deg: float) -> tuple[float, float, float] | None:
    """The exact extent when ``axis``, as authored, is a coordinate axis and ``deg`` a whole number of quarter turns,
    else None. An odd number of quarter turns swaps the two sides across the axis; an even number keeps them. The
    authored axis is read, not its unit vector, so a small component that normalising would erase still counts."""
    along = [index for index, each in enumerate(axis) if each != 0]
    if len(along) != 1 or deg % 90 != 0:
        return None
    size = list(_size(box))
    if (deg // 90) % 2:
        first, second = (index for index in range(3) if index != along[0])
        size[first], size[second] = size[second], size[first]
    return (size[0], size[1], size[2])


def _rotated_extent(box: Box, axis: tuple[float, float, float], deg: float) -> tuple[float, float, float]:
    """The extent of the box's sides rotated about ``axis``. The box is anchored at the origin first, so a box far
    from it can't lose its spans to the rounding of large coordinates."""
    size = _size(box)
    corners = [_rotate((x, y, z), axis, deg) for x, y, z in product(*zip((0.0, 0.0, 0.0), size, strict=True))]
    spans = [max(c[i] for c in corners) - min(c[i] for c in corners) for i in range(3)]
    return (spans[0], spans[1], spans[2])


def oriented_extent(box: Box, orientation: str | ProjectRotation | None) -> Extent | None:
    """The extent of ``box`` after ``orientation``: as modelled, or a rotation of the part. None for a rotation no one
    can apply: a zero or non-finite axis, or a non-finite angle."""
    if orientation is None or orientation == "as-modelled" or not isinstance(orientation, ProjectRotation):
        return Extent(_size(box), True)
    axis = _unit(orientation.axis)
    if axis is None or not math.isfinite(orientation.deg):
        return None
    exact = _permuted(box, orientation.axis, orientation.deg)
    if exact is not None:
        return Extent(exact, True)
    return Extent(_rotated_extent(box, axis, orientation.deg), False)
