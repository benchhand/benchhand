# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The study L-bracket (lib-study-2026-12, spike bhn-x2k3s): the build123d model, its semantic features and the
spike's layout hints.

The model is the study's bracket: t 2, inner bend radius 2, outer 40 x 30, width 20 and one 6 mm hole; its
volume is 2611.9469 mm3. The feature table stands in for nothing on main: the kernel provider's feature
resolution is not built yet, so the spike resolves the record's semantic ids against this table and checks
that each one names real faces of the solid. The layout hints say on which side of a view each annotation goes;
the record has no placement, and an automatic placer is follow-up work (docs/design/drawing-layer.md).
"""

from __future__ import annotations

from dataclasses import dataclass

import build123d as bd

THICKNESS, BEND_RADIUS, WIDTH, LENGTH_X, HEIGHT_Z, HOLE_X, HOLE_RADIUS = 2.0, 2.0, 20.0, 40.0, 30.0, 25.0, 3.0

Vector = tuple[float, float, float]


def build_bracket() -> bd.Part:
    with bd.BuildPart() as part:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Polyline(
                    (0, 0),
                    (LENGTH_X, 0),
                    (LENGTH_X, THICKNESS),
                    (THICKNESS, THICKNESS),
                    (THICKNESS, HEIGHT_Z),
                    (0, HEIGHT_Z),
                    close=True,
                )
            bd.make_face()
        bd.extrude(amount=WIDTH / 2, both=True)
        bend = part.edges().filter_by(bd.Axis.Y)
        bd.fillet(
            bend.filter_by_position(bd.Axis.X, -0.1, 0.1).filter_by_position(bd.Axis.Z, -0.1, 0.1),
            THICKNESS + BEND_RADIUS,
        )
        bend = part.edges().filter_by(bd.Axis.Y)
        bd.fillet(
            bend.filter_by_position(bd.Axis.X, THICKNESS - 0.1, THICKNESS + 0.1).filter_by_position(
                bd.Axis.Z, THICKNESS - 0.1, THICKNESS + 0.1
            ),
            BEND_RADIUS,
        )
        with bd.Locations((HOLE_X, 0, THICKNESS)):
            bd.Hole(HOLE_RADIUS)
    return part.part


@dataclass(frozen=True)
class PlaneFeature:
    """A plane face: its outward normal, a point on it, and the corners of its faces."""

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

# semantic id -> (outward normal, offset along it) for planes, or the radius for the hole
PLANES: dict[str, tuple[Vector, float]] = {
    "base_bottom_face": ((0, 0, -1), 0.0),
    "base_top_face": ((0, 0, 1), THICKNESS),
    "base_end_face": ((1, 0, 0), LENGTH_X),
    "upright_outer_face": ((-1, 0, 0), 0.0),
    "upright_inner_face": ((1, 0, 0), THICKNESS),
    "upright_top_face": ((0, 0, 1), HEIGHT_Z),
    "front_face": ((0, -1, 0), WIDTH / 2),
    "back_face": ((0, 1, 0), WIDTH / 2),
}
BORES = {"hole": HOLE_RADIUS}


class FeatureNotFound(Exception):
    pass


def _plane_feature(part: bd.Part, name: str, normal: Vector, offset: float) -> PlaneFeature:
    faces = []
    for face in part.faces().filter_by(bd.GeomType.PLANE):
        n = face.normal_at()
        centre = face.center()
        on_plane = abs(centre.dot(bd.Vector(normal)) - offset) < 1e-6
        if on_plane and (n - bd.Vector(normal)).length < 1e-6:
            faces.append(face)
    if not faces:
        raise FeatureNotFound(f"feature {name}: no plane face with normal {normal} at {offset}")
    corners = sorted({tuple(round(c, 9) for c in v) for face in faces for v in face.vertices()})
    point = tuple(n * offset for n in normal)
    return PlaneFeature(name, normal, point, tuple(corners))  # type: ignore[arg-type]


def _axis_feature(part: bd.Part, name: str, radius: float) -> AxisFeature:
    faces = [
        f for f in part.faces().filter_by(bd.GeomType.CYLINDER) if abs((f.radius or 0.0) - radius) < 1e-6
    ]
    if len(faces) != 1:
        raise FeatureNotFound(f"feature {name}: {len(faces)} cylinder faces of radius {radius}, expected 1")
    axis = faces[0].axis_of_rotation
    if axis is None:
        raise FeatureNotFound(f"feature {name}: the cylinder has no axis")
    origin, direction = axis.position, axis.direction
    along = sorted((v - origin).dot(direction) for v in (bd.Vector(*c) for c in faces[0].vertices()))
    ends = tuple(_vector(origin + direction * t) for t in (along[0], along[-1]))
    return AxisFeature(name, _vector(origin + direction * along[0]), _vector(direction), radius, ends)  # type: ignore[arg-type]


def _vector(v: bd.Vector) -> Vector:
    return (round(v.X, 9) + 0.0, round(v.Y, 9) + 0.0, round(v.Z, 9) + 0.0)


def resolve_features(part: bd.Part, ids: set[str]) -> dict[str, Feature]:
    """Each semantic id the record names, resolved on the solid; an unknown id or a missing face is refused."""
    resolved: dict[str, Feature] = {}
    for name in sorted(ids):
        if name in PLANES:
            resolved[name] = _plane_feature(part, name, *PLANES[name])
        elif name in BORES:
            resolved[name] = _axis_feature(part, name, BORES[name])
        else:
            raise FeatureNotFound(f"feature {name}: not a feature of the bracket")
    return resolved


@dataclass(frozen=True)
class LinearHint:
    view: str
    side: str  # above, below, left or right of the view
    tier: int  # 1 is nearest the view


@dataclass(frozen=True)
class LeaderHint:
    view: str
    angle_deg: float  # the leader's direction from the hole centre, anticlockwise from the sheet's +x
    length: float  # sheet mm beyond the circle


@dataclass(frozen=True)
class SurfaceHint:
    view: str
    at: float  # where along the feature's edge in the view, 0 to 1
    side: str  # the side the symbol stands off to: above, below, left or right
    offset: float = 0.0  # sheet mm the frame stands off beyond its stem


DIMENSION_HINTS: dict[str, LinearHint | LeaderHint] = {
    "upright_thickness": LinearHint("front", "above", 1),
    "length": LinearHint("front", "above", 2),
    "base_thickness": LinearHint("front", "right", 1),
    "height": LinearHint("front", "right", 2),
    "hole_location_x": LinearHint("top", "below", 1),
    "hole_location_y": LinearHint("top", "left", 1),
    "width": LinearHint("top", "left", 2),
    "hole_diameter": LeaderHint("top", 60.0, 19.5),
}
DATUM_HINTS: dict[str, SurfaceHint] = {
    "A": SurfaceHint("front", 0.3, "below"),
    "B": SurfaceHint("front", 0.6, "left"),
    "C": SurfaceHint("top", 0.8, "below"),
}
# a frame on a surface hangs off a leader to the edge; a frame on a feature of size goes with its size dimension
FRAME_HINTS: dict[str, SurfaceHint] = {
    "datum_a_flatness": SurfaceHint("right", 0.25, "below", 6.0),
}
