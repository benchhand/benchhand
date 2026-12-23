# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``[drawing]`` feature id resolved on the part's STEP: a plane or an axis, in the STEP's coordinates, in mm. The
kernel-free half of ``resolve``, which the annotation model, the views and the layout read."""

from __future__ import annotations

from dataclasses import dataclass

Vector = tuple[float, float, float]


@dataclass(frozen=True)
class PlaneFeature:
    """Plane faces: their outward normal, a point on their plane, and the corners of the faces."""

    id: str
    normal: Vector
    point: Vector
    vertices: tuple[Vector, ...]


@dataclass(frozen=True)
class AxisFeature:
    """A cylindrical feature of size: a point on its axis, the axis direction and the radius."""

    id: str
    point: Vector
    direction: Vector
    radius: float
    ends: tuple[Vector, Vector]  # where the axis enters and leaves the material


Feature = PlaneFeature | AxisFeature


def dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def cross(a: Vector, b: Vector) -> Vector:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def neg(a: Vector) -> Vector:
    return (-a[0], -a[1], -a[2])
