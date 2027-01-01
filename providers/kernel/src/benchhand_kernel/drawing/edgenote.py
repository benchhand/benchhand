# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Rounds and chamfers the sheet sizes in one general note (design-v8.7 §10 Part sheets; bead bhn-xpml3).

A feature of ``presentation = "general_note"`` is a round or a chamfer whose size goes in the sheet's general note of
undimensioned fillets and edge breaks, never in a dimension of its own. The layer measures it on the part's STEP from
the faces its witnesses name (``resolve._faces``): a round on cylinder or torus faces, its radius; a chamfer on plane
or cone faces, a 45° edge break, its leg. Every face of one feature measures the same size as the sheet draws it, or
the feature is refused. The note groups the features by kind and size: one line for the rounds, ``Undimensioned
edges R0.5``, and one for the chamfers, ``Break edges 0.2 × 45°``, each listing its sizes from the smallest, per the 3D
model when there are several, since the model then says which edge takes which.

What the layer doesn't draw is refused: before anything is drawn, a general note on a feature that a dimension, a
tolerance or a datum names too, as it gets no individual dimension (``intent.noted_messages``); once the part is read,
a feature of size, a face that is no round or chamfer, a chamfer that isn't 45°, or faces of one feature of different
sizes (``measure``)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Surface

from benchhand_kernel.drawing.findings import FEATURE_UNKNOWN, UNSUPPORTED, DrawingRefused, Finding
from benchhand_kernel.drawing.fits import drawn_size
from benchhand_kernel.drawing.resolve import _faces, _solid_findings, _Unresolved

ROUND, CHAMFER = "round", "chamfer"
EDGE_NOTE_OWNER = "edge_notes"  # the painted list's owner of the note's lines
ROUND_NOTE = "Undimensioned edges"
CHAMFER_NOTE = "Break edges"
PER_MODEL = "per the 3D model"
SIZE_KINDS = frozenset({"bore", "shaft", "ribbed_bore"})
"""The ``features.json`` kinds of a feature of size, which is no edge: its cylinder is a bore's or a shaft's."""
ANGLE_DEGREES = 45.0
ANGLE_TOLERANCE_DEGREES = 0.5
"""How far from 45° a chamfer face may lean to either face it breaks and still be drawn as a 45° edge break."""


def _value(item: object) -> str:
    return str(getattr(item, "value", item))


@dataclass(frozen=True)
class EdgeNote:
    """The general note's line for one kind: ``kind`` round or chamfer, its sizes as drawn, the smallest first, and
    the features it covers."""

    kind: str
    sizes: tuple[str, ...]
    features: tuple[str, ...]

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


def _neighbours(face: bd.Face, faces: Sequence[bd.Face]) -> list[bd.Face]:
    """The faces of the part that share an edge with ``face``."""
    edges = face.edges()
    return [
        other
        for other in faces
        if not other.wrapped.IsSame(face.wrapped)
        and any(edge.wrapped.IsSame(mine.wrapped) for edge in other.edges() for mine in edges)
    ]


def _angle(first: bd.Vector, second: bd.Vector) -> float:
    cosine = max(-1.0, min(1.0, first.normalized().dot(second.normalized())))
    return math.degrees(math.acos(cosine))


def _extent(face: bd.Face, direction: bd.Vector) -> float:
    along = [bd.Vector(v).dot(direction.normalized()) for v in face.vertices()]
    return max(along) - min(along)


def _plane_leg(name: str, face: bd.Face, faces: Sequence[bd.Face]) -> float:
    """A plane chamfer's leg: it leans 45° to each of the two faces it breaks, which meet square, and spans the leg
    along each one's normal."""
    normal = _normal(face)
    broken = [
        other
        for other in _neighbours(face, faces)
        if other.geom_type == bd.GeomType.PLANE
        and abs(_angle(normal, _normal(other)) - ANGLE_DEGREES) <= ANGLE_TOLERANCE_DEGREES
    ]
    if len(broken) != 2:
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: a chamfer face doesn't lean {ANGLE_DEGREES:g}° to two plane faces it breaks; the "
            f"general note states {ANGLE_DEGREES:g}° edge breaks only",
        )
    legs = [_extent(face, _normal(other)) for other in broken]
    return sum(legs) / 2


def _cone_leg(name: str, face: bd.Face) -> float:
    """A cone chamfer's leg along its axis, for a cone whose half-angle is 45°, so both legs are equal."""
    cone = BRepAdaptor_Surface(face.wrapped).Cone()
    if abs(abs(math.degrees(cone.SemiAngle())) - ANGLE_DEGREES) > ANGLE_TOLERANCE_DEGREES:
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: a chamfer cone's half-angle isn't {ANGLE_DEGREES:g}°; the general note states "
            f"{ANGLE_DEGREES:g}° edge breaks only",
        )
    direction = cone.Axis().Direction()
    return _extent(face, bd.Vector(direction.X(), direction.Y(), direction.Z()))


def _size(name: str, face: bd.Face, faces: Sequence[bd.Face]) -> tuple[str, float]:
    """The kind and size of one face of a noted feature."""
    kind = face.geom_type
    if kind == bd.GeomType.CYLINDER:
        return ROUND, BRepAdaptor_Surface(face.wrapped).Cylinder().Radius()
    if kind == bd.GeomType.TORUS:
        return ROUND, BRepAdaptor_Surface(face.wrapped).Torus().MinorRadius()
    if kind == bd.GeomType.CONE:
        return CHAMFER, _cone_leg(name, face)
    if kind == bd.GeomType.PLANE:
        return CHAMFER, _plane_leg(name, face, faces)
    raise _Unresolved(
        UNSUPPORTED,
        f"feature {name}: presentation general_note: a {kind.name.lower()} face is no round or chamfer; the general "
        "note sizes rounds on cylinders or tori and chamfers on planes or cones",
    )


def measure(name: str, faces: Sequence[bd.Face], entry: Mapping[str, Any] | None) -> tuple[str, str]:
    """The kind and drawn size of the noted feature ``entry`` locates: every face of it one kind and one size."""
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    if entry.get("kind") in SIZE_KINDS:
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: presentation general_note: it is a {entry['kind']}, a feature of size; the general "
            "note sizes rounds and chamfers only",
        )
    numbers = _faces(name, list(faces), entry["locator"]["patches"], any_support=True)
    found = {(kind, drawn_size(size)) for kind, size in (_size(name, faces[n], faces) for n in numbers)}
    if len(found) != 1:
        listed = ", ".join(f"{kind} {size}" for kind, size in sorted(found))
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: its faces measure {listed}; the general note states one size for a feature, so give "
            "each its own feature",
        )
    ((kind, size),) = found
    return kind, size


def edge_notes(shape: bd.Shape, features: Mapping[str, Any], names: set[str]) -> tuple[EdgeNote, ...]:
    """The general note's lines for the features ``names``, the rounds' first, each with its sizes from the
    smallest; ``DrawingRefused`` names every feature that can't be measured (:func:`measure`)."""
    if not names:
        return ()
    findings = _solid_findings(shape, names)
    if findings:
        raise DrawingRefused(findings)
    faces = list(shape.faces())
    measured: dict[str, tuple[str, str]] = {}
    for name in sorted(names):
        try:
            measured[name] = measure(name, faces, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)
    out = []
    for kind in (ROUND, CHAMFER):
        of_kind = {name: size for name, (each, size) in measured.items() if each == kind}
        if of_kind:
            sizes = tuple(sorted(set(of_kind.values()), key=float))
            out.append(EdgeNote(kind, sizes, tuple(sorted(of_kind))))
    return tuple(out)
