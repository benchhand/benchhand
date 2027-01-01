# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``[drawing]`` feature id resolved on the part's STEP: a plane or an axis, in the STEP's coordinates, in mm, and
the drawing's coordinate frame. The kernel-free half of ``resolve``, which the annotation model, the views and the
layout read."""

from __future__ import annotations

import math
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
    exact_normal: Vector | None = field(default=None, kw_only=True)
    """The outward unit normal of the plane's first face as the STEP's analytic surface gives it, before any rounding,
    which the parallelism test and a depth's measure read: ``normal`` is rounded for output, and two normals a
    thousandth of a nanoradian apart round alike. None when unknown; ``normal`` stands in."""
    exact_point: Vector | None = field(default=None, kw_only=True)
    """A point on the plane, the centre of its first face, unrounded; None when unknown, and ``point`` stands in."""
    floor_of: str | None = field(default=None, kw_only=True)
    """For a blind bore's floor (``floor_id``), the bore's id. The floor lies inside the part, so a view of the whole
    part draws it hidden at most: only a section's trace of it is its edge (``layout.edge_on``)."""

    @property
    def analytic(self) -> tuple[Vector, Vector]:
        """The plane's unrounded normal and a point on it, or its rounded ones when the unrounded are unknown."""
        return (self.exact_normal or self.normal, self.exact_point or self.point)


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
    rims: tuple[Vector, Vector] | None = field(default=None, kw_only=True)
    """The centres of the two whole circles of its cylinder, square to its axis, that end its wall, lower first along
    ``direction``; None unless each end is one. Each end's rim is a closed cycle of the faces' own trim edges there,
    every one an arc of the cylinder's circle at that station read from its analytic definition, each vertex of them
    ending exactly two (``resolve._rim``). A cylinder face bounded by two such rims is the band between them, so
    nothing of it lies beyond either, and its length is the distance between them. A notch through a rim, however
    narrow, an end trimmed at a slant or by another curved face leaves no closed cycle there. For a length on a
    full-diameter basis (``full_diameter``) they are instead the stations of that interval's two complete
    circumferences (``resolve._full_diameter``)."""
    full_diameter: bool = field(default=False, kw_only=True)
    """Whether ``rims`` are the two complete circumferences that bound the axial interval over which the wall keeps
    its full diameter (the lead's ruling D10, a length's ``basis = "full_diameter"``), proven from its trims, rather
    than its square ends. A length's end then lies on a straight segment of its wall in a section at that station,
    not only at a corner of one (``layout.length_walls``)."""

    @property
    def square_ends(self) -> bool:
        """Whether each end of its wall is a whole circle square to its axis (``rims``)."""
        return self.rims is not None


def floor_id(name: str) -> str:
    """The id under which ``resolve.resolve_features`` gives the floor of blind bore ``name`` as a plane feature of
    its own, for a thickness from it. A ``[drawing]`` id holds no dot (``semantic_id``), so it names no other
    feature."""
    return f"{name}.floor"


Feature = PlaneFeature | AxisFeature


@dataclass(frozen=True)
class SurfaceFeature:
    """A surface whose profile the 3D model defines (``profile = "controlled_model"``): the faces of the part's STEP
    its witnesses lie on, each on a B-spline, a surface of revolution, a cone or a plane, in the STEP's face order, with
    their support types and each witness point, on its own face (``resolve.resolve_surfaces``). It has no size of its
    own, and nothing measures it: a profile frame's leader ends with a dot on one of its witness points that a view
    sees (``annotations.ProfileLeader``)."""

    id: str
    faces: tuple[int, ...]
    supports: tuple[str, ...]
    witnesses: tuple[Vector, ...]
    centre: Vector
    parts: tuple[tuple[int, ...], ...] = ()
    """The witnesses by the edge-connected surfaces their faces make, as indices into ``witnesses``
    (``resolve.patch_parts``): a profile frame's leader stands on each (PR #1776 review r1)."""

    def part_witnesses(self, part: int) -> tuple[Vector, ...]:
        """The witness points of surface ``part``, none for a part it doesn't have."""
        if part >= len(self.parts):
            return ()
        return tuple(self.witnesses[index] for index in self.parts[part])


DrawnFeature = Feature | SurfaceFeature
"""Any feature the sheet resolves: a plane, an axis, or a surface a profile frame controls."""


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


AXIS_MM = 1e-6
"""How far apart two cylinder faces' axis lines, radii or a floor and an axis end may be and still be one feature;
also how far two axis directions may turn and still count as parallel, the magnitude of their cross product, as the
turning-axis proof reads it (``turning._parallel``)."""

PARALLEL_SIN = 1e-9
"""How far apart two planes' normals may turn and still count as parallel: the sine of the angle between the
normalised analytic directions, the magnitude of their cross product, within about 6e-8 degrees. Two planes a
thousandth of a degree apart are a wedge, not a depth: no one distance along a normal separates them. A cosine test
near 1 can't tell them apart, because it changes with the square of the angle. Read on the unrounded normals
(``PlaneFeature.exact_normal``): rounded to nine places, two normals 1.15e-9 apart can round to one."""


def unit(v: Vector) -> Vector:
    size = math.sqrt(dot(v, v))
    return (v[0] / size, v[1] / size, v[2] / size)


def sine(a: Vector, b: Vector) -> float:
    """The sine of the angle between two directions, each normalised first: the magnitude of their cross product."""
    return math.sqrt(sum(c * c for c in cross(unit(a), unit(b))))
