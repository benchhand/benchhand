# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sheet composition: the views placed by the projection method, the annotations, the ISO 5457 border, the ISO
7200 title block, the general surface texture and the notes; the smallest sheet of the record's sizes that holds it.
"""

from __future__ import annotations

from dataclasses import dataclass

import build123d as bd
from benchhand_contracts.models.record.decision_schema import GateDecision
from benchhand_contracts.models.record.drawing_schema import ProductDrawing
from benchhand_contracts.models.record.part_schema import Part

from drawing_layer import bracket
from drawing_layer.annotations import Annotations, Texture, annotations_from_record, named_features
from drawing_layer.geometry import Box, Point
from drawing_layer.layout import FRAME_LINE_MM, NARROW_MM, TEXT_MM, lay_out
from drawing_layer.primitives import Circle, Polygon, Primitive, Rect, Tag, line, text_at, text_size
from drawing_layer.sheet import Cell, Sheet
from drawing_layer.titleblock import Field, gate_state, title_block_fields
from drawing_layer.views import View, draw_view, plan_views

SHEETS = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0)}  # ISO 216, landscape
FILING_MARGIN, MARGIN = 20.0, 10.0  # ISO 5457
BORDER_MM = 0.7
VIEW_GAP_MM = 32.0
LABEL_MM, BIG_MM = 1.8, 5.0
AREA_MARGIN = 5.0

# ISO 7200 title block, 180 mm wide: (key, x, y, width, height) from its top-left corner
TITLE_CELLS = [
    ("legal_owner", 0, 0, 70, 9),
    ("creator", 70, 0, 45, 9),
    ("approval_person", 115, 0, 65, 9),
    ("document_type", 0, 9, 70, 9),
    ("document_status", 70, 9, 45, 9),
    ("date_of_issue", 115, 9, 65, 9),
    ("material", 0, 18, 70, 9),
    ("finish", 70, 18, 110, 9),
    ("title", 0, 27, 120, 11),
    ("identification_number", 120, 27, 60, 11),
    ("revision", 0, 38, 20, 9),
    ("sheet", 20, 38, 20, 9),
    ("language", 40, 38, 20, 9),
    ("scale", 60, 38, 25, 9),
    ("general_tolerances", 85, 38, 55, 9),
    ("projection", 140, 38, 40, 9),
]
TITLE_WIDTH, TITLE_HEIGHT = 180.0, 47.0
BIG_FIELDS = {"title", "identification_number"}


class CompositionRefused(Exception):
    pass


@dataclass(frozen=True)
class Record:
    """The record documents a part drawing reads, each validated by its generated contract model."""

    part: Part
    legal_owner: str | None  # identity.legal_owner; None when the record leaves it out
    general_tolerance: str
    product_drawing: ProductDrawing


def _sheet_intent(part: Part) -> tuple[str, float, list[str]]:
    """The stated scale, as text and as a factor, and the sheet sizes to try in order."""
    sheet = part.drawing.sheet if part.drawing else None
    scale = sheet.scale if sheet and sheet.scale else "auto"
    if scale == "auto":
        raise CompositionRefused("scale auto: the spike draws a stated scale only")
    numerator, denominator = (int(n) for n in scale.split(":"))
    sizes = [s.value for s in sheet.sizes] if sheet and sheet.sizes else ["A3"]
    return scale, numerator / denominator, sizes


def _placed_views(part_solid: bd.Part, plans, scale: float) -> dict[str, View]:
    drawn = {plan.id: draw_view(part_solid, plan, scale) for plan in plans}
    principal = drawn[plans[0].id]
    placed = {principal.plan.id: principal}
    for plan in plans[1:]:
        view = drawn[plan.id]
        if plan.beside == "below":
            shift = Point(0, principal.box.y1 + VIEW_GAP_MM - view.box.y0)
        elif plan.beside == "above":
            shift = Point(0, principal.box.y0 - VIEW_GAP_MM - view.box.y1)
        elif plan.beside == "left":
            shift = Point(principal.box.x0 - VIEW_GAP_MM - view.box.x1, 0)
        else:
            shift = Point(principal.box.x1 + VIEW_GAP_MM - view.box.x0, 0)
        placed[plan.id] = view.moved(shift)
    return placed


def _extent(views: dict[str, View], primitives: list[Primitive]) -> Box:
    box = next(iter(views.values())).box
    for view in views.values():
        box = box.union(view.box)
    for p in primitives:
        box = box.union(p.box)
    return box


def _border(width: float, height: float) -> tuple[Box, list[Primitive]]:
    frame = Box(FILING_MARGIN, MARGIN, width - MARGIN, height - MARGIN)
    tag = Tag("furniture", "border")
    marks = [
        (Point(width / 2, 0), Point(width / 2, frame.y0)),
        (Point(width / 2, height), Point(width / 2, frame.y1)),
        (Point(0, height / 2), Point(frame.x0, height / 2)),
        (Point(width, height / 2), Point(frame.x1, height / 2)),
    ]  # ISO 5457 centring marks, from the trimmed edge to the frame
    prims: list[Primitive] = [Rect(frame, BORDER_MM, "furniture", "border")]
    return frame, prims + [line(a, b, BORDER_MM, tag) for a, b in marks]


def _projection_symbol(cell: Box, projection: str) -> list[Primitive]:
    """ISO 5456-2: a truncated cone and its end view; first angle has the circles on the left."""
    owner, tag = "projection", Tag("furniture", "projection")
    cy, big, small, length = (cell.y0 + cell.y1) / 2 + 0.8, 2.6, 1.4, 7.0
    left, right = cell.x0 + 8.0, cell.x0 + 8.0 + 2 * big + 4.0
    circles_x, cone_x = (left + big, right) if projection == "first_angle" else (right + length - big, left)
    cone = (
        Point(cone_x, cy - big),
        Point(cone_x + length, cy - small),
        Point(cone_x + length, cy + small),
        Point(cone_x, cy + big),
    )
    if projection != "first_angle":
        cone = tuple(Point(2 * cone_x + length - p.x, p.y) for p in cone)
    return [
        Circle(Point(circles_x, cy), big, NARROW_MM * 1.4, "furniture", owner),
        Circle(Point(circles_x, cy), small, NARROW_MM * 1.4, "furniture", owner),
        Polygon(cone, False, NARROW_MM * 1.4, "furniture", owner),
        line(Point(cell.x0 + 4, cy), Point(cell.x1 - 4, cy), NARROW_MM, tag, "chain"),
    ]


def _title_block(frame: Box, fields: list[Field], projection: str) -> tuple[Box, list[Cell], list[Primitive]]:
    block = Box(frame.x1 - TITLE_WIDTH, frame.y1 - TITLE_HEIGHT, frame.x1, frame.y1)
    by_key = {f.key: f for f in fields}
    cells: list[Cell] = []
    prims: list[Primitive] = [Rect(block, BORDER_MM, "furniture", "title_block")]
    for key, x, y, w, h in TITLE_CELLS:
        box = Box(block.x0 + x, block.y0 + y, block.x0 + x + w, block.y0 + y + h)
        prims.append(Rect(box, FRAME_LINE_MM, "cell", "title_block"))
        label = by_key[key].label if key in by_key else "Projection"
        prims.append(text_at(label, LABEL_MM, Point(box.x0 + 1.0, box.y0 + 0.6), Tag("label", "title_block")))
        value = None
        if key in by_key:
            size = BIG_MM if key in BIG_FIELDS else TEXT_MM
            value = text_at(
                by_key[key].value, size, Point(box.x0 + 1.0, box.y1 - 0.8 - size), Tag("value", key)
            )
            prims.append(value)
        else:
            prims += _projection_symbol(box, projection)
        cells.append(Cell(key, box, value))
    return block, cells, prims


def _texture_symbol(texture: Texture, right: float, bottom: float) -> list[Primitive]:
    """The ISO 21920-1 general indication (ISO 1302 before it): the symbol, a bar when removal is required or a
    circle when it is prohibited, and the requirement under the long leg's extension."""
    owner, tag = "texture", Tag("texture", "texture")
    h1, h2 = 1.4 * TEXT_MM, 3.0 * TEXT_MM
    w, th = text_size(texture.text, TEXT_MM)
    vertex = Point(right - w - 2.0 - h2 / 3**0.5, bottom)
    short_end = vertex + Point(-h1 / 3**0.5, -h1)
    long_end = vertex + Point(h2 / 3**0.5, -h2)
    prims: list[Primitive] = [
        line(vertex, short_end, NARROW_MM, tag),
        line(vertex, long_end, NARROW_MM, tag),
        line(long_end, long_end + Point(w + 2.0, 0), NARROW_MM, tag),
        text_at(texture.text, TEXT_MM, Point(long_end.x + 1.0, long_end.y + 0.6), Tag("value", owner)),
    ]
    if texture.process == "removal_required":
        prims.append(line(short_end, Point(vertex.x + h1 / 3**0.5, short_end.y), NARROW_MM, tag))
    elif texture.process == "removal_prohibited":
        prims.append(Circle(vertex + Point(0, -h1 / 2), h1 / 3.2, NARROW_MM, "texture", owner))
    return prims


def _notes(notes: tuple[str, ...], left: float, bottom: float) -> list[Primitive]:
    lines = ["Dimensions in mm.", *notes]
    prims: list[Primitive] = []
    top = bottom - len(lines) * (TEXT_MM + 2.0)
    for index, note in enumerate(lines):
        prims.append(
            text_at(
                f"{index + 1}. {note}",
                TEXT_MM,
                Point(left, top + index * (TEXT_MM + 2.0)),
                Tag("note", "notes"),
            )
        )
    return prims


@dataclass(frozen=True)
class Inputs:
    record: Record
    decisions: list[GateDecision]
    version: str
    basis: (
        str  # the sha256 of the sealed version's issue basis; only a decision that commits it backs APPROVED
    )
    draft_date: str  # the date a draft states; an approved sheet states its decision's date


def _furniture(inputs: Inputs, size: str, scale_text: str, annotations: Annotations):
    width, height = SHEETS[size]
    frame, furniture = _border(width, height)
    record = inputs.record
    gate = gate_state(inputs.decisions, inputs.version, inputs.basis)
    fields = title_block_fields(
        record.part, record.legal_owner, record.general_tolerance, gate, inputs.draft_date
    )
    fields.append(Field("scale", "Scale", scale_text))
    block, cells, title_prims = _title_block(frame, fields, record.product_drawing.projection.value)
    area = Box(frame.x0 + AREA_MARGIN, frame.y0 + AREA_MARGIN, frame.x1 - AREA_MARGIN, block.y0 - AREA_MARGIN)
    extra: list[Primitive] = []
    if annotations.texture:
        extra += _texture_symbol(annotations.texture, block.x0 - AREA_MARGIN, frame.y1 - AREA_MARGIN)
    extra += _notes(annotations.notes, frame.x0 + AREA_MARGIN, frame.y1 - AREA_MARGIN)
    return (width, height, frame, area, block, cells, fields, gate), furniture + title_prims, extra


def compose(inputs: Inputs, part_solid: bd.Part, hints=None) -> Sheet:
    """The sheet on the first of the record's sheet sizes whose drawing area holds the views and annotations."""
    part = inputs.record.part
    if part.drawing is None:
        raise CompositionRefused(f"part {part.pn} has no drawing intent")
    features = bracket.resolve_features(part_solid, named_features(part.drawing))
    annotations = annotations_from_record(part.drawing, features)
    scale_text, scale, sizes = _sheet_intent(part)
    plans = plan_views(
        [v.model_dump(exclude_none=True) for v in part.drawing.views or ()],
        features,
        inputs.record.product_drawing.projection.value,
    )
    hints = hints or (bracket.DIMENSION_HINTS, bracket.DATUM_HINTS, bracket.FRAME_HINTS)
    local_views = _placed_views(part_solid, plans, scale)
    extent = _extent(local_views, lay_out(annotations, local_views, features, hints).primitives)
    for size in sizes:
        if size not in SHEETS:
            raise CompositionRefused(f"sheet size {size}: the spike draws ISO A sizes only")
        (width, height, frame, area, block, cells, fields, gate), furniture, extra = _furniture(
            inputs, size, str(scale_text), annotations
        )
        if extent.width > area.width or extent.height > area.height:
            continue
        shift = Point(
            (area.x0 + area.x1 - extent.x0 - extent.x1) / 2, (area.y0 + area.y1 - extent.y0 - extent.y1) / 2
        )
        shift = Point(round(shift.x, 3), round(shift.y, 3))
        views = {k: v.moved(shift) for k, v in local_views.items()}
        laid = lay_out(annotations, views, features, hints)
        return Sheet(
            size,
            width,
            height,
            frame,
            area,
            block,
            views,
            laid.primitives + extra,
            furniture,
            laid.dimensions,
            laid.frames,
            fields,
            cells,
            gate,
            inputs.draft_date,
            [(f"views/{k}.svg", v.svg_box) for k, v in views.items()],
        )
    raise CompositionRefused(
        f"no sheet of {sizes} holds the views and annotations ({extent.width:.0f} x {extent.height:.0f} mm)"
    )
