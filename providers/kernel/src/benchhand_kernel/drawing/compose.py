# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sheet composition and the pipeline of ``draw_sheet`` (design-v8.7 §10 Part sheets, Draw; ported from
``research/drawing-layer/drawing_layer/compose.py``).

The views are placed by the projection method, the annotations by the automatic placer, then the ISO 5457 border,
the ISO 7200 title block, the general surface texture, the notes and the edges' general indication are added, on the
smallest of the sheet sizes that holds the views, the annotations and the notes: the part's ``[drawing.sheet]``
sizes, or ``benchhand.toml``'s default ones, in order of area whatever order they are listed in. None holding them
is ``drawing.sheet_too_small``. The sheet then runs every check, and any finding refuses it.

Each ``section`` view (M4.13) is drawn after the others, with the cutting-plane marks on its parent view kept clear of the
annotations, and placed in a row to the right of everything else, centred on the principal view. Its fill is made once,
on the centred sheet, within the items the rest of the sheet leaves. A view id the drawing names twice, of whatever
kind, is refused with ``drawing.unsupported`` before any view is drawn, so a section's view and parent each name one
view.

The title block names the part's own tolerance policy, or the product's general one when the part names none, with
the angular limit of a limits policy, each limit as the policy states it. A view's own scale must be the sheet's. The
work is bounded before it is done: at most 16 views, the annotation model's own bounds on dimensions, frames, datums
and notes, and scales from 1:100 to 100:1, before any view is drawn; each view's sampled points and SVG as it is
drawn (``views``), and every view's SVG together at most 8 MiB, checked as each is drawn; every view's SVG together,
as the reply carries them, once the views, the detail views and the sections are drawn and before any annotation is
placed; and at most 20,000 painted items, as ``drawing/sheet`` bounds them, once the annotations are laid out and
before any sheet size is tried, and again with the furniture. Past any of them the sheet is refused with
``drawing.over_budget``; ``serve`` holds the whole reply to the message budget."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any

import build123d as bd
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing

from benchhand_kernel.drawing import detail, detail_draw, detail_layout
from benchhand_kernel.drawing.annotations import (
    Annotations,
    annotations_from_record,
    exact,
    named_features,
)
from benchhand_kernel.drawing.checks import check_sheet
from benchhand_kernel.drawing.detail import DetailView
from benchhand_kernel.drawing.findings import (
    OVER_BUDGET,
    POLICY,
    SHEET_TOO_SMALL,
    UNSUPPORTED,
    DrawingRefused,
    refused,
)
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.intent import refuse_unhonoured
from benchhand_kernel.drawing.layout import (
    FRAME_LINE_MM,
    NARROW_MM,
    TEXT_MM,
    Place,
    lay_out,
    leader_targets,
    place,
)
from benchhand_kernel.drawing.marks import AREA_MARGIN, texture_corner, texture_symbol
from benchhand_kernel.drawing.plan import View, ViewPlan, plan_views
from benchhand_kernel.drawing.primitives import (
    Circle,
    Polygon,
    Primitive,
    Rect,
    Tag,
    line,
    text_at,
)
from benchhand_kernel.drawing.resolve import resolve_features
from benchhand_kernel.drawing.resolved import Feature
from benchhand_kernel.drawing.section import build_section, cutting_plane
from benchhand_kernel.drawing.sectionview import (
    SectionView,
    plane_marks,
    section_fills,
    section_marks,
)
from benchhand_kernel.drawing.sectionview import extent as section_extent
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

MAX_VIEWS, MAX_ITEMS = 16, 20000  # drawing/sheet's bounds; views.MAX_SVG_BYTES bounds a view's SVG
MAX_SVG_JSON_BYTES = 10 * 1024 * 1024
"""Every view's SVG together, JSON-escaped as the reply carries them. A reply is at most 16 MiB (the provider
protocol's default maxMessageBytes), and this leaves 6 MiB for the painted items and the annotation model."""
MAX_SHEET_SVG_BYTES = 8 * 1024 * 1024
"""Every view's SVG together: well inside the reply that ``serve.MAX_REPLY_BYTES`` bounds."""
MAX_COUNTS = {"dimensions": 1000, "geometric_tolerances": 1000, "datum_features": 26, "notes": 100}
"""drawing/annotations' bounds on what the annotation model holds."""
MAX_SCALE = 100  # neither side of n:d past 100:1 or 1:100


def _text(value: Any) -> str:
    return str(getattr(getattr(value, "root", value), "value", getattr(value, "root", value)))


def _scale(text: str) -> float:
    numerator, denominator = text.split(":")
    if len(numerator) > 3 or len(denominator) > 3:
        raise refused(OVER_BUDGET, f"scale {text[:16]}: the sheet draws scales from 1:100 to 100:1")
    factor = int(numerator) / int(denominator)
    if not 1 / MAX_SCALE <= factor <= MAX_SCALE:
        raise refused(OVER_BUDGET, f"scale {text}: the sheet draws scales from 1:100 to 100:1")
    return factor


def _sheet_intent(
    drawing: ProjectPartDrawing, defaults: ProjectProductDrawing
) -> tuple[str, float, list[str]]:
    """The stated scale, as text and as a factor, and the sheet sizes to try, the smallest first."""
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
    smallest = sorted(set(sizes), key=lambda size: SHEETS[size][0] * SHEETS[size][1])
    return scale, _scale(scale), smallest


def _view_scales(drawing: ProjectPartDrawing, scale: float) -> None:
    """A view's own scale must be the sheet's: the sheet draws every view at one scale."""
    for view in drawing.views or ():
        if view.scale is None or detail.is_detail(view):
            continue  # a detail view is drawn at its own scale, which detail_draw.plan_details bounds
        own = _text(view.scale)
        if own == "auto":
            raise refused(
                UNSUPPORTED, f"view {view.id}: scale auto: the sheet draws every view at its own scale"
            )
        if abs(_scale(own) - scale) > 1e-12 * scale:
            raise refused(
                UNSUPPORTED, f"view {view.id}: scale {own}: the sheet draws every view at the sheet's scale"
            )


def _budget(drawing: ProjectPartDrawing) -> None:
    """The bounds on the record that hold before any view is drawn or any annotation placed."""
    if len(drawing.views or ()) > MAX_VIEWS:
        raise refused(
            OVER_BUDGET, f"the drawing names {len(drawing.views or ())} views; a sheet holds {MAX_VIEWS}"
        )
    for field, bound in MAX_COUNTS.items():
        count = len(getattr(drawing, field) or ())
        if count > bound:
            raise refused(OVER_BUDGET, f"the drawing names {count} {field}; a sheet holds {bound}")


def _limits(policy: dict[str, Any]) -> str:
    linear = f"\u00b1{exact(policy['linear_mm'])} mm"
    angular = policy.get("angular_deg")
    return linear if angular is None else f"{linear}, \u00b1{exact(angular)}\u00b0"


def general_tolerance(drawing: ProjectPartDrawing, defaults: ProjectProductDrawing) -> str:
    """The general tolerance the title block names: the part's policy, or the product's general one when the part
    names none, as ISO 2768-m, or as ±0.1 mm with a limits policy's angular limit. A policy the product doesn't
    declare is ``drawing.policy``."""
    policies = {
        name: p.model_dump(mode="json", by_alias=True) for name, p in defaults.tolerance_policies.items()
    }
    for name in (drawing.tolerance_policy, defaults.general_tolerance_policy):
        if name is not None and name not in policies:
            raise refused(
                POLICY, f"tolerance policy {name}: benchhand.toml [drawing] declares no such policy"
            )
    policy = policies[drawing.tolerance_policy or defaults.general_tolerance_policy]
    if policy["kind"] == "standard":
        return f"ISO 2768-{policy['class']}"
    return _limits(policy)


def svg_budget(views: Iterable[View]) -> None:
    """``drawing.over_budget`` once the views drawn so far hold more SVG than one sheet's reply carries."""
    size = sum(len(view.svg.encode()) for view in views)
    if size > MAX_SHEET_SVG_BYTES:
        raise refused(
            OVER_BUDGET, f"the views' SVG passes {MAX_SHEET_SVG_BYTES} bytes, which one sheet carries"
        )


def _placed_views(shape: bd.Shape, plans: list[ViewPlan], scale: float) -> dict[str, View]:
    drawn: dict[str, View] = {}
    for plan in plans:
        drawn[plan.id] = draw_view(shape, plan, scale)
        svg_budget(drawn.values())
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


def _extent(views: Iterable[View], primitives: list[Primitive]) -> Box:
    boxes = [view.box for view in views]
    box = boxes[0]
    for other in boxes[1:]:
        box = box.union(other)
    for p in primitives:
        box = box.union(p.box)
    return box


SECTION_GAP_MM = 15.0  # between the drawing so far and a section view, and between section views


def _is_section(view: Any) -> bool:
    return _text(view.kind) == "section"


def _sections(
    shape: bd.Shape,
    drawing: ProjectPartDrawing,
    features: Mapping[str, Any],
    placed: Mapping[str, View],
    scale: float,
) -> Iterator[SectionView]:
    """Each section view of the record, drawn at the origin, each yielded as it is drawn, with its letter in the
    sheet's one sequence of detail and section letters."""
    plans = [view.plan for view in placed.values()]
    lettered = detail.letters(drawing)
    datums = drawing.datum_features or {}
    for record in drawing.views or ():
        if _is_section(record):
            plane = cutting_plane(record, features, datums, plans)
            yield build_section(shape, record, lettered[record.id], plane, scale)


def _drawn(
    shape: bd.Shape,
    drawing: ProjectPartDrawing,
    features: dict[str, Feature],
    local: Mapping[str, View],
    scale: float,
) -> tuple[list[DetailView], list[SectionView]]:
    """The detail views and the section views, drawn after the ``local`` orthographic views, the principal first,
    with the SVG of every view drawn so far, of all three kinds, within one sheet's as each is drawn."""
    details: list[DetailView] = []
    for view in detail_draw.draw_details(shape, drawing, dict(local), features, _scale):
        details.append(view)
        svg_budget([*local.values(), *details])
    sections: list[SectionView] = []
    for section in _sections(shape, drawing, features, local, scale):
        sections.append(section)
        svg_budget([*local.values(), *details, *(s.view for s in sections)])
    return details, sections


def _marks(sections: Sequence[SectionView], views: dict[str, View]) -> list[Primitive]:
    """The cutting-plane marks on the parent views, which the placer keeps the annotations clear of."""
    return [mark for section in sections for mark in plane_marks(views[section.parent], section)]


def _arranged(
    sections: Sequence[SectionView], views: dict[str, View], painted: list[Primitive]
) -> list[SectionView]:
    """The section views in a row to the right of everything drawn so far, centred on the principal view."""
    if not sections:
        return []
    principal = next(iter(views.values())).box
    x, y = _extent(views.values(), painted).x1 + SECTION_GAP_MM, (principal.y0 + principal.y1) / 2
    placed = []
    for section in sections:
        box = section.view.box
        moved = section.moved(Point(x - box.x0, y - (box.y0 + box.y1) / 2))
        placed.append(moved)
        x = moved.view.box.x1 + SECTION_GAP_MM
    return placed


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


def _notes(annotations: Annotations, left: float, bottom: float) -> list[Primitive]:
    lines = [("notes", "Dimensions in mm."), *(("notes", note) for note in annotations.notes)]
    if annotations.edges is not None:
        lines.append(("edges", annotations.edges.text))
    top = bottom - len(lines) * (TEXT_MM + 2.0)
    return [
        text_at(
            f"{index + 1}. {note}", TEXT_MM, Point(left, top + index * (TEXT_MM + 2.0)), Tag("note", owner)
        )
        for index, (owner, note) in enumerate(lines)
    ]


def _furniture(size: str, fields: list[Field], projection: str, annotations: Annotations):
    width, height = SHEETS[size]
    frame, furniture = _border(width, height)
    block, cells, title_prims = _title_block(frame, fields, projection)
    area = Box(frame.x0 + AREA_MARGIN, frame.y0 + AREA_MARGIN, frame.x1 - AREA_MARGIN, block.y0 - AREA_MARGIN)
    extra: list[Primitive] = []
    if annotations.texture:
        extra += texture_symbol(annotations.texture, *texture_corner(frame, block))
    extra += _notes(annotations, frame.x0 + AREA_MARGIN, frame.y1 - AREA_MARGIN)
    return (width, height, frame, area, block, cells), furniture + title_prims, extra


def _holds(area: Box, frame: Box, block: Box, extent: Box, extra: list[Primitive]) -> bool:
    """Whether the drawing area holds the views and annotations, and the frame the texture and the notes, clear of
    the title block and of one another."""
    if extent.width > area.width or extent.height > area.height:
        return False
    inside = frame.shrunk(AREA_MARGIN)
    if not all(inside.contains(p.box) and not p.box.shrunk().overlaps(block) for p in extra):
        return False
    texture = [p.box for p in extra if p.owner == "texture"]
    notes = [p.box for p in extra if p.owner != "texture"]
    return not any(t.shrunk().overlaps(n.shrunk()) for t in texture for n in notes)


def _svg_budget(views: list[View]) -> None:
    """The views' SVGs as the reply carries them, JSON-escaped, within ``MAX_SVG_JSON_BYTES``."""
    size = sum(len(json.dumps(view.svg)) for view in views)
    if size > MAX_SVG_JSON_BYTES:
        message = f"the views' SVGs take {size} bytes of the reply; a sheet holds {MAX_SVG_JSON_BYTES}"
        raise refused(OVER_BUDGET, message)


def _item_budget(items: int) -> None:
    if items > MAX_ITEMS:
        raise refused(OVER_BUDGET, f"the sheet paints {items} items; a sheet holds {MAX_ITEMS}")


def _sheet_budget(sheet: Sheet) -> Sheet:
    _item_budget(len(sheet.annotations) + len(sheet.furniture))
    return sheet


def _laid_out(
    annotations: Annotations,
    features: dict[str, Feature],
    local: dict[str, View],
    drawn: list[DetailView],
    sections: list[SectionView],
) -> tuple[dict[str, View], detail_layout.Details, list[SectionView], list[Place], list[Primitive]]:
    """The annotations laid out on the ``local`` views at the origin, with the ``drawn`` detail views and the
    ``sections`` placed: every view but the sections, the placed details, the arranged sections, the placer's choices
    and what is painted. The placer keeps the annotations clear of the detail circles and of the sections'
    cutting-plane marks, the detail views are placed clear of both, and the sections go to the right of everything
    else."""
    circles = detail.circle_strokes(detail.callouts(drawn, local))
    marks = _marks(sections, local)
    chosen = place(annotations, local, features, circles, marks)
    laid_out = lay_out(annotations, local, features, chosen).primitives
    details = detail_layout.place_details(drawn, local, annotations, features, [*laid_out, *marks])
    every = {**local, **details.views}
    laid_out = laid_out + details.lay_out(every, annotations, features).primitives
    placed = _arranged(sections, every, laid_out + marks)
    painted = laid_out + section_marks(placed, every)  # the fills lie on the section views
    _item_budget(len(painted))  # before any sheet size is tried
    return every, details, placed, chosen, painted


def compose(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    defaults: ProjectProductDrawing,
    title: Title,
) -> Sheet:
    """The sheet on the smallest of the sheet sizes that holds the views, the annotations and the notes, before its
    checks run. ``DrawingRefused`` from the stage that refused it."""
    if drawing.coordinate_frame is not None:
        raise refused(
            UNSUPPORTED, "coordinate_frame: the sheet draws the principal view with the model's +z up"
        )
    _budget(drawing)
    refuse_unhonoured(drawing, defaults)
    scale_text, scale, sizes = _sheet_intent(drawing, defaults)
    _view_scales(drawing, scale)
    features = resolve_features(shape, features_entry, named_features(drawing))
    annotations = annotations_from_record(drawing, features)
    tolerance = general_tolerance(drawing, defaults)
    projection = _text(defaults.projection)
    ordinary = [v for v in detail.ordinary_records(drawing) if not _is_section(v)]
    placed = _placed_views(shape, plan_views(ordinary, features, projection), scale)
    targets = leader_targets(annotations)
    detail_draw.rim_budget(drawing, placed, features, targets)  # before the part is probed
    drawn, sections = _drawn(shape, drawing, features, placed, scale)
    _svg_budget(
        [*placed.values(), *drawn, *(section.view for section in sections)]
    )  # before any annotation is placed
    local = detail_draw.with_rims(shape, placed, features, targets)
    every, details, arranged, chosen, painted = _laid_out(annotations, features, local, drawn, sections)
    extent = _extent(every.values(), painted)
    extent = extent.union(section_extent(arranged, ())) if arranged else extent
    fields = title_block_fields(title, _text(drawing.type), tolerance, scale_text)
    for size in sizes:
        (width, height, frame, area, block, cells), furniture, extra = _furniture(
            size, fields, projection, annotations
        )
        if not _holds(area, frame, block, extent, extra):
            continue
        shift = Point(
            round((area.x0 + area.x1 - extent.x0 - extent.x1) / 2, 3),
            round((area.y0 + area.y1 - extent.y0 - extent.y1) / 2, 3),
        )
        views = {k: v.moved(shift) for k, v in every.items()}
        sections = [section.moved(shift) for section in arranged]
        laid = lay_out(annotations, detail.ordinary(views), features, chosen)
        laid.extend(details.lay_out(views, annotations, features))
        marks = section_marks(sections, views)
        left = MAX_ITEMS - len(laid.primitives) - len(marks) - len(extra) - len(furniture)
        return _sheet_budget(Sheet(
            title.pn, size, width, height, scale_text, projection, frame, area, block, views,
            laid.primitives + marks + section_fills(sections, left) + extra, furniture, laid.dimensions,
            laid.frames, fields, cells, title.date, features, drawing, annotations, sections,
        ))  # fmt: skip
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
