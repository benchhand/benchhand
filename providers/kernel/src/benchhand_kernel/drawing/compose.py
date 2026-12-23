# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sheet composition and the pipeline of ``draw_sheet`` (design-v8.7 §10 Part sheets, Draw; ported from
``research/drawing-layer/drawing_layer/compose.py``).

The views are placed by the projection method, the annotations by the automatic placer, then the ISO 5457 border,
the ISO 7200 title block, the general surface texture and the notes are added, on the smallest of the sheet sizes
that holds the views and annotations: the part's ``[drawing.sheet]`` sizes, or ``benchhand.toml``'s default ones. None
holding them is ``drawing.sheet_too_small``. The sheet then runs every check, and any finding refuses it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import build123d as bd
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing

from benchhand_kernel.drawing.annotations import Annotations, Texture, annotations_from_record, named_features
from benchhand_kernel.drawing.checks import check_sheet
from benchhand_kernel.drawing.findings import POLICY, SHEET_TOO_SMALL, UNSUPPORTED, DrawingRefused, refused
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.layout import FRAME_LINE_MM, NARROW_MM, TEXT_MM, lay_out, place
from benchhand_kernel.drawing.plan import View, ViewPlan, plan_views
from benchhand_kernel.drawing.primitives import (
    Circle,
    Polygon,
    Primitive,
    Rect,
    Tag,
    line,
    text_at,
    text_size,
)
from benchhand_kernel.drawing.resolve import resolve_features
from benchhand_kernel.drawing.sheet import Cell, Sheet
from benchhand_kernel.drawing.titleblock import Field, Title, title_block_fields
from benchhand_kernel.drawing.views import draw_view

SHEETS = {
    "A4": (297.0, 210.0),
    "A3": (420.0, 297.0),
    "A2": (594.0, 420.0),
    "A1": (841.0, 594.0),
    "A0": (1189.0, 841.0),
}
"""ISO 216, landscape."""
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


def _text(value: Any) -> str:
    return str(getattr(getattr(value, "root", value), "value", getattr(value, "root", value)))


def _sheet_intent(
    drawing: ProjectPartDrawing, defaults: ProjectProductDrawing
) -> tuple[str, float, list[str]]:
    """The stated scale, as text and as a factor, and the sheet sizes to try in order."""
    own, default = drawing.sheet, defaults.default_sheet
    scale = _text(own.scale) if own and own.scale else (_text(default.scale) if default.scale else "auto")
    orientation = (
        _text(own.orientation) if own and own.orientation else _text(default.orientation or "landscape")
    )
    if scale == "auto":
        raise refused(UNSUPPORTED, "scale auto: the sheet draws a stated scale until M4.15")
    if orientation != "landscape":
        raise refused(UNSUPPORTED, f"orientation {orientation}: the sheet draws landscape sheets only")
    sizes = [_text(s) for s in (own.sizes if own and own.sizes else default.sizes)]
    for size in sizes:
        if size not in SHEETS:
            raise refused(UNSUPPORTED, f"sheet size {size}: the sheet draws ISO A sizes only")
    numerator, denominator = (int(n) for n in scale.split(":"))
    return scale, numerator / denominator, sizes


def general_tolerance(drawing: ProjectPartDrawing, defaults: ProjectProductDrawing) -> str:
    """The general tolerance the title block names: the product's general policy, as ISO 2768-m or ±0.1 mm. A part
    policy the product doesn't declare is ``drawing.policy``."""
    policies = {
        name: p.model_dump(mode="json", by_alias=True) for name, p in defaults.tolerance_policies.items()
    }
    for name in (drawing.tolerance_policy, defaults.general_tolerance_policy):
        if name is not None and name not in policies:
            raise refused(
                POLICY, f"tolerance policy {name}: benchhand.toml [drawing] declares no such policy"
            )
    policy = policies[defaults.general_tolerance_policy]
    if policy["kind"] == "standard":
        return f"ISO 2768-{policy['class']}"
    return f"\u00b1{policy['linear_mm']:g} mm"


def _placed_views(shape: bd.Shape, plans: list[ViewPlan], scale: float) -> dict[str, View]:
    drawn = {plan.id: draw_view(shape, plan, scale) for plan in plans}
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
    w, _ = text_size(texture.text, TEXT_MM)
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
    top = bottom - len(lines) * (TEXT_MM + 2.0)
    return [
        text_at(
            f"{index + 1}. {note}", TEXT_MM, Point(left, top + index * (TEXT_MM + 2.0)), Tag("note", "notes")
        )
        for index, note in enumerate(lines)
    ]


def _furniture(size: str, fields: list[Field], projection: str, annotations: Annotations):
    width, height = SHEETS[size]
    frame, furniture = _border(width, height)
    block, cells, title_prims = _title_block(frame, fields, projection)
    area = Box(frame.x0 + AREA_MARGIN, frame.y0 + AREA_MARGIN, frame.x1 - AREA_MARGIN, block.y0 - AREA_MARGIN)
    extra: list[Primitive] = []
    if annotations.texture:
        extra += _texture_symbol(annotations.texture, block.x0 - AREA_MARGIN, frame.y1 - AREA_MARGIN)
    extra += _notes(annotations.notes, frame.x0 + AREA_MARGIN, frame.y1 - AREA_MARGIN)
    return (width, height, frame, area, block, cells), furniture + title_prims, extra


def compose(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    defaults: ProjectProductDrawing,
    title: Title,
) -> Sheet:
    """The sheet on the first of the sheet sizes whose drawing area holds the views and annotations, before its
    checks run. ``DrawingRefused`` from the stage that refused it."""
    if drawing.coordinate_frame is not None:
        raise refused(
            UNSUPPORTED, "coordinate_frame: the sheet draws the principal view with the model's +z up"
        )
    features = resolve_features(shape, features_entry, named_features(drawing))
    annotations = annotations_from_record(drawing, features)
    scale_text, scale, sizes = _sheet_intent(drawing, defaults)
    tolerance = general_tolerance(drawing, defaults)
    projection = _text(defaults.projection)
    local = _placed_views(shape, plan_views(drawing.views or (), features, projection), scale)
    chosen = place(annotations, local, features)
    extent = _extent(local, lay_out(annotations, local, features, chosen).primitives)
    fields = title_block_fields(title, _text(drawing.type), tolerance, scale_text)
    for size in sizes:
        (width, height, frame, area, block, cells), furniture, extra = _furniture(
            size, fields, projection, annotations
        )
        if extent.width > area.width or extent.height > area.height:
            continue
        shift = Point(
            round((area.x0 + area.x1 - extent.x0 - extent.x1) / 2, 3),
            round((area.y0 + area.y1 - extent.y0 - extent.y1) / 2, 3),
        )
        views = {k: v.moved(shift) for k, v in local.items()}
        laid = lay_out(annotations, views, features, chosen)
        return Sheet(
            title.pn, size, width, height, scale_text, projection, frame, area, block, views,
            laid.primitives + extra, furniture, laid.dimensions, laid.frames, fields, cells, title.date,
            features, drawing, annotations,
        )  # fmt: skip
    message = f"no sheet of {', '.join(sizes)} holds the views and annotations ({extent.width:.0f} x {extent.height:.0f} mm)"
    raise refused(SHEET_TOO_SMALL, message)


def draw_sheet(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    defaults: ProjectProductDrawing,
    title: Title,
) -> Sheet:
    """The checked sheet of one part: stages 1 to 7 of the spike's pipeline. ``DrawingRefused`` names every finding
    of the first stage that refused it."""
    sheet = compose(shape, features_entry, drawing, defaults, title)
    findings = check_sheet(sheet)
    if findings:
        raise DrawingRefused(findings)
    return sheet
