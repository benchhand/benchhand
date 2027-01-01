# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The annotation model, from the part's ``[drawing]`` table and the resolved features (design-v8.7 §10 Part sheets;
ported from ``research/drawing-layer/drawing_layer/annotations.py``). Every value is measured on the STEP; the table
states what to dimension, never a value.

The rules refuse a drawing that would be invalid GD&T (ISO 1101, ISO 5459), before any layout:

- a form tolerance (flatness, cylindricity) names no datum, and any other characteristic needs one. The form-datum
  refusal is an idea borrowed from build123d-techdraw (Apache-2.0, https://github.com/szubster/build123d-techdraw,
  ``gdt.py``), reimplemented; a datum label in a frame is declared in ``datum_features``;
- a frame's zone and feature fit its characteristic: flatness controls a plane surface within two parallel planes,
  so it has no cylindrical zone and never controls an axis, and circular runout a surface of revolution within two
  circles. These give ``drawing.tolerance_invalid``;
- an axis datum (M6.4b) names an axis feature and a plane datum a plane, and a circular runout is drawn about one
  axis datum, on a surface that shares no STEP face with that datum's feature; any other is ``drawing.unsupported``;
- a dimension that locates a position-toleranced feature from a datum of its frame is basic, drawn boxed, and so
  carries no tolerance of its own;
- a position frame needs its feature's exact location fully defined by those basic dimensions, or it is refused with
  ``frame.location_undefined``.

The edges' general indication (ISO 13715) is painted from the record's limits, in the prototype's ISO wording
(``reference/skills/cad-drawings/tests/test_part_drawings.py``, ``EdgeAndTextureIndications``). Every value the record
states, an edge limit, a tolerance zone, a texture limit or a tolerance policy's limits, is painted as the record
writes it (``exact``), never rounded.

A radius with ``count`` states the equal radii of every feature it lists once, as ``2x R3``; features whose radii
the sheet draws differently are refused with ``drawing.count_unequal``. A radius with ``centre`` locates its arc's
centre by one coordinate from each of its two datums' planes, each parallel to the arc's axis and not to each other:
two ``axis_distance`` dimensions of their own (``centre_id``), and the arc gets centre lines, as a feature of size
does. A fillet's round, whose centre its tangent faces fix, gets neither. A ``depth`` is the distance between two parallel planes
along their normal; planes that aren't parallel are refused with ``drawing.depth_not_parallel``.

A ``location`` of one plane with no ``datum_frame`` is its distance from the coordinate frame's origin plane parallel
to it (the lead's ruling D9), a ``length`` of one bore or shaft is the distance between its ends, each a whole
circle square to its axis, and a ``thickness`` from a blind bore is measured from the bore's floor
(``measured_features``, bhn-hdcaj.36 batch D). A stated ``deviation_mm`` follows the size as its limit deviations
(``fits.deviations``), as ``1 +0.1/0``.

What the layer doesn't draw yet is refused with ``drawing.unsupported``: a tolerance policy of a dimension's own, a
reference dimension, an operation or characteristic it has no rule for, and a position frame on anything but an axis
with a
cylindrical zone. An ``open`` surface texture draws the general note "Surface texture: not specified" in its place
(M4.15), and a size on a feature that a fit names is followed by its fit (``fits``). ``intent`` refuses the record's
other fields that the sheet wouldn't honour."""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing
from benchhand_contracts.models.record.drawing_schema import (
    DimensionRequest,
    GeometricTolerance,
    TextureRequirement,
)

from benchhand_kernel.drawing import fits as fit_text
from benchhand_kernel.drawing.findings import (
    COUNT_UNEQUAL,
    DEPTH_NOT_PARALLEL,
    LOCATION_UNDEFINED,
    TABLE_INVALID,
    TOLERANCE_INVALID,
    UNSUPPORTED,
    DrawingRefused,
    Finding,
    refused,
)
from benchhand_kernel.drawing.frame import AXES, feature_of
from benchhand_kernel.drawing.resolved import (
    AXIS_MM,
    PARALLEL_SIN,
    AxisFeature,
    Feature,
    PlaneFeature,
    Vector,
    cross,
    dot,
    floor_id,
    sine,
    unit,
)

FORM = {"flatness"}
LOCATION = {"position"}
RUNOUT = {"circular_runout"}
CLOCKING = (
    "clocking_feature"  # a datum role that is the coordinate frame's toward reference only (ruling D3 (b))
)
ORIENTATION = {"perpendicularity"}
COAXIAL = {"coaxiality"}
DRAWN = FORM | LOCATION | RUNOUT | ORIENTATION | COAXIAL
ONE_DATUM = {"circular_runout": "axis", "coaxiality": "axis", "perpendicularity": "plane"}
"""The characteristics drawn to exactly one datum, by the role it must have: a runout and a coaxiality about one datum
axis, and a perpendicularity of an axis to one datum plane (bhn-hdcaj.36 batch C)."""
ON_AXIS = LOCATION | ORIENTATION | COAXIAL
"""The characteristics the sheet draws on an axis with a cylindrical zone only, beneath the feature's diameter."""
PROFILE = "profile_surface"
"""A profile of a surface whose true profile the 3D model defines (lead's ruling D6, bead bhn-hdcaj.36 batch G): its
frames are ``Annotations.profiles``, one on each surface it controls, never ``Annotations.frames`` (``profile``)."""
BETWEEN_PLANES = {"plane_separation", "thickness", "width", "length", "depth", "location"}
DIAMETER = "\u2300"
MINUS = "\u2212"
COUNT_SIGN = "x"  # 2x R3: the number of equal radii a count states


def centre_id(dimension_id: str, label: str) -> str:
    """The id of the coordinate that locates a radius's arc centre from datum ``label``'s plane."""
    return f"{dimension_id}_centre_{label.lower()}"


def profile_frame_id(tolerance_id: str, feature: str, part: int = 0) -> str:
    """The id of the frame a profile tolerance paints on one of the surfaces it controls (ruling D6: a frame on each
    surface), and its owner in the painted list: on the feature's first edge-connected surface ``<tolerance>_on_
    <feature>``, on its later ones ``_2``, ``_3`` after it (``SurfaceFeature.parts``; PR #1776 review r1)."""
    base = f"{tolerance_id}_on_{feature}"
    return base if part == 0 else f"{base}_{part + 1}"


def exact(value: float) -> str:
    """A value the record states, as the record writes it: the shortest decimal that reads back as the same float,
    with no exponent and no trailing zero, so 0.1234 is 0.1234 and 1.0 is 1."""
    text = format(Decimal(repr(abs(value) + 0.0)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return ("-" if value < 0 else "") + text


@dataclass(frozen=True)
class Dimension:
    id: str
    operation: str
    features: tuple[str, ...]
    value: float
    basic: bool
    detail: str | None = (
        None  # the id of the detail view that draws it, for a dimension of presentation detail
    )
    fit: str = ""  # the fit that follows the size, such as H7 or ±0.04 (fits)
    count: int = 1  # how many equal radii a radius with count states
    centre: tuple[str, ...] = ()  # the datums a radius's arc centre is located from
    arc: str = ""  # for a coordinate of a radius's arc centre, the arc it locates
    across: bool = False
    """For a diameter the layout draws across the outline in a section, on its feature's own wall there, not on a
    leader to a rim (``section_layout``); its feature is one of size all the same, whose centre lines every view
    draws."""
    named: tuple[str, ...] = ()
    """The record's features, when its value is measured between others (``measured_features``): a location's one
    plane is measured from its origin plane, and a thickness from a bore from the bore's floor. Empty when
    ``features`` are the record's."""
    tolerance: str = ""
    """The record's stated tolerance, as its limit deviations follow the size: +0.1/0 or ±0.05 (ISO 129-1)."""

    @property
    def text(self) -> str:
        value = {"diameter": DIAMETER, "radius": "R"}.get(self.operation, "") + fit_text.drawn_size(
            self.value
        )
        if self.count > 1:
            value = f"{self.count}{COUNT_SIGN} {value}"
        after = self.fit or self.tolerance
        return f"{value} {after}" if after else value


@dataclass(frozen=True)
class ToleranceFrame:
    id: str
    characteristic: str
    feature: str
    zone_mm: float
    zone: str  # the zone value as drawn, with the diameter sign for a cylindrical zone
    datums: tuple[str, ...]


@dataclass(frozen=True)
class Datum:
    label: str
    feature: str
    role: str = "plane"  # plane: its indicator on the plane's edge; axis: on its feature's diameter (M6.4b)


@dataclass(frozen=True)
class Texture:
    parameter: str
    limit_um: float
    process: str

    @property
    def text(self) -> str:
        return f"{self.parameter} {exact(self.limit_um)}"


def _limit(value: float) -> str:
    return ("+" if value > 0 else MINUS if value < 0 else "") + exact(abs(value))


def edge_size(lower: float, upper: float) -> str:
    """An ISO 13715 edge size from its limits: \u22120.3, +0.3, \u22120.1/\u22120.3, \u00b10.05 or +0.2/\u22120.1."""
    if lower == 0 or upper == 0:
        return _limit(lower or upper)
    if lower == -upper:
        return f"\u00b1{_limit(upper).lstrip('+')}"
    return f"{_limit(upper)}/{_limit(lower)}"


@dataclass(frozen=True)
class Edges:
    external: tuple[float, float]
    internal: tuple[float, float]

    @property
    def text(self) -> str:
        return (
            f"Edges of undefined shape ISO 13715: external {edge_size(*self.external)}, "
            f"internal {edge_size(*self.internal)}."
        )


@dataclass(frozen=True)
class NoteFlag:
    """A note's flag (ruling D4): the note's painted number in a frame by the feature its ``reference`` names, in one
    of the views that see the feature, within ``FLAG_REACH_MM`` of a point of the feature that view sees as it draws
    it. ``seen`` holds each such view with those points: a witness point of the feature's own faces that faces the
    viewer with no material between, never the centre of the box round its faces, which can lie on another feature
    (PR #1615 review r1)."""

    note: int  # the record note's 1-based position
    number: str  # as the notes list paints it
    feature: str
    seen: tuple[tuple[str, tuple[Vector, ...]], ...]

    @property
    def owner(self) -> str:
        return f"note_flag_{self.note}"

    @property
    def label(self) -> str:
        return f"note {self.note}: flag"

    @property
    def views(self) -> tuple[str, ...]:
        return tuple(view for view, _ in self.seen)

    def anchors(self, view: str) -> tuple[Vector, ...]:
        """The points of the feature the view sees, none for a view that doesn't."""
        return next((points for v, points in self.seen if v == view), ())


FLAG_REACH_MM = 16.0
"""The farthest a flag's centre stands from a point of its feature that the view sees, in sheet mm, so it reads as
that feature's."""


@dataclass(frozen=True)
class EdgeFlag:
    """The flag that binds a line of the general note of rounds and edge breaks to one surface it sizes
    (``edgenote.EdgePart``; PR #1776 review r1): the line's painted number in a frame by that surface, as a note's
    flag stands by its feature (``NoteFlag``), so the note states a size for the marked edges only, never for every
    edge the sheet doesn't dimension. ``flag`` is its 1-based place among the line's flags; ``patches`` the witness
    patches of its surface."""

    number: str  # the line's, as the notes list paints it
    flag: int
    feature: str
    patches: tuple[int, ...]
    seen: tuple[tuple[str, tuple[Vector, ...]], ...] = ()

    @property
    def owner(self) -> str:
        return f"edge_flag_{self.number}_{self.flag}"

    @property
    def label(self) -> str:
        return f"feature {self.feature}: its general note's flag {self.number}"

    @property
    def views(self) -> tuple[str, ...]:
        return tuple(view for view, _ in self.seen)

    def anchors(self, view: str) -> tuple[Vector, ...]:
        """The points of the surface the view sees, none for a view that doesn't."""
        return next((points for v, points in self.seen if v == view), ())


def flag_number(index: int) -> str:
    """The number the notes list paints the record's note at 0-based ``index`` at, which its flag repeats: the list's
    note 1 is "Dimensions in mm.", so record note 3 is sheet note 4."""
    return str(index + 2)


@dataclass(frozen=True)
class ProfileFrame:
    """A profile tolerance's frame on one surface it controls (ruling D6): ``frame`` reads the tolerance's zone and
    datums, its id is ``profile_frame_id``, and its own leader ends with a dot on a point of ``frame.feature`` that a
    view sees. ``seen`` holds each view that sees the surface with those points: its witness points that face the
    viewer with no material between (``detail_draw.seen_points``), as a note's flag stands by them."""

    tolerance: str  # the record's tolerance id
    frame: ToleranceFrame
    seen: tuple[tuple[str, tuple[Vector, ...]], ...] = ()
    part: int = 0
    """Which edge-connected surface of ``frame.feature`` the frame's leader stands on (``SurfaceFeature.parts``): a
    feature's surfaces may lie apart, and each gets a frame of its own."""
    patches: tuple[int, ...] = ()
    """The witness patches of that surface, by index into the feature's locator; none stands for all of them."""
    surfaces: int = 1  # how many edge-connected surfaces ``frame.feature`` has

    @property
    def owner(self) -> str:
        return self.frame.id

    @property
    def views(self) -> tuple[str, ...]:
        return tuple(view for view, _ in self.seen)

    def anchors(self, view: str) -> tuple[Vector, ...]:
        """The points of the surface the view sees, none for a view that doesn't."""
        return next((points for v, points in self.seen if v == view), ())


@dataclass(frozen=True)
class Annotations:
    dimensions: tuple[Dimension, ...]
    frames: tuple[ToleranceFrame, ...]
    datums: tuple[Datum, ...]
    texture: Texture | None
    notes: tuple[str, ...]
    edges: Edges | None = None
    texture_open: str | None = None  # the record's reason when its general surface texture is open
    model_defined: tuple[str, ...] = ()
    """The ``size = "general"`` features the 3D model defines (``general.model_defined``), which the sheet's one
    general note covers. Not part of the contract's annotation model: the note is in the painted list, and the
    reconciliation holds a sheet to painting it exactly once when this is not empty."""
    added: tuple[str, ...] = ()
    """The ids of the diameters the sheet adds (``general.with_general_sizes``), not the table's. An axis datum on
    one that no view can draw is ``drawing.unsupported``, not unplaced (``section_layout``). Not part of the
    contract's annotation model."""
    flags: tuple[NoteFlag, ...] = ()
    """The flag of each note whose ``reference`` names a feature (ruling D4), which ``compose`` adds from the part.
    Not part of the contract's annotation model either: the flag is in the painted list."""
    profiles: tuple[ProfileFrame, ...] = ()
    """The frames of each profile tolerance, one on each surface it controls (ruling D6), which ``compose`` adds
    (``profile``). The contract's annotation model lists each among its frames."""
    edge_notes: tuple[Any, ...] = ()
    """The general note's lines for the rounds and chamfers whose ``presentation`` is ``general_note``
    (``edgenote.EdgeNote``), which ``compose`` adds from the part. Not part of the contract's annotation model: the
    note is in the painted list, and the reconciliation holds the sheet to painting each line once."""
    edge_flags: tuple[EdgeFlag, ...] = ()
    """The flag of each line of ``edge_notes`` on each surface it sizes, which ``compose`` adds from the part. Not
    part of the contract's annotation model: the flags are in the painted list."""
    cited: tuple[ToleranceFrame, ...] = ()
    """The sheet's frames and its profile frames (``every_frame``), on the annotations only the section views hold,
    which have none of their own (``section_layout``): a refusal to place a datum there names the frames that refer
    to it. Not part of the contract's annotation model."""

    @property
    def every_frame(self) -> tuple[ToleranceFrame, ...]:
        """The sheet's frames and each profile frame (``profiles``): a refusal of a datum names each frame that
        refers to it, a profile's too."""
        return (*self.frames, *(p.frame for p in self.profiles))

    def contract(self) -> dict:
        """The annotation model as ``drawing/annotations`` ``DrawingAnnotations``."""
        out: dict = {
            "format": "benchhand.annotations/1",
            "dimensions": [
                {
                    "id": d.id,
                    "operation": d.operation,
                    "features": list(d.named or d.features),
                    "value_mm": round(d.value, 6) + 0.0,
                    "basic": d.basic,
                    "text": d.text,
                }
                for d in self.dimensions
            ],
            "frames": [
                {
                    "id": f.id,
                    "characteristic": f.characteristic,
                    "feature": f.feature,
                    "zone_mm": f.zone_mm,
                    "zone": f.zone,
                    "datums": list(f.datums),
                }
                for f in self.every_frame
            ],
            "datums": [{"label": d.label, "feature": d.feature} for d in self.datums],
            "notes": list(self.notes),
        }
        if self.texture is not None:
            t = self.texture
            out["texture"] = {"parameter": t.parameter, "limit_um": t.limit_um, "process": t.process}
        if self.edges is not None:
            e = self.edges
            out["edges"] = {"external": list(e.external), "internal": list(e.internal), "text": e.text}
        return out


def _value(item: object) -> str:
    return str(getattr(item, "value", item))


def _common_normal(first: PlaneFeature, second: PlaneFeature) -> Vector | None:
    """The planes' common unit normal when their unrounded analytic normals are parallel within ``PARALLEL_SIN``, the
    two averaged with the second turned to face the first; None when they aren't parallel."""
    a, b = unit(first.analytic[0]), unit(second.analytic[0])
    if sine(a, b) > PARALLEL_SIN:
        return None
    sign = 1.0 if dot(a, b) >= 0 else -1.0
    return unit((a[0] + sign * b[0], a[1] + sign * b[1], a[2] + sign * b[2]))


def _between_planes(dimension: DimensionRequest, first: Feature, second: Feature) -> float:
    if not (isinstance(first, PlaneFeature) and isinstance(second, PlaneFeature)):
        raise refused(
            UNSUPPORTED, f"dimension {dimension.id}: {_value(dimension.operation)} needs two plane features"
        )
    normal = _common_normal(first, second)
    if normal is None:
        if _value(dimension.operation) == "depth":
            message = (
                f"dimension {dimension.id}: depth: {first.id} and {second.id} aren't parallel, so no one distance "
                "along their normal separates them"
            )
            raise refused(DEPTH_NOT_PARALLEL, message)
        raise refused(UNSUPPORTED, f"dimension {dimension.id}: the planes are not parallel")
    delta = tuple(b - a for a, b in zip(first.analytic[1], second.analytic[1], strict=True))
    return abs(dot(delta, normal))


def _radius(dimension: DimensionRequest, named: list[Feature]) -> float | None:
    """The radius of one round, or with ``count`` the one radius every listed round measures, as the sheet draws it;
    None when the features aren't rounds, or are several without ``count``."""
    rounds = [f for f in named if isinstance(f, AxisFeature)]
    if not rounds or len(rounds) != len(named) or (len(rounds) > 1 and not dimension.count):
        return None
    if len(rounds) > 1:
        _distinct_faces(dimension, rounds)
    drawn = {fit_text.drawn_size(f.radius) for f in rounds}
    if len(drawn) > 1:
        listed = ", ".join(f"{f.id} R{fit_text.drawn_size(f.radius)}" for f in rounds)
        raise refused(
            COUNT_UNEQUAL,
            f"dimension {dimension.id}: count: its features' radii differ ({listed}), so one value can't state them",
        )
    return rounds[0].radius


def _distinct_faces(dimension: DimensionRequest, rounds: list[AxisFeature]) -> None:
    """Refuse a count whose features aren't each a feature of their own on the part's STEP: two ids whose witnesses
    name one set of faces would count one round twice. A round whose faces the resolver didn't identify proves
    nothing."""
    seen: dict[frozenset[int], str] = {}
    for f in rounds:
        faces = frozenset(f.faces)
        if not faces:
            message = f"dimension {dimension.id}: count: {f.id} names no known face of the part's STEP"
            raise refused(UNSUPPORTED, message)
        if faces in seen:
            message = (
                f"dimension {dimension.id}: count: {seen[faces]} and {f.id} name one face of the part's STEP, so "
                "the count would state one round twice"
            )
            raise refused(TABLE_INVALID, message)
        seen[faces] = f.id


def _plane_to_axis(plane: PlaneFeature, axis: AxisFeature) -> float:
    delta = tuple(b - a for a, b in zip(plane.point, axis.point, strict=True))
    return abs(dot(delta, plane.normal))


def _axis_length(dimension: DimensionRequest, axis: AxisFeature) -> float:
    """A length of one axis feature, between its ends: each end must be a whole circle of its cylinder square to
    the axis, a closed cycle of its own trim edges (``AxisFeature.rims``), so no part of the wall lies beyond either,
    and the length is the distance between the two rims."""
    if axis.rims is None:
        message = (
            f"dimension {dimension.id}: length: {axis.id}'s wall doesn't end in a whole circle square to its axis at "
            "each end, so no one length lies between its ends"
        )
        raise refused(UNSUPPORTED, message)
    (a, b) = axis.rims
    return math.dist(a, b)


def _measure(dimension: DimensionRequest, names: tuple[str, ...], features: dict[str, Feature]) -> float:
    """The dimension's value, measured between ``names``, the features ``measured_features`` gives."""
    named = [features[f] for f in names]
    operation = _value(dimension.operation)
    if operation in BETWEEN_PLANES and len(named) == 2:
        return _between_planes(dimension, named[0], named[1])
    if operation == "length" and len(named) == 1 and isinstance(named[0], AxisFeature):
        return _axis_length(dimension, named[0])
    if operation == "diameter" and len(named) == 1 and isinstance(named[0], AxisFeature):
        return 2 * named[0].radius
    radius = _radius(dimension, named) if operation == "radius" else None
    if radius is not None:
        return radius
    if operation == "axis_distance" and len(named) == 2:
        plane, axis = named
        if isinstance(plane, PlaneFeature) and isinstance(axis, AxisFeature):
            return _plane_to_axis(plane, axis)
    raise refused(
        UNSUPPORTED, f"dimension {dimension.id}: the sheet doesn't measure {operation} on these features"
    )


def _centre_plane(
    dimension: DimensionRequest,
    label: str,
    arc: AxisFeature,
    features: dict[str, Feature],
    declared: dict[str, str],
) -> PlaneFeature:
    """The plane of datum ``label``, which must hold one coordinate of the arc's centre: parallel to its axis."""
    if label not in declared:
        raise refused(
            TOLERANCE_INVALID, f"dimension {dimension.id}: centre: datum {label} is not in datum_features"
        )
    plane = features[declared[label]]
    if not isinstance(plane, PlaneFeature) or abs(dot(plane.normal, arc.direction)) > 1e-9:
        message = (
            f"dimension {dimension.id}: centre: datum {label}'s plane isn't parallel to {arc.id}'s axis, so it "
            "gives the centre no coordinate"
        )
        raise refused(UNSUPPORTED, message)
    return plane


def _coordinates(
    dimension: DimensionRequest, features: dict[str, Feature], declared: dict[str, str]
) -> tuple[Dimension, ...]:
    """The two coordinates that locate a radius's arc centre, one from each of its ``centre`` datums' planes; the
    planes must cross, so the two fix the centre, and the centre may lie on neither."""
    labels = tuple(dimension.centre or ())
    if not labels:
        return ()
    arc = features[dimension.features[0]] if len(dimension.features) == 1 else None
    if not isinstance(arc, AxisFeature) or _value(dimension.operation) != "radius":
        raise refused(
            UNSUPPORTED, f"dimension {dimension.id}: centre: the sheet locates one radius's arc only"
        )
    planes = [_centre_plane(dimension, label, arc, features, declared) for label in labels]
    if sum(c * c for c in cross(planes[0].normal, planes[1].normal)) <= 1e-12:
        message = f"dimension {dimension.id}: centre: datums {' and '.join(labels)} are parallel planes, so they don't fix the centre"
        raise refused(UNSUPPORTED, message)
    coordinates = []
    for label, plane in zip(labels, planes, strict=True):
        value = _plane_to_axis(plane, arc)
        if value <= 1e-6:
            message = f"dimension {dimension.id}: centre: the centre lies on datum {label}'s plane"
            raise refused(UNSUPPORTED, message)
        coordinates.append(
            Dimension(
                centre_id(dimension.id, label), "axis_distance", (plane.id, arc.id), value, False, arc=arc.id
            )
        )
    return tuple(coordinates)


def _datum_rule(tolerance: GeometricTolerance, characteristic: str, declared: dict[str, str]) -> str | None:
    """What a frame other than a form tolerance breaks in its datum reference frame, or None."""
    datums = tuple(tolerance.datum_frame or ())
    if not datums and characteristic not in FORM:
        return f"tolerance {tolerance.id}: {characteristic} needs a datum reference frame"
    for label in datums:
        if label not in declared:
            return f"tolerance {tolerance.id}: datum {label} is not in datum_features"
    return None


def _zone_rule(tolerance: GeometricTolerance, characteristic: str, feature: Feature) -> str | None:
    """ISO 1101: flatness is a zone between two parallel planes on a surface, so it has no diameter sign and controls
    no axis; circular runout is a zone between two circles on a surface of revolution, so it has no diameter sign
    and controls no plane; coaxiality is a cylindrical zone about the datum axis, so it has the diameter sign and
    controls an axis."""
    if characteristic in COAXIAL:
        if not tolerance.diameter_zone:
            return f"tolerance {tolerance.id}: {characteristic} has a cylindrical zone, so its zone needs the diameter sign"
        if not isinstance(feature, AxisFeature):
            return f"tolerance {tolerance.id}: {characteristic} controls an axis, and {feature.id} is a plane"
        return None
    if characteristic in RUNOUT:
        if tolerance.diameter_zone:
            return f"tolerance {tolerance.id}: {characteristic} has a zone between two circles, not a cylindrical one"
        if not isinstance(feature, AxisFeature):
            return f"tolerance {tolerance.id}: {characteristic} controls a surface of revolution, and {feature.id} is a plane"
        return None
    if characteristic != "flatness":
        return None
    if tolerance.diameter_zone:
        return f"tolerance {tolerance.id}: flatness has a zone between two parallel planes, not a cylindrical one"
    if not isinstance(feature, PlaneFeature):
        return f"tolerance {tolerance.id}: flatness controls a plane surface, and {feature.id} is an axis"
    return None


def _one_datum_rule(
    tolerance: GeometricTolerance, characteristic: str, declared: dict[str, str], roles: dict[str, str]
) -> str | None:
    """ISO 1101: a runout and a coaxiality are measured about a datum axis, and a perpendicularity of an axis is to a
    datum plane. This slice draws each to exactly one declared datum of that role (``ONE_DATUM``), so two datums, which
    could name two parallel axes, or none, or a datum of the other role, is ``drawing.unsupported``. A label
    ``datum_features`` lacks is left to ``_datum_rule``."""
    role = ONE_DATUM.get(characteristic)
    if role is None:
        return None
    labels = tuple(tolerance.datum_frame or ())
    one = "about one datum axis" if role == "axis" else "to one datum plane"
    if len(labels) != 1:
        return f"tolerance {tolerance.id}: {characteristic} is drawn {one}, and its frame names {len(labels)}"
    label = labels[0]
    if label in declared and roles.get(label) != role:
        if role == "axis":
            return f"tolerance {tolerance.id}: {characteristic} is measured about a datum axis, and datum {label} is no axis datum"
        return f"tolerance {tolerance.id}: {characteristic} is drawn to a datum plane, and datum {label} is no plane datum"
    return None


def _own_datum_overlap(
    tolerance: GeometricTolerance, characteristic: str, declared: dict[str, str], features: dict[str, Feature]
) -> str | None:
    """Why a runout's controlled surface, or a coaxiality's controlled axis, may be its own datum's, or None: the two
    resolve to cylinder faces of the part's STEP, and none of them is shared, whatever ids name them. A feature whose
    faces are unknown proves nothing."""
    label = tolerance.datum_frame[0] if tolerance.datum_frame else None
    datum = features.get(declared.get(label or "", ""))
    controlled = features[tolerance.features[0]]
    if not (isinstance(datum, AxisFeature) and isinstance(controlled, AxisFeature)):
        return None  # the role rule and the zone rule speak for these
    if not datum.faces or not controlled.faces:
        return f"tolerance {tolerance.id}: {controlled.id} or datum {label}'s {datum.id} names no known face of the part's STEP"
    if set(datum.faces) & set(controlled.faces):
        noun = "runout" if characteristic in RUNOUT else characteristic
        return (
            f"tolerance {tolerance.id}: {controlled.id} is a face of the part's STEP that datum {label}'s {datum.id} "
            f"is too, so the {noun} would control its own datum"
        )
    return None


def _off_line(point: Vector, on: Vector, direction: Vector) -> float:
    """How far ``point`` lies from the line through ``on`` along ``direction``: the magnitude of the offset's cross
    product with the unit direction. Subtracting the squared projection from the squared offset would lose a small
    transverse offset at an ordinary part length."""
    delta = (point[0] - on[0], point[1] - on[1], point[2] - on[2])
    across = cross(delta, unit(direction))
    return math.sqrt(dot(across, across))


def _nominal_rule(
    tolerance: GeometricTolerance, characteristic: str, declared: dict[str, str], features: dict[str, Feature]
) -> str | None:
    """ISO 1101: an orientation or location frame controls the feature about its theoretically exact geometry from
    the datum. A perpendicularity's axis must be square to its datum plane, its direction along the plane's normal,
    and a coaxiality's axis must be the datum's axis line, its direction parallel and both its ends on that line. Each
    holds within ``AXIS_MM``, the sine between directions as the turning-axis proof reads it. Anything else would need an angle or a basic location the record doesn't
    state, so it is ``drawing.tolerance_invalid``."""
    if characteristic not in ORIENTATION | COAXIAL or not tolerance.datum_frame:
        return None
    label = tolerance.datum_frame[0]
    controlled, datum = features[tolerance.features[0]], features.get(declared.get(label, ""))
    if not isinstance(controlled, AxisFeature):
        return None  # the zone rule and the axis-only rule speak for it
    if characteristic in ORIENTATION and isinstance(datum, PlaneFeature):
        if sine(controlled.direction, datum.normal) > AXIS_MM:
            return f"tolerance {tolerance.id}: {controlled.id}'s axis isn't square to datum {label}'s plane {datum.id}"
    if characteristic in COAXIAL and isinstance(datum, AxisFeature):
        on_line = sine(controlled.direction, datum.direction) <= AXIS_MM and all(
            _off_line(end, datum.point, datum.direction) <= AXIS_MM for end in controlled.ends
        )
        if not on_line:
            return f"tolerance {tolerance.id}: {controlled.id}'s axis isn't datum {label}'s axis line, {datum.id}'s"
    return None


def _datum_refusal(
    tolerance: GeometricTolerance, characteristic: str, declared: dict[str, str], roles: dict[str, str]
) -> None:
    """Refuse a frame whose characteristic the sheet doesn't draw, or whose datum reference frame breaks a rule."""
    if characteristic in FORM and tolerance.datum_frame:
        message = f"tolerance {tolerance.id}: {characteristic} is a form tolerance and takes no datum"
        raise refused(TOLERANCE_INVALID, message)
    if characteristic not in DRAWN:
        raise refused(UNSUPPORTED, f"tolerance {tolerance.id}: the sheet draws no {characteristic} frame yet")
    unsupported = _one_datum_rule(tolerance, characteristic, declared, roles)
    if unsupported is not None:
        raise refused(UNSUPPORTED, unsupported)
    invalid = _datum_rule(tolerance, characteristic, declared)
    if invalid is not None:
        raise refused(TOLERANCE_INVALID, invalid)


def _controlled(
    tolerance: GeometricTolerance, characteristic: str, declared: dict[str, str], features: dict[str, Feature]
) -> Feature:
    """The one feature the frame controls; refused when the sheet can't draw the frame on it."""
    if len(tolerance.features) != 1:
        raise refused(UNSUPPORTED, f"tolerance {tolerance.id}: the sheet draws a frame on one feature")
    feature = features[tolerance.features[0]]
    invalid = _zone_rule(tolerance, characteristic, feature)
    if invalid is not None:
        raise refused(TOLERANCE_INVALID, invalid)
    unsupported = (
        _own_datum_overlap(tolerance, characteristic, declared, features)
        if characteristic in RUNOUT | COAXIAL
        else None
    )
    if unsupported is not None:
        raise refused(UNSUPPORTED, unsupported)
    if characteristic in ON_AXIS and not (isinstance(feature, AxisFeature) and tolerance.diameter_zone):
        raise refused(
            UNSUPPORTED,
            f"tolerance {tolerance.id}: the sheet draws a {characteristic} frame on an axis with a cylindrical zone only",
        )
    invalid = _nominal_rule(tolerance, characteristic, declared, features)
    if invalid is not None:
        raise refused(TOLERANCE_INVALID, invalid)
    return feature


def requested_frame(tolerance: GeometricTolerance) -> ToleranceFrame:
    """The frame the record asks for, read from the record alone: its characteristic, its feature, its zone as drawn
    and its datum letters. ``_frame`` draws it once its rules hold; the reconciliation holds the painted frame to it."""
    zone = (DIAMETER if tolerance.diameter_zone else "") + exact(tolerance.zone_mm)
    return ToleranceFrame(
        tolerance.id,
        _value(tolerance.characteristic),
        tolerance.features[0],
        tolerance.zone_mm,
        zone,
        tuple(tolerance.datum_frame or ()),
    )


def _frame(
    tolerance: GeometricTolerance,
    declared: dict[str, str],
    features: dict[str, Feature],
    roles: dict[str, str],
) -> ToleranceFrame:
    characteristic = _value(tolerance.characteristic)
    _datum_refusal(tolerance, characteristic, declared, roles)
    _controlled(tolerance, characteristic, declared, features)
    return requested_frame(tolerance)


def _is_basic(
    dimension: DimensionRequest, frames: tuple[ToleranceFrame, ...], declared: dict[str, str]
) -> bool:
    """A dimension from a datum feature of a position frame to the feature that frame controls."""
    for frame in frames:
        if frame.characteristic not in LOCATION or frame.feature not in dimension.features:
            continue
        datum_features = {declared[label] for label in frame.datums}
        if any(f in datum_features for f in dimension.features if f != frame.feature):
            return True
    return False


def _origin_plane(dimension: Any, drawing: ProjectPartDrawing, features: dict[str, Feature]) -> str:
    """The plane a location of one plane feature is measured from, with no ``datum_frame`` (the lead's ruling D9,
    bhn-hdcaj.36): the coordinate frame's origin plane parallel to it. That is a plane of the origin's
    ``intersection`` that an axis of the frame is ``normal_to``: the origin lies on it, and the frame's axis is square
    to it, so it is the frame's own coordinate plane there. It must be parallel to the located plane by their
    unrounded analytic normals (``_common_normal``), and not the located plane itself."""
    (name,) = dimension.features
    located = features[name]
    if not isinstance(located, PlaneFeature):
        raise refused(
            UNSUPPORTED, f"dimension {dimension.id}: location: {name} is an axis; the sheet locates a plane"
        )
    spec = drawing.coordinate_frame
    origin = getattr(getattr(spec, "origin", None), "intersection", None) or ()
    normal_to = {
        feature_of(axis.normal_to, drawing)
        for axis in (getattr(spec, a, None) for a in AXES)
        if axis is not None and isinstance(axis.normal_to, str)
    }
    for candidate in (feature_of(each, drawing) for each in origin):
        plane = features.get(candidate)
        if candidate not in normal_to or not isinstance(plane, PlaneFeature):
            continue
        if _common_normal(plane, located) is None:
            continue
        if candidate == name:
            message = f"dimension {dimension.id}: location: {name} is the origin plane, so it has no location from it"
            raise refused(UNSUPPORTED, message)
        return candidate
    message = (
        f"dimension {dimension.id}: location: no plane of the coordinate frame's origin that an axis of the frame is "
        f"normal to lies parallel to {name}, so no origin plane gives its location"
    )
    raise refused(UNSUPPORTED, message)


def _floor_of(dimension: Any, name: str, features: dict[str, Feature]) -> str:
    """The floor of bore ``name`` that a thickness is measured from: the one blind-bore closure ``resolve`` proves
    (``floor_id``)."""
    if floor_id(name) not in features:
        message = (
            f"dimension {dimension.id}: thickness: {name} is no blind bore closed by a floor of its own, so it gives "
            "no plane to measure from"
        )
        raise refused(UNSUPPORTED, message)
    return floor_id(name)


def _from_floor(dimension: Any, names: tuple[str, ...], features: dict[str, Feature]) -> tuple[str, ...]:
    """A thickness from a blind bore's floor (``_floor_of``) and a plane opposite it on its material side: the plane
    faces away from the floor, which faces into the bore, and lies beyond it, away from the bore's mouth, so the
    material between them is the floor's own. Exactly one of ``names`` must be the bore."""
    bores = [name for name in names if isinstance(features[name], AxisFeature)]
    if len(bores) != 1:
        message = f"dimension {dimension.id}: thickness: the sheet measures from one blind bore's floor, not {len(bores)}"
        raise refused(UNSUPPORTED, message)
    floor = features[_floor_of(dimension, bores[0], features)]
    (other,) = (name for name in names if name != bores[0])
    opposite = features[other]
    assert isinstance(floor, PlaneFeature) and isinstance(opposite, PlaneFeature)
    beyond = dot(tuple(b - a for a, b in zip(floor.point, opposite.point, strict=True)), floor.normal)
    if dot(opposite.normal, floor.normal) >= 0 or beyond >= 0:
        message = (
            f"dimension {dimension.id}: thickness: {other} isn't a face opposite {bores[0]}'s floor on the material "
            "side of it, so no thickness of the floor lies between them"
        )
        raise refused(UNSUPPORTED, message)
    return tuple(floor.id if name == bores[0] else name for name in names)


def measured_features(
    dimension: Any, drawing: ProjectPartDrawing, features: dict[str, Feature]
) -> tuple[str, ...]:
    """The features a dimension's value is measured between, which its painted lines reach: its own, except that a
    ``location`` of one plane with no ``datum_frame`` is measured from its origin plane (``_origin_plane``), and a
    ``thickness`` that names a blind bore is measured from the bore's floor (``_floor_of``). ``drawing.unsupported``
    when that plane can't be proven."""
    names = tuple(dimension.features)
    operation = _value(dimension.operation)
    if operation == "location" and len(names) != 1:
        message = f"dimension {dimension.id}: location: the sheet locates one plane from its origin plane, not {len(names)}"
        raise refused(UNSUPPORTED, message)
    if operation == "location" and not dimension.datum_frame:
        return (_origin_plane(dimension, drawing, features), names[0])
    if (
        operation == "thickness"
        and len(names) == 2
        and any(isinstance(features[n], AxisFeature) for n in names)
    ):
        return _from_floor(dimension, names, features)
    return names


def stated_tolerance(dimension: DimensionRequest) -> str:
    """The dimension's stated tolerance as its limit deviations follow the size (``fits.deviations``), or "" when it
    states none. A tolerance policy of its own is ``drawing.unsupported``, and limits whose lower deviation isn't below
    the upper are ``drawing.tolerance_invalid``: they state no zone."""
    held = getattr(dimension.tolerance, "root", dimension.tolerance)
    if held is None:
        return ""
    limits = getattr(held, "deviation_mm", None)
    if limits is None:
        message = f"dimension {dimension.id}: the sheet draws a tolerance stated as deviation_mm, not a policy of its own"
        raise refused(UNSUPPORTED, message)
    lower, upper = (float(getattr(limit, "root", limit)) + 0.0 for limit in limits)
    if lower >= upper:
        message = (
            f"dimension {dimension.id}: tolerance: the lower deviation {exact(lower)} is not below the upper "
            f"{exact(upper)}, so it states no zone"
        )
        raise refused(TOLERANCE_INVALID, message)
    return fit_text.deviations(lower, upper)


def _dimension(
    dimension: DimensionRequest,
    drawing: ProjectPartDrawing,
    features: dict[str, Feature],
    frames: tuple[ToleranceFrame, ...],
    details: dict[str, str],
) -> Dimension:
    declared = {label: datum.feature for label, datum in (drawing.datum_features or {}).items()}
    basic = _is_basic(dimension, frames, declared)
    if basic and dimension.tolerance is not None:
        raise refused(TOLERANCE_INVALID, f"dimension {dimension.id}: a basic dimension carries no tolerance")
    if dimension.reference or dimension.at or dimension.datum_frame:
        raise refused(
            UNSUPPORTED,
            f"dimension {dimension.id}: the sheet draws no reference, at or datum_frame yet",
        )
    tolerance = stated_tolerance(dimension)
    names = measured_features(dimension, drawing, features)
    value = _measure(dimension, names, features)
    view = details.get(dimension.features[0]) if _value(dimension.presentation) == "detail" else None
    if _value(dimension.presentation) == "detail" and view is None:
        raise refused(
            UNSUPPORTED, f"dimension {dimension.id}: presentation detail: no detail view of its feature"
        )
    return Dimension(
        dimension.id,
        _value(dimension.operation),
        names,
        value,
        basic,
        view,
        count=len(dimension.features) if dimension.count else 1,
        centre=tuple(dimension.centre or ()),
        named=tuple(dimension.features) if names != tuple(dimension.features) else (),
        tolerance=tolerance,
    )


def _fit_elsewhere(measured: Dimension, fits: dict[str, list[fit_text.Fit]]) -> str | None:
    """The bore or shaft a fit names whose fit follows its diameter, not ``measured``: the one of a length between
    its ends, or the bore a thickness is measured from the floor of (``fits.sized_by``); None otherwise."""
    if measured.operation == "length" and len(measured.features) == 1:
        return measured.features[0] if fits.get(measured.features[0]) else None
    if measured.operation == "thickness":
        return next((n for n in measured.named if n not in measured.features and fits.get(n)), None)
    return None


def _fitted(
    measured: Dimension,
    dimension: DimensionRequest,
    fits: dict[str, list[fit_text.Fit]],
    intents: Mapping[str, Any],
) -> Dimension:
    """``measured`` followed by the fit of a feature it sizes, if any (``fits``). It sizes the features it is
    measured between, so a thickness from a bore's floor takes no fit of the bore, whose fit is its diameter's, but
    takes one of its other plane (PR #1537 delta review, P0); a length of a bore or shaft takes none. A size that
    states a tolerance and takes a fit too would paint two limits for one size: ``drawing.table_invalid``."""
    bore = _fit_elsewhere(measured, fits)
    if bore is not None and (bore not in intents or intents[bore].size is None):
        message = (
            f"dimension {dimension.id}: {measured.operation}: a fit names {bore}, whose fit follows its diameter, "
            "not this size, and the table states no size for it, so no diameter carries the fit; give it a size "
            "intent or a diameter"
        )
        raise refused(UNSUPPORTED, message)
    if measured.operation == "length" and len(measured.features) == 1:
        return measured
    fit = fit_text.dimension_fit(measured, measured.operation, measured.value, fits)
    if fit and measured.tolerance:
        message = (
            f"dimension {dimension.id}: it states the tolerance {measured.tolerance}, and a fit on its features "
            f"states {fit}, so the sheet would paint two limits for one size"
        )
        raise refused(TABLE_INVALID, message)
    return replace(measured, fit=fit) if fit else measured


def _free_part(normal: Vector, feature: Feature) -> Vector:
    """The part of a datum plane's normal along which the feature's location can vary: square to an axis, or along
    a plane's normal."""
    if isinstance(feature, AxisFeature):
        d, along = feature.direction, dot(normal, feature.direction)
        return (normal[0] - along * d[0], normal[1] - along * d[1], normal[2] - along * d[2])
    m, across = feature.normal, dot(normal, feature.normal)
    return (across * m[0], across * m[1], across * m[2])


def _datum_normals(
    frame: ToleranceFrame,
    dimensions: Iterable[Dimension],
    features: dict[str, Feature],
    declared: dict[str, str],
) -> list[Vector]:
    """The normal of each datum plane of the frame that a basic dimension locates the frame's feature from."""
    datum_features = {declared[label] for label in frame.datums}
    normals = []
    for dimension in dimensions:
        if not dimension.basic or frame.feature not in dimension.features:
            continue
        for name in dimension.features:
            datum = features[name]
            if name in datum_features and isinstance(datum, PlaneFeature):
                normals.append(datum.normal)
    return normals


def _location_findings(
    frame: ToleranceFrame,
    dimensions: tuple[Dimension, ...],
    features: dict[str, Feature],
    declared: dict[str, str],
) -> list[Finding]:
    """ISO 1101: a position tolerance zone sits at the feature's theoretically exact location, so basic dimensions
    from the frame's datums must fix every direction the feature can move in."""
    feature = features[frame.feature]
    located = [_free_part(n, feature) for n in _datum_normals(frame, dimensions, features, declared)]
    if isinstance(feature, AxisFeature):
        defined = any(sum(c * c for c in cross(a, b)) > 1e-12 for a in located for b in located)
    else:
        defined = any(sum(c * c for c in v) > 1e-12 for v in located)
    if defined:
        return []
    message = (
        f"tolerance {frame.id}: basic dimensions from its datums do not fully define {frame.feature}'s "
        "theoretically exact location"
    )
    return [Finding(LOCATION_UNDEFINED, message)]


def _texture(drawing: ProjectPartDrawing) -> Texture | None:
    surface = drawing.surface_texture
    if isinstance(surface, TextureRequirement):
        return Texture(_value(surface.parameter), surface.limit_um, _value(surface.process))
    return None


def _texture_open(drawing: ProjectPartDrawing) -> str | None:
    """The record's reason when its general surface texture is ``open``: no value has a basis yet."""
    surface = drawing.surface_texture
    if surface is None or isinstance(surface, TextureRequirement):
        return None
    return str(getattr(getattr(surface, "root", surface), "open", None) or "") or None


def _edges(drawing: ProjectPartDrawing) -> Edges | None:
    """The general indication of the edges, with both sides' limits as the record states them (``project/drawing``
    requires both); a pair of limits whose lower exceeds its upper is invalid."""
    if drawing.edges is None:
        return None
    pairs = {}
    for side in ("external", "internal"):
        lower, upper = (float(getattr(limit, "root", limit)) for limit in getattr(drawing.edges, side))
        if lower > upper:
            raise refused(
                TOLERANCE_INVALID,
                f"edges {side}: the lower limit {exact(lower)} is above the upper {exact(upper)}",
            )
        pairs[side] = (lower + 0.0, upper + 0.0)
    return Edges(pairs["external"], pairs["internal"])


def requested_datums(drawing: ProjectPartDrawing) -> tuple[Datum, ...]:
    """Each datum the record declares an indicator for, read from the record alone, by label: the indicators the
    reconciliation holds the painted list to. A clocking datum has none (ruling D3 (b))."""
    declared = sorted((drawing.datum_features or {}).items())
    roles = ((label, datum.feature, _value(datum.role)) for label, datum in declared)
    return tuple(Datum(label, feature, role) for label, feature, role in roles if role != CLOCKING)


def _datums(drawing: ProjectPartDrawing, features: dict[str, Feature]) -> tuple[Datum, ...]:
    """Each declared datum with its role, which its feature must be: a plane datum names a plane feature and an
    axis datum an axis feature (ISO 5459), or the sheet draws no such datum, ``drawing.unsupported``."""
    datums = []
    for label, datum in sorted((drawing.datum_features or {}).items()):
        role = _value(datum.role)
        if role == CLOCKING:
            continue  # the frame's toward reference only, with no indicator (ruling D3 (b); intent refuses citing it)
        feature = features[datum.feature]
        kind, wanted = (AxisFeature, "an axis") if role == "axis" else (PlaneFeature, "a plane")
        if not isinstance(feature, kind):
            named = "an axis" if isinstance(feature, AxisFeature) else "a plane"
            message = f"datum {label}: role {role}: {datum.feature} is {named}, not {wanted} feature"
            raise refused(UNSUPPORTED, message)
        datums.append(Datum(label, datum.feature, role))
    return tuple(datums)


def undrawn_datum_frames(labels: Collection[str], frames: Iterable[ToleranceFrame]) -> list[Finding]:
    """One ``drawing.unsupported`` finding for each of ``frames`` that refers to a datum of ``labels``, which the sheet
    can't draw: a frame is drawn with its datums' indicators, or not at all, so it is named beside its datum."""
    findings = []
    for frame in frames:
        label = next((each for each in frame.datums if each in labels), None)
        if label is not None:
            message = f"tolerance {frame.id}: datum {label} isn't drawn, so neither is its frame"
            findings.append(Finding(UNSUPPORTED, message))
    return findings


def _axis_datums_sized(
    datums: tuple[Datum, ...], dimensions: tuple[Dimension, ...], frames: tuple[ToleranceFrame, ...]
) -> None:
    """An axis datum's indicator stands on its feature's diameter (ISO 5459), so the feature needs a diameter the
    ordinary views draw on a leader, and one feature takes one axis datum; ``drawing.unsupported`` otherwise, for
    each such datum and each frame that refers to it (``undrawn_datum_frames``)."""
    sized = {d.features[0] for d in dimensions if d.operation == "diameter" and d.detail is None}
    seen: dict[str, str] = {}
    undrawn: dict[str, str] = {}
    for datum in datums:
        if datum.role != "axis":
            continue
        if datum.feature not in sized:
            undrawn[datum.label] = f"{datum.feature} has no diameter for its indicator to stand on"
        elif datum.feature in seen:
            undrawn[datum.label] = f"{datum.feature} is already datum {seen[datum.feature]}"
        else:
            seen[datum.feature] = datum.label
    if undrawn:
        findings = [
            Finding(UNSUPPORTED, f"datum {label}: role axis: {why}") for label, why in undrawn.items()
        ]
        raise DrawingRefused([*findings, *undrawn_datum_frames(undrawn, frames)])


def annotations_from_record(
    drawing: ProjectPartDrawing, features: dict[str, Feature], fits: Iterable[fit_text.Fit] = ()
) -> Annotations:
    """The annotation model, each size on a feature that one of ``fits`` names followed by its fit.
    ``DrawingRefused`` names the first rule a datum, a frame or a dimension breaks, or every position frame whose
    feature's exact location the basic dimensions leave undefined."""
    declared = {label: datum.feature for label, datum in (drawing.datum_features or {}).items()}
    datums = _datums(drawing, features)
    roles = {datum.label: datum.role for datum in datums}
    frames = tuple(
        _frame(t, declared, features, roles)
        for t in drawing.geometric_tolerances or ()
        if _value(t.characteristic) != PROFILE  # ``profile.profile_frames`` draws these
    )
    details = {v.feature: v.id for v in drawing.views or () if _value(v.kind) == "detail" and v.feature}
    fitted = fit_text.by_feature(fits)
    dimensions = tuple(
        each
        for d in drawing.dimensions or ()
        for each in (
            _fitted(_dimension(d, drawing, features, frames, details), d, fitted, drawing.features or {}),
            *_coordinates(d, features, declared),
        )
    )
    _axis_datums_sized(datums, dimensions, frames)
    findings = [
        f
        for frame in frames
        if frame.characteristic in LOCATION
        for f in _location_findings(frame, dimensions, features, declared)
    ]
    if findings:
        raise DrawingRefused(findings)
    return Annotations(
        dimensions,
        frames,
        datums,
        _texture(drawing),
        tuple(note.text for note in drawing.notes or ()),
        _edges(drawing),
        _texture_open(drawing),
    )


def centred(annotations: Annotations) -> set[str]:
    """The axis features whose centre lines every view draws: a feature of size, an axis with a diameter or a
    frame, and an arc whose centre a radius locates by coordinates. A round whose centre no dimension locates, such
    as a fillet's, has none."""
    names = {d.features[0] for d in annotations.dimensions if d.operation == "diameter" or d.centre}
    return names | {f.feature for f in annotations.frames}


def named_features(drawing: ProjectPartDrawing, undimensioned: Collection[str] = ()) -> set[str]:
    """Every feature id the table names: its datums, its dimensions' and tolerances' features, its views' normal_to
    and through, a detail's feature, and each feature it states an intent for, but for the ``undimensioned`` ones
    (the model defines them), whose intent alone names them."""
    names = {d.feature for d in (drawing.datum_features or {}).values() if _value(d.role) != CLOCKING}
    names |= set(drawing.features or {}) - set(undimensioned)
    names |= {f for d in drawing.dimensions or () for f in d.features}
    names |= {f for t in drawing.geometric_tolerances or () for f in t.features}
    names |= {v.normal_to for v in drawing.views or () if isinstance(v.normal_to, str)}
    names |= {v.feature for v in drawing.views or () if v.feature}
    datums = drawing.datum_features or {}
    for view in drawing.views or ():
        names |= {datums[r].feature if r in datums else r for r in through(view)}
    return names


def through(view: Any) -> list[str]:
    """The references a view's ``through`` names, as a list."""
    held = getattr(view.through, "root", view.through)
    if held is None:
        return []
    return [held] if isinstance(held, str) else list(held)
