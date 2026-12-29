# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``[drawing]`` feature id resolved on the part's STEP: a plane or an axis, in the STEP's coordinates, in mm, and
the drawing's coordinate frame. The kernel-free half of ``resolve``, which the annotation model, the views and the
layout read."""

from __future__ import annotations

from dataclasses import dataclass, field

Vector = tuple[float, float, float]


@dataclass(frozen=True)
class PlaneFeature:
    """Plane faces: their outward normal, a point on their plane, the corners of the faces, and the centre of the box
    round the faces themselves. A face bounded by one closed edge, a circular pocket's floor, has one corner on its
    rim, so only the faces' own box finds its centre."""

    id: str
    normal: Vector
    point: Vector
    vertices: tuple[Vector, ...]
    centre: Vector
    faces: tuple[int, ...] = field(default=(), kw_only=True)
    """The indices of the plane's faces in the STEP's faces, in that order, so a section finds the plane's own trace
    on its cutting plane. Empty when unknown, as for a plane the layout stands in for a circle."""


@dataclass(frozen=True)
class AxisFeature:
    """A cylindrical feature of size: a point on its axis, the axis direction and the radius, and which faces of the
    part's STEP it is, so two ids that name one feature are told from two features."""

    id: str
    point: Vector
    direction: Vector
    radius: float
    ends: tuple[Vector, Vector]  # where the axis enters and leaves the material
    face: int = field(default=-1, kw_only=True)
    """The first of ``faces`` in STEP order, which names the set; -1 when unknown."""
    faces: tuple[int, ...] = field(default=(), kw_only=True)
    """The indices of the feature's cylinder faces in the STEP's faces, in that order: more than one when a seam
    splits its cylinder. Empty when unknown."""


Feature = PlaneFeature | AxisFeature


@dataclass(frozen=True)
class Frame:
    """The drawing's coordinate frame: its origin and its unit axes, right-handed, in the STEP's coordinates.
    ``stated`` is False for the model's own frame, which a table without a ``coordinate_frame`` is drawn in."""

    origin: Vector
    x: Vector
    y: Vector
    z: Vector
    stated: bool = True


MODEL_FRAME = Frame((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), stated=False)


def centre(feature: Feature) -> Vector:
    """A feature's centre: the middle of an axis in the material, or the centre of the box round a plane's faces,
    measured on the faces' geometry, so a circular pocket's floor is centred in its middle, not on its rim."""
    if isinstance(feature, AxisFeature):
        (a, b) = feature.ends
        return ((a[0] + b[0]) / 2 + 0.0, (a[1] + b[1]) / 2 + 0.0, (a[2] + b[2]) / 2 + 0.0)
    return feature.centre


def dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def cross(a: Vector, b: Vector) -> Vector:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def neg(a: Vector) -> Vector:
    return (-a[0], -a[1], -a[2])
