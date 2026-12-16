# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The annotation model, taken from the part record's drawing intent (contracts/record/drawing.tsp) and the
resolved features. Every value is measured on the model; the record states what to dimension, never a value.

The rules here refuse a drawing that would be invalid GD&T (ISO 1101, ISO 5459):
- a form tolerance (flatness, cylindricity) names no datum; any other characteristic needs one. The form-datum
  refusal is an idea borrowed from build123d-techdraw (Apache-2.0, https://github.com/szubster/build123d-techdraw,
  `gdt.py`), reimplemented here;
- a datum label in a frame is declared in datum_features;
- a dimension that locates a position-toleranced feature from a datum of its frame is a theoretically exact
  (basic) dimension, drawn boxed, and so carries no tolerance of its own.
Material-condition modifiers (MMC, LMC) have no field in the record yet (docs/design/drawing-layer.md).
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.record.drawing_schema import (
    DimensionRequest,
    GeometricTolerance,
    PartDrawing,
    TextureRequirement,
)

from drawing_layer.bracket import AxisFeature, Feature, PlaneFeature

FORM = {"flatness", "cylindricity"}
LOCATION = {"position"}


class AnnotationRefused(Exception):
    pass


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
        return f"\u2300{number}" if self.operation == "diameter" else number


@dataclass(frozen=True)
class ToleranceFrame:
    id: str
    characteristic: str
    feature: str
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


def _dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _between_planes(dimension: DimensionRequest, first: Feature, second: Feature) -> float:
    if not (isinstance(first, PlaneFeature) and isinstance(second, PlaneFeature)):
        raise AnnotationRefused(
            f"dimension {dimension.id}: {dimension.operation.value} needs two plane features"
        )
    if abs(abs(_dot(first.normal, second.normal)) - 1) > 1e-9:
        raise AnnotationRefused(f"dimension {dimension.id}: the planes are not parallel")
    delta = tuple(b - a for a, b in zip(first.point, second.point, strict=True))
    return abs(_dot(delta, first.normal))


def _measure(dimension: DimensionRequest, features: dict[str, Feature]) -> float:
    named = [features[f] for f in dimension.features]
    operation = dimension.operation.value
    if operation in {"plane_separation", "thickness", "width", "length"} and len(named) == 2:
        return _between_planes(dimension, named[0], named[1])
    if operation == "diameter" and len(named) == 1 and isinstance(named[0], AxisFeature):
        return 2 * named[0].radius
    if operation == "axis_distance" and len(named) == 2:
        plane, axis = named
        if isinstance(plane, PlaneFeature) and isinstance(axis, AxisFeature):
            delta = tuple(b - a for a, b in zip(plane.point, axis.point, strict=True))
            return abs(_dot(delta, plane.normal))
    raise AnnotationRefused(
        f"dimension {dimension.id}: the spike does not measure {operation} on these features"
    )


def _frame(tolerance: GeometricTolerance, declared: dict[str, str]) -> ToleranceFrame:
    characteristic = tolerance.characteristic.value
    datums = tuple(tolerance.datum_frame or ())
    if characteristic in FORM and datums:
        raise AnnotationRefused(
            f"tolerance {tolerance.id}: {characteristic} is a form tolerance and takes no datum"
        )
    if characteristic not in FORM and not datums:
        raise AnnotationRefused(f"tolerance {tolerance.id}: {characteristic} needs a datum reference frame")
    for label in datums:
        if label not in declared:
            raise AnnotationRefused(f"tolerance {tolerance.id}: datum {label} is not in datum_features")
    if len(tolerance.features) != 1:
        raise AnnotationRefused(f"tolerance {tolerance.id}: the spike draws a frame on one feature")
    zone = f"{tolerance.zone_mm:g}"
    return ToleranceFrame(
        tolerance.id,
        characteristic,
        tolerance.features[0],
        ("\u2300" if tolerance.diameter_zone else "") + zone,
        datums,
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


def _dimension(dimension: DimensionRequest, features, frames, declared) -> Dimension:
    basic = _is_basic(dimension, frames, declared)
    if basic and dimension.tolerance is not None:
        raise AnnotationRefused(f"dimension {dimension.id}: a basic dimension carries no tolerance")
    if dimension.tolerance is not None or dimension.reference:
        raise AnnotationRefused(
            f"dimension {dimension.id}: the spike draws no tolerance or reference dimension"
        )
    return Dimension(
        dimension.id,
        dimension.operation.value,
        tuple(dimension.features),
        _measure(dimension, features),
        basic,
    )


def annotations_from_record(drawing: PartDrawing, features: dict[str, Feature]) -> Annotations:
    declared = {label: datum.feature for label, datum in (drawing.datum_features or {}).items()}
    frames = tuple(_frame(t, declared) for t in drawing.geometric_tolerances or ())
    dimensions = tuple(_dimension(d, features, frames, declared) for d in drawing.dimensions or ())
    texture = None
    surface = drawing.surface_texture
    if isinstance(surface, TextureRequirement):
        texture = Texture(surface.parameter.value, surface.limit_um, surface.process.value)
    elif surface is not None:
        raise AnnotationRefused(f"surface_texture is open ({surface.open}): the sheet would state no texture")
    return Annotations(
        dimensions,
        frames,
        tuple(Datum(label, feature) for label, feature in sorted(declared.items())),
        texture,
        tuple(note.text for note in drawing.notes or ()),
    )


def named_features(drawing: PartDrawing) -> set[str]:
    names = {d.feature for d in (drawing.datum_features or {}).values()}
    names |= {f for d in drawing.dimensions or () for f in d.features}
    names |= {f for t in drawing.geometric_tolerances or () for f in t.features}
    names |= {v.normal_to for v in drawing.views or () if isinstance(v.normal_to, str)}
    return names
