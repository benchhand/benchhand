# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Prove an axis datum (ISO 5459) on the part's STEP before any view is laid out (M6.4b, bead bhn-bn3w.9.12; PR #1497
review r1, P0).

An axis datum's feature must hold the derived axis of a whole bore or shaft: its cylinder faces, by their trims, go
once round the axis (``resolve_whole_axes``, the proof a general size uses), so a part cut lengthwise through a bore
leaves no datum on its half wall. A partial cylinder stays a feature a radius can measure; it is only no datum.

The datum's line, its point and its direction, and where it stands at both of its ends, must also be the part's
turning axis, proven from the STEP alone (``turning_axis``; each face of revolution is held to it at both ends of
its own axial extent, as the datum is, so no axis drifts off it across a long face): every face is a plane square to one line, or a surface of revolution about it (a cylinder, a
cone, a torus, a surface of revolution, or a sphere centred on it). A part with a face of any other kind, or with
faces of revolution about two lines, as an off-centre bore makes it, has no proven turning axis, and the turning-axis
rule accepts no datum axis on it. A view's ``along_axis`` is never read: it names the axis the view looks along, which may
well be the datum, so it proves nothing about the datum. Each refusal is ``drawing.unsupported``.

On a part with no proven turning axis (bead bhn-hdcaj.36, batch B2), an axis datum that no circular runout cites is
proven by its own feature alone: the feature is a whole bore or shaft, as above, and each of its cylinder faces
turns about the feature's one axis line, by direction and point and at both ends of the face's own axial extent
(``_own_axis_message``). That line is then the datum's derived axis exactly, whatever the rest of the part is. A
circular runout still needs the part's turning axis: the surface it controls must turn about the datum, which only
that proof gives.

The feature's wall may also be interrupted, as flutes and a neck cut LMP-0004's cap (lead's D13, batch B3): batch E's
rule holds every piece of it to one axis line and one radius, and each piece goes once round the axis somewhere
(``resolve_ringed_axes``). Its faces must still turn about its line, its first face's own as the STEP gives it, at
both ends of each face's extent from its exact geometry (``held_to``, which that resolver and ``_fits`` both apply),
so the line is exact within ``AXIS_MM`` over every piece, never an approximation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_SurfaceType
from OCP.gp import gp_Ax1

from benchhand_kernel.drawing.annotations import RUNOUT, Datum, ToleranceFrame, undrawn_datum_frames
from benchhand_kernel.drawing.findings import UNSUPPORTED, DrawingRefused, Finding
from benchhand_kernel.drawing.resolve import AXIS_MM, held_to, resolve_ringed_axes, resolve_whole_axes
from benchhand_kernel.drawing.resolved import AxisFeature, Feature

Line = tuple[bd.Vector, bd.Vector]
"""A point on a line and its unit direction."""

_AXIAL = {
    GeomAbs_SurfaceType.GeomAbs_Cylinder: lambda s: s.Cylinder().Axis(),
    GeomAbs_SurfaceType.GeomAbs_Cone: lambda s: s.Cone().Axis(),
    GeomAbs_SurfaceType.GeomAbs_Torus: lambda s: s.Torus().Axis(),
    GeomAbs_SurfaceType.GeomAbs_SurfaceOfRevolution: lambda s: s.AxeOfRevolution(),
}
"""How each kind of surface of revolution gives its axis."""


def _line(axis: gp_Ax1) -> Line:
    point, direction = axis.Location(), axis.Direction()
    return bd.Vector(point.X(), point.Y(), point.Z()), bd.Vector(direction.X(), direction.Y(), direction.Z())


def _off(point: bd.Vector, line: Line) -> float:
    """How far ``point`` lies from ``line``."""
    origin, direction = line
    delta = point - origin
    return (delta - direction * delta.dot(direction)).length


def _parallel(direction: bd.Vector, line: Line) -> bool:
    return direction.cross(line[1]).length <= AXIS_MM


def _same_line(other: Line, line: Line) -> bool:
    return _parallel(other[1], line) and _off(other[0], line) <= AXIS_MM


def _within(ends: Sequence[bd.Vector], line: Line) -> bool:
    """Whether every one of ``ends`` lies within ``AXIS_MM`` of ``line``, square to it."""
    return all(_off(end, line) <= AXIS_MM for end in ends)


def _fits(face: bd.Face, surface: BRepAdaptor_Surface, line: Line) -> bool:
    """Whether a face's surface turns about ``line``: a plane square to it, a sphere centred on it, or a surface of
    revolution whose axis is it, by direction and point, and by where the axis stands from ``line`` at both ends of
    the face's axial extent from its exact geometry, not its vertices (``held_to``; a direction within ``AXIS_MM``
    alone lets an axis drift across a long face, and an end trimmed at a slant reaches furthest between vertices)."""
    kind = surface.GetType()
    if kind == GeomAbs_SurfaceType.GeomAbs_Plane:
        return _parallel(_line(surface.Plane().Axis())[1], line)
    if kind == GeomAbs_SurfaceType.GeomAbs_Sphere:
        centre = surface.Sphere().Location()
        return _off(bd.Vector(centre.X(), centre.Y(), centre.Z()), line) <= AXIS_MM
    axial = _AXIAL.get(kind)
    if axial is None:
        return False
    own = _line(axial(surface))
    return _same_line(own, line) and held_to(face, own, line)


def turning_axis(shape: bd.Shape) -> tuple[Line | None, str]:
    """The one line every face of ``shape`` turns about, or None with why no such line is proven. The first face
    with an axis, in STEP order, names the candidate; every face must then fit it (``_fits``)."""
    faces = list(shape.faces())
    surfaces = [BRepAdaptor_Surface(face.wrapped) for face in faces]
    first = next((s for s in surfaces if s.GetType() in _AXIAL), None)
    if first is None:
        return None, "no face of the part is a cylinder, a cone, a torus or a surface of revolution"
    line = _line(_AXIAL[first.GetType()](first))
    misfits = sum(1 for face, surface in zip(faces, surfaces, strict=True) if not _fits(face, surface, line))
    if misfits:
        return (
            None,
            f"{misfits} of its {len(surfaces)} faces are not of revolution about the axis of its first face of revolution",
        )
    return line, ""


def _named(datum: Datum) -> str:
    return f"datum {datum.label}: role axis: {datum.feature}"


def _not_whole(datum: Datum) -> str:
    return f"{_named(datum)} isn't the whole wall of a bore or shaft by its face trims, so it holds no axis"


def _own(feature: AxisFeature) -> Line:
    return bd.Vector(*feature.point), bd.Vector(*feature.direction).normalized()


def _datum_message(
    datum: Datum, feature: AxisFeature, whole: bool, turning: tuple[Line | None, str]
) -> str | None:
    """Why the datum's feature holds no proven turning axis, or None when it does."""
    named = _named(datum)
    if not whole:
        return _not_whole(datum)
    line, why = turning
    own = _own(feature)
    if line is None:
        return f"{named}: the part has no proven turning axis to match its axis against: {why}"
    ends = [bd.Vector(*end) for end in feature.ends]
    if not (_same_line(own, line) and _within(ends, line)):
        return f"{named}: its axis is not the part's turning axis"
    return None


def _own_axis_message(datum: Datum, feature: AxisFeature, held: bool, faces: Sequence[bd.Face]) -> str | None:
    """Why the datum's feature holds no one exact axis of its own, or None when it does: it must be a whole bore or
    shaft, or one whose every piece goes once round its axis (``held``: ``resolve_whole_axes`` or
    ``resolve_ringed_axes``), and each of its cylinder faces (``faces``, the STEP's faces) must turn about the
    feature's axis line at both ends of its own axial extent (``_fits``), so no face's axis drifts off that line
    across its length."""
    if not held:
        return (
            f"{_named(datum)} isn't a whole bore or shaft by its face trims, nor one each piece of whose wall goes "
            "once round its axis and each face of which turns about its line, so it holds no axis"
        )
    misfits = _misfits(feature, faces)
    if misfits is not None:
        return (
            f"{_named(datum)}: {misfits[0]} of its {misfits[1]} cylinder faces don't turn about its axis line at both "
            "ends of their extent, so it holds no one exact axis"
        )
    return None


def _misfits(feature: AxisFeature, faces: Sequence[bd.Face]) -> tuple[int, int] | None:
    """How many of the feature's cylinder faces don't turn about its axis line at both ends of their extent
    (``_fits``), of how many the STEP holds, or None when it holds them all and each turns about it. The line is its
    first face's own, as the STEP gives it, never the feature's rounded point and direction: rounding may move the
    line toward a face that drifts off the true one."""
    held = [faces[number] for number in feature.faces if 0 <= number < len(faces)]
    surfaces = [BRepAdaptor_Surface(face.wrapped) for face in held]
    axial = _AXIAL.get(surfaces[0].GetType()) if surfaces else None
    if axial is None:
        return len(held), len(held)
    own = _line(axial(surfaces[0]))
    misfits = sum(1 for face, surface in zip(held, surfaces, strict=True) if not _fits(face, surface, own))
    if len(held) != len(feature.faces) or misfits:
        return misfits, len(held)
    return None


def prove_axis_datums(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    datums: Sequence[Datum],
    features: Mapping[str, Feature],
    frames: Sequence[ToleranceFrame] = (),
) -> None:
    """``DrawingRefused`` with one ``drawing.unsupported`` finding for each axis datum whose feature holds no proven
    axis line: the part's turning axis, through a whole bore or shaft, when the part has one or a circular runout in
    ``frames`` cites the datum, else the feature's own one exact axis line over its whole or interrupted wall; and one
    for each of ``frames`` that refers to such a datum (``undrawn_datum_frames``). The annotation model has already
    refused an axis datum on anything but an axis feature."""
    axial = [datum for datum in datums if datum.role == "axis"]
    if not axial:
        return
    whole = resolve_whole_axes(shape, features_entry, {datum.feature for datum in axial})
    turning = turning_axis(shape)
    runout = {label for frame in frames if frame.characteristic in RUNOUT for label in frame.datums}
    on_turning = [datum for datum in axial if turning[0] is not None or datum.label in runout]
    own = {datum.feature for datum in axial if datum not in on_turning}
    held = set(whole) | set(resolve_ringed_axes(shape, features_entry, own - set(whole)))
    faces = list(shape.faces())
    findings = []
    unproven = set()
    for datum in axial:
        feature = features[datum.feature]
        assert isinstance(feature, AxisFeature)  # the annotation model's role rule
        if datum in on_turning:
            message = _datum_message(datum, feature, datum.feature in whole, turning)
        else:
            message = _own_axis_message(datum, feature, datum.feature in held, faces)
        if message is not None:
            findings.append(Finding(UNSUPPORTED, message))
            unproven.add(datum.label)
    if findings:
        raise DrawingRefused([*findings, *undrawn_datum_frames(unproven, frames)])
