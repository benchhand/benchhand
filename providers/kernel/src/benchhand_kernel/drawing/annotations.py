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
  so it has no cylindrical zone and never controls an axis. These give ``drawing.tolerance_invalid``;
- a dimension that locates a position-toleranced feature from a datum of its frame is basic, drawn boxed, and so
  carries no tolerance of its own;
- a position frame needs its feature's exact location fully defined by those basic dimensions, or it is refused with
  ``frame.location_undefined``.

The edges' general indication (ISO 13715) is painted from the record's limits, in the prototype's ISO wording
(``reference/skills/cad-drawings/tests/test_part_drawings.py``, ``EdgeAndTextureIndications``). Every value the record
states, an edge limit, a tolerance zone, a texture limit or a tolerance policy's limits, is painted as the record
writes it (``exact``), never rounded.

What the layer doesn't draw yet is refused with ``drawing.unsupported``: a stated dimension tolerance, a reference
dimension, an operation or characteristic it has no rule for, and a position frame on anything but an axis with a
cylindrical zone. An ``open`` surface texture draws the general note "Surface texture: not specified" in its place
(M4.15), and a size on a feature that a fit names is followed by its fit (``fits``). ``intent`` refuses the record's
other fields that the sheet wouldn't honour."""

from __future__ import annotations

from collections.abc import Iterable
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
    LOCATION_UNDEFINED,
    TOLERANCE_INVALID,
    UNSUPPORTED,
    DrawingRefused,
    Finding,
    refused,
)
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature, Vector, cross, dot

FORM = {"flatness"}
LOCATION = {"position"}
DRAWN = FORM | LOCATION
BETWEEN_PLANES = {"plane_separation", "thickness", "width", "length"}
DIAMETER = "\u2300"
MINUS = "\u2212"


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

    @property
    def text(self) -> str:
        number = f"{self.value:.3f}".rstrip("0").rstrip(".")
        value = {"diameter": DIAMETER, "radius": "R"}.get(self.operation, "") + number
        return f"{value} {self.fit}" if self.fit else value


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
class Annotations:
    dimensions: tuple[Dimension, ...]
    frames: tuple[ToleranceFrame, ...]
    datums: tuple[Datum, ...]
    texture: Texture | None
    notes: tuple[str, ...]
    edges: Edges | None = None
    texture_open: str | None = None  # the record's reason when its general surface texture is open

    def contract(self) -> dict:
        """The annotation model as ``drawing/annotations`` ``DrawingAnnotations``."""
        out: dict = {
            "format": "benchhand.annotations/1",
            "dimensions": [
                {
                    "id": d.id,
                    "operation": d.operation,
                    "features": list(d.features),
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
                for f in self.frames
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


def _between_planes(dimension: DimensionRequest, first: Feature, second: Feature) -> float:
    if not (isinstance(first, PlaneFeature) and isinstance(second, PlaneFeature)):
        raise refused(
            UNSUPPORTED, f"dimension {dimension.id}: {_value(dimension.operation)} needs two plane features"
        )
    if abs(abs(dot(first.normal, second.normal)) - 1) > 1e-9:
        raise refused(UNSUPPORTED, f"dimension {dimension.id}: the planes are not parallel")
    delta = tuple(b - a for a, b in zip(first.point, second.point, strict=True))
    return abs(dot(delta, first.normal))


def _measure(dimension: DimensionRequest, features: dict[str, Feature]) -> float:
    named = [features[f] for f in dimension.features]
    operation = _value(dimension.operation)
    if operation in BETWEEN_PLANES and len(named) == 2:
        return _between_planes(dimension, named[0], named[1])
    if operation == "diameter" and len(named) == 1 and isinstance(named[0], AxisFeature):
        return 2 * named[0].radius
    if operation == "radius" and len(named) == 1 and isinstance(named[0], AxisFeature):
        return named[0].radius
    if operation == "axis_distance" and len(named) == 2:
        plane, axis = named
        if isinstance(plane, PlaneFeature) and isinstance(axis, AxisFeature):
            delta = tuple(b - a for a, b in zip(plane.point, axis.point, strict=True))
            return abs(dot(delta, plane.normal))
    raise refused(
        UNSUPPORTED, f"dimension {dimension.id}: the sheet doesn't measure {operation} on these features"
    )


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
    no axis."""
    if characteristic != "flatness":
        return None
    if tolerance.diameter_zone:
        return f"tolerance {tolerance.id}: flatness has a zone between two parallel planes, not a cylindrical one"
    if not isinstance(feature, PlaneFeature):
        return f"tolerance {tolerance.id}: flatness controls a plane surface, and {feature.id} is an axis"
    return None


def _frame(
    tolerance: GeometricTolerance, declared: dict[str, str], features: dict[str, Feature]
) -> ToleranceFrame:
    characteristic = _value(tolerance.characteristic)
    if characteristic in FORM and tolerance.datum_frame:
        message = f"tolerance {tolerance.id}: {characteristic} is a form tolerance and takes no datum"
        raise refused(TOLERANCE_INVALID, message)
    if characteristic not in DRAWN:
        raise refused(UNSUPPORTED, f"tolerance {tolerance.id}: the sheet draws no {characteristic} frame yet")
    invalid = _datum_rule(tolerance, characteristic, declared)
    if invalid is not None:
        raise refused(TOLERANCE_INVALID, invalid)
    if len(tolerance.features) != 1:
        raise refused(UNSUPPORTED, f"tolerance {tolerance.id}: the sheet draws a frame on one feature")
    feature = features[tolerance.features[0]]
    invalid = _zone_rule(tolerance, characteristic, feature)
    if invalid is not None:
        raise refused(TOLERANCE_INVALID, invalid)
    if characteristic in LOCATION and not (isinstance(feature, AxisFeature) and tolerance.diameter_zone):
        raise refused(
            UNSUPPORTED,
            f"tolerance {tolerance.id}: the sheet draws a position frame on an axis with a cylindrical zone only",
        )
    zone = (DIAMETER if tolerance.diameter_zone else "") + exact(tolerance.zone_mm)
    return ToleranceFrame(
        tolerance.id,
        characteristic,
        tolerance.features[0],
        tolerance.zone_mm,
        zone,
        tuple(tolerance.datum_frame or ()),
    )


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


def _dimension(
    dimension: DimensionRequest,
    features: dict[str, Feature],
    frames: tuple[ToleranceFrame, ...],
    declared: dict[str, str],
    details: dict[str, str],
) -> Dimension:
    basic = _is_basic(dimension, frames, declared)
    if basic and dimension.tolerance is not None:
        raise refused(TOLERANCE_INVALID, f"dimension {dimension.id}: a basic dimension carries no tolerance")
    if dimension.tolerance is not None or dimension.reference or dimension.at or dimension.datum_frame:
        raise refused(
            UNSUPPORTED,
            f"dimension {dimension.id}: the sheet draws no tolerance, reference, at or datum_frame yet",
        )
    value = _measure(dimension, features)
    view = details.get(dimension.features[0]) if _value(dimension.presentation) == "detail" else None
    if _value(dimension.presentation) == "detail" and view is None:
        raise refused(
            UNSUPPORTED, f"dimension {dimension.id}: presentation detail: no detail view of its feature"
        )
    return Dimension(dimension.id, _value(dimension.operation), tuple(dimension.features), value, basic, view)


def _fitted(
    measured: Dimension, dimension: DimensionRequest, fits: dict[str, list[fit_text.Fit]]
) -> Dimension:
    """``measured`` followed by the fit of a feature it sizes, if any (``fits``)."""
    fit = fit_text.dimension_fit(dimension, measured.operation, measured.value, fits)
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


def annotations_from_record(
    drawing: ProjectPartDrawing, features: dict[str, Feature], fits: Iterable[fit_text.Fit] = ()
) -> Annotations:
    """The annotation model, each size on a feature that one of ``fits`` names followed by its fit.
    ``DrawingRefused`` names the first rule a frame or dimension breaks, or every position frame whose feature's
    exact location the basic dimensions leave undefined."""
    declared = {label: datum.feature for label, datum in (drawing.datum_features or {}).items()}
    frames = tuple(_frame(t, declared, features) for t in drawing.geometric_tolerances or ())
    details = {v.feature: v.id for v in drawing.views or () if _value(v.kind) == "detail" and v.feature}
    fitted = fit_text.by_feature(fits)
    dimensions = tuple(
        _fitted(_dimension(d, features, frames, declared, details), d, fitted)
        for d in drawing.dimensions or ()
    )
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
        tuple(Datum(label, feature) for label, feature in sorted(declared.items())),
        _texture(drawing),
        tuple(note.text for note in drawing.notes or ()),
        _edges(drawing),
        _texture_open(drawing),
    )


def named_features(drawing: ProjectPartDrawing) -> set[str]:
    """Every feature id the table names: its datums, its dimensions' and tolerances' features, its views' normal_to
    and through, a detail's feature, and each feature it states an intent for."""
    names = {d.feature for d in (drawing.datum_features or {}).values()}
    names |= set(drawing.features or {})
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
