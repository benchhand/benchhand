# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The annotation model, from the part's ``[drawing]`` table and the resolved features (design-v8.7 §10 Part sheets;
ported from ``research/drawing-layer/drawing_layer/annotations.py``). Every value is measured on the STEP; the table
states what to dimension, never a value.

The rules refuse a drawing that would be invalid GD&T (ISO 1101, ISO 5459), before any layout:

- a form tolerance (flatness, cylindricity) names no datum, and any other characteristic needs one. The form-datum
  refusal is an idea borrowed from build123d-techdraw (Apache-2.0, https://github.com/szubster/build123d-techdraw,
  ``gdt.py``), reimplemented; a datum label in a frame is declared in ``datum_features``. These give
  ``drawing.tolerance_invalid``;
- a dimension that locates a position-toleranced feature from a datum of its frame is basic, drawn boxed, and so
  carries no tolerance of its own;
- a position frame needs its feature's exact location fully defined by those basic dimensions, or it is refused with
  ``frame.location_undefined``.

What the layer doesn't draw yet is refused with ``drawing.unsupported``: a stated dimension tolerance, a reference
dimension, an operation or characteristic it has no rule for, and an ``open`` surface texture (M4.15)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing
from benchhand_contracts.models.record.drawing_schema import (
    DimensionRequest,
    GeometricTolerance,
    TextureRequirement,
)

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


@dataclass(frozen=True)
class Dimension:
    id: str
    operation: str
    features: tuple[str, ...]
    value: float
    basic: bool

    @property
    def text(self) -> str:
        number = f"{self.value:.3f}".rstrip("0").rstrip(".")
        return f"{DIAMETER}{number}" if self.operation == "diameter" else number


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
        return f"{self.parameter} {self.limit_um:g}"


@dataclass(frozen=True)
class Annotations:
    dimensions: tuple[Dimension, ...]
    frames: tuple[ToleranceFrame, ...]
    datums: tuple[Datum, ...]
    texture: Texture | None
    notes: tuple[str, ...]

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
    if operation == "axis_distance" and len(named) == 2:
        plane, axis = named
        if isinstance(plane, PlaneFeature) and isinstance(axis, AxisFeature):
            delta = tuple(b - a for a, b in zip(plane.point, axis.point, strict=True))
            return abs(dot(delta, plane.normal))
    raise refused(
        UNSUPPORTED, f"dimension {dimension.id}: the sheet doesn't measure {operation} on these features"
    )


def _frame(tolerance: GeometricTolerance, declared: dict[str, str]) -> ToleranceFrame:
    characteristic = _value(tolerance.characteristic)
    datums = tuple(tolerance.datum_frame or ())
    if characteristic in FORM and datums:
        raise refused(
            TOLERANCE_INVALID,
            f"tolerance {tolerance.id}: {characteristic} is a form tolerance and takes no datum",
        )
    if characteristic not in DRAWN:
        raise refused(UNSUPPORTED, f"tolerance {tolerance.id}: the sheet draws no {characteristic} frame yet")
    if not datums and characteristic not in FORM:
        raise refused(
            TOLERANCE_INVALID, f"tolerance {tolerance.id}: {characteristic} needs a datum reference frame"
        )
    for label in datums:
        if label not in declared:
            raise refused(
                TOLERANCE_INVALID, f"tolerance {tolerance.id}: datum {label} is not in datum_features"
            )
    if len(tolerance.features) != 1:
        raise refused(UNSUPPORTED, f"tolerance {tolerance.id}: the sheet draws a frame on one feature")
    zone = ("\u2300" if tolerance.diameter_zone else "") + f"{tolerance.zone_mm:g}"
    return ToleranceFrame(
        tolerance.id, characteristic, tolerance.features[0], tolerance.zone_mm, zone, datums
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
    return Dimension(dimension.id, _value(dimension.operation), tuple(dimension.features), value, basic)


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
    if surface is not None:
        raise refused(UNSUPPORTED, "surface_texture is open: the sheet draws an open texture from M4.15 on")
    return None


def annotations_from_record(drawing: ProjectPartDrawing, features: dict[str, Feature]) -> Annotations:
    """The annotation model. ``DrawingRefused`` names the first rule a frame or dimension breaks, or every position
    frame whose feature's exact location the basic dimensions leave undefined."""
    declared = {label: datum.feature for label, datum in (drawing.datum_features or {}).items()}
    frames = tuple(_frame(t, declared) for t in drawing.geometric_tolerances or ())
    dimensions = tuple(_dimension(d, features, frames, declared) for d in drawing.dimensions or ())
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
    )


def named_features(drawing: ProjectPartDrawing) -> set[str]:
    """Every feature id the table names: its datums, its dimensions' and tolerances' features and its views'
    normal_to."""
    names = {d.feature for d in (drawing.datum_features or {}).values()}
    names |= {f for d in drawing.dimensions or () for f in d.features}
    names |= {f for t in drawing.geometric_tolerances or () for f in t.features}
    names |= {v.normal_to for v in drawing.views or () if isinstance(v.normal_to, str)}
    return names
