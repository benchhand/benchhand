# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The composed sheet: what is painted, where, the placed records the checks read, and the painted list it gives
as ``drawing/sheet`` ``DrawingSheet`` (design-v8.7 §10 Part sheets; ported from
``research/drawing-layer/drawing_layer/sheet.py`` and ``render.sheet_json``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing

from benchhand_kernel.drawing.annotations import Annotations
from benchhand_kernel.drawing.detail import DetailView
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.plan import View
from benchhand_kernel.drawing.primitives import (
    FONT,
    Circle,
    Line,
    PlacedDimension,
    PlacedFrame,
    Polygon,
    Primitive,
    Rect,
    Text,
)
from benchhand_kernel.drawing.reference import Reference
from benchhand_kernel.drawing.resolved import Feature, SurfaceFeature
from benchhand_kernel.drawing.sectionview import SectionView
from benchhand_kernel.drawing.titleblock import Field


@dataclass(frozen=True)
class Cell:
    key: str
    box: Box
    values: tuple[Text, ...]  # a value's lines, top first; the projection cell holds a symbol, not a text


@dataclass
class Sheet:
    pn: str
    size: str
    width: float
    height: float
    scale: str
    projection: str
    frame: Box  # the ISO 5457 drawing frame
    drawing_area: Box  # inside the frame, above the title block, where views and annotations go
    title_block: Box
    views: dict[str, View]
    annotations: list[Primitive]  # checked by the overlap lint
    furniture: list[Primitive]  # the border and the title block, checked by the title block check
    dimensions: list[PlacedDimension]
    frames: list[PlacedFrame]
    fields: list[Field]
    cells: list[Cell]
    date: str
    features: dict[str, Feature]  # the resolved features, which the reconciliation projects on each view
    record: ProjectPartDrawing  # the [drawing] table the reconciliation holds the painted list to
    model: Annotations  # the measured annotation model
    sections: list[SectionView] = field(
        default_factory=list
    )  # the section views, each also painted as a view
    surfaces: dict[str, SurfaceFeature] = field(
        default_factory=dict
    )  # the surfaces the profile frames control, which their reconciliation holds each leader to (``profile``)
    references: tuple[
        Reference, ...
    ] = ()  # the views packed out of their projected place, each with its letter

    @property
    def drawn_views(self) -> list[View]:
        """Every view the sheet draws: the orthographic ones, then the sections."""
        return [*self.views.values(), *(s.view for s in self.sections)]

    def shared_letters(self) -> list[str]:
        """The letters that more than one lettered view of the sheet takes, in order: a detail, a section or a view
        out of its projected place (``reference``). A letter names one view of the sheet, whatever its kind."""
        taken = [v.letter for v in self.views.values() if isinstance(v, DetailView)]
        taken += [s.letter for s in self.sections]
        taken += [r.letter for r in self.references]
        return sorted({letter for letter in taken if taken.count(letter) > 1})


def _n(value: float) -> float:
    return round(value, 4) + 0.0  # + 0.0 turns -0.0 into 0.0, so the bytes are stable


def _xy(p: Point) -> list[float]:
    return [_n(p.x), _n(p.y)]


def _box(box: Box) -> dict[str, float]:
    return {"x0": _n(box.x0), "y0": _n(box.y0), "x1": _n(box.x1), "y1": _n(box.y1)}


def item(p: Primitive) -> dict[str, Any]:
    head = {"role": p.role, "owner": p.owner}
    if isinstance(p, Line):
        item = {"kind": "line", **head, "a": _xy(p.segment.a), "b": _xy(p.segment.b), "width_mm": _n(p.width)}
        return item | ({"dash": p.dash} if p.dash else {})
    if isinstance(p, Polygon):
        return {
            "kind": "polygon",
            **head,
            "points": [_xy(q) for q in p.points],
            "filled": p.filled,
            "width_mm": _n(p.width),
        }
    if isinstance(p, Circle):
        return {
            "kind": "circle",
            **head,
            "centre": _xy(p.centre),
            "radius_mm": _n(p.radius),
            "width_mm": _n(p.width),
        }
    if isinstance(p, Rect):
        return {"kind": "rect", **head, "box": _box(p.box), "width_mm": _n(p.width)}
    return {
        "kind": "text",
        **head,
        "text": p.text,
        "size_mm": _n(p.size),
        "box": _box(p.box),
        "rotated": p.rotated,
    }


def _view(view: View) -> dict[str, Any]:
    plan = view.plan
    return {
        "id": plan.id,
        "beside": plan.beside,
        "direction": [c + 0.0 for c in plan.direction],
        "up": [c + 0.0 for c in plan.up],
        "origin_mm": _xy(view.origin),
        "box": _box(view.svg_box),
        "svg": view.svg,
    }


def _section(section: SectionView) -> dict[str, Any]:
    return {
        "view": section.id,
        "parent": section.parent,
        "letter": section.letter,
        "plane": {
            "origin_mm": [c + 0.0 for c in section.origin],
            "normal": [c + 0.0 for c in section.normal],
        },
        "faces": [{"loops": [[_xy(p) for p in loop] for loop in face]} for face in section.faces],
    }


def painted_list(sheet: Sheet) -> dict[str, Any]:
    """The sheet as ``DrawingSheet``: lengths rounded to 0.1 µm, annotations before furniture."""
    painted = _painted(sheet)
    details = _details(sheet)
    if details:
        painted["details"] = details
    if sheet.sections:
        painted["sections"] = [_section(s) for s in sheet.sections]
    return painted


def _details(sheet: Sheet) -> list[dict[str, Any]]:
    return [
        {
            "view": v.plan.id,
            "parent": v.parent,
            "feature": v.feature,
            "letter": v.letter,
            "scale": v.scale_text,
        }
        for v in sheet.views.values()
        if isinstance(v, DetailView)
    ]


def _painted(sheet: Sheet) -> dict[str, Any]:
    return {
        "format": "benchhand.sheet/1",
        "pn": sheet.pn,
        "page": {"size": sheet.size, "width_mm": sheet.width, "height_mm": sheet.height},
        "scale": sheet.scale,
        "projection": sheet.projection,
        "font": FONT,
        "fields": [{"key": f.key, "label": f.label, "value": f.value} for f in sheet.fields],
        "views": [_view(view) for view in sheet.drawn_views],
        "items": [item(p) for p in sheet.annotations + sheet.furniture],
    }
