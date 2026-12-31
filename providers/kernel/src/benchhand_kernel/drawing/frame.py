# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The drawing's ``coordinate_frame``, resolved on the part's features (design-v8.7 §10 Part sheets; M4.15b). It is
kernel-free: the features come resolved from ``resolve``.

A reference names a datum label of ``datum_features``, read as its feature, or a feature id. The origin is the
intersection of a plane with an axis, or of three planes. Each stated axis is fixed in one of two ways:

- its line, by ``normal_to`` a plane (the plane's outward normal) or ``parallel_to`` an axis feature;
- its direction alone, by ``toward`` a feature: from the origin toward the feature's centre, made square to the
  axes whose line is fixed, and no other: two such axes must then come out square to each other, so none is
  turned to fit the other.

``toward`` a feature's centre, or ``toward_axis`` the nearest point of an axis, gives a line its sense. Without
either, ``normal_to`` keeps the plane's outward normal. Two or three axes are stated, square to one another, and
the third completes a right-handed frame.

The rest is refused with ``drawing.unsupported``, naming the field, so no sheet is drawn in a frame the table
doesn't fix: an origin ``at`` a reference, any other intersection, a line that names the wrong kind of feature, a
``parallel_to`` with no sense, one stated axis, axes that aren't square, and a left-handed frame."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing

from benchhand_kernel.drawing.findings import TABLE_INVALID, UNSUPPORTED, DrawingRefused, refused
from benchhand_kernel.drawing.resolved import (
    MODEL_FRAME,
    AxisFeature,
    Feature,
    Frame,
    PlaneFeature,
    Vector,
    cross,
    dot,
    neg,
)

SQUARE = 1e-6
"""The cosine under which two axes are square, and the sine under which a direction gives no sense."""
AXES = ("x", "y", "z")


def _sub(a: Vector, b: Vector) -> Vector:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vector, b: Vector) -> Vector:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scaled(v: Vector, by: float) -> Vector:
    return (v[0] * by, v[1] * by, v[2] * by)


def _length(v: Vector) -> float:
    return math.sqrt(dot(v, v))


def _unit(v: Vector) -> Vector:
    size = _length(v)
    return (v[0] / size + 0.0, v[1] / size + 0.0, v[2] / size + 0.0)


def _unfixed(why: str) -> DrawingRefused:
    return refused(UNSUPPORTED, f"coordinate_frame {why}")


def feature_of(name: str, drawing: ProjectPartDrawing) -> str:
    """The feature a reference names: a datum label's feature, or the feature id itself."""
    datums = drawing.datum_features or {}
    return datums[name].feature if name in datums else name


def _directions(drawing: ProjectPartDrawing) -> list[tuple[str, Any]]:
    spec = drawing.coordinate_frame
    if spec is None:
        return []
    return [(name, getattr(spec, name)) for name in AXES if getattr(spec, name) is not None]


def _named(items: Any, fields: tuple[str, ...], drawing: ProjectPartDrawing) -> set[str]:
    """The features that each item's ``fields`` name, a datum label by its feature."""
    values = (getattr(item, field) for item in items for field in fields)
    return {feature_of(value, drawing) for value in values if value is not None}


def frame_names(drawing: ProjectPartDrawing) -> tuple[set[str], set[str]]:
    """The feature ids the frame and the views name: those resolved as a plane or an axis (lines, origin, a view's
    ``along_axis``), and those only a centre is taken of (``toward``)."""
    spec = drawing.coordinate_frame
    origin = getattr(spec.origin, "intersection", None) if spec is not None else None
    directions = [direction for _, direction in _directions(drawing)]
    views = drawing.views or ()
    resolved = {feature_of(name, drawing) for name in origin or ()}
    resolved |= _named(directions, ("normal_to", "parallel_to", "toward_axis"), drawing)
    resolved |= _named(views, ("along_axis",), drawing)
    return resolved, _named([*directions, *views], ("toward",), drawing)


def _plane_meets_axis(plane: PlaneFeature, axis: AxisFeature) -> Vector:
    along = dot(plane.normal, axis.direction)
    if abs(along) < SQUARE:
        raise _unfixed(
            f"origin: axis {axis.id} lies parallel to plane {plane.id}, so they don't meet in a point"
        )
    t = dot(plane.normal, _sub(plane.point, axis.point)) / along
    return _add(axis.point, _scaled(axis.direction, t))


def _three_planes(planes: list[PlaneFeature]) -> Vector:
    n1, n2, n3 = (p.normal for p in planes)
    determinant = dot(n1, cross(n2, n3))
    if abs(determinant) < SQUARE:
        raise _unfixed("origin: its three planes don't meet in one point")
    d1, d2, d3 = (dot(p.normal, p.point) for p in planes)
    total = _add(_add(_scaled(cross(n2, n3), d1), _scaled(cross(n3, n1), d2)), _scaled(cross(n1, n2), d3))
    return _scaled(total, 1 / determinant)


def _origin(spec: Any, get: Callable[[str], Feature]) -> Vector:
    names = getattr(spec.origin, "intersection", None)
    if names is None:
        raise _unfixed("origin at: the sheet places the origin at an intersection of datums or features only")
    held = [get(name) for name in names]
    planes = [f for f in held if isinstance(f, PlaneFeature)]
    axes = [f for f in held if isinstance(f, AxisFeature)]
    if len(planes) == 1 and len(axes) == 1:
        return _plane_meets_axis(planes[0], axes[0])
    if len(planes) == 3:
        return _three_planes(planes)
    raise _unfixed(
        f"origin intersection {', '.join(names)}: the sheet intersects a plane with an axis, or three planes"
    )


def _line(name: str, direction: Any, get: Callable[[str], Feature]) -> Vector | None:
    """The axis's line, with the sense ``normal_to`` a plane gives, or None when only ``toward`` fixes it."""
    if direction.normal_to is not None:
        feature = get(direction.normal_to)
        if not isinstance(feature, PlaneFeature):
            raise _unfixed(f"{name}: normal_to {direction.normal_to} is no plane feature")
        return feature.normal
    if direction.parallel_to is not None:
        feature = get(direction.parallel_to)
        if not isinstance(feature, AxisFeature):
            raise _unfixed(f"{name}: parallel_to {direction.parallel_to} is no axis feature")
        return feature.direction
    return None


def _toward(
    direction: Any, origin: Vector, get: Callable[[str], Feature], centres: Mapping[str, Vector]
) -> Vector | None:
    """The vector from the origin that gives the axis its sense, or None."""
    if direction.toward is not None:
        return _sub(centres[direction.toward], origin)
    if direction.toward_axis is not None:
        axis = get(direction.toward_axis)
        if not isinstance(axis, AxisFeature):
            raise _unfixed(f"toward_axis {direction.toward_axis} is no axis feature")
        nearest = _add(axis.point, _scaled(axis.direction, dot(_sub(origin, axis.point), axis.direction)))
        return _sub(nearest, origin)
    return None


def _sensed(name: str, direction: Any, line: Vector, toward: Vector | None) -> Vector:
    if toward is None:
        if direction.parallel_to is not None:
            raise _unfixed(
                f"{name}: parallel_to {direction.parallel_to} needs toward or toward_axis for its sense"
            )
        return line
    along = dot(line, toward)
    if abs(along) <= SQUARE * max(1.0, _length(toward)):
        raise _unfixed(f"{name}: what it is toward lies square to it, so it gives the axis no sense")
    return line if along > 0 else neg(line)


def _square_to(name: str, toward: Vector, fixed: list[Vector]) -> Vector:
    """``toward`` with its part along each ``fixed`` axis removed, as a unit vector."""
    left = toward
    for axis in fixed:
        left = _sub(left, _scaled(axis, dot(left, axis)))
    if _length(left) <= SQUARE * max(1.0, _length(toward)):
        raise _unfixed(
            f"{name}: what it is toward lies along the frame's other axes, so it fixes no direction"
        )
    return _unit(left)


def _square(found: dict[str, Vector]) -> None:
    named = sorted(found)
    for index, first in enumerate(named):
        for second in named[index + 1 :]:
            if abs(dot(found[first], found[second])) > SQUARE:
                raise _unfixed(f"{first} and {second}: the axes aren't square to each other")


def _completed(found: dict[str, Vector]) -> tuple[Vector, Vector, Vector]:
    """The three axes of the right-handed frame that ``found``, two or three axes, states."""
    if len(found) < 2:
        raise _unfixed(f"states only its {next(iter(found))} axis; two axes fix the frame")
    if len(found) == 3 and dot(cross(found["x"], found["y"]), found["z"]) < 1 - SQUARE:
        raise refused(TABLE_INVALID, "coordinate_frame x, y and z: the frame is left-handed")
    for name, (first, second) in {"x": ("y", "z"), "y": ("z", "x"), "z": ("x", "y")}.items():
        if name not in found:
            found[name] = cross(found[first], found[second])
    return _unit(found["x"]), _unit(found["y"]), _unit(found["z"])


def resolve_frame(
    drawing: ProjectPartDrawing, features: Mapping[str, Feature], centres: Mapping[str, Vector]
) -> Frame:
    """The drawing's coordinate frame, or the model's when it states none. ``features`` holds every feature that
    ``frame_names`` resolves, and ``centres`` the centre of every feature it takes a centre of."""
    if drawing.coordinate_frame is None:
        return MODEL_FRAME

    def get(name: str) -> Feature:
        return features[feature_of(name, drawing)]

    centred = {name: centres[feature_of(name, drawing)] for name in _toward_names(drawing)}
    origin = _rounded(_origin(drawing.coordinate_frame, get))
    found: dict[str, Vector] = {}
    alone: list[tuple[str, Vector]] = []
    for name, direction in _directions(drawing):
        line, toward = _line(name, direction, get), _toward(direction, origin, get, centred)
        if line is None:
            if toward is None:
                raise _unfixed(f"{name}: names neither a line nor what it is toward")
            alone.append((name, toward))
        else:
            found[name] = _sensed(name, direction, line, toward)
    _square(found)
    fixed = list(found.values())
    for name, toward in alone:
        found[name] = _square_to(name, toward, fixed)
    _square(found)
    x, y, z = _completed(found)
    return Frame(origin, x, y, z)


def _rounded(v: Vector) -> Vector:
    """To 1 nm, as ``resolve`` rounds what it measures, so the origin doesn't carry the arithmetic's last bit."""
    return (round(v[0], 9) + 0.0, round(v[1], 9) + 0.0, round(v[2], 9) + 0.0)


def _toward_names(drawing: ProjectPartDrawing) -> set[str]:
    return {direction.toward for _, direction in _directions(drawing) if direction.toward is not None}
