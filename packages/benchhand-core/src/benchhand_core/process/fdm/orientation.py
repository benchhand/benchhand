# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The extent a part has when it lies as its ``[hints.fdm]`` orientation says (design-v8.7 §6 FDM).

The kernel measures the part's axis-aligned bounds in its modelled frame, and the plugin never receives a shape. A
quarter turn about an axis gives the exact extent, a permutation of the sides. Any other rotation gives the extent of
the rotated box, which is an upper bound on the part's true extent: it can't prove a part too big."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import product

from benchhand_contracts.models.project.shared_schema import ProjectRotation

__all__ = ["Extent", "oriented_extent"]

Box = tuple[tuple[float, float, float], tuple[float, float, float]]
_TOLERANCE = 1e-9


@dataclass(frozen=True)
class Extent:
    """The ``mm`` along x, y and z that the part occupies, and whether they are ``exact`` or an upper bound."""

    mm: tuple[float, float, float]
    exact: bool


def _size(box: Box) -> tuple[float, float, float]:
    low, high = box
    return (high[0] - low[0], high[1] - low[1], high[2] - low[2])


def _unit(axis: list[float]) -> tuple[float, float, float] | None:
    length = math.sqrt(sum(each * each for each in axis))
    if not math.isfinite(length) or length == 0:
        return None
    return (axis[0] / length, axis[1] / length, axis[2] / length)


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


def _is_quarter_turn(axis: tuple[float, float, float], deg: float) -> bool:
    """Whether the unit ``axis`` is a coordinate axis and ``deg`` a multiple of 90."""
    off_axis = sorted(abs(each) for each in axis)[:2]
    turns = deg / 90
    return all(each < _TOLERANCE for each in off_axis) and abs(turns - round(turns)) < _TOLERANCE


def _rotated_extent(box: Box, axis: tuple[float, float, float], deg: float) -> tuple[float, float, float]:
    low, high = box
    corners = [_rotate((x, y, z), axis, deg) for x, y, z in product(*zip(low, high, strict=True))]
    spans = [max(c[i] for c in corners) - min(c[i] for c in corners) for i in range(3)]
    return (spans[0], spans[1], spans[2])


def oriented_extent(box: Box, orientation: str | ProjectRotation | None) -> Extent:
    """The extent of ``box`` after ``orientation``: as modelled, or a rotation of the part. A rotation about no axis
    (a zero vector) isn't a rotation anyone can apply, so it gives the largest extent any pose could."""
    if orientation is None or orientation == "as-modelled" or not isinstance(orientation, ProjectRotation):
        return Extent(_size(box), True)
    axis = _unit(orientation.axis)
    if axis is None:
        longest = max(_size(box))
        return Extent((longest, longest, longest), False)
    extent = _rotated_extent(box, axis, orientation.deg)
    return Extent(extent, _is_quarter_turn(axis, orientation.deg))
