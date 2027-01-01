# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Rounds and chamfers the sheet sizes in one general note (design-v8.7 §10 Part sheets; bead bhn-xpml3).

A feature of ``presentation = "general_note"`` is a round or a chamfer whose size goes in the sheet's general note,
never in a dimension of its own. ``features.json`` must declare it a ``round`` or a ``chamfer``, and the layer proves
it one on the part's STEP from the faces its witnesses name: a round is a cylinder or torus face that meets two faces
beside it tangentially, and its size is its radius; a chamfer is a plane that leans 45° to two plane faces that meet
square, with equal legs, or a 45° cone that breaks the square corner of a plane end and a cylinder wall on its axis,
as a countersink does, not a taper between two walls; its size is its leg, from the face's exact extent
(``resolve.axial_extent``). Every face of one feature measures the same size as the sheet draws it, or the feature is
refused. The note groups the features by kind and size: one line for the rounds, ``Rounded edges where flagged:
R0.5``, and one for the chamfers, ``Broken edges where flagged: 0.2 × 45°``, each listing its sizes from the smallest,
per the 3D model when there are several. The line binds its size to the edges it sizes only: a flag holding the line's
number stands by each of their edge-connected surfaces (``EdgePart``, ``annotations.EdgeFlag``), so the note never
reads as a size for every edge the sheet doesn't dimension (PR #1776 review r1).

What the layer doesn't draw is refused: before anything is drawn, a general note on a feature that a dimension, a
tolerance, a datum or a view names too (``intent.noted_messages``); once the part is read, a feature declared no
round or chamfer, a face that doesn't prove the kind, faces of one feature of different sizes (``measure``), and a
face of a noted feature that another feature the table names holds too (``refuse_noted_faces``)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Surface

from benchhand_kernel.drawing.findings import FEATURE_UNKNOWN, UNSUPPORTED, DrawingRefused, Finding
from benchhand_kernel.drawing.fits import drawn_size
from benchhand_kernel.drawing.resolve import (
    _face,
    _solid_findings,
    _Unresolved,
    axial_extent,
    held_to,
    patch_parts,
)
from benchhand_kernel.drawing.resolved import Vector

ROUND, CHAMFER = "round", "chamfer"
EDGE_NOTE_OWNER = "edge_notes"  # the painted list's owner of the note's lines
ROUND_NOTE = "Rounded edges where flagged:"
CHAMFER_NOTE = "Broken edges where flagged:"
PER_MODEL = "per the 3D model"
EDGE_KINDS = frozenset({ROUND, CHAMFER})
"""The ``features.json`` kinds the general note sizes: a feature must declare itself a round or a chamfer."""
ANGLE_DEGREES = 45.0
ANGLE_TOLERANCE_DEGREES = 0.5
"""How far from 45° a chamfer face may lean to either face it breaks, how far from square those two faces may meet,
and how far from tangent a round may meet a face it blends, and still be drawn."""
SQUARE_DEGREES = 90.0


def _value(item: object) -> str:
    return str(getattr(item, "value", item))


@dataclass(frozen=True)
class EdgePart:
    """One edge-connected surface of a noted feature (``resolve.patch_parts``): the indices of the witness patches
    on it and their points. The note's flag stands by each (PR #1776 review r1)."""

    feature: str
    patches: tuple[int, ...]
    witnesses: tuple[Vector, ...]


@dataclass(frozen=True)
class Measured:
    """A noted feature as the part measures it: its kind, its size as drawn, its faces of the part's STEP, by index,
    and its surfaces."""

    kind: str
    size: str
    faces: tuple[int, ...]
    parts: tuple[EdgePart, ...]


@dataclass(frozen=True)
class EdgeNote:
    """The general note's line for one kind: ``kind`` round or chamfer, its sizes as drawn, the smallest first, the
    features it covers, their faces of the part's STEP and each of their surfaces, which a flag of the line's number
    marks."""

    kind: str
    sizes: tuple[str, ...]
    features: tuple[str, ...]
    faces: tuple[tuple[str, tuple[int, ...]], ...] = ()
    parts: tuple[EdgePart, ...] = ()

    @property
    def text(self) -> str:
        if self.kind == ROUND:
            stated = ", ".join(f"R{size}" for size in self.sizes)
            head = ROUND_NOTE
        else:
            stated = ", ".join(f"{size} \u00d7 {ANGLE_DEGREES:g}\u00b0" for size in self.sizes)
            head = CHAMFER_NOTE
        return f"{head} {stated}" + (f", {PER_MODEL}" if len(self.sizes) > 1 else "")


def _normal(face: bd.Face) -> bd.Vector:
    return face.normal_at(face.center())


def _neighbours(face: bd.Face, faces: Sequence[bd.Face]) -> list[tuple[bd.Face, list[bd.Edge]]]:
    """The faces of the part that share an edge with ``face``, each with the edges they share."""
    edges = face.edges()
    out = []
    for other in faces:
        if other.wrapped.IsSame(face.wrapped):
            continue
        shared = [edge for edge in other.edges() if any(edge.wrapped.IsSame(mine.wrapped) for mine in edges)]
        if shared:
            out.append((other, shared))
    return out


def _angle(first: bd.Vector, second: bd.Vector) -> float:
    cosine = max(-1.0, min(1.0, first.normalized().dot(second.normalized())))
    return math.degrees(math.acos(cosine))


def _meets(face: bd.Face, other: bd.Face, edge: bd.Edge) -> float:
    """The angle between the two faces' outward normals at the middle of the edge they share."""
    point = edge.position_at(0.5)
    return _angle(face.normal_at(point), other.normal_at(point))


def _span(face: bd.Face, direction: bd.Vector) -> float:
    """How far the face reaches along ``direction``, from its exact geometry (``resolve.axial_extent``)."""
    low, high = axial_extent(face, (bd.Vector(0, 0, 0), direction.normalized()))
    return high - low


def _refused(name: str, why: str) -> _Unresolved:
    return _Unresolved(
        UNSUPPORTED,
        f"feature {name}: {why}; the general note states {ANGLE_DEGREES:g}° breaks of square edges only",
    )


def _plane_leg(name: str, face: bd.Face, faces: Sequence[bd.Face]) -> float:
    """A plane chamfer's leg: it leans 45° to each of the two plane faces it breaks, those meet square, and it spans
    the same leg along each one's normal."""
    normal = _normal(face)
    broken = [
        other
        for other, _ in _neighbours(face, faces)
        if other.geom_type == bd.GeomType.PLANE
        and abs(_angle(normal, _normal(other)) - ANGLE_DEGREES) <= ANGLE_TOLERANCE_DEGREES
    ]
    if len(broken) != 2:
        raise _refused(name, f"a chamfer face doesn't lean {ANGLE_DEGREES:g}° to two plane faces it breaks")
    corner = _angle(_normal(broken[0]), _normal(broken[1]))
    if abs(corner - SQUARE_DEGREES) > ANGLE_TOLERANCE_DEGREES:
        raise _refused(name, f"the two faces a chamfer face breaks meet at {corner:.1f}°, not square")
    legs = {drawn_size(_span(face, _normal(other))) for other in broken}
    if len(legs) != 1:
        raise _refused(
            name, f"a chamfer face's legs are {' and '.join(sorted(legs, key=float))} mm, not equal"
        )
    return _span(face, _normal(broken[0]))


def _axis_of(adaptor: Any) -> tuple[bd.Vector, bd.Vector]:
    axis = adaptor.Axis()
    at, along = axis.Location(), axis.Direction()
    return bd.Vector(at.X(), at.Y(), at.Z()), bd.Vector(along.X(), along.Y(), along.Z())


def _square_end(face: bd.Face, other: bd.Face, axis: tuple[bd.Vector, bd.Vector]) -> str | None:
    """What square corner of revolution ``other`` bounds a chamfer cone on: ``"end"`` for a plane square to the
    cone's axis, ``"wall"`` for a cylinder on that axis, ``"same cone"`` for another piece of a seam-split 45° cone on
    it, None for anything else."""
    if other.geom_type == bd.GeomType.PLANE:
        parallel = min(_angle(_normal(other), axis[1]), 180.0 - _angle(_normal(other), axis[1]))
        return "end" if parallel <= ANGLE_TOLERANCE_DEGREES else None
    if other.geom_type == bd.GeomType.CYLINDER:
        own = _axis_of(BRepAdaptor_Surface(other.wrapped).Cylinder())
        parallel = min(_angle(own[1], axis[1]), 180.0 - _angle(own[1], axis[1]))
        return "wall" if parallel <= ANGLE_TOLERANCE_DEGREES and held_to(other, own, axis) else None
    if other.geom_type == bd.GeomType.CONE:
        cone = BRepAdaptor_Surface(other.wrapped).Cone()
        own = _axis_of(cone)
        parallel = min(_angle(own[1], axis[1]), 180.0 - _angle(own[1], axis[1]))
        same = abs(abs(math.degrees(cone.SemiAngle())) - ANGLE_DEGREES) <= ANGLE_TOLERANCE_DEGREES
        return (
            "same cone"
            if same and parallel <= ANGLE_TOLERANCE_DEGREES and held_to(other, own, axis)
            else None
        )
    return None


def _cone_leg(name: str, face: bd.Face, faces: Sequence[bd.Face]) -> float:
    """A cone chamfer's leg along its axis: its half-angle is 45°, so both legs are equal, and it breaks the square
    corner of a plane end square to its axis and a cylinder wall on it, as a countersink or a shaft's end chamfer
    does, not a taper between two walls."""
    cone = BRepAdaptor_Surface(face.wrapped).Cone()
    if abs(abs(math.degrees(cone.SemiAngle())) - ANGLE_DEGREES) > ANGLE_TOLERANCE_DEGREES:
        raise _refused(name, f"a chamfer cone's half-angle isn't {ANGLE_DEGREES:g}°")
    axis = _axis_of(cone)
    ends = {_square_end(face, other, axis) for other, _ in _neighbours(face, faces)}
    if not {"end", "wall"} <= ends or None in ends:
        raise _refused(
            name,
            "a chamfer cone doesn't break the square corner of a plane end and a cylinder wall on its axis",
        )
    return _span(face, axis[1])


def _round_radius(name: str, face: bd.Face, faces: Sequence[bd.Face], radius: float) -> float:
    """A round's radius, once it is shown to blend two faces: it meets two of its neighbours tangentially."""
    tangent = [
        other
        for other, shared in _neighbours(face, faces)
        if any(_meets(face, other, edge) <= ANGLE_TOLERANCE_DEGREES for edge in shared)
    ]
    if len(tangent) < 2:
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: a round face meets {len(tangent)} of the faces beside it tangentially, not two, so it "
            "blends no edge; the general note sizes rounds that blend two faces only",
        )
    return radius


def _size(name: str, face: bd.Face, faces: Sequence[bd.Face]) -> tuple[str, float]:
    """The kind and size of one face of a noted feature."""
    kind = face.geom_type
    if kind == bd.GeomType.CYLINDER:
        return ROUND, _round_radius(name, face, faces, BRepAdaptor_Surface(face.wrapped).Cylinder().Radius())
    if kind == bd.GeomType.TORUS:
        return ROUND, _round_radius(
            name, face, faces, BRepAdaptor_Surface(face.wrapped).Torus().MinorRadius()
        )
    if kind == bd.GeomType.CONE:
        return CHAMFER, _cone_leg(name, face, faces)
    if kind == bd.GeomType.PLANE:
        return CHAMFER, _plane_leg(name, face, faces)
    raise _Unresolved(
        UNSUPPORTED,
        f"feature {name}: presentation general_note: a {kind.name.lower()} face is no round or chamfer; the general "
        "note sizes rounds on cylinders or tori and chamfers on planes or cones",
    )


def _declared(name: str, entry: Mapping[str, Any] | None) -> tuple[str, Sequence[Mapping[str, Any]]]:
    """The kind ``features.json`` declares for a noted feature, a round or a chamfer, or refused, and its witness
    patches."""
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    declared = entry.get("kind")
    if declared not in EDGE_KINDS:
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: presentation general_note: features.json declares it a {declared}, not a round or a "
            "chamfer; the general note sizes rounds and chamfers only",
        )
    return str(declared), entry["locator"]["patches"]


def measure(name: str, faces: Sequence[bd.Face], entry: Mapping[str, Any] | None) -> Measured:
    """The noted feature ``entry`` locates as the part measures it: declared a round or a chamfer, every face of it
    that kind and one size, each shown to blend or break an edge."""
    declared, patches = _declared(name, entry)
    on = [
        _face(name, list(faces), index, patch, bd.GeomType[patch["support_type"].upper()])
        for index, patch in enumerate(patches)
    ]
    numbers = sorted(set(on))
    found = {(kind, drawn_size(size)) for kind, size in (_size(name, faces[n], faces) for n in numbers)}
    if len(found) != 1:
        listed = ", ".join(f"{kind} {size}" for kind, size in sorted(found))
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: its faces measure {listed}; the general note states one size for a feature, so give "
            "each its own feature",
        )
    ((kind, size),) = found
    if kind != declared:
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: features.json declares it a {declared}, but its faces are a {kind}'s",
        )
    points = [tuple(float(c) for c in patch["point_mm"]) for patch in patches]
    parts = tuple(
        EdgePart(name, group, tuple((points[i][0], points[i][1], points[i][2]) for i in group))
        for group in patch_parts(faces, on)
    )
    return Measured(kind, size, tuple(numbers), parts)


def _lines(measured: Mapping[str, Measured]) -> tuple[EdgeNote, ...]:
    out = []
    for kind in (ROUND, CHAMFER):
        of_kind = {name: each for name, each in sorted(measured.items()) if each.kind == kind}
        if of_kind:
            sizes = tuple(sorted({each.size for each in of_kind.values()}, key=float))
            out.append(
                EdgeNote(
                    kind,
                    sizes,
                    tuple(of_kind),
                    tuple((name, each.faces) for name, each in of_kind.items()),
                    tuple(part for each in of_kind.values() for part in each.parts),
                )
            )
    return tuple(out)


def edge_notes(shape: bd.Shape, features: Mapping[str, Any], names: set[str]) -> tuple[EdgeNote, ...]:
    """The general note's lines for the features ``names``, the rounds' first, each with its sizes from the
    smallest; ``DrawingRefused`` names every feature that can't be measured (:func:`measure`)."""
    if not names:
        return ()
    findings = _solid_findings(shape, names)
    if findings:
        raise DrawingRefused(findings)
    faces = list(shape.faces())
    measured: dict[str, Measured] = {}
    for name in sorted(names):
        try:
            measured[name] = measure(name, faces, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)
    return _lines(measured)


def noted_faces(lines: Sequence[EdgeNote]) -> dict[int, str]:
    """Each face of the part's STEP a noted feature holds, with that feature."""
    return {face: name for line in lines for name, faces in line.faces for face in faces}


def refuse_noted_faces(lines: Sequence[EdgeNote], named: Mapping[str, Any]) -> None:
    """``drawing.unsupported`` when a face a noted feature holds is a face of a feature the table names too, under
    another id, as a second locator on one surface is: an edge the general note sizes gets no individual dimension,
    whatever id names it (PR #1776 review r1). ``named`` holds each resolved feature, with its faces."""
    held = noted_faces(lines)
    for other, feature in sorted(named.items()):
        shared = sorted(set(held) & set(feature.faces))
        if shared:
            raise DrawingRefused(
                [
                    Finding(
                        UNSUPPORTED,
                        f"feature {held[shared[0]]}: presentation general_note: face {shared[0]} of the part's STEP "
                        f"is feature {other}'s too; an edge the general note sizes gets no individual dimension",
                    )
                ]
            )
