# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sheet composition and the pipeline of ``draw_sheet`` (design-v8.7 §10 Part sheets, Draw; ported from
``research/drawing-layer/drawing_layer/compose.py``).

The views are placed by the projection method, the annotations by the automatic placer, then the ISO 5457 border,
the ISO 7200 title block, the general surface texture, the notes and the edges' general indication are added, on the
smallest of the sheet sizes that holds the views, the annotations and the notes: the part's ``[drawing.sheet]``
sizes, or ``benchhand.toml``'s default ones, in order of area whatever order they are listed in. None holding them
is ``drawing.sheet_too_small``. The sheet then runs every check, and any finding refuses it. Under a host that negotiates
``multi-sheet``, the views go on the sheets their records name, and with ``multi_sheet`` a sheet that doesn't fit
sends views on to the next (``pages``, bead bhn-ap1t7); each sheet is then centred on a page of the one size.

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

import functools
import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as default
from functools import partial
from typing import Any

import build123d as bd
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing
from benchhand_provider.sheet_support import ORIENTATIONS, SHEET_SIZES_MM

from benchhand_kernel.drawing import (
    detail,
    detail_draw,
    detail_layout,
    lint,
    pages,
    reference,
    section_layout,
)
from benchhand_kernel.drawing.annotations import (
    Annotations,
    EdgeFlag,
    NoteFlag,
    ProfileFrame,
    annotations_from_record,
    exact,
    flag_number,
    named_features,
)
from benchhand_kernel.drawing.cellfit import (
    BOTTOM_MM,
    LABEL_MM,
    LABEL_TOP_MM,
    LEADING,
    LEFT_MM,
    CellFit,
    fit_cell,
)
from benchhand_kernel.drawing.checks import check_sheet
from benchhand_kernel.drawing.detail import DetailView
from benchhand_kernel.drawing.edgenote import EDGE_NOTE_OWNER, edge_notes, refuse_noted_faces
from benchhand_kernel.drawing.findings import (
    LAYOUT_UNPLACED,
    OVER_BUDGET,
    POLICY,
    SHEET_TOO_SMALL,
    UNSUPPORTED,
    DrawingRefused,
    Finding,
    refused,
)
from benchhand_kernel.drawing.fits import FIT_DIAMETER, TEXTURE_OPEN_NOTE, Fit, axis_features
from benchhand_kernel.drawing.frame import feature_of, frame_names, resolve_frame
from benchhand_kernel.drawing.general import (
    MODEL_NOTE,
    is_model_note,
    model_defined,
    refuse_repeated_model_note,
    with_general_sizes,
)
from benchhand_kernel.drawing.geometry import Box, Point
from benchhand_kernel.drawing.intent import (
    MAX_ID,
    MULTI_SHEET,
    full_diameter_lengths,
    noted,
    refuse_unhonoured,
    sized_features,
)
from benchhand_kernel.drawing.layout import (
    FRAME_LINE_MM,
    NARROW_MM,
    TEXT_MM,
    Place,
    Unplaced,
    lay_out,
    leader_targets,
    place,
)
from benchhand_kernel.drawing.marks import AREA_MARGIN, texture_corner, texture_symbol
from benchhand_kernel.drawing.memo import sheet_request
from benchhand_kernel.drawing.plan import Seen, View, ViewPlan, plan_views
from benchhand_kernel.drawing.primitives import (
    Circle,
    Polygon,
    Primitive,
    Rect,
    Tag,
    Text,
    line,
    text_at,
)
from benchhand_kernel.drawing.profile import (
    PROFILE_NOTE,
    profile_frames,
    profile_tolerances,
    profiled,
    refuse_shared_faces,
    with_feature_profiles,
)
from benchhand_kernel.drawing.resolve import (
    refuse_floor_gaps,
    refuse_unlocated,
    resolve_centres,
    resolve_features,
    resolve_surfaces,
)
from benchhand_kernel.drawing.resolved import Feature, Frame, SurfaceFeature, Vector, dot
from benchhand_kernel.drawing.section import Cut, build_section, cutting_plane
from benchhand_kernel.drawing.sectionview import (
    SectionView,
    plane_marks,
    section_fills,
    section_marks,
)
from benchhand_kernel.drawing.sectionview import extent as section_extent
from benchhand_kernel.drawing.sheet import Cell, Page, Sheet
from benchhand_kernel.drawing.titleblock import (
    BIG_FIELDS,
    BIG_MM,
    TITLE_CELLS,
    TITLE_HEIGHT,
    TITLE_WIDTH,
    Field,
    Title,
    title_block_fields,
)
from benchhand_kernel.drawing.turning import prove_axis_datums
from benchhand_kernel.drawing.views import draw_view

SHEETS = SHEET_SIZES_MM
"""ISO 216, landscape: the sizes the save accepts too (``benchhand_provider.sheet_support``)."""
AUTO = "auto"
AUTO_SCALES = ("5:1", "2:1", "1:1", "1:2", "1:5", "1:10")
"""The ISO 5455 scales ``scale = "auto"`` tries, the largest first (design-v8.7 §10, M4.15)."""
FILING_MARGIN, MARGIN = 20.0, 10.0  # ISO 5457
BORDER_MM = 0.7
VIEW_GAP_MM = 32.0


MAX_VIEWS, MAX_ITEMS = 16, 20000  # drawing/sheet's bounds; views.MAX_SVG_BYTES bounds a view's SVG
MAX_SVG_JSON_BYTES = 10 * 1024 * 1024
"""Every view's SVG together, JSON-escaped as the reply carries them. A reply is at most 16 MiB (the provider
protocol's default maxMessageBytes), and this leaves 6 MiB for the painted items and the annotation model."""
MAX_SHEET_SVG_BYTES = 8 * 1024 * 1024
"""Every view's SVG together: well inside the reply that ``serve.MAX_REPLY_BYTES`` bounds."""
MAX_COUNTS = {"dimensions": 1000, "geometric_tolerances": 1000, "datum_features": 26, "notes": 100}
MAX_FRAMES = 1000  # drawing/annotations' bound on the frames the annotation model holds
FIRST_NOTE = "Dimensions in mm."  # the notes list's note 1, before the record's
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


def _sheet_intent(drawing: ProjectPartDrawing, defaults: ProjectProductDrawing) -> tuple[str, list[str]]:
    """The stated scale as text, or ``auto``, and the sheet sizes to try: the smallest first, but in the order the
    record lists them for ``auto`` when the part's own ``[drawing.sheet]`` states them, as the record wins. ``auto``
    tries each scale, the largest first, on every size before the next scale, so it picks the largest scale at which
    the views fit and the smallest sheet that holds them at it (bead bhn-rhf4e)."""
    own, default = drawing.sheet, defaults.default_sheet
    scale = _text(own.scale) if own and own.scale else (_text(default.scale) if default.scale else "auto")
    orientation = (
        _text(own.orientation) if own and own.orientation else _text(default.orientation or "landscape")
    )
    if orientation not in ORIENTATIONS:
        drawn = ", ".join(ORIENTATIONS)
        raise refused(UNSUPPORTED, f"orientation {orientation}: the sheet draws {drawn} sheets only")
    sizes = _sizes(own.sizes if own and own.sizes else default.sizes)
    if scale != AUTO:
        _scale(scale)  # bounded before any view is drawn
    return scale, _ordered(sizes, listed=scale == AUTO and bool(own and own.sizes))


def _sizes(stated: Iterable[Any]) -> list[str]:
    """The stated sheet sizes as text; ``drawing.unsupported`` for one that is no ISO A size."""
    sizes = [_text(s) for s in stated]
    for size in sizes:
        if size not in SHEETS:
            drawn = ", ".join(SHEETS)
            raise refused(UNSUPPORTED, f"sheet size {size}: the sheet draws ISO A sizes only: {drawn}")
    return sizes


def _ordered(sizes: list[str], listed: bool) -> list[str]:
    """``sizes`` once each: in their order when ``listed``, the record's own for ``auto``, else the smallest first."""
    if listed:
        return list(dict.fromkeys(sizes))
    return sorted(set(sizes), key=lambda size: SHEETS[size][0] * SHEETS[size][1])


def _view_scales(drawing: ProjectPartDrawing, scale: float | None) -> None:
    """A view's own scale must be the sheet's: the sheet draws every view at one scale. On an ``auto`` sheet, whose
    ``scale`` is None until it is chosen, a view states none."""
    for view in drawing.views or ():
        if view.scale is None or detail.is_detail(view):
            continue  # a detail view is drawn at its own scale, which detail_draw.plan_details bounds
        own = _text(view.scale)
        if own == AUTO:
            raise refused(
                UNSUPPORTED, f"view {view.id}: scale auto: the sheet draws every view at its own scale"
            )
        if scale is None:
            raise refused(
                UNSUPPORTED,
                f"view {view.id}: scale {own}: an auto sheet draws every view at the scale it chooses",
            )
        if abs(_scale(own) - scale) > 1e-12 * scale:
            raise refused(
                UNSUPPORTED, f"view {view.id}: scale {own}: the sheet draws every view at the sheet's scale"
            )


def _budget(drawing: ProjectPartDrawing) -> None:
    """The bounds on the record that hold before any view is drawn, any surface resolved or any annotation placed:
    the frames the tolerances paint are counted as the annotation model holds them, one on each surface a profile
    controls (``profile.profile_frames``)."""
    if len(drawing.views or ()) > MAX_VIEWS:
        raise refused(
            OVER_BUDGET, f"the drawing names {len(drawing.views or ())} views; a sheet holds {MAX_VIEWS}"
        )
    for field, bound in MAX_COUNTS.items():
        count = len(getattr(drawing, field) or ())
        if count > bound:
            raise refused(OVER_BUDGET, f"the drawing names {count} {field}; a sheet holds {bound}")
    frames = len(drawing.geometric_tolerances or ()) + sum(
        len(t.features) - 1 for t in profile_tolerances(drawing)
    )
    if frames > MAX_FRAMES:
        raise refused(
            OVER_BUDGET,
            f"the drawing's tolerances paint {frames} frames, one on each surface a profile controls; "
            f"a sheet holds {MAX_FRAMES}",
        )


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


HEAD_MM = reference.LETTER_MM + reference.LABEL_GAP_MM
"""The room over a view off sheet 1 for its letter (``pages.packed``)."""


def _placed_views(shape: bd.Shape, plans: list[ViewPlan], scale: float) -> dict[str, View]:
    """Each orthographic view drawn and placed beside the principal, a rear view right of every other, in the
    record's order: the score's ties go to the earlier view (``layout.ranked``), whatever order places them. A view
    off sheet 1 goes in its sheet's row (``pages.packed``)."""
    drawn: dict[str, View] = {}
    for plan in plans:
        drawn[plan.id] = draw_view(shape, plan, scale)
        svg_budget(drawn.values())
    principal = drawn[plans[0].id]
    placed = {principal.plan.id: principal} | {p.id: drawn[p.id] for p in plans if p.sheet != 1}
    first = [p for p in plans[1:] if p.sheet == 1]
    for plan in [p for p in first if p.beside != "rear"] + [p for p in first if p.beside == "rear"]:
        view = drawn[plan.id]
        if plan.beside == "rear":  # right of every view placed so far
            right = max(each.box.x1 for each in placed.values())
            shift = Point(right + VIEW_GAP_MM - view.box.x0, 0)
        elif plan.beside == "below":
            shift = Point(0, principal.box.y1 + VIEW_GAP_MM - view.box.y0)
        elif plan.beside == "above":
            shift = Point(0, principal.box.y0 - VIEW_GAP_MM - view.box.y1)
        elif plan.beside == "left":
            shift = Point(principal.box.x0 - VIEW_GAP_MM - view.box.x1, 0)
        else:
            shift = Point(principal.box.x1 + VIEW_GAP_MM - view.box.x0, 0)
        placed[plan.id] = view.moved(shift)
    return pages.packed({plan.id: placed[plan.id] for plan in plans}, VIEW_GAP_MM, HEAD_MM)


def _extent(views: Iterable[View], primitives: list[Primitive]) -> Box:
    boxes = [view.box for view in views]
    box = boxes[0]
    for other in boxes[1:]:
        box = box.union(other)
    for p in primitives:
        box = box.union(p.box)
    return box


@dataclass(frozen=True)
class _Part:
    """What every layout of one sheet draws from: the part's shape, its table, resolved features, annotation model
    and planned views, and the title block's part, tolerance and projection."""

    shape: bd.Shape
    drawing: ProjectPartDrawing
    features: dict[str, Feature]
    annotations: Annotations
    plans: list[ViewPlan]
    title: Title
    tolerance: str
    projection: str
    frame: Frame
    surfaces: dict[str, SurfaceFeature] = default(default_factory=dict)
    spill: bool = False  # multi_sheet: a view that finds no room goes to the next sheet (``pages``)


SECTION_GAP_MM = 15.0  # between the drawing so far and a section view, and between section views


def _is_section(view: Any) -> bool:
    return _text(view.kind) == "section"


def _sections(part: _Part, placed: Mapping[str, View], scale: float) -> Iterator[SectionView]:
    """Each section view of the record, drawn at the origin, each yielded as it is drawn, with its letter in the
    sheet's one sequence of detail and section letters, in the drawing's frame."""
    shape, drawing, features, frame = part.shape, part.drawing, part.features, part.frame
    plans = [view.plan for view in placed.values()]
    lettered = detail.letters(drawing)
    datums = drawing.datum_features or {}
    for record in drawing.views or ():
        if _is_section(record):
            plane = cutting_plane(record, features, datums, plans, frame)
            section = build_section(shape, record, lettered[record.id], plane, scale)
            yield pages.section_on(section, record.sheet or 1)


def _directions(part: _Part) -> list[Vector]:
    """The direction of each view the sheet draws: its orthographic views', then each section's normal."""
    datums = part.drawing.datum_features or {}
    normals = [
        cutting_plane(record, part.features, datums, part.plans, part.frame).normal
        for record in part.drawing.views or ()
        if _is_section(record)
    ]
    return [plan.direction for plan in part.plans] + normals


def _drawn(
    part: _Part, local: Mapping[str, View], scale: float
) -> tuple[list[DetailView], list[SectionView]]:
    """The detail views and the section views, drawn after the ``local`` orthographic views, the principal first,
    with the SVG of every view drawn so far, of all three kinds, within one sheet's as each is drawn."""
    details: list[DetailView] = []
    for view in detail_draw.draw_details(part.shape, part.drawing, dict(local), part.features, _scale):
        details.append(view)
        svg_budget([*local.values(), *details])
    sections: list[SectionView] = []
    for section in _sections(part, local, scale):
        sections.append(section)
        svg_budget([*local.values(), *details, *(s.view for s in sections)])
    return details, sections


def _marks(sections: Sequence[SectionView], views: dict[str, View]) -> list[Primitive]:
    """The cutting-plane marks on the parent views, which the placer keeps the annotations clear of."""
    return [mark for section in sections for mark in plane_marks(views[section.parent], section)]


def _arranged(
    sections: Sequence[SectionView], views: dict[str, View], painted: list[Primitive]
) -> list[SectionView]:
    """The section views of each sheet in a row to the right of everything drawn so far on it: on sheet 1 centred on
    the principal view, in record order; on a further sheet, which has no principal view, the largest first, level
    with the top of its row of views (``pages``)."""
    placed: dict[str, SectionView] = {}
    for number in sorted({s.view.plan.sheet for s in sections}):
        here = [s for s in sections if s.view.plan.sheet == number]
        mine = [v for v in views.values() if v.plan.sheet == number]
        drawn = [p for p in painted if pages.page_of(p.box) == number]
        if number == 1:
            principal = next(iter(views.values())).box
            row = _row(
                here, _extent(mine, drawn).x1 + SECTION_GAP_MM, (principal.y0 + principal.y1) / 2, True
            )
        else:
            start = pages.offset(number)
            x = _extent(mine, drawn).x1 + SECTION_GAP_MM if mine else start.x
            largest = sorted(here, key=lambda s: -s.view.box.width * s.view.box.height)
            row = _row(largest, x, start.y + HEAD_MM, False)
        placed |= {s.id: s for s in row}
    return [placed[s.id] for s in sections]


def _row(sections: Sequence[SectionView], x: float, y: float, centred: bool) -> list[SectionView]:
    """``sections`` in a row from ``x``, centred on ``y`` or with their tops at it."""
    row = []
    for section in sections:
        box = section.view.box
        moved = section.moved(Point(x - box.x0, y - ((box.y0 + box.y1) / 2 if centred else box.y0)))
        row.append(moved)
        x = moved.view.box.x1 + SECTION_GAP_MM
    return row


def _border(width: float, height: float, at: Point) -> tuple[Box, list[Primitive]]:
    """The ISO 5457 frame and centring marks of a page whose top-left corner is ``at`` in the layout plane."""
    frame = Box(at.x + FILING_MARGIN, at.y + MARGIN, at.x + width - MARGIN, at.y + height - MARGIN)
    tag = Tag("furniture", "border")
    x, y = at.x + width / 2, at.y + height / 2
    marks = [
        (Point(x, at.y), Point(x, frame.y0)),
        (Point(x, at.y + height), Point(x, frame.y1)),
        (Point(at.x, y), Point(frame.x0, y)),
        (Point(at.x + width, y), Point(frame.x1, y)),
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
        prims.append(
            text_at(
                label, LABEL_MM, Point(box.x0 + LEFT_MM, box.y0 + LABEL_TOP_MM), Tag("label", "title_block")
            )
        )
        value: tuple[Text, ...] = ()
        if key in by_key:
            value = _cell_values(by_key[key].value, box, BIG_MM if key in BIG_FIELDS else TEXT_MM, key)
            prims += value
        else:
            prims += _projection_symbol(box, projection)
        cells.append(Cell(key, box, value))
    return block, cells, prims


def _cell_values(text: str, box: Box, size: float, key: str) -> tuple[Text, ...]:
    """The value's lines as ``cellfit.fit_cell`` fits them, the last one ``cellfit.BOTTOM_MM`` above the cell's
    bottom; a value that fits no way is painted on one line at ``size``, which ``check_title`` refuses."""
    fitted = fit_cell(text, box.x1 - box.x0, box.y1 - box.y0, size) or CellFit(size, (text,))
    pitch = fitted.size * (1 + LEADING)
    last = box.y1 - BOTTOM_MM - fitted.size
    count = len(fitted.lines)
    return tuple(
        text_at(
            line_text,
            fitted.size,
            Point(box.x0 + LEFT_MM, last - (count - 1 - index) * pitch),
            Tag("value", key),
        )
        for index, line_text in enumerate(fitted.lines)
    )


def _note_lines(annotations: Annotations) -> list[tuple[str, str]]:
    """The notes list in its painted order, each line with its owner: its number is its place, from 1."""
    lines = [("notes", FIRST_NOTE), *(("notes", note) for note in annotations.notes)]
    if annotations.model_defined and not any(
        is_model_note(note) for note in annotations.notes
    ):  # a record note of its text covers them
        lines.append(("model", MODEL_NOTE))
    # a record note of the profile note's text stands for it
    if annotations.profiles and PROFILE_NOTE not in annotations.notes:
        lines.append(("profile", PROFILE_NOTE))
    if annotations.texture_open is not None:
        lines.append(("texture", TEXTURE_OPEN_NOTE))
    if annotations.edges is not None:
        lines.append(("edges", annotations.edges.text))
    lines.extend((EDGE_NOTE_OWNER, each.text) for each in annotations.edge_notes)
    return lines


def _notes(annotations: Annotations, left: float, bottom: float) -> list[Primitive]:
    lines = _note_lines(annotations)
    top = bottom - len(lines) * (TEXT_MM + 2.0)
    return [
        text_at(
            f"{index + 1}. {note}", TEXT_MM, Point(left, top + index * (TEXT_MM + 2.0)), Tag("note", owner)
        )
        for index, (owner, note) in enumerate(lines)
    ]


def _witnesses(shape: bd.Shape, features_entry: Mapping[str, Any], name: str, where: str) -> list[Any]:
    """The witness patches of the feature a note's flag stands by, each matched to one face of the part as
    ``resolve_centres`` matches them; their box's centre isn't taken, as it can lie on another feature. A feature the
    sheet derives from another (a bore's floor) has no entry of its own in ``features.json``, so it is refused as
    unknown there, like any name that file doesn't hold."""
    try:
        resolve_centres(shape, features_entry, {name})  # each witness on one face of the part, or refused
    except DrawingRefused as refusal:
        raise DrawingRefused(
            [replace(f, message=f"{where}: no flag can stand by it: {f.message}") for f in refusal.findings]
        ) from refusal
    return features_entry[name]["locator"]["patches"]


def _note_flag(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    index: int,
    name: str,
    views: tuple[Sequence[ViewPlan], Sequence[tuple[str, Cut]]],
) -> NoteFlag:
    plans, cuts = views
    where = f"note {index + 1}: reference {name}"
    patches = _witnesses(shape, features_entry, name, where)
    seen = _seen(shape, patches, plans) or _seen_in_sections(shape, patches, cuts)
    if not seen:
        raise refused(UNSUPPORTED, f"{where}: no view sees a face of it, so no flag can stand by it")
    return NoteFlag(index + 1, flag_number(index), name, seen)


def _seen_in_sections(
    shape: bd.Shape, patches: Sequence[Any], cuts: Sequence[tuple[str, Cut]]
) -> tuple[tuple[str, Any], ...]:
    """Each section that sees one of ``patches`` on its kept side, with those points (``detail_draw.seen_behind``):
    a feature no orthographic view sees, such as a pocket inside the part, is flagged on a section through it."""
    seen = tuple(
        (view, detail_draw.seen_behind(shape, list(patches), cut.origin, cut.normal)) for view, cut in cuts
    )
    return tuple((view, points) for view, points in seen if points)


def section_cuts(
    part_drawing: ProjectPartDrawing, features: Mapping[str, Feature], plans: Sequence[ViewPlan], frame: Frame
) -> list[tuple[str, Cut]]:
    """Each section view's id and cutting plane, in record order."""
    datums = part_drawing.datum_features or {}
    return [
        (record.id, cutting_plane(record, features, datums, plans, frame))
        for record in part_drawing.views or ()
        if _is_section(record)
    ]


def note_flags(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    plans: Sequence[ViewPlan],
    cuts: Sequence[tuple[str, Cut]] = (),
) -> tuple[NoteFlag, ...]:
    """The flag of each note whose ``reference`` names a feature (a datum label by its feature), by a point of that
    feature an orthographic view sees (ruling D4), or else a section of ``cuts`` sees on its kept side.
    ``DrawingRefused`` names every note whose feature has no faces of its own or that no view sees, so no flag is
    drawn where the feature isn't."""
    return tuple(
        _gathered(
            functools.partial(
                _note_flag, shape, features_entry, index, feature_of(note.reference, drawing), (plans, cuts)
            )
            for index, note in enumerate(drawing.notes or ())
            if note.reference is not None
        )
    )


def _gathered(calls: Iterable[Any]) -> list[Any]:
    """What each of ``calls`` returns, or ``DrawingRefused`` with the findings of every one that refused: a sheet
    reports each refusal of a stage in one pass (bead bhn-jgkqe)."""
    out, findings = [], []
    for call in calls:
        try:
            out.append(call())
        except DrawingRefused as refusal:
            findings.extend(refusal.findings)
    if findings:
        raise DrawingRefused(findings)
    return out


def _seen(shape: bd.Shape, patches: Sequence[Any], plans: Sequence[ViewPlan]) -> tuple[tuple[str, Any], ...]:
    """Each view that sees one of ``patches``, with the points of them it sees (``detail_draw.seen_points``)."""
    seen = tuple((p.id, detail_draw.seen_points(shape, list(patches), p.direction)) for p in plans)
    return tuple((view, points) for view, points in seen if points)


def edge_flags(
    shape: bd.Shape, features_entry: Mapping[str, Any], annotations: Annotations, plans: Sequence[ViewPlan]
) -> tuple[EdgeFlag, ...]:
    """A flag of each line of the general note of rounds and edge breaks by each surface it sizes
    (``edgenote.EdgePart``), holding the line's painted number, by the points of that surface a view sees: so the note
    binds its size to the marked edges only (PR #1776 review r1). ``drawing.unsupported`` names the feature when no
    view sees one of its surfaces, so no flag can mark it."""
    lines = _note_lines(annotations)
    numbers = [str(index + 1) for index, (owner, _) in enumerate(lines) if owner == EDGE_NOTE_OWNER]
    out, findings = [], []
    for number, each in zip(numbers, annotations.edge_notes, strict=True):
        for flag, part in enumerate(each.parts, start=1):
            patches = features_entry[part.feature]["locator"]["patches"]
            seen = _seen(shape, [patches[index] for index in part.patches], plans)
            if not seen:
                findings.append(Finding(
                    UNSUPPORTED,
                    f"feature {part.feature}: presentation general_note: no view sees its surface of patches "
                    f"{', '.join(str(i) for i in part.patches)}, so no flag can mark it for note {number}",
                ))  # fmt: skip
                continue
            out.append(EdgeFlag(number, flag, part.feature, part.patches, seen))
    if findings:
        raise DrawingRefused(findings)
    return tuple(out)


def seen_profiles(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    profiles: Sequence[ProfileFrame],
    plans: Sequence[ViewPlan],
) -> tuple[ProfileFrame, ...]:
    """Each profile frame with the points of its surface each orthographic view sees: its witness points (which
    ``resolve.resolve_surfaces`` holds on its own faces) that face the viewer with no material between.
    Each frame's are those of its own surface (``ProfileFrame.patches``). ``drawing.unsupported`` names the tolerance
    when no view sees that surface, so no leader can end on it."""
    out, findings = [], []
    for profile in profiles:
        name = profile.frame.feature
        patches = features_entry[name]["locator"]["patches"]
        own = [patches[index] for index in profile.patches] if profile.patches else patches
        seen = _seen(shape, own, plans)
        if not seen:
            where = f"surface {profile.part + 1} of {name}" if profile.surfaces > 1 else name
            findings.append(Finding(
                UNSUPPORTED,
                f"tolerance {profile.tolerance}: no view sees a face of {where}, so no leader can end on it",
            ))  # fmt: skip
            continue
        out.append(replace(profile, seen=seen))
    if findings:
        raise DrawingRefused(findings)
    return tuple(out)


def _furniture(
    size: str, fields: list[Field], projection: str, annotations: Annotations | None, number: int = 1
):
    """Sheet ``number``'s page in the layout plane (``pages.offset``): its frame, drawing area, title block and cells,
    its border and title block, and what sheet 1 alone paints beside them: the general texture and the notes of
    ``annotations``, None on a further sheet."""
    width, height = SHEETS[size]
    frame, furniture = _border(width, height, pages.offset(number))
    block, cells, title_prims = _title_block(frame, fields, projection)
    area = Box(frame.x0 + AREA_MARGIN, frame.y0 + AREA_MARGIN, frame.x1 - AREA_MARGIN, block.y0 - AREA_MARGIN)
    extra: list[Primitive] = []
    if annotations is None:
        return (width, height, frame, area, block, cells), furniture + title_prims, extra
    if annotations.texture:
        extra += texture_symbol(annotations.texture, *texture_corner(frame, block))
    notes = _notes(annotations, frame.x0 + AREA_MARGIN, frame.y1 - AREA_MARGIN)
    if any(p.box.shrunk().overlaps(block) or p.box.x1 > frame.x1 - AREA_MARGIN for p in notes):
        # a note too long for the room beside the title block goes above it, and the views' area ends over the notes,
        # so a long note doesn't push the views on to a larger sheet (bead bhn-rhf4e)
        notes = _notes(annotations, frame.x0 + AREA_MARGIN, block.y0 - AREA_MARGIN)
        top = min(p.box.y0 for p in notes)
        area = Box(area.x0, area.y0, area.x1, max(area.y0, top - AREA_MARGIN))
    extra += notes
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


def _placed_ordinary(
    ordinary: Annotations,
    only: Annotations,
    local: dict[str, View],
    features: dict[str, Feature],
    fixed: tuple[Sequence[SectionView], list[lint.Stroke], list[Primitive]],
) -> tuple[Annotations, Annotations, list[Place]]:
    """The orthographic views' annotations placed, with what the sections hold. A diameter that no orthographic
    view holds at this scale goes across the outline in a section that proves its own wall
    (``section_layout.go_across``), and a linear dimension a section holds goes to that section
    (``section_layout.to_section``), and the rest are placed again; at most once for each dimension."""
    sections, circles, marks = fixed
    while True:
        try:
            return ordinary, only, place(ordinary, local, features, circles, marks)
        except Unplaced as refusal:
            moved = next(
                (
                    found
                    for key in refusal.keys
                    for move in (section_layout.go_across, section_layout.to_section)
                    if (found := move(key, ordinary, only, sections, features)) is not None
                ),
                None,
            )
            if moved is None:
                raise
            ordinary, only = moved


def _laid_out(
    annotations: Annotations,
    features: dict[str, Feature],
    drawn: _Drawn,
    references: Sequence[reference.Reference] = (),
) -> tuple[dict[str, View], detail_layout.Details, list[SectionView], _Choices, list[Primitive]]:
    """The annotations laid out on the ``local`` views at the origin, with the ``drawn`` detail views and the
    ``sections`` placed: every view but the sections, the placed details, the arranged sections, the placer's choices
    and what is painted. The placer keeps the annotations clear of the detail circles, of the sections'
    cutting-plane marks and of the ``references``' arrows and letters, the detail views are placed clear of them, and
    the sections go to the right of everything else, each with the linear dimensions only a section view holds
    (``section_layout``)."""
    local, sections = drawn.local, drawn.sections
    ordinary, only = section_layout.split(annotations, local, sections, features)
    circles = detail.circle_strokes(detail.callouts(drawn.details, local))
    marks = _marks(sections, local) + reference.reference_marks(references, local)
    ordinary, only, chosen = _placed_ordinary(ordinary, only, local, features, (sections, circles, marks))
    laid_out = lay_out(ordinary, local, features, chosen).primitives
    details = detail_layout.place_details(drawn.details, local, ordinary, features, [*laid_out, *marks])
    every = {**local, **details.views}
    laid_out = laid_out + details.lay_out(every, ordinary, features).primitives
    placed = _arranged(sections, every, laid_out + marks)
    labelled = laid_out + section_marks(placed, every) + reference.reference_marks(references, every)
    in_sections = section_layout.place_in_sections(only, placed, features, every.values(), labelled)
    painted = (
        labelled + in_sections.lay_out(placed, features).primitives
    )  # the fills lie on the section views
    _item_budget(len(painted))  # before any sheet size is tried
    return every, details, placed, _Choices(ordinary, chosen, in_sections), painted


@dataclass(frozen=True)
class _Choices:
    """The placer's choices: the annotations the orthographic views hold with a placement each, and the linear
    dimensions the section views hold with theirs."""

    ordinary: Annotations
    chosen: list[Place]
    in_sections: section_layout.SectionDimensions


@dataclass(frozen=True)
class _Drawn:
    """Every view drawn at one scale, before any annotation is placed: the orthographic views placed in their row
    and probed, at the origin, and the detail and section views."""

    local: dict[str, View]
    details: list[DetailView]
    sections: list[SectionView]


@dataclass(frozen=True)
class _Layout:
    """The views and annotations laid out at one scale, at the origin, and the box round each sheet's
    (``extents``, by sheet, sheet 1 first)."""

    scale: str
    every: dict[str, View]
    details: detail_layout.Details
    arranged: list[SectionView]
    chosen: _Choices
    extents: dict[int, Box]
    drawn: _Drawn
    references: tuple[reference.Reference, ...] = ()

    @property
    def extent(self) -> Box:
        """The box round sheet 1's views and annotations."""
        return self.extents[1]


def _drawn_at(part: _Part, scale: float) -> _Drawn:
    """Every view drawn at ``scale``, the orthographic views placed in their row and probed."""
    shape, drawing, features, annotations = part.shape, part.drawing, part.features, part.annotations
    placed = _placed_views(shape, part.plans, scale)
    targets = leader_targets(annotations)
    detail_draw.rim_budget(drawing, placed, features, targets)  # before the part is probed
    detail_draw.corner_budget(placed, features)
    drawn, sections = _drawn(part, placed, scale)
    _svg_budget(
        [*placed.values(), *drawn, *(section.view for section in sections)]
    )  # before any annotation is placed
    local = detail_draw.with_plane_edges(
        shape, detail_draw.with_rims(shape, placed, features, targets), features
    )
    return _Drawn(local, drawn, sections)


def _extents(
    every: Mapping[str, View], painted: Sequence[Primitive], arranged: Sequence[SectionView]
) -> dict[int, Box]:
    """The box round each sheet's views, painted items and section views, by sheet. ``drawing.layout_unplaced``
    names every sheet the drawing puts no view on, in one pass."""
    extents: dict[int, Box] = {}
    empty: list[Finding] = []
    for number in range(1, pages.sheets_of([*every.values(), *(s.view for s in arranged)]) + 1):
        mine = [v for v in every.values() if v.plan.sheet == number]
        drawn = [p for p in painted if pages.page_of(p.box) == number]
        here = [s for s in arranged if s.view.plan.sheet == number]
        around = section_extent(here, drawn if not mine else ())
        box = _extent(mine, drawn) if mine else around
        if box is None:
            empty.append(Finding(LAYOUT_UNPLACED, f"sheet {number}: the drawing puts no view on it"))
            continue
        extents[number] = box.union(around) if around is not None else box
    if empty:
        raise DrawingRefused(empty)
    return extents


def _layout_of(
    part: _Part, scale_text: str, drawn: _Drawn, references: tuple[reference.Reference, ...] = ()
) -> _Layout:
    """The layout of ``drawn``, with ``references``, a rear view's out of its place, and one for each view off sheet
    1 (``reference.off_sheet``)."""
    references = (*references, *reference.off_sheet(drawn.local, part.drawing, references))
    every, details, arranged, chosen, painted = _laid_out(part.annotations, part.features, drawn, references)
    extents = _extents(every, painted, arranged)
    return _Layout(scale_text, every, details, arranged, chosen, extents, drawn, references)


def _layout(part: _Part, scale_text: str) -> _Layout:
    """Every view drawn at ``scale_text``, its annotations placed, its details and sections arranged."""
    return _layout_of(part, scale_text, _drawn_at(part, _scale(scale_text)))


def _unplaced_is_none[T](make: Callable[[], T]) -> T | None:
    """``make()``, or None when an annotation then finds no room; any other refusal stands."""
    try:
        return make()
    except DrawingRefused as refusal:
        if any(each.code != LAYOUT_UNPLACED for each in refusal.findings):
            raise
        return None


def _relieved(part: _Part, layout: _Layout) -> _Layout | None:
    """``layout`` with its rear view packed below the other views and lettered with a reference arrow
    (``reference.relieve``), its views moved but not drawn again; None when it has no rear view or no base for the
    arrow, or when an annotation then finds no room."""
    found = reference.relieve(layout.drawn.local, part.drawing, VIEW_GAP_MM)
    if found is None:
        return None
    local, ref = found
    drawn = replace(layout.drawn, local=local)
    return _unplaced_is_none(lambda: _layout_of(part, layout.scale, drawn, (ref,)))


def _on_sheet_relieved(
    part: _Part, layout: _Layout, size: str, relief: dict[str, _Layout | None], spill: bool = False
) -> Sheet | None:
    """The sheet of ``size`` with ``layout``'s views in their row, or else with its rear view relieved
    (``_relieved``, kept in ``relief`` by scale), or else, with ``spill``, with views sent on to further sheets
    (``_spilled``); or None when none fits."""
    sheet = _fitted(part, layout, size)
    if isinstance(sheet, Sheet):
        return sheet
    if layout.scale not in relief:
        relief[layout.scale] = _relieved(part, layout)
    relieved = relief[layout.scale]
    if relieved is not None:
        again = _fitted(part, relieved, size)
        if isinstance(again, Sheet):
            return again
        layout, sheet = relieved, again
    return _spilled(part, layout, size, sheet) if spill else None


def _spilled(part: _Part, layout: _Layout, size: str, failed: int) -> Sheet | None:
    """With ``multi_sheet``, the sheet of ``size`` once the sheets that don't fit it have each sent their last view
    on to the next sheet (``pages.movable``), one view at a time, the views moved but not drawn again; None when a
    sheet that doesn't fit holds one view, or an annotation then finds no room (bead bhn-ap1t7)."""
    while True:
        drawn = layout.drawn
        relieved = [r.view for r in layout.references if drawn.local[r.view].plan.sheet == 1]

        def nameable(key: str, drawn: _Drawn = drawn, relieved: list[str] = relieved) -> bool:
            views = {
                k: pages.on_sheet(v, v.plan.sheet + 1) if k == key else v for k, v in drawn.local.items()
            }
            return reference.names_all(views, relieved)

        fixed = pages.pinned(part.drawing.views or (), drawn.details)
        moving = pages.movable(drawn.local, drawn.sections, failed, nameable, fixed)
        if moving is None:
            return None
        local, details, sections = pages.spilled(drawn.local, drawn.details, drawn.sections, moving)
        moved = _Drawn(pages.packed(local, VIEW_GAP_MM, HEAD_MM), details, sections)
        rear = tuple(r for r in layout.references if moved.local[r.view].plan.sheet == 1)
        spilled = _unplaced_is_none(partial(_layout_of, part, layout.scale, moved, rear))
        if spilled is None:
            return None
        layout = spilled
        placed = _fitted(part, layout, size)
        if isinstance(placed, Sheet):
            return placed
        failed = placed


@dataclass(frozen=True)
class _Paper:
    """One sheet's page in the layout plane, and how far its views move to centre them on it."""

    page: Page
    width: float
    height: float
    extra: list[Primitive]
    shift: Point


def _paper(part: _Part, layout: _Layout, size: str, number: int) -> _Paper | None:
    """Sheet ``number``'s page of ``size``, or None when its drawing area doesn't hold its views and annotations."""
    count = len(layout.extents)
    fields = title_block_fields(
        part.title, _text(part.drawing.type), part.tolerance, layout.scale, (number, count)
    )
    annotations = part.annotations if number == 1 else None
    (width, height, frame, area, block, cells), furniture, extra = _furniture(
        size, fields, part.projection, annotations, number
    )
    extent = layout.extents[number]
    if not _holds(area, frame, block, extent, extra):
        return None
    shift = Point(
        round((area.x0 + area.x1 - extent.x0 - extent.x1) / 2, 3),
        round((area.y0 + area.y1 - extent.y0 - extent.y1) / 2, 3),
    )
    return _Paper(Page(number, frame, area, block, furniture, fields, cells), width, height, extra, shift)


def _fitted(part: _Part, layout: _Layout, size: str) -> Sheet | int:
    """The sheet of ``size`` with each sheet's views of ``layout`` centred in its drawing area, or the number of the
    first sheet whose area doesn't hold them."""
    papers: list[_Paper] = []
    for number in range(1, len(layout.extents) + 1):
        paper = _paper(part, layout, size, number)
        if paper is None:
            return number
        papers.append(paper)
    shifts = {paper.page.number: paper.shift for paper in papers}
    views = {k: v.moved(shifts[v.plan.sheet]) for k, v in layout.every.items()}
    sections = [section.moved(shifts[section.view.plan.sheet]) for section in layout.arranged]
    choices, features = layout.chosen, part.features
    laid = lay_out(choices.ordinary, detail.ordinary(views), features, choices.chosen)
    laid.extend(layout.details.lay_out(views, choices.ordinary, features))
    laid.extend(choices.in_sections.lay_out(sections, features))
    marks = section_marks(sections, views) + reference.reference_marks(layout.references, views)
    first, extra = papers[0], papers[0].extra
    furniture = sum((paper.page.furniture for paper in papers), [])
    left = MAX_ITEMS - len(laid.primitives) - len(marks) - len(extra) - len(furniture)
    page = first.page
    title, annotations = part.title, part.annotations
    return _sheet_budget(Sheet(
        title.pn, size, first.width, first.height, layout.scale, part.projection, page.frame, page.drawing_area,
        page.title_block, views, laid.primitives + marks + section_fills(sections, left) + extra, page.furniture,
        laid.dimensions, laid.frames, page.fields, page.cells, title.date, features, part.drawing, annotations,
        sections, surfaces=part.surfaces, references=layout.references,
        pages=tuple(paper.page for paper in papers[1:]),
    ))  # fmt: skip


def _may_fit(part: _Part, size: str, scale: float) -> bool:
    """Whether each view alone, as the box round the part's corners at ``scale``, fits the drawing area of ``size``:
    a scale at which one doesn't is skipped before any view is drawn at it."""
    width, height = SHEETS[size]
    room = (width - FILING_MARGIN - MARGIN - 2 * AREA_MARGIN, height - 2 * MARGIN - 2 * AREA_MARGIN)
    box = part.shape.bounding_box()
    corners = [
        (x, y, z)
        for x in (box.min.X, box.max.X)
        for y in (box.min.Y, box.max.Y)
        for z in (box.min.Z, box.max.Z)
    ]
    for plan in part.plans:
        across = [dot(corner, plan.right) for corner in corners]
        along = [dot(corner, plan.up) for corner in corners]
        if (max(across) - min(across)) * scale > room[0] or (max(along) - min(along)) * scale > room[1]:
            return False
    return True


def _auto(part: _Part, sizes: list[str]) -> Sheet:
    """The sheet at the largest of ISO 5455's scales from 5:1 to 1:10 at which one of ``sizes`` holds the views, on
    the first of them that does, so the views fill the sheet (bead bhn-rhf4e): a larger sheet is taken only for a
    larger scale. With ``multi_sheet``, only when no scale fits the views so are they sent on to further sheets, in
    the same order of scales and sizes (bead bhn-ap1t7). ``drawing.sheet_too_small`` when none does. A scale at
    which an annotation can't be placed (``drawing.layout_unplaced``) is one the layout doesn't fit at, and the
    refusal names the first such."""
    search = _Search()
    for spill in (False, True) if part.spill else (False,):
        for text in AUTO_SCALES:
            sheet = _auto_at(part, sizes, text, replace(search, spill=spill))
            if sheet is not None:
                return sheet
    unplaced = search.unplaced
    _refuse_unstood(part.annotations, search.layouts, unplaced)
    message = (
        f"no sheet of {', '.join(sizes)} holds the views and annotations at any scale from "
        f"{AUTO_SCALES[0]} to {AUTO_SCALES[-1]}"
    )
    if not unplaced:
        raise refused(SHEET_TOO_SMALL, message)
    scale, found = unplaced[0]
    # the first finding names the annotation that has no place; each later one names a frame drawn with it, and
    # is carried whole beside the sheet's, never cut into its message (the reply bounds the findings, not a message)
    raise DrawingRefused([Finding(SHEET_TOO_SMALL, f"{message}; at {scale}, {found[0].message}"), *found[1:]])


def _refuse_unstood(
    annotations: Annotations, layouts: Mapping[str, object], unplaced: Sequence[tuple[str, list[Finding]]]
) -> None:
    """``drawing.unsupported`` when no scale tried laid the sheet out and at each the placer left unplaced an axis
    datum's added diameter (``section_layout.unstood_carrier``): no eligible scale can draw it, so its datum is
    refused as one with no diameter is, never as a sheet too small (lead's D13 revised)."""
    if not layouts or any(layout is not None for layout in layouts.values()):
        return
    found = [
        each for _, findings in unplaced if (each := section_layout.unstood_carrier(annotations, findings))
    ]
    if found and len(found) == len(unplaced):
        raise DrawingRefused(found[0])


@dataclass(frozen=True)
class _Search:
    """What ``auto`` has tried: the layout drawn at each scale, in a row (``layouts``) and relieved (``relief``), each
    drawn once for every size, each scale at which an annotation can't be placed, with the placer's findings
    (``unplaced``), and whether views may now be sent on to further sheets (``spill``)."""

    layouts: dict[str, _Layout | None] = default(default_factory=dict)
    relief: dict[str, _Layout | None] = default(default_factory=dict)
    unplaced: list[tuple[str, list[Finding]]] = default(default_factory=list)
    spill: bool = False


def _auto_at(part: _Part, sizes: list[str], text: str, search: _Search) -> Sheet | None:
    """The sheet at scale ``text`` on the first of ``sizes`` that holds it, its views in their row or else its rear
    view relieved, or else, with ``spill``, sent on to further sheets (``_on_sheet_relieved``), or None, with what
    it tries kept in ``search``."""
    layouts, relief, unplaced, spill = search.layouts, search.relief, search.unplaced, search.spill
    for size in sizes:
        if not _may_fit(part, size, _scale(text)):
            continue
        if text not in layouts:
            layouts[text], why = _placed_layout(part, text)
            unplaced.extend([why] if why is not None else [])
        layout = layouts[text]
        if layout is None:
            return None
        sheet = _on_sheet_relieved(part, layout, size, relief, spill)
        if sheet is not None:
            return sheet
    return None


def _placed_layout(part: _Part, scale_text: str) -> tuple[_Layout | None, tuple[str, list[Finding]] | None]:
    """The layout at ``scale_text``, or None with the scale and the placer's findings when an annotation can't be
    placed at it; any other refusal stands."""
    try:
        return _layout(part, scale_text), None
    except DrawingRefused as refusal:
        if any(each.code != LAYOUT_UNPLACED for each in refusal.findings):
            raise
        return None, (scale_text, refusal.findings)


@dataclass(frozen=True)
class Asked:
    """What a sheet is asked to draw: the part's ``[drawing]`` table, ``benchhand.toml``'s defaults, the fit of
    each feature a fit interface names on the part (``fits``), and whether the host negotiated ``fit-diameter``
    (``fit_diameters``), under which the sheet adds the diameter of a fitted feature no size dimension gives, and
    whether it negotiated ``multi-sheet`` (``multi_sheet``), under which it draws a part on several sheets."""

    drawing: ProjectPartDrawing
    defaults: ProjectProductDrawing
    fits: Sequence[Fit] = ()
    fit_diameters: bool = False
    multi_sheet: bool = False


def _negotiated(asked: Asked) -> set[str]:
    """The protocol features the host negotiated that change what the sheet honours."""
    return {f for f, on in ((FIT_DIAMETER, asked.fit_diameters), (MULTI_SHEET, asked.multi_sheet)) if on}


def _seen_annotations(
    shape: bd.Shape,
    features_entry: Mapping[str, Any],
    drawing: ProjectPartDrawing,
    annotations: Annotations,
    planned: tuple[Sequence[ViewPlan], Mapping[str, Feature], Frame],
) -> Annotations:
    """``annotations`` with the note flags, edge flags and profile leaders the views see, once the sheets the views
    fill are numbered without a gap (``pages.refuse_gaps``). ``DrawingRefused`` with every finding of these checks, on
    every sheet, in one pass (bead bhn-jgkqe)."""
    plans, features, frame = planned
    numbers = [plan.sheet for plan in plans] + [v.sheet or 1 for v in drawing.views or () if _is_section(v)]
    _, (flags, edges, profiles) = _gathered((
        functools.partial(pages.refuse_gaps, numbers),
        functools.partial(_gathered, (
            functools.partial(note_flags, shape, features_entry, drawing, plans, section_cuts(drawing, features, plans, frame)),
            functools.partial(edge_flags, shape, features_entry, annotations, plans),
            functools.partial(seen_profiles, shape, features_entry, annotations.profiles, plans),
        )),
    ))  # fmt: skip
    return replace(annotations, flags=flags, edge_flags=edges, profiles=profiles)


def compose(shape: bd.Shape, features_entry: Mapping[str, Any], asked: Asked, title: Title) -> Sheet:
    """The sheet on the smallest of the sheet sizes that holds the views, the annotations and the notes, at its
    stated scale or the one ``auto`` chooses, each size on a feature that one of ``fits`` names followed by its fit,
    before its checks run. ``DrawingRefused`` from the stage that refused it."""
    drawing, defaults, fits = asked.drawing, asked.defaults, asked.fits
    _budget(drawing)
    tabled = {dimension.id for dimension in drawing.dimensions or ()}
    drawing = with_general_sizes(
        shape,
        features_entry,
        with_feature_profiles(drawing),
        {fit.feature for fit in fits},
        asked.fit_diameters,
    )
    _budget(drawing)
    fitted = frozenset(fit.feature for fit in fits)
    model = model_defined(shape, features_entry, drawing, defaults, fitted)
    sized = sized_features(drawing, axis_features(features_entry)) | model | noted(drawing)
    refuse_unhonoured(drawing, defaults, fitted, _negotiated(asked), sized)
    refuse_repeated_model_note(drawing, model)
    refuse_unlocated(shape, features_entry, set(model))  # covered by the note only once its witnesses hold
    scale_text, sizes = _sheet_intent(drawing, defaults)
    _view_scales(drawing, None if scale_text == AUTO else _scale(scale_text))
    framed, centred = frame_names(drawing)
    profiles = profiled(drawing)
    named = (named_features(drawing, model) - profiles - noted(drawing)) | framed
    features = resolve_features(shape, features_entry, named, full_diameter_lengths(drawing))
    surfaces = resolve_surfaces(shape, features_entry, profiles)
    refuse_shared_faces(surfaces, features)
    centres = resolve_centres(shape, features_entry, centred)
    frame = resolve_frame(drawing, features, centres)
    annotations = replace(
        annotations_from_record(drawing, features, fits),
        model_defined=tuple(sorted(model)),
        added=tuple(d.id for d in drawing.dimensions or () if d.id not in tabled),
        profiles=profile_frames(drawing, surfaces, MAX_ID),
        edge_notes=edge_notes(shape, features_entry, noted(drawing)),
    )
    refuse_noted_faces(annotations.edge_notes, {**features, **surfaces})
    prove_axis_datums(shape, features_entry, annotations.datums, features, annotations.every_frame)
    refuse_floor_gaps(shape, annotations.dimensions, features)
    projection = _text(defaults.projection)
    ordinary = [v for v in detail.ordinary_records(drawing) if not _is_section(v)]
    datums = {label: datum.feature for label, datum in (drawing.datum_features or {}).items()}
    plans = plan_views(ordinary, features, projection, Seen(datums, centres, frame))
    annotations = _seen_annotations(shape, features_entry, drawing, annotations, (plans, features, frame))
    tolerance = general_tolerance(drawing, defaults)
    spill = bool(drawing.sheet and drawing.sheet.multi_sheet)
    part = _Part(
        shape, drawing, features, annotations, plans, title, tolerance, projection, frame, surfaces, spill
    )
    section_layout.refuse_unshown_depths(annotations, _directions(part), features)
    if scale_text == AUTO:
        return _auto(part, sizes)
    try:
        layout = _layout(part, scale_text)
    except DrawingRefused as refusal:
        unstood = section_layout.unstood_carrier(annotations, refusal.findings)
        if not unstood:
            raise
        raise DrawingRefused(unstood) from refusal
    relief: dict[str, _Layout | None] = {}
    for size in sizes:
        sheet = _on_sheet_relieved(part, layout, size, relief, part.spill)
        if sheet is not None:
            return sheet
    extent = layout.extent
    message = f"no sheet of {', '.join(sizes)} holds the views and annotations ({extent.width:.0f} x {extent.height:.0f} mm)"
    raise refused(SHEET_TOO_SMALL, message)


def draw_sheet(shape: bd.Shape, features_entry: Mapping[str, Any], asked: Asked, title: Title) -> Sheet:
    """The checked sheet of one part: stages 1 to 7 of the spike's pipeline. ``DrawingRefused`` names every finding
    of the first stage that refused it. What the layouts at each scale share of the part is kept for this request
    alone (``memo.sheet_request``)."""
    with sheet_request():
        sheet = compose(shape, features_entry, asked, title)
    findings = check_sheet(sheet)
    if findings:
        raise DrawingRefused(findings)
    return sheet
